"""Render existing Python application profiles without handwritten common settings."""

import tomllib
import unittest
from pathlib import Path

from template_tests import test_template


class PythonProjectOptionsTest(unittest.TestCase):
    def setUp(self):
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)

    def render(self, *answers: str) -> dict:
        result, root = self.helper.copy_template("use_python=true", *answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        return tomllib.loads(Path(root, "pyproject.toml").read_text())

    def test_defaults_keep_previous_quality_and_packaging_behavior(self):
        default = self.render()
        self.assertEqual(
            default["tool"]["pytest"]["ini_options"],
            {"pythonpath": [".", "src"], "testpaths": ["tests"]},
        )
        self.assertNotIn("pytest-cov>=7.1.0", default["dependency-groups"]["dev"])
        self.assertTrue(default["tool"]["mypy"]["explicit_package_bases"])
        self.assertFalse(default["tool"]["uv"]["package"])
        self.assertNotIn("build-system", default)
        self.assertEqual(
            default["tool"]["ruff"]["lint"]["per-file-ignores"],
            {"tests/**/*.py": ["D"]},
        )

    def test_render_existing_coverage_and_compatibility_settings(self):
        marker = 'integration: "Quotes", a \\ path and 日本語🧪'
        manifest = self.render(
            "python_mypy_explicit_package_bases=false",
            "python_pytest_coverage_minimum=80",
            "python_pytest_verbose=true",
            "python_pytest_strict_markers=true",
            "python_pytest_test_prefix_only=true",
            f"python_pytest_markers=['{marker}', 'unit']",
            "python_ruff_extra_test_ignores=[ARG, SIM117]",
        )
        self.assertEqual(
            manifest["tool"]["pytest"]["ini_options"],
            {
                "pythonpath": [".", "src"],
                "testpaths": ["tests"],
                "python_files": ["test_*.py"],
                "python_classes": ["Test*"],
                "python_functions": ["test_*"],
                "addopts": [
                    "-v",
                    "--strict-markers",
                    "--cov=src",
                    "--cov-report=term-missing",
                    "--cov-report=html:htmlcov",
                    "--cov-fail-under=80",
                ],
                "markers": [marker, "unit"],
            },
        )
        self.assertIn("pytest-cov>=7.1.0", manifest["dependency-groups"]["dev"])
        self.assertNotIn("explicit_package_bases", manifest["tool"]["mypy"])
        self.assertEqual(manifest["tool"]["mypy"]["mypy_path"], "src:stubs")
        self.assertEqual(
            manifest["tool"]["ruff"]["lint"]["per-file-ignores"],
            {"tests/**/*.py": ["D", "ARG", "SIM117"]},
        )
        self.assertFalse(manifest["tool"]["uv"]["package"])

    def test_editable_application_does_not_generate_a_new_build_backend(self):
        manifest = self.render(
            "python_application_editable=true",
            "python_mypy_import_root=repository",
        )
        self.assertTrue(manifest["tool"]["uv"]["package"])
        self.assertNotIn("build-system", manifest)
        self.assertEqual(manifest["tool"]["mypy"]["mypy_path"], ".:stubs")
        self.assertTrue(manifest["tool"]["mypy"]["explicit_package_bases"])

    def test_invalid_options_are_rejected(self):
        for answer in (
            "python_pytest_coverage_minimum=-1",
            "python_pytest_coverage_minimum=101",
            "python_pytest_markers=unit",
            "python_pytest_markers=[unit, 'unit: duplicate']",
            "python_pytest_markers=['not a marker']",
            "python_pytest_markers=[7]",
            "python_ruff_extra_test_ignores=[ALL]",
        ):
            with self.subTest(answer=answer):
                result, _ = self.helper.copy_template("use_python=true", answer)
                self.assertNotEqual(result.returncode, 0, result.stdout)
