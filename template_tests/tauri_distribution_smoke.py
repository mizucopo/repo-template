"""Verify a numbered Tauri checkout, packaged WebView startup and AppImage updates."""

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

LINUX = "x86_64-unknown-linux-gnu"
UPDATER_REPOSITORY = "mizucopo/test-project"
VERSION = "0.1.1"
LICENSE = "Public Tauri native fixture license.\n"
LAUNCH = '''import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

with tempfile.TemporaryDirectory() as directory:
    ready = Path(directory, "ready.txt")
    env = {**os.environ, "TAURI_FIXTURE_READY": str(ready)}
    with subprocess.Popen([sys.argv[1]], env=env, start_new_session=sys.platform == "linux") as app:
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if ready.exists() and (status := ready.read_text()):
                    assert status == os.environ.get("TAURI_EXPECTED", "ready"), status
                    if status == "partial-write":
                        os.killpg(app.pid, signal.SIGKILL)
                        app.wait(timeout=10)
                    break
                if app.poll() is not None:
                    raise RuntimeError(f"Packaged Tauri app exited with {app.returncode}")
                time.sleep(0.25)
            else:
                raise RuntimeError("Packaged Tauri WebView did not invoke the readiness command")
        finally:
            if app.poll() is None:
                if sys.platform == "linux":
                    os.killpg(app.pid, signal.SIGTERM)
                else:
                    app.kill()
'''

APPIMAGE_READY = '''#[tauri::command]
fn fixture_ready(app: tauri::AppHandle) {
    use tauri::Manager;
    use tauri_plugin_updater::Error;
    let version = &app.package_info().version;
    let status = if let Ok(mode) = std::env::var("TAURI_WRITE_FAILURE") {
        let installed = std::path::PathBuf::from(app.env().appimage.unwrap());
        let result = appimage::replace(&installed, |staged| {
            std::fs::write(staged, b"incomplete")?;
            if mode == "kill" {
                std::fs::write(std::env::var_os("TAURI_FIXTURE_READY").unwrap(), "partial-write")?;
                loop { std::thread::park(); }
            }
            Err(std::io::Error::other("interrupted write").into())
        });
        assert!(matches!(result, Err(Error::Io(_))));
        format!("{version}:write-failed")
    } else if let Ok(path) = std::env::var("TAURI_MANIFEST") {
        let manifest = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
        let bytes = std::fs::read(std::env::var("TAURI_PACKAGE").unwrap()).unwrap();
        match appimage::install(&app, manifest, &bytes) {
            Ok(()) => format!("{version}:installed"),
            Err(Error::Minisign(_)) => format!("{version}:bad-signature"),
            Err(Error::SignedVersionMismatch { .. }) => format!("{version}:bad-version"),
            Err(error) => panic!("Unexpected updater error: {error}"),
        }
    } else {
        version.to_string()
    };
    if let Some(path) = std::env::var_os("TAURI_FIXTURE_READY") {
        std::fs::write(path, status).unwrap();
    }
}

'''


