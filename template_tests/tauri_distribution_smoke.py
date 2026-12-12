"""Verify a numbered Tauri checkout, build its ZIP and wait for its WebView."""

import argparse
import base64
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

UPDATER_TARGETS = ("x86_64-pc-windows-msvc", "aarch64-apple-darwin")
UPDATER_REPOSITORY = "owner/project"
VERSION = "0.1.1"
LICENSE = "Public Tauri native fixture license.\n"
LAUNCH = '''import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

with tempfile.TemporaryDirectory() as directory:
    ready = Path(directory, "ready.txt")
    with subprocess.Popen([sys.argv[1]], env={**os.environ, "TAURI_FIXTURE_READY": str(ready)}) as app:
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if ready.exists() and ready.read_bytes() == b"ready":
                    break
                if app.poll() is not None:
                    raise RuntimeError(f"Packaged Tauri app exited with {app.returncode}")
                time.sleep(0.25)
            else:
                raise RuntimeError("Packaged Tauri WebView did not invoke the readiness command")
        finally:
            if app.poll() is None:
                app.kill()
'''


def render(root):
    import yaml

    from rust_release_smoke import NATIVE_TARGETS

    subprocess.run([
        sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks", "--defaults",
        "-d", "use_tauri=true", "-d", "release_type=tauri",
        "-d", "tauri_release_commit=tag",
        "-d", "tauri_updater_targets=" + json.dumps(UPDATER_TARGETS),
        "-d", "tauri_updater_repository=" + UPDATER_REPOSITORY,
        "-d", "tauri_updater_public_key=" + base64.b64encode(b"untrusted comment: minisign public key: native smoke").decode(),
        "-d", "tauri_release_targets=" + json.dumps(NATIVE_TARGETS),
        "-d", 'tauri_distribution_licenses=["fixture-license.txt"]',
        str(Path(__file__).resolve().parents[1]), str(root),
    ], check=True)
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
        '''#[tauri::command]
fn fixture_ready() {
    if let Some(path) = std::env::var_os("TAURI_FIXTURE_READY") {
        std::fs::write(path, b"ready").expect("write smoke marker");
    }
}

''' + backend.read_text(encoding="utf-8").replace("generate_handler![greet]", "generate_handler![greet, fixture_ready]"),
        encoding="utf-8",
    )
    workflow = yaml.safe_load((root / ".github/workflows/tauri-build.yml").read_text(encoding="utf-8"))
    (root / "native-build.json").write_text(json.dumps(workflow["jobs"]["build"]), encoding="utf-8")
    shutil.copy2(__file__, root / "tauri_distribution_smoke.py")

    frontend = root / "src/main.ts"
    with frontend.open("a", encoding="utf-8") as stream:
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


def build(root, target, runner_os, bash_path, scratch):
    job = json.loads((root / "native-build.json").read_text(encoding="utf-8"))
    matrix = next(item for item in job["strategy"]["matrix"]["include"] if item["target"] == target)
    platform = matrix["platform"]
    env = {**os.environ, "RUNNER_TEMP": str(scratch), "RUST_TARGET": target,
           "NATIVE_PR_TARGET": target, "ARTIFACT_PLATFORM": platform, "ZIP_PREFIX": "fixture"}
    updater = matrix["updater"]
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
            else:
                ref = re.fullmatch(r"\$\{\{ steps\.([\w-]+)\.outputs\.path \}\}", value)
                step_env[name] = outputs[ref[1]] if ref else value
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
            outputs[step["id"]] = output.read_text(encoding="utf-8").strip().removeprefix("path=")

    assert (root / "smoke-target").read_text().strip() == target, "Expected verified WebView startup"
    archive, = (path for step_id, path in outputs.items() if step_id.endswith("-zip"))
    assert Path(archive).name == f"fixture-{platform}.zip", archive
    with ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        license_path, = [name for name in zipped.namelist() if name.endswith("fixture-license.txt")]
        assert zipped.read(license_path) == LICENSE.encode()
    if updater:
        spec = importlib.util.spec_from_file_location("updater", root / ".github/scripts/tauri-updater.py")
        verify = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verify)
        name = verify.asset_name("fixture", target)
        assets = scratch / "tauri-updater-assets"
        assert (assets / name).stat().st_size > 0
        pubkey = base64.b64decode(config["plugins"]["updater"]["pubkey"])
        if shutil.which("minisign"):
            verify.verify_signature(assets / name, assets / (name + ".sig"), pubkey, VERSION)
        else:
            signature = base64.b64decode((assets / (name + ".sig")).read_bytes(), validate=True)
            assert f"\tversion:{VERSION}".encode() in signature.splitlines()[2]
    if target == "x86_64-unknown-linux-gnu":
        subprocess.run([bash_path, "-ec", "npm run test:run"], cwd=root, env=env, check=True)
    print(f"{target}: native ZIP, license and extracted WebView startup verified")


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
