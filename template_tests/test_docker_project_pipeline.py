import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest import mock

import yaml

from template_tests import test_template

ROOT = Path(__file__).resolve().parents[1]
SINGLE = {
    "release_tag": "1.2.3-r1",
    "images": [{"name": "extended", "tag": "1.2.3-r1"}],
    "latest_image": "extended",
    "release_paths": ["version", "revision", "Dockerfile"],
}
MULTI = {
    "release_tag": "3.4.5-r2",
    "images": [
        {"name": "base", "tag": "3.4.5-base-r2"},
        {"name": "process", "tag": "3.4.5-process-r2"},
    ],
    "latest_image": None,
    "release_paths": ["version", "revision", "images/base/Dockerfile",
                      "images/process/Dockerfile"],
}


class DockerProjectPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.destination = Path(cls.temporary.name) / "project"
        result = subprocess.run(
            ["copier", "copy", "--trust", "--defaults",
             "-d", "use_python=false", "-d", "use_docker=true",
             "-d", "docker_registry=mizucopo",
             "-d", "project_name=prefect-worker",
             "-d", "release_type=docker-project",
             str(ROOT), str(cls.destination)],
            check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        if result.returncode:
            raise AssertionError(result.stdout)
        spec = importlib.util.spec_from_file_location(
            "docker_image_pipeline",
            cls.destination / ".github/scripts/docker-image-pipeline.py",
        )
        if spec is None or spec.loader is None:
            raise AssertionError("Could not import generated pipeline")
        cls.pipeline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.pipeline)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_generated_workflows_and_helpers(self) -> None:
        workflows = self.destination / ".github/workflows"
        for name in ("release-classification.yml",
                     "docker-quality-checks.yml",
                     "docker-release.yml"):
            self.assertTrue((workflows / name).is_file(), name)
        for name in ("docker-project-release.yml", "docker-project-quality-checks.yml",
                     "pr-tag-check.yml"):
            self.assertFalse((workflows / name).exists(), name)
        for name in ("manage-docker-image-owner.sh", "release.py"):
            self.assertTrue((self.destination / ".github/scripts" / name).is_file())
        self.assertFalse(
            (self.destination / ".github/scripts/docker-image-project.sh").exists()
        )
        self.assertTrue((self.destination / "docs/docker-project-pipeline.md").is_file())
        self.assertTrue(
            (self.destination / "docs/examples/docker-project-n8n.sh").is_file()
        )
        release = (workflows / "docker-release.yml").read_text()
        self.assertIn("${{ secrets.DOCKERHUB_TOKEN }}", release)
        self.assertNotIn("secrets.DOCKER_TOKEN", release)
        self.assertIn("group: release-main\n", release)
        self.assertIn("queue: max\n", release)
        self.assertNotIn("  resolve:\n", release)
        self.assertIn("promote_latest: ${{ steps.publish.outputs.promote_latest }}", release)
        self.assertIn("needs.release.outputs.promote_latest == 'true'", release)
        self.assertLess(release.index("release.py release-tag-state"), release.index("Validate project images"))
        self.assertIn("if: steps.tag-state.outputs.tag_exists != 'true'", release)

    def test_update_preserves_shared_workflow_paths_under_the_base_policy(self) -> None:
        helper = test_template.TemplateTest()
        self.addCleanup(helper.doCleanups)
        template = helper.copy_template_repository()
        workflows = template / "template/.github/workflows"
        names = {"docker-quality-checks.yml", "docker-release.yml"}
        legacy = {name: name.replace("docker-", "docker-project-") for name in names}
        # Model the old template while retaining the unchanged policy checker.
        renamed = {}
        for name, old_name in legacy.items():
            source, = workflows.glob(f"*== 'docker-project'*{name}*")
            renamed[source] = source.rename(source.with_name(source.name.replace(name, old_name)))
        helper.commit_repository(template, "Separate Docker Project workflow paths")
        projects = {
            mode: helper.create_versioned_project(
                template, "use_docker=true", "use_python=false", f"release_type={mode}",
                f"docker_version_scheme={scheme}",
            )
            for mode, scheme in (("docker", "semver"), ("docker-project", "upstream-revision"))
        }
        for current, previous in renamed.items():
            previous.rename(current)
        helper.commit_repository(template, "Share Docker workflow paths")

        for mode, head in projects.items():
            with self.subTest(previous=mode):
                base = shutil.copytree(head, head.parent / "base")
                folder = head / ".github/workflows"
                original = names if mode == "docker" else set(legacy.values())
                self.assertEqual({p.name for p in folder.glob("docker*.yml")}, original)
                updated = helper.update_versioned_project(head, "release_type=docker-project")
                self.assertEqual(updated.returncode, 0, updated.stdout)
                self.assertEqual({p.name for p in folder.glob("docker*.yml")}, names)
                quality = yaml.safe_load((folder / "docker-quality-checks.yml").read_text())
                release = yaml.safe_load((folder / "docker-release.yml").read_text())
                self.assertEqual(quality["name"], "Docker Project Quality Checks")
                self.assertEqual(release["name"], "Docker Project Release")
                job = "docker-project-quality-checks" if mode == "docker" else "docker-quality-checks"
                self.assertEqual(set(quality["jobs"]), {job})
                self.assertIn("docker-image-pipeline.py quality", str(quality["jobs"][job]))
                self.assertIn("docker-image-pipeline.py release", str(release["jobs"]["release"]))

                # The checker accepts only canonical sources, even for local fixtures.
                for checkout in (base, head):
                    answers = checkout / ".copier-answers.yml"
                    answers.write_text(answers.read_text().replace(
                        str(template), "gh:mizucopo/repo-template"
                    ))
                    helper.commit_repository(checkout, "Record canonical template source")
                checked = subprocess.run(
                    [sys.executable, str(base / ".github/scripts/check-template-policy.py"),
                     "--base", str(base), "--head", str(head), "--template", str(template)],
                    text=True, capture_output=True, timeout=240,
                )
                self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_declarative_build_example_is_project_owned(self) -> None:
        guide = (self.destination / "docs/docker-project-pipeline.md").read_text()
        example = json.loads(guide.split("```json\n", 1)[1].split("```", 1)[0])
        questions = yaml.safe_load((ROOT / "copier.yml").read_text())
        self.assertNotIn("docker_project_build", questions)
        self.assertFalse((self.destination / ".github/docker-project-build.json").exists())
        self.assertEqual(set(example["images"]), {"extended"})
        self.assertEqual(example["verify_script"], "scripts/verify-image-inputs.sh")

    def test_project_pipeline_rejects_ecr(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["copier", "copy", "--trust", "--defaults",
                 "-d", "use_python=false", "-d", "use_docker=true",
                 "-d", "release_type=docker-project", "-d", "use_aws_ecr=true",
                 str(ROOT), str(Path(directory) / "project")],
                check=False, text=True, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("use_aws_ecr", result.stdout)

    def test_single_and_multi_image_plans_validate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            hook = Path(directory) / "hook.sh"
            hook.write_text("# placeholder\n")
            for source in (SINGLE, MULTI):
                with self.subTest(images=len(source["images"])):
                    with (
                        mock.patch.object(self.pipeline, "HOOK", hook),
                        mock.patch.object(self.pipeline, "repository", return_value="mizucopo/test"),
                        mock.patch.object(self.pipeline, "command", return_value=json.dumps(source)),
                    ):
                        plan = self.pipeline.validate_plan(source)
                    self.assertEqual(plan["release_tag"], source["release_tag"])
                    self.assertEqual(plan["images"], source["images"])
                    self.assertEqual(plan["latest_image"], source["latest_image"])

    def test_n8n_hook_uses_fixed_plan_for_release_notes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workdir = Path(directory)
            (workdir / "version").write_text("1.2.3\n")
            (workdir / "revision").write_text("r1\n")
            hook = self.destination / "docs/examples/docker-project-n8n.sh"
            plan_path = workdir / "plan.json"
            plan_path.write_text(json.dumps(SINGLE))
            notes = subprocess.run(
                ["bash", str(hook), "notes"], cwd=workdir,
                env={**os.environ, "IMAGE_REPOSITORY": "mizucopo/example",
                     "DOCKER_RELEASE_PLAN": str(plan_path)},
                check=False, text=True, capture_output=True,
            )
            self.assertEqual(notes.returncode, 0, notes.stderr)
            tag = SINGLE["images"][0]["tag"]
            self.assertIn(f"mizucopo/example:{tag}", notes.stdout)

    def test_invalid_plans_fail(self) -> None:
        changes = [
            {"release_tag": "latest"},
            {"release_tag": "-foo"},
            {"release_tag": "--generate-notes"},
            {"unexpected_field": "value"},
            {"images": [{"name": "base", "tag": "bad/tag"}]},
            {"images": [{"name": "base", "tag": "x"},
                        {"name": "process", "tag": "x"}]},
            {"latest_image": "missing"},
            {"latest_image": []},
            {"release_paths": ["../Dockerfile", "version"]},
            {"images": [{"name": "base", "tag": "foo..bar"}]},
            {"images": [{"name": "base", "tag": "foo."}]},
            {"images": [{"name": "base", "tag": "foo.lock"}]},
        ]
        with tempfile.TemporaryDirectory() as directory:
            hook = Path(directory) / "hook.sh"
            hook.write_text("# placeholder\n")
            for change in changes:
                with self.subTest(change=change):
                    source = {**deepcopy(MULTI), **change}
                    with (
                        mock.patch.object(self.pipeline, "HOOK", hook),
                        mock.patch.object(self.pipeline, "repository", return_value="mizucopo/test"),
                        mock.patch.object(self.pipeline, "command", return_value=json.dumps(source)),
                    ):
                        with self.assertRaises(self.pipeline.PipelineError):
                            self.pipeline.validate_plan(source)

    def test_project_hook_receives_no_publication_credentials(self) -> None:
        plan = {**deepcopy(MULTI), "image_repository": "mizucopo/prefect-worker"}
        with (
            mock.patch.dict(os.environ, {
                "GH_TOKEN": "github-secret",
                "DOCKERHUB_TOKEN": "docker-secret",
            }),
            mock.patch.object(self.pipeline, "command") as command,
        ):
            self.pipeline.hook("quality", plan)
        hook_env = command.call_args.kwargs["env"]
        self.assertNotIn("GH_TOKEN", hook_env)
        self.assertNotIn("DOCKERHUB_TOKEN", hook_env)
        self.assertIn("DOCKER_RELEASE_PLAN", hook_env)

    def test_partial_release_resumes_in_dependency_order(self) -> None:
        plan = {**deepcopy(MULTI), "image_repository": "mizucopo/prefect-worker"}
        publication = {
            "images": [
                {**image, "registry": "dockerhub", "repository": plan["image_repository"]}
                for image in plan["images"]
            ],
            "is_prerelease": False,
        }
        env = {"GITHUB_REF": "refs/heads/main", "RELEASE_SHA": "a" * 40,
               "GITHUB_RUN_ID": "12", "GITHUB_RUN_ATTEMPT": "3"}
        controller = self.pipeline.release_controller()
        digest = "sha256:" + "a" * 64
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(controller, "GitHub"),
            mock.patch.object(controller, "record_at", return_value={"Run": "12"}),
            mock.patch.object(controller, "finalized_tag", side_effect=[None, "tag-oid"]),
            mock.patch.object(controller, "verify_published_image", return_value=digest) as verify,
            mock.patch.object(controller, "publish_verified_images") as publish,
            mock.patch.object(self.pipeline, "github_release", return_value={"id": 42}),
            mock.patch.object(self.pipeline, "docker_login") as login,
            mock.patch.object(self.pipeline, "hook") as hook,
            mock.patch.object(self.pipeline, "output"),
        ):
            for _ in range(2):
                self.pipeline.release(plan, controller, {"publication": publication})
        self.assertEqual(login.call_count, 2)
        self.assertEqual([call.args[-1] for call in hook.call_args_list], [
            "mizucopo/prefect-worker:rt-candidate-12-3-0",
            "mizucopo/prefect-worker:rt-candidate-12-3-1",
        ])
        self.assertTrue(all(call.args[1]["latest_image"] is None for call in hook.call_args_list))
        self.assertEqual([call.args[0]["tag"] for call in verify.call_args_list], [
            "rt-candidate-12-3-0", "rt-candidate-12-3-1",
        ])
        self.assertEqual(publish.call_args_list[0].args[-1], {"base": digest, "process": digest})
        self.assertIsNone(publish.call_args_list[1].args[-1])

    def run_finalized_release(self, plan, prerelease, controller=None):
        controller = controller or self.pipeline.release_controller()
        with (
            mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "12"}),
            mock.patch.object(controller, "GitHub"),
            mock.patch.object(controller, "record_at", return_value={"Run": "12"}),
            mock.patch.object(controller, "finalized_tag", return_value="tag-oid"),
            mock.patch.object(controller, "publish_verified_images"),
            mock.patch.object(self.pipeline, "docker_login"),
        ):
            self.pipeline.release(plan, controller, {"publication": {"is_prerelease": prerelease}})

    def test_n8n_quality_example_runs_without_legacy_scripts_or_tests(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workdir = Path(directory)
            scripts = workdir / ".github/scripts"
            scripts.mkdir(parents=True)
            hook = scripts / "docker-image-project.sh"
            hook.write_text((self.destination / "docs/examples/docker-project-n8n.sh").read_text())
            if shellcheck_path := shutil.which("shellcheck"):
                checked = subprocess.run([shellcheck_path, str(hook)], check=False,
                                         text=True, capture_output=True)
                self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
            (workdir / "version").write_text("1.2.3\n")
            tools = workdir / "bin"
            tools.mkdir()
            shellcheck = tools / "shellcheck"
            shellcheck.write_text('#!/bin/bash\nset -eu\nfor script in "$@"; do test -f "$script"; done\n')
            docker = tools / "docker"
            docker.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$DOCKER_COMMANDS"\n')
            for tool in (shellcheck, docker):
                tool.chmod(0o755)
            log = workdir / "docker-commands"
            result = subprocess.run(
                ["bash", str(hook), "quality"], cwd=workdir,
                env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}",
                     "DOCKER_COMMANDS": str(log)},
                check=False, text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = log.read_text().splitlines()
            self.assertEqual(len(commands), 3)
            self.assertTrue(commands[0].startswith("buildx build --check "))
            self.assertTrue(commands[1].startswith("build --build-arg N8N_VERSION=1.2.3 "))
            self.assertTrue(commands[2].startswith("run --rm --entrypoint sh "))

    def test_release_titles_use_exact_tags_when_creating_or_resuming(self) -> None:
        commit = "a" * 40
        for tag, prerelease in [("1.2.3", False), ("v1.2.3", False),
                                ("1.2.3-r1", False), ("1.2.3-rc.1", True),
                                ("1.2.3+build-x", False), ("1.2.3-rc.1+build-x", True)]:
            with self.subTest(tag=tag):
                plan = {
                    **deepcopy(SINGLE),
                    "release_tag": tag,
                    "release_title": "Legacy custom title",
                    "images": [{"name": "extended", "tag": tag.replace("+", "_")}],
                    "image_repository": "mizucopo/example",
                }
                with (
                    mock.patch.dict(os.environ, {
                        "GITHUB_REF": "refs/heads/main",
                        "GITHUB_EVENT_NAME": "workflow_dispatch",
                        "RELEASE_SHA": commit,
                        "GIT_USER_NAME": "release",
                        "GIT_USER_EMAIL": "release@example.com",
                    }),

                    mock.patch.object(self.pipeline, "github_release",
                                      return_value=None),

                    mock.patch.object(self.pipeline, "command") as command,
                    mock.patch.object(self.pipeline, "hook", return_value="notes"),
                    mock.patch.object(self.pipeline, "output") as output,
                ):
                    self.run_finalized_release(plan, prerelease)
                releases = [call.args for call in command.call_args_list
                            if call.args == ("python3", "-I", ".github/scripts/release.py", "create")]
                self.assertEqual(len(releases), 1)
                self.assertEqual(releases[0], ("python3", "-I", ".github/scripts/release.py", "create"))
                creation = next(call for call in command.call_args_list if call.args == releases[0])
                self.assertIn("RELEASE_NOTES_PATH", creation.kwargs["env"])
                output.assert_called_with("promote_latest", str(not prerelease).lower())
                with mock.patch.object(self.pipeline, "repository", return_value="mizucopo/example"):
                    self.pipeline.validate_plan({key: plan[key] for key in SINGLE})

    def test_complete_release_is_not_rebuilt(self) -> None:
        plan = {**deepcopy(SINGLE), "image_repository": "mizucopo/n8n-extended"}
        with (
            mock.patch.dict(os.environ, {
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "RELEASE_SHA": "a" * 40,
            }),

            mock.patch.object(self.pipeline, "github_release", return_value={"id": 42, "draft": False}),

            mock.patch.object(self.pipeline, "command") as command,
            mock.patch.object(self.pipeline, "hook") as hook,
            mock.patch.object(self.pipeline, "output") as output,
        ):
            self.run_finalized_release(plan, False)
            output.assert_called_with("promote_latest", "true")
            self.run_finalized_release(plan, True)
        hook.assert_not_called()
        self.assertFalse(any(call.args[:2] == ("git", "tag")
                             for call in command.call_args_list))
        self.assertFalse(any(call.args[:2] == ("gh", "release")
                             for call in command.call_args_list))
        output.assert_called_with("promote_latest", "false")

    def test_generated_pipeline_keeps_draft_until_distribution_completes(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "pipeline_release", self.destination / ".github/scripts/release.py"
        )
        controller = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(controller)
        for source in (SINGLE, MULTI):
            for prerelease in (False, True):
                for failure in ("missing-image", "registry-error", "body-patch"):
                    with self.subTest(images=len(source["images"]), prerelease=prerelease, failure=failure):
                        plan = {**deepcopy(source), "image_repository": "mizucopo/example"}
                        publication = {
                            "release_tag": plan["release_tag"], "is_prerelease": prerelease,
                            "images": [{**image, "repository": plan["image_repository"]}
                                       for image in plan["images"]],
                        }
                        release = {}
                        visible = False
                        failing = True
                        creations = 0
                        gh = mock.Mock()
                        gh.pages.side_effect = lambda path: [dict(release)] if visible and path == "/releases" else []

                        def repo(path, **kwargs):
                            nonlocal creations
                            if "/git/ref/tags/" in path:
                                return {"object": {"sha": "a" * 40}}
                            if path == "/releases/generate-notes":
                                return {"body": "**Full Changelog**: https://github.com/team/app/commits/" + plan["release_tag"]}
                            if path == "/releases" and kwargs.get("method") == "POST":
                                creations += 1
                                release.update(id=42, **kwargs["payload"])
                            if kwargs.get("method") == "PATCH":
                                if failing and failure == "body-patch":
                                    raise controller.PreparationError("Body PATCH failed")
                                release.update(kwargs["payload"])
                            return dict(release)

                        def command(*args, **kwargs):
                            if args == ("python3", "-I", ".github/scripts/release.py", "create"):
                                with mock.patch.dict(os.environ, kwargs["env"]):
                                    controller.output("release_id", controller.create_release(gh, publication))

                        def digest(image):
                            if failing and failure == "registry-error":
                                raise controller.PreparationError("Registry lookup failed")
                            if failing and failure == "missing-image":
                                return None
                            return "sha256:test"

                        gh.repo.side_effect = repo
                        output_path = self.destination / "pipeline-output.txt"
                        output_path.unlink(missing_ok=True)
                        with (
                            mock.patch.dict(os.environ, {
                                "GITHUB_REF": "refs/heads/main", "RELEASE_SHA": "a" * 40,
                                "GITHUB_OUTPUT": str(output_path), "RELEASE_DRAFT": "false",
                                "RELEASE_ID": "", "BUILD_RUST_BINARY": "",
                            }),

                            mock.patch.object(self.pipeline, "github_read",
                                              side_effect=lambda _path: dict(release) if release else None),
                            mock.patch.object(self.pipeline, "docker_login"),
                            mock.patch.object(self.pipeline, "command", side_effect=command),
                            mock.patch.object(self.pipeline, "hook", return_value="Project notes") as project_hook,
                            mock.patch.object(controller, "image_digest", side_effect=digest),
                        ):
                            self.run_finalized_release(plan, prerelease, controller)
                            values = dict(line.split("=", 1) for line in output_path.read_text().splitlines())
                            self.assertEqual(values["release_id"], "42")
                            self.assertTrue(release["draft"])
                            self.assertEqual(release["body"], controller.DRAFT_SUPPLEMENT + "Project notes")
                            self.assertEqual(release["prerelease"], prerelease)
                            with mock.patch.dict(os.environ, {"RELEASE_ID": values["release_id"]}):
                                with self.assertRaises(controller.PreparationError):
                                    controller.distribution(controller.Git(self.destination), gh, publication)
                            self.assertTrue(release["draft"])
                            self.assertEqual(release["body"], controller.DRAFT_SUPPLEMENT + "Project notes")
                            self.assertEqual(release["make_latest"], "false")
                            # The tag endpoint can see the draft before the listing does.
                            failing = False
                            output_path.unlink()
                            self.run_finalized_release(plan, prerelease, controller)
                            resumed = dict(line.split("=", 1) for line in output_path.read_text().splitlines())
                            self.assertEqual(resumed["release_id"], values["release_id"])
                            self.assertEqual(creations, 1)
                            with mock.patch.dict(os.environ, {"RELEASE_ID": resumed["release_id"]}):
                                controller.distribution(controller.Git(self.destination), gh, publication)
                                visible = True
                                before = dict(release)
                                gh.repo.reset_mock()
                                self.run_finalized_release(plan, prerelease, controller)
                                controller.distribution(controller.Git(self.destination), gh, publication)
                            self.assertEqual(release, before)
                            self.assertFalse(any(c.kwargs.get("method") for c in gh.repo.call_args_list))
                        self.assertFalse(release["draft"])
                        self.assertEqual(creations, 1)
                        self.assertEqual(release["prerelease"], prerelease)
                        self.assertEqual(release["make_latest"], "false")
                        self.assertIn("docker pull", release["body"])
                        self.assertTrue(release["body"].startswith("## What's Changed"))
                        self.assertEqual(release["body"].count("Project notes"), 1)
                        project_hook.assert_called_once_with("notes", plan, capture=True)
                        self.assertEqual(values["promote_latest"], str(not prerelease and source["latest_image"] is not None).lower())

    def test_shared_verification_retries_only_after_publish(self) -> None:
        controller = self.pipeline.release_controller()
        plan = {**deepcopy(SINGLE), "image_repository": "mizucopo/example"}
        image = {**plan["images"][0], "repository": plan["image_repository"], "registry": "dockerhub"}
        staged = {**image, "tag": "rt-candidate-12-1-0"}
        digest = "sha256:" + "a" * 64
        for responses in ([None, None, digest], [None] * 6):
            with (
                self.subTest(responses=responses),
                mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "12", "GITHUB_RUN_ATTEMPT": "1"}),
                mock.patch.object(controller, "image_digest", side_effect=responses) as lookup,
                mock.patch.object(controller.time, "sleep") as sleep,
                mock.patch.object(self.pipeline, "docker_login"),
                mock.patch.object(self.pipeline, "hook") as hook,
            ):
                if digest in responses:
                    result = self.pipeline.stage_images(plan, controller, {"images": [image]})
                    self.assertEqual(result, {"extended": digest})
                else:
                    with self.assertRaisesRegex(controller.PreparationError, "after 6 attempts"):
                        self.pipeline.stage_images(plan, controller, {"images": [image]})
            self.assertEqual(lookup.call_args_list, [mock.call(staged)] * len(responses))
            self.assertEqual(sleep.call_args_list, [mock.call(5)] * (len(responses) - 1))
            self.assertEqual(hook.call_args.args[-1], "mizucopo/example:rt-candidate-12-1-0")

    def test_missing_image_and_invalid_digest_fail_closed(self) -> None:
        controller = self.pipeline.release_controller()
        self.assert_invalid_registry_digest(controller, controller.image_digest)
        self.assert_invalid_registry_digest(controller, controller.verify_published_image)

    def assert_invalid_registry_digest(self, controller, verify):
        image = {**SINGLE["images"][0], "repository": "mizucopo/example"}
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(controller, "registry_json", side_effect=[{}, {"token": "token"}]),
            mock.patch.object(controller, "registry_head_digest", return_value="invalid"),
            mock.patch.object(controller.time, "sleep") as sleep,
        ):
            with self.assertRaisesRegex(controller.PreparationError, "no verifiable digest"):
                verify(image)
            sleep.assert_not_called()

    def test_quality_gate_runs_project_hook(self) -> None:
        hook = self.destination / ".github/scripts/docker-image-project.sh"
        marker = self.destination / "quality-ran"
        hook.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "case \"$1\" in\n"
            "  quality) test -f \"$DOCKER_RELEASE_PLAN\" && touch \"$QUALITY_MARKER\" ;;\n"
            "  *) exit 2 ;;\n"
            "esac\n"
        )
        subprocess.run(["git", "init", "-q", str(self.destination)], check=True)
        subprocess.run(["git", "-C", str(self.destination), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.destination), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "fixture"], check=True)
        result = subprocess.run(
            ["python3", ".github/scripts/docker-image-pipeline.py", "quality"],
            cwd=self.destination,
            env={**os.environ, "IMAGE_REPOSITORY": "mizucopo/prefect-worker",
                 "QUALITY_MARKER": str(marker)},
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.is_file())


if __name__ == "__main__":
    unittest.main()
