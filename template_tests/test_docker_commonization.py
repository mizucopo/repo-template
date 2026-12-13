"""Offline Copier fixtures for shared Docker quality and publication."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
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

    def test_publication_checks_both_platforms_at_the_verified_digest(self):
        project = self.render(release_type="docker", docker_registry="example", project_name="sample")
        release = yaml.load(self.workflows(project, "docker-release").read_text(), Loader=yaml.BaseLoader)
        steps = release["jobs"]["release"]["steps"]
        verify = next(s for s in steps if s.get("name") == "Verify candidate platforms")
        publish = next(s for s in steps if s.get("name", "").startswith("Finalize Git tag"))
        self.assertLess(steps.index(verify), steps.index(publish))
        self.assertEqual(verify["if"], "steps.release-state.outputs.tag_exists != 'true'")
        self.assertIn("steps.verified-image.outputs.digest", verify["env"]["DIGEST"])
        self.assertEqual(verify["shell"], "bash")
        docker = project / "docker"
        docker.write_text(
            '#!/bin/sh\n'
            'test "$*" = "buildx imagetools inspect --raw example/sample@$DIGEST" || exit 1\n'
            'printf "%s" "$INDEX"\n'
        )
        docker.chmod(0o755)
        for platforms, ok in [
            (["arm64", "amd64", "unknown"], True),
            (["amd64"], False), (["arm64"], False), (["amd64", "amd64"], False),
            ([], False), (None, False),
        ]:
            with self.subTest(platforms=platforms):
                index = {} if platforms is None else {"manifests": [
                    {"platform": {"os": "unknown" if arch == "unknown" else "linux",
                                  "architecture": arch}} for arch in platforms
                ]}
                env = {**os.environ, "PATH": f"{project}:{os.environ['PATH']}",
                       **verify["env"], "DIGEST": "sha256:" + "a" * 64, "INDEX": json.dumps(index)}
                result = subprocess.run(["bash", "-eo", "pipefail", "-c", verify["run"]],
                                        env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)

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

    def test_legacy_pipeline_upgrade_requires_transferring_project_inputs(self):
        import test_template

        helper = test_template.TemplateTest()
        self.addCleanup(helper.doCleanups)
        template = helper.copy_template_repository()
        answers = template / "template/{{ _copier_conf.answers_file }}.jinja"
        current = answers.read_text()
        answers.write_text(current.replace("{{ answers|", "{{ _copier_answers|"))
        legacy = template / "template/.github/scripts/docker-image-pipeline.py.jinja"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("# retired project pipeline\n")
        helper.commit_repository(template, "Previous Docker pipeline")
        project = helper.create_versioned_project(
            template, "use_python=false", "use_docker=true", "release_type=docker-project",
            "docker_version_scheme=upstream-revision-python",
        )
        saved = project / ".copier-answers.yml"
        self.assertEqual(yaml.safe_load(saved.read_text())["release_type"], "docker-project")
        (project / "Dockerfile").write_text("FROM scratch\n")
        (project / "version").write_text("3.9.6-python3.14\n")
        (project / "revision").write_text("r7\n")
        helper.commit_repository(project, "Preserve upstream version and revision")
        base = project.parent / "base"
        shutil.copytree(project, base, ignore=shutil.ignore_patterns(".git"))
        legacy.unlink()
        answers.write_text(current)
        helper.commit_repository(template, "Unify Docker releases")

        for path in (".github/docker-project-build.json", ".github/scripts/docker-image-project.sh"):
            with self.subTest(path=path):
                binding = project / path
                binding.write_text("{}\n")
                helper.commit_repository(project, "Retain a project input")
                blocked = helper.update_versioned_project(project)
                self.assertNotEqual(blocked.returncode, 0, blocked.stdout)
                self.assertIn("tests/docker_smoke.sh", blocked.stdout)
                binding.unlink()
                helper.commit_repository(project, "Transfer project inputs")

        result = helper.update_versioned_project(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(yaml.safe_load(saved.read_text())["release_type"], "docker")
        self.assertFalse((project / ".github/scripts/docker-image-pipeline.py").exists())
        self.assertEqual((project / "version").read_text(), "3.9.6-python3.14\n")
        self.assertEqual((project / "revision").read_text(), "r7\n")
        self.assertFalse(list(project.rglob("*.rej")))
        # The policy only accepts canonical sources. The local template is
        # needed for Copier itself, so normalize the test snapshots afterwards.
        for checkout in (base, project):
            file = checkout / ".copier-answers.yml"
            data = yaml.safe_load(file.read_text())
            data["_src_path"] = "https://github.com/mizucopo/repo-template.git"
            file.write_text(yaml.safe_dump(data))
            helper.commit_repository(checkout, "Record canonical template source")
        subprocess.run([
            sys.executable, "-I", str(base / ".github/scripts/check-template-policy.py"),
            "--base", str(base), "--head", str(project), "--template", str(template),
        ], check=True)

    def test_policy_can_replay_retired_project_answers_in_empty_directory(self):
        project = self.render(
            release_type="docker-project", docker_project_version_scheme="upstream-revision",
            docker_project_build={"images": {"extended": {"dockerfile": "Dockerfile"}}},
            docker_project_release_paths=["version", "revision", "Dockerfile"],
        )
        answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
        self.assertEqual(answers["release_type"], "docker")
        self.assertEqual(answers["docker_version_scheme"], "upstream-revision")
        self.assertNotIn("docker_project_build", answers)
        self.assertNotIn("docker_project_release_paths", answers)
        self.assertIn("linux/amd64,linux/arm64", self.workflows(project, "docker-release").read_text())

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
        self.assertEqual(plan["release_paths"], ["version", "Dockerfile", "revision"])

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
