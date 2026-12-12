"""OS-specific credential contracts and retirement scheduling."""

import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from template_tests import test_template


WINDOWS_TESTS = {
    "windows_oversize_preserves_existing_values",
    "windows_partial_write_failure_keeps_legacy",
    "windows_migration_oversize_preserves_legacy",
    "windows_later_readback_failure_keeps_every_legacy_value",
}


class TauriCredentialContractTest(unittest.TestCase):
    def render(self, *answers):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        return fixture.copy_template(*answers)

    def test_opt_in_and_unrelated_projects(self):
        cases = (
            (("use_tauri=true",), False, False),
            (("use_python=true",), False, False),
            (("use_tauri=true", "tauri_credential_contract=true"), True, False),
            (("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_legacy_migration=true"), True, True),
            (("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_retired_cleanup=true"), True, False),
            (("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_legacy_migration=true", "tauri_credential_retired_cleanup=true"), True, True),
            (("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_legacy_migration=true", "tauri_credential_allow_legacy_race=true"), True, True),
        )
        for answers, enabled, migration in cases:
            with self.subTest(answers=answers):
                result, project = self.render(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)
                paths = (
                    ".github/scripts/check-credential-contract.py",
                    "src-tauri/tests/credential_store_contract.rs",
                    "src-tauri/src/credential_retirement.rs",
                    "docs/tauri-credentials.md",
                )
                for path in paths:
                    self.assertEqual((project / path).exists(), enabled, path)
                saved_answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
                if enabled:
                    self.assertEqual(saved_answers["tauri_credential_contract_platforms"], ["macos", "linux", "windows"])
                else:
                    self.assertNotIn("tauri_credential_contract_platforms", saved_answers)
                if "use_tauri=true" in answers:
                    workflow = (project / ".github/workflows/tauri-quality-checks.yml").read_text()
                    self.assertEqual("python3 .github/scripts/check-credential-contract.py" in workflow, enabled)
                    self.assertIn("runs-on: ubuntu-latest", workflow)
                if enabled:
                    contract = project / paths[1]
                    guard = project / paths[0]
                    self.assertEqual("failed_migration_preserves_all_legacy_values" in contract.read_text(), migration)
                    self.assertEqual("failed_migration_preserves_all_legacy_values" in guard.read_text(), migration)
                    retired = "tauri_credential_retired_cleanup=true" in answers
                    self.assertEqual("retired_cleanup_failure_is_retryable" in contract.read_text(), retired)
                    self.assertEqual("retired_cleanup_failure_is_retryable" in guard.read_text(), retired)
                    if shutil.which("rustfmt"):
                        subprocess.run(["rustfmt", "--edition", "2024", "--check", str(contract),
                                        str(contract.parent / "credential_contract/adapter.rs"),
                                        str(project / paths[2])], check=True)

    def test_invalid_contract_platforms_are_rejected(self):
        for platforms in ("[]", "[android]"):
            with self.subTest(platforms=platforms):
                result, _ = self.render("use_tauri=true", "tauri_credential_contract=true",
                                        f"tauri_credential_contract_platforms={platforms}")
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_guard_rejects_each_missing_test_and_failure(self):
        for selection, count, windows_tests in (
            ((), 32, WINDOWS_TESTS),
            (("tauri_credential_contract_platforms=[macos]",), 28, set()),
        ):
            with self.subTest(selection=selection):
                self.check_guard(selection, count, windows_tests)

    def check_guard(self, selection, count, windows_tests):
        result, project = self.render("use_tauri=true", "tauri_credential_contract=true",
                                      "tauri_credential_legacy_migration=true", "tauri_credential_retired_cleanup=true",
                                      *selection)
        self.assertEqual(result.returncode, 0, result.stdout)
        script = project / ".github/scripts/check-credential-contract.py"
        tree = ast.parse(script.read_text())
        required = next(ast.literal_eval(node.value) for node in tree.body
                        if isinstance(node, ast.Assign) and any(
                            isinstance(target, ast.Name) and target.id == "REQUIRED" for target in node.targets))
        self.assertEqual(len(required), count)
        self.assertEqual(required & WINDOWS_TESTS, windows_tests)
        with tempfile.TemporaryDirectory() as tmp:
            cargo = Path(tmp) / "cargo"
            cargo.write_text('''#!/bin/sh
[ "$1" = test ] && [ "$2" = --manifest-path ] && [ -f "$3" ] || exit 23
case "$*" in
  *--list*) printf '%s\\n' "$LIST" ;;
  *--include-ignored*) exit "${TEST_EXIT:-0}" ;;
  *) exit 24 ;;
esac
''')
            cargo.chmod(0o755)
            env = {**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"]}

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

    @unittest.skipUnless(shutil.which("cargo-clippy"), "cargo clippy is required")
    def test_generated_starter_passes_clippy_without_real_store(self):
        for answers in (
            ("use_tauri=true", "tauri_credential_contract=true"),
            ("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_legacy_migration=true", "tauri_credential_retired_cleanup=true"),
            ("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_legacy_migration=true", "tauri_credential_allow_legacy_race=true"),
            ("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_legacy_migration=true", "tauri_credential_retired_cleanup=true",
             "tauri_credential_contract_platforms=[macos]"),
        ):
            with self.subTest(answers=answers):
                result, project = self.render(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    (root / "src").mkdir()
                    (root / "src/lib.rs").write_text("")
                    (root / "Cargo.toml").write_text('[package]\nname = "credential-fixture"\nversion = "0.1.0"\nedition = "2024"\n')
                    shutil.copytree(project / "src-tauri/tests", root / "tests")
                    shutil.copy(project / "src-tauri/src/credential_retirement.rs", root / "src/credential_retirement.rs")
                    result = subprocess.run(
                        ["cargo", "clippy", "--offline", "--all-targets", "--", "-D", "warnings"],
                        cwd=root, capture_output=True, text=True, env={**os.environ, "CARGO_TARGET_DIR": str(root / "target")},
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is required")
    def test_unapproved_legacy_store_access_is_rejected(self):
        for answers in ((), ("tauri_credential_legacy_migration=true",)):
            with self.subTest(answers=answers):
                result, project = self.render("use_tauri=true", "tauri_credential_contract=true", *answers)
                self.assertEqual(result.returncode, 0, result.stdout)
                source = project / "src-tauri/tests/credential_store_contract.rs"
                adapter = source.parent / "credential_contract/adapter.rs"
                fixture = (Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs").read_text()
                fixture = fixture.replace("&[Platform::Macos, Platform::Linux, Platform::Windows];", "&[Platform::Windows];")
                executable = project / "contract-test"
                test_name = "unapproved_legacy_store_is_untouched"

                def run(code):
                    adapter.write_text(code)
                    subprocess.run(["rustc", "--edition", "2024", "--test", str(source), "-o", str(executable)],
                                   check=True, capture_output=True, text=True, timeout=60)
                    return subprocess.run([str(executable), "--exact", test_name], capture_output=True, text=True, timeout=20)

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
                self.assertEqual(checked.returncode == 0, bool(answers), checked.stdout + checked.stderr)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is required")
    def test_migration_is_exercised_only_on_declared_platforms(self):
        result, project = self.render("use_tauri=true", "tauri_credential_contract=true",
                                      "tauri_credential_legacy_migration=true",
                                      "tauri_credential_contract_platforms=[macos, windows]")
        self.assertEqual(result.returncode, 0, result.stdout)
        source = project / "src-tauri/tests/credential_store_contract.rs"
        adapter = source.parent / "credential_contract/adapter.rs"
        executable = project / "contract-test"
        good = (Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs").read_text()
        all_platforms = "pub const MIGRATION_PLATFORMS: &[Platform] = &[Platform::Macos, Platform::Linux, Platform::Windows];"
        self.assertIn(all_platforms, good)

        def run(platforms):
            code = good.replace(all_platforms, f"pub const MIGRATION_PLATFORMS: &[Platform] = &[{platforms}];")
            code = code.replace('self.legacy.insert(field.into(), value.into());',
                                'assert!(MIGRATION_PLATFORMS.contains(&self.platform));\n        self.legacy.insert(field.into(), value.into());')
            adapter.write_text(code)
            subprocess.run(["rustc", "--edition", "2024", "--test", str(source), "-o", str(executable)],
                           check=True, capture_output=True, text=True, timeout=60)
            return subprocess.run([str(executable)], capture_output=True, text=True, timeout=20)

        for platforms in ("Platform::Macos, Platform::Windows", "Platform::Windows"):
            with self.subTest(platforms=platforms):
                passed = run(platforms)
                self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        for platforms in ("", "Platform::Windows, Platform::Windows", "Platform::Linux",
                          "Platform::Macos, Platform::Linux"):
            with self.subTest(invalid=platforms):
                self.assertNotEqual(run(platforms).returncode, 0)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is required")
    def test_selected_platforms_run_the_same_contract(self):
        fixture = (Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs").read_text()
        for selection, platforms, windows_tests in (
            ("[macos]", "Platform::Macos", set()),
            ("[linux, windows]", "Platform::Linux, Platform::Windows", {"windows_oversize_preserves_existing_values"}),
        ):
            with self.subTest(selection=selection):
                result, project = self.render("use_tauri=true", "tauri_credential_contract=true",
                                              f"tauri_credential_contract_platforms={selection}")
                self.assertEqual(result.returncode, 0, result.stdout)
                source = project / "src-tauri/tests/credential_store_contract.rs"
                adapter = source.parent / "credential_contract/adapter.rs"
                executable = project / "contract-test"
                if shutil.which("rustfmt"):
                    subprocess.run(["rustfmt", "--edition", "2024", "--check", str(source)], check=True)
                selected_only = fixture.replace("pub fn new(platform: Platform) -> Self {",
                                                f"pub fn new(platform: Platform) -> Self {{\n"
                                                f"        assert!([{platforms}].contains(&platform));")
                self.assertNotEqual(selected_only, fixture)

                def compile_contract(code):
                    adapter.write_text(code)
                    subprocess.run(["rustc", "--edition", "2024", "--test", str(source), "-o", str(executable)],
                                   check=True, capture_output=True, text=True, timeout=60)

                compile_contract(selected_only)
                listed = subprocess.run([str(executable), "--list"], check=True, capture_output=True, text=True, timeout=20)
                names = {line.removesuffix(": test") for line in listed.stdout.splitlines() if line.endswith(": test")}
                self.assertEqual(names & WINDOWS_TESTS, windows_tests)
                passed = subprocess.run([str(executable)], capture_output=True, text=True, timeout=20)
                self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
                wrong_layout = selected_only.replace(
                    "Platform::Macos | Platform::Linux => usize::from(!self.fields.is_empty()),",
                    "Platform::Macos | Platform::Linux => self.fields.len(),",
                )
                self.assertNotEqual(wrong_layout, selected_only)
                compile_contract(wrong_layout)
                failed = subprocess.run([str(executable), "--exact", "platform_storage_layout_and_restore"],
                                        capture_output=True, text=True, timeout=20)
                self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
                self.assertIn("platform_storage_layout_and_restore ... FAILED", failed.stdout)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is required")
    def test_explicit_legacy_race_exception_is_scoped_to_old_writer(self):
        result, project = self.render("use_tauri=true", "tauri_credential_contract=true",
                                      "tauri_credential_legacy_migration=true", "tauri_credential_allow_legacy_race=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        source = project / "src-tauri/tests/credential_store_contract.rs"
        contract = source.read_text()
        guard = (project / ".github/scripts/check-credential-contract.py").read_text()
        self.assertNotIn("concurrent_old_writer_cannot_lose_its_update", contract)
        self.assertNotIn("concurrent_old_writer_cannot_lose_its_update", guard)
        self.assertIn("migration_conflict_preserves_both_values", contract)
        self.assertNotIn("migration_during_active_old_version_keeps_legacy", contract)
        self.assertIn("concurrent_new_versions_preserve_both_updates", contract)
        self.assertIn("deleted_key_does_not_resurrect_on_retry", contract)
        self.assertIn("old_version_recreating_deleted_value_does_not_resurrect_it", contract)
        adapter = source.parent / "credential_contract/adapter.rs"
        fixture = (Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs").read_text()
        fixture = fixture.replace("if self.old_active || self.unavailable {", "if self.unavailable {")
        fixture = fixture.replace("self.legacy.insert(field, value);\n            return Err(());",
                                  "let _ = (field, value);\n            self.legacy.clear();\n            return Ok(());")
        adapter.write_text(fixture)
        executable = project / "contract-test"
        subprocess.run(["rustc", "--edition", "2024", "--test", str(source), "-o", str(executable)],
                       check=True, capture_output=True, text=True, timeout=60)
        passed = subprocess.run([str(executable)], capture_output=True, text=True, timeout=20)
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is required")
    def test_generated_contract_exercises_platforms_and_failure_paths(self):
        result, project = self.render("use_tauri=true", "tauri_credential_contract=true", "tauri_credential_legacy_migration=true", "tauri_credential_retired_cleanup=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        source = project / "src-tauri/tests/credential_store_contract.rs"
        adapter = source.parent / "credential_contract/adapter.rs"
        helper = project / "src-tauri/src/credential_retirement.rs"
        executable = project / "contract-test"

        def compile_and_run():
            subprocess.run(["rustc", "--edition", "2024", "--test", str(source), "-o", str(executable)],
                           check=True, capture_output=True, text=True, timeout=60)
            return subprocess.run([str(executable)], capture_output=True, text=True, timeout=20)

        starter = compile_and_run()
        self.assertNotEqual(starter.returncode, 0, starter.stdout)
        self.assertIn("connect the application and fake store", starter.stdout)
        good = (Path(__file__).parent / "fixtures/tauri_credentials/adapter.rs").read_text()
        helper_good = helper.read_text()
        mutations = (
            good.replace("Platform::Windows => self.fields.len(),", "Platform::Windows => usize::from(!self.fields.is_empty()),"),
            good.replace("Platform::Macos | Platform::Linux => usize::from(!self.fields.is_empty()),",
                         "Platform::Macos | Platform::Linux => self.fields.len(),"),
            good.replace("self.fields.remove(field);", "self.fields.clear();"),
            good.replace("if self.fail_readback {", "if false && self.fail_readback {"),
            good.replace("if self.old_active || self.unavailable {", "if self.unavailable {"),
            good.replace("self.deleted.insert(id);", "let _ = id;"),
            good.replace("let synchronize = true;", "let synchronize = false;"),
            good.replace("for _ in &self.legacy {", 'if self.readbacks_before_failure == Some(1) { self.legacy.remove("provider-a"); }\n        for _ in &self.legacy {'),
            good.replace("self.retired.remove(&id);", "let _ = &id;"),
            good.replace("if !self.old_active {", "if true {"),
            good.replace("Err(()) => Err(()),", "Err(()) => { self.fallback_uses += 1; Ok(fallback.into()) },"),
            good.replace(".filter(|(id, _)| id.starts_with(&prefix))", ".filter(|(_, _)| true)"),
            good.replace("self.legacy.insert(field, value);\n            return Err(());",
                         "self.legacy.insert(field, value);\n            self.legacy.clear();\n            return Ok(());"),
        )
        adapter.write_text(good)
        passed = compile_and_run()
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        safe_transfer = good.replace(
            "self.legacy.insert(field, value);\n            return Err(());",
            "self.fields.insert(field, value);\n            self.legacy.clear();\n            return Ok(());",
        )
        self.assertNotEqual(safe_transfer, good)
        adapter.write_text(safe_transfer)
        passed = compile_and_run()
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        for mutant in mutations:
            with self.subTest(mutant=mutant):
                self.assertNotEqual(mutant, good, "mutation did not alter fixture")
                adapter.write_text(mutant)
                failed = compile_and_run()
                self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        adapter.write_text(good)
        helper.write_text(helper_good.replace("u32::from(self.month - 1) + 3", "u32::from(self.month - 1) + 2"))
        self.assertNotEqual(helper.read_text(), helper_good)
        failed = compile_and_run()
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        helper.write_text(helper_good.replace(
            '|| !matches!((today_jst, deadline), (Some(today), Some(due)) if today >= due)',
            '|| false',
        ))
        self.assertNotEqual(helper.read_text(), helper_good)
        failed = compile_and_run()
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
