"""Exercise a numbered Tauri ZIP and its update dialog on each native runner."""

import argparse
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import ZipFile

VERSION = "0.1.1"
NEW_VERSION = "0.1.2"
SAVED_NAME = "custom name.zip"
LICENSE = "Public Tauri native fixture license.\n"
LAUNCH = '''import hashlib
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

with tempfile.TemporaryDirectory() as directory:
    ready = Path(directory, "ready.txt")
    executable = Path(sys.argv[1])
    before = hashlib.sha256(executable.read_bytes()).digest()
    env = {**os.environ, "TAURI_FIXTURE_READY": str(ready)}
    with subprocess.Popen([sys.argv[1]], env=env, start_new_session=sys.platform == "linux") as app:
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if ready.exists() and (status := ready.read_text()):
                    assert status == os.environ["VERSION"], status
                    assert app.poll() is None, "The app exited during download"
                    assert hashlib.sha256(executable.read_bytes()).digest() == before
                    break
                if app.poll() is not None:
                    raise RuntimeError(f"Packaged Tauri app exited with {app.returncode}")
                time.sleep(0.25)
            else:
                raise RuntimeError("Packaged Tauri WebView did not confirm the ZIP download")
        finally:
            if app.poll() is None:
                if sys.platform == "linux":
                    os.killpg(app.pid, signal.SIGTERM)
                else:
                    app.kill()
'''


