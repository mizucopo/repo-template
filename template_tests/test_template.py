import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from enum import Enum
from io import StringIO
from pathlib import Path
from typing import NamedTuple

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from template_tests.template_source import REPO_ROOT, TEMPLATE, copy_template_source

NPM_CACHE = Path(tempfile.gettempdir()) / "repo-template-npm-cache"


COMMON_LABELS = {
    "implementation:cloud": "Issue", "implementation:local": "Issue",
    "implementation:manual": "Issue", "blocked": "Issue",
    "release:major": "PR", "release:minor": "PR", "release:patch": "PR", "dependencies": "PR",
}


def action_pins(*, include_template=False, include_trial=False):
    env = Environment(loader=FileSystemLoader(REPO_ROOT), undefined=StrictUndefined)
    pins = env.get_template("includes/action_pins.yml.jinja").module
    if include_template:
        return pins.actions_with_trial | pins.template_only_action_pins
    return pins.actions_with_trial if include_trial else pins.action_pins


class ManagedStarter(NamedTuple):
    template_path: str
    project_path: str
    marker: str


class ProjectFileState(Enum):
    CUSTOMIZED = "customized"
    DELETED = "deleted"

    def apply(self, path: Path, customized_content: bytes) -> bytes | None:
        if self is ProjectFileState.CUSTOMIZED:
            path.write_bytes(customized_content)
            return customized_content
        path.unlink()
        return None


