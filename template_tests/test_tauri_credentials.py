"""OS-specific credential storage contracts."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from template_tests import test_template


GUARD = ".github/scripts/check-credential-contract.py"
CONTRACT = "src-tauri/tests/credential_contract/contract.rs"
ADAPTER = "src-tauri/tests/credential_contract/adapter.rs"
GUIDE = "docs/tauri-credentials.md"
WORKFLOW = ".github/workflows/tauri-quality-checks.yml"
CREDENTIAL_FILES = (GUARD, CONTRACT, ADAPTER, GUIDE)
TEST_BINARY = "contract-test"
REGISTRATION = """[[test]]
name = "credential_store_contract"
path = "tests/credential_contract/contract.rs"
"""


class TauriCredentialContractTest(unittest.TestCase):
    def render(self, *answers):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        result, project = fixture.copy_template(*answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        saved = yaml.safe_load((project / ".copier-answers.yml").read_text())
        self.assertFalse(any(key.startswith("tauri_credential_") for key in saved))
        self.assertFalse((project / "src-tauri/src/credential_retirement.rs").exists())
        return project

    def test_credentials_are_required_only_for_tauri(self):
        for answers, enabled in (
            (("use_tauri=true",), True),
            (("use_rust=true",), False),
            (("use_python=true",), False),
        ):
            with self.subTest(answers=answers):
                project = self.render(*answers)
                for path in (*CREDENTIAL_FILES, WORKFLOW):
                    self.assertEqual((project / path).is_file(), enabled, path)
                if not enabled:
                    continue
                workflow = yaml.safe_load((project / WORKFLOW).read_text())
                job = workflow["jobs"]["tauri-quality-checks"]
                self.assertEqual(job["runs-on"], "ubuntu-latest")
                self.assertIn(f"python3 {GUARD}", [step.get("run") for step in job["steps"]])
                self.assertIn(
                    "[Platform::Macos, Platform::Linux, Platform::Windows]",
                    (project / CONTRACT).read_text(),
                )
                if shutil.which("rustfmt"):
                    sources = [str(project / path) for path in (CONTRACT, ADAPTER)]
                    subprocess.run(["rustfmt", "--edition", "2024", "--check", *sources], check=True)

    def test_removed_options_cannot_change_the_contract(self):
        default = self.render("use_tauri=true")
        for answers in (
            ("tauri_credential_contract=false",),
            ("tauri_credential_contract=true", "tauri_credential_contract_platforms=[macos]"),
            ("tauri_credential_legacy_migration=true", "tauri_credential_allow_legacy_race=true",
             "tauri_credential_retired_cleanup=true"),
        ):
            with self.subTest(answers=answers):
                project = self.render("use_tauri=true", *answers)
                for path in (*CREDENTIAL_FILES, WORKFLOW):
                    self.assertEqual((project / path).read_bytes(), (default / path).read_bytes(), path)

    def test_guard_rejects_each_missing_test_and_failure(self):
        project = self.render("use_tauri=true")
        script = project / GUARD
        required = runpy.run_path(str(script))["REQUIRED"]
        self.assertEqual(len(required), 8)
        self.assertIn("windows_oversize_preserves_existing_values", required)
        self.assertIn("unapproved_legacy_store_is_untouched", required)
        with tempfile.TemporaryDirectory() as tmp:
            cargo = Path(tmp) / "cargo"
            cargo.write_text('''#!/bin/sh
if [ "$1" = metadata ]; then
    printf '%s\\n' "$METADATA"
    exit 0
fi
[ "$1" = test ] && [ "$2" = --manifest-path ] && [ -f "$3" ] || exit 23
case "$*" in
  *--list*) printf '%s\\n' "$LIST" ;;
  *--include-ignored*) exit "${TEST_EXIT:-0}" ;;
  *) exit 24 ;;
esac
''')
            cargo.chmod(0o755)
            metadata = {"packages": [{
                "manifest_path": str((project / "src-tauri/Cargo.toml").resolve()),
                "dependencies": [{"name": "keyring", "kind": None}],
                "targets": [{"kind": ["test"], "name": "credential_store_contract",
                             "src_path": str((project / CONTRACT).resolve())}],
            }]}
            env = {**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"],
                   "METADATA": json.dumps(metadata)}

            def run(names, exit_code="0"):
                return subprocess.run([sys.executable, str(script)], cwd=project, capture_output=True,
                                      text=True, env={**env, "LIST": "\n".join(name + ": test" for name in names),
                                                      "TEST_EXIT": exit_code})

            self.assertEqual(run(required).returncode, 0)
            for name in required:
                with self.subTest(missing=name):
                    self.assertNotEqual(run(required - {name}).returncode, 0)
            self.assertNotEqual(run(required, "1").returncode, 0)
            script.write_text(script.read_text().replace("src-tauri/Cargo.toml", "src-taauri/Cargo.toml"))
            self.assertNotEqual(run(required).returncode, 0)

    @unittest.skipUnless(shutil.which("cargo"), "cargo is required")
    def test_storage_detection_and_cargo_discovery(self):
        project = self.render("use_tauri=true")
        crate = project / "src-tauri"
        manifest = crate / "Cargo.toml"
        (crate / "build.rs").unlink()
        (crate / "src/lib.rs").write_text("")
        (crate / "src/main.rs").unlink()
        base = '[package]\nname = "fixture"\nversion = "0.1.0"\nedition = "2024"\n'
        manifest.write_text(base)
        env = {**os.environ, "CARGO_NET_OFFLINE": "true", "CARGO_TARGET_DIR": str(project / "target")}

        def guard():
            return subprocess.run([sys.executable, GUARD], cwd=project, env=env,
                                  capture_output=True, text=True, timeout=60)

        skipped = guard()
        self.assertEqual(skipped.returncode, 0, skipped.stderr)
        self.assertIn("No credential storage", skipped.stdout)
        subprocess.run(["cargo", "test", "--manifest-path", str(manifest)], cwd=project,
                       env=env, check=True, capture_output=True, timeout=60)
        dep = project / "my-store"
        (dep / "src").mkdir(parents=True)
        (dep / "src/lib.rs").write_text("")
        (dep / "Cargo.toml").write_text(base.replace("fixture", "keyring"))
        storage = base + """[target.'cfg(windows)'.dependencies]