def render(root):
    import yaml

    copy = [
        sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks", "--defaults",
        "-d", "use_tauri=true", "-d", "release_type=tauri",
        str(Path(__file__).resolve().parents[1]), str(root),
    ]
    subprocess.run(copy, check=True)
    config_path = root / "src-tauri/tauri.conf.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["bundle"]["resources"] = {"../fixture-license.txt": "licenses/fixture-license.txt"}
    config_path.write_text(json.dumps(config), encoding="utf-8")
    (root / "fixture-license.txt").write_bytes(LICENSE.encode())
    (root / "scripts").mkdir(exist_ok=True)
    (root / "scripts/native-release-hook.sh").write_text(
        'set -eu\ncase "$1" in\n'
        '  before) printf "%s\\n" "$NATIVE_PR_TARGET" > prepared-target ;;\n'
        '  after) test "$(cat prepared-target)" = "$NATIVE_PR_TARGET"; mv prepared-target verified-target ;;\n'
        '  *) exit 1 ;;\nesac\n',
        encoding="utf-8", newline="\n",
    )
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests/gui-smoke.sh").write_text(
        'set -eu\ntest "$1" = "$(cat verified-target)"\ntest -s "$3"\ntest "$3" = "$ZIP_PATH"\n'
        'python scripts/verify-launch.py "$2"\nmv verified-target smoke-target\n',
        encoding="utf-8", newline="\n",
    )
    (root / "scripts/verify-launch.py").write_text(LAUNCH, encoding="utf-8")

    backend = root / "src-tauri/src/lib.rs"
    backend.write_text(
        '''#[tauri::command]
fn fixture_enabled() -> bool {
    std::env::var_os("TAURI_FIXTURE_READY").is_some()
}

#[tauri::command]
fn fixture_ready(app: tauri::AppHandle) {
    #[cfg(target_os = "linux")]
    assert!(tauri::Manager::env(&app).appimage.is_some());
    if let Some(path) = std::env::var_os("TAURI_FIXTURE_READY") {
        std::fs::write(path, app.package_info().version.to_string()).expect("write smoke marker");
    }
}

''' + backend.read_text(encoding="utf-8").replace(
            "generate_handler![", "generate_handler![fixture_enabled, fixture_ready,"
        ),
        encoding="utf-8",
    )
    workflow = yaml.safe_load((root / ".github/workflows/tauri-build.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["build"]
    (root / "native-build.json").write_text(json.dumps(job), encoding="utf-8")
    shutil.copy2(__file__, root / "tauri_distribution_smoke.py")

    # Only click on the second launch, inside tests/gui-smoke.sh.
    with (root / "src/main.ts").open("a", encoding="utf-8") as stream:
        stream.write('''
window.addEventListener("load", async () => {
  if (!(await invoke<boolean>("fixture_enabled"))) return;
  let attempts = 0;
  const timer = setInterval(() => {
    const dialog = document.querySelector("#app-update-dialog[open]");
    const button = dialog?.querySelector<HTMLButtonElement>(".app-update-primary");
    const status = dialog?.querySelector("[role=status]")?.textContent ?? "";
    if (button?.textContent === "ダウンロード" && !button.disabled && attempts < 2 && status === "") {
      attempts++;
      button.click();
    }
    if (attempts === 2 && status.includes("保存しました") && status.includes("SAVED_NAME")) {
      clearInterval(timer);
      void invoke("fixture_ready");
    }
  }, 100);
});
'''.replace("SAVED_NAME", SAVED_NAME))


def number_fixture(root, run_id):
    """Seed a numbered candidate without a formal release tag."""
    spec = importlib.util.spec_from_file_location("release", root / ".github/scripts/release.py")
    release = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(release)
    git = release.Git(root)
    git.command("init", "-b", "main")
    git.command("config", "user.name", "Template Smoke")
    git.command("config", "user.email", "test@example.invalid")
    git.command("add", ".")
    git.command("-c", "commit.gpgsign=false", "commit", "-m", "Tauri fixture")
    source = git.text("rev-parse", "HEAD")
    git.command("update-ref", "refs/remotes/origin/main", source)

    version = VERSION
    policy = release.policy_at(git, source)
    tag = release.publication(policy, version)["release_tag"]
    tree = release.update_versions(git, source, policy, version, None)
    commit = git.commit(
        tree, source,
        f"chore(release): {tag}\n\nRepo-Template-Release: 1\n"
        f"Release-Source: {source}\nRelease-Run: {run_id}\n"
        f"Release-Tag: {tag}\nRelease-Version: {version}\nRelease-PRs: 1\nRelease-Base: -\n",
    )
    candidate = release.candidate_ref(run_id).removeprefix("refs/heads/")
    git.command("update-ref", f"refs/remotes/origin/{candidate}", commit)
    assert not git.text("tag"), "The build must start before the formal tag exists"
    git.command("checkout", "--detach", source)
    return git, commit


@contextmanager
def local_release(root, scratch, platform, targets):
    """Serve a GitHub-shaped stable release with only the native asset retrievable."""
    repository = "mizucopo/test-project"
    prefix = f"test-project-{NEW_VERSION}-"
    name = f"{prefix}{platform}.zip"
    destination = scratch / "chosen folder" / SAVED_NAME
    download_url = f"/{repository}/releases/download/{NEW_VERSION}/{name}"
    requests = []
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("target.txt", platform)
    payload = buffer.getvalue()
    digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    metadata = json.dumps({
        "tag_name": NEW_VERSION, "draft": False, "prerelease": False,
        "assets": [
            {"name": prefix + row["platform"] + ".zip", "state": "uploaded",
             "size": len(payload), "digest": digest}
            for row in targets
        ],
    }).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == f"/repos/{repository}/releases/latest":
                body, content_type = metadata, "application/json"
            else:
                # Only the second dialog selection creates this directory.
                selected = destination.parent.is_dir()
                requests.append((self.path, selected))
                if self.path != download_url or not selected:
                    self.send_error(404)
                    return
                body, content_type = payload, "application/zip"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    # Patch the throwaway smoke project only. Keep production URL and path
    # selection free of environment or WebView overrides.
    commands = root / "src-tauri/src/update_commands.rs"
    original = commands.read_text(encoding="utf-8")
    save_path = json.dumps(str(destination), ensure_ascii=False)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        endpoint = f"http://127.0.0.1:{server.server_port}"
        source = original
        for before, after in (
            ('const API: &str = "https://api.github.com";', f'const API: &str = "{endpoint}";'),
            ('const DOWNLOAD: &str = "https://github.com";', f'const DOWNLOAD: &str = "{endpoint}";'),
            (".https_only(true)", ".https_only(false).no_proxy()"),
            ("choose_destination(webview, &name).await?", "fixture_destination(webview, &name)"),
        ):
            assert source.count(before) == 1, f"Unexpected updater source: {before}"
            source = source.replace(before, after)
        # Model the native Save As result without operating a system dialog.
        source += f'''
fn fixture_destination(webview: &Webview, name: &str) -> Option<PathBuf> {{
    use std::sync::atomic::{{AtomicBool, Ordering}};
    static FIRST: AtomicBool = AtomicBool::new(true);
    assert_eq!(webview.label(), "main");
    assert_eq!(name, "{name}");
    if FIRST.swap(false, Ordering::Relaxed) {{
        return None;
    }}
    let path = PathBuf::from({save_path});
    std::fs::create_dir(path.parent().unwrap()).unwrap();
    Some(path)
}}
'''
        commands.write_text(source, encoding="utf-8")
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
            commands.write_text(original, encoding="utf-8")
    assert requests == [(download_url, True)], requests
    assert list(destination.parent.iterdir()) == [destination]
    assert destination.read_bytes() == payload


def run_build(root, job, runner_os, bash_path, scratch, env):
    run_id = env.get("GITHUB_RUN_ID", "1")
    git, release_sha = number_fixture(root, run_id)
    env.update(GITHUB_REF="refs/heads/main", GITHUB_RUN_ID=run_id, GITHUB_JOB="build", RELEASE_SHA=release_sha)
    default_shell = "pwsh" if runner_os == "Windows" else "bash"
    outputs = {}
    for step in job["steps"]:
        if step["name"] == "Install Rust toolchain":
            assert git.text("rev-parse", "HEAD") == release_sha, "Expected a verified numbering checkout"
        if step["name"] == "Upload distribution ZIP":
            break
        # The CI job already downloads the fixture and installs Python and Node.
        condition = step.get("if")
        runner_condition = f"runner.os == '{runner_os}'"
        enabled_conditions = {None, runner_condition}
        if (root / "scripts/native-release-hook.sh").is_file():
            enabled_conditions.add("hashFiles('scripts/native-release-hook.sh') != ''")
        if (root / "tests/gui-smoke.sh").is_file():
            enabled_conditions.add(f"{runner_condition} && hashFiles('tests/gui-smoke.sh') != ''")
        if "run" not in step or condition not in enabled_conditions:
            continue
        step_env = dict(env)
        for name, value in step.get("env", {}).items():
            ref = re.fullmatch(r"\$\{\{ steps\.([\w-]+)\.outputs\.path \}\}", value)
            step_env[name] = outputs[ref[1]]["path"] if ref else value
        output = scratch / "step-output.txt"
        output.write_text("", encoding="utf-8")
        step_env["GITHUB_OUTPUT"] = str(output)
        print(step["name"], flush=True)
        if step.get("shell", default_shell) == "pwsh":
            script = scratch / "native-step.ps1"
            script.write_text(
                "$ErrorActionPreference = 'Stop'\n" + step["run"]
                + "\nif (Test-Path variable:LASTEXITCODE) { exit $LASTEXITCODE }\n",
                encoding="utf-8",
            )
            command = ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script)]
            subprocess.run(command, cwd=root, env=step_env, check=True, timeout=300)
        else:
            subprocess.run(
                [bash_path, "--noprofile", "--norc", "-eo", "pipefail"],
                input=step["run"].encode(), cwd=root, env=step_env, check=True, timeout=2400,
            )
        if "id" in step:
            outputs[step["id"]] = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())

    return outputs


