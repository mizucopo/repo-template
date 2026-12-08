"""Opt-in credential contract generation and fail-closed execution."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from template_tests import test_template


class TauriCredentialContractTest(unittest.TestCase):
    def render(self, *answers):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        return fixture.copy_template(*answers)

    def test_opt_in_and_unrelated_projects(self):
        for answers, enabled in ((('use_tauri=true',), False),
                                 (('use_python=true',), False),
                                 (('use_tauri=true', 'tauri_credential_contract=true'), True)):
            with self.subTest(answers=answers):
                result, project = self.render(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)
                script = project / '.github/scripts/check-credential-contract.py'
                contract = project / 'src-tauri/tests/credential_store_contract.rs'
                guide = project / 'docs/tauri-credentials.md'
                for path in (script, contract, guide):
                    self.assertEqual(path.exists(), enabled, str(path))
                if 'use_tauri=true' in answers:
                    workflow = (project / '.github/workflows/tauri-quality-checks.yml').read_text()
                    self.assertEqual('python3 .github/scripts/check-credential-contract.py' in workflow, enabled)
                    self.assertEqual('runs-on: ubuntu-latest' in workflow, True)
                    if enabled:
                        self.assertNotIn('failed_migration_preserves_legacy', contract.read_text())
                        self.assertNotIn('failed_migration_preserves_legacy', script.read_text())
                        if shutil.which('rustfmt'):
                            subprocess.run(['rustfmt', '--check', str(contract),
                                            str(contract.parent / 'credential_contract/adapter.rs')], check=True)

    def test_guard_rejects_missing_and_failed_tests(self):
        result, project = self.render('use_tauri=true', 'tauri_credential_contract=true', 'tauri_credential_legacy_migration=true')
        self.assertEqual(result.returncode, 0, result.stdout)
        script = project / '.github/scripts/check-credential-contract.py'
        with tempfile.TemporaryDirectory() as tmp:
            cargo = Path(tmp) / 'cargo'
            cargo.write_text('''#!/bin/sh
[ "$1" = test ] && [ "$2" = --manifest-path ] && [ -f "$3" ] || exit 23
case "$*" in
  *--list*) printf '%s\\n' "$LIST" ;;
  *) exit "${TEST_EXIT:-0}" ;;
esac
''')
            cargo.chmod(0o755)
            names = ['multiple_fields_share_one_item', 'update_and_delete_are_independent',
                     'restart_restores_fields_without_new_items', 'failed_migration_preserves_legacy']
            env = {**os.environ, 'PATH': tmp + os.pathsep + os.environ['PATH']}
            def run(lines, exit_code='0'):
                return subprocess.run([sys.executable, str(script)], cwd=project, capture_output=True,
                                      text=True, env={**env, 'LIST': '\n'.join(lines), 'TEST_EXIT': exit_code})
            listed = [name + ': test' for name in names]
            self.assertEqual(run(listed).returncode, 0)
            self.assertNotEqual(run(listed[:-1]).returncode, 0)
            self.assertNotEqual(run(listed, '1').returncode, 0)
            script.write_text(script.read_text().replace('src-tauri/Cargo.toml', 'src-taauri/Cargo.toml'))
            self.assertNotEqual(run(listed).returncode, 0)

    @unittest.skipUnless(shutil.which('rustc'), 'rustc is required')
    def test_generated_contract_executes_and_starter_fails(self):
        result, project = self.render('use_tauri=true', 'tauri_credential_contract=true', 'tauri_credential_legacy_migration=true')
        self.assertEqual(result.returncode, 0, result.stdout)
        source = project / 'src-tauri/tests/credential_store_contract.rs'
        executable = project / 'contract-test'
        subprocess.run(['rustc', '--test', str(source), '-o', str(executable)], check=True)
        run = subprocess.run([str(executable)], capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertIn('connect the application and fake store', run.stdout)

    @unittest.skipUnless(shutil.which('rustc'), 'rustc is required')
    def test_contract_detects_lost_fields_and_failed_migration_deletion(self):
        result, project = self.render('use_tauri=true', 'tauri_credential_contract=true', 'tauri_credential_legacy_migration=true')
        self.assertEqual(result.returncode, 0, result.stdout)
        source = project / 'src-tauri/tests/credential_store_contract.rs'
        adapter = source.parent / 'credential_contract/adapter.rs'
        good = (Path(__file__).parent / 'fixtures/tauri_credentials/adapter.rs').read_text()
        executable = project / 'contract-test'
        for code, expected in (
            (good, True),
            (good.replace('self.fields.remove(field);', 'self.fields.clear();'), False),
            (good.replace('self.fields.remove(field);',
                          'if field == \"provider-a\" { self.fields.clear(); }'), False),
            (good.replace('if self.fail_write {\n            return Err(());',
                          'if self.fail_write {\n            self.legacy.clear();\n            return Err(());'), False),
        ):
            with self.subTest(expected=expected, code=code):
                adapter.write_text(code)
                subprocess.run(['rustc', '--test', str(source), '-o', str(executable)], check=True)
                run = subprocess.run([str(executable)], capture_output=True, text=True)
                self.assertEqual(run.returncode == 0, expected, run.stdout + run.stderr)
