"""Exercise the generated checker against rendered language profiles."""

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from template_tests.test_template_policy import CHECKER, create_canonical_template, git, record

CANONICAL_SOURCE = "git@github.com:mizucopo/repo-template.git"
WORKFLOWS = ".github/workflows"
CHROME_DISTRIBUTION = (
    f"{WORKFLOWS}/chrome-extension-quality-checks.yml",
    f"{WORKFLOWS}/chrome-extension-release.yml",
)
RUST_DISTRIBUTION = (
    f"{WORKFLOWS}/rust-quality-checks.yml",
    f"{WORKFLOWS}/release.yml",
    ".github/scripts/rust-native-pr.py",
)
RUST_CLI = ("use_rust=true", "release_type=standard")
TAURI_DISTRIBUTION = ("use_tauri=true", "release_type=tauri")


class TemplateLanguagePolicyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.canonical = self.root / "canonical"
        create_canonical_template(self.canonical)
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
            *arguments,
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
        self.assertEqual(result.returncode, 3 if failures else 0, output)
        for failure in failures:
            self.assertIn(failure, output)

    def test_updater_cannot_be_disabled_across_updates(self):
        base, head = self.project("app", *TAURI_DISTRIBUTION)
        config = head / "src-tauri/tauri.conf.json"
        answers = head / ".copier-answers.yml"
        updater = head / ".github/scripts/tauri-updater.py"
        self.verify(base, head, "plugins.updater.pubkey")
        original = config.read_bytes()
        key = base64.b64encode(b"untrusted comment: minisign public key: fixture").decode()
        custom = json.loads(original)
        custom["plugins"] = {"updater": {"pubkey": key, "endpoints": [], "requireSignedVersion": True}}
        custom["bundle"]["resources"] = {"../NOTICE.txt": "licenses/NOTICE.txt"}
        configured = json.dumps(custom).encode()
        config.write_bytes(configured)
        record(head, "Enable signed updates in the product")
        self.verify(base, head)

        def update():
            self.copier("update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "HEAD", cwd=head)

        update()
        self.assertEqual(config.read_bytes(), configured)
        self.assertTrue(updater.exists())
        self.assertNotIn(key, answers.read_text())
        self.assertEqual(git(head, "status", "--porcelain"), "")
        self.verify(base, head)
        enabled = self.root / "enabled"
        git(self.root, "clone", "--quiet", str(head), str(enabled))

        custom["bundle"]["macOS"] = {"files": {"Resources/licenses/OFL.txt": "../OFL.txt"}}
        config.write_text(json.dumps(custom))
        record(head, "Add a macOS-only license to an AppImage build")
        self.verify(enabled, head, "bundle.resources")
        custom["plugins"]["updater"].pop("requireSignedVersion")
        config.write_text(json.dumps(custom))
        record(head, "Remove the signed version check")
        self.verify(enabled, head, "requireSignedVersion")

        custom.pop("plugins")
        config.write_text(json.dumps(custom))
        record(head, "Remove the updater plugin configuration")
        self.verify(enabled, head, "plugins.updater.pubkey")
        result = self.run_command(sys.executable, "-m", "copier", "update", "--trust", "--skip-tasks",
                                  "--defaults", "--vcs-ref", "HEAD", cwd=head)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("plugins.updater.pubkey", result.stdout + result.stderr)
        self.assertNotIn("repo_template_tauri_updater_detected", answers.read_text())
        self.assertTrue(updater.exists())
        self.assertIn("TAURI_SIGNING", (head / ".github/workflows/tauri-build.yml").read_text())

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
        base, head = self.project("python", "use_python=true")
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

    def test_python_shared_quality_and_packaging_settings(self):
        base, head = self.project("python-quality", "use_python=true")
        path = head / "pyproject.toml"
        original = path.read_text()
        path.write_text(original.replace(
            '    "pytest-cov>=7.1.0",\n', "",
        ).replace(
            '"--cov-fail-under=80"', '"--cov-fail-under=50"',
        ).replace(
            '"slow: Slow tests"', '"custom"',
        ).replace(
            '["D", "ARG", "SIM117"]', '["D", "ALL"]',
        ).replace(
            'package = true', 'package = false',
        ).replace(
            'mypy_path = ".:stubs"', 'mypy_path = "src:stubs"\nexplicit_package_bases = true',
        ))
        record(head, "Attempt to change shared test and packaging settings")
        self.verify(
            base, head,
            "pyproject.toml:tool.pytest.ini_options.addopts",
            "pyproject.toml:tool.pytest.ini_options.markers",
            "pyproject.toml:dependency-groups.dev.pytest-cov",
            "pyproject.toml:tool.ruff.lint.per-file-ignores.tests/**/*.py",
            "pyproject.toml:tool.uv.package",
            "pyproject.toml:tool.mypy.mypy_path",
            "pyproject.toml:tool.mypy.explicit_package_bases",
        )

        path.write_text(original.replace(
            "[tool.ruff.lint.per-file-ignores]",
            '[tool.ruff.lint.per-file-ignores]\n"src/adapter.py" = ["ARG001"]',
        ))
        record(head, "Retain a specific product-file exception")
        self.verify(base, head)

    def test_canonical_copier_update_remains_accepted(self):
        python = self.project("python", "use_python=true")
        chrome = self.project(
            "chrome", "use_chrome_extension=true", "release_type=chrome-extension",
        )
        cli = self.project("rust-cli", *RUST_CLI)
        tauri = self.project("tauri", *TAURI_DISTRIBUTION)
        config = tauri[1] / "src-tauri/tauri.conf.json"
        settings = json.loads(config.read_text())
        settings["plugins"]["updater"]["pubkey"] = base64.b64encode(
            b"untrusted comment: minisign public key: fixture"
        ).decode()
        config.write_text(json.dumps(settings))
        record(tauri[1], "Configure the application public key")
        source = self.canonical / "template"
        pyproject = next(source.glob("*pyproject.toml*"))
        pyproject.write_text(pyproject.read_text().replace('"ruff>=0.16.2"', '"ruff>=0.17.0"'))
        tsconfig = next(source.glob("*tsconfig.json*"))
        tsconfig.write_text(tsconfig.read_text().replace('"target": "ES2022"', '"target": "ES2024"'))
        native_script = next(source.glob(".github/*/rust-native-pr.py*"))
        marker = "# Canonical Rust distribution update"
        native_script.write_text(native_script.read_text() + f"\n{marker}\n")
        record(self.canonical, "Revise shared template files at the source")
        revision = git(self.canonical, "rev-parse", "HEAD")

        for (base, head), paths, changed, updated in (
            (python, (), "pyproject.toml", '"ruff>=0.17.0"'),
            (chrome, CHROME_DISTRIBUTION, "tsconfig.json", '"target": "ES2024"'),
            (cli, RUST_DISTRIBUTION[:2], RUST_DISTRIBUTION[2], marker),
            (tauri, (
                f"{WORKFLOWS}/tauri-quality-checks.yml", f"{WORKFLOWS}/tauri-build.yml",
                f"{WORKFLOWS}/tauri-release-monitor.yml", ".github/release.json",
                ".github/scripts/tauri-licenses.py",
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
            "chrome", "use_chrome_extension=true", "release_type=chrome-extension",
        )
        cli = self.project("rust-cli", *RUST_CLI)
        original_revision = git(self.canonical, "rev-parse", "HEAD")
        workflow = next((self.canonical / "template" / WORKFLOWS).glob("*tauri-quality-checks*"))
        workflow.write_text(workflow.read_text() + "\n# Canonical revision update\n")
        record(self.canonical, "Revise Tauri quality checks at the source")
        updated_revision = git(self.canonical, "rev-parse", "HEAD")

        for (base, head), retired, answers, key in (
            (chrome, CHROME_DISTRIBUTION, (
                "use_chrome_extension=false", "release_type=none",
            ), "package.json:devDependencies.@types/chrome"),
            (cli, RUST_DISTRIBUTION, (
                "use_rust=false", "release_type=none",
            ), "Cargo.toml:package.edition"),
        ):
            original = git(head, "rev-parse", "HEAD")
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
                    config = head / "src-tauri/tauri.conf.json"
                    settings = json.loads(config.read_text())
                    settings["plugins"]["updater"]["pubkey"] = base64.b64encode(
                        b"untrusted comment: minisign public key: fixture"
                    ).decode()
                    config.write_text(json.dumps(settings))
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
