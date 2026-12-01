"""Exercise the generated checker against rendered language profiles."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_template_policy import CHECKER, POLICY, REPO, WORKFLOW, git, record

CANONICAL_SOURCE = "git@github.com:mizucopo/repo-template.git"
TAURI_QUALITY = ".github/workflows/tauri-quality-checks.yml"
TAURI_RELEASE = ".github/workflows/tauri-build.yml"
CHROME_RELEASE = ".github/workflows/chrome-extension-release.yml"


class TemplateLanguagePolicyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.canonical = self.root / "canonical"
        git(self.root, "clone", "--quiet", "--no-local", str(REPO), str(self.canonical))
        # Copier refreshes named refs in its mirror. CI checks out a detached commit.
        git(self.canonical, "switch", "-c", "canonical-fixture")
        self.env = {
            **os.environ,
            "COPIER_CACHE_DIR": str(self.root / "copier-cache"),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.{self.canonical.as_uri()}.insteadOf",
            "GIT_CONFIG_VALUE_0": CANONICAL_SOURCE,
        }

    def run_command(self, *command, cwd=None):
        return subprocess.run(
            command, cwd=cwd or self.root, capture_output=True, text=True,
            timeout=240, check=False, env=self.env,
        )

    def copier(self, *arguments, cwd=None):
        result = self.run_command(
            sys.executable, "-m", "copier", *arguments, cwd=cwd
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def project(self, name, *answers):
        base = self.root / name
        arguments = [part for answer in answers for part in ("-d", answer)]
        self.copier(
            "copy", "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "HEAD",
            "-d", "use_repo_template_policy=true", *arguments,
            str(self.canonical), str(base),
        )
        generated_answers = base / ".copier-answers.yml"
        generated_answers.write_text(
            generated_answers.read_text().replace(str(self.canonical), CANONICAL_SOURCE)
        )
        git(base, "init", "--quiet", "-b", "main")
        record(base, "Generate language policy fixture")
        head = self.root / (name + "-candidate")
        git(self.root, "clone", "--quiet", str(base), str(head))
        return base, head

    def verify(self, base, head, failure=None):
        result = self.run_command(
            sys.executable, str(base / CHECKER), "--base", str(base),
            "--head", str(head), "--template", str(self.canonical),
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, int(failure is not None), output)
        if failure:
            self.assertIn(failure, output)

    def test_typescript_shared_settings_and_project_extensions(self):
        for profile in ("tauri", "chrome_extension"):
            with self.subTest(profile=profile):
                base, head = self.project(profile, f"use_{profile}=true")
                config = head / "tsconfig.json"
                build = head / "tsconfig.build.json"
                values = json.loads(config.read_text())
                values["compilerOptions"]["types"].append("example-product-types")
                values["compilerOptions"]["paths"] = {
                    "@product/*": ["./fixtures/*"],
                }
                values["include"].append("fixtures/**/*.ts")
                content = json.dumps(values, indent=2)
                # JSONC comments and a final trailing comma do not change the
                # compiler settings, nor do JSON strings that contain /*.
                config.write_text("// Project fixtures\n" + content[:-1] + ",\n}\n")
                build_values = json.loads(build.read_text())
                build_values["exclude"].append("fixtures/**/*.ts")
                build_values.setdefault("compilerOptions", {})["outDir"] = "product-dist"
                build.write_text(json.dumps(build_values))
                record(head, "Add product-only TypeScript settings")
                self.verify(base, head)
                valid = config.read_text()

                config.write_text(valid.replace('"strict": true', '"strict": false'))
                record(head, "Change the generic TypeScript strictness baseline")
                self.verify(base, head, "tsconfig.json:compilerOptions.strict")

                config.write_text(valid.replace('"noEmit": true', '"noEmit": 1'))
                record(head, "Supply a numeric value instead of a compiler boolean")
                self.verify(base, head, "tsconfig.json:compilerOptions.noEmit")

                config.write_text(valid.replace('"node",', ""))
                record(head, "Remove a shared TypeScript type package")
                self.verify(base, head, "tsconfig.json:compilerOptions.types")

                config.write_text(valid)
                build_values["extends"] = "./product.tsconfig.json"
                if profile == "chrome_extension":
                    build_values["compilerOptions"]["sourceMap"] = False
                build.write_text(json.dumps(build_values))
                record(head, "Change shared TypeScript build configuration")
                self.verify(base, head, "tsconfig.build.json:extends")
                if profile == "chrome_extension":
                    self.verify(base, head, "tsconfig.build.json:compilerOptions.sourceMap")

    def test_python_shared_tool_identity_and_project_dependencies(self):
        base, head = self.project(
            "python", "use_python=true", "python_include_legacy_stub_dependencies=false",
        )
        config = head / "pyproject.toml"
        original = config.read_text()
        local = original.replace(
            "dependencies = [\n]", 'dependencies = [\n    "example-runtime>=1",\n]'
        ).replace(
            '    "pytest-mock>=3.15.1",',
            '    "PyTest_Mock >= 3.15.1",\n    {include-group = "Product-QA"},',
        ).replace(
            "[tool.pytest.ini_options]",
            'product_qa = ["example-coverage>=2", "types-example>=3"]\n\n'
            "[tool.pytest.ini_options]",
        )
        config.write_text(local)
        record(head, "Keep local Python runtime dependencies, coverage and stubs")
        self.verify(base, head)

        config.write_text(local.replace('"ruff>=0.16.2"', '"ruff>=0.17.0"'))
        record(head, "Change the shared Ruff requirement")
        self.verify(base, head, "pyproject.toml:dependency-groups.dev.ruff")

        config.write_text(local.replace('    "PyTest_Mock >= 3.15.1",\n', ""))
        record(head, "Remove a shared tool requirement")
        self.verify(base, head, "pyproject.toml:dependency-groups.dev.pytest-mock")

        config.write_text(local.replace(
            '"example-coverage>=2"', '"example-coverage>=2", "ruff>=0.17.0"'
        ))
        record(head, "Add a shared tool constraint through a standard group include")
        self.verify(base, head, "pyproject.toml:dependency-groups.dev.ruff")

    def test_python_optional_quality_values_use_declared_answers(self):
        base, head = self.project("python-quality", "use_python=true")
        path = head / "pyproject.toml"
        original = path.read_text()
        original_revision = git(head, "rev-parse", "HEAD").strip()
        path.write_text(original.replace(
            '    "pytest-mock>=3.15.1",',
            '    "pytest-cov>=7.1.0",\n    "pytest-mock>=3.15.1",',
        ).replace(
            'testpaths = ["tests"]',
            'testpaths = ["tests"]\naddopts = ["--cov=src"]\nmarkers = ["slow"]',
        ).replace(
            'package = false', 'package = true',
        ))
        record(head, "Attempt undeclared Python quality and packaging settings")
        self.verify(base, head, "pyproject.toml:tool.pytest.ini_options.addopts")
        self.verify(base, head, "pyproject.toml:dependency-groups.dev.pytest-cov")
        self.verify(base, head, "pyproject.toml:tool.uv.package")

        path.write_text(original.replace(
            '"tests/**/*.py" = ["D"]',
            '"tests/**/*.py" = ["D"]\n"src/adapter.py" = ["ARG001"]',
        ))
        record(head, "Retain a specific product-file exception")
        self.verify(base, head)

        git(head, "reset", "--hard", original_revision)
        self.copier(
            "update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "HEAD",
            "-d", "python_pytest_coverage_minimum=80",
            "-d", "python_pytest_strict_markers=true",
            "-d", "python_pytest_markers=[slow]",
            "-d", "python_mypy_explicit_package_bases=false",
            "-d", "python_application_editable=true",
            "-d", "python_ruff_extra_test_ignores=[ARG, SIM117]",
            cwd=head,
        )
        record(head, "Select the canonical Python profiles")
        self.verify(base, head)

    def test_canonical_copier_update_remains_accepted(self):
        python = self.project("python", "use_python=true")
        node = self.project("node", "use_tauri=true")
        pyproject = next(self.canonical.glob("*pyproject.toml*"))
        pyproject.write_text(pyproject.read_text().replace('"ruff>=0.16.2"', '"ruff>=0.17.0"'))
        tsconfig = next(self.canonical.glob("*tsconfig.json*"))
        tsconfig.write_text(tsconfig.read_text().replace('"target": "ES2022"', '"target": "ES2024"'))
        record(self.canonical, "Revise shared language tool baselines at the source")
        revision = git(self.canonical, "rev-parse", "HEAD").strip()
        for base, head in (python, node):
            with self.subTest(profile=head.name):
                self.copier(
                    "update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref",
                    revision, cwd=head,
                )
                if (head / "pyproject.toml").exists():
                    self.assertIn('"ruff>=0.17.0"', (head / "pyproject.toml").read_text())
                else:
                    self.assertIn('"target": "ES2024"', (head / "tsconfig.json").read_text())
                record(head, "Apply a regular Copier update")
                self.verify(base, head)

    def migrate_to_tauri(
        self, head, *answers, revision="HEAD", release=True, codeql=True, coverage=True, native=True,
    ):
        arguments = [part for answer in answers for part in ("-d", answer)]
        self.copier(
            "update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref", revision,
            "-d", "use_chrome_extension=false", "-d", "use_gh_actions_chrome_extension_release=false",
            "-d", "use_tauri=true", "-d", f"use_gh_actions_native_pr={str(native).lower()}",
            "-d", f"use_gh_actions_tauri_build={str(release).lower()}",
            "-d", f"use_gh_actions_codeql={str(codeql).lower()}",
            "-d", f"vitest_coverage={str(coverage).lower()}", *arguments, cwd=head,
        )
        record(head, "Apply the canonical Tauri profile")

    def test_verified_rust_cli_migrates_only_to_canonical_tauri_distribution(self):
        targets = json.dumps([
            "x86_64-unknown-linux-gnu", "x86_64-pc-windows-msvc",
            "aarch64-pc-windows-msvc", "aarch64-apple-darwin",
        ])
        retired = (
            ".github/workflows/release.yml", ".github/workflows/rust-quality-checks.yml",
            ".github/scripts/rust-verified-distribution.py",
        )
        base, head = self.project(
            "verified-cli", "use_rust=true", "use_gh_actions_release=true",
            "use_gh_actions_cargo_audit=true", "rust_quality_locked=true",
            "rust_release_targets=" + targets,
            'rust_verified_distribution={"license_check":"scripts/check-license.sh"}',
        )
        cli = git(head, "rev-parse", "HEAD").strip()
        for path in retired:
            self.assertTrue((base / path).is_file())
        (head / retired[2]).unlink()
        record(head, "Drop the product-independent CLI verification")
        self.verify(base, head, retired[2])
        git(head, "reset", "--hard", cli)

        migration_answers = (
            "use_rust=false", "use_gh_actions_release=false", "rust_verified_distribution={}",
            "tauri_native_pr_distribution=true", "tauri_distribution_smoke=true",
            "tauri_release_targets=" + targets, "tauri_native_pr_targets=" + targets,
        )
        self.migrate_to_tauri(head, *migration_answers, codeql=False, coverage=False)
        for path in retired:
            self.assertFalse((head / path).exists())
        self.verify(base, head)
        migrated = git(head, "rev-parse", "HEAD").strip()

        (head / TAURI_RELEASE).write_text((head / TAURI_RELEASE).read_text() + "\n# local edit\n")
        record(head, "Modify the canonical distribution workflow")
        self.verify(base, head, TAURI_RELEASE)
        git(head, "reset", "--hard", migrated)

        release_config = head / ".github/release.json"
        config = json.loads(release_config.read_text())
        config["publication"]["filter_release_push"] = True
        release_config.write_text(json.dumps(config))
        record(head, "Introduce a noncanonical release suppression flag")
        self.verify(base, head, ".github/release.json:publication")

        git(head, "reset", "--hard", cli)
        self.migrate_to_tauri(
            head, *migration_answers, "use_gh_actions_cargo_audit=false",
            codeql=False, coverage=False,
        )
        self.verify(base, head, ".copier-answers.yml:use_gh_actions_cargo_audit")

        git(head, "reset", "--hard", cli)
        self.migrate_to_tauri(
            head, *migration_answers[:-2], "tauri_release_targets=[aarch64-apple-darwin]",
            "tauri_native_pr_targets=" + targets, codeql=False, coverage=False,
        )
        self.verify(base, head, "every previous Rust release target")

    def test_chrome_to_tauri_migration_at_same_and_new_revisions(self):
        for update_revision in (False, True):
            with self.subTest(update_revision=update_revision):
                base, head = self.project(
                    f"profile-{update_revision}", "use_chrome_extension=true",
                    "use_gh_actions_chrome_extension_release=true", "use_gh_actions_codeql=true",
                    "vitest_coverage=true",
                )
                if update_revision:
                    workflow = next((self.canonical / ".github/workflows").glob("*tauri-quality-checks*"))
                    workflow.write_text(workflow.read_text() + "\n# Canonical revision update\n")
                    record(self.canonical, "Revise the Tauri workflow at the source")
                revision = git(self.canonical, "rev-parse", "HEAD").strip()
                self.migrate_to_tauri(head, revision=revision)
                if update_revision:
                    self.assertIn("# Canonical revision update", (head / TAURI_QUALITY).read_text())
                self.assertFalse((head / CHROME_RELEASE).exists())
                self.assertNotIn("@types/chrome", (head / "package.json").read_text())
                manifest = head / "package.json"
                values = json.loads(manifest.read_text())
                values["dependencies"]["example-product-dependency"] = "^1.0.0"
                manifest.write_text(json.dumps(values))
                record(head, "Keep an app-specific dependency in the Tauri migration")
                self.verify(base, head)

    def test_chrome_to_tauri_migration_requires_canonical_replacements(self):
        base, head = self.project(
            "migration", "use_chrome_extension=true", "use_gh_actions_chrome_extension_release=true",
            "use_gh_actions_codeql=true", "vitest_coverage=true",
        )
        original = git(head, "rev-parse", "HEAD").strip()
        self.migrate_to_tauri(head, "tauri_release_commit=tag")
        migrated = git(head, "rev-parse", "HEAD").strip()
        for name in (
            TAURI_QUALITY, TAURI_RELEASE, WORKFLOW, ".github/workflows/release-classification.yml",
            "src-tauri/Cargo.toml", "tsconfig.build.json", ".github/release.json",
        ):
            with self.subTest(missing=name):
                (head / name).unlink()
                record(head, f"Omit {name}")
                self.verify(base, head, name)
                git(head, "reset", "--hard", migrated)

        for name in (TAURI_QUALITY, TAURI_RELEASE, WORKFLOW, ".github/workflows/release-classification.yml"):
            with self.subTest(modified=name):
                path = head / name
                path.write_text(path.read_text() + "\n# Downstream alteration\n")
                record(head, f"Alter {name}")
                self.verify(base, head, name)
                git(head, "reset", "--hard", migrated)

        for name, failure in (
            ("tsconfig.json", "tsconfig.json:compilerOptions.moduleResolution"),
            ("package.json", "package.json:scripts.build"),
            (".github/release.json", ".github/release.json:version.sources"),
            (CHROME_RELEASE, CHROME_RELEASE),
        ):
            with self.subTest(retained=name):
                shutil.copyfile(base / name, head / name)
                record(head, f"Retain the old {name} instead of applying the Tauri profile")
                self.verify(base, head, failure)
                git(head, "reset", "--hard", migrated)

        tauri_config = head / "src-tauri/tauri.conf.json"
        values = json.loads(tauri_config.read_text())
        del values["build"]["frontendDist"]
        del values["version"]
        tauri_config.write_text(json.dumps(values))
        record(head, "Omit the Tauri frontend build directory and version field")
        self.verify(base, head, "src-tauri/tauri.conf.json:build.frontendDist")
        self.verify(base, head, "src-tauri/tauri.conf.json:version")
        git(head, "reset", "--hard", migrated)

        release = head / ".github/release.json"
        values = json.loads(release.read_text())
        values["publication"]["tauri_tag_numbering"] = 1
        release.write_text(json.dumps(values))
        record(head, "Supply a number instead of a release boolean")
        self.verify(base, head, ".github/release.json:publication.tauri_tag_numbering")
        git(head, "reset", "--hard", migrated)

        (head / POLICY).write_text(json.dumps({
            "local_workflows": [], "local_managed_keys": ["package.json:scripts.check"],
        }))
        record(head, "Add a downstream exception as part of the migration")
        self.verify(base, head, "new downstream exceptions are not allowed")

        for option, failure in (
            ("release", TAURI_RELEASE), ("codeql", "use_gh_actions_codeql"),
            ("coverage", "vitest_coverage"),
        ):
            with self.subTest(disabled=option):
                git(head, "reset", "--hard", original)
                self.migrate_to_tauri(head, **{option: False})
                self.verify(base, head, failure)

    def test_chrome_without_distribution_can_migrate_to_tauri_without_distribution(self):
        base, head = self.project("quality-only", "use_chrome_extension=true")
        self.migrate_to_tauri(head, release=False, codeql=False, coverage=False)
        self.verify(base, head)

    def test_chrome_release_workflow_still_requires_tauri_distribution_if_old_answer_drifted(self):
        base, head = self.project(
            "release-answer-drift", "use_chrome_extension=true", "use_gh_actions_chrome_extension_release=true",
        )
        answers = base / ".copier-answers.yml"
        answers.write_text(answers.read_text().replace(
            "use_gh_actions_chrome_extension_release: true", "use_gh_actions_chrome_extension_release: false",
        ))
        self.assertTrue((base / CHROME_RELEASE).exists())
        record(base, "Change the answer while the Chrome release workflow remains active")
        self.migrate_to_tauri(head, release=False, codeql=False, coverage=False)
        self.verify(base, head, TAURI_RELEASE)

    def test_chrome_to_tauri_migration_preserves_checks_inside_continuing_workflows(self):
        base, head = self.project(
            "shared-checks", "use_chrome_extension=true", "use_rust=true",
            "rust_quality_unittest=true", "use_gh_actions_codeql=true",
            "codeql_languages=[actions, javascript-typescript]",
        )
        self.migrate_to_tauri(
            head, "rust_quality_unittest=false", "codeql_languages=[actions]",
            native=False, release=False, coverage=False,
        )
        self.verify(base, head, ".copier-answers.yml:rust_quality_unittest")
        self.verify(base, head, ".copier-answers.yml:codeql_languages")

    def test_disabling_chrome_without_selecting_tauri_is_still_rejected(self):
        base, head = self.project("disable-chrome", "use_chrome_extension=true")
        self.copier(
            "update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "HEAD",
            "-d", "use_chrome_extension=false", cwd=head,
        )
        record(head, "Disable the Chrome profile without a replacement")
        self.verify(base, head, ".github/workflows/chrome-extension-quality-checks.yml")


if __name__ == "__main__":
    unittest.main()