def render(root, *, appimage=False, macos_updater=False):
    import yaml

    signed = appimage or macos_updater
    copy = [
        sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks", "--defaults",
        "-d", "use_tauri=true", "-d", "release_type=tauri",
        str(Path(__file__).resolve().parents[1]), str(root),
    ]
    subprocess.run(copy, check=True)
    # Applications own their bundle resources and signing key after the initial copy.
    config_path = root / "src-tauri/tauri.conf.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["bundle"]["resources"] = {"../fixture-license.txt": "licenses/fixture-license.txt"}
    if signed:
        config.setdefault("plugins", {})["updater"] = {
            "pubkey": base64.b64encode(b"untrusted comment: minisign public key: native smoke").decode(),
            "endpoints": [],
            "requireSignedVersion": True,
        }
    config_path.write_text(json.dumps(config), encoding="utf-8")
    if signed:
        subprocess.run([*copy, "--overwrite"], check=True)
        assert json.loads(config_path.read_text(encoding="utf-8")) == config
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
        'set -eu\ntest "$1" = "$(cat verified-target)"\ntest -s "$3"\n'
        'python scripts/verify-launch.py "$2"\nmv verified-target smoke-target\n',
        encoding="utf-8", newline="\n",
    )
    (root / "scripts/verify-launch.py").write_text(LAUNCH, encoding="utf-8")

    backend = root / "src-tauri/src/lib.rs"
    backend.write_text(
        (APPIMAGE_READY if appimage else '''#[tauri::command]
fn fixture_ready() {
    if let Some(path) = std::env::var_os("TAURI_FIXTURE_READY") {
        std::fs::write(path, b"ready").expect("write smoke marker");
    }
}

''') + backend.read_text(encoding="utf-8").replace("generate_handler![", "generate_handler![fixture_ready, "),
        encoding="utf-8",
    )
    workflow = yaml.safe_load((root / ".github/workflows/tauri-build.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["build"]
    signed_targets = {item["target"] for item in job["strategy"]["matrix"]["include"] if item.get("updater")}
    assert signed_targets == ({LINUX, "aarch64-apple-darwin"} if signed else set())
    (root / "native-build.json").write_text(json.dumps(job), encoding="utf-8")
    shutil.copy2(__file__, root / "tauri_distribution_smoke.py")

    frontend = root / "src/main.ts"
    if signed:
        # Exercise signed packages without querying GitHub during fixture startup.
        source = frontend.read_text(encoding="utf-8")
        assert "startUpdater(() => false);" in source
        source = source.replace("startUpdater(() => false);", "void startUpdater;")
        if appimage:
            source = 'import { BundleType, getBundleType } from "@tauri-apps/api/app";\n' + source
        frontend.write_text(source, encoding="utf-8")
    with frontend.open("a", encoding="utf-8") as stream:
        if appimage:
            stream.write('\nwindow.addEventListener("load", async () => {\n'
                         '  if ((await getBundleType()) === BundleType.AppImage) await invoke("fixture_ready");\n'
                         '});\n')
        else:
            stream.write('\nwindow.addEventListener("load", () => { void invoke("fixture_ready"); });\n')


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


def verify_appimage_upgrade(root, env, scratch, git, verify, package, signed_build, key):
    plan = {"generated_version": VERSION, "publication": {"release_tag": VERSION, "is_prerelease": False}}
    updater = verify.ReleaseUpdater(plan, "fixture")
    # This isolated runner only builds the Linux asset, not a complete release.
    linux = {
        "url": updater.url(package.name),
        "signature": verify.verify_signature(package, Path(str(package) + ".sig"), updater.key, VERSION),
    }
    manifest = {"version": VERSION, "platforms": {"linux-x86_64": linux}}
    git.command("checkout", "--detach", "HEAD^")
    previous = json.loads((root / "src-tauri/tauri.conf.json").read_text())["version"]
    subprocess.run(["bash", "-ec", signed_build], cwd=root, check=True, env={
        **env, "VERSION": previous, "TAURI_SIGNING_PRIVATE_KEY": key.read_text().strip(),
        "TAURI_SIGNING_PRIVATE_KEY_PASSWORD": "",
    })
    metadata = json.loads(subprocess.check_output(
        ["cargo", "metadata", "--no-deps", "--format-version", "1"], cwd=root / "src-tauri",
    ))
    bundles = Path(metadata["target_directory"]) / LINUX / "release/bundle/appimage"
    old, = bundles.glob(f"*_{previous}_*.AppImage")
    old_signature = Path(str(old) + ".sig")
    verify.verify_signature(old, old_signature, updater.key, previous)
    installed = scratch / "Installed.AppImage"
    shutil.copy2(old, installed)
    installed.chmod(0o751)

    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").digest()

    def launch(expected, update=None, failure=None):
        launch_env = {**env, "TAURI_EXPECTED": expected, "APPIMAGE_EXTRACT_AND_RUN": "1",
                      "WEBKIT_DISABLE_DMABUF_RENDERER": "1"}
        if update:
            path = scratch / "latest.json"
            path.write_text(json.dumps(update))
            launch_env.update(TAURI_MANIFEST=str(path), TAURI_PACKAGE=str(package))
        if failure:
            launch_env["TAURI_WRITE_FAILURE"] = failure
        subprocess.run(["dbus-run-session", "--", "xvfb-run", "-a", sys.executable,
                        "scripts/verify-launch.py", str(installed)], cwd=root, env=launch_env,
                       timeout=120, check=True)

    wrong_pair = {**linux, "signature": old_signature.read_text()}
    for expected, update, failure in (
        (previous + ":bad-signature", {**manifest, "platforms": {"linux-x86_64": wrong_pair}}, None),
        (previous + ":bad-version", {**manifest, "version": "9.9.9"}, None),
        (previous + ":write-failed", None, "error"),
        ("partial-write", None, "kill"),
    ):
        launch(expected, update, failure)
        assert digest(installed) == digest(old)
        assert installed.stat().st_mode & 0o777 == 0o751
        launch(previous)
    launch(previous + ":installed", manifest)
    assert digest(installed) == digest(package)
    assert installed.stat().st_mode & 0o777 == 0o751
    launch(VERSION)
    print(f"Verified AppImage {previous} -> {VERSION}, including signature and version rejection")


def build(root, target, runner_os, bash_path, scratch):
    job = json.loads((root / "native-build.json").read_text(encoding="utf-8"))
    matrix = next(item for item in job["strategy"]["matrix"]["include"] if item["target"] == target)
    platform = matrix["platform"]
    env = {**os.environ, "RUNNER_TEMP": str(scratch), "RUST_TARGET": target,
           "NATIVE_PR_TARGET": target, "ARTIFACT_PLATFORM": platform, "ZIP_PREFIX": "fixture"}
    updater = matrix.get("updater", False)
    appimage = target == LINUX and updater
    if appimage:
        env["TAURI_EXPECTED"] = VERSION
    key = scratch / "fixture.key"
    if updater:
        subprocess.run([bash_path, "-ec", "npm install"], cwd=root, env=env, check=True)
        # Generate inside the runner, outside the numbered fixture and all uploads.
        subprocess.run(
            [bash_path, "-ec", 'npm run tauri -- signer generate --ci -w "$1"', "--", str(key)],
            cwd=root, env=env, check=True, capture_output=True,
        )
        config_path = root / "src-tauri/tauri.conf.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["plugins"]["updater"]["pubkey"] = key.with_suffix(".key.pub").read_text().strip()
        config_path.write_text(json.dumps(config), encoding="utf-8")
    env.update(GITHUB_REPOSITORY=UPDATER_REPOSITORY, GITHUB_SERVER_URL="https://github.com",
               VERSION=VERSION)
    run_id = env.get("GITHUB_RUN_ID", "1")
    git, release_sha = number_fixture(root, run_id)
    env.update(GITHUB_REF="refs/heads/main", GITHUB_RUN_ID=run_id, RELEASE_SHA=release_sha)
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
        release_condition = "matrix.updater && needs.preflight.outputs.is_prerelease == 'false'"
        enabled_conditions = {None, runner_condition}
        if (root / "scripts/native-release-hook.sh").is_file():
            enabled_conditions.add("hashFiles('scripts/native-release-hook.sh') != ''")
        if (root / "tests/gui-smoke.sh").is_file():
            enabled_conditions.add(f"{runner_condition} && hashFiles('tests/gui-smoke.sh') != ''")
        if updater:
            enabled_conditions.update({release_condition, f"{runner_condition} && {release_condition}"})
            enabled_conditions.add(f"runner.os == 'Linux' || ({release_condition})")
        else:
            enabled_conditions.add(f"{runner_condition} && !({release_condition})")
        if "run" not in step or condition not in enabled_conditions:
            continue
        step_env = dict(env)
        for name, value in step.get("env", {}).items():
            if name == "TAURI_SIGNING_PRIVATE_KEY":
                step_env[name] = key.read_text(encoding="utf-8").strip()
            elif name == "TAURI_SIGNING_PRIVATE_KEY_PASSWORD":
                step_env[name] = ""
            elif name == "STAGE":
                step_env[name] = "stage"
            else:
                ref = re.fullmatch(r"\$\{\{ steps\.([\w-]+)\.outputs\.(path|package) \}\}", value)
                step_env[name] = outputs[ref[1]][ref[2]] if ref else value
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

    assert (root / "smoke-target").read_text().strip() == target, "Expected verified WebView startup"
    if updater:
        subprocess.run(
            ["cargo", "test", "--release", "--locked", "--manifest-path", "src-tauri/Cargo.toml",
             "--target", target, "--lib", "update_policy::tests"],
            cwd=root, env=env, check=True,
        )
        spec = importlib.util.spec_from_file_location("updater", root / ".github/scripts/tauri-updater.py")
        verify = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verify)
        name = verify.asset_name("fixture", target)
        assets = scratch / "tauri-updater-assets"
        package = Path(outputs["updater-assets"]["package"])
        assert package == assets / name and package.stat().st_size > 0
        if appimage:
            assert not any(step_id.endswith("-zip") for step_id in outputs)
            subprocess.run([bash_path, "-ec", "npm run test:run"], cwd=root, env=env, check=True)
            signed_build = next(s["run"] for s in job["steps"] if s["name"] == "Build signed Linux updater bundle")
            verify_appimage_upgrade(root, env, scratch, git, verify, package, signed_build, key)
            return
        pubkey = base64.b64decode(config["plugins"]["updater"]["pubkey"])
        verify.verify_signature(package, assets / (name + ".sig"), pubkey, VERSION)
    archive, = (fields["path"] for step_id, fields in outputs.items() if step_id.endswith("-zip"))
    assert Path(archive).name == f"fixture-{platform}.zip", archive
    if updater:
        assert verify.same_mac_bundle(package, Path(archive)), "Signed app differs from the macOS ZIP"
    with ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        # ditto may include AppleDouble metadata named ._fixture-license.txt.
        if runner_os == "macOS":
            license_path, = [name for name in zipped.namelist()
                             if name.endswith(".app/Contents/Resources/licenses/fixture-license.txt")]
        else:
            license_path, = [name for name in zipped.namelist() if name == "fixture-license.txt"]
        assert zipped.read(license_path) == LICENSE.encode()
    if target == LINUX:
        subprocess.run([bash_path, "-ec", "npm run test:run"], cwd=root, env=env, check=True)
    print(f"{target}: native ZIP, license and extracted WebView startup verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    signed = parser.add_mutually_exclusive_group()
    signed.add_argument("--appimage", action="store_true")
    signed.add_argument("--macos-updater", action="store_true")
    parser.add_argument("--target")
    parser.add_argument("--bash", default="bash")
    parser.add_argument("--runner-os", choices=("Linux", "Windows", "macOS"))
    args = parser.parse_args()
    if args.export:
        render(args.export, appimage=args.appimage, macos_updater=args.macos_updater)
        return
    if not args.target or not args.runner_os:
        parser.error("native smoke requires --target and --runner-os")
    with tempfile.TemporaryDirectory(prefix="tauri-fixture-") as directory:
        build(Path(__file__).resolve().parent, args.target, args.runner_os, args.bash, Path(directory).resolve())


if __name__ == "__main__":
    main()
