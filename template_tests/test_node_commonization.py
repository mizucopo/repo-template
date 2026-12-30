"""Exercise the common Node package and Vitest settings through Copier."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from template_tests.test_template import NPM_CACHE
from template_tests.test_template_policy import CHECKER, create_canonical_template, git, record

ROOT = Path(__file__).resolve().parents[1]
CHROME = {"use_python": False, "use_chrome_extension": True}
TAURI = {"use_python": False, "use_tauri": True}


class NodeCommonizationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def render(self, name, answers, *, template=ROOT, check=True):
        data = self.root / f"{name}.json"
        data.write_text(json.dumps(answers))
        project = self.root / name
        result = subprocess.run(
            [sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks",
             "--defaults", "--data-file", str(data), str(template), str(project)],
            text=True, capture_output=True, timeout=120,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return project, json.loads((project / "package.json").read_text())
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_default_profiles_share_node_test_and_tools(self):
        chrome, chrome_package = self.render("chrome", CHROME)
        tauri, tauri_package = self.render("tauri", TAURI | {"node_version": "26"})
        for path, package, expected_types in (
            (chrome, chrome_package, "^24.19.4"),
            (tauri, tauri_package, "^26.6.6"),
        ):
            config = (path / "vitest.config.ts").read_text()
            self.assertIn('environment: "node"', config)
            self.assertIn('globals: false', config)
            self.assertIn('provider: "v8"', config)
            self.assertIn('reporter: ["text", "html"]', config)
            self.assertIn('include: ["src/**/*.ts"]', config)
            self.assertIn('exclude: ["src/**/*.test.ts"]', config)
            answers = yaml.safe_load((path / ".copier-answers.yml").read_text())
            self.assertFalse(any(key.startswith("vitest_") for key in answers))
            dev = package["devDependencies"]
            self.assertEqual(dev["@types/node"], expected_types)
            self.assertEqual(dev["vitest"], "^5.1.2")
            self.assertNotIn("jsdom", dev)
            self.assertEqual(dev["@vitest/coverage-v8"], dev["vitest"])
            self.assertEqual(package["scripts"]["test:coverage"], "vitest run --coverage")
            self.assertNotIn("coverage", package["scripts"]["check"])
        for tool in ("oxlint", "oxlint-tsgolint", "prettier", "typescript", "vitest"):
            self.assertEqual(chrome_package["devDependencies"][tool],
                             tauri_package["devDependencies"][tool])
        self.assertEqual((chrome / ".node-version").read_text().strip(), "24")
        self.assertEqual((tauri / ".node-version").read_text().strip(), "26")
        self.assertFalse((tauri / ".github/scripts/check-content-scripts.mjs").exists())
        self.assertNotIn("content_scripts", (tauri / ".codex/languages/typescript.md").read_text())
        for path in ("src/lib/tauri-gui.ts", "src/lib/tauri-gui.css", "docs/tauri-gui.md",
                     "docs/video-playback-speed-reference.png",
                     "src/examples/tauri-gui.html", "src/examples/tauri-gui.ts"):
            self.assertTrue((tauri / path).is_file(), path)
            self.assertFalse((chrome / path).exists(), path)

    def test_legacy_node_answers_retire_without_changing_the_shared_profile(self):
        baseline, package = self.render("default", CHROME)
        for index, files in enumerate(([], ["./tests/setup.ts"], ["tests/setup.ts"])):
            with self.subTest(files=files):
                project, updated = self.render(f"legacy-{index}", CHROME | {
                    "vitest_environment": "node", "vitest_setup_files": files,
                    "vitest_coverage": bool(files),
                })
                self.assertEqual(updated, package)
                answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
                self.assertFalse(any(key.startswith("vitest_") for key in answers))
                for name in ("vitest.config.ts", ".github/dependabot.yml"):
                    self.assertEqual((project / name).read_text(), (baseline / name).read_text())

    def test_legacy_browser_or_custom_setup_requires_migration(self):
        for index, (answers, message) in enumerate((
            ({"vitest_environment": "jsdom"}, "@vitest-environment jsdom"),
            ({"vitest_setup_files": ["tests/custom.ts"]}, "tests/setup.ts"),
            ({"vitest_setup_files": ["tests/setup.ts", "tests/mocks.ts"]}, "tests/setup.ts"),
        )):
            with self.subTest(answers=answers):
                output = self.render(f"invalid-{index}", TAURI | answers, check=False)
                self.assertIn(message, output)

    def npm(self, project, *args, success=True):
        result = subprocess.run(
            ["npm", *args], cwd=project, capture_output=True, text=True,
            env={**os.environ, "npm_config_cache": str(NPM_CACHE)}, timeout=120,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, success, output)
        return output

    def test_vitest_discovers_project_setup_and_only_collects_coverage_on_request(self):
        project, _ = self.render("runtime", CHROME)
        self.npm(project, "install", "--no-audit", "--no-fund", "--ignore-scripts")
        self.npm(project, "run", "test:run")
        self.assertFalse((project / "coverage").exists())
        (project / "tests/setup.ts").write_text('process.env.APP_SETUP = "ready";\n')
        (project / "tests/setup.test.ts").write_text(
            'import { expect, test } from "vitest";\n'
            'test("setup", () => expect(process.env.APP_SETUP).toBe("ready"));\n'
        )
        self.npm(project, "run", "test:coverage")
        self.assertTrue((project / "coverage/index.html").is_file())

    def test_tauri_updater_dialog_runs_and_bundles_its_styles(self):
        project, _ = self.render("updater", TAURI | {"release_type": "tauri"})
        # Exercise the shared GUI against a rendered project without adding jsdom
        # to apps that do not already use the updater.
        shutil.copyfile(ROOT / "template_tests/fixtures/tauri-gui.test.ts",
                        project / "tests/tauri-gui.test.ts")
        self.npm(project, "install", "--no-audit", "--no-fund", "--ignore-scripts")
        self.npm(project, "run", "typecheck")
        self.npm(project, "run", "test:run", "--", "tests/updater.test.ts", "tests/tauri-gui.test.ts")
        self.npm(project, "run", "build")
        styles = (project / "dist/assets").glob("*.css")
        self.assertTrue(any("#app-update-dialog" in path.read_text() for path in styles))

    def test_tauri_gui_keyboard_and_layout_in_chrome(self):
        chrome = (shutil.which("google-chrome")
                  or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if not Path(chrome).is_file():
            self.skipTest("Google Chrome is required for native key and layout checks")
        project, _ = self.render("gui", TAURI | {"release_type": "tauri"})
        # Use the runner's Chrome. Keep browser tooling out of generated dependencies.
        self.npm(project, "install", "--no-save", "--no-audit", "--no-fund", "--ignore-scripts",
                 "playwright-core@1.63.0")
        for fixture in ("tauri-gui.mjs", "preview.webm"):
            shutil.copyfile(ROOT / "template_tests/fixtures" / fixture, project / fixture)
        subprocess.run(["node", "tauri-gui.mjs", chrome], cwd=project, check=True, timeout=60)

    def test_chrome_check_validates_only_content_scripts_after_postbuild(self):
        project, package = self.render("extension", CHROME)
        self.npm(project, "install", "--no-audit", "--no-fund", "--ignore-scripts")
        self.npm(project, "run", "check")

        # Only the product hook adds content scripts to the built manifest.
        output = self.root / "product"
        (output / "js").mkdir(parents=True)
        package["scripts"]["postbuild"] = (
            "node -e \"require('node:fs').cpSync('../product', 'dist', { recursive: true })\""
        )
        (project / "package.json").write_text(json.dumps(package))
        manifest = json.loads((project / "src/manifest.json").read_text())
        matches = ["https://example.com/*"]
        manifest["content_scripts"] = [
            {"matches": matches, "css": ["popup.css"]},
            {"matches": matches, "js": ["missing.js", "js/import.js"]},
            {"matches": matches, "js": ["js/export.js", "js/return.js", "../package.json"]},
        ]
        (output / "manifest.json").write_text(json.dumps(manifest))
        (output / "js/import.js").write_text('import "../lib/extension-title.js";\n')
        (output / "js/export.js").write_text("export {};\n")
        (output / "js/return.js").write_text("return;\n")
        errors = self.npm(project, "run", "check", success=False)
        self.assertRegex(errors, r"missing\.js.*ENOENT")
        self.assertRegex(errors, r"js/import\.js.*import")
        self.assertRegex(errors, r"js/export\.js.*export")
        self.assertRegex(errors, r"js/return\.js.*return")
        self.assertRegex(errors, r"\.\./package\.json.*inside dist/")

        # Unreferenced modules and the generated module worker and popup stay valid.
        manifest["content_scripts"][1:] = [{"matches": matches, "js": ["/js/bundle.js"]}]
        (output / "manifest.json").write_text(json.dumps(manifest))
        (output / "js/bundle.js").write_text(
            '(() => { document.documentElement.dataset.example = "Example 1"; })();\n'
        )
        self.npm(project, "run", "check")

    def test_npm_precheck_keeps_product_check_before_shared_gate(self):
        self.assertIsNotNone(shutil.which("npm"), "npm required")
        fixture, package = self.render("hooks", TAURI)
        scripts = package["scripts"]
        scripts["precheck"] = "npm run notices:check"
        expected = ["notices:check", "lint", "format:check", "typecheck", "test:run",
                    "build", "cargo:fmt", "cargo:clippy", "cargo:test"]
        for step in expected:
            scripts[step] = f"node -e \"require('node:fs').appendFileSync('steps', '{step}\\n')\""
        (fixture / "package.json").write_text(json.dumps(package))
        result = subprocess.run(["npm", "run", "check"], cwd=fixture, text=True,
                                capture_output=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((fixture / "steps").read_text().splitlines(), expected)

    def test_policy_allows_project_jsdom_but_rejects_rewritten_shared_settings(self):
        canonical = self.root / "template"
        create_canonical_template(canonical)
        base, browser = self.render("base", CHROME, template=canonical)
        answers = base / ".copier-answers.yml"
        answers.write_text(answers.read_text().replace(
            str(canonical), "gh:mizucopo/repo-template"
        ))
        git(base, "init", "--quiet")
        record(base, "Generated default")
        candidate = self.root / "candidate"
        git(self.root, "clone", "--quiet", str(base), str(candidate))
        browser["devDependencies"]["jsdom"] = "^31.0.1"
        (candidate / "tests/setup.ts").write_text("export {};\n")
        browser.setdefault("dependencies", {})["project-runtime"] = "1.0.0"
        browser["scripts"]["precheck"] = "npm run notices:check"
        browser["scripts"]["notices:check"] = "node scripts/check-notices.mjs"
        (candidate / "package.json").write_text(json.dumps(browser))
        record(candidate, "Add project dependencies and setup")

        def check(success, message):
            result = subprocess.run(
                [sys.executable, "-I", str(base / CHECKER), "--base", str(base),
                 "--head", str(candidate), "--template", str(canonical),
                 "--head-commit", git(candidate, "rev-parse", "HEAD")],
                text=True, capture_output=True, timeout=120,
                env={**os.environ, "COPIER_CACHE_DIR": str(self.root / "policy-cache")},
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode == 0, success, output)
            self.assertIn(message, output)

        check(True, "no unapproved managed changes")
        vt = candidate / "vitest.config.ts"
        vt.write_text(vt.read_text().replace("globals: false", "globals: true"))
        browser["devDependencies"]["vitest"] = "^0.0.0"
        browser["scripts"]["test:coverage"] = "echo bypass"
        (candidate / "package.json").write_text(json.dumps(browser))
        record(candidate, "Change shared config outside Copier")
        check(False, "vitest.config.ts")
        check(False, "package.json:devDependencies.vitest")
        check(False, "package.json:scripts.test:coverage")
