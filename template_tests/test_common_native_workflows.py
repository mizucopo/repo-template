"""Native workflow generation and immutable artifact publication regressions."""

import json
import os
import platform
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import yaml

from template_tests import test_template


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

    def test_rust_quality_gate_discovers_sidecar_tests_at_runtime(self):
        root = self.copy("use_rust=true")
        path, doc = self.workflow(root, "rust-quality-checks")
        self.assertNotIn("ffmpeg", path.read_text())
        gate = doc["jobs"]["rust-quality-checks"]["steps"][-1]["run"]
        self.assertEqual(gate.splitlines()[:4], [
            "cargo fmt --all --check",
            "cargo clippy --locked --all-targets --all-features -- -D warnings",
            "cargo test --locked --all-targets --all-features",
            "cargo build --release --locked",
        ])

        def run_gate():
            return subprocess.run(
                ["bash", "-ec", "cargo() { true; }\n" + gate], cwd=root,
                capture_output=True, text=True,
            )

        self.assertEqual(run_gate().returncode, 0)
        tests = root / "tests"
        tests.mkdir(exist_ok=True)
        (tests / "release_smoke.py").write_text("raise RuntimeError('not a unittest')\n")
        self.assertEqual(run_gate().returncode, 0)
        (tests / "test_sidecar.py").write_text(
            "import unittest\nclass Example(unittest.TestCase):\n"
            "    def test_example(self): self.fail('sidecar detected')\n"
        )
        failed = run_gate()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("sidecar detected", failed.stderr)
        self.lint(path)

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

    def test_verified_release_creation_specifies_the_prepared_target(self):
        from test_release import m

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
            result = m.create_release(
                gh, {"release_tag": "1.0.0", "is_prerelease": False}, target_sha=commit,
            )
        self.assertEqual(result, 42)

    def test_packaged_pr_preserves_locked_gates_and_runs_product_check(self):
        target = {
            ("Linux", "x86_64"): "x86_64-unknown-linux-gnu",
            ("Darwin", "arm64"): "aarch64-apple-darwin",
        }.get((platform.system(), platform.machine().lower()))
        if not target or not shutil.which("cargo"):
            self.skipTest("No supported native fixture on this runner")
        root = self.copy("use_rust=true")
        path, workflow = self.workflow(root, "rust-quality-checks")
        jobs = workflow["jobs"]
        self.assertEqual(set(jobs), {"rust-quality-checks", "native-pr-checks"})
        text = path.read_text()
        self.assertIn("cargo clippy --locked --all-targets --all-features", text)
        self.assertIn("cargo test --locked --all-targets --all-features", text)
        self.assertEqual(text.count("cargo build --release --locked"), 1)
        self.assertIn("matrix.target != 'x86_64-unknown-linux-gnu'", text)
        self.assertIn("hashFiles('tests/release_smoke.py')", text)
        self.lint(path)
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests/release_smoke.py").write_text("""import argparse, json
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
        command = [sys.executable, "-I", str(root / ".github/scripts/rust-native-pr.py")]
        subprocess.run(command, cwd=root, env=environment, check=True, capture_output=True)
        self.assertTrue((output / f"rust-release-{target}" / "manifest.json").is_file())
        (root / "tests/release_smoke.py").write_text("raise SystemExit('Product smoke failed')\n")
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
