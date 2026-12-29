"""Exercise the generated checker against rendered language profiles."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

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

    def test_contribution_policy_on_copy_and_update(self):
        documents = ("CONTRIBUTING.md", ".github/pull_request_template.md")
        answers = ".copier-answers.yml"

        def read_answers(project):
            return yaml.safe_load((project / answers).read_text())

        expected = {}
        for enabled in (False, True):
            value = str(enabled).lower()
            project, _ = self.project(value, "release_type=standard", f"accept_contributions={value}")
            self.assertIs(read_answers(project)["accept_contributions"], enabled)
            expected[enabled] = [(project / path).read_text() for path in documents]
            for text in expected[enabled]:
                self.assertEqual("外部からの貢献を歓迎します" in text, enabled)
                if not enabled:
                    self.assertNotIn("外部からの", text)
                    self.assertNotIn("募集", text)
            guide, prompt = expected[enabled]
            self.assertIn("docs/agents/codex-review.md", guide)
            self.assertIn("`release:minor`", guide)
            self.assertIn("CONTRIBUTING.md#リリース分類", prompt)

        default, _ = self.project("default", "release_type=standard")
        self.assertIs(read_answers(default)["accept_contributions"], False)
        self.assertEqual([(default / path).read_text() for path in documents], expected[False])

        # Recreate a revision with neither the question nor the guidance.
        config = self.canonical / "copier.yml"
        previous = yaml.safe_load(config.read_text())
        del previous["accept_contributions"]
        config.write_text(yaml.safe_dump(previous, sort_keys=False))
        include = "{% include 'includes/contributions.md.jinja' -%}\n"
        for path in documents:
            source = self.canonical / "template" / (path + ".jinja")
            source.write_text(source.read_text().replace(include, ""))
        record(self.canonical, "Before the contribution policy")
        base, _ = self.project("legacy", "release_type=standard")
        self.assertNotIn("accept_contributions", read_answers(base))
        self.assertEqual([(base / path).read_text() for path in documents], expected[False])
        git(self.canonical, "restore", "--source=HEAD^", "copier.yml", "template")
        record(self.canonical, "Add the contribution policy")

        for step, enabled, options in (
            ("upgrade", False, ("--vcs-ref", "HEAD")),
            ("enable", True, ("--vcs-ref=:current:", "-d", "accept_contributions=true")),
            ("retain", True, ("--vcs-ref", "HEAD")),
            ("disable", False, ("--vcs-ref=:current:", "-d", "accept_contributions=false")),
        ):
            with self.subTest(step=step):
                if step == "retain":
                    config.write_text(config.read_text() + "\n# Next template revision\n")
                    record(self.canonical, "Advance the template without changing defaults")
                head = self.root / step
                git(self.root, "clone", "--quiet", str(base), str(head))
                self.copier("update", "--trust", "--defaults", *options, cwd=head)
                self.assertIs(read_answers(head)["accept_contributions"], enabled)
                self.assertEqual([(head / path).read_text() for path in documents], expected[enabled])
                record(head, f"Set contribution policy to {enabled}")
                changed = git(head, "diff", "--name-only", "HEAD^").splitlines()
                toggled = step in ("enable", "disable")
                self.assertCountEqual(changed, [answers, *documents] if toggled else [answers])
                self.verify(base, head)
                base = head

    def test_readme_guide_update_preserves_product_docs_and_contribution_policy(self):
        guide = "docs/agents/readme.md"
        skill = ".agents/skills/mzz-apply-copier-pr/SKILL.md"
        source = self.canonical / "template"
        for path in (source / "AGENTS.md.jinja", source / skill):
            path.write_text("".join(
                line for line in path.read_text().splitlines(keepends=True) if guide not in line
            ))
        (source / guide).unlink()
        record(self.canonical, "Before the README guide")
        projects = [
            self.project("gui", "use_tauri=true"),
            self.project("cli", "use_rust=true", "accept_contributions=true"),
            self.project("docker", "use_docker=true"),
        ]
        git(self.canonical, "restore", "--source=HEAD^", "template")
        record(self.canonical, "Add the README guide")

        local = {
            "README.md": b"# Product\n[Usage](docs/usage.md)\n",
            "docs/usage.md": b"![Screen](screen.svg)\n",
            "docs/screen.svg": b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>',
        }
        for base, head in projects:
            with self.subTest(project=base.name):
                for path, content in local.items():
                    (head / path).write_bytes(content)
                record(head, "Add product documentation")
                self.copier("update", "--trust", "--defaults", "--vcs-ref", "HEAD", cwd=head)
                self.assertIn(f"]({guide})", (head / "AGENTS.md").read_text())
                for path in (guide, skill):
                    self.assertEqual((head / path).read_bytes(), (source / path).read_bytes())
                for path, content in local.items():
                    self.assertEqual((head / path).read_bytes(), content)
                answers = yaml.safe_load((head / ".copier-answers.yml").read_text())
                self.assertIs(answers["accept_contributions"], base.name == "cli")
                record(head, "Install the README guide")
                self.assertCountEqual(git(head, "diff", "--name-only", "HEAD^").splitlines(),
                                      [".copier-answers.yml", "AGENTS.md", guide, skill])
                self.verify(base, head)

    def test_copier_installs_and_updates_only_the_shared_skill_files(self):
        skills = Path(".agents/skills")
        source = self.canonical / "template" / skills
        saved = self.root / "skills"
        source.rename(saved)
        guide = self.canonical / "template/docs/agents/skills.md"
        guide.rename(self.root / "skills.md")
        record(self.canonical, "Before shared skills")
        base, head = self.project("consumer", "use_python=true")
        local = {
            ".codex/project.md": "Run product checks.\n",
            ".agents/skills/product/SKILL.md": "Product skill\n",
            ".agents/skills/mz-commit/local.md": "Local notes\n",
        }
        for path, content in local.items():
            (head / path).parent.mkdir(parents=True, exist_ok=True)
            (head / path).write_text(content)
        record(head, "Keep project guidance and private extensions")
        saved.rename(source)
        (self.root / "skills.md").rename(guide)
        record(self.canonical, "Distribute shared skills")

        for step in ("install", "update"):
            with self.subTest(step=step):
                if step == "update":
                    for path in source.rglob("*"):
                        if path.is_file():
                            path.write_bytes(path.read_bytes() + b"\n")
                    record(self.canonical, "Refresh the entire skill bundle")
                self.copier("update", "--trust", "--defaults", "--vcs-ref", "HEAD", cwd=head)
                self.assertFalse(list(head.rglob("*.rej")))
                self.assertEqual((head / "docs/agents/skills.md").read_bytes(), guide.read_bytes())
                for path, content in local.items():
                    self.assertEqual((head / path).read_text(), content)
                for path in (base / "docs/agents").glob("*.md"):
                    self.assertEqual((head / path.relative_to(base)).read_bytes(), path.read_bytes())
                for path in source.rglob("*"):
                    if path.is_file():
                        self.assertEqual((head / skills / path.relative_to(source)).read_bytes(),
                                         path.read_bytes())
                record(head, step)
                self.verify(base, head)
                if step == "install":
                    base = self.root / "installed"
                    git(self.root, "clone", "--quiet", str(head), str(base))

        changed = ".agents/skills/mz-commit/SKILL.md"
        missing = ".agents/skills/mz-create-pr/agents/openai.yaml"
        stale = ".agents/skills/mzz-finish-pr/references/pr-metadata.md"
        (head / changed).write_text("Override")
        (head / missing).unlink()
        (head / stale).write_bytes((base / stale).read_bytes())
        record(head, "Mix skill revisions and remove a UI file")
        self.verify(base, head, changed, missing, stale)

    def test_migration_preserves_then_allows_removing_unused_updater_settings(self):
        base, head = self.project("app", *TAURI_DISTRIBUTION)
        config = head / "src-tauri/tauri.conf.json"
        custom = json.loads(config.read_text())
        custom["plugins"] = {"updater": {"pubkey": "legacy", "endpoints": []}}
        custom["bundle"]["resources"] = {"../NOTICE.txt": "licenses/NOTICE.txt"}
        config.write_text(json.dumps(custom))
        record(head, "Keep legacy configuration for the old policy")
        self.copier("update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "HEAD", cwd=head)
        self.assertEqual(json.loads(config.read_text()), custom)
        self.verify(base, head)
        custom.pop("plugins")
        config.write_text(json.dumps(custom))
        record(head, "Remove unused configuration")
        self.verify(base, head)
        custom["bundle"]["macOS"] = {"files": {"Resources/licenses/OFL.txt": "../OFL.txt"}}
        config.write_text(json.dumps(custom))
        record(head, "Add a macOS-only license to an AppImage build")
        self.verify(base, head, "bundle.resources")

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
            '["ARG", "SIM117"]', '["ALL"]',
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

    def test_linux_runner_trial_updates_need_no_local_exception(self):
        base, head = self.project("trial", "use_python=true", "release_type=standard")
        trial = head / WORKFLOWS / "start-runner.yml"
        self.assertFalse(trial.exists())
        answers = head / ".copier-answers.yml"
        answers.write_text(answers.read_text().replace("linux_runner_trial: disabled\n", ""))
        record(head, "Existing Python project without a trial setting")
        for mode in ("disabled", "smoke", "python"):
            arguments = [] if mode == "disabled" else ["-d", f"linux_runner_trial={mode}"]
            self.copier("update", "--trust", "--skip-tasks", "--defaults", "--vcs-ref",
                        "HEAD", *arguments, cwd=head)
            self.assertEqual(trial.exists(), mode != "disabled")
            self.assertEqual((head / "docs/linux-runner-trial.md").exists(), mode != "disabled")
            dependabot = (head / ".github/dependabot.yml").read_text()
            self.assertNotIn("tailscale/github-action", dependabot)
            self.assertEqual("actions/github-script" in dependabot, mode != "disabled")
            for workflow in (base / WORKFLOWS).glob("*.yml"):
                self.assertEqual(workflow.read_bytes(), (head / WORKFLOWS / workflow.name).read_bytes())
            record(head, f"Apply trial setting {mode}")
            self.verify(base, head)

        trial.write_text(trial.read_text().replace("workflow_dispatch:", "pull_request:"))
        record(head, "Change the trial trigger downstream")
        self.verify(base, head, "start-runner.yml")

    def test_canonical_copier_update_remains_accepted(self):
        python = self.project("python", "use_python=true")
        chrome = self.project(
            "chrome", "use_chrome_extension=true", "release_type=chrome-extension",
        )
        cli = self.project("rust-cli", *RUST_CLI)
        tauri = self.project("tauri", *TAURI_DISTRIBUTION)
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