vault = { package = "keyring", path = "../my-store", optional = true }
"""
        manifest.write_text(storage)
        missing = guard()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("credential_store_contract", missing.stderr)
        manifest.write_text(storage + REGISTRATION)
        self.assertNotEqual(guard().returncode, 0)  # Unimplemented adapter.
        shutil.copyfile(Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs", project / ADAPTER)
        for dependencies in (storage, base):
            manifest.write_text(dependencies + REGISTRATION)
            passed = guard()
            self.assertEqual(passed.returncode, 0, passed.stderr)
            self.assertIn("8 passed", passed.stdout)
        manifest.write_text("malformed")
        self.assertNotEqual(guard().returncode, 0)

    @unittest.skipUnless(shutil.which("cargo-clippy"), "cargo clippy is required")
    def test_generated_starter_passes_clippy_without_real_store(self):
        project = self.render("use_tauri=true")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src/lib.rs").write_text("")
            (root / "Cargo.toml").write_text('[package]\nname = "credential-fixture"\nversion = "0.1.0"\nedition = "2024"\n' + REGISTRATION)
            shutil.copytree(project / "src-tauri/tests", root / "tests")
            result = subprocess.run(
                ["cargo", "clippy", "--offline", "--all-targets", "--", "-D", "warnings"],
                cwd=root, capture_output=True, text=True, env={**os.environ, "CARGO_TARGET_DIR": str(root / "target")},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def run_contract(self, project, *args):
        executable = project / TEST_BINARY
        subprocess.run(
            ["rustc", "--edition", "2024", "--test", str(project / CONTRACT), "-o", str(executable)],
            check=True, capture_output=True, text=True, timeout=60,
        )
        return subprocess.run([str(executable), *args], capture_output=True, text=True, timeout=20)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is required")
    def test_unapproved_legacy_store_access_is_rejected(self):
        project = self.render("use_tauri=true")
        adapter = project / ADAPTER
        fixture = (Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs").read_text()
        test_name = "unapproved_legacy_store_is_untouched"

        def run(code):
            adapter.write_text(code)
            return self.run_contract(project, "--exact", test_name)

        passed = run(fixture)
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        self.assertIn("1 passed", passed.stdout)
        probe = ("if self.unapproved_legacy.contains_key(field) {\n"
                 "            self.unapproved_legacy_accesses.set(self.legacy_accesses() + 1);\n"
                 "        }\n        ")
        failed = run(fixture.replace("Ok(self.fields.get(field).cloned())", probe + "Ok(self.fields.get(field).cloned())"))
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        failed = run(fixture.replace("self.fields.remove(field);", "self.fields.remove(field);\n            self.unapproved_legacy.clear();"))
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        windows_probe = fixture.replace(
            "..Self::new(platform)\n        }",
            "unapproved_legacy_accesses: Cell::new(usize::from(platform == Platform::Windows)),\n"
            "            ..Self::new(platform)\n        }",
        )
        checked = run(windows_probe)
        self.assertNotEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is required")
    def test_generated_contract_exercises_platforms_and_failure_paths(self):
        project = self.render("use_tauri=true")
        adapter = project / ADAPTER

        starter = self.run_contract(project)
        self.assertNotEqual(starter.returncode, 0, starter.stdout)
        self.assertIn("connect the application and fake store", starter.stdout)
        good = (Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs").read_text()
        mutations = (
            good.replace("Platform::Windows => self.fields.len(),", "Platform::Windows => usize::from(!self.fields.is_empty()),"),
            good.replace("Platform::Macos | Platform::Linux => usize::from(!self.fields.is_empty()),",
                         "Platform::Macos | Platform::Linux => self.fields.len(),"),
            good.replace("self.fields.remove(field);", "self.fields.clear();"),
            good.replace("let synchronize = true;", "let synchronize = false;"),
            good.replace("Err(()) => Err(()),", "Err(()) => { self.fallback_uses += 1; Ok(fallback.into()) },"),
        )
        adapter.write_text(good)
        passed = self.run_contract(project)
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        listed = subprocess.run([str(project / TEST_BINARY), "--list"], check=True, capture_output=True, text=True, timeout=20)
        names = {line.removesuffix(": test") for line in listed.stdout.splitlines() if line.endswith(": test")}
        self.assertEqual(names, runpy.run_path(str(project / GUARD))["REQUIRED"])
        for mutant in mutations:
            with self.subTest(mutant=mutant):
                self.assertNotEqual(mutant, good, "mutation did not alter fixture")
                adapter.write_text(mutant)
                failed = self.run_contract(project)
                self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
