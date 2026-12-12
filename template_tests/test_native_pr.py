import importlib.util
import json
import os
import shutil
import subprocess
import tomllib
import unittest
from pathlib import Path
from unittest import mock
from zipfile import ZipFile

import yaml

from template_tests import test_template

TARGETS = {
    "x86_64-unknown-linux-gnu": "ubuntu-latest",
    "x86_64-pc-windows-msvc": "windows-latest",
    "aarch64-pc-windows-msvc": "windows-11-arm",
    "aarch64-apple-darwin": "macos-latest",
}


class NativePullRequestTemplateTest(unittest.TestCase):
    def setUp(self):
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)

    def copy(self, *answers):
        result, root = self.helper.copy_template(*answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        return root

    @staticmethod
    def workflow(root, language):
        return root / f".github/workflows/{language}-quality-checks.yml"

    @staticmethod
    def load_driver(root):
        spec = importlib.util.spec_from_file_location(
            "rust_native_pr", root / ".github/scripts/rust-native-pr.py"
        )
        driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)
        return driver

    def lint(self, workflow):
        if shutil.which("actionlint"):
            result = subprocess.run(
                ["actionlint", str(workflow)],
                cwd=workflow.parents[2],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_native_checks_are_automatic_without_replacing_the_existing_job(self):
        for language in ("rust", "tauri"):
            with self.subTest(language=language):
                root = self.copy(f"use_{language}=true")
                workflow = yaml.safe_load(self.workflow(root, language).read_text())
                self.assertEqual(set(workflow["jobs"]), {f"{language}-quality-checks", "native-pr-checks"})
                self.assertEqual((root / ".github/scripts/rust-native-pr.py").exists(), language == "rust")
                self.assertTrue((root / "docs/native-pr-checks.md").exists())

    def test_rust_target_matrix_and_release_are_consistent(self):
        targets = list(TARGETS)
        for release in (False, True):
            with self.subTest(release=release):
                args = ["use_rust=true"]
                if release:
                    args.append("release_type=standard")
                project = self.copy(*args)
                path = self.workflow(project, "rust")
                workflow = yaml.safe_load(path.read_text())
                self.assertEqual(workflow["permissions"], {"contents": "read"})
                jobs = workflow["jobs"]
                self.assertEqual(set(jobs), {"rust-quality-checks", "native-pr-checks"})
                native = jobs["native-pr-checks"]
                expected = [{"target": target, "runner": TARGETS[target]} for target in targets]
                self.assertEqual(native["strategy"]["matrix"]["include"], expected)
                self.assertEqual(native["steps"][0]["with"], {"persist-credentials": False})
                self.assertIn("rust-native-pr.py", path.read_text())
                self.assertTrue(path.read_bytes().endswith(b"run: bash scripts/native-pr-hook.sh after\n"))
                self.assertNotIn("secrets.", path.read_text())
                driver = self.load_driver(project)
                self.assertEqual(driver.CONFIGURED_TARGETS, targets)
                self.assertEqual({target: data[0] for target, data in driver.RUST_TARGETS.items()}, TARGETS)
                self.assertEqual((project / ".github/release.json").exists(), release)
                self.lint(path)

    def test_tauri_native_jobs_use_locked_builds_without_publication(self):
        root = self.copy("use_tauri=true")
        path = self.workflow(root, "tauri")
        workflow = yaml.safe_load(path.read_text())
        native = workflow["jobs"]["native-pr-checks"]
        self.assertEqual(native["strategy"]["matrix"]["include"], [
            {"target": target, "runner": runner, "platform": platform}
            for (target, runner), platform in zip(list(TARGETS.items())[1:], ("windows-x64", "windows-arm64", "macos-arm64"), strict=True)
        ])
        self.assertEqual(workflow["jobs"]["tauri-quality-checks"]["runs-on"], "ubuntu-latest")
        rendered = path.read_text()
        for command in ("npm ci", "npm run build", "cargo clippy --locked", "cargo test --locked"):
            self.assertIn(command, rendered)
        self.assertNotIn("release.py", rendered)
        self.assertNotIn("secrets.", rendered)
        self.assertFalse((root / ".github/scripts/rust-native-pr.py").exists())
        self.lint(path)

    def test_tauri_targets_can_be_selected_without_publication(self):
        target = "aarch64-apple-darwin"
        root = self.copy("use_tauri=true", "tauri_release_targets=" + json.dumps([target]))
        path = self.workflow(root, "tauri")
        jobs = yaml.safe_load(path.read_text())["jobs"]
        matrix = jobs["native-pr-checks"]["strategy"]["matrix"]["include"]
        self.assertEqual([row["target"] for row in matrix], [target])
        self.assertIn("tauri-quality-checks", jobs)
        self.assertFalse((path.parent / "tauri-build.yml").exists())
        self.lint(path)

    def test_tauri_hooks_are_optional_on_pr_and_independent_of_publication(self):
        root = self.copy(
            "use_tauri=true", "release_type=tauri",
            "use_native_pr_hook=false", 'tauri_native_pr_targets=["aarch64-apple-darwin"]',
            'tauri_release_targets=["x86_64-pc-windows-msvc","aarch64-pc-windows-msvc"]',
        )
        answers = yaml.safe_load((root / ".copier-answers.yml").read_text())
        self.assertNotIn("use_native_pr_hook", answers)
        self.assertNotIn("tauri_native_pr_targets", answers)
        path = self.workflow(root, "tauri")
        self.assertTrue(path.read_bytes().endswith(b"          if-no-files-found: error\n"))
        jobs = yaml.safe_load(path.read_text())["jobs"]
        native = jobs["native-pr-checks"]
        matrix = native["strategy"]["matrix"]["include"]
        self.assertEqual([row["target"] for row in matrix], answers["tauri_release_targets"])
        self.assertEqual(jobs["tauri-quality-checks"]["env"]["NATIVE_PR_TARGET"], "x86_64-unknown-linux-gnu")
        for job, phases in ((jobs["tauri-quality-checks"], ["before"]), (native, ["before", "after"])):
            hooks = [s for s in job["steps"] if "native-pr-hook.sh" in s.get("run", "")]
            self.assertEqual([s["run"].split()[-1] for s in hooks], phases)
            for step in hooks:
                self.assertEqual(step["if"], "hashFiles('scripts/native-pr-hook.sh') != ''")
        self.assertNotIn("native-release-hook.sh", path.read_text())
        release = root / ".github/workflows/tauri-build.yml"
        self.assertNotIn("native-pr-hook.sh", release.read_text())
        release_jobs = yaml.safe_load(release.read_text())["jobs"]
        self.assertEqual(release_jobs["quality"]["env"]["NATIVE_PR_TARGET"], "x86_64-unknown-linux-gnu")
        for job, phases in (("quality", ["before"]), ("build", ["before", "after"])):
            hooks = [s for s in release_jobs[job]["steps"] if "native-release-hook.sh" in s.get("run", "")]
            self.assertEqual([s["run"] for s in hooks], [f"bash scripts/native-release-hook.sh {p}" for p in phases])
            for step in hooks:
                self.assertEqual(step["if"], "hashFiles('scripts/native-release-hook.sh') != ''")
                self.assertNotIn("continue-on-error", step)
        self.lint(path)

    def test_tauri_pr_and_release_share_linux_packaging_and_project_checks(self):
        targets = json.dumps(list(TARGETS))
        root = self.copy(
            "use_tauri=true", "release_type=tauri",
            "tauri_release_targets=" + targets,
        )
        package = json.loads((root / "package.json").read_text())
        cargo = tomllib.loads((root / "src-tauri/Cargo.toml").read_text())
        tauri_versions = (
            package["dependencies"]["@tauri-apps/api"], package["devDependencies"]["@tauri-apps/cli"],
            cargo["dependencies"]["tauri"]["version"],
        )
        self.assertTrue(all(version.startswith("~") for version in tauri_versions))
        self.assertEqual(len({version.rsplit(".", 1)[0] for version in tauri_versions}), 1)
        pr = self.workflow(root, "tauri")
        release = root / ".github/workflows/tauri-build.yml"
        pr_job = yaml.safe_load(pr.read_text())["jobs"]["native-pr-checks"]
        release_job = yaml.safe_load(release.read_text())["jobs"]["build"]
        self.assertEqual(pr_job["strategy"]["matrix"]["include"], release_job["strategy"]["matrix"]["include"])
        self.assertEqual(pr_job["strategy"]["matrix"]["include"][0], {
            "target": "x86_64-unknown-linux-gnu", "platform": "linux-x86_64", "runner": "ubuntu-22.04",
        })
        shared_steps = (
            "Run project preflight", "Run project native verification",
            "Create Linux distribution ZIP", "Smoke test Linux distribution ZIP",
            "Run Windows GUI smoke script",
            "Smoke test Windows distribution ZIP", "Smoke test macOS distribution ZIP",
        )
        for name in shared_steps:
            before = next(step for step in pr_job["steps"] if step["name"] == name)
            after = next(step for step in release_job["steps"] if step["name"] == name)
            if name.startswith("Run project"):
                before = {**before, "if": before["if"].replace("native-pr-hook", "native-release-hook"),
                          "run": before["run"].replace("native-pr-hook", "native-release-hook")}
            self.assertEqual(before, after)
        for job in (pr_job, release_job):
            names = [step["name"] for step in job["steps"]]
            self.assertLess(names.index("Install Tauri Linux dependencies"), names.index(shared_steps[0]))
            self.assertLess(names.index(shared_steps[0]), names.index(shared_steps[1]))
            self.assertLess(names.index(shared_steps[1]), names.index("Build Linux application"))
            self.assertLess(names.index(shared_steps[2]), names.index(shared_steps[3]))
            steps = {step["name"]: step for step in job["steps"]}
            self.assertIn("xvfb xauth", steps["Install Tauri Linux dependencies"]["run"])
            for os_name in ("Linux", "macOS"):
                run = steps[f"Smoke test {os_name} distribution ZIP"]["run"]
                self.assertIn("[[ -f tests/gui-smoke.sh ]]", run)
                self.assertIn('bash tests/gui-smoke.sh "$RUST_TARGET"', run)
                self.assertIn("sleep 5", run)
                self.assertLess(run.index("kill -0"), run.index("bash tests/gui-smoke.sh"))
            gui = steps["Run Windows GUI smoke script"]
            default = steps["Smoke test Windows distribution ZIP"]
            self.assertEqual(gui["if"], "runner.os == 'Windows' && hashFiles('tests/gui-smoke.sh') != ''")
            self.assertEqual(default["if"], "runner.os == 'Windows'")
            self.assertLess(names.index(default["name"]), names.index(gui["name"]))
            self.assertIn("$process.WaitForExit()", default["run"])
            self.assertEqual(gui["run"], 'bash tests/gui-smoke.sh "$RUST_TARGET" "$EXECUTABLE" "$ZIP_PATH"')
            self.assertIn("WaitForExit(5000)", default["run"])
        self.lint(pr)
        self.lint(release)

    @unittest.skipUnless(shutil.which("unzip") and os.name == "posix", "Requires Unix unzip")
    def test_project_gui_check_runs_after_standard_startup_and_propagates_failure(self):
        target = "x86_64-unknown-linux-gnu"
        root = self.copy("use_tauri=true", "release_type=tauri", f"tauri_release_targets=[{target}]")
        workflow = yaml.safe_load((root / ".github/workflows/tauri-build.yml").read_text())
        steps = workflow["jobs"]["build"]["steps"]
        smoke = next(s["run"] for s in steps if s["name"] == "Smoke test Linux distribution ZIP")
        # The fixture needs no display. Keep the generated extraction and process management.
        command = 'dbus-run-session() { shift 3; "$@"; }\n' + smoke
        app = root / "fixture app"
        app.write_text('#!/bin/sh\necho "$$" > "$RUNNER_TEMP/pid"\nexec sleep 60\n')
        app.chmod(0o755)
        archive = root / "fixture app.zip"
        with ZipFile(archive, "w") as zipped:
            zipped.write(app, app.name)
        script = root / "tests/gui-smoke.sh"
        script.parent.mkdir(exist_ok=True)
        script.write_text(
            'set -eu\ntest "$1" = "$RUST_TARGET"\ntest -x "$2"\ntest "$3" = "$ZIP_PATH"\n'
            'if kill -0 "$(cat "$RUNNER_TEMP/pid")" 2>/dev/null; then exit 24; fi\nexit 23\n'
        )
        result = subprocess.run(
            ["bash", "-ec", command], cwd=root, capture_output=True, text=True, timeout=20,
            env=dict(os.environ, RUST_TARGET=target, RUNNER_TEMP=str(root), ZIP_PATH=str(archive)),
        )
        self.assertEqual(result.returncode, 23, result.stdout + result.stderr)
        self.assertTrue((root / "pid").is_file(), "Standard startup must run even with a GUI script")

    def test_rust_with_python_leaves_python_tests_to_the_project_environment(self):
        root = self.copy("use_rust=true", "use_python=true")
        rust = self.workflow(root, "rust")
        python = self.workflow(root, "pr")
        self.assertIn("cargo build --release --locked", rust.read_text())
        self.assertNotIn("unittest discover", rust.read_text())
        self.assertNotIn("unittest discover", (root / ".codex/languages/rust.md").read_text())
        self.assertIn("uv sync --locked", python.read_text())
        self.assertIn("uv run task check", python.read_text())
        self.lint(rust)

    def test_root_rust_and_tauri_share_one_native_distribution_matrix(self):
        root = self.copy(
            "use_rust=true", "use_tauri=true",
            "release_type=tauri",
            'tauri_release_targets=["x86_64-unknown-linux-gnu"]',
            "rust_quality_ffmpeg=true",
        )
        rust = self.workflow(root, "rust")
        tauri = self.workflow(root, "tauri")
        rust_jobs = yaml.safe_load(rust.read_text())["jobs"]
        self.assertEqual(set(rust_jobs), {"rust-quality-checks"})
        self.assertTrue(rust.read_bytes().endswith(b"          fi\n"))
        self.assertNotIn("cargo build --release", rust.read_text())
        for command in ("cargo test --locked --all-targets --all-features", "ffmpeg",
                        "python3 -m unittest discover -s tests"):
            self.assertIn(command, rust.read_text())
        tauri_jobs = yaml.safe_load(tauri.read_text())["jobs"]
        self.assertEqual(set(tauri_jobs), {"tauri-quality-checks", "native-pr-checks"})
        native = tauri_jobs["native-pr-checks"]
        self.assertEqual(native["strategy"]["matrix"]["include"], [{
            "target": "x86_64-unknown-linux-gnu", "runner": "ubuntu-22.04", "platform": "linux-x86_64",
        }])
        steps = {step["name"]: step for step in native["steps"]}
        self.assertIn("Smoke test Linux distribution ZIP", steps)
        hook = steps["Run project native verification"]
        self.assertEqual(hook["timeout-minutes"], 20)
        self.assertNotIn("env", hook)
        self.assertFalse((root / ".github/scripts/rust-native-pr.py").exists())
        self.assertNotIn("rust_release_targets", yaml.safe_load((root / ".copier-answers.yml").read_text()))
        self.lint(rust)
        self.lint(tauri)

    def test_hook_nonzero_is_not_masked(self):
        root = self.copy("use_rust=true")
        path = self.workflow(root, "rust")
        native = yaml.safe_load(path.read_text())["jobs"]["native-pr-checks"]
        steps = [s for s in native["steps"] if "project" in s["name"]]
        for step in steps:
            self.assertEqual(step["if"], "hashFiles('scripts/native-pr-hook.sh') != ''")
        hooks = [(s["name"], s["run"]) for s in steps]
        self.assertEqual(hooks, [
            ("Run project preflight", "bash scripts/native-pr-hook.sh before"),
            ("Run project native verification", "bash scripts/native-pr-hook.sh after"),
        ])
        self.assertTrue(all(not s.get("continue-on-error") for s in native["steps"]))
        script = root / "scripts/native-pr-hook.sh"
        script.parent.mkdir()
        script.write_text('case "$1" in before|after) exit 23 ;; *) exit 24 ;; esac\n')
        for _, run in hooks:
            self.assertEqual(subprocess.run(run.split(), cwd=root, check=False).returncode, 23)

    def test_release_policy_hooks_reused_and_target_drift_rejected(self):
        root = self.copy(
            "use_rust=true",
            "release_type=standard",
        )
        driver = self.load_driver(root)
        policy_path = root / ".github/release.json"
        policy = json.loads(policy_path.read_text())
        package_hook = ["python", "scripts/fixture.py"]
        expected_target = driver.CONFIGURED_TARGETS[0]
        rust = policy["publication"]["rust"]
        rust.update(stage_command=package_hook, smoke_args=["--version"])
        policy_path.write_text(json.dumps(policy))
        self.assertEqual(driver.selected_spec(root, expected_target), {
            "targets": [expected_target], "stage_command": package_hook, "smoke_args": ["--version"],
        })
        rust["targets"] = [list(TARGETS)[-1]]
        policy_path.write_text(json.dumps(policy))
        with self.assertRaisesRegex(driver.PreparationError, "four native PR targets"):
            driver.selected_spec(root, expected_target)

    def test_driver_does_not_keep_unverified_artifact_or_generate_lockfile(self):
        root = self.copy("use_rust=true")
        driver = self.load_driver(root)
        target = driver.CONFIGURED_TARGETS[0]
        output = root / "retained"
        with mock.patch.object(driver, "run") as run:
            with self.assertRaisesRegex(driver.PreparationError, "Commit Cargo.lock"):
                driver.verify(root, target, output)
            run.assert_not_called()
        (root / "Cargo.lock").write_text("version = 4\n")

        def build(_, plan, sha, target, directory):
            self.assertEqual(plan["release_tag"], "pr-" + sha[:12])
            (Path(directory) / target).mkdir()

        with (
            mock.patch.object(driver, "run", return_value=b"a" * 40 + b"\n"),
            mock.patch.object(driver, "build_rust_distribution", side_effect=build),
            mock.patch.object(
                driver, "rust_deliverables", side_effect=driver.PreparationError("bad checksum")
            ),
        ):
            with self.assertRaisesRegex(driver.PreparationError, "bad checksum"):
                driver.verify(root, target, output)
        self.assertFalse(output.exists())

    def test_copier_update_preserves_project_hook_and_stage(self):
        template = self.helper.copy_template_repository()
        self.helper.commit_repository(template, "template")
        project = self.helper.create_versioned_project(
            template, "use_rust=true", "release_type=standard"
        )
        original_job = yaml.safe_load(self.workflow(project, "rust").read_text())["jobs"]["rust-quality-checks"]
        script = project / "scripts/native-pr-hook.sh"
        script.parent.mkdir()
        script.write_text("# project-owned native check\n")
        policy_file = project / ".github/release.json"
        policy_file.write_text(policy_file.read_text().replace(
            '"stage_command": []', '"stage_command": ["python", "scripts/stage.py"]'
        ))
        self.helper.commit_repository(project, "project-owned extensions")
        result = self.helper.update_versioned_project(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        jobs = yaml.safe_load(self.workflow(project, "rust").read_text())["jobs"]
        self.assertEqual(jobs["rust-quality-checks"], original_job)
        self.assertIn("native-pr-checks", jobs)
        self.assertEqual(script.read_text(), "# project-owned native check\n")
        policy = json.loads(policy_file.read_text())["publication"]["rust"]
        self.assertEqual(policy["stage_command"], ["python", "scripts/stage.py"])
        self.assertEqual(policy["targets"], list(TARGETS))
        self.assertFalse(list(project.rglob("*.rej")))