def build(root, target, runner_os, bash_path, scratch):
    job = json.loads((root / "native-build.json").read_text(encoding="utf-8"))
    targets = job["strategy"]["matrix"]["include"]
    platform = next(item["platform"] for item in targets if item["target"] == target)
    env = {**os.environ, "RUNNER_TEMP": str(scratch), "RUST_TARGET": target,
           "NATIVE_PR_TARGET": target, "ARTIFACT_PLATFORM": platform, "ZIP_PREFIX": "fixture", "VERSION": VERSION}
    with local_release(root, scratch, platform, targets):
        outputs = run_build(root, job, runner_os, bash_path, scratch, env)
    assert (root / "smoke-target").read_text().strip() == target, "Expected verified WebView startup"
    subprocess.run(
        ["cargo", "test", "--release", "--locked", "--manifest-path", "src-tauri/Cargo.toml",
         "--target", target, "--lib"],
        cwd=root, env=env, check=True,
    )
    if runner_os == "Linux":
        subprocess.run([bash_path, "-ec", "npm run test:run"], cwd=root, env=env, check=True)
    archive, = (fields["path"] for step_id, fields in outputs.items() if step_id.endswith("-zip"))
    assert Path(archive).name == f"fixture-{platform}.zip", archive
    with ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        if runner_os == "Linux":
            # The workflow checks the license embedded in the extracted AppImage.
            package, = zipped.infolist()
            assert package.filename.endswith(".AppImage") and (package.external_attr >> 16) & 0o111
        elif runner_os == "macOS":
            # ditto may include AppleDouble metadata named ._fixture-license.txt.
            license_path, = [name for name in zipped.namelist()
                             if name.endswith(".app/Contents/Resources/licenses/fixture-license.txt")]
            assert zipped.read(license_path) == LICENSE.encode()
        else:
            assert zipped.read("fixture-license.txt") == LICENSE.encode()
            names = {Path(name).name.lower() for name in zipped.namelist()}
            assert names.isdisjoint({"ffmpeg.exe", "ffprobe.exe", "download.zip"}), names
    print(f"{target}: native ZIP, license, WebView startup, Save As cancellation and retry verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--target")
    parser.add_argument("--bash", default="bash")
    parser.add_argument("--runner-os", choices=("Linux", "Windows", "macOS"))
    args = parser.parse_args()
    if args.export:
        render(args.export)
        return
    if not args.target or not args.runner_os:
        parser.error("native smoke requires --target and --runner-os")
    with tempfile.TemporaryDirectory(prefix="tauri-fixture-") as directory:
        build(Path(__file__).resolve().parent, args.target, args.runner_os, args.bash, Path(directory).resolve())


if __name__ == "__main__":
    main()
