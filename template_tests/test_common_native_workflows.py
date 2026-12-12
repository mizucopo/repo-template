"""Native workflow generation and immutable artifact publication regressions."""

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from template_tests import test_template


NATIVE = {
    "compatibility": "linux-glibc-2.35-macos-14-static-msvc",
    "license_check": "scripts/check-licenses.sh",
    "setup_posix": "scripts/install-tools.sh",
    "setup_windows": "scripts/install-tools.ps1",
    "smoke_archive": "scripts/smoke-archive.sh",
    "verify_artifacts": "scripts/verify-product.py",
    "stage": "scripts/stage-release.sh",
    "windows_test": "runtime_windows",
    "windows_arm_repeat": {"target": "media", "name": "guard::cancel_safely"},
}
TARGETS = {
    "x86_64-unknown-linux-gnu": "ubuntu-22.04",
    "x86_64-pc-windows-msvc": "windows-latest",
    "aarch64-pc-windows-msvc": "windows-11-arm",
    "aarch64-apple-darwin": "macos-15",
}


class CommonNativeWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)

    def copy(self, *answers, ok=True):
        result, root = self.helper.copy_template(*answers)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return root

    @staticmethod
    def workflow(root, name):
        path = root / ".github/workflows" / f"{name}.yml"
        return path, yaml.safe_load(path.read_text())

    def lint(self, path):
        if shutil.which("actionlint"):
            completed = subprocess.run(
                ["actionlint", "-ignore", 'unexpected key "queue"', str(path)],
                cwd=path.parents[2], capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_cargo_defaults_and_media_sidecar_checks(self):
        standard = self.copy("use_rust=true")
        path, doc = self.workflow(standard, "rust-quality-checks")
        self.assertEqual(set(doc["jobs"]), {"rust-quality-checks", "native-pr-checks"})
        self.assertIn("cargo test --all-targets --all-features", path.read_text())
        self.assertNotIn("ffmpeg", path.read_text())
        self.assertFalse((standard / ".github/scripts/rust-verified-distribution.py").exists())
        media = self.copy(
            "use_rust=true", "rust_quality_ffmpeg=true", "rust_quality_unittest=true",
        )
        path, doc = self.workflow(media, "rust-quality-checks")
        steps = doc["jobs"]["rust-quality-checks"]["steps"]
        self.assertIn("sudo apt-get install --yes --no-install-recommends ffmpeg", steps[-2]["run"])
        self.assertIn("python3 -m unittest discover -s tests -p 'test_*.py' -v", steps[-1]["run"])
        self.assertFalse((media / "pyproject.toml").exists())
        self.lint(path)

    def test_pr_and_release_share_verified_runners_and_asset_contract(self):
        root = self.copy(
            "use_rust=true", "use_gh_actions_release=true", "rust_quality_ffmpeg=true",
            "rust_release_targets=" + json.dumps(list(TARGETS)),
            "rust_verified_distribution=" + json.dumps(NATIVE),
        )
        pr_path, pr = self.workflow(root, "rust-quality-checks")
        release_path, release = self.workflow(root, "release")
        self.assertEqual(
            set(pr["jobs"]),
            {"rust-quality-checks", "license-supplements", "distribution-build", "distribution-verify"},
        )
        pr_matrix = pr["jobs"]["distribution-build"]
        self.assertEqual(
            pr_matrix["strategy"]["matrix"]["include"],
            [{"target": target, "runner": runner} for target, runner in TARGETS.items()],
        )
        self.assertEqual(pr["permissions"], {"contents": "read"})
        self.assertNotIn("secrets.", pr_path.read_text())
        self.assertIn("cargo fmt --all --check", pr_path.read_text())
        self.assertNotIn("native-pr-checks:", pr_path.read_text())
        self.assertIn("guard::cancel_safely", pr_path.read_text())
        self.assertIn("rust-verified-distribution.py build", pr_path.read_text())
        self.assertIn("rust-verified-distribution.py verify", pr_path.read_text())
        rust_checkout = next(
            step for step in release["jobs"]["rust-builds"]["steps"]
            if step.get("uses", "").startswith("actions/checkout@")
        )
        self.assertEqual(rust_checkout["with"]["ref"], "${{ needs.prepare.outputs.release_sha }}")
        self.assertIn("rust-verified-distribution.py publish", release_path.read_text())
        self.assertIn("release.py create --verify-target-sha", release_path.read_text())
        self.assertIn("rust-verified-distribution.py published-check", release_path.read_text())
        self.assertIn("github.ref == 'refs/heads/main'", release["jobs"]["rust-builds"]["if"])
        self.assertLess(
            release_path.read_text().index("rust-verified-distribution.py verify"),
            release_path.read_text().index("      - name: Create GitHub Release"),
        )
        config = json.loads((root / ".github/release.json").read_text())["publication"]
        self.assertEqual(config["rust"]["stage_command"], ["sh", "scripts/stage-release.sh"])
        self.assertEqual(config["release_paths"], ["Cargo.toml", "Cargo.lock", ".copier-answers.yml"])
        self.assertEqual(set(release[True]), {"push", "workflow_dispatch"})
        self.lint(pr_path)
        self.lint(release_path)

    @unittest.skipUnless(shutil.which("cargo"), "Cargo is required for a native fixture")
    def test_generated_native_builder_and_aggregate_verifier(self):
        system = platform.system()
        architecture = platform.machine().lower()
        target = {
            ("Linux", "x86_64"): "x86_64-unknown-linux-gnu",
            ("Darwin", "arm64"): "aarch64-apple-darwin",
        }.get((system, architecture))
        if not target:
            self.skipTest("No supported fixture target for this runner")
        root = self.copy(
            "use_rust=true", "use_gh_actions_release=true",
            "rust_release_targets=" + json.dumps([target]),
            'rust_verified_distribution={"compatibility":"standard"}',
        )
        for args in (
            ("init",), ("add", "."), (
                "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--no-gpg-sign", "-m", "Generated fixture",
            ),
        ):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        environment = dict(os.environ)
        environment.pop("RELEASE_SHA", None)
        output = root / "fixture-artifacts"
        environment.update(RUST_RELEASE_TARGET=target, RUST_RELEASE_DIR=str(output))
        command = [
            sys.executable, "-I", str(root / ".github/scripts/rust-verified-distribution.py"),
        ]
        subprocess.run([*command, "build"], cwd=root, env=environment, check=True, capture_output=True)
        self.assertTrue((output / target / "manifest.json").is_file())
        archive = subprocess.check_output(
            [*command, "archive-path"], cwd=root, env=environment, text=True,
        ).strip()
        self.assertTrue(Path(archive).is_file())
        (output / target).rename(output / ("rust-release-" + target))
        subprocess.run([*command, "verify"], cwd=root, env=environment, check=True, capture_output=True)

    @unittest.skipUnless(shutil.which("bash"), "Bash is required for the workflow fixture")
    def test_windows_archive_path_survives_bash_capture_without_carriage_return(self):
        target = "x86_64-pc-windows-msvc"
        root = self.copy(
            "project_name=path-fixture", "project_version=1.2.3",
            "use_rust=true", "use_gh_actions_release=true",
            "rust_release_targets=" + json.dumps([target]),
            'rust_verified_distribution={"compatibility":"standard"}',
        )
        for args in (
            ("init",), ("add", "."), (
                "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--no-gpg-sign", "-m", "Generated fixture",
            ),
        ):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        output = root / "fixture archives"
        archive = output / target / "path-fixture-1.2.3-windows-x86_64.zip"
        archive.parent.mkdir(parents=True)
        archive.touch()
        env = dict(os.environ)
        env.pop("RELEASE_SHA", None)
        env.update(RUST_RELEASE_TARGET=target, RUST_RELEASE_DIR=str(output))
        translated_stdout = (
            "import runpy, sys; sys.stdout.reconfigure(newline='\\r\\n'); "
            "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
        )
        command = [
            sys.executable, "-I", "-c", translated_stdout,
            str(root / ".github/scripts/rust-verified-distribution.py"), "archive-path",
        ]
        captured = subprocess.check_output(
            ["bash", "-c", 'archive="$("$@")" && printf "%s" "$archive"', "bash", *command],
            cwd=root, env=env,
        )
        self.assertEqual(os.fsdecode(captured), str(archive))

    def test_tauri_uses_one_license_manifest_for_both_platforms(self):
        paths = ["src/assets/FONT-LICENSE.txt", "src/assets/NOTICE.md"]
        root = self.copy(
            "use_tauri=true", "use_gh_actions_tauri_build=true",
            "tauri_distribution_licenses=" + json.dumps(paths),
        )
        tauri_path, workflow = self.workflow(root, "tauri-build")
        steps = [
            step for job in workflow["jobs"].values() for step in job["steps"]
            if step.get("id") in {"windows-zip", "macos-zip"}
        ]
        self.assertEqual(len(steps), 2)
        windows, macos = steps
        for path in paths:
            self.assertIn(json.dumps(path), windows["run"])
            self.assertIn(json.dumps(Path(path).name), macos["run"])
        self.assertIn("Compress-Archive -LiteralPath $distributionFiles", windows["run"])
        self.assertIn('cmp -s "src/assets/$license" "$resource"', macos["run"])
        configuration = json.loads((root / "src-tauri/tauri.conf.json").read_text())
        self.assertEqual(configuration["bundle"]["resources"], {
            "../src/assets/FONT-LICENSE.txt": "licenses/FONT-LICENSE.txt",
            "../src/assets/NOTICE.md": "licenses/NOTICE.md",
        })
        self.lint(tauri_path)

    def test_release_build_option_is_added_to_cargo_quality_gate(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                root = self.copy(
                    "use_rust=true",
                    f"rust_quality_build_release={str(enabled).lower()}",
                )
                path, workflow = self.workflow(root, "rust-quality-checks")
                gate = next(
                    step["run"]
                    for step in workflow["jobs"]["rust-quality-checks"]["steps"]
                    if step.get("name") == "Run quality gate"
                )
                expected = [
                    "cargo fmt --all --check",
                    "cargo clippy --all-targets --all-features -- -D warnings",
                    "cargo test --all-targets --all-features",
                ]
                if enabled:
                    expected.append("cargo build --release --locked")
                self.assertEqual(gate.splitlines(), expected)
                self.lint(path)

    def test_packaged_pr_preserves_locked_gates_and_runs_product_check(self):
        target = {
            ("Linux", "x86_64"): "x86_64-unknown-linux-gnu",
            ("Darwin", "arm64"): "aarch64-apple-darwin",
        }.get((platform.system(), platform.machine().lower()))
        if not target or not shutil.which("cargo"):
            self.skipTest("No supported native fixture on this runner")
        root = self.copy(
            "use_rust=true",
            "rust_quality_locked=true", "rust_quality_build_release=true",
            "rust_release_targets=" + json.dumps([target]),
            "rust_packaged_smoke_script=tests/smoke.py",
        )
        path, workflow = self.workflow(root, "rust-quality-checks")
        jobs = workflow["jobs"]
        self.assertEqual(set(jobs), {"rust-quality-checks", "distribution-targets", "native-distribution"})
        text = path.read_text()
        self.assertIn("cargo clippy --locked --all-targets --all-features", text)
        self.assertIn("cargo test --locked --all-targets --all-features", text)
        self.assertEqual(text.count("cargo build --release --locked"), 1)
        self.assertIn("matrix.target != 'x86_64-unknown-linux-gnu'", text)
        self.assertIn("native-distribution-{0}", text)
        self.assertIn("native-distribution/${{ matrix.target }}", text)
        self.lint(path)
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests/smoke.py").write_text("""import argparse, json
from pathlib import Path
parser = argparse.ArgumentParser()
parser.add_argument('--target', required=True)
parser.add_argument('--output', required=True, type=Path)
parser.add_argument('--verify-existing', required=True, action='store_true')
args = parser.parse_args()
artifact = args.output / args.target
data = json.loads((artifact / 'manifest.json').read_text())
assert data['release_tag'] == '0.1.0' and (artifact / data['archive']).is_file()
""")
        subprocess.run(["cargo", "generate-lockfile", "--offline"], cwd=root, check=True, capture_output=True)
        for args in (
            ("init",), ("add", "."), (
                "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--no-gpg-sign", "-m", "Generated fixture",
            ),
        ):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        output = root / "native-artifacts"
        environment = dict(os.environ, NATIVE_PR_TARGET=target, NATIVE_PR_ARTIFACT_DIR=str(output))
        environment["GITHUB_OUTPUT"] = str(root / "fixture-output")
        command = [sys.executable, "-I", str(root / ".github/scripts/rust-native-pr.py")]
        subprocess.run([*command, "matrix"], cwd=root, env=environment, check=True, capture_output=True)
        selected = json.loads((root / "fixture-output").read_text().partition("=")[2])
        self.assertEqual([entry["target"] for entry in selected], [target])
        subprocess.run(command, cwd=root, env=environment, check=True, capture_output=True)
        self.assertTrue((output / target / "manifest.json").is_file())
        (root / "tests/smoke.py").write_text("raise SystemExit('Product smoke failed')\n")
        rejected = root / "rejected-artifacts"
        environment["NATIVE_PR_ARTIFACT_DIR"] = str(rejected)
        result = subprocess.run(command, cwd=root, env=environment, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(rejected.exists())

    def test_native_path_options_reject_invalid_values(self):
        for licenses in (["../LICENSE.txt"], ["assets/LICENSE.txt", "src/license.txt"]):
            with self.subTest(licenses=licenses):
                self.copy(
                    "use_tauri=true", "use_gh_actions_tauri_build=true",
                    "tauri_distribution_licenses=" + json.dumps(licenses), ok=False,
                )
        self.copy(
            "use_rust=true",
            "rust_packaged_smoke_script=release", ok=False,
        )
        for profile in ({"license_check": "scripts/../other.sh"}, {"verify_artifacts": "arbitrary"}):
            with self.subTest(profile=profile):
                self.copy(
                    "use_rust=true", "use_gh_actions_release=true",
                    "rust_verified_distribution=" + json.dumps(profile), ok=False,
                )


class VerifiedPublicationTest(unittest.TestCase):
    def setUp(self):
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)
        result, root = self.helper.copy_template(
            "use_rust=true", "use_gh_actions_release=true",
            'rust_verified_distribution={"compatibility":"standard"}',
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        spec = importlib.util.spec_from_file_location(
            "verified", root / ".github/scripts/rust-verified-distribution.py"
        )
        self.driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.driver)

    def test_placeholder_recovery_verifies_exact_bytes_before_publish(self):
        driver = self.driver
        release = {"id": 10, "draft": True}
        placeholder = {"id": 42, "state": "starter", "size": 0}
        completed = {"id": 43, "state": "uploaded", "size": 7}
        git, gh = mock.Mock(), mock.Mock()
        plan = {"release_tag": "1.0.0"}

        def flatten(_git, _plan, _sha, _source, local, _version):
            path = local / "artifact.zip"
            path.write_bytes(b"fixture")
            return {path.name: path}

        with (
            mock.patch.object(driver, "flatten", side_effect=flatten),
            mock.patch.object(driver, "release_snapshot", side_effect=[
                (release, {"artifact.zip": placeholder}),
                (release, {"artifact.zip": placeholder}),
                (release, {}),
                (release, {"artifact.zip": completed}),
                ({"id": 10, "draft": False}, {"artifact.zip": completed}),
            ]),
            mock.patch.object(driver.control, "read_rust_asset", return_value=b"fixture"),
            mock.patch.object(driver.control, "rust_asset") as upload,
            mock.patch.object(driver.control, "distribution") as publish,
        ):
            driver.publish_or_check(git, gh, plan, "0" * 40, "1.0.0", Path("."), 10, publish=True)
        gh.repo.assert_called_once_with("/releases/assets/42", method="DELETE")
        upload.assert_called_once_with(git, gh, release, plan, [])
        publish.assert_called_once_with(git, gh, plan)

    def shared_fixture(self):
        from test_rust_release import SHA, RustReleaseTest

        fixture = RustReleaseTest(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.seed_artifacts()
        gh, release, assets, content, uploads, run = fixture.github()
        release["target_commitish"] = SHA
        self.enterContext(mock.patch.object(fixture.git, "text", return_value=SHA))
        self.enterContext(mock.patch.object(self.driver.control, "run", side_effect=run))
        self.enterContext(mock.patch.dict(
            os.environ, {"RUST_RELEASE_DIR": str(fixture.artifacts)}, clear=False,
        ))

        def finish(publish=True, retained=42):
            self.driver.publish_or_check(
                fixture.git, gh, fixture.plan, SHA, "1.2.3", fixture.artifacts,
                retained, publish=publish,
            )

        return finish, gh, release, assets, content, uploads

    def test_shared_draft_lifecycle_and_immutable_publication(self):
        finish, gh, release, assets, content, uploads = self.shared_fixture()
        finish()
        self.assertFalse(release["draft"])
        self.assertEqual(len(uploads), 8)
        body = release["body"]
        for pattern in ("## Downloads", "windows-x86_64.zip", "windows-arm64.zip"):
            self.assertNotIn(pattern, body)
        finish(publish=False)
        gh.repo.reset_mock()
        finish()
        self.assertEqual(len(uploads), 8)
        self.assertFalse(any(c.kwargs.get("method") for c in gh.repo.call_args_list))
        release["draft"] = True
        del assets[-6:]
        finish()
        self.assertEqual(len(uploads), 14)
        self.assertFalse(release["draft"])

        original_release, original_assets, original_content = (
            dict(release), [dict(a) for a in assets], dict(content),
        )
        def asset_change(**value):
            assets[0].update(value)
        failures = [
            lambda: release.update(target_commitish="f" * 40),
            lambda: release.update(tag_name="2.0.0"),
            lambda: release.update(prerelease=True),
            lambda: assets.append(dict(assets[0])),
            lambda: asset_change(size=0),
            lambda: asset_change(state="new"),
            lambda: asset_change(id=-1),
            lambda: asset_change(name="unexpected.zip"),
            lambda: assets.pop(),
        ]
        for mutate in failures:
            release.update(original_release)
            assets[:] = [dict(a) for a in original_assets]
            mutate()
            gh.repo.reset_mock()
            for verify in (False, True):
                with self.assertRaises(self.driver.control.PreparationError):
                    finish(publish=verify)
            self.assertFalse(any(c.kwargs.get("method") for c in gh.repo.call_args_list))
            self.assertEqual(len(uploads), 14)
        release.update(original_release)
        assets[:] = [dict(a) for a in original_assets]
        with self.assertRaisesRegex(self.driver.control.PreparationError, "retained ID"):
            finish(retained=7)
        content[assets[0]["id"]] = b"*" * assets[0]["size"]
        with self.assertRaisesRegex(self.driver.control.PreparationError, "bytes differ"):
            finish()
        content.clear()
        content.update(original_content)

    def test_nonempty_or_undeleted_starter_never_gets_replaced(self):
        finish, gh, release, assets, _, uploads = self.shared_fixture()
        finish()
        release["draft"] = True
        assets[-1].update(state="starter", size=1)
        gh.repo.reset_mock()
        with self.assertRaises(self.driver.control.PreparationError):
            finish()
        self.assertFalse(any(c.kwargs.get("method") for c in gh.repo.call_args_list))
        assets[-1].update(size=0)
        original = gh.repo.side_effect
        gh.repo.side_effect = lambda path, **kwargs: original(path) if kwargs.get("method") == "DELETE" else original(path, **kwargs)
        with self.assertRaisesRegex(self.driver.control.PreparationError, "still contains"):
            finish()
        self.assertEqual(len(uploads), 8)
        self.assertTrue(release["draft"])

    def test_latest_stays_blocked_if_the_release_remains_a_draft(self):
        finish, gh, release, _, _, uploads = self.shared_fixture()
        original = gh.repo.side_effect

        def keep_draft(path, **kwargs):
            return original(path) if kwargs.get("method") == "PATCH" else original(path, **kwargs)

        gh.repo.side_effect = keep_draft
        with self.assertRaisesRegex(self.driver.control.PreparationError, "remains a draft"):
            finish()
        self.assertEqual(len(uploads), 8)
        self.assertTrue(release["draft"])
        with self.assertRaisesRegex(self.driver.control.PreparationError, "unpublished"):
            finish(publish=False)

    def test_verified_release_creation_specifies_the_prepared_target(self):
        commit = "1" * 40
        gh = mock.Mock()
        gh.pages.return_value = []

        def request(path, **kwargs):
            if path.startswith("/git/ref/tags/"):
                return {"ref": "refs/tags/1.0.0"}
            if path == "/releases/generate-notes":
                return {"body": "Fixture"}
            payload = kwargs["payload"]
            self.assertEqual(payload["target_commitish"], commit)
            return {
                "id": 42, "tag_name": "1.0.0", "target_commitish": commit,
                "draft": True, "prerelease": False,
            }

        gh.repo.side_effect = request
        with mock.patch.dict(os.environ, RELEASE_DRAFT="true"):
            result = self.driver.control.create_release(
                gh, {"release_tag": "1.0.0", "is_prerelease": False}, target_sha=commit,
            )
        self.assertEqual(result, 42)

    def test_existing_published_bytes_cannot_be_replaced(self):
        driver = self.driver
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "artifact.zip"
            artifact.write_bytes(b"fixture")
            with mock.patch.object(driver.control, "read_rust_asset", return_value=b"changed"):
                with self.assertRaisesRegex(driver.control.PreparationError, "bytes differ"):
                    driver.compare_assets(
                        mock.Mock(), mock.Mock(), {"draft": False},
                        {"artifact.zip": {"id": 12, "state": "uploaded", "size": 7}},
                        {"artifact.zip": artifact}, None, allow_partial=False,
                    )
