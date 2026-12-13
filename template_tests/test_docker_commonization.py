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

    def test_docker_without_publication_still_checks_both_targets(self):
        project = self.render()
        workflow = self.workflows(project, "docker-quality-checks")
        text = workflow.read_text()
        self.assertIn("  docker-quality-checks:\n    needs: docker-quality-platforms", text)
        self.assertIn("      contents: read".lstrip(), text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("matrix:", text)
        self.assertNotIn("secrets.", text)
        self.assertIn('bash -- tests/docker_smoke.sh "$LOCAL_IMAGE"', text)
        self.assertEqual(text.count("hashFiles('.github/scripts/docker-quality-hook.sh') != ''"), 3)
        self.assertLess(text.index("actions/checkout@"), text.index("hashFiles("))
        self.assertIn("if: steps.stages.outputs.test == 'true'", text)
        self.assertIn("          target: test", text)
        self.lint(workflow)

    def test_multi_arch_test_target_and_hooks(self):
        project = self.render(release_type="docker")
        workflow = self.workflows(project, "docker-quality-checks")
        text = workflow.read_text()
        jobs = yaml.safe_load(text)["jobs"]
        job = jobs["docker-quality-platforms"]
        self.assertEqual(job["strategy"]["matrix"]["include"], [
            {"platform": "linux/amd64", "runner": "ubuntu-latest"},
            {"platform": "linux/arm64", "runner": "ubuntu-24.04-arm"},
        ])
        self.assertFalse(job["strategy"]["fail-fast"])
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertEqual(job["env"]["DOCKER_QUALITY_PLATFORM"], "${{ matrix.platform }}")
        self.assertNotIn("docker/setup-qemu-action@", text)
        self.assertNotIn("emulated", text)
        self.assertEqual(text.count('platforms: ${{ matrix.platform }}'), 2)
        self.assertEqual(text.count("          push: false"), 2)
        self.assertEqual(text.count('          context: "."'), 2)
        self.assertTrue((project / ".dockerignore").is_file())
        self.assertIn('DOCKER_TEST_IMAGE: repo-template-test:', text)
        self.assertIn('--call=targets,format=json --quiet --platform "$DOCKER_QUALITY_PLATFORM"', text)
        self.assertIn("if: steps.stages.outputs.test == 'true'", text)
        self.assertIn("          target: test", text)
        self.assertNotIn("DOCKER_TEST_TARGET", text)
        self.assertIn('bash -- tests/docker_smoke.sh "$LOCAL_IMAGE"', text)
        self.assertIn('DOCKER_DEFAULT_PLATFORM: ${{ matrix.platform }}', text)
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
        job = yaml.safe_load(quality.read_text())["jobs"]["docker-quality-platforms"]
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

    def test_docker_smoke_script_is_shared_by_pr_and_release(self):
        project = self.render(release_type="docker")
        for workflow, image in (("docker-quality-checks", '"$LOCAL_IMAGE"'),
                                ("docker-release", "release-check")):
            path = self.workflows(project, workflow)
            text = path.read_text()
            self.assertIn("hashFiles('tests/docker_smoke.sh') != ''", text)
            self.assertEqual(text.count(f"bash -- tests/docker_smoke.sh {image}"), 1)
            self.assertNotIn("DOCKER_SMOKE_COMMAND", text)
            self.lint(path, queue=workflow == "docker-release")

    def test_upgrade_preserves_build_inputs_and_drops_old_list(self):
        import test_template

        helper = test_template.TemplateTest()
        self.addCleanup(helper.doCleanups)
        template = helper.copy_template_repository()
        config = template / "copier.yml"
        current = config.read_text()
        previous = current.replace('  - ".github/docker-project-build.json"\n', "")
        config.write_text(previous.replace("docker_version_scheme:", """docker_project_build:
  type: yaml
  default: {}
docker_project_release_paths:
  type: yaml
  default: []
docker_version_scheme:"""))
        legacy = template / "template/.github/{% if docker_project_build %}docker-project-build.json{% endif %}.jinja"
        legacy.write_text("{{ docker_project_build | tojson(indent=2) }}\n")
        helper.commit_repository(template, "Generate build declaration from answers")
        spec = {"images": {"extended": {"dockerfile": "images/Dockerfile"}},
                "verify_script": "scripts/verify.sh"}
        project = helper.create_versioned_project(
            template, "use_python=false", "use_docker=true", "release_type=docker-project",
            "docker_version_scheme=upstream-revision",
            "docker_project_release_paths=[images/Dockerfile, scripts/verify.sh]",
            f"docker_project_build={json.dumps(spec)}",
        )
        declaration = project / ".github/docker-project-build.json"
        original = declaration.read_bytes()
        self.assertEqual(json.loads(original), spec)
        config.write_text(current)
        legacy.unlink()
        helper.commit_repository(template, "Transfer build declaration to project")
        declaration.unlink()
        helper.commit_repository(project, "Missing build declaration")
        blocked = helper.update_versioned_project(project)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn(".github/docker-project-build.json", blocked.stdout)
        declaration.write_bytes(original)
        helper.commit_repository(project, "Restore build declaration")
        result = helper.update_versioned_project(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
        self.assertNotIn("docker_project_release_paths", answers)
        self.assertNotIn("docker_project_build", answers)
        self.assertEqual(declaration.read_bytes(), original)
        (project / "images").mkdir(exist_ok=True)
        (project / "images/Dockerfile").write_text("FROM scratch\n")
        (project / "scripts").mkdir(exist_ok=True)
        (project / "scripts/verify.sh").write_text("#!/bin/sh\n")
        helper.commit_repository(project, "Adopt project inputs")
        controller, _ = self.release(project)
        policy = controller.policy_at(controller.Git(project), "HEAD")
        self.assertEqual(policy["publication"]["release_paths"], [
            "version", "revision", "images/Dockerfile", ".github/release.json",
            "scripts/verify.sh", ".github/docker-project-build.json",
        ])

    def test_legacy_docker_answers_preserve_platforms_and_python_tags(self):
        project = self.render(
            release_type="docker", docker_project_version_scheme="upstream-revision",
            docker_project_upstream_version_format="semver-python",
            docker_quality_platforms=["linux/amd64", "linux/arm64"],
            docker_quality_arm_mode="qemu",
        )
        answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
        self.assertNotIn("docker_quality_targets", answers)
        self.assertEqual(answers["docker_version_scheme"], "upstream-revision-python")
        self.assertFalse({"docker_quality_platforms", "docker_quality_arm_mode",
                          "docker_project_version_scheme", "docker_project_upstream_version_format"} & answers.keys())
        policy = json.loads((project / ".github/release.json").read_text())
        self.assertEqual(policy["version"]["scheme"], "upstream-revision")
        self.assertEqual(policy["version"]["upstream_format"], "semver-python")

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
            docker_version_scheme="upstream-revision",
        )
        controller, policy = self.release(project)
        self.assertEqual(policy["version"]["revision_path"], "revision")
        self.assertTrue(policy["version"]["initial_revision_zero"])
        self.assertNotIn("revision_policy", policy["version"])
        self.assertNotIn("    paths:", self.workflows(project, "docker-release").read_text())
        self.assertEqual(
            controller.choose(policy, "3.4.5", None, None, lambda _: [],
                              base_revision="r9", input_version="3.5.0")[2]["release_tag"],
            "3.5.0",
        )
        plan = controller.publication(policy, "3.5.0", "r3")
        self.assertEqual(plan["images"][0]["tag"], "3.5.0-r3")
        self.assertEqual(plan["latest_image"], "extended")
        self.assertEqual(plan["release_paths"], ["version", "revision", ".github/release.json"])

    def test_standard_docker_can_adopt_legacy_upstream_revisions(self):
        default = self.render(release_type="docker")
        _, default_policy = self.release(default)
        default_workflow = self.workflows(default, "docker-release").read_text()
        self.assertEqual(default_policy["version"]["scheme"], "semver")
        self.assertNotIn("initial_revision_zero", default_policy["version"])
        self.assertIn("  workflow_dispatch:", default_workflow)
        self.assertNotIn("-m unittest", default_workflow)

        project = self.render(
            release_type="docker", docker_version_scheme="upstream-revision",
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

    def test_old_tag_prefix_is_retired_and_dockerhub_credential_is_preserved(self):
        project = self.render(
            release_type="docker",
            docker_release_tag_prefix="v",
        )
        controller, policy = self.release(project)
        plan = controller.publication(policy, "1.2.3")
        self.assertEqual(plan["release_tag"], "1.2.3")
        self.assertNotIn("docker_release_tag_prefix", (project / ".copier-answers.yml").read_text())
        self.assertEqual(plan["images"][0]["tag"], "1.2.3")
        workflow = self.workflows(project, "docker-release").read_text()
        self.assertIn("${{ secrets.DOCKERHUB_TOKEN }}", workflow)
        self.assertNotIn("secrets.DOCKER_TOKEN", workflow)
        self.assertFalse((project / "_dockerhub_auth.yml").exists())
        self.assertFalse((project / "_release_config_paths.yml").exists())
