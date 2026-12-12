"""Offline Copier fixtures for shared Docker quality and publication."""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCKER = {"use_python": False, "use_docker": True, "release_type": "none"}


class DockerCommonizationTest(unittest.TestCase):
    def render(self, **options):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        project = Path(directory) / "project"
        answers = self.write_answers(Path(directory), DOCKER | options)
        self.copy(answers, project)
        return project

    def write_answers(self, directory, answers):
        result = directory / "answers.json"
        result.write_text(json.dumps(answers))
        return result

    def copy(self, answers, project):
        subprocess.run(
            ["copier", "copy", "--trust", "--defaults", "--skip-tasks",
             "--data-file", str(answers), str(ROOT), str(project)],
            check=True, capture_output=True, text=True,
        )

    def lint(self, workflow, *, queue=False):
        if shutil.which("actionlint"):
            # Older actionlint has only this known diagnostic on the existing
            # release queue syntax; all other diagnostics still fail.
            options = ["-ignore", 'unexpected key "queue"'] if queue else []
            result = subprocess.run(
                ["actionlint", *options, str(workflow)], text=True, capture_output=True
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @staticmethod
    def workflows(project, name):
        return project / ".github" / "workflows" / f"{name}.yml"

    def test_default_docker_quality_keeps_single_job(self):
        project = self.render()
        workflow = self.workflows(project, "docker-quality-checks")
        text = workflow.read_text()
        self.assertIn("  docker-quality-checks:\n    runs-on: ubuntu-latest", text)
        self.assertIn("      contents: read".lstrip(), text)
        self.assertIn("persist-credentials: false", text)
        self.assertNotIn("matrix:", text)
        self.assertNotIn("secrets.", text)
        self.assertIn("--network none --entrypoint sh", text)
        self.assertEqual(text.count("hashFiles('.github/scripts/docker-quality-hook.sh') != ''"), 3)
        self.assertLess(text.index("actions/checkout@"), text.index("hashFiles("))
        self.assertIn("if: steps.stages.outputs.test == 'true'", text)
        self.assertIn("          target: test", text)
        self.lint(workflow)

    def test_multi_arch_test_target_and_hooks(self):
        for arm in ("native", "qemu"):
            with self.subTest(arm=arm):
                project = self.render(
                    docker_quality_platforms=["linux/amd64", "linux/arm64"],
                    docker_quality_arm_mode=arm,
                    docker_smoke_command="python --version",
                )
                workflow = self.workflows(project, "docker-quality-checks")
                text = workflow.read_text()
                self.assertIn("- platform: linux/amd64", text)
                self.assertIn("- platform: linux/arm64", text)
                self.assertEqual("ubuntu-24.04-arm" in text, arm == "native")
                self.assertEqual("docker/setup-qemu-action@" in text, arm == "qemu")
                self.assertEqual(text.count("          push: false"), 2)
                self.assertEqual(text.count('          context: "."'), 2)
                self.assertTrue((project / ".dockerignore").is_file())
                self.assertIn('DOCKER_TEST_IMAGE: repo-template-test:', text)
                self.assertIn('--call=targets,format=json --quiet --platform "$DOCKER_QUALITY_PLATFORM"', text)
                self.assertIn("if: steps.stages.outputs.test == 'true'", text)
                self.assertIn("          target: test", text)
                self.assertNotIn("DOCKER_TEST_TARGET", text)
                self.assertIn("--network none --entrypoint sh", text)
                self.assertNotIn("--network none", text.split("Run Docker smoke test")[0])
                self.assertIn("run: bash -- .github/scripts/docker-quality-hook.sh before", text)
                self.assertIn("run: bash -- .github/scripts/docker-quality-hook.sh after", text)
                self.assertIn("if: always() && steps.checkout.outcome == 'success'", text)
                self.assertIn("run: bash -- .github/scripts/docker-quality-hook.sh cleanup", text)
                self.assertIn("timeout-minutes: 5", text)
                self.assertNotIn("continue-on-error", text)
                self.assertNotIn("secrets.", text)
                self.assertIn("  docker-quality-checks:\n    needs: docker-quality-platforms", text)
                self.assertIn('run: test "$PLATFORM_RESULT" = success', text)
                self.lint(workflow)

    def test_buildx_detection_requires_a_named_test_stage_and_valid_output(self):
        project = self.render()
        quality = self.workflows(project, "docker-quality-checks")
        job = yaml.safe_load(quality.read_text())["jobs"]["docker-quality-checks"]
        detect = next(step for step in job["steps"] if step.get("id") == "stages")
        self.assertEqual(detect["shell"], "bash")
        output = project / "outputs"
        for targets, status, expected in (
            ('{"targets":[{"default":true}]}', 0, "test=false"),
            ('{"targets":[{"name":"tests","description":"test"}]}', 0, "test=false"),
            ('{"targets":[{"name":"test"},{"name":"runtime"}]}', 0, "test=true"),
            ('{"targets":[{"name":"test"}]}', 1, None),
            ('{}', 0, None),
            ('', 0, None),
        ):
            with self.subTest(targets=targets, status=status):
                output.write_text("")
                result = subprocess.run(
                    ["bash", "-eo", "pipefail", "-c",
                     'docker() { echo "$TARGETS"; return "$STATUS"; }\n' + detect["run"]],
                    cwd=project, capture_output=True, text=True,
                    env={**os.environ, "TARGETS": targets, "STATUS": str(status),
                         "DOCKERFILE_PATH": "Dockerfile", "DOCKER_BUILD_CONTEXT": ".",
                         "GITHUB_OUTPUT": str(output)},
                )
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(output.read_text().strip(), expected)

    def test_standard_smokes_always_use_an_offline_container(self):
        project = self.render(release_type="docker", docker_smoke_command="smbclient --version")
        no_smoke = self.render(release_type="docker")
        release = self.workflows(project, "docker-release")
        baseline = release.read_text()
        command = "docker run --rm --network none release-check smbclient --version"
        self.assertEqual(baseline.count(command), 1)
        self.assertIn(
            "docker run --rm --network none --entrypoint sh",
            self.workflows(project, "docker-quality-checks").read_text(),
        )
        self.assertEqual(
            self.workflows(no_smoke, "docker-release").read_text(),
            baseline.replace(f"          {command}\n", ""),
        )
        self.assertNotIn("docker_smoke_offline:", (project / ".copier-answers.yml").read_text())
        for workflow in (release, self.workflows(no_smoke, "docker-release")):
            self.lint(workflow, queue=True)

    def release(self, project):
        spec = importlib.util.spec_from_file_location(
            "docker_common_release", project / ".github/scripts/release.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module, json.loads((project / ".github/release.json").read_text())

    def test_upstream_revision_defaults_to_all_merges_and_r0(self):
        project = self.render(
            release_type="docker-project",
            docker_project_version_scheme="upstream-revision",
            docker_project_release_paths=["Dockerfile", ".github/scripts/docker-image-project.sh"],
        )
        controller, policy = self.release(project)
        self.assertEqual(policy["version"]["revision_path"], "revision")
        self.assertTrue(policy["version"]["initial_revision_zero"])
        self.assertNotIn("revision_policy", policy["version"])
        self.assertNotIn("    paths:", self.workflows(project, "docker-project-release").read_text())
        self.assertEqual(
            controller.choose(policy, "3.4.5", None, None, lambda _: [],
                              base_revision="r9", input_version="3.5.0")[2]["release_tag"],
            "3.5.0",
        )
        plan = controller.publication(policy, "3.5.0", "r3")
        self.assertEqual(plan["images"][0]["tag"], "3.5.0-r3")
        self.assertEqual(plan["latest_image"], "extended")
        self.assertIn(".github/scripts/docker-image-project.sh", plan["release_paths"])

    def test_standard_docker_can_adopt_legacy_upstream_revisions(self):
        default = self.render(release_type="docker")
        _, default_policy = self.release(default)
        default_workflow = self.workflows(default, "docker-release").read_text()
        self.assertEqual(default_policy["version"]["scheme"], "semver")
        self.assertNotIn("initial_revision_zero", default_policy["version"])
        self.assertIn("  workflow_dispatch:", default_workflow)
        self.assertNotIn("-m unittest", default_workflow)

        project = self.render(
            release_type="docker", docker_project_version_scheme="upstream-revision",
        )
        controller, policy = self.release(project)
        self.assertEqual(policy["version"]["scheme"], "upstream-revision")
        self.assertEqual(policy["version"]["revision_path"], "revision")
        self.assertTrue(policy["version"]["initial_revision_zero"])
        self.assertNotIn("revision_policy", policy["version"])
        workflow_path = self.workflows(project, "docker-release")
        workflow = workflow_path.read_text()
        self.assertIn("    branches: [main]", workflow)
        self.assertIn("  workflow_dispatch:", workflow)
        self.assertNotIn("    paths:", workflow)
        self.assertNotIn("-m unittest", workflow)
        self.assertIn("hashFiles('tests/docker_release_checks.sh')", workflow)
        self.assertLess(workflow.index("bash -- tests/docker_release_checks.sh"), workflow.index("push: true"))
        self.assertEqual(policy["publication"]["release_paths"], ["version", "Dockerfile", "revision"])
        for revision, suffix in (("r0", ""), ("r3", "-r3")):
            plan = controller.publication(policy, "0.41.3", revision)
            self.assertEqual(plan["release_tag"], "0.41.3" + suffix)
            self.assertEqual(plan["images"][0]["tag"], "0.41.3" + suffix)
            self.assertEqual(plan["latest_image"], "extended")
            self.assertFalse(plan["is_prerelease"])
        self.lint(workflow_path, queue=True)

    def test_optional_tag_prefix_and_dockerhub_credential(self):
        project = self.render(
            release_type="docker",
            docker_release_tag_prefix="v",
        )
        controller, policy = self.release(project)
        plan = controller.publication(policy, "1.2.3")
        self.assertEqual(plan["release_tag"], "v1.2.3")
        self.assertEqual(plan["images"][0]["tag"], "1.2.3")
        workflow = self.workflows(project, "docker-release").read_text()
        self.assertIn("${{ secrets.DOCKERHUB_TOKEN }}", workflow)
        self.assertNotIn("secrets.DOCKER_TOKEN", workflow)
        self.assertFalse((project / "_dockerhub_auth.yml").exists())
        self.assertFalse((project / "_release_config_paths.yml").exists())
