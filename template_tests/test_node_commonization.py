"""Exercise the common Node package and Vitest settings through Copier."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_template_policy import CHECKER, git, record

ROOT = Path(__file__).resolve().parents[1]
CHROME = {"use_python": False, "use_chrome_extension": True}
TAURI = {"use_python": False, "use_tauri": True}
BROWSER = {
    "vitest_environment": "jsdom",
    "vitest_setup_files": ["./tests/setup.ts"],
    "vitest_coverage": True,
}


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
            self.assertIn('environment: "node"', (path / "vitest.config.ts").read_text())
            self.assertNotIn("setupFiles:", (path / "vitest.config.ts").read_text())
            self.assertNotIn("coverage:", (path / "vitest.config.ts").read_text())
            self.assertEqual(package["devDependencies"]["@types/node"], expected_types)
            self.assertEqual(package["devDependencies"]["vitest"], "^5.1.2")
            self.assertNotIn("jsdom", package["devDependencies"])
            self.assertNotIn("@vitest/coverage-v8", package["devDependencies"])
            self.assertNotIn("test:coverage", package["scripts"])
        for tool in ("oxlint", "oxlint-tsgolint", "prettier", "typescript", "vitest"):
            self.assertEqual(chrome_package["devDependencies"][tool],
                             tauri_package["devDependencies"][tool])
        self.assertEqual((chrome / ".node-version").read_text().strip(), "24")
        self.assertEqual((tauri / ".node-version").read_text().strip(), "26")

    def test_browser_and_coverage_are_opt_in_without_changing_the_gate(self):
        _, default = self.render("default", CHROME)
        fixture, browser = self.render("browser", CHROME | BROWSER)
        config = (fixture / "vitest.config.ts").read_text()
        self.assertEqual(browser["scripts"]["check"], default["scripts"]["check"])
        self.assertEqual(browser["scripts"]["build"], default["scripts"]["build"])
        self.assertEqual(browser["scripts"]["test:coverage"], "vitest run --coverage")
        self.assertEqual(
            browser["devDependencies"]["@vitest/coverage-v8"],
            browser["devDependencies"]["vitest"],
        )
        self.assertIn("jsdom", browser["devDependencies"])
        self.assertIn('environment: "jsdom"', config)
        self.assertIn('setupFiles: ["./tests/setup.ts"]', config)
        self.assertIn('provider: "v8"', config)
        self.assertIn('reporter: ["text", "html"]', config)
        self.assertIn('include: ["src/**/*.ts"]', config)
        self.assertIn('exclude: ["src/**/*.test.ts"]', config)
        node, coverage_only = self.render("node-coverage", CHROME | {"vitest_coverage": True})
        self.assertIn("coverage:", (node / "vitest.config.ts").read_text())
        self.assertNotIn("jsdom", coverage_only["devDependencies"])
        _, dom_only = self.render("dom-only", CHROME | {"vitest_environment": "jsdom"})
        self.assertNotIn("@vitest/coverage-v8", dom_only["devDependencies"])

    def test_setup_files_must_be_relative_source_paths(self):
        for index, value in enumerate((
            "./tests/setup.ts", {"file": "tests/setup.ts"}, ["../outside.ts"],
            ["/outside.ts"], ["tests/../outside.ts"], [False], ["tests/setup.json"],
        )):
            with self.subTest(value=value):
                output = self.render(
                    f"invalid-{index}", CHROME | {"vitest_setup_files": value}, check=False,
                )
                self.assertIn("Vitestの初期化ファイルは", output)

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

    def test_policy_allows_declarations_but_rejects_rewritten_shared_settings(self):
        canonical = self.root / "template"
        git(self.root, "clone", "--quiet", "--no-local", str(ROOT), str(canonical))
        inputs = CHROME | {"use_repo_template_policy": True}
        base, _ = self.render("base", inputs, template=canonical)
        emitted, browser = self.render("declared", inputs | BROWSER, template=canonical)
        for path in (base, emitted):
            answers = path / ".copier-answers.yml"
            answers.write_text(answers.read_text().replace(
                str(canonical), "gh:mizucopo/repo-template"
            ))
        git(base, "init", "--quiet")
        record(base, "Generated default")
        candidate = self.root / "candidate"
        git(self.root, "clone", "--quiet", str(base), str(candidate))
        for name in (".copier-answers.yml", "vitest.config.ts"):
            shutil.copyfile(emitted / name, candidate / name)
        browser.setdefault("dependencies", {})["project-runtime"] = "1.0.0"
        browser["scripts"]["precheck"] = "npm run notices:check"
        browser["scripts"]["notices:check"] = "node scripts/check-notices.mjs"
        (candidate / "package.json").write_text(json.dumps(browser))
        record(candidate, "Declare supported profile; keep product logic local")

        def check(success, message):
            result = subprocess.run(
                [sys.executable, "-I", str(base / CHECKER), "--base", str(base),
                 "--head", str(candidate), "--template", str(canonical),
                 "--head-commit", git(candidate, "rev-parse", "HEAD").strip()],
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
