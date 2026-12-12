"""Regression tests for shared Python tooling and project-owned TOML values."""

import tomllib
import unittest
from pathlib import Path

from template_tests import test_template
import yaml


PYPROJECT_TEMPLATE = "{% if use_python %}pyproject.toml{% endif %}.jinja"


class PythonPyprojectProfileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)

    def render(self, *answers: str) -> Path:
        result, root = self.helper.copy_template("use_python=true", *answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        return root

    @staticmethod
    def manifest(root: Path) -> dict:
        return tomllib.loads((root / "pyproject.toml").read_text())

    def test_common_development_tools_are_independent_of_legacy_stubs(self) -> None:
        baseline = self.manifest(self.render())
        minimal = self.manifest(
            self.render("python_include_legacy_stub_dependencies=false")
        )
        self.assertEqual(
            [
                requirement
                for requirement in baseline["dependency-groups"]["dev"]
                if not requirement.startswith(
                    ("python-decouple-stubs", "types-requests")
                )
            ],
            minimal["dependency-groups"]["dev"],
        )
        self.assertEqual(minimal["tool"], baseline["tool"])
        self.assertEqual(len(baseline["dependency-groups"]["dev"]), 8)
        self.assertEqual(len(minimal["dependency-groups"]["dev"]), 6)

    def test_mypy_import_root_is_configurable(self) -> None:
        flat = self.manifest(self.render())
        qualified_root = self.render("python_mypy_import_root=repository")
        qualified = self.manifest(qualified_root)
        self.assertEqual(flat["tool"]["mypy"]["mypy_path"], "src:stubs")
        self.assertEqual(qualified["tool"]["mypy"]["mypy_path"], ".:stubs")
        self.assertEqual(
            yaml.safe_load((qualified_root / ".copier-answers.yml").read_text())[
                "python_mypy_import_root"
            ],
            "repository",
        )

    def customize_project(self, root: Path, editable: bool) -> None:
        manifest = root / "pyproject.toml"
        text = manifest.read_text()
        text = text.replace(
            'version = "0.1.0"', 'version = "1.2.3"\nreadme = "README.md"'
        )
        text = text.replace(
            "dependencies = [\n]", 'dependencies = ["typing-extensions"]'
        )
        text = text.replace(
            "[dependency-groups]\ndev = [",
            '[dependency-groups]\ndev = [\n    "packaging>=24",',
        )
        if editable:
            (root / "src/__init__.py").write_text("")
            text = text.replace(
                "[tool.uv]\n",
                '[build-system]\nrequires = ["hatchling"]\n'
                'build-backend = "hatchling.build"\n\n'
                '[tool.hatch.build.targets.wheel]\npackages = ["src"]\n\n'
                "[tool.uv]\n",
            )
        manifest.write_text(text)
        (root / "README.md").write_text("# Local project documentation\n")
        (root / "src/calc.py").write_text("def answer() -> int:\n    return 42\n")
        module = "src.calc" if editable else "calc"
        (root / "tests/test_calc.py").write_text(
            f"from {module} import answer\n\n\ndef test_answer() -> None:\n"
            "    assert answer() == 42\n"
        )

    def test_existing_python_applications_keep_local_values_on_update(self) -> None:
        profiles = {
            "editable": (
                "python_application_editable=true",
                "python_mypy_import_root=repository",
                "python_include_legacy_stub_dependencies=false",
            ),
            "flat": (
                "use_docker=true",
                "python_mypy_explicit_package_bases=false",
                "python_mypy_import_root=src",
                "python_pytest_coverage_minimum=80",
            ),
        }
        for profile, options in profiles.items():
            with self.subTest(profile=profile):
                template = self.helper.copy_template_repository()
                config = template / "copier.yml"
                current_config = config.read_text()
                # Reproduce the answer saved by the previous Python template.
                config.write_text(
                    current_config
                    + '\npython_project_kind:\n  when: "{{ use_python }}"\n'
                    + "  default: application\n"
                )
                self.helper.commit_repository(template, "initial Python template")
                root = self.helper.create_versioned_project(
                    template, "use_python=true", *options
                )
                answers_path = root / ".copier-answers.yml"
                self.assertEqual(
                    yaml.safe_load(answers_path.read_text())["python_project_kind"],
                    "application",
                )
                self.customize_project(root, editable=profile == "editable")

                locked = self.helper.run_process(["uv", "lock"], root)
                self.assertEqual(locked.returncode, 0, locked.stdout)
                lockfile = (root / "uv.lock").read_bytes()
                before = self.manifest(root)
                preserved_files = ("src/calc.py", "tests/test_calc.py", "README.md")
                contents = {path: (root / path).read_bytes() for path in preserved_files}
                self.helper.commit_repository(root, "project manifest and lockfile")

                config.write_text(current_config)
                source = template / "template" / PYPROJECT_TEMPLATE
                source.write_text(
                    source.read_text().replace("line-length = 88", "line-length = 100")
                )
                self.helper.commit_repository(template, "shared Ruff update")

                updated = self.helper.update_versioned_project(root)
                self.assertEqual(updated.returncode, 0, updated.stdout)
                answers = yaml.safe_load(answers_path.read_text())
                self.assertNotIn("python_project_kind", answers)
                self.assertNotIn("python_package_name", answers)
                for path, expected in contents.items():
                    self.assertEqual((root / path).read_bytes(), expected, path)
                after = self.manifest(root)
                self.assertEqual(after["tool"]["ruff"]["line-length"], 100)
                before["tool"]["ruff"]["line-length"] = 100
                self.assertEqual(before, after)
                self.assertEqual((root / "uv.lock").read_bytes(), lockfile)

                checked = self.helper.run_process(
                    ["uv", "run", "--frozen", "task", "check"], root
                )
                self.assertEqual(checked.returncode, 0, checked.stdout)
                if profile == "flat":
                    self.assertIn("Total coverage:", checked.stdout)
