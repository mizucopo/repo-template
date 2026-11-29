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


class TemplateLanguagePolicyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.canonical = self.root / "canonical"
        git(self.root, "clone", "--quiet", "--no-local", str(REPO), str(self.canonical))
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


if __name__ == "__main__":
    unittest.main()