class TemplateTest(unittest.TestCase):
    def copy_template_into(
        self,
        destination: Path,
        *answers: str,
        overwrite: bool = False,
        pretend: bool = False,
        timeout: float | None = None,
        data_file: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        command = ["copier", "copy", "--trust", "--defaults"]
        if data_file is not None:
            command.extend(["--data-file", str(data_file)])
        if overwrite:
            command.append("--overwrite")
        if pretend:
            command.append("--pretend")
        for answer in answers:
            command.extend(["-d", answer])
        command.extend([str(REPO_ROOT), str(destination)])

        return subprocess.run(
            command,
            check=False,
            env={**os.environ, "NO_COLOR": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )

    def recopy_template(self, destination: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["copier", "recopy", "--trust", "-f", str(destination)],
            check=False,
            env={**os.environ, "NO_COLOR": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def copy_template(
        self, *answers: str, data: dict[str, object] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        destination_root = tempfile.TemporaryDirectory()
        self.addCleanup(destination_root.cleanup)

        destination = Path(destination_root.name) / "project"
        data_file = None
        if data is not None:
            # Unrecognized replay markers passed via -d would become strings.
            data_file = destination.parent / "answers.json"
            data_file.write_text(json.dumps(data))
        result = self.copy_template_into(destination, *answers, data_file=data_file)
        return result, destination

    def create_versioned_template(
        self,
        starter_path: str,
        starter_content: str,
    ) -> tuple[Path, Path]:
        template = self.copy_template_repository()
        starter = template / "template" / starter_path
        starter.write_text(starter_content)
        self.commit_repository(template, "template v1")
        return template, starter

    def copy_template_repository(self) -> Path:
        template_root = tempfile.TemporaryDirectory()
        self.addCleanup(template_root.cleanup)

        template = Path(template_root.name).resolve() / "repo"
        copy_template_source(template)
        return template

    def copy_versioned_template(
        self,
        template: Path,
        destination: Path,
        *answers: str,
    ) -> subprocess.CompletedProcess[str]:
        command = [
            "copier",
            "copy",
            "--trust",
            "--defaults",
            "--vcs-ref",
            "HEAD",
        ]
        for answer in answers:
            command.extend(["-d", answer])
        command.extend([str(template), str(destination)])
        return self.run_process(command, destination.parent)

    def create_versioned_project(
        self,
        template: Path,
        *answers: str,
    ) -> Path:
        project_root = tempfile.TemporaryDirectory()
        self.addCleanup(project_root.cleanup)
        project = Path(project_root.name).resolve() / "project"

        copied = self.copy_versioned_template(template, project, *answers)
        self.assertEqual(copied.returncode, 0, copied.stdout)
        self.commit_repository(project, "initial template copy")
        return project


    def create_tauri_project_with_branding_asset_state(
        self,
        template: Path,
        project_state: ProjectFileState,
        customized_branding: bytes,
    ) -> tuple[Path, Path, bytes | None]:
        project = self.create_versioned_project(
            template,
            "use_python=false",
            "use_tauri=true",
        )
        project_icon = project / "src-tauri/icons/icon.png"
        expected_branding = project_state.apply(project_icon, customized_branding)
        self.commit_repository(project, f"project branding {project_state.value}")
        return project, project_icon, expected_branding

    def assert_project_owned_branding_asset_survives_codebase_update(
        self,
        template: Path,
        project: Path,
        project_icon: Path,
        expected_branding: bytes | None,
    ) -> None:
        template_icon = (
            template / "template/{% if use_tauri %}src-tauri{% endif %}/icons/icon.png"
        )
        template_icon.write_bytes(b"template branding")
        self.commit_repository(template, "template branding")

        updated = self.update_versioned_project(project)

        self.assertEqual(updated.returncode, 0, updated.stdout)
        actual_branding = project_icon.read_bytes() if project_icon.exists() else None
        self.assertEqual(actual_branding, expected_branding)

    def update_versioned_project(
        self,
        destination: Path,
        *answers: str,
    ) -> subprocess.CompletedProcess[str]:
        command = [
            "copier",
            "update",
            "--trust",
            "--defaults",
            "--vcs-ref",
            "HEAD",
        ]
        for answer in answers:
            command.extend(["-d", answer])
        command.append(str(destination))
        return self.run_process(command, destination.parent)

    def test_retired_codeql_options_do_not_generate_files(self) -> None:
        result, project = self.copy_template(
            "use_gh_actions_codeql=true", 'codeql_languages=["actions"]',
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        for name in (
            ".github/workflows/codeql.yml", "docs/codeql.md",
            ".github/dependabot.yml", ".github/scripts/install-actionlint.sh",
        ):
            self.assertFalse((project / name).exists(), name)
        answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
        self.assertNotIn("use_gh_actions_codeql", answers)
        self.assertNotIn("codeql_languages", answers)

    def test_update_retires_only_managed_codeql_files(self) -> None:
        template = self.copy_template_repository()
        config = template / "copier.yml"
        current = config.read_text()
        config.write_text(current + """
use_gh_actions_codeql: true
codeql_languages:
  type: yaml
  default: [actions]
""")
        managed = [".github/workflows/codeql.yml", "docs/codeql.md"]
        for name in managed:
            (template / "template" / name).write_text("legacy\n")
        self.commit_repository(template, "Legacy CodeQL files")
        project = self.create_versioned_project(template, "use_python=true")
        custom = project / ".github/workflows/project-codeql.yml"
        custom.write_text("name: Custom\n")
        self.commit_repository(project, "Add project workflow")
        config.write_text(current)
        for name in managed:
            self.assertTrue((project / name).exists())
            (template / "template" / name).unlink()
        self.commit_repository(template, "Retire CodeQL generation")
        result = self.update_versioned_project(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        for name in managed:
            self.assertFalse((project / name).exists())
        self.assertEqual(custom.read_text(), "name: Custom\n")
        self.assertNotIn("github/codeql-action", (project / ".github/dependabot.yml").read_text())
        answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
        self.assertNotIn("use_gh_actions_codeql", answers)
        self.assertNotIn("codeql_languages", answers)

    def test_convention_upgrade_keeps_smokes_and_retires_policy_marker(self) -> None:
        template = self.copy_template_repository()
        config = template / "copier.yml"
        current = config.read_text()
        old = re.sub(r"^(docker_smoke_offline|rust_quality_tools):\n(?: .+\n)+", "", current, flags=re.M)
        answers_template = template / "template/{{ _copier_conf.answers_file }}.jinja"
        current_answers = answers_template.read_text()
        answers_template.write_text("{{ _copier_answers | to_nice_yaml -}}\n")
        config.write_text(old + """
use_repo_template_policy: true
use_dependabot_github_actions: true
use_native_pr_hook: false
docker_quality_smoke_offline: false
docker_smoke_command: ""
docker_release_smoke_offline: true
rust_native_pr_packaged_smoke: ""
rust_release_verify_existing_script: tests/release_smoke.py
""")
        self.commit_repository(template, "Legacy split settings")
        project = self.create_versioned_project(
            template, "use_rust=true", "use_docker=true", "release_type=docker",
            "docker_smoke_command=app --help", "use_native_pr_hook=true",
        )
        old_path = self.create_versioned_project(
            template, "use_rust=true", "release_type=standard",
            "rust_release_verify_existing_script=.github/scripts/release_smoke.py",
        )
        config.write_text(current)
        answers_template.write_text(current_answers)
        self.commit_repository(template, "Use shared settings")
        # Refuse an update that would silently skip a project-owned smoke test.
        conflict = self.update_versioned_project(old_path)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("tests/release_smoke.py", conflict.stdout)
        conflict = self.update_versioned_project(project)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("tests/docker_smoke.sh", conflict.stdout)
        smoke = project / "tests/docker_smoke.sh"
        smoke.parent.mkdir(exist_ok=True)
        smoke.write_text('docker run --rm --network none "$1" app --help\n')
        self.commit_repository(project, "Migrate image smoke test")
        for first_update in (True, False):
            result = self.update_versioned_project(project)
            self.assertEqual(result.returncode, 0, result.stdout)
            answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
            self.assertNotIn("docker_smoke_command", answers)
            self.assertNotIn("docker_smoke_offline", answers)
            self.assertNotIn("rust_packaged_smoke_script", answers)
            self.assertNotIn("docker_release_smoke_offline", answers)
            self.assertNotIn("rust_release_verify_existing_script", answers)
            self.assertNotIn("use_dependabot_github_actions", answers)
            if first_update:
                self.assertIs(answers["use_repo_template_policy"], True)
            else:
                self.assertNotIn("use_repo_template_policy", answers)
            workflows = project / ".github/workflows"
            for name in ("docker-quality-checks.yml", "docker-release.yml"):
                self.assertIn("bash -- tests/docker_smoke.sh", (workflows / name).read_text())
            self.assertIn("scripts/native-pr-hook.sh before", (workflows / "rust-quality-checks.yml").read_text())
            self.assertIn("tests/release_smoke.py", (workflows / "docker-release.yml").read_text())
            self.assertIn("tests/release_smoke.py", (project / ".github/scripts/rust-native-pr.py").read_text())
            self.assertTrue((workflows / "repo-template-policy.yml").is_file())
            if first_update:
                self.commit_repository(project, "Adopt shared settings")

    def test_copier_update_removes_legacy_docker_release_options(self):
        options = (
            "use_python=false",
            "use_docker=true",
            "release_type=docker-project",
            "docker_version_scheme=upstream-revision",
        )
        legacy_answer = "docker_project_filter_release_push"
        legacy_skip = "docker_skip_classify"
        answers_path = ".copier-answers.yml"
        workflow_path = ".github/workflows/docker-release.yml"
        classification_path = ".github/workflows/release-classification.yml"
        policy_path = ".github/release.json"
        expected_triggers = {"push": {"branches": ["main"]}, "workflow_dispatch": ""}

        def assert_release_settings(project):
            answers = yaml.safe_load((project / answers_path).read_text())
            self.assertNotIn(legacy_answer, answers)
            self.assertNotIn(legacy_skip, answers)
            self.assertTrue((project / classification_path).is_file())
            workflow = yaml.load((project / workflow_path).read_text(), Loader=yaml.BaseLoader)
            self.assertEqual(workflow["on"], expected_triggers)
            publication = json.loads((project / policy_path).read_text())["publication"]
            self.assertNotIn("filter_release_push", publication)
            self.assertNotIn("resolve_project_inputs", publication)
            self.assertEqual(publication["release_paths"], ["version", "Dockerfile", "revision"])

        copied, fresh = self.copy_template(*options)
        self.assertEqual(copied.returncode, 0, copied.stdout)
        assert_release_settings(fresh)

        template = self.copy_template_repository()
        config = template / "copier.yml"
        github = template / "template/.github"
        workflow = next(github.glob("workflows/*docker-release.yml*"))
        classification = next(github.glob("workflows/*release-classification.yml*"))
        former_classification = classification.with_name(
            classification.name.replace(
                " %}release-classification",
                f" and not {legacy_skip} %}}release-classification",
                1,
            )
        )
        policy = next(github.glob("*release.json*"))
        current = {path: path.read_text() for path in (config, workflow, policy)}
        legacy_condition = "{% if " + legacy_answer + " %}"
        config.write_text(
            current[config]
            + f"\n{legacy_answer}:\n  type: bool\n  default: false\n"
            + f"\n{legacy_skip}:\n  type: bool\n  default: false\n"
        )
        classification.rename(former_classification)
        workflow.write_text(current[workflow].replace(
            "  workflow_dispatch:",
            legacy_condition + "    paths: [Dockerfile]\n{% endif %}  workflow_dispatch:",
        ))
        policy.write_text(current[policy].replace(
            '  "publication": {\n',
            '  "publication": {\n' + legacy_condition
            + '    "filter_release_push": true,\n{% endif %}',
        ))
        self.commit_repository(template, "template with optional Docker release settings")
        projects = {
            value: self.create_versioned_project(
                template, *options, f"{legacy_answer}={value}", f"{legacy_skip}={value}",
            )
            for value in ("true", "false")
        }
        former_classification.rename(classification)
        for path, contents in current.items():
            path.write_text(contents)
        self.commit_repository(template, "template with common Docker release settings")

        for value, project in projects.items():
            with self.subTest(old_value=value):
                previous_answers = yaml.safe_load((project / answers_path).read_text())
                self.assertIs(previous_answers[legacy_answer], value == "true")
                self.assertIs(previous_answers[legacy_skip], value == "true")
                self.assertEqual((project / classification_path).is_file(), value == "false")
                previous_workflow = yaml.load(
                    (project / workflow_path).read_text(), Loader=yaml.BaseLoader,
                )
                self.assertEqual("paths" in previous_workflow["on"]["push"], value == "true")
                updated = self.update_versioned_project(project)
                self.assertEqual(updated.returncode, 0, updated.stdout)
                assert_release_settings(project)

    def commit_repository(self, repository: Path, message: str) -> None:
        if not (repository / ".git").exists():
            init = self.run_process(["git", "init", "-b", "main"], repository)
            self.assertEqual(init.returncode, 0, init.stdout)
            for key, value in (
                ("user.name", "Template Test"),
                ("user.email", "template-test@example.com"),
            ):
                config = self.run_process(
                    ["git", "config", key, value],
                    repository,
                )
                self.assertEqual(config.returncode, 0, config.stdout)

        add = self.run_process(["git", "add", "."], repository)
        self.assertEqual(add.returncode, 0, add.stdout)
        commit = self.run_process(["git", "commit", "-m", message], repository)
        self.assertEqual(commit.returncode, 0, commit.stdout)

    @staticmethod
    def expected_dependabot_config(
        *updates: tuple[str, str], root_npm_ignored: tuple[str, ...] = ()
    ) -> str:
        lines = ["version: 2", "updates:"]
        for ecosystem, directory in updates:
            lines.extend(
                [
                    f'  - package-ecosystem: "{ecosystem}"',
                    f'    directory: "{directory}"',
                    '    labels: ["dependencies"]',
                    "    schedule:",
                    '      interval: "weekly"',
                ]
            )
            if ecosystem == "github-actions":
                lines.extend(
                    [
                        "    groups:",
                        "      github-actions:",
                        "        patterns:",
                        '          - "*"',
                    ]
                )
            elif ecosystem == "npm":
                if ("cargo", "/src-tauri") in updates:
                    lines.extend([
                        "    groups:",
                        "      tauri:",
                        "        patterns:",
                        '          - "@tauri-apps/*"',
                        "        update-types:",
                        '          - "minor"',
                        '          - "patch"',
                    ])
            else:
                lines.extend(
                    [
                        "    groups:",
                        "      minor-and-patch:",
                        "        update-types:",
                        '          - "minor"',
                        '          - "patch"',
                    ]
                )
            ignored = ()
            if ecosystem == "github-actions":
                ignored = action_pins()
            elif (ecosystem, directory) == ("npm", "/"):
                ignored = root_npm_ignored
            if ignored:
                lines.extend([
                    "    # Shared tools are updated in repo-template and distributed with Copier.",
                    "    ignore:",
                ])
                for dependency in ignored:
                    lines.extend([
                        f'      - dependency-name: "{dependency}"',
                        "        update-types:",
                        '          - "version-update:semver-major"',
                        '          - "version-update:semver-minor"',
                        '          - "version-update:semver-patch"',
                    ])
        return "\n".join(lines) + "\n"

    def test_docker_build_context_policy_is_generated_only_for_docker(self) -> None:
        expected_policy = None
        configurations = {
            "default": ((), False),
            "default_ignored_context": (("docker_quality_context=elsewhere",), False),
            "docker": (("use_python=false", "use_docker=true"), True),
            "docker_release": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                ),
                True,
            ),
            "rust": (("use_docker=true", "use_rust=true"), True),
            "python_application": (("use_docker=true", "use_python=true"), True),
            "rust_python": (("use_docker=true", "use_rust=true", "use_python=true"), True),
        }

        for name, (answers, expected) in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                dockerignore = destination / ".dockerignore"
                self.assertEqual(dockerignore.exists(), expected)
                self.assertEqual(set(destination.rglob(".dockerignore")),
                                 {dockerignore} if expected else set())
                self.assertEqual((destination / "docs/docker-build-context.md").exists(), expected)
                if expected:
                    policy = dockerignore.read_text()
                    if expected_policy is None:
                        expected_policy = policy
                    self.assertEqual(policy, expected_policy)
                    self.assertEqual(policy.splitlines()[1], "**")
                    self.assertIn("!Dockerfile", policy.splitlines())
                    self.assertNotIn("!src/**", policy.splitlines())
                    self.assertNotIn("!tests/fixtures/**", policy.splitlines())

    def test_legacy_context_cannot_relocate_build_inputs(self) -> None:
        result, project = self.copy_template(
            "use_docker=true", "docker_build_context=custom", "dockerfile_path=custom/Otherfile",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(set(project.rglob(".dockerignore")), {project / ".dockerignore"})
        workflow = (project / ".github/workflows/docker-quality-checks.yml").read_text()
        self.assertIn('DOCKERFILE_PATH: "Dockerfile"', workflow)
        self.assertIn('DOCKER_BUILD_CONTEXT: "."', workflow)
        self.assertNotIn("custom", workflow)

    @unittest.skipUnless(
        os.environ.get("REPO_TEMPLATE_DOCKER_TESTS") == "1",
        "Set REPO_TEMPLATE_DOCKER_TESTS=1 to verify fixtures with a local Docker builder",
    )
    def test_docker_context_policy_filters_real_build_inputs(self) -> None:
        for languages in ((), ("use_rust=true",), ("use_python=true",), ("use_rust=true", "use_python=true")):
            with self.subTest(languages=languages):
                result, destination = self.copy_template("use_docker=true", *languages)
                self.assertEqual(result.returncode, 0, result.stdout)
                build_context = destination
                dockerfile = "Dockerfile"
                if (build_context / "src").exists():
                    shutil.rmtree(build_context / "src")
                allowed = {
                    "Dockerfile", "README.md", "Cargo.toml", "Cargo.lock",
                    "rust-toolchain.toml", "src/main.rs", "src/target/public.rs",
                    "pyproject.toml", "uv.lock", ".python-version", "src/app.py",
                    "src/entrypoint.sh", "src/bin/helper.sh", "tests/contract.rs",
                    "tests/fixtures/public/mock/data.pem",
                }
                excluded = {
                    ".env", ".git/config", "target/local.txt", "tests/private.txt", "Dockerfile.dev",
                    "src/.env", "src/nested/.env.local", "src/.git/config",
                    "src/__pycache__/app.pyc", "src/.venv/local.py", "src/.git/post.sh",
                    "src/.env.private.py", "src/secrets.pem", "src/unrelated.txt",
                    "tests/private.sh", "tests/fixtures/private.pem", "tests/fixtures/public/.env",
                    "tests/fixtures/public/.git/config", "docker/private.sh",
                }
                for name in allowed | excluded:
                    fixture = build_context / name
                    fixture.parent.mkdir(parents=True, exist_ok=True)
                    fixture.write_text("public test fixture; no credentials\n")
                definition = destination / dockerfile
                definition.parent.mkdir(parents=True, exist_ok=True)
                definition.write_text("FROM scratch\nCOPY . /\n")
                command = ["docker", "buildx", "build", "--network=none", "--file", str(definition)]
                checked = self.run_process([*command, "--check", str(build_context)], destination)
                self.assertEqual(checked.returncode, 0, checked.stdout)
                with tempfile.TemporaryDirectory() as export:
                    built = self.run_process(
                        [*command, "--output", f"type=local,dest={export}", str(build_context)],
                        destination,
                    )
                    self.assertEqual(built.returncode, 0, built.stdout)
                    exported = {
                        str(file.relative_to(export))
                        for file in Path(export).rglob("*") if file.is_file()
                    }
                    self.assertEqual(exported, allowed)
                definition.write_text("FROM scratch\nCOPY src/.env /forbidden\n")
                denied = self.run_process([*command, str(build_context)], destination)
                self.assertNotEqual(denied.returncode, 0, denied.stdout)
                self.assertIn("not found", denied.stdout)

    def test_dockerignore_update_exposes_conflicts_with_project_inputs(self) -> None:
        path = "{% if use_docker %}.dockerignore{% endif %}.jinja"
        current = (TEMPLATE / path).read_text()
        previous = "# Exclude every build input unless the project explicitly allows it.\n**\n!Dockerfile\n"
        template, policy_template = self.create_versioned_template(path, previous)
        project = self.create_versioned_project(
            template, "use_docker=true", "use_rust=true", "use_python=true",
        )
        policy = project / ".dockerignore"
        additions = "!build.rs\n!tests/\ntests/**\n!tests/*.rs\n!tests/fixtures/\ntests/fixtures/**\n!tests/fixtures/public.pem\n"
        policy.write_text(policy.read_text() + additions)
        self.commit_repository(project, "project Docker inputs")
        policy_template.write_text(current)
        self.commit_repository(template, "language Docker inputs")

        updated = self.update_versioned_project(project)

        self.assertEqual(updated.returncode, 0, updated.stdout)
        merged = policy.read_text()
        self.assertIn("<<<<<<< before updating", merged)
        self.assertIn(additions, merged)
        self.assertIn("!Cargo.toml\n", merged)
        self.assertIn("!pyproject.toml\n", merged)

    def test_existing_dockerignore_requires_explicit_template_ownership(self) -> None:
        destination_root = tempfile.TemporaryDirectory()
        self.addCleanup(destination_root.cleanup)
        destination = Path(destination_root.name) / "existing-project"
        destination.mkdir()
        dockerignore = destination / ".dockerignore"
        dockerignore.write_text("videos/\n.env\n")

        preview = self.copy_template_into(
            destination,
            "use_python=false",
            "use_docker=true",
            overwrite=True,
            pretend=True,
        )

        self.assertEqual(preview.returncode, 0, preview.stdout)
        self.assertEqual(dockerignore.read_text(), "videos/\n.env\n")

        result = self.copy_template_into(
            destination,
            "use_python=false",
            "use_docker=true",
            overwrite=True,
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(
            dockerignore.read_text(),
            (TEMPLATE / "{% if use_docker %}.dockerignore{% endif %}.jinja").read_text(),
        )

    def test_answers_file_does_not_record_legacy_starter_ownership(self) -> None:
        result, destination = self.copy_template(
            "use_python=true",
            "use_rust=true",
            "use_chrome_extension=true",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        answers = (destination / ".copier-answers.yml").read_text()
        self.assertNotIn("repo_template_python_starters_created", answers)
        self.assertNotIn("repo_template_rust_starters_created", answers)
        self.assertNotIn("repo_template_chrome_starters_created", answers)
        self.assertNotIn("repo_template_tauri_starters_created", answers)

    def test_answers_file_records_project_owned_branding_asset_history(
        self,
    ) -> None:
        result, destination = self.copy_template(
            "use_python=false",
            "use_tauri=true",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        answers = (destination / ".copier-answers.yml").read_text()
        self.assertIn("repo_template_tauri_branding_assets_created: true", answers)

    def test_python_application_keeps_only_the_version_answer(self) -> None:
        result, destination = self.copy_template(
            "use_python=true", "release_type=standard", "python_version=3.13"
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        answers = yaml.safe_load((destination / ".copier-answers.yml").read_text())
        self.assertEqual(
            {k: v for k, v in answers.items() if k.startswith("python_")},
            {"python_version": "3.13"},
        )
        self.assertTrue((destination / "src/.gitkeep").is_file())
        self.assertFalse((destination / "src/__init__.py").exists())

    def test_release_selection_carries_legacy_answers_once(self):
        legacy = (
            ("use_gh_actions_release", "standard", []),
            ("use_gh_actions_docker_release", "docker", ["use_docker=true"]),
            ("use_gh_actions_docker_project_pipeline", "docker", ["use_docker=true"]),
            ("use_gh_actions_tauri_build", "tauri", ["use_tauri=true"]),
            ("use_gh_actions_chrome_extension_release", "chrome-extension", ["use_chrome_extension=true"]),
        )
        for flag, mode, options in legacy:
            with self.subTest(mode=mode):
                result, root = self.copy_template(*options, flag + "=true")
                self.assertEqual(result.returncode, 0, result.stdout)
                saved = yaml.safe_load((root / ".copier-answers.yml").read_text())
                self.assertEqual(saved["release_type"], mode)
                self.assertNotIn(flag, saved)
                self.assertEqual(len(list((root / ".github/workflows").glob("release-classification.yml"))), 1)

    def test_legacy_conflicting_modes_do_not_select_a_publisher(self):
        result, _ = self.copy_template(
            "use_docker=true", "use_gh_actions_release=true", "use_gh_actions_docker_release=true"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release_type", result.stdout)

    def test_legacy_versionless_project_stays_versionless(self):
        result, root = self.copy_template("use_version_management=false")
        self.assertEqual(result.returncode, 0, result.stdout)
        saved = yaml.safe_load((root / ".copier-answers.yml").read_text())
        self.assertEqual(saved["project_version"], "")
        self.assertNotIn("use_version_management", saved)
        self.assertFalse((root / "version").exists())

    def test_legacy_checks_require_migrated_scripts_on_update(self):
        template = self.copy_template_repository()
        self.commit_repository(template, "initial")
        cases = [
            ("docker", "docker_release_smoke_script: scripts/custom.sh", "tests/docker_smoke.sh"),
            ("docker", "docker_release_unittest: true", "tests/docker_release_checks.sh"),
            ("tauri", "tauri_release_native_hook: true", "scripts/native-release-hook.sh"),
        ]
        for mode, old, path in cases:
            with self.subTest(option=old):
                project = self.create_versioned_project(
                    template, f"use_{mode}=true", f"release_type={mode}"
                )
                answers = project / ".copier-answers.yml"
                with answers.open("a") as stream:
                    stream.write(old + "\n")
                self.commit_repository(project, "legacy checks")
                result = self.update_versioned_project(project)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(path, result.stdout)
                script = project / path
                script.parent.mkdir(exist_ok=True)
                script.write_text("exit 0\n")
                self.commit_repository(project, "migrate checks")
                result = self.update_versioned_project(project)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn(old.split(":")[0], yaml.safe_load(answers.read_text()))

    def test_automatic_compose_monitoring_tracks_files(self):
        template = self.copy_template_repository()
        self.commit_repository(template, "initial")
        project = self.create_versioned_project(template, "use_docker=true")
        config = project / ".github/dependabot.yml"
        self.assertNotIn('"docker-compose"', config.read_text())
        compose = project / "docker-compose.yml"
        compose.write_text("services: {}\n")
        self.commit_repository(project, "add compose")
        for expected in (True, False):
            if not expected:
                compose.unlink()
                self.commit_repository(project, "remove compose")
            result = self.update_versioned_project(project)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual('"docker-compose"' in config.read_text(), expected)
            saved = yaml.safe_load((project / ".copier-answers.yml").read_text())
            self.assertNotIn("use_dependabot_docker_compose", saved)
            self.assertEqual(saved.get("repo_template_compose_detected", False), expected)
            self.commit_repository(project, "sync compose")

    def test_version_management_defaults_to_enabled(self) -> None:
        result, destination = self.copy_template("use_python=false")

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual((destination / "version").read_text(), "0.1.0\n")
        answers = (destination / ".copier-answers.yml").read_text()
        self.assertNotIn("use_version_management:", answers)
        self.assertIn("project_version: 0.1.0", answers)

    def test_version_management_can_be_disabled_for_versionless_project(
        self,
    ) -> None:
        result, destination = self.copy_template(
            "use_python=false",
            "project_version=",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse((destination / "version").exists())
        self.assertFalse((destination / ".github/workflows/release.yml").exists())
        self.assertFalse(
            (destination / ".github/workflows/docker-release.yml").exists()
        )
        self.assertFalse(
            (destination / ".github/workflows/release-classification.yml").exists()
        )
        answers = (destination / ".copier-answers.yml").read_text()
        self.assertEqual(yaml.safe_load(answers)["project_version"], "")
        for inactive_answer in (
            "use_version_management",
            "use_gh_actions_release",
            "use_gh_actions_docker_release",
            "use_gh_actions_chrome_extension_release",
            "use_gh_actions_merge_preparation",
        ):
            with self.subTest(answer=inactive_answer):
                self.assertNotIn(f"{inactive_answer}:", answers)

    def test_version_management_can_be_disabled_with_docker_quality(self) -> None:
        result, destination = self.copy_template(
            "use_python=false",
            "project_version=",
            "use_docker=true",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse((destination / "version").exists())
        self.assertTrue(
            (destination / ".github/workflows/docker-quality-checks.yml").is_file()
        )
        self.assertFalse(
            (destination / ".github/workflows/docker-release.yml").exists()
        )

    def test_version_management_is_required_by_runtime_support(self) -> None:
        for runtime_answer in (
            "use_python",
            "use_rust",
            "use_chrome_extension",
            "use_tauri",
        ):
            with self.subTest(runtime=runtime_answer):
                result, _ = self.copy_template(
                    "project_version=",
                    f"{runtime_answer}=true",
                )

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("project_version が必要", result.stdout)

    def test_versionless_projects_cannot_publish(self):
        for mode in ("standard", "docker", "docker-project"):
            with self.subTest(mode=mode):
                result, _ = self.copy_template("project_version=", "use_docker=true", f"release_type={mode}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("project_version が必要", result.stdout)

    def test_disabling_version_management_removes_generated_files_and_answers(
        self,
    ) -> None:
        configurations = {
            "release": (
                (
                    "use_python=false",
                    "release_type=standard",
                ),
                (
                    "version",
                    ".github/workflows/release.yml",
                    ".github/workflows/release-classification.yml",
                    ".github/scripts/release.py",
                ),
            ),
            "docker_release": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                ),
                (
                    "version",
                    ".github/workflows/docker-release.yml",
                    ".github/workflows/release-classification.yml",
                    ".github/scripts/release.py",
                    ".github/scripts/manage-docker-image-owner.sh",
                ),
            ),
        }

        for name, (answers, generated_paths) in configurations.items():
            with self.subTest(name=name):
                template = self.copy_template_repository()
                self.commit_repository(template, "versioned template")
                project = self.create_versioned_project(template, *answers)

                for relative_path in generated_paths:
                    self.assertTrue(
                        (project / relative_path).is_file(),
                        relative_path,
                    )

                updated = self.update_versioned_project(
                    project,
                    "project_version=", "release_type=none",
                )

                self.assertEqual(updated.returncode, 0, updated.stdout)
                for relative_path in generated_paths:
                    self.assertFalse(
                        (project / relative_path).exists(),
                        relative_path,
                    )

                project_answers = (project / ".copier-answers.yml").read_text()
                self.assertEqual(yaml.safe_load(project_answers)["project_version"], "")
                for inactive_answer in (
                    "use_version_management",
                    "use_gh_actions_release",
                    "use_gh_actions_docker_release",
                    "use_gh_actions_chrome_extension_release",
                    "use_gh_actions_merge_preparation",
                ):
                    self.assertNotIn(f"{inactive_answer}:", project_answers)

    def test_python_project_metadata_and_starters_are_rendered(self) -> None:
        result, destination = self.copy_template(
            "use_python=true",
            "project_name=sample-project",
            "project_description=Sample project",
            "project_version=1.2.3",
        )
        self.assertEqual(result.returncode, 0, result.stdout)

        pyproject = (destination / "pyproject.toml").read_text()
        self.assertIn('name = "sample-project"', pyproject)
        self.assertIn('version = "1.2.3"', pyproject)
        self.assertIn('description = "Sample project"', pyproject)
        self.assertNotIn("[build-system]", pyproject)
        self.assertTrue((destination / "src/.gitkeep").is_file())
        self.assertTrue((destination / "tests/run_pytest.py").is_file())
        self.assertFalse((destination / "src/sample_project").exists())
        self.assertFalse((destination / "tests/test_import.py").exists())

    def test_mypy_cache_is_ignored_after_copy_and_update(self) -> None:
        current = (TEMPLATE / ".gitignore").read_text()
        template, gitignore = self.create_versioned_template(
            ".gitignore", current.replace(".mypy_cache/\n", ""),
        )
        existing = self.create_versioned_project(template, "use_python=true")
        gitignore.write_text(current)
        self.commit_repository(template, "ignore mypy cache")

        updated = self.update_versioned_project(existing)
        self.assertEqual(updated.returncode, 0, updated.stdout)
        fresh = self.create_versioned_project(template, "use_python=true")

        cache = Path(".mypy_cache/3.14")
        for operation, project in (("copy", fresh), ("update", existing)):
            (project / cache).mkdir(parents=True)
            for name in ("cache.0.db", "cache.0.db-wal", "cache.0.db-shm"):
                with self.subTest(operation=operation, name=name):
                    path = cache / name
                    (project / path).touch()
                    ignored = self.run_process(
                        ["git", "check-ignore", "-v", str(path)], project,
                    )
                    self.assertEqual(ignored.returncode, 0, ignored.stdout)
                    self.assertRegex(ignored.stdout, r"^\.gitignore:\d+:\.mypy_cache/\t")

    def test_python_tasks_separate_checks_from_fixes(self) -> None:
        result, destination = self.copy_template("use_python=true")

        self.assertEqual(result.returncode, 0, result.stdout)
        pyproject = (destination / "pyproject.toml").read_text()
        self.assertIn(
            'check = "ruff check src tests stubs && ruff format --check '
            'src tests stubs && mypy && python tests/run_pytest.py"',
            pyproject,
        )
        self.assertIn(
            'fix = "ruff check --fix src tests stubs && ruff format src tests stubs"',
            pyproject,
        )
        self.assertIn('test = "task check"', pyproject)

    def test_generated_python_projects_pass_local_quality_gate(self) -> None:
        for python_version in ("3.13", "3.14"):
            with self.subTest(python_version=python_version):
                result, destination = self.copy_template(
                    "use_python=true",
                    f"python_version={python_version}",
                            "release_type=standard",
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertTrue(
                    (destination / ".github/scripts/release.py").is_file()
                )
                synced = self.run_process(["uv", "sync"], destination)
                self.assertEqual(synced.returncode, 0, synced.stdout)
                checked = self.run_process(["uv", "run", "task", "check"], destination)
                self.assertEqual(checked.returncode, 0, checked.stdout)
                for command in (
                    ["uv", "run", "ruff", "check", ".github/scripts/release.py"],
                    [
                        "uv",
                        "run",
                        "ruff",
                        "format",
                        "--check",
                        ".github/scripts/release.py",
                    ],
                    [
                        "uv",
                        "run",
                        "python",
                        "-m",
                        "py_compile",
                        ".github/scripts/release.py",
                    ],
                ):
                    with self.subTest(command=command):
                        checked = self.run_process(command, destination)
                        self.assertEqual(checked.returncode, 0, checked.stdout)

    def test_python_application_quality_gate_supports_flat_imports(self) -> None:
        result, destination = self.copy_template("use_python=true")
        self.assertEqual(result.returncode, 0, result.stdout)

        synced = self.run_process(["uv", "sync"], destination)
        self.assertEqual(synced.returncode, 0, synced.stdout)

        empty_check = self.run_process(["uv", "run", "task", "check"], destination)
        self.assertEqual(empty_check.returncode, 0, empty_check.stdout)
        self.assertIn(
            "No user test files or items collected; skipping test execution.",
            empty_check.stdout,
        )

        (destination / "src/config.py").write_text("VALUE = 1\n")
        untested = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py"], destination
        )
        self.assertEqual(untested.returncode, 5, untested.stdout)

        test_path = destination / "tests/test_config.py"
        test_path.write_text(
            "from config import VALUE\n\n\n"
            "def test_config() -> None:\n"
            "    assert VALUE == 1\n"
        )
        checked = self.run_process(["uv", "run", "task", "check"], destination)
        self.assertEqual(checked.returncode, 0, checked.stdout)

        unimported_source = destination / "src/unimported.py"
        unimported_source.write_text("OTHER = 2\n")
        below_floor = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py"], destination
        )
        self.assertEqual(below_floor.returncode, 1, below_floor.stdout)
        self.assertIn("Coverage failure", below_floor.stdout)

        unimported_source.write_text('value: int = "wrong type"\n')
        type_error = self.run_process(["uv", "run", "mypy"], destination)
        self.assertEqual(type_error.returncode, 1, type_error.stdout)
        self.assertIn("src/unimported.py", type_error.stdout)
        unimported_source.unlink()

        test_path.write_text(test_path.read_text().replace("VALUE == 1", "VALUE == 999"))
        failed = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "--tb=short", "-q"],
            destination,
        )
        self.assertEqual(failed.returncode, 1, failed.stdout)

        deselected = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "-k", "not_selected"],
            destination,
        )
        self.assertEqual(deselected.returncode, 5, deselected.stdout)
        invalid_option = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "--not-a-pytest-option"],
            destination,
        )
        self.assertEqual(invalid_option.returncode, 4, invalid_option.stdout)

        test_path.write_text("raise RuntimeError('collection failure')\n")
        collection_error = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "--tb=short", "-q"],
            destination,
        )
        self.assertEqual(collection_error.returncode, 2, collection_error.stdout)

        test_path.write_text("")
        no_tests_collected = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "-q"],
            destination,
        )
        self.assertEqual(no_tests_collected.returncode, 5, no_tests_collected.stdout)

    def test_python_application_pytest_runner_honors_collection_configuration(
        self,
    ) -> None:
        result, destination = self.copy_template("use_python=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        synced = self.run_process(["uv", "sync"], destination)
        self.assertEqual(synced.returncode, 0, synced.stdout)

        pyproject = destination / "pyproject.toml"
        pyproject.write_text(
            pyproject.read_text().replace(
                'testpaths = ["tests"]\npython_files = ["test_*.py"]',
                'testpaths = ["specs"]\npython_files = ["spec_*.py"]',
            )
        )
        specs = destination / "specs"
        specs.mkdir()
        spec = specs / "spec_example.py"
        spec.write_text("def test_example() -> None:\n    assert False\n")
        failed = self.run_process(["uv", "run", "task", "check"], destination)
        self.assertEqual(failed.returncode, 1, failed.stdout)
        self.assertIn("spec_example.py", failed.stdout)

        spec.write_text("")
        empty_file = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "-q"], destination
        )
        self.assertEqual(empty_file.returncode, 5, empty_file.stdout)

    def test_python_application_pytest_runner_honors_collector_plugins(self) -> None:
        result, destination = self.copy_template("use_python=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        synced = self.run_process(["uv", "sync"], destination)
        self.assertEqual(synced.returncode, 0, synced.stdout)

        (destination / "tests/conftest.py").write_text(
            "import pytest\n\n\n"
            "class CaseItem(pytest.Item):\n"
            "    def runtest(self):\n"
            "        raise AssertionError('custom collector failure')\n\n\n"
            "class CaseFile(pytest.File):\n"
            "    def collect(self):\n"
            "        yield CaseItem.from_parent(self, name=self.path.name)\n\n\n"
            "def pytest_collect_file(file_path, parent):\n"
            "    if file_path.suffix == '.case':\n"
            "        return CaseFile.from_parent(parent, path=file_path)\n"
        )
        (destination / "tests/example.case").write_text("custom test\n")
        failed = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "--tb=short", "-q"],
            destination,
        )
        self.assertEqual(failed.returncode, 1, failed.stdout)
        self.assertIn("custom collector failure", failed.stdout)

        conftest = destination / "tests/conftest.py"
        conftest.write_text(
            conftest.read_text()
            .replace(
                "yield CaseItem.from_parent(self, name=self.path.name)", "return []"
            )
            .replace(
                "def pytest_collect_file(file_path, parent):\n"
                "    if file_path.suffix == '.case':\n"
                "        return CaseFile.from_parent(parent, path=file_path)\n",
                "@pytest.hookimpl(wrapper=True)\n"
                "def pytest_collect_file(file_path, parent):\n"
                "    collectors = yield\n"
                "    if file_path.suffix == '.case':\n"
                "        collectors.append(CaseFile.from_parent(parent, path=file_path))\n"
                "    return collectors\n",
            )
        )
        empty_custom_file = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "-q"], destination
        )
        self.assertEqual(empty_custom_file.returncode, 5, empty_custom_file.stdout)

    def test_python_application_pytest_runner_tracks_directory_collectors(self) -> None:
        result, destination = self.copy_template("use_python=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        synced = self.run_process(["uv", "sync"], destination)
        self.assertEqual(synced.returncode, 0, synced.stdout)

        (destination / "tests/cases").mkdir()
        (destination / "tests/conftest.py").write_text(
            "import pytest\n\n\n"
            "class CaseItem(pytest.Item):\n"
            "    def runtest(self):\n"
            "        pass\n\n\n"
            "class CaseDirectory(pytest.Directory):\n"
            "    def collect(self):\n"
            "        yield CaseItem.from_parent(self, name='generated')\n\n\n"
            "def pytest_collect_directory(path, parent):\n"
            "    if path.name == 'cases':\n"
            "        return CaseDirectory.from_parent(parent, path=path)\n"
        )
        deselected = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "-k", "not_selected"],
            destination,
        )
        self.assertEqual(deselected.returncode, 5, deselected.stdout)

    def test_python_application_pytest_runner_tracks_plugin_deselection(self) -> None:
        result, destination = self.copy_template("use_python=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        synced = self.run_process(["uv", "sync"], destination)
        self.assertEqual(synced.returncode, 0, synced.stdout)

        (destination / "tests/conftest.py").write_text(
            "import pytest\n\n\n"
            "class GeneratedItem(pytest.Item):\n"
            "    def runtest(self):\n"
            "        pass\n\n\n"
            "def pytest_collection_modifyitems(session, config, items):\n"
            "    items.append(GeneratedItem.from_parent(session, name='generated'))\n"
            "    deselected = list(items)\n"
            "    items.clear()\n"
            "    config.hook.pytest_deselected(items=deselected)\n"
        )
        deselected = self.run_process(
            ["uv", "run", "python", "tests/run_pytest.py", "-q"], destination
        )
        self.assertEqual(deselected.returncode, 5, deselected.stdout)

    def test_python_application_pytest_runner_ignores_scaffold_collection(self) -> None:
        for testpaths in ("tests", "."):
            with self.subTest(testpaths=testpaths):
                result, destination = self.copy_template("use_python=true")
                self.assertEqual(result.returncode, 0, result.stdout)
                synced = self.run_process(["uv", "sync"], destination)
                self.assertEqual(synced.returncode, 0, synced.stdout)

                pyproject = destination / "pyproject.toml"
                pyproject.write_text(
                    pyproject.read_text().replace(
                        'testpaths = ["tests"]\npython_files = ["test_*.py"]',
                        f'testpaths = ["{testpaths}"]\npython_files = ["*.py"]',
                    )
                )
                empty_check = self.run_process(
                    ["uv", "run", "task", "check"], destination
                )
                self.assertEqual(empty_check.returncode, 0, empty_check.stdout)

                initializer = destination / "tests/__init__.py"
                initializer.write_text("# Project-owned initializer\n")
                modified_initializer = self.run_process(
                    ["uv", "run", "python", "tests/run_pytest.py", "-q"],
                    destination,
                )
                self.assertEqual(
                    modified_initializer.returncode, 5, modified_initializer.stdout
                )
                initializer.write_text("")

                if testpaths == ".":
                    stub_initializer = destination / "stubs/__init__.py"
                    stub_initializer.write_text("# Project-owned stubs\n")
                    modified_stubs = self.run_process(
                        ["uv", "run", "python", "tests/run_pytest.py", "-q"],
                        destination,
                    )
                    self.assertEqual(modified_stubs.returncode, 5, modified_stubs.stdout)
                    stub_initializer.write_text("")

                user_test = destination / "tests/example.py"
                user_test.write_text("")
                empty_user_file = self.run_process(
                    ["uv", "run", "python", "tests/run_pytest.py", "-q"],
                    destination,
                )
                self.assertEqual(
                    empty_user_file.returncode, 5, empty_user_file.stdout
                )
                user_test.write_text("def test_example() -> None:\n    assert False\n")
                failed = self.run_process(
                    ["uv", "run", "python", "tests/run_pytest.py", "--tb=short", "-q"],
                    destination,
                )
                self.assertEqual(failed.returncode, 1, failed.stdout)

                user_test.unlink()
                runner = destination / "tests/run_pytest.py"
                runner.write_text(
                    runner.read_text()
                    + "\n\ndef test_runner_addition() -> None:\n"
                    + "    raise AssertionError('runner test detected')\n"
                )
                runner_test = self.run_process(
                    ["uv", "run", "python", "tests/run_pytest.py", "--tb=short", "-q"],
                    destination,
                )
                self.assertEqual(runner_test.returncode, 1, runner_test.stdout)
                self.assertIn("runner test detected", runner_test.stdout)

    def test_copier_update_merges_template_and_project_code_changes(self) -> None:
        cases = {
            "python": (
                ("use_python=true",),
                "{% if use_python %}tests{% endif %}/run_pytest.py",
                "tests/run_pytest.py",
                "#",
            ),
            "rust": (
                ("use_python=false", "use_rust=true"),
                "{% if use_rust %}src{% endif %}/main.rs",
                "src/main.rs",
                "//",
            ),
            "chrome": (
                ("use_python=false", "use_chrome_extension=true"),
                "{% if use_chrome_extension %}src{% endif %}/background.ts.jinja",
                "src/background.ts",
                "//",
            ),
            "tauri": (
                ("use_python=false", "use_tauri=true"),
                "{% if use_tauri %}src{% endif %}/main.ts.jinja",
                "src/main.ts",
                "//",
            ),
        }

        for name, (answers, template_path, project_path, comment) in cases.items():
            with self.subTest(name=name):
                template_v1_content = (
                    f"{comment} template-standard-v1\n"
                    f"{comment} shared-seam\n"
                    f"{comment} project-hook\n"
                )
                template, template_starter = self.create_versioned_template(
                    template_path,
                    template_v1_content,
                )
                project = self.create_versioned_project(template, *answers)
                project_starter = project / project_path
                project_starter.write_text(
                    project_starter.read_text().replace(
                        "project-hook",
                        "project-customization",
                    )
                )
                project_owned = project / "project-owned.txt"
                project_owned.write_text("keep me\n")
                self.commit_repository(project, "project customization")

                template_starter.write_text(
                    template_starter.read_text().replace(
                        "template-standard-v1",
                        "template-standard-v2",
                    )
                )
                self.commit_repository(template, "template v2")

                updated = self.update_versioned_project(project)

                self.assertEqual(updated.returncode, 0, updated.stdout)
                merged = project_starter.read_text()
                self.assertIn("template-standard-v2", merged)
                self.assertIn("project-customization", merged)
                self.assertNotIn("<<<<<<<", merged)
                self.assertEqual(project_owned.read_text(), "keep me\n")

    def test_copier_update_propagates_every_managed_starter(self) -> None:
        cases = {
            "python_application": (
                ("use_python=true",),
                (
                    ManagedStarter(
                        "{% if use_python %}src{% endif %}/.gitkeep",
                        "src/.gitkeep",
                        "# template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_python %}stubs{% endif %}/__init__.py",
                        "stubs/__init__.py",
                        "# template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_python %}tests{% endif %}/__init__.py",
                        "tests/__init__.py",
                        "# template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_python %}tests{% endif %}/run_pytest.py",
                        "tests/run_pytest.py",
                        "# template-code-update",
                    ),
                ),
            ),
            "rust": (
                ("use_python=false", "use_rust=true"),
                (
                    ManagedStarter(
                        "{% if use_rust %}src{% endif %}/main.rs",
                        "src/main.rs",
                        "// template-code-update",
                    ),
                ),
            ),
            "chrome": (
                ("use_python=false", "use_chrome_extension=true"),
                (
                    ManagedStarter(
                        "{% if use_chrome_extension %}src{% endif %}/background.ts.jinja",
                        "src/background.ts",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_chrome_extension %}src{% endif %}/lib/extension-title.ts",
                        "src/lib/extension-title.ts",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_chrome_extension %}src{% endif %}/popup.css",
                        "src/popup.css",
                        "/* template-code-update */",
                    ),
                    ManagedStarter(
                        "{% if use_chrome_extension %}src{% endif %}/popup.html.jinja",
                        "src/popup.html",
                        "<!-- template-code-update -->",
                    ),
                    ManagedStarter(
                        "{% if use_chrome_extension %}src{% endif %}/popup.ts.jinja",
                        "src/popup.ts",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_chrome_extension %}tests{% endif %}/lib/extension-title.test.ts",
                        "tests/lib/extension-title.test.ts",
                        "// template-code-update",
                    ),
                ),
            ),
            "tauri": (
                ("use_python=false", "use_tauri=true"),
                (
                    ManagedStarter(
                        "{% if use_tauri %}index.html{% endif %}.jinja",
                        "index.html",
                        "<!-- template-code-update -->",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src{% endif %}/lib/greeting.ts",
                        "src/lib/greeting.ts",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src{% endif %}/lib/tauri-gui.ts",
                        "src/lib/tauri-gui.ts",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src{% endif %}/lib/tauri-gui.css",
                        "src/lib/tauri-gui.css",
                        "/* template-code-update */",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src{% endif %}/main.ts.jinja",
                        "src/main.ts",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src{% endif %}/styles.css",
                        "src/styles.css",
                        "/* template-code-update */",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}tests{% endif %}/lib/greeting.test.ts",
                        "tests/lib/greeting.test.ts",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src-tauri{% endif %}/build.rs",
                        "src-tauri/build.rs",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src-tauri{% endif %}/src/lib.rs.jinja",
                        "src-tauri/src/lib.rs",
                        "// template-code-update",
                    ),
                    ManagedStarter(
                        "{% if use_tauri %}src-tauri{% endif %}/src/main.rs.jinja",
                        "src-tauri/src/main.rs",
                        "// template-code-update",
                    ),
                ),
            ),
        }

        for name, (answers, starters) in cases.items():
            with self.subTest(name=name):
                template = self.copy_template_repository()
                self.commit_repository(template, "template v1")
                project = self.create_versioned_project(template, *answers)

                for starter in starters:
                    template_starter = template / "template" / starter.template_path
                    template_starter.write_text(
                        template_starter.read_text() + f"\n{starter.marker}\n"
                    )
                self.commit_repository(template, "template code update")

                updated = self.update_versioned_project(project)

                self.assertEqual(updated.returncode, 0, updated.stdout)
                for starter in starters:
                    self.assertIn(
                        starter.marker,
                        (project / starter.project_path).read_text(),
                    )

    def test_tauri_project_owned_branding_asset_survives_codebase_update(
        self,
    ) -> None:
        for project_state in ProjectFileState:
            with self.subTest(project_state=project_state.value):
                template = self.copy_template_repository()
                self.commit_repository(template, "template v1")
                customized_branding = b"project branding"
                project, project_icon, expected_branding = (
                    self.create_tauri_project_with_branding_asset_state(
                        template,
                        project_state,
                        customized_branding,
                    )
                )
                self.assert_project_owned_branding_asset_survives_codebase_update(
                    template,
                    project,
                    project_icon,
                    expected_branding,
                )


    def test_copier_update_surfaces_conflicting_code_changes(self) -> None:
        template_path = "{% if use_rust %}src{% endif %}/main.rs"
        template, template_starter = self.create_versioned_template(
            template_path,
            "// shared-value-v1\n",
        )
        project = self.create_versioned_project(
            template,
            "use_python=false",
            "use_rust=true",
        )
        project_starter = project / "src/main.rs"
        project_starter.write_text("// project-value\n")
        self.commit_repository(project, "project customization")

        template_starter.write_text("// template-value-v2\n")
        self.commit_repository(template, "template v2")

        updated = self.update_versioned_project(project)

        self.assertEqual(updated.returncode, 0, updated.stdout)
        merged = project_starter.read_text()
        self.assertIn("<<<<<<< before updating", merged)
        self.assertIn("project-value", merged)
        self.assertIn("template-value-v2", merged)


    def test_initial_copy_migrates_existing_code_to_template_standard(self) -> None:
        cases = {
            "python": (
                ("use_python=true",),
                "tests/run_pytest.py",
                "import pytest",
            ),
            "rust": (
                ("use_python=false", "use_rust=true"),
                "src/main.rs",
                'println!("Hello, world!");',
            ),
            "chrome": (
                ("use_python=false", "use_chrome_extension=true"),
                "src/background.ts",
                "chrome.runtime.onInstalled.addListener",
            ),
            "tauri": (
                ("use_python=false", "use_tauri=true"),
                "src/main.ts",
                "registerGreetingForm",
            ),
        }

        for name, (answers, existing_path, template_standard) in cases.items():
            with self.subTest(name=name):
                destination_root = tempfile.TemporaryDirectory()
                self.addCleanup(destination_root.cleanup)
                destination = Path(destination_root.name).resolve() / "project"
                existing = destination / existing_path
                existing.parent.mkdir(parents=True)
                existing.write_text("project-owned code\n")

                preview = self.copy_template_into(
                    destination,
                    *answers,
                    overwrite=True,
                    pretend=True,
                )
                self.assertEqual(preview.returncode, 0, preview.stdout)
                self.assertEqual(existing.read_text(), "project-owned code\n")

                copied = self.copy_template_into(
                    destination,
                    *answers,
                    overwrite=True,
                )
                self.assertEqual(copied.returncode, 0, copied.stdout)
                migrated = existing.read_text()
                self.assertNotEqual(migrated, "project-owned code\n")
                self.assertIn(template_standard, migrated)
                self.assertTrue((destination / ".copier-answers.yml").is_file())

    def test_recopy_restores_deleted_template_code(self) -> None:
        cases = {
            "python_application": (("use_python=true",), "tests/run_pytest.py"),
            "rust": (("use_python=false", "use_rust=true"), "src/main.rs"),
            "chrome": (
                ("use_python=false", "use_chrome_extension=true"),
                "src/background.ts",
            ),
            "tauri": (("use_python=false", "use_tauri=true"), "index.html"),
        }

        for name, (answers, starter_path) in cases.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                starter = destination / starter_path
                starter.unlink()

                recopy = self.recopy_template(destination)

                self.assertEqual(recopy.returncode, 0, recopy.stdout)
                self.assertTrue(starter.exists())

    def test_newly_enabled_runtime_generates_its_starter_files(self) -> None:
        cases = {
            "python": (
                ("use_python=false",),
                "use_python: false",
                "use_python: true",
                "src/.gitkeep",
            ),
            "rust": (
                ("use_python=false",),
                "use_rust: false",
                "use_rust: true",
                "src/main.rs",
            ),
            "chrome": (
                ("use_python=false",),
                "use_chrome_extension: false",
                "use_chrome_extension: true",
                "src/background.ts",
            ),
            "tauri": (
                ("use_python=false",),
                "use_tauri: false",
                "use_tauri: true",
                "index.html",
            ),
        }

        for name, (
            initial_answers,
            old_answer,
            new_answer,
            starter_path,
        ) in cases.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*initial_answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                answers_path = destination / ".copier-answers.yml"
                answers = answers_path.read_text()
                self.assertIn(old_answer, answers)
                answers_path.write_text(answers.replace(old_answer, new_answer))

                recopy = self.recopy_template(destination)

                self.assertEqual(recopy.returncode, 0, recopy.stdout)
                self.assertTrue((destination / starter_path).is_file())

    def test_reenabled_runtime_restores_template_code(self) -> None:
        cases = {
            "python": (
                ("use_python=true",),
                "use_python: true",
                "use_python: false",
                "tests/run_pytest.py",
            ),
            "rust": (
                ("use_python=false", "use_rust=true"),
                "use_rust: true",
                "use_rust: false",
                "src/main.rs",
            ),
            "chrome": (
                ("use_python=false", "use_chrome_extension=true"),
                "use_chrome_extension: true",
                "use_chrome_extension: false",
                "src/background.ts",
            ),
            "tauri": (
                ("use_python=false", "use_tauri=true"),
                "use_tauri: true",
                "use_tauri: false",
                "index.html",
            ),
        }

        for name, (initial_answers, enabled, disabled, starter_path) in cases.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*initial_answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                starter = destination / starter_path
                starter.unlink()
                answers_path = destination / ".copier-answers.yml"

                answers = answers_path.read_text()
                self.assertIn(enabled, answers)
                answers_path.write_text(answers.replace(enabled, disabled))
                disabled_recopy = self.recopy_template(destination)
                self.assertEqual(disabled_recopy.returncode, 0, disabled_recopy.stdout)

                answers = answers_path.read_text()
                self.assertIn(disabled, answers)
                answers_path.write_text(answers.replace(disabled, enabled))
                enabled_recopy = self.recopy_template(destination)

                self.assertEqual(enabled_recopy.returncode, 0, enabled_recopy.stdout)
                self.assertTrue(starter.exists())

    def test_docker_quality_workflow_is_automatic(self) -> None:
        enabled, enabled_destination = self.copy_template(
            "use_docker=true",
        )
        self.assertEqual(enabled.returncode, 0, enabled.stdout)
        workflow = (
            enabled_destination / ".github/workflows/docker-quality-checks.yml"
        ).read_text()
        self.assertIn("  docker-quality-checks:", workflow)
        self.assertIn("docker buildx build --check", workflow)
        self.assertIn('DOCKERFILE_PATH: "Dockerfile"', workflow)
        self.assertIn('DOCKER_BUILD_CONTEXT: "."', workflow)
        self.assertNotIn('DOCKER_SMOKE_COMMAND', workflow)
        self.assertIn("docker/build-push-action@", workflow)
        self.assertIn('bash -- tests/docker_smoke.sh "$LOCAL_IMAGE"', workflow)


    def test_project_guidance_template_remains_empty(self) -> None:
        self.assertEqual(
            (TEMPLATE / ".codex/project.md.jinja").read_bytes(),
            b"",
            "Keep the project guidance template empty for every Copier answer; "
            "put common rules in AGENTS.md and language rules in language guidance.",
        )

    def assert_development_skills(self, destination: Path) -> None:
        root = destination.resolve()
        directory = root / ".agents/skills"
        names = {
            "mz-commit", "mz-create-pr", "mz-apply-copier-template",
            "mzz-apply-copier-pr", "mzz-finish-pr",
        }
        self.assertEqual({path.name for path in directory.iterdir()}, names)
        for source in (TEMPLATE / ".agents/skills").rglob("*"):
            if source.is_file():
                relative = source.relative_to(TEMPLATE)
                self.assertEqual((root / relative).read_bytes(), source.read_bytes(), relative)
        for name in names:
            entry = directory / name / "SKILL.md"
            prefix, frontmatter, body = entry.read_text().split("---\n", 2)
            self.assertEqual(prefix, "")
            metadata = yaml.safe_load(frontmatter)
            self.assertEqual(metadata["name"], name)
            self.assertTrue(metadata["description"].strip())
            self.assertTrue(body.strip())
            ui = yaml.safe_load((entry.parent / "agents/openai.yaml").read_text())["interface"]
            self.assertTrue(ui["display_name"].strip())
            self.assertTrue(ui["short_description"].strip())
            self.assertEqual(ui["default_prompt"].split()[0], f"${name}")

        guide = root / "docs/agents/skills.md"
        links = {}
        for path in (guide, *directory.rglob("*.md")):
            links[path] = set()
            for link in re.findall(r"\]\(([^)]+)\)", path.read_text()):
                if link.startswith("https://"):
                    self.assertTrue(link.startswith("https://github.com/mizucopo/repo-template/"))
                    continue
                target, _, fragment = link.partition("#")
                resolved = (path.parent / target).resolve() if target else path
                self.assertTrue(resolved.is_relative_to(root) and resolved.is_file(), (path, link))
                links[path].add(resolved)
                if fragment:
                    headings = re.findall(r"^#+ (.+)$", resolved.read_text(), re.MULTILINE)
                    self.assertIn(fragment, {h.lower().replace(" ", "-") for h in headings}, link)

        entries = {directory / name / "SKILL.md" for name in names}
        self.assertTrue(entries <= links[guide])
        common = {directory / name / "SKILL.md" for name in ("mz-commit", "mz-create-pr")}
        for name in ("mzz-apply-copier-pr", "mzz-finish-pr"):
            self.assertTrue(common <= links[directory / name / "SKILL.md"])
        self.assertIn(directory / "mz-apply-copier-template/SKILL.md",
                      links[directory / "mzz-apply-copier-pr/SKILL.md"])
        self.assertIn(root / "docs/agents/readme.md",
                      links[directory / "mzz-apply-copier-pr/SKILL.md"])
        linked = set().union(*links.values())
        self.assertTrue(set(directory.rglob("references/*.md")) <= linked)
        for guide_name in ("commits", "create-pr", "codex-review", "issue-tracker"):
            self.assertIn(root / f"docs/agents/{guide_name}.md", linked)
        self.assertIn(root / "CONTRIBUTING.md", linked)

    def test_common_label_sync_only_creates_missing_names(self) -> None:
        result, root = self.copy_template()
        self.assertEqual(result.returncode, 0, result.stdout)
        guide = (root / "docs/agents/triage-labels.md").read_text()
        sync = guide.split("## 下流リポジトリへの同期")[1].split("```sh\n")[1].split("```")[0]
        labels = root / "labels"
        gh = root / "gh"
        gh.write_text("""#!/bin/sh
case "$*" in
    "api --hostname github.com --paginate repos/OWNER/REPO/labels --jq .[].name")
        cat labels
        test ! -f list-failed ;;
    "label create "*" --repo github.com/OWNER/REPO --description "*)
        test "$#" = 7 && test -n "$7" || exit 1
        test "$3" != blocked || test ! -f create-failed || exit 1
        echo "$3" >> labels ;;
    *) exit 1 ;;
esac
""")
        gh.chmod(0o755)

        def run_sync() -> int:
            return subprocess.run(
                ["sh", "-c", sync], cwd=root, env={"PATH": f"{root}:{os.defpath}"},
                check=False,
            ).returncode

        labels.write_text("")
        (root / "list-failed").touch()
        self.assertNotEqual(run_sync(), 0)
        self.assertEqual(labels.read_text(), "")
        (root / "list-failed").unlink()
        (root / "create-failed").touch()
        self.assertNotEqual(run_sync(), 0)
        self.assertNotIn("dependencies", labels.read_text())
        (root / "create-failed").unlink()
        self.assertEqual(run_sync(), 0)
        self.assertCountEqual(labels.read_text().splitlines(), COMMON_LABELS)

        initial = ["blocked", "needs-info", "Implementation:Cloud", "release:patch", "rust"]
        labels.write_text("\n".join(initial) + "\n")
        for _ in range(2):
            self.assertEqual(run_sync(), 0)
            self.assertCountEqual(
                labels.read_text().splitlines(),
                initial + ["implementation:local", "implementation:manual",
                           "release:major", "release:minor", "dependencies"],
            )

    def test_update_adds_labels_without_changing_dependency_or_ci_rules(self) -> None:
        template = self.copy_template_repository()
        source = next((template / "template/.github").glob("*dependabot.yml*"))
        current = source.read_text()
        source.write_text(current.replace('    labels: ["dependencies"]\n', ''))
        definitions = template / "template/docs/agents/labels.tsv"
        definitions.unlink()
        self.commit_repository(template, "before common labels")
        project = self.create_versioned_project(
            template, "use_rust=true", "use_tauri=true", "use_docker=true", "release_type=tauri",
        )
        config = project / ".github/dependabot.yml"
        previous = yaml.safe_load(config.read_text())
        workflows = project / ".github/workflows"
        original = {path: path.read_bytes() for path in workflows.glob("*.yml")}
        source.write_text(current)
        shutil.copyfile(TEMPLATE / "docs/agents/labels.tsv", definitions)
        self.commit_repository(template, "common labels")
        result = self.update_versioned_project(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        updated = yaml.safe_load(config.read_text())
        for update in updated["updates"]:
            self.assertEqual(update.pop("labels"), ["dependencies"])
        self.assertEqual(updated, previous)
        self.assertEqual({path: path.read_bytes() for path in workflows.glob("*.yml")}, original)
        self.assertEqual((project / "docs/agents/labels.tsv").read_bytes(), definitions.read_bytes())
        self.assertFalse(list(project.rglob("*.rej")))

    def test_automated_issue_scheduling_guidance(self) -> None:
        result, root = self.copy_template()
        self.assertEqual(result.returncode, 0, result.stdout)
        guides = root / "docs/agents"
        skills = root / ".agents/skills"
        for path in (root / "AGENTS.md", *guides.glob("*.md"), *skills.rglob("*.md")):
            self.assertNotRegex(path.read_text(), r"同時(?:に)?\s*1\s*件|one issue per repo", path)

        tracker = (guides / "issue-tracker.md").read_text()
        examples = {}
        for line in tracker.splitlines():
            if line.startswith("|") and line.count("|") == 4:
                case, example, decision = (cell.strip() for cell in line.split("|")[1:-1])
                examples[case] = (example, decision)
        for case, reason, decision in (
            ("独立", "手動マージ待ち", "並列"),
            ("依存", "別ファイル", "直列"),
            ("競合", "Windows 実機", "直列"),
            ("不明", "外部サービス", "直列（確認まで保留）"),
        ):
            with self.subTest(case=case):
                example, actual = examples[case]
                self.assertIn(reason, example)
                self.assertEqual(actual, decision)

        for rule in (
            "候補選定時、実装直前、各外部書き込みの直前、PR 完了判定時",
            "同一 Issue のタスク・実装・PR を重複させません", "同時に選んだ候補同士",
            "変更ファイル、生成物、共有設定", "機能の意味的依存", "別ファイルでも独立とは限りません",
            "OS、実機、テスト環境、外部サービス", "Cloud と Local の間でも",
            "同一リポジトリでも並列", "手動作業や既存の自動化を優先", "独立性が不明",
            "Issue ごとに隔離した作業領域", "Issue ごとに隔離された Codex 管理ワークツリー",
            "手動マージ待ちを含む各自動実装 PR", "最新の base・head・マージ候補",
            "全該当 CI と公式の外部 Codex レビューを取り直し", "未解決指摘・競合・保護条件を再確認",
        ):
            self.assertIn(rule, tracker)
        self.assertIn("head 単独の検査を含む全該当 CI を取り直します",
                      (guides / "codex-review.md").read_text())
        finish = (skills / "mzz-finish-pr/SKILL.md").read_text()
        for phrase in ("independent Issues in parallel", "Serialize conflicts, dependencies",
                       "repeat all applicable CI and official GitHub Codex review"):
            self.assertIn(phrase, finish)
        shared = (skills / "mz-create-pr/references/release-classification.md").read_text()
        for text in (finish, shared):
            self.assertIn("/docs/agents/issue-tracker.md", text)
            self.assertIn("external write", text)

    def test_agent_workflow_guidance_and_docs_are_generated(self) -> None:
        configurations = {
            "default": ((), set()),
            "no_version": (("project_version=",), set()),
            "docker": (("use_docker=true",), set()),
            "python": (("use_python=true",), {"python"}),
            "rust": (("use_rust=true",), {"rust"}),
            "tauri": (("use_tauri=true",), {"typescript", "rust"}),
            "chrome": (("use_chrome_extension=true",), {"typescript"}),
            "rust_tauri_docker": (
                ("use_rust=true", "use_tauri=true", "use_docker=true"),
                {"rust", "typescript"},
            ),
            "python_rust_chrome": (
                ("use_python=true", "use_rust=true", "use_chrome_extension=true"),
                {"python", "rust", "typescript"},
            ),
        }
        commands = {
            "python": ("uv sync --locked", "uv run --frozen task check"),
            "typescript": ("npm ci", "npm run check"),
            "rust": (
                "cargo fmt --all --check",
                "cargo clippy --locked --all-targets --all-features -- -D warnings",
                "cargo test --locked --all-targets --all-features",
            ),
        }
        task_docs = {
            "docs/agents/readme.md": (
                "GUI", "CLI", "Docker", "Exporter", "ブラウザー拡張", "インフラ構築",
                "ワークフロー", "Web サイト", "配布リポジトリ", "テンプレート",
                "accept_contributions", "募集・非募集", "Mermaid", "正本", "Git 履歴",
                "定例更新 Issue", "同じ PR", "確認範囲", "修正差分", "検証した手順と結果",
            ),
            "docs/agents/skills.md": (),
            "docs/agents/commits.md": ("git diff --cached", "git show"),
            "docs/agents/create-pr.md": ("index", "head", "base", "CONTRIBUTING.md"),
            "docs/agents/codex-review.md": ("@codex review", "head", "base", "5 分"),
            "docs/agents/issue-tracker.md": (
                "git remote -v", "gh issue create --repo", "gh issue view", "--comments",
                "--json state,body,labels,comments", "`blocked`", "ブロック理由", "解除条件", "確認日時",
                "既存 Issue に後から", "付与者の権限が確認できない場合は着手しません",
                "外部書き込みの直前", "後続は保留", "安全な地点で停止",
                "未コミットの変更を削除せず", "Local に切り替えません", "オフライン時は待機",
                "`blocked` だけを外しても、新たな実装許可にはなりません",
                "操作した人と日時", "履歴や承認が不明なら保留",
                "`implementation:cloud` が残り、再開の承認なし → 保留",
                "`implementation:local` が残り、再開の承認なし → 保留",
                "解除後に所有者が `implementation:local` を再指定 → 再判定",
                "今回の解除時に `implementation:cloud` で再開する事前承認あり → 再判定",
                "事前承認があっても旧ラベルと `implementation:manual` が併存 → 手動対応",
                "非 Draft PR", "必須 CI と公式の外部 Codex レビュー", "マージは所有者が手動",
                "未解決指摘・競合・未充足の保護条件がなく", "判断待ちと完了以外の進捗は通知しません",
            ),
            "docs/agents/triage-labels.md": (
                "実装方式ラベルなしも手動対応", "正規の発行者とアプリ", "ラベル・タイトル・ブランチ名だけで信用しません",
                "旧分類の削除や同期も新しい実装許可にはなりません",
                "未解決の保留", "削除は所有者の別途承認", "ラベル変更履歴", "予定済みタスク",
                "`blocked` が最優先", "実装方式ラベルが複数なら保留",
                "`ready-for-agent` 単独では自動着手しません",
                "旧ラベルや他の実装方式と併存しても手動対応を優先",
                "`needs-info`、`needs-triage`、`ready-for-human`、`wontfix` など、"
                "未解決・人の判断待ち・対応しない分類が一つでもあれば自動着手しません",
            ),
            "docs/agents/domain.md": ("CONTEXT.md",),
        }
        for name, (answers, expected_languages) in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(
                    "project_name=sample-app", *answers
                )
                self.assertEqual(result.returncode, 0, result.stdout)

                self.assert_development_skills(destination)
                self.assertFalse((destination / "README.md").exists())
                agents_guidance = (destination / "AGENTS.md").read_text()
                project_guidance = (destination / ".codex/project.md").read_text()
                language_paths = sorted((destination / ".codex/languages").glob("*.md"))
                guides = {path.stem: path.read_text() for path in language_paths}
                self.assertEqual(guides.keys(), expected_languages)
                self.assertEqual(project_guidance, "")
                self.assertIn("sample-app", agents_guidance)
                self.assertLess(len(agents_guidance.splitlines()), 70)
                self.assertFalse((destination / "AGENTS.repo.md").exists())
                self.assertFalse((destination / "CLAUDE.md").exists())
                for personal_path in ("~/.codex", ".agents/skills/", "SKILL.md"):
                    self.assertNotIn(personal_path, agents_guidance)

                expected_links = {"CONTRIBUTING.md", ".codex/project.md", *task_docs}
                expected_links.update(
                    f".codex/languages/{language}.md" for language in expected_languages
                )
                if "use_docker=true" in answers:
                    expected_links.add("docs/docker-build-context.md")
                links = re.findall(r"\]\(([^)]+)\)", agents_guidance)
                self.assertCountEqual(links, expected_links)
                for link in links:
                    self.assertTrue((destination / link).is_file(), link)
                for path in language_paths:
                    for link in re.findall(r"\]\(([^)]+)\)", guides[path.stem]):
                        if not link.startswith("https://"):
                            self.assertTrue((path.parent / link).is_file(), link)

                for rule in (
                    "non-`main`", "quality gates", "subagent", "@codex review",
                    "`blocked` overrides `ready-for-agent`", "Require a single owner-authorized",
                    "independent Issues in parallel", "Serialize conflicting, dependent or uncertain work",
                    "copier update --trust --defaults --vcs-ref HEAD", "copier recopy",
                ):
                    self.assertIn(rule, agents_guidance)
                for relative_path, required_content in task_docs.items():
                    document = destination / relative_path
                    content = document.read_text()
                    self.assertEqual(content, (TEMPLATE / relative_path).read_text())
                    for link in re.findall(r"\]\(([^)]+)\)", content):
                        if not link.startswith("https://"):
                            self.assertTrue((document.parent / link.split("#")[0]).is_file(), link)
                    for expected in required_content:
                        self.assertIn(expected, content)

                rows = (destination / "docs/agents/labels.tsv").read_text().splitlines()
                self.assertEqual(rows[0], "用途\tラベル\t説明")
                self.assertEqual(len(rows[1:]), len(COMMON_LABELS))
                purposes = {}
                for row in rows[1:]:
                    scope, label, description = row.split("\t")
                    self.assertTrue(description.strip())
                    if label == "blocked":
                        self.assertEqual(description, "着手保留・解除条件待ち")
                    if label == "implementation:manual":
                        self.assertEqual(description, "自動着手せず手動対応")
                    purposes[label] = scope
                self.assertEqual(purposes, COMMON_LABELS)
                for path in ("CONTRIBUTING.md", ".github/pull_request_template.md",
                             ".agents/skills/mz-create-pr/references/release-classification.md"):
                    self.assertIn("`dependencies`", (destination / path).read_text())

                for language, checks in commands.items():
                    # Tauri uses npm for the shell, even if no root Rust crate exists.
                    enabled = language in expected_languages
                    if language == "rust":
                        enabled = "use_rust=true" in answers
                    for command in checks:
                        self.assertNotIn(command, agents_guidance)
                        self.assertEqual(command in guides.get(language, ""), enabled, command)
                if "use_tauri=true" in answers:
                    self.assertIn("src-tauri/", agents_guidance)
                    self.assertIn("npm run tauri -- dev", guides["typescript"])
                    self.assertIn("check-credential-contract.py", guides["typescript"])
                    self.assertIn("src-tauri/Cargo.lock", guides["rust"])
                    self.assertIn(".codex/languages/typescript.md", guides["rust"])
                example = destination / "docs/chrome-content-scripts.md"
                chrome = "use_chrome_extension=true" in answers
                self.assertEqual(example.is_file(), chrome)
                typescript = guides.get("typescript", "")
                self.assertNotIn("esbuild", typescript)
                self.assertEqual(f"](../../docs/{example.name})" in typescript, chrome)
                if chrome:
                    self.assertIn("dist/", agents_guidance)
                    self.assertNotIn("src-tauri/", agents_guidance)
                    self.assertIn("Manifest V3", typescript)
                    self.assertIn("content_scripts", typescript)
                    self.assertIn("npm install -D esbuild", example.read_text())
                    self.assertIn('"postbuild"', example.read_text())

    def test_copier_update_preserves_project_guidance(self) -> None:
        template = self.copy_template_repository()
        self.commit_repository(template, "template")
        project = self.create_versioned_project(template, "use_python=true")
        local = project / ".codex/project.md"
        custom = "Run the product integration tests with `make integration`.\n"
        local.write_text(custom)
        self.commit_repository(project, "custom project instructions")

        result = self.update_versioned_project(project, "use_chrome_extension=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(local.read_text(), custom)
        self.assertFalse(list(project.rglob("*.rej")))
        guidance = (project / "AGENTS.md").read_text()
        for name in ("project", "languages/python", "languages/typescript"):
            self.assertIn(f"](.codex/{name}.md)", guidance)
        self.assertTrue((project / "docs/chrome-content-scripts.md").is_file())

    def run_preparation_version_reader(self, destination: Path) -> subprocess.CompletedProcess[str]:
        self.commit_repository(destination, "version fixture")
        script = """
import importlib.util, os, sys
from pathlib import Path
root = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location('release', root / '.github/scripts/release.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
try:
    git = m.Git(root)
    version = m.read_version(git, 'HEAD', m.policy_at(git, 'HEAD'))
    Path(os.environ['GITHUB_OUTPUT']).write_text('version=' + version + '\\n')
except m.PreparationError as exc:
    print(exc, file=sys.stderr)
    sys.exit(1)
"""
        return subprocess.run(['python3', '-c', script, str(destination)],
            env={**os.environ, 'GITHUB_OUTPUT': str(destination / 'github-output.txt')},
            capture_output=True, text=True)

    @staticmethod
    def workflow_step_script(
        destination: Path,
        workflow_name: str,
        step_name: str,
    ) -> str:
        workflow = yaml.safe_load((destination / '.github/workflows' / workflow_name).read_text())
        return next(step['run'] for job in workflow['jobs'].values()
                    for step in job['steps'] if step.get('name') == step_name)

    @staticmethod
    def run_process(
        command: list[str],
        destination: Path,
        *,
        env: dict[str, str] | None = None,
        script: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command,
            input=f"{script}\n" if script is not None else None,
            cwd=destination,
            check=False,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def test_chrome_manifest_json_values_are_escaped(self) -> None:
        name = 'Quote " Name \\ Test'
        description = 'Description with "quote" and \\ slash'

        result, destination = self.copy_template(
            "use_chrome_extension=true",
            f"chrome_extension_name={name}",
            f"project_description={description}",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        manifest = json.loads((destination / "src/manifest.json").read_text())
        package = json.loads((destination / "package.json").read_text())

        self.assertEqual(manifest["name"], name)
        self.assertEqual(manifest["description"], description)
        self.assertEqual(package["description"], description)

    def test_chrome_package_author_is_escaped(self) -> None:
        author_name = 'Quote " Author \\ Name'

        result, destination = self.copy_template(
            "use_chrome_extension=true",
            f"author_name={author_name}",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        package = json.loads((destination / "package.json").read_text())

        self.assertEqual(package["author"], author_name)

    def test_node_runtime_support_uses_typescript_7_oxlint_toolchain(self) -> None:
        configurations = {
            "chrome": ("use_python=false", "use_chrome_extension=true"),
            "tauri": ("use_python=false", "use_tauri=true"),
        }

        for name, answers in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                package = json.loads((destination / "package.json").read_text())
                dev_dependencies = package["devDependencies"]

                self.assertEqual(dev_dependencies["typescript"], "^7.0.2")
                self.assertEqual(dev_dependencies["oxlint"], "^1.95.0")
                self.assertEqual(
                    dev_dependencies["oxlint-tsgolint"],
                    "^7.0.2006",
                )
                for obsolete_dependency in (
                    "@eslint/js",
                    "eslint",
                    "globals",
                    "typescript-eslint",
                ):
                    self.assertNotIn(obsolete_dependency, dev_dependencies)
                self.assertEqual(
                    package["scripts"]["lint"],
                    "oxlint --type-aware --deny-warnings .",
                )

                oxlint_config = json.loads(
                    (destination / ".oxlintrc.json").read_text()
                )
                self.assertTrue(oxlint_config["options"]["typeAware"])
                self.assertTrue(
                    any(
                        "typescript" in override.get("plugins", [])
                        for override in oxlint_config["overrides"]
                    )
                )
                self.assertFalse((destination / "eslint.config.mjs").exists())

    def test_release_workflows_use_stable_copier_author(self) -> None:
        author_name = 'Quote " Release \\ Author'
        author_email = "release+tag@example.com"
        configurations = {
            "release": (
                (
                    "use_python=false",
                    "release_type=standard",
                ),
                "release.yml",
            ),
            "docker_release": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                ),
                "docker-release.yml",
            ),
            "chrome_extension_release": (
                (
                    "use_python=false",
                    "use_chrome_extension=true",
                    "release_type=chrome-extension",
                ),
                "chrome-extension-release.yml",
            ),
            "tauri_release": (
                ("use_tauri=true", "release_type=tauri"),
                "tauri-build.yml",
            ),
        }

        for name, (answers, workflow_name) in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(
                    *answers,
                    f"author_name={author_name}",
                    f"author_email={author_email}",
                )
                self.assertEqual(result.returncode, 0, result.stdout)

                workflow = (
                    destination / ".github/workflows" / workflow_name
                ).read_text()
                self.assertIn(
                    f"GIT_AUTHOR_NAME: {json.dumps(author_name)}",
                    workflow,
                )
                self.assertIn(
                    f"GIT_AUTHOR_EMAIL: {json.dumps(author_email)}",
                    workflow,
                )
                self.assertNotIn("Read git author", workflow)
                self.assertNotIn("git log -1", workflow)
                self.assertNotIn("steps.author.outputs", workflow)

                copier_answers = (destination / ".copier-answers.yml").read_text()
                self.assertIn(author_email, copier_answers)

    def test_release_workflows_use_tag_as_release_title(self) -> None:
        configurations = {
            "release": (
                ("use_python=false", "release_type=standard"),
                "release.yml",
            ),
            "docker": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                ),
                "docker-release.yml",
            ),
            "ecr": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                    "use_aws_ecr=true",
                ),
                "docker-release.yml",
            ),
            "chrome": (
                (
                    "use_python=false",
                    "use_chrome_extension=true",
                    "release_type=chrome-extension",
                ),
                "chrome-extension-release.yml",
            ),
            "tauri": (
                ("use_tauri=true", "release_type=tauri"),
                "tauri-build.yml",
            ),
        }

        for name, (answers, workflow_name) in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)
                workflow = (
                    destination / ".github/workflows" / workflow_name
                ).read_text()
                if name == "tauri":
                    self.assertIn('-f name="$TAG"', workflow)
                    self.assertEqual(workflow.count("-f name="), 1)
                else:
                    script = self.workflow_step_script(
                        destination, workflow_name, "Create draft" if name == "chrome" else "Create GitHub Release"
                    )
                    self.assertEqual(script, "python3 -I .github/scripts/release.py create")
                    import runpy
                    from unittest import mock
                    create_release = runpy.run_path(str(destination / ".github/scripts/release.py"))["create_release"]
                    for tag in ("1.2.3", "v1.2.3", "1.2.3-rc.1"):
                        with self.subTest(name=name, tag=tag):
                            gh = mock.Mock()
                            gh.pages.return_value = []
                            def repo(path, **kwargs):
                                if "/git/ref/tags/" in path:
                                    return {"object": {"sha": "a" * 40}}
                                if path.endswith("generate-notes"):
                                    return {"body": "notes"}
                                return {"id": 42, **kwargs["payload"]}
                            gh.repo.side_effect = repo
                            with mock.patch.dict(os.environ, {"RELEASE_NOTES_PATH": "", "RELEASE_DRAFT": "false"}):
                                self.assertEqual(create_release(gh, {"release_tag": tag, "is_prerelease": False}), 42)
                            self.assertEqual(gh.repo.call_args.kwargs["payload"]["name"], tag)

    def test_generated_release_workflows_pass_git_diff_check(self) -> None:
        configurations = {
            "release": (
                "use_python=false",
                "release_type=standard",
            ),
            "docker_release": (
                "use_python=false",
                "use_docker=true",
                "release_type=docker",
            ),
            "chrome_extension_release": (
                "use_python=false",
                "use_chrome_extension=true",
                "release_type=chrome-extension",
            ),
            "tauri_release": (
                "use_tauri=true",
                "release_type=tauri",
            ),
        }

        for name, answers in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                for command in (("init",), ("add", ".")):
                    git_result = self.run_process(
                        ["git", *command],
                        destination,
                    )
                    self.assertEqual(git_result.returncode, 0, git_result.stdout)

                check_result = self.run_process(
                    ["git", "diff", "--cached", "--check"],
                    destination,
                )
                self.assertEqual(check_result.returncode, 0, check_result.stdout)

    def test_docker_release_publishes_all_pr_targets_with_qemu(self) -> None:
        for use_ecr in (False, True):
            with self.subTest(ecr=use_ecr):
                result, destination = self.copy_template(
                    "use_docker=true", "release_type=docker",
                    f"use_aws_ecr={str(use_ecr).lower()}",
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                workflows = destination / ".github/workflows"
                pr = yaml.safe_load((workflows / "docker-quality-checks.yml").read_text())
                matrix = pr["jobs"]["docker-quality-platforms"]["strategy"]["matrix"]["include"]
                targets = [item["platform"] for item in matrix]
                self.assertEqual(targets, ["linux/amd64", "linux/arm64"])
                jobs = yaml.safe_load((workflows / "docker-release.yml").read_text())["jobs"]
                steps = jobs["release"]["steps"]
                build = next(s for s in steps if s.get("id") == "build-image")
                self.assertEqual(build["with"]["platforms"].split(","), targets)
                self.assertEqual(build["if"], "steps.release-state.outputs.tag_exists != 'true'")
                qemu = next(s for s in steps if s.get("name") == "Set up QEMU")
                self.assertEqual(qemu["if"], build["if"])
                self.assertRegex(qemu["uses"], r"docker/setup-qemu-action@[0-9a-f]{40}")
                self.assertEqual(qemu["with"]["platforms"], "arm64")
                buildx = next(s for s in steps if s.get("name") == "Set up Docker Buildx")
                self.assertLess(steps.index(qemu), steps.index(buildx))
                latest = self.workflow_step_script(
                    destination, "docker-release.yml", "Publish latest image"
                )
                self.assertEqual(latest.strip(),
                    'docker buildx imagetools create --prefer-index=false --tag "$IMAGE_REPOSITORY:latest" "$IMAGE_REPOSITORY:$TAG"')
                self.assertNotIn("platforms", str(jobs["promote-latest"]))
                self.assertNotIn("setup-qemu", str(jobs["promote-latest"]))

    def test_copier_update_retires_docker_quality_targets(self) -> None:
        template = self.copy_template_repository()
        config = template / "copier.yml"
        current = config.read_text()
        config.write_text(current + "\ndocker_quality_targets:\n  type: yaml\n  default: []\n")
        self.commit_repository(template, "Template with configurable Docker platforms")
        projects = [
            self.create_versioned_project(
                template, "use_docker=true", "release_type=docker",
                f"docker_quality_targets={targets}",
            )
            for targets in ("[]", "[amd64,arm64-qemu]", "[amd64,arm64-native]")
        ]
        config.write_text(current)
        self.commit_repository(template, "Standardize Docker targets")
        for project in projects:
            self.assertIn("docker_quality_targets:", (project / ".copier-answers.yml").read_text())
            updated = self.update_versioned_project(project)
            self.assertEqual(updated.returncode, 0, updated.stdout)
            self.assertNotIn("docker_quality_targets:", (project / ".copier-answers.yml").read_text())
            workflows = project / ".github/workflows"
            self.assertIn("ubuntu-24.04-arm", (workflows / "docker-quality-checks.yml").read_text())
            self.assertIn('platforms: "linux/amd64,linux/arm64"', (workflows / "docker-release.yml").read_text())

    def test_docker_hub_ignores_legacy_login_and_image_overrides(
        self,
    ) -> None:
        result, destination = self.copy_template(
            "use_python=false",
            "use_docker=true",
            "release_type=docker",
            "docker_registry=image-owner",
            "docker_login_username=release-bot",
            "docker_image_name=unused",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        docker_release = (
            destination / ".github/workflows/docker-release.yml"
        ).read_text()
        pr_tag_check = (
            destination / ".github/release.json"
        ).read_text()

        self.assertIn('DOCKERHUB_USERNAME: "image-owner"', docker_release)
        self.assertNotIn("DOCKERHUB_USERNAME", pr_tag_check)
        self.assertIn('"repository": "image-owner/test-project"', pr_tag_check)
        self.assertIn('username: "image-owner"', docker_release)
        self.assertIn(
            'IMAGE_REPOSITORY: "image-owner/test-project"',
            docker_release,
        )
        self.assertIn('--tag "$IMAGE_REPOSITORY:latest"', docker_release)
        self.assertNotIn("release-bot/test-project", docker_release)

        copier_answers = (destination / ".copier-answers.yml").read_text()
        self.assertIn("docker_registry: image-owner", copier_answers)
        self.assertNotIn("docker_login_username", copier_answers)
        self.assertNotIn("docker_image_name", copier_answers)

    def test_docker_hub_login_username_defaults_to_image_namespace(self) -> None:
        result, destination = self.copy_template(
            "use_python=false",
            "use_docker=true",
            "release_type=docker",
            "docker_registry=image-owner",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        docker_release = (
            destination / ".github/workflows/docker-release.yml"
        ).read_text()
        self.assertIn('DOCKERHUB_USERNAME: "image-owner"', docker_release)
        self.assertIn('username: "image-owner"', docker_release)

    def test_ecr_registry_uses_account_and_region(self) -> None:
        registry = "123456789012.dkr.ecr.ap-northeast-1.amazonaws.com"
        result, destination = self.copy_template(
            "use_python=false",
            "use_docker=true",
            "release_type=docker",
            "use_aws_ecr=true",
            "aws_account_id=123456789012",
            "aws_region=ap-northeast-1",
            "docker_registry=123456789012.dkr.ecr.us-east-1.amazonaws.com",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        docker_release = (
            destination / ".github/workflows/docker-release.yml"
        ).read_text()
        self.assertIn(
            f'IMAGE_REPOSITORY: "{registry}/test-project"',
            docker_release,
        )
        self.assertIn('--tag "$IMAGE_REPOSITORY:latest"', docker_release)
        self.assertNotIn("DOCKERHUB_USERNAME", docker_release)

        copier_answers = (destination / ".copier-answers.yml").read_text()
        self.assertNotIn("docker_registry:", copier_answers)
        self.assertIn(f"tags: {registry}/test-project:", docker_release)
        self.assertIn(f'image="{registry}/test-project@$DIGEST"', docker_release)
        self.assertNotIn("docker_login_username", copier_answers)

    def test_release_workflows_classify_partial_release_states(self) -> None:
        configurations = {
            "release": (
                (
                    "use_python=false",
                    "release_type=standard",
                ),
                "release.yml",
            ),
            "docker_release": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                ),
                "docker-release.yml",
            ),
            "chrome_extension_release": (
                (
                    "use_python=false",
                    "use_chrome_extension=true",
                    "release_type=chrome-extension",
                ),
                "chrome-extension-release.yml",
            ),
        }

        for name, (answers, workflow_name) in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                origin = destination.parent / "origin.git"
                git_commands = (
                    ("init", "--initial-branch=main"),
                    ("config", "user.name", "Release Test"),
                    ("config", "user.email", "release-test@example.com"),
                    ("add", "."),
                    ("commit", "-m", "Initial release commit"),
                    ("init", "--bare", "--initial-branch=main", str(origin)),
                    ("remote", "add", "origin", str(origin)),
                )
                for command in git_commands:
                    git_result = self.run_process(
                        ["git", *command],
                        destination,
                    )
                    self.assertEqual(git_result.returncode, 0, git_result.stdout)

                fake_bin = destination.parent / "bin"
                fake_bin.mkdir()
                python = fake_bin / "python3"
                python.write_text(
                    '#!/bin/bash\n'
                    '[[ "$1 $2 $3" == "-I .github/scripts/release.py read-api" ]] || exit 1\n'
                    'case "$FAKE_HTTP_STATUS" in\n'
                    '  404) echo null ;;\n'
                    "  200) printf '{\"id\":1,\"draft\":false,\"tag_name\":\"%s\",\"assets\":[{\"name\":\"%s\"}]}\\n' "
                    '"$TAG" "${FAKE_ASSET_NAME:-other.zip}" ;;\n'
                    '  *) echo "HTTP $FAKE_HTTP_STATUS" >&2; exit 1 ;;\n'
                    'esac\n'
                )
                python.chmod(0o755)
                state_script = self.workflow_step_script(
                    destination,
                    workflow_name,
                    "Inspect GitHub Release" if name == 'docker_release' else "Inspect release state",
                )
                output_path = destination / "github-output.txt"
                state_env = {
                    **os.environ,
                    "FAKE_HTTP_STATUS": "404",
                    "GH_TOKEN": "test-token",
                    "GITHUB_API_URL": "https://api.github.example",
                    "GITHUB_OUTPUT": str(output_path),
                    "GITHUB_REPOSITORY": "owner/project",
                    "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
                    "TAG": "0.1.0",
                }
                if workflow_name == "chrome-extension-release.yml":
                    state_env["RELEASE_ASSET_NAME"] = "project-0.1.0.zip"

                missing_result = self.run_process(
                    ["bash"], destination, env=state_env, script=state_script
                )
                self.assertEqual(missing_result.returncode, 0, missing_result.stdout)
                self.assertIn("tag_exists=false", output_path.read_text())
                self.assertIn("release_exists=false", output_path.read_text())

                output_path.unlink()
                release_only_result = self.run_process(
                    ["bash"],
                    destination,
                    env={**state_env, "FAKE_HTTP_STATUS": "200"},
                    script=state_script,
                )
                self.assertNotEqual(release_only_result.returncode, 0)
                self.assertIn("matching git tag was not found", release_only_result.stdout)

                tag_result = self.run_process(
                    ["git", "tag", "-a", "0.1.0", "-m", "Release 0.1.0"],
                    destination,
                )
                self.assertEqual(tag_result.returncode, 0, tag_result.stdout)

                output_path.unlink(missing_ok=True)
                tag_only_result = self.run_process(
                    ["bash"], destination, env=state_env, script=state_script
                )
                self.assertEqual(tag_only_result.returncode, 0, tag_only_result.stdout)
                self.assertIn("tag_exists=true", output_path.read_text())
                self.assertIn("release_exists=false", output_path.read_text())

                output_path.unlink()
                complete_env = {**state_env, "FAKE_HTTP_STATUS": "200"}
                if workflow_name == "chrome-extension-release.yml":
                    complete_env["FAKE_ASSET_NAME"] = state_env["RELEASE_ASSET_NAME"]
                complete_result = self.run_process(
                    ["bash"], destination, env=complete_env, script=state_script
                )
                self.assertEqual(complete_result.returncode, 0, complete_result.stdout)
                state_output = output_path.read_text()
                self.assertIn("tag_exists=true", state_output)
                self.assertIn("release_exists=true", state_output)
                if workflow_name == "chrome-extension-release.yml":
                    self.assertIn("release_asset_exists=true", state_output)

                    output_path.unlink()
                    asset_missing_result = self.run_process(
                        ["bash"],
                        destination,
                        env={**complete_env, "FAKE_ASSET_NAME": "other.zip"},
                        script=state_script,
                    )
                    self.assertEqual(
                        asset_missing_result.returncode,
                        0,
                        asset_missing_result.stdout,
                    )
                    self.assertIn(
                        "release_asset_exists=false", output_path.read_text()
                    )

                output_path.unlink(missing_ok=True)
                api_failure_result = self.run_process(
                    ["bash"],
                    destination,
                    env={**state_env, "FAKE_HTTP_STATUS": "500"},
                    script=state_script,
                )
                self.assertNotEqual(api_failure_result.returncode, 0)
                self.assertIn("HTTP 500", api_failure_result.stdout)

                (destination / "after-release.txt").write_text("next commit\n")
                for command in (
                    ("add", "after-release.txt"),
                    ("commit", "-m", "Move release commit"),
                ):
                    git_result = self.run_process(
                        ["git", *command],
                        destination,
                    )
                    self.assertEqual(git_result.returncode, 0, git_result.stdout)

                foreign_commit_result = self.run_process(
                    ["bash"],
                    destination,
                    env=complete_env,
                    script=state_script,
                )
                self.assertNotEqual(foreign_commit_result.returncode, 0)
                self.assertIn(
                    "already points to",
                    foreign_commit_result.stdout,
                )


    def test_long_chrome_extension_name_is_already_formatted(self) -> None:
        long_name = "Very Long Chrome Extension Name For Formatting"

        result, destination = self.copy_template(
            "use_chrome_extension=true",
            f"chrome_extension_name={long_name}",
        )
        self.assertEqual(result.returncode, 0, result.stdout)

        install_result = subprocess.run(
            ["npm", "install", "--no-audit", "--prefix", str(destination)],
            check=False,
            env={**os.environ, "npm_config_cache": str(NPM_CACHE)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.assertEqual(install_result.returncode, 0, install_result.stdout)

        format_result = subprocess.run(
            ["npm", "--prefix", str(destination), "run", "format:check"],
            check=False,
            env={**os.environ, "npm_config_cache": str(NPM_CACHE)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.assertEqual(format_result.returncode, 0, format_result.stdout)

    def test_chrome_manifest_uses_project_version_with_chrome_limits(self) -> None:
        for version in ("65536.0.0", "0.0.0", "1.0.0-beta.1", "1.2.3.4"):
            with self.subTest(version=version):
                result, _ = self.copy_template("use_chrome_extension=true", f"project_version={version}")
                self.assertNotEqual(result.returncode, 0)
        result, root = self.copy_template("use_chrome_extension=true", "project_version=65535.0.1")
        self.assertEqual(result.returncode, 0, result.stdout)
        for filename in ("src/manifest.json", "package.json"):
            self.assertEqual(json.loads((root / filename).read_text())["version"], "65535.0.1")

    def test_existing_chrome_project_standardization_migration(self) -> None:
        destination_root = tempfile.TemporaryDirectory()
        self.addCleanup(destination_root.cleanup)

        destination = Path(destination_root.name) / "existing-extension"
        (destination / "src").mkdir(parents=True)
        (destination / "tests").mkdir()
        (destination / ".github/workflows").mkdir(parents=True)

        existing_files = {
            "package.json": json.dumps(
                {
                    "name": "voice-live-comment",
                    "version": "1.2.3",
                    "scripts": {"test": "node tests/existing.test.js"},
                }
            )
            + "\n",
            "src/manifest.json": '{"manifest_version":3,"name":"Legacy Extension"}\n',
            "src/background.ts": "console.log('legacy background');\n",
            "tests/lib/extension-title.test.ts": "throw new Error('legacy test');\n",
            ".github/workflows/chrome-extension-quality-checks.yml": "name: Legacy Quality\n",
        }
        for relative_path, content in existing_files.items():
            (destination / relative_path).parent.mkdir(parents=True, exist_ok=True)
            (destination / relative_path).write_text(content)

        pretend_result = self.copy_template_into(
            destination,
            "use_chrome_extension=true",
            "chrome_extension_name=Standard Extension",
            "project_version=2.0.0",
            overwrite=True,
            pretend=True,
        )
        self.assertEqual(pretend_result.returncode, 0, pretend_result.stdout)
        for relative_path, content in existing_files.items():
            self.assertEqual((destination / relative_path).read_text(), content)

        result = self.copy_template_into(
            destination,
            "use_chrome_extension=true",
            "chrome_extension_name=Standard Extension",
            "project_version=2.0.0",
            overwrite=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        answers_path = destination / ".copier-answers.yml"
        answers_path.write_text(
            answers_path.read_text()
            + "chrome_extension_mode: adopt_existing\n"
            + "chrome_extension_manifest_path: manifest.json\n"
        )
        recopy_result = self.recopy_template(destination)
        self.assertEqual(recopy_result.returncode, 0, recopy_result.stdout)

        package = json.loads((destination / "package.json").read_text())
        manifest = json.loads((destination / "src/manifest.json").read_text())
        self.assertEqual(package["version"], "2.0.0")
        self.assertEqual(manifest["name"], "Standard Extension")
        self.assertEqual(manifest["version"], "2.0.0")
        self.assertEqual(
            (destination / "src/background.ts").read_text(),
            """chrome.runtime.onInstalled.addListener(({ reason }) => {
  if (reason === "install") {
    console.info("Standard Extension installed");
  }
});
""",
        )
        self.assertEqual(
            (destination / "tests/lib/extension-title.test.ts").read_text(),
            (
                TEMPLATE
                / "{% if use_chrome_extension %}tests{% endif %}"
                / "lib/extension-title.test.ts"
            ).read_text(),
        )

        answers = answers_path.read_text()
        self.assertIn("use_chrome_extension: true", answers)
        self.assertNotIn("chrome_extension_mode", answers)
        for standard_path in (
            "src/background.ts",
            "src/popup.ts",
            "src/popup.html",
            "src/popup.css",
            "src/lib/extension-title.ts",
            "tests/lib/extension-title.test.ts",
            "scripts/copy-extension-assets.mjs",
            "scripts/clean-dist.mjs",
            ".github/workflows/chrome-extension-quality-checks.yml",
            "tsconfig.json",
            "tsconfig.build.json",
            ".oxlintrc.json",
            "vitest.config.ts",
            ".prettierrc.json",
            ".prettierignore",
        ):
            self.assertTrue((destination / standard_path).exists(), standard_path)

    def test_chrome_version_source_wins_when_python_and_rust_are_enabled(self) -> None:
        result, destination = self.copy_template(
            "use_python=true",
            "use_rust=true",
            "use_chrome_extension=true",
            "release_type=standard",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((destination / '.github/release.json').read_text())
        self.assertEqual([source['path'] for source in policy['version']['sources']], ['package.json', 'src/manifest.json'])

    def test_chrome_preparation_validates_scaffold_manifest_version_source(
        self,
    ) -> None:
        result, destination = self.copy_template(
            "use_chrome_extension=true",
            "release_type=chrome-extension",
            "project_version=1.2.3",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        valid_result = self.run_preparation_version_reader(destination)
        self.assertEqual(valid_result.returncode, 0, valid_result.stdout)
        output = (destination / "github-output.txt").read_text()
        self.assertIn("version=1.2.3", output)

        manifest_path = destination / "src/manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["version"] = "1.2.4"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

        mismatch_result = self.run_preparation_version_reader(destination)
        self.assertNotEqual(mismatch_result.returncode, 0)
        self.assertIn("version sources disagree", mismatch_result.stderr)

    def test_chrome_preparation_rejects_invalid_manifest_version(self) -> None:
        result, destination = self.copy_template(
            "use_chrome_extension=true",
            "release_type=chrome-extension",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        manifest_path = destination / "src/manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["version"] = "1.2.3-beta.1"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

        invalid_result = self.run_preparation_version_reader(destination)
        self.assertNotEqual(invalid_result.returncode, 0)
        self.assertIn("version sources disagree", invalid_result.stderr)

    def test_chrome_distribution_release_workflow_is_opt_in(self) -> None:
        result, destination = self.copy_template("use_chrome_extension=true")

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(
            (destination / ".github/workflows/chrome-extension-release.yml").exists()
        )


    def test_invalid_release_combinations_are_rejected(self):
        for mode, required in (
            ("docker", "use_docker"), ("docker-project", "use_docker"),
            ("tauri", "use_tauri"), ("chrome-extension", "use_chrome_extension"),
        ):
            with self.subTest(mode=mode):
                result, _ = self.copy_template(f"release_type={mode}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(required, result.stdout)

    def test_python_version_source_wins_when_rust_is_also_enabled(self) -> None:
        result, destination = self.copy_template(
            "use_python=true",
            "use_rust=true",
            "release_type=standard",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((destination / '.github/release.json').read_text())
        self.assertEqual([source['path'] for source in policy['version']['sources']], ['pyproject.toml'])

    def test_rust_template_generates_cargo_project(self) -> None:
        result, destination = self.copy_template(
            "use_rust=true",
            "rust_version=1.88.0",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        cargo_toml = (destination / "Cargo.toml").read_text()
        rust_toolchain = (destination / "rust-toolchain.toml").read_text()
        main_rs = (destination / "src/main.rs").read_text()
        rust_workflow = (
            destination / ".github/workflows/rust-quality-checks.yml"
        ).read_text()

        self.assertIn('name = "test-project"', cargo_toml)
        self.assertIn('version = "0.1.0"', cargo_toml)
        self.assertIn('channel = "1.88.0"', rust_toolchain)
        self.assertIn('println!("Hello, world!");', main_rs)
        self.assertIn("cargo fmt --all --check", rust_workflow)
        self.assertIn("cargo clippy --locked --all-targets --all-features", rust_workflow)
        self.assertIn("cargo test --locked --all-targets --all-features", rust_workflow)
        self.assertFalse((destination / "version").exists())

    def test_rust_version_source_is_used_when_no_higher_priority_runtime_exists(
        self,
    ) -> None:
        result, destination = self.copy_template(
            "use_rust=true",
            "release_type=standard",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((destination / '.github/release.json').read_text())
        self.assertEqual([source['path'] for source in policy['version']['sources']], ['Cargo.toml'])

    def test_rust_version_source_is_used_for_docker_release(self) -> None:
        result, destination = self.copy_template(
            "use_rust=true",
            "use_docker=true",
            "release_type=docker",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((destination / '.github/release.json').read_text())
        self.assertEqual([source['path'] for source in policy['version']['sources']], ['Cargo.toml'])

    def test_rust_toolchain_older_than_edition_2024_is_rejected(self) -> None:
        result, _destination = self.copy_template(
            "use_rust=true",
            "rust_version=1.84.1",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Rust ツールチェーン", result.stdout)

    def test_tauri_template_generates_desktop_project(self) -> None:
        result, destination = self.copy_template(
            "use_tauri=true",
            "rust_version=1.88.0",
            "node_version=24",
            "tauri_product_name=Desk App",
            "tauri_identifier=com.example.desk",
            "project_version=1.2.3",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        package = json.loads((destination / "package.json").read_text())
        tauri_config = json.loads((destination / "src-tauri/tauri.conf.json").read_text())
        cargo_toml = (destination / "src-tauri/Cargo.toml").read_text()
        rust_toolchain = (destination / "rust-toolchain.toml").read_text()
        workflow = (destination / ".github/workflows/tauri-quality-checks.yml").read_text()

        self.assertEqual(package["version"], "1.2.3")
        self.assertEqual(package["dependencies"]["@tauri-apps/api"], "~2.13.0")
        self.assertEqual(tauri_config["productName"], "Desk App")
        self.assertEqual(tauri_config["identifier"], "com.example.desk")
        self.assertEqual(tauri_config["version"], "1.2.3")
        self.assertIn("icons/icon.png", tauri_config["bundle"]["icon"])
        self.assertIn('version = "1.2.3"', cargo_toml)
        self.assertIn('channel = "1.88.0"', rust_toolchain)
        self.assertIn("run: npm run check", workflow)
        self.assertIn("libwebkit2gtk-4.1-dev", workflow)
        self.assertIn("libxdo-dev", workflow)
        self.assertTrue((destination / "src-tauri/icons/icon.png").exists())
        self.assertFalse((destination / "Cargo.toml").exists())
        self.assertFalse((destination / "src/main.rs").exists())
        self.assertFalse((destination / "version").exists())

    def test_tauri_build_workflow_is_opt_in_and_requires_tauri(self) -> None:
        configurations = (
            ((), False),
            (("use_tauri=true",), False),
            (("use_tauri=true", "release_type=none"), False),
            (("use_tauri=true", "release_type=tauri"), True),
        )
        for answers, expected in configurations:
            with self.subTest(answers=answers):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(
                    (destination / ".github/workflows/tauri-build.yml").exists(),
                    expected,
                )
                self.assertEqual(
                    (destination / ".github/workflows/tauri-release-monitor.yml").exists(),
                    expected,
                )
                saved_answers = (destination / ".copier-answers.yml").read_text()
                self.assertEqual(yaml.safe_load(saved_answers)["release_type"], "tauri" if expected else "none")

    def test_retired_tauri_answers_keep_the_common_workflow_and_main_numbering(self) -> None:
        answers = ("use_rust=true", "use_tauri=true", "release_type=tauri")
        default, main = self.copy_template(*answers)
        legacy = {
            "tauri_release_commit": "tag",
            "tauri_release_targets": ["aarch64-apple-darwin"],
            "tauri_distribution_licenses": ["src/assets/NOTICE.md"],
        }
        tagged, tag = self.copy_template(*answers, data=legacy)
        self.assertEqual(default.returncode, 0, default.stdout)
        self.assertEqual(tagged.returncode, 0, tagged.stdout)
        main_policy = json.loads((main / ".github/release.json").read_text())
        tag_policy = json.loads((tag / ".github/release.json").read_text())
        saved = yaml.safe_load((tag / ".copier-answers.yml").read_text())
        self.assertTrue(legacy.keys().isdisjoint(saved))
        self.assertNotIn("tauri_tag_numbering", tag_policy["publication"])
        self.assertEqual(main_policy, tag_policy)
        workflow = ".github/workflows/tauri-build.yml"
        self.assertEqual((main / workflow).read_bytes(), (tag / workflow).read_bytes())

    def test_tauri_build_releases_four_zips_after_main_merge(self) -> None:
        result, destination = self.copy_template(
            "use_tauri=true",
            "release_type=tauri",
            "tauri_product_name=Custom App",
            "project_version=1.2.3",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        workflow = (destination / ".github/workflows/tauri-build.yml").read_text()
        self.assertIn("on:\n  push:\n    branches:\n      - main", workflow)
        self.assertIn("  workflow_dispatch:", workflow)
        self.assertIn(
            "permissions:\n  contents: read\n  pull-requests: read", workflow
        )
        parsed = yaml.safe_load(workflow)
        for name in ('prepare', 'preflight', 'publish', 'promote-latest', 'cleanup-candidate'):
            self.assertEqual(parsed['jobs'][name]['permissions']['contents'], 'write')
        self.assertEqual(workflow.count("contents: write"), 5)
        self.assertIn("Verify numbering commit", workflow)
        self.assertIn("Run quality gate\n        run: npm run check", workflow)
        self.assertIn("fail-fast: false", workflow)
        self.assertIn(
            "needs.quality.result == 'success' && needs.build.result == 'success'",
            workflow,
        )
        self.assertIn(
            "steps.release-state.outputs.release_exists == 'true' "
            "&& steps.release-state.outputs.release_is_draft != 'true' "
            "&& steps.release-state.outputs.release_asset_exists != 'true'",
            workflow,
        )
        for platform, runner, target in (
            ("linux-x86_64", "ubuntu-22.04", "x86_64-unknown-linux-gnu"),
            ("windows-x64", "windows-latest", "x86_64-pc-windows-msvc"),
            ("windows-arm64", "windows-11-arm", "aarch64-pc-windows-msvc"),
            ("macos-arm64", "macos-latest", "aarch64-apple-darwin"),
        ):
            self.assertIn(
                f"- platform: {platform}\n"
                f"            runner: {runner}\n"
                f"            target: {target}", workflow,
            )
            self.assertIn(f"$ZIP_PREFIX-{platform}.zip", workflow)
        for expected in (
            'node-version-file: ".node-version"',
            'rustup target add "$RUST_TARGET"',
            'npm run tauri -- build --target "$RUST_TARGET" --no-bundle',
            'npm run tauri -- build --target "$RUST_TARGET" --bundles app',
            'APPLE_SIGNING_IDENTITY: "-"',
            "Compress-Archive -LiteralPath",
            "ditto -c -k --keepParent",
            "archive: false",
            "uses: actions/download-artifact@",
            "pattern: ${{ needs.preflight.outputs.zip_prefix }}-*",
            "merge-multiple: true",
            "skip-decompress: true",
            "if-no-files-found: error",
            'gh api --method POST "/repos/$GITHUB_REPOSITORY/releases"',
            'release.py tauri-promote',
        ):
            self.assertIn(expected, workflow)
        self.assertNotIn("Custom App", workflow)
        self.assertNotIn("1.2.3", workflow)
        self.assertNotIn("name: tauri-${{ matrix.platform }}", workflow)
        self.assertFalse((destination / ".github/workflows/release.yml").exists())
        self.assertTrue(
            (destination / ".github/scripts/release.py").exists()
        )

    def test_tauri_release_marks_semver_prereleases(self) -> None:
        for version, prerelease in (
            ("1.0.0", False),
            ("1.0.0-rc.1", True),
            ("1.0.0+build-x", False),
            ("1.0.0-rc.1+build-x", True),
        ):
            with self.subTest(version=version):
                result, project = self.copy_template(
                    "use_python=false",
                    "use_tauri=true",
                    "release_type=tauri",
                    f"project_version={version}",
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                read_version = self.run_preparation_version_reader(project)
                self.assertEqual(read_version.returncode, 0, read_version.stdout)
                self.assertEqual(
                    (project / "github-output.txt").read_text(), f"version={version}\n"
                )

                output = project / "metadata-output.txt"
                event_path = project / "push-event.json"
                event_path.write_text(json.dumps({
                    "repository": {"full_name": "owner/project"}
                }))
                plan_path = project / "release-plan.json"
                plan_path.write_text(json.dumps({"publication": {"is_prerelease": prerelease}}))
                metadata = self.run_process(
                    ["bash", "-e"], project,
                    script=self.workflow_step_script(
                        project, "tauri-build.yml", "Prepare release asset names"
                    ),
                    env={
                        **os.environ,
                        "GITHUB_REPOSITORY": "owner/project",
                        "GITHUB_EVENT_PATH": str(event_path),
                        "GITHUB_OUTPUT": str(output),
                        "VERSION": version,
                        "RELEASE_PLAN_OUTPUT": str(plan_path),
                    },
                )
                self.assertEqual(metadata.returncode, 0, metadata.stdout)
                values = dict(line.split("=", 1) for line in output.read_text().splitlines())
                zip_prefix = f"project-{version}"
                self.assertEqual(values["zip_prefix"], zip_prefix)
                self.assertEqual(values["is_prerelease"], str(prerelease).lower())

    def test_tauri_latest_promotion_requires_stable_release(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        workflow = (project / ".github/workflows/tauri-build.yml").read_text()
        self.assertIn(
            "      is_prerelease: ${{ steps.metadata.outputs.is_prerelease }}\n",
            workflow,
        )
        create = workflow.split("      - name: Create GitHub Release\n", 1)[1]
        create = create.split("      - name:", 1)[0]
        self.assertIn(
            "          IS_PRERELEASE: ${{ needs.preflight.outputs.is_prerelease }}\n",
            create,
        )
        promotion = workflow.split("  promote-latest:\n", 1)[1]
        self.assertIn("    needs: [preflight, publish]\n", promotion)
        self.assertIn("needs.preflight.outputs.is_prerelease == 'false' }}\n", promotion)
        self.assertIn('release.py tauri-promote', promotion)

    def test_release_type_rejects_unknown_modes(self):
        result, _ = self.copy_template("release_type=other")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release_type", result.stdout)

    def test_tauri_release_version_requires_matching_manifests(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        valid = self.run_preparation_version_reader(project)
        self.assertEqual(valid.returncode, 0, valid.stdout)

        package_path = project / "package.json"
        package = json.loads(package_path.read_text())
        package["version"] = "1.2.3"
        package_path.write_text(json.dumps(package) + "\n")
        mismatch = self.run_preparation_version_reader(project)
        self.assertNotEqual(mismatch.returncode, 0, mismatch.stdout)
        self.assertIn("version sources disagree", mismatch.stderr)

        config_path = project / "src-tauri/tauri.conf.json"
        config = json.loads(config_path.read_text())
        config["version"] = "1.2.3"
        config_path.write_text(json.dumps(config) + "\n")
        cargo_path = project / "src-tauri/Cargo.toml"
        cargo_path.write_text(
            cargo_path.read_text().replace('version = "0.1.0"', 'version = "1.2.3"')
        )
        valid = self.run_preparation_version_reader(project)
        self.assertEqual(valid.returncode, 0, valid.stdout)
        self.assertEqual((project / "github-output.txt").read_text(), "version=1.2.3\n")

        package["version"] = "1.2"
        package_path.write_text(json.dumps(package) + "\n")
        config['version'] = '1.2'
        config_path.write_text(json.dumps(config) + '\n')
        cargo_path.write_text(cargo_path.read_text().replace('version = "1.2.3"', 'version = "1.2"'))
        invalid = self.run_preparation_version_reader(project)
        self.assertNotEqual(invalid.returncode, 0, invalid.stdout)
        self.assertIn("Invalid SemVer", invalid.stderr)

    def test_tauri_release_reuses_original_assets_after_repository_rename(self) -> None:
        result, project = self.copy_template(
            "use_python=false", "use_tauri=true", "release_type=tauri"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.commit_repository(project, "Release source")
        later_commit = self.run_process(
            ["git", "commit", "--allow-empty", "-m", "Release commit"], project
        )
        self.assertEqual(later_commit.returncode, 0, later_commit.stdout)
        origin = project.parent / "origin.git"
        init_origin = self.run_process(
            ["git", "init", "--bare", str(origin)], project
        )
        self.assertEqual(init_origin.returncode, 0, init_origin.stdout)
        add_origin = self.run_process(
            ["git", "remote", "add", "origin", str(origin)], project
        )
        self.assertEqual(add_origin.returncode, 0, add_origin.stdout)

        mock_bin = project.parent / "mock-bin"
        mock_bin.mkdir()
        python = mock_bin / "python3"
        python.write_text(
            '#!/bin/bash\n'
            '[[ "$1 $2 $3" == "-I .github/scripts/release.py read-api" ]] || exit 1\n'
            'if [[ "$4" == "--missing" ]]; then\n'
            '  printf "%s/repos/%s%s" "$GITHUB_API_URL" "$GITHUB_REPOSITORY" "$6" > "$FAKE_REQUEST_PATH"\n'
            '  [[ "$FAKE_TRANSPORT_FAILURE" == "false" ]] || exit 1\n'
            '  case "$FAKE_HTTP_STATUS" in\n'
            '    404) echo null ;;\n'
            '    200) printf "%s" "$FAKE_RELEASE_JSON" ;;\n'
            '    *) exit 1 ;;\n'
            '  esac\n'
            'elif [[ "$4 $5 $6" == "--paginate --path /releases" ]]; then\n'
            '  if [[ "$FAKE_HTTP_STATUS" == "404" ]]; then\n'
            '    echo "[]"\n'
            '  else\n'
            '    printf "[%s]" "$FAKE_RELEASE_JSON"\n'
            '  fi\n'
            'else exit 1\n'
            'fi\n'
        )
        python.chmod(0o755)
        state_script = self.workflow_step_script(
            project, "tauri-build.yml", "Inspect release state"
        )
        metadata_script = self.workflow_step_script(
            project, "tauri-build.yml", "Prepare release asset names"
        )
        plan_path = project / "release-plan.json"
        plan_path.write_text(json.dumps({"publication": {"is_prerelease": False}}))
        guard_script = self.workflow_step_script(
            project, "tauri-build.yml", "Reject incomplete immutable release"
        )
        decision_script = self.workflow_step_script(
            project, "tauri-build.yml", "Decide whether to build"
        )
        platforms = ("linux-x86_64.zip", "windows-x64.zip", "windows-arm64.zip", "macos-arm64.zip")

        def stable_assets(repo):
            return [f"{repo}-0.1.0-{p}" for p in platforms]

        original_assets = stable_assets("original-app")
        renamed_assets = stable_assets("renamed-app")
        other_assets = stable_assets("other-app")
        event_path = project / "push-event.json"
        request_path = project / "request-url.txt"
        output = project / "github-output.txt"
        for name, current_name, event_name, assets, http_status, tag_ref, expected in (
            ("first", "original-app", "original-app", [], "404", None, "build"),
            ("tag-only", "original-app", "original-app", [], "404", "HEAD", "build"),
            ("same-name-rerun", "original-app", "original-app", original_assets,
             "200", "HEAD", "skip"),
            ("renamed-rerun", "renamed-app", "original-app", original_assets,
             "200", "HEAD", "skip"),
            ("new-push", "renamed-app", "renamed-app", [], "404", None, "build"),
            ("new-name-rerun", "renamed-app", "renamed-app", renamed_assets,
             "200", "HEAD", "skip"),
            *((f"missing-{platform}", "renamed-app", "original-app",
               original_assets[:index] + original_assets[index + 1:], "200", "HEAD", "incomplete")
              for index, platform in enumerate(platforms)),
            ("mixed-prefixes", "renamed-app", "original-app",
             original_assets[:2] + renamed_assets[2:], "200", "HEAD", "incomplete"),
            ("ambiguous-prefixes", "renamed-app", "original-app",
             renamed_assets + other_assets, "200", "HEAD", "incomplete"),
            ("wrong-commit", "renamed-app", "original-app", original_assets,
             "200", "HEAD^", "error"),
            ("release-without-tag", "renamed-app", "original-app", original_assets,
             "200", None, "error"),
            ("api-failure", "renamed-app", "original-app", original_assets,
             "500", "HEAD", "error"),
            ("auth-failure", "renamed-app", "original-app", original_assets,
             "403", "HEAD", "error"),
            ("transport-failure", "renamed-app", "original-app", original_assets,
             "200", "HEAD", "error"),
            ("invalid-response", "renamed-app", "original-app", original_assets,
             "200", "HEAD", "error"),
        ):
            with self.subTest(name=name):
                self.run_process(["git", "tag", "-d", "0.1.0"], project)
                if tag_ref is not None:
                    tag = self.run_process(["git", "tag", "0.1.0", tag_ref], project)
                    self.assertEqual(tag.returncode, 0, tag.stdout)
                event_path.write_text(json.dumps({
                    "repository": {"full_name": f"owner/{event_name}"}
                }))
                env = {
                    **os.environ,
                    "PATH": f"{mock_bin}{os.pathsep}{os.environ['PATH']}",
                    "RELEASE_PLAN_OUTPUT": str(plan_path),
                    "FAKE_RELEASE_JSON": json.dumps({
                        "id": 41, "tag_name": "0.1.0", "draft": False, "prerelease": False,
                        "assets": [
                            {"name": asset, "state": "uploaded", "size": 100}
                            for asset in assets
                        ],
                    }) if name != "invalid-response" else "not-json",
                    "FAKE_HTTP_STATUS": http_status,
                    "FAKE_TRANSPORT_FAILURE": str(name == "transport-failure").lower(),
                    "FAKE_REQUEST_PATH": str(request_path),
                    "GITHUB_API_URL": "https://api.github.example",
                    "GITHUB_REPOSITORY": f"owner/{current_name}",
                    "GITHUB_EVENT_PATH": str(event_path),
                    "GITHUB_OUTPUT": str(output),
                    "GH_TOKEN": "test-token",
                    "VERSION": "0.1.0",
                    "TAG": "0.1.0",
                    "INSPECT_DRAFT_RELEASES": "true",
                }
                output.unlink(missing_ok=True)
                request_path.unlink(missing_ok=True)
                metadata = self.run_process(
                    ["bash", "-e"], project, script=metadata_script, env=env
                )
                self.assertEqual(metadata.returncode, 0, metadata.stdout)
                values = dict(
                    line.split("=", 1) for line in output.read_text().splitlines()
                )
                self.assertEqual(values["zip_prefix"], f"{event_name}-0.1.0")
                self.assertEqual(values["is_prerelease"], "false")
                env["ZIP_PREFIX"] = values["zip_prefix"]
                env["IS_PRERELEASE"] = values["is_prerelease"]
                env["RELEASE_ASSET_NAMES"] = "|".join(
                    f"{values['zip_prefix']}-{platform}" for platform in platforms
                )
                output.unlink()
                state = self.run_process(
                    ["bash"], project, script=state_script, env=env
                )
                if request_path.exists():
                    self.assertEqual(
                        request_path.read_text(),
                        f"https://api.github.example/repos/owner/{current_name}/releases/tags/0.1.0",
                    )
                if expected == "error":
                    self.assertNotEqual(state.returncode, 0, state.stdout)
                    self.assertFalse(output.exists())
                    continue
                self.assertEqual(state.returncode, 0, state.stdout)
                values = dict(
                    line.split("=", 1) for line in output.read_text().splitlines()
                )
                self.assertEqual(values["tag_exists"], str(tag_ref is not None).lower())
                self.assertEqual(
                    values["release_exists"], str(http_status == "200").lower()
                )
                self.assertEqual(
                    values["release_asset_exists"], str(expected == "skip").lower()
                )
                if expected == "incomplete":
                    guard = self.run_process(
                        ["bash", "-e"], project, script=guard_script, env=env
                    )
                    self.assertNotEqual(guard.returncode, 0, guard.stdout)
                    self.assertIn(
                        "missing one or more Tauri distribution assets", guard.stdout
                    )
                    continue
                output.unlink()
                decision = self.run_process(
                    ["bash", "-e"], project, script=decision_script,
                    env={**env, "RELEASE_ASSET_EXISTS": values["release_asset_exists"],
                         "TAG_EXISTS": values["tag_exists"]},
                )
                self.assertEqual(decision.returncode, 0, decision.stdout)
                self.assertEqual(
                    output.read_text(),
                    f"needs_build={str(tag_ref is None).lower()}\n"
                    f"needs_artifacts={str(expected == 'build').lower()}\n",
                )

    def test_tauri_release_rejects_unverifiable_push_repository(self) -> None:
        result, project = self.copy_template(
            "use_python=false", "use_tauri=true", "release_type=tauri"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        script = self.workflow_step_script(
            project, "tauri-build.yml", "Prepare release asset names"
        )
        output = project / "github-output.txt"
        event_path = project / "push-event.json"
        invalid_events = ["not-json", "{}", "null", "[]", '{}\n{}']
        for full_name in (
            None, 42, [], {}, "", "owner", "owner/", "/project",
            "owner/project/extra", " owner/project", "owner/project ",
            "owner/project\n", "owner/project\r", "owner/project\ninjected=true",
            "owner/project|extra", "owner/project$(command)",
        ):
            invalid_events.append(json.dumps({
                "repository": {"full_name": full_name}
            }))
        for event in invalid_events:
            with self.subTest(event=event):
                event_path.write_text(event)
                output.unlink(missing_ok=True)
                metadata = self.run_process(
                    ["bash", "-e"], project, script=script,
                    env={
                        **os.environ,
                        "GITHUB_REPOSITORY": "owner/current-app",
                        "GITHUB_EVENT_PATH": str(event_path),
                        "GITHUB_OUTPUT": str(output),
                        "VERSION": "0.1.0",
                    },
                )
                self.assertNotEqual(metadata.returncode, 0, metadata.stdout)
                self.assertIn("::error::", metadata.stdout)
                self.assertFalse(output.exists())

        event_path.unlink()
        for path in (None, "", str(event_path)):
            with self.subTest(path=path):
                env = {
                    **os.environ,
                    "GITHUB_REPOSITORY": "owner/current-app",
                    "GITHUB_OUTPUT": str(output),
                    "VERSION": "0.1.0",
                }
                env.pop("GITHUB_EVENT_PATH", None)
                if path is not None:
                    env["GITHUB_EVENT_PATH"] = path
                metadata = self.run_process(
                    ["bash", "-e"], project, script=script, env=env
                )
                self.assertNotEqual(metadata.returncode, 0, metadata.stdout)
                self.assertIn("::error::", metadata.stdout)
                self.assertFalse(output.exists())

    def test_tauri_build_update_preserves_project_and_can_be_disabled(self) -> None:
        template = self.copy_template_repository()
        config_path = template / "copier.yml"
        current_config = config_path.read_text()
        workflow_template = next((template / "template/.github/workflows").glob("*tauri-build.yml*"))
        current_workflow = workflow_template.read_text()
        workflow_template.unlink()
        self.commit_repository(template, "template before optional Tauri build")
        project = self.create_versioned_project(template, "use_tauri=true")
        app_config_path = project / "src-tauri/tauri.conf.json"
        app_config = json.loads(app_config_path.read_text())
        app_config["productName"] = "Project App"
        app_config_path.write_text(json.dumps(app_config, indent=2) + "\n")
        main = project / "src/main.ts"
        main.write_text(main.read_text().replace("Missing required element", "Project-specific error"))
        (project / "src-tauri/icons/icon.png").write_bytes(b"project-specific icon")
        preserved = {
            path: (project / path).read_bytes()
            for path in (
                "src-tauri/tauri.conf.json", "src-tauri/icons/icon.png",
            )
        }
        self.commit_repository(project, "customize application")
        config_path.write_text(current_config)
        workflow_template.write_text(current_workflow)
        self.commit_repository(template, "add optional Tauri build")
        workflow_path = project / ".github/workflows/tauri-build.yml"
        for answers, expected in (
            ((), False),
            (("release_type=tauri",), True),
            ((), True),
            (("release_type=none",), False),
        ):
            with self.subTest(answers=answers, expected=expected):
                updated = self.update_versioned_project(project, *answers)
                self.assertEqual(updated.returncode, 0, updated.stdout)
                self.assertEqual(workflow_path.exists(), expected)
                self.assertIn("Project-specific error", main.read_text())
                self.assertEqual("startUpdater" in main.read_text(), expected)
                self.assertEqual((project / "src/lib/updater.ts").exists(), expected)
                self.assertEqual((project / "src-tauri/src/update_commands.rs").exists(), expected)
                self.assertIn(
                    "release_type: " + ("tauri" if expected else "none") + "\n",
                    (project / ".copier-answers.yml").read_text(),
                )
                for path, content in preserved.items():
                    self.assertEqual((project / path).read_bytes(), content, path)
                if self.run_process(["git", "status", "--porcelain"], project).stdout:
                    self.commit_repository(project, "apply Tauri build selection")

    def run_tauri_artifact_preparation(
        self, project: Path, target: str, platform: str,
        *, target_directory: Path | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        output = project / "artifact-output"
        output.write_text("")
        mock_bin = project / "mock-bin"
        mock_bin.mkdir(exist_ok=True)
        cargo = mock_bin / "cargo"
        cargo.write_text('#!/bin/sh\nprintf \'%s\\n\' "$TEST_CARGO_METADATA"\n')
        cargo.chmod(0o755)
        if sys.platform == "linux":
            # Ubuntu PR runners lack ditto. Exercise the same app selection and ZIP layout.
            ditto = mock_bin / "ditto"
            ditto.write_text(
                '#!/bin/sh -e\n'
                'test "$#" -eq 5\n'
                'test "$1 $2 $3" = "-c -k --keepParent"\n'
                'cd "${4%/*}"\n'
                'exec zip -qry "$5" "${4##*/}"\n'
            )
            ditto.chmod(0o755)
        result = self.run_process(
            ["bash", "-e", "-o", "pipefail"],
            project,
            env={
                **os.environ,
                "PATH": f"{mock_bin}{os.pathsep}{os.environ['PATH']}",
                "TEST_CARGO_METADATA": json.dumps({
                    "target_directory": str(target_directory or project / "src-tauri/target")
                }),
                "RUST_TARGET": target,
                "ARTIFACT_PLATFORM": platform,
                "ZIP_PREFIX": "test-project-0.1.0",
                "RUNNER_TEMP": str(project / "runner temp" / platform),
                "GITHUB_OUTPUT": str(output),
            },
            script=self.workflow_step_script(
                project, "tauri-build.yml", "Create macOS distribution ZIP"
            ),
        )
        return result, output

    def uploaded_tauri_artifact(self, output: Path) -> Path:
        pattern = output.read_text().strip().removeprefix("path=")
        files = []
        for match in glob.glob(pattern, include_hidden=True):
            path = Path(match)
            files.extend(path.rglob("*") if path.is_dir() else [path])
        files = [path for path in files if path.is_file()]
        self.assertEqual(len(files), 1, files)
        return files[0]

    def unpack_tauri_app(self, project: Path, artifact: Path) -> Path:
        extracted = project / "extracted"
        extracted.mkdir()
        if sys.platform == "linux":
            command = ["unzip", "-q", str(artifact), "-d", str(extracted)]
        else:
            command = ["ditto", "-x", "-k", str(artifact), str(extracted)]
        unpacked = self.run_process(command, project)
        self.assertEqual(unpacked.returncode, 0, unpacked.stdout)
        return extracted

    def test_tauri_macos_artifact_supports_glob_characters_in_app_names(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri",
            "tauri_product_name=Desk[1]",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        target = "aarch64-apple-darwin"
        app = project / f"src-tauri/target/{target}/release/bundle/macos/Desk[1].app"
        app.mkdir(parents=True)
        (app / "application").write_bytes(b"application")
        prepared, output = self.run_tauri_artifact_preparation(
            project, target, "macos-arm64"
        )
        self.assertEqual(prepared.returncode, 0, prepared.stdout)
        artifact = self.uploaded_tauri_artifact(output)
        self.assertEqual(artifact.name, "test-project-0.1.0-macos-arm64.zip")
        archive_entries = self.run_process(
            ["unzip", "-Z", "-1", str(artifact)], project
        )
        self.assertEqual(archive_entries.returncode, 0, archive_entries.stdout)
        self.assertIn("Desk[1].app/application", archive_entries.stdout)

    def test_tauri_artifact_preparation_uses_custom_cargo_output(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        target = "aarch64-apple-darwin"
        target_directory = project / "custom target dir"
        bundle_dir = target_directory / target / "release/bundle/macos"
        app = bundle_dir / "Custom App.app"
        app.mkdir(parents=True)
        (app / "application").write_bytes(b"configured output")
        stale_dir = project / "src-tauri/target" / target / "release/bundle/macos"
        stale_app = stale_dir / "Custom App.app"
        stale_app.mkdir(parents=True)
        (stale_app / "application").write_bytes(b"stale default output")
        prepared, output = self.run_tauri_artifact_preparation(
            project, target, "macos-arm64", target_directory=target_directory
        )
        self.assertEqual(prepared.returncode, 0, prepared.stdout)
        artifact = self.uploaded_tauri_artifact(output)
        extracted = self.unpack_tauri_app(project, artifact)
        self.assertEqual(
            (extracted / "Custom App.app/application").read_bytes(),
            b"configured output",
        )

    def test_tauri_windows_zip_includes_one_executable_and_staged_licenses(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        script = self.workflow_step_script(
            project, "tauri-build.yml", "Create Windows distribution ZIP"
        )
        self.assertIn('Get-ChildItem -LiteralPath $releaseDir -Filter "*.exe" -File', script)
        self.assertIn("$applications.Count -ne 1", script)
        self.assertIn("tauri-licenses.py stage $staging", script)
        self.assertIn("$distributionFiles = @($applications[0].FullName)", script)
        self.assertIn("$distributionFiles += @(Get-ChildItem -LiteralPath $staging -File", script)
        self.assertIn("Compress-Archive -LiteralPath $distributionFiles", script)
        self.assertIn('$($env:ZIP_PREFIX)-$($env:ARTIFACT_PLATFORM).zip', script)
        self.assertNotIn("*.pdb", script)

    def test_tauri_macos_archive_preserves_app_permissions_and_symlinks(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        target = "aarch64-apple-darwin"
        app = project / f"src-tauri/target/{target}/release/bundle/macos/Custom App.app"
        executable = app / "Contents/MacOS/custom-app"
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b"application executable")
        executable.chmod(0o751)
        resource = app / "Contents/Resources/.hidden-icon"
        resource.parent.mkdir()
        resource.write_bytes(b"application icon")
        link = app / "Contents/Resources/icon-link"
        link.symlink_to(resource.name)
        prepared, output = self.run_tauri_artifact_preparation(
            project, target, "macos-arm64"
        )
        self.assertEqual(prepared.returncode, 0, prepared.stdout)
        artifact = self.uploaded_tauri_artifact(output)
        self.assertEqual(artifact.name, "test-project-0.1.0-macos-arm64.zip")
        extracted = self.unpack_tauri_app(project, artifact)
        extracted_app = extracted / app.name
        actual_executable = extracted_app / executable.relative_to(app)
        self.assertEqual(actual_executable.read_bytes(), executable.read_bytes())
        self.assertEqual(actual_executable.stat().st_mode & 0o777, 0o751)
        actual_link = extracted_app / link.relative_to(app)
        self.assertTrue(actual_link.is_symlink())
        self.assertEqual(os.readlink(actual_link), resource.name)
        self.assertEqual(actual_link.read_bytes(), resource.read_bytes())

    def test_tauri_macos_artifact_supports_leading_dot_app_names(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri",
            "tauri_product_name=.Custom App",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        target = "aarch64-apple-darwin"
        app = project / f"src-tauri/target/{target}/release/bundle/macos/.Custom App.app"
        app.mkdir(parents=True)
        (app / "application").write_bytes(b"hidden-name application")
        prepared, output = self.run_tauri_artifact_preparation(
            project, target, "macos-arm64"
        )
        self.assertEqual(prepared.returncode, 0, prepared.stdout)
        artifact = self.uploaded_tauri_artifact(output)
        self.assertEqual(artifact.name, "test-project-0.1.0-macos-arm64.zip")
        self.assertTrue(artifact.is_file())
        archive_entries = self.run_process(
            ["unzip", "-Z", "-1", str(artifact)], project
        )
        self.assertEqual(archive_entries.returncode, 0, archive_entries.stdout)
        self.assertIn(".Custom App.app/application", archive_entries.stdout)

    def test_tauri_artifact_preparation_rejects_missing_or_ambiguous_apps(self) -> None:
        result, project = self.copy_template(
            "use_tauri=true", "release_type=tauri"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        target = "aarch64-apple-darwin"
        platform = "macos-arm64"
        prepared, output = self.run_tauri_artifact_preparation(
            project, target, platform
        )
        self.assertNotEqual(prepared.returncode, 0, prepared.stdout)
        self.assertIn("Expected exactly one", prepared.stdout)
        self.assertEqual(output.read_text(), "")
        bundle_dir = project / "src-tauri/target" / target / "release/bundle/macos"
        bundle_dir.mkdir(parents=True)
        for name in ("First", "Second"):
            (bundle_dir / f"{name}.app").mkdir()
        prepared, output = self.run_tauri_artifact_preparation(
            project, target, platform
        )
        self.assertNotEqual(prepared.returncode, 0, prepared.stdout)
        self.assertIn("Expected exactly one", prepared.stdout)
        self.assertEqual(output.read_text(), "")

    def test_project_name_configures_tauri_identity(self) -> None:
        result, destination = self.copy_template(
            "use_tauri=true",
            "project_name=mizu-pairrank", "release_type=tauri",
            "tauri_package_name=legacy-desktop",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        package = json.loads((destination / "package.json").read_text())
        cargo_toml = (destination / "src-tauri/Cargo.toml").read_text()
        main_rs = (destination / "src-tauri/src/main.rs").read_text()

        self.assertEqual(package["name"], "mizu-pairrank")
        self.assertIn('name = "mizu-pairrank"', cargo_toml)
        self.assertIn('name = "mizu_pairrank_lib"', cargo_toml)
        self.assertIn("mizu_pairrank_lib::run()", main_rs)

        policy = json.loads((destination / ".github/release.json").read_text())
        self.assertEqual(policy["version"]["locks"][-1]["package"], "mizu-pairrank")
        self.assertNotIn("tauri_package_name", (destination / ".copier-answers.yml").read_text())

    def test_unmapped_release_input_blocks_upgrade(self):
        destination = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (destination / ".copier-answers.yml").write_text("release_type: docker-project\n")
        result = self.copy_template_into(
            destination,
            "use_docker=true", "release_type=docker-project",
            "docker_project_release_paths=[Dockerfile, scripts/custom.sh]",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("公開パス", result.stdout)

    def test_invalid_docker_build_paths_fail(self):
        destination = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (destination / ".copier-answers.yml").write_text("release_type: docker-project\n")
        for name in ("../Dockerfile", ".git/config", "docker/./Dockerfile", "docker/*"):
            with self.subTest(name=name):
                spec = {"images": {"extended": {"dockerfile": name}}}
                result = self.copy_template_into(
                    destination, "use_docker=true", "release_type=docker-project",
                    "docker_version_scheme=upstream-revision",
                    f"docker_project_build={json.dumps(spec)}",
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Dockerfile", result.stdout)

    def test_tauri_values_are_preserved_in_json_outputs(self) -> None:
        product_name = "Desk & App's Name"

        result, destination = self.copy_template(
            "use_tauri=true",
            f"tauri_product_name={product_name}",
            "tauri_identifier=com.example.escaped",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        package = json.loads((destination / "package.json").read_text())
        tauri_config = json.loads((destination / "src-tauri/tauri.conf.json").read_text())

        self.assertEqual(package["description"], product_name)
        self.assertEqual(tauri_config["productName"], product_name)

    def test_tauri_html_product_name_is_escaped(self) -> None:
        product_name = "ACME & Beta"

        result, destination = self.copy_template(
            "use_tauri=true",
            f"tauri_product_name={product_name}",
            "tauri_identifier=com.example.escaped",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        index_html = (destination / "index.html").read_text()

        self.assertIn("ACME &amp; Beta", index_html)
        self.assertNotIn(product_name, index_html)

    def test_invalid_tauri_product_name_is_rejected(self) -> None:
        result, _destination = self.copy_template(
            "use_tauri=true",
            "tauri_product_name=Bad/Name",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Tauri アプリ名", result.stdout)

    def test_tauri_identifier_allows_hyphenated_segments(self) -> None:
        result, destination = self.copy_template(
            "use_tauri=true",
            "tauri_identifier=com.example.my-app",
        )

        self.assertEqual(result.returncode, 0, result.stdout)

        tauri_config = json.loads((destination / "src-tauri/tauri.conf.json").read_text())

        self.assertEqual(tauri_config["identifier"], "com.example.my-app")

    def test_invalid_tauri_identifier_is_rejected(self) -> None:
        result, _destination = self.copy_template(
            "use_tauri=true",
            "tauri_identifier=invalid",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Tauri アプリ識別子", result.stdout)

    def test_tauri_identifier_with_underscore_is_rejected(self) -> None:
        result, _destination = self.copy_template(
            "use_tauri=true",
            "tauri_identifier=com.example.my_app",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Tauri アプリ識別子", result.stdout)

    def test_invalid_tauri_version_is_rejected(self) -> None:
        result, _destination = self.copy_template(
            "use_tauri=true",
            "project_version=1.0",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Tauri アプリバージョン", result.stdout)

    def test_tauri_version_with_empty_prerelease_segment_is_rejected(self) -> None:
        result, _destination = self.copy_template(
            "use_tauri=true",
            "project_version=1.2.3-..",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Tauri アプリバージョン", result.stdout)

    def test_malformed_tauri_version_rejection_has_bounded_runtime(self) -> None:
        for version in (
            "0.0.0-0." + "--." * 30,
            "0.0.0-0." + "--." * 1000,
            "0.0.0-" + "aa." * 1000 + "!",
            "0.0.0-" + "a" * 100000 + "!",
            "0.0.0-" + "0" * 100000 + ".",
            "0.0.0+" + "--." * 1000,
        ):
            with self.subTest(version=version[:80], length=len(version)):
                with tempfile.TemporaryDirectory() as destination_root:
                    try:
                        result = self.copy_template_into(
                            Path(destination_root) / "project",
                            "use_tauri=true",
                            f"project_version={version}",
                            pretend=True,
                            timeout=5,
                        )
                    except subprocess.TimeoutExpired:
                        self.fail("Copier did not reject malformed SemVer within 5 seconds")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Tauri アプリバージョン", result.stdout)

    def test_tauri_version_accepts_semver_identifiers_and_build_metadata(self) -> None:
        for version in (
            "0.0.0",
            "1.2.3-0.10",
            "1.2.3+001.build-7",
            "1.2.3-00a.01-.0+001",
            "1.2.3-00alpha.01-.--.a0+001.build-7",
            "1.2.3--.--+--.001",
            "0.0.0-0." + "--." * 1000 + "1+001",
        ):
            with self.subTest(version=version[:80], length=len(version)):
                result, project = self.copy_template(
                    "use_tauri=true", f"project_version={version}"
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                for path in ("package.json", "src-tauri/tauri.conf.json"):
                    self.assertEqual(
                        json.loads((project / path).read_text())["version"], version
                    )
                self.assertIn(
                    f'version = "{version}"',
                    (project / "src-tauri/Cargo.toml").read_text(),
                )

    def test_tauri_version_rejects_invalid_semver_identifiers(self) -> None:
        for version in (
            "01.2.3", "1.02.3", "1.2.03", "v1.2.3",
            "1.2.3-00", "1.2.3-alpha.01", "1.2.3-", "1.2.3-alpha.",
            "1.2.3-alpha..1", "1.2.3+", "1.2.3+build.", "1.2.3+build..7",
            "1.2.3-alpha_1", "1.2.3-\u03b1", "1.2.3+\u0661",
        ):
            with self.subTest(version=version):
                result, _project = self.copy_template(
                    "use_tauri=true", f"project_version={version}"
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Tauri アプリバージョン", result.stdout)

    def test_tauri_cannot_be_combined_with_conflicting_runtime_support(self) -> None:
        result, _destination = self.copy_template(
            "use_tauri=true",
            "use_chrome_extension=true",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Tauri と Chrome Extension", result.stdout)

    def test_rust_quality_tools_select_only_supported_linux_packages(self) -> None:
        for selected in ([], ["jq"], ["imagemagick"], ["ffmpeg", "imagemagick", "jq"]):
            with self.subTest(selected=selected):
                result, project = self.copy_template("use_rust=true", data={"rust_quality_tools": selected})
                self.assertEqual(result.returncode, 0, result.stdout)
                recorded = yaml.safe_load((project / ".copier-answers.yml").read_text())
                self.assertEqual(recorded["rust_quality_tools"], selected)
                jobs = yaml.safe_load((project / ".github/workflows/rust-quality-checks.yml").read_text())["jobs"]
                steps = jobs["rust-quality-checks"]["steps"]
                installs = [step["run"] for step in steps if "apt-get install" in step.get("run", "")]
                self.assertEqual(len(installs), int(bool(selected)))
                self.assertNotIn("apt-get install", str(jobs["native-pr-checks"]))
                if installs:
                    script = installs[0]
                    self.assertIn("sudo apt-get install --yes --no-install-recommends " + " ".join(selected),
                                  script.splitlines())
                    for tool, probe in (("ffmpeg", "ffmpeg -version"), ("ffmpeg", "ffprobe -version"),
                                        ("imagemagick", "magick -version"), ("imagemagick", "convert -version"),
                                        ("jq", "jq --version")):
                        self.assertEqual(probe in script, tool in selected)
        result, _ = self.copy_template("use_rust=true", "rust_quality_tools=[unsupported]")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rust_quality_tools", result.stdout)

    def test_rust_quality_tools_migrate_boolean_once(self) -> None:
        template = self.copy_template_repository()
        config = template / "copier.yml"
        current = config.read_text()
        config.write_text(current[:current.index("rust_quality_tools:")] + """
rust_quality_ffmpeg:
  type: bool
  default: false
  when: "{{ use_rust }}"
""" + current[current.index("homebrew_tap_repository:"):])
        self.commit_repository(template, "Legacy FFmpeg selection")
        projects = [self.create_versioned_project(template, "use_rust=true", f"rust_quality_ffmpeg={value}")
                    for value in ("true", "false")]
        config.write_text(current)
        self.commit_repository(template, "Select quality tools")
        for project, expected in zip(projects, (["ffmpeg"], []), strict=True):
            with self.subTest(expected=expected):
                result = self.update_versioned_project(project)
                self.assertEqual(result.returncode, 0, result.stdout)
                answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
                self.assertNotIn("rust_quality_ffmpeg", answers)
                self.assertEqual(answers["rust_quality_tools"], expected)
                workflow = project / ".github/workflows/rust-quality-checks.yml"
                self.assertEqual("ffprobe -version" in workflow.read_text(), bool(expected))
        self.commit_repository(projects[0], "Migrate tools")
        result = self.update_versioned_project(projects[0], "rust_quality_tools=[]")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("ffmpeg", (projects[0] / ".github/workflows/rust-quality-checks.yml").read_text())

    def test_tauri_with_root_rust_generates_both_quality_gates(self) -> None:
        result, destination = self.copy_template(
            "use_rust=true",
            "use_tauri=true",
            "rust_quality_tools=[ffmpeg]",
        )
        self.assertEqual(result.returncode, 0, result.stdout)

        answers = yaml.safe_load((destination / ".copier-answers.yml").read_text())
        self.assertTrue(answers["use_rust"])
        self.assertTrue(answers["use_tauri"])
        for file in ("Cargo.toml", "src/main.rs", "src-tauri/Cargo.toml", "src/main.ts"):
            self.assertTrue((destination / file).is_file(), file)

        workflows = destination / ".github/workflows"
        rust_gate = (workflows / "rust-quality-checks.yml").read_text()
        self.assertIn("rust-quality-checks:", rust_gate)
        self.assertIn("cargo test --locked --all-targets --all-features", rust_gate)
        self.assertIn("sudo apt-get install --yes --no-install-recommends ffmpeg", rust_gate)
        self.assertNotIn("unittest", rust_gate)
        tauri_gate = (workflows / "tauri-quality-checks.yml").read_text()
        self.assertIn("tauri-quality-checks:", tauri_gate)
        self.assertIn("run: npm run check", tauri_gate)
        scripts = json.loads((destination / "package.json").read_text())["scripts"]
        self.assertIn("--manifest-path src-tauri/Cargo.toml", scripts["cargo:test"])
        rust_guidance = (destination / ".codex/languages/rust.md").read_text()
        self.assertIn("cargo test --locked --all-targets --all-features", rust_guidance)
        self.assertIn("src-tauri/Cargo.toml", rust_guidance)
        self.assertNotIn("unittest", rust_guidance)

        dependabot = yaml.safe_load((destination / ".github/dependabot.yml").read_text())
        self.assertEqual(
            {
                update["directory"]
                for update in dependabot["updates"]
                if update["package-ecosystem"] == "cargo"
            },
            {"/", "/src-tauri"},
        )

    def test_copier_update_adds_tauri_to_existing_rust_cli(self) -> None:
        template = self.copy_template_repository()
        self.commit_repository(template, "template")
        project = self.create_versioned_project(
            template,
            "use_rust=true",
            "rust_quality_tools=[ffmpeg]",
        )
        rust_source = project / "src/main.rs"
        original_source = 'fn main() { println!("existing CLI"); }\n'
        rust_source.write_text(original_source)
        rust_workflow = project / ".github/workflows/rust-quality-checks.yml"
        original_jobs = yaml.safe_load(rust_workflow.read_text())["jobs"]
        self.assertIn("native-pr-checks", original_jobs)
        self.commit_repository(project, "custom CLI")

        result = self.update_versioned_project(project, "use_tauri=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(rust_source.read_text(), original_source)
        original_workflow = rust_workflow.read_bytes()
        updated_jobs = yaml.safe_load(original_workflow)["jobs"]
        self.assertEqual(set(updated_jobs), {"rust-quality-checks"})
        self.assertIn(b"cargo test --locked", original_workflow)
        self.assertNotIn(b"cargo build --release", original_workflow)
        self.assertNotIn("[profile.release]", (project / "Cargo.toml").read_text())
        tauri_jobs = yaml.safe_load((project / ".github/workflows/tauri-quality-checks.yml").read_text())["jobs"]
        self.assertIn("native-pr-checks", tauri_jobs)
        self.assertFalse((project / ".github/scripts/rust-native-pr.py").exists())
        self.assertTrue((project / "src/main.ts").is_file())
        self.assertTrue((project / "src-tauri/Cargo.toml").is_file())
        self.assertTrue((project / ".github/workflows/tauri-quality-checks.yml").is_file())

        workflows = project / ".github/workflows"
        gui_gate = (workflows / "tauri-quality-checks.yml").read_bytes()
        self.commit_repository(project, "existing CLI and GUI")
        result = self.update_versioned_project(project, "release_type=tauri")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(rust_source.read_text(), original_source)
        self.assertEqual(rust_workflow.read_bytes(), original_workflow)
        self.assertIn(b"Smoke test Linux distribution ZIP", gui_gate)
        self.assertIn(b"Smoke test Linux distribution ZIP", (workflows / "tauri-quality-checks.yml").read_bytes())
        release = yaml.safe_load((workflows / "tauri-build.yml").read_text())
        self.assertEqual(
            [target["platform"] for target in release["jobs"]["build"]["strategy"]["matrix"]["include"]],
            ["linux-x86_64", "windows-x64", "windows-arm64", "macos-arm64"],
        )

    def test_tauri_with_root_rust_rejects_unsupported_workflows(self) -> None:
        for mode in ("standard", "docker", "docker-project"):
            with self.subTest(mode=mode):
                result, _ = self.copy_template(
                    "use_rust=true", "use_tauri=true", "use_docker=true", f"release_type={mode}"
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("release_type=tauri", result.stdout)

    def test_tauri_version_source_wins_when_python_is_enabled(self) -> None:
        result, destination = self.copy_template(
            "use_python=true",
            "use_tauri=true",
            "release_type=standard",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((destination / '.github/release.json').read_text())
        self.assertEqual([source['path'] for source in policy['version']['sources']], ['package.json', 'src-tauri/tauri.conf.json', 'src-tauri/Cargo.toml'])

    def test_tauri_version_source_is_used_for_docker_release(self) -> None:
        result, destination = self.copy_template(
            "use_tauri=true",
            "use_docker=true",
            "release_type=docker",
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((destination / '.github/release.json').read_text())
        self.assertEqual([source['path'] for source in policy['version']['sources']], ['package.json', 'src-tauri/tauri.conf.json', 'src-tauri/Cargo.toml'])


    def test_workflow_pins_have_one_source_of_truth(self) -> None:
        registry = action_pins(include_template=True)
        self.assertTrue(registry)
        for pin in registry.values():
            self.assertRegex(pin, r"^[0-9a-f]{40} # v[0-9]+(?:\.[0-9]+)*$")

        root_workflow = REPO_ROOT / ".github/workflows/template-quality-checks.yml"
        self.assert_workflow_matches_action_pin_registry(root_workflow, registry)
        # Static workflow YAML cannot import Jinja. The generated workflows and
        # their includes must, so future pins cannot drift in another copy.
        for source in [
            *(TEMPLATE / ".github/workflows").glob("*.jinja"),
            *(REPO_ROOT / "includes").glob("*.yml.jinja"),
        ]:
            for line in source.read_text().splitlines():
                uses = line.strip().removeprefix("- ").removeprefix("uses: ")
                self.assertNotRegex(
                    uses, r"^[\w.-]+/[\w./-]+@", f"{source.name}: {line}"
                )

    def assert_workflow_matches_action_pin_registry(
        self, workflow: Path, registry: dict[str, str]
    ) -> None:
        action_lines = [
            line
            for line in (raw.strip().removeprefix("- ") for raw in workflow.read_text().splitlines())
            if line.startswith("uses: ") and not line.removeprefix("uses: ").startswith("./")
        ]
        self.assertTrue(action_lines, workflow.name)
        for action_line in action_lines:
            match = re.fullmatch(r"uses: ([^@]+)@([0-9a-f]{40} # v[0-9]+(?:\.[0-9]+)*)", action_line)
            self.assertIsNotNone(match, f"{workflow.name}: {action_line}")
            reference, pin = match.groups()
            self.assertEqual(pin, registry.get("/".join(reference.split("/")[:2])), action_line)

    def test_generated_workflows_pin_current_github_actions(self) -> None:
        workflows_without_external_actions = {"repo-template-policy-target.yml"}
        read_only_pr_workflows = {
            "chrome-extension-quality-checks.yml",
            "docker-quality-checks.yml",
            "pr-quality-checks.yml",
            "release-classification.yml",
            "rust-quality-checks.yml",
            "tauri-quality-checks.yml",
        }
        configurations = {
            "python_release": (
                (
                    "use_python=true",
                    "release_type=standard",
                ),
                {"pr-quality-checks.yml", "release-classification.yml", "release.yml", "security-checks.yml"},
            ),
            "docker_release": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                ),
                {"docker-quality-checks.yml", "docker-release.yml"},
            ),
            "docker_quality": (
                (
                    "use_python=false",
                    "use_docker=true",
                ),
                {"docker-quality-checks.yml"},
            ),
            "docker_project": (
                ("use_docker=true", "release_type=docker-project"),
                {"docker-quality-checks.yml", "docker-release.yml"},
            ),
            "python_audit": (
                ("use_python=true",),
                {"pr-quality-checks.yml", "security-checks.yml"},
            ),
            "python_trial": (
                ("use_python=true", "linux_runner_trial=python"),
                {"pr-quality-checks.yml", "security-checks.yml", "start-runner.yml"},
            ),
            "rust_audit_release": (
                ("use_rust=true", "release_type=standard"),
                {"rust-quality-checks.yml", "security-checks.yml", "release.yml"},
            ),
            "rust": (
                ("use_python=false", "use_rust=true"),
                {"rust-quality-checks.yml", "security-checks.yml"},
            ),
            "tauri": (
                ("use_python=false", "use_tauri=true"),
                {"tauri-quality-checks.yml", "security-checks.yml"},
            ),
            "tauri_build": (
                ("use_tauri=true", "release_type=tauri"),
                {"tauri-quality-checks.yml", "tauri-build.yml", "tauri-release-monitor.yml", "security-checks.yml"},
            ),
            "chrome_release": (
                (
                    "use_python=false",
                    "use_chrome_extension=true",
                    "release_type=chrome-extension",
                ),
                {
                    "chrome-extension-quality-checks.yml",
                    "chrome-extension-release.yml",
                },
            ),
        }

        registry = action_pins(include_trial=True)

        for name, (answers, expected_workflows) in configurations.items():
            with self.subTest(name=name):
                result, destination = self.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                workflow_directory = destination / ".github/workflows"
                expected_workflows = expected_workflows | workflows_without_external_actions | {"repo-template-policy.yml"}
                if any("release" in workflow or "tauri-build" in workflow for workflow in expected_workflows):
                    expected_workflows = expected_workflows | {"release-classification.yml"}
                self.assertEqual(
                    {workflow.name for workflow in workflow_directory.glob("*.yml")},
                    expected_workflows,
                )

                self.assertFalse((destination / "includes").exists())
                self.assertTrue((destination / ".github/scripts/install-actionlint.sh").is_file())
                for workflow_name in expected_workflows:
                    workflow = workflow_directory / workflow_name
                    if workflow_name not in workflows_without_external_actions:
                        self.assert_workflow_matches_action_pin_registry(workflow, registry)
                    if workflow_name in read_only_pr_workflows:
                        source = workflow.read_text()
                        config = yaml.safe_load(source)
                        self.assertNotIn("secrets.", source, workflow_name)
                        for job in config["jobs"].values():
                            permissions = job.get("permissions", config["permissions"])
                            self.assertNotIn("write", permissions.values(), workflow_name)
                            for step in job["steps"]:
                                if step.get("uses", "").startswith("actions/checkout@"):
                                    self.assertIs(step["with"]["persist-credentials"], False, workflow_name)
                    checked = subprocess.run(
                        ["actionlint", "-shellcheck=", str(workflow)],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_only_project_files_are_generated(self) -> None:
        result, destination = self.copy_template("use_python=false")
        self.assertEqual(result.returncode, 0, result.stdout)
        for name in (
            "includes", "template", "template_tests", "copier.yml", "README.md",
            "CONTEXT.md", "docs/repo-template", ".github/workflows/template-quality-checks.yml",
            ".github/scripts/install-actionlint.sh",
        ):
            self.assertFalse((destination / name).exists(), name)
        self.assertTrue((destination / ".gitignore").is_file())

    def test_rerun_timing_uses_the_attempt_start(self) -> None:
        from contextlib import redirect_stdout
        from unittest import mock

        from template_tests.actions_timing import print_attempt

        run = {
            "path": ".github/workflows/template-quality-checks.yml",
            "status": "completed",
            "conclusion": "success",
            "event": "pull_request",
            "head_sha": "a" * 40,
            "html_url": "https://github.com/example/project/actions/runs/1",
            "created_at": "2026-11-29T09:00:00Z",
            "run_started_at": "2026-11-30T09:00:00Z",
        }
        job = {
            "name": "template-quality-checks",
            "runner_name": "test runner",
            "started_at": "2026-11-30T09:00:04Z",
            "completed_at": "2026-11-30T09:01:04Z",
            "conclusion": "success",
            "steps": [],
        }
        output = StringIO()
        with (
            mock.patch("template_tests.actions_timing.fetch", side_effect=[run, [{"jobs": [job]}]]),
            redirect_stdout(output),
        ):
            print_attempt("example/project", 1, 2)

        report = output.getvalue()
        self.assertIn("Total through last job: 64s.", report)
        self.assertIn("| template-quality-checks | success | 4s | — | 60s |", report)


    def test_dependabot_config_tracks_rendered_ecosystems_and_workflows(self) -> None:
        configurations = {
            "no_updates": (("use_python=false",), None),
            "python": (
                ("use_python=true",),
                (("uv", "/"), ("github-actions", "/")),
            ),
            "rust": (
                ("use_python=false", "use_rust=true"),
                (("cargo", "/"), ("github-actions", "/")),
            ),
            "tauri": (
                ("use_python=false", "use_tauri=true"),
                (
                    ("cargo", "/src-tauri"),
                    ("npm", "/"),
                    ("github-actions", "/"),
                ),
            ),
            "chrome_extension": (
                ("use_python=false", "use_chrome_extension=true"),
                (("npm", "/"), ("github-actions", "/")),
            ),
            "chrome_extension_release": (
                ("use_chrome_extension=true", "release_type=chrome-extension"),
                (("npm", "/"), ("github-actions", "/")),
            ),
            "docker_without_release": (
                ("use_docker=true",),
                (("docker", "/"), ("github-actions", "/")),
            ),
            "compose_only": (
                ("use_python=false",),
                (("docker-compose", "/"),),
            ),
            "compose_with_python_and_docker": (
                ("use_python=true", "use_docker=true"),
                (
                    ("uv", "/"), ("docker", "/"), ("docker-compose", "/"),
                    ("github-actions", "/"),
                ),
            ),
            "upstream_docker": (
                ("use_docker=true", "release_type=docker", "docker_version_scheme=upstream-revision"),
                (("github-actions", "/"),),
            ),
            "docker_release": (
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                ),
                (("docker", "/"), ("github-actions", "/")),
            ),
            "release_workflow_only": (
                ("use_python=false", "release_type=standard"),
                (("github-actions", "/"),),
            ),
        }

        for name, (answers, expected_updates) in configurations.items():
            with self.subTest(name=name):
                destination = Path(self.enterContext(tempfile.TemporaryDirectory()))
                if name.startswith("compose_"):
                    (destination / "compose.yaml").write_text("services: {}\n")
                result = self.copy_template_into(destination, *answers)
                self.assertEqual(result.returncode, 0, result.stdout)

                dependabot_config = destination / ".github/dependabot.yml"
                if expected_updates is None:
                    self.assertFalse(dependabot_config.exists())
                    continue

                ignored: tuple[str, ...] = ()
                if ("npm", "/") in expected_updates:
                    manifest = json.loads((destination / "package.json").read_text())
                    ignored = tuple(sorted(set(manifest["devDependencies"]) - {"@tauri-apps/cli"}))
                self.assertEqual(
                    dependabot_config.read_text(),
                    self.expected_dependabot_config(*expected_updates, root_npm_ignored=ignored),
                )

    def test_root_npm_excludes_shared_coverage_but_not_project_jsdom(self) -> None:
        for node_version in ("24", "26"):
            with self.subTest(node=node_version):
                result, destination = self.copy_template(
                    "use_python=false", "use_tauri=true",
                    f"node_version={node_version}",
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                config = yaml.safe_load((destination / ".github/dependabot.yml").read_text())
                npm = next(update for update in config["updates"]
                           if (update["package-ecosystem"], update["directory"]) == ("npm", "/"))
                names = {entry["dependency-name"] for entry in npm["ignore"]}
                self.assertEqual(names, {
                    "@types/node", "@vitest/coverage-v8", "oxlint",
                    "oxlint-tsgolint", "prettier", "typescript", "vite", "vitest",
                })
                package = json.loads((destination / "package.json").read_text())
                dev = package["devDependencies"]
                self.assertTrue(dev["@types/node"].startswith(f"^{node_version}."))
                self.assertEqual(dev["vitest"], dev["@vitest/coverage-v8"])
                self.assertNotIn("@tauri-apps/cli", names)
                self.assertNotIn("@tauri-apps/api", names)
                for entry in npm["ignore"]:
                    self.assertEqual(set(entry["update-types"]), {
                        "version-update:semver-major", "version-update:semver-minor",
                        "version-update:semver-patch",
                    })

    def test_dependabot_recopy_retires_root_npm_group_exclusions(self) -> None:
        retired = "dependabot_root_npm_group_exclude_patterns"
        for profile in ("use_tauri", "use_chrome_extension"):
            with self.subTest(profile=profile):
                result, project = self.copy_template(f"{profile}=true")
                self.assertEqual(result.returncode, 0, result.stdout)
                path = project / ".copier-answers.yml"
                self.assertNotIn(retired, yaml.safe_load(path.read_text()))
                path.write_text(path.read_text() + f'{retired}: ["pdfmake", "@tauri-apps/*"]\n')

                result = self.recopy_template(project)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn(retired, yaml.safe_load(path.read_text()))
                config = yaml.safe_load((project / ".github/dependabot.yml").read_text())
                npm = next(item for item in config["updates"] if item["package-ecosystem"] == "npm")
                if profile == "use_tauri":
                    self.assertEqual(npm["groups"], {
                        "tauri": {"patterns": ["@tauri-apps/*"], "update-types": ["minor", "patch"]},
                    })
                else:
                    self.assertNotIn("groups", npm)
                self.assertNotIn("pdfmake", {rule["dependency-name"] for rule in npm["ignore"]})

    def test_shared_actions_follow_the_policy_without_disabling_other_updates(self):
        for policy in (True, False):
            with self.subTest(policy=policy):
                result, root = self.copy_template("use_tauri=true", f"use_repo_template_policy={policy}")
                self.assertEqual(result.returncode, 0, result.stdout)
                updates = yaml.safe_load((root / ".github/dependabot.yml").read_text())["updates"]
                actions = next(item for item in updates if item["package-ecosystem"] == "github-actions")
                self.assertEqual(actions["groups"], {"github-actions": {"patterns": ["*"]}})
                ignored = {rule["dependency-name"] for rule in actions.get("ignore", [])}
                self.assertEqual(ignored, set(action_pins()))
                for name in ("actions/cache", "actions/setup-go", "github/codeql-action"):
                    self.assertNotIn(name, ignored)

    def test_dependabot_conventions_survive_recopy(self) -> None:
        result, project = self.copy_template("use_docker=true", "use_python=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        path = project / ".copier-answers.yml"
        path.write_text(path.read_text() + "use_dependabot_docker: false\nuse_dependabot_github_actions: false\n")
        result = self.recopy_template(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(
            (project / ".github/dependabot.yml").read_text(),
            self.expected_dependabot_config(("uv", "/"), ("docker", "/"), ("github-actions", "/")),
        )
        self.assertNotIn("use_dependabot_docker:", path.read_text())
        self.assertNotIn("use_dependabot_github_actions:", path.read_text())

    def test_tauri_oxlint_config_allows_node_globals_in_config_files(self) -> None:
        result, destination = self.copy_template("use_tauri=true")

        self.assertEqual(result.returncode, 0, result.stdout)

        oxlint_config = json.loads((destination / ".oxlintrc.json").read_text())
        node_overrides = [
            override
            for override in oxlint_config["overrides"]
            if override["files"] == ["vite.config.ts", "vitest.config.ts"]
        ]

        self.assertEqual(len(node_overrides), 1)
        self.assertTrue(node_overrides[0]["env"]["node"])
