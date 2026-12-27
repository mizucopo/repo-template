"""Render existing Python application profiles without handwritten common settings."""

import tomllib
import unittest
from pathlib import Path

from template_tests import test_template


class PythonProjectOptionsTest(unittest.TestCase):
    def setUp(self):
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)

    def render(self) -> dict:
        result, root = self.helper.copy_template("use_python=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        return tomllib.loads(Path(root, "pyproject.toml").read_text())

    def test_python_projects_share_test_settings(self):
        manifest = self.render()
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
                "markers": [
                    "unit: Unit tests",
                    "integration: Integration tests",
                    "slow: Slow tests",
                ],
            },
        )
        self.assertIn("pytest-cov>=7.1.0", manifest["dependency-groups"]["dev"])
        lint = manifest["tool"]["ruff"]["lint"]
        self.assertNotIn("pydocstyle", lint)
        self.assertEqual(lint["per-file-ignores"], {"tests/**/*.py": ["ARG", "SIM117"]})

    def test_shared_application_layout_and_dependencies(self):
        manifest = self.render()
        self.assertTrue(manifest["tool"]["uv"]["package"])
        self.assertNotIn("build-system", manifest)
        self.assertEqual(manifest["tool"]["mypy"]["mypy_path"], ".:stubs")
        self.assertNotIn("explicit_package_bases", manifest["tool"]["mypy"])
        for dependency in manifest["dependency-groups"]["dev"]:
            self.assertFalse(
                dependency.startswith(("python-decouple-stubs", "types-requests"))
            )
