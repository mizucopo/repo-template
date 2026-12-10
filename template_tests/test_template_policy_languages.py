"""Exercise the generated checker against rendered language profiles."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_template_policy import CHECKER, REPO, git, record

CANONICAL_SOURCE = "git@github.com:mizucopo/repo-template.git"
WORKFLOWS = ".github/workflows"
CHROME_DISTRIBUTION = (
    f"{WORKFLOWS}/chrome-extension-quality-checks.yml",
    f"{WORKFLOWS}/chrome-extension-release.yml",
)
RUST_DISTRIBUTION = (
    f"{WORKFLOWS}/rust-quality-checks.yml",
    f"{WORKFLOWS}/release.yml",
    ".github/scripts/rust-verified-distribution.py",
)
VERIFIED_RUST = (
    "use_rust=true", "use_gh_actions_release=true", "rust_quality_locked=true",
    'rust_verified_distribution={"license_check":"scripts/check-license.sh"}',
)
TARGETS = (
    "[x86_64-unknown-linux-gnu, x86_64-pc-windows-msvc, "
    "aarch64-pc-windows-msvc, aarch64-apple-darwin]"
)
TAURI_DISTRIBUTION = (
    "use_tauri=true", "use_gh_actions_tauri_build=true", "use_gh_actions_native_pr=true",
    "tauri_native_pr_distribution=true", "tauri_distribution_smoke=true",
    "use_native_pr_hook=true", "tauri_release_native_hook=true",
    f"tauri_release_targets={TARGETS}", f"tauri_native_pr_targets={TARGETS}",
)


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

    def verify(self, base, head, *failures):
        result = self.run_command(
            sys.executable, str(base / CHECKER), "--base", str(base),
            "--head", str(head), "--template", str(self.canonical),
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, int(bool(failures)), output)
        for failure in failures:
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
        chrome = self.project(
            "chrome", "use_chrome_extension=true", "use_gh_actions_chrome_extension_release=true",
        )
        cli = self.project("verified-cli", *VERIFIED_RUST)
        tauri = self.project("tauri", *TAURI_DISTRIBUTION)
        pyproject = next(self.canonical.glob("*pyproject.toml*"))
        pyproject.write_text(pyproject.read_text().replace('"ruff>=0.16.2"', '"ruff>=0.17.0"'))
        tsconfig = next(self.canonical.glob("*tsconfig.json*"))
        tsconfig.write_text(tsconfig.read_text().replace('"target": "ES2022"', '"target": "ES2024"'))
        verified_script = next(self.canonical.glob(".github/*/rust-verified-distribution.py*"))
        marker = "# Canonical Rust distribution update"
        verified_script.write_text(verified_script.read_text() + f"\n{marker}\n")
        record(self.canonical, "Revise shared template files at the source")
        revision = git(self.canonical, "rev-parse", "HEAD").strip()

        for (base, head), paths, changed, updated in (
            (python, (), "pyproject.toml", '"ruff>=0.17.0"'),
            (chrome, CHROME_DISTRIBUTION, "tsconfig.json", '"target": "ES2024"'),
            (cli, RUST_DISTRIBUTION[:2], RUST_DISTRIBUTION[2], marker),
            (tauri, (
                f"{WORKFLOWS}/tauri-quality-checks.yml", f"{WORKFLOWS}/tauri-build.yml",
                f"{WORKFLOWS}/tauri-release-monitor.yml", ".github/release.json",
            ), "tsconfig.json", '"target": "ES2024"'),
        ):
            with self.subTest(profile=base.name):
                self.copier(
                    "update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref",
                    revision, cwd=head,
                )
                self.assertIn(updated, (head / changed).read_text())
                for path in paths:
                    self.assertEqual((head / path).read_bytes(), (base / path).read_bytes())
                record(head, "Apply a regular Copier update")
                self.verify(base, head)

    def test_switching_to_tauri_cannot_remove_managed_files(self):
        chrome = self.project(
            "chrome", "use_chrome_extension=true", "use_gh_actions_chrome_extension_release=true",
        )
        cli = self.project("verified-cli", *VERIFIED_RUST, f"rust_release_targets={TARGETS}")
        original_revision = git(self.canonical, "rev-parse", "HEAD").strip()
        workflow = next((self.canonical / WORKFLOWS).glob("*tauri-quality-checks*"))
        workflow.write_text(workflow.read_text() + "\n# Canonical revision update\n")
        record(self.canonical, "Revise Tauri quality checks at the source")
        updated_revision = git(self.canonical, "rev-parse", "HEAD").strip()

        for (base, head), retired, answers, key in (
            (chrome, CHROME_DISTRIBUTION, (
                "use_chrome_extension=false", "use_gh_actions_chrome_extension_release=false",
            ), "package.json:devDependencies.@types/chrome"),
            (cli, RUST_DISTRIBUTION, (
                "use_rust=false", "use_gh_actions_release=false", "rust_verified_distribution={}",
            ), "Cargo.toml:package.edition"),
        ):
            original = git(head, "rev-parse", "HEAD").strip()
            arguments = [part for answer in (*answers, *TAURI_DISTRIBUTION) for part in ("-d", answer)]
            for revision in (original_revision, updated_revision):
                with self.subTest(profile=base.name, same_revision=revision == original_revision):
                    self.copier(
                        "update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref",
                        revision, *arguments, cwd=head,
                    )
                    for path in retired:
                        self.assertTrue((base / path).is_file())
                        self.assertFalse((head / path).exists())
                    self.assertTrue((head / WORKFLOWS / "tauri-build.yml").is_file())
                    record(head, "Replace the existing distribution with Tauri")
                    self.verify(base, head, *retired, key)
                    git(head, "reset", "--hard", original)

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
