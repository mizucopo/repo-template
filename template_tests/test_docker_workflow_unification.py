"""Regression tests for adopting common Docker jobs without changing release policy."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

import yaml

ROOT = Path(__file__).resolve().parents[1]


class DockerWorkflowUnificationTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.repo = self.work / "project"

    def copy(self, **answers):
        values = {
            "project_name": "example-image",
            "project_version": "2.3.4",
            "author_name": "Fixture",
            "author_email": "fixture@example.invalid",
            "use_docker": True,
            "release_type": "none",
            "docker_registry": "fixture",
            **answers,
        }
        data = self.work / "answers.yml"
        data.write_text(yaml.safe_dump(values))
        return subprocess.run(
            [sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks",
             "--defaults", "--vcs-ref", "HEAD", "--data-file", str(data),
             str(ROOT), str(self.repo)],
            text=True, check=False, capture_output=True, timeout=60,
        )

    def render(self, **answers):
        result = self.copy(**answers)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def yaml(self, name):
        return yaml.load(
            (self.repo / ".github/workflows" / name).read_text(),
            Loader=yaml.BaseLoader,
        )

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                       capture_output=True, text=True)

    def import_pipeline(self):
        return self.import_script("docker-image-pipeline")

    def import_script(self, name):
        spec = importlib.util.spec_from_file_location(
            name, self.repo / ".github/scripts" / f"{name}.py"
        )
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def numbered(self):
        self.render(
            release_type="docker-project",
            docker_version_scheme="upstream-revision",
        )
        (self.repo / ".github/docker-project-build.json").write_text(json.dumps({
            "verify_script": "scripts/verify-version.sh",
            "images": {
                "extended": {
                    "platform": "linux/amd64", "dockerfile": "Dockerfile",
                    "args": {"UPSTREAM_VERSION": {"version": True}},
                    "check": True, "smoke": [["/bin/sh", "-ec", "test -x /bin/sh"]],
                }
            },
            "notes": {"labels": {"extended": "Extended image"}},
        }))
        (self.repo / "Dockerfile").write_text(
            "FROM alpine:3.22\nARG UPSTREAM_VERSION\nRUN test \"$UPSTREAM_VERSION\" = 2.3.4\n"
        )
        (self.repo / "scripts").mkdir(exist_ok=True)
        (self.repo / "scripts/verify-version.sh").write_text(
            "#!/bin/sh\nset -eu\ntest \"$1\" = 2.3.4\n"
        )
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "test repository")

    def test_numbered_single_image_uses_shared_classification_and_publication(self):
        self.numbered()
        script = self.import_pipeline()
        quality = self.yaml("docker-quality-checks.yml")
        self.assertEqual(set(quality["jobs"]), {"docker-quality-checks"})
        steps = quality["jobs"]["docker-quality-checks"]["steps"]
        self.assertEqual(steps[0]["with"]["persist-credentials"], "false")
        self.assertEqual(set(self.yaml("release-classification.yml")["jobs"]), {"release-classification"})
        release = self.yaml("docker-release.yml")
        self.assertEqual(release["on"], {"push": {"branches": ["main"]}, "workflow_dispatch": ""})
        self.assertIn("prepare", release["jobs"])
        self.assertIn("promote-latest", release["jobs"])
        controller = script.release_controller()
        policy = controller.policy_at(controller.Git(self.repo), "HEAD")
        self.assertEqual(policy["publication"]["release_paths"], [
            "version", "revision", "Dockerfile", ".github/release.json",
            "scripts/verify-version.sh", ".github/docker-project-build.json",
        ])
        self.assertEqual(policy["publication"]["latest_image"], "extended")
        self.assertNotIn("tag_source_commit", policy["publication"])
        self.assertNotIn("filter_release_push", policy["publication"])

        cwd = Path.cwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.repo)
        with mock.patch.dict(os.environ, {"IMAGE_REPOSITORY": "fixture/example-image",
                             "GH_TOKEN": "do-not-pass", "DOCKERHUB_TOKEN": "do-not-pass"}):
            with mock.patch.object(script, "command", wraps=script.command) as cli:
                def intercept(*argv, **kwargs):
                    if argv[0] == "docker":
                        return ""
                    return cli._mock_wraps(*argv, **kwargs)
                cli.side_effect = intercept
                with mock.patch.object(sys, "argv", ["pipeline", "quality"]):
                    script.main()
                calls = [call.args for call in cli.call_args_list]
                self.assertIn(("bash", "--", "scripts/verify-version.sh", "2.3.4"), calls)
                check = next(x for x in calls if "--check" in x)
                self.assertNotIn("--builder", check)
                self.assertNotIn("--builder", next(x for x in calls if "--load" in x))
                self.assertIn("UPSTREAM_VERSION=2.3.4", check)
                self.assertEqual(check[check.index("--platform") + 1], "linux/amd64")
                self.assertTrue(any(x[:3] == ("docker", "run", "--rm") for x in calls))
                self.assertTrue(all(
                    "GH_TOKEN" not in c.kwargs["env"] and "DOCKERHUB_TOKEN" not in c.kwargs["env"]
                    for c in cli.call_args_list if "env" in c.kwargs
                ))
            plan = script.resolve_plan()
            build = script.read_build_spec(plan)
            publication = controller.publication_at(controller.Git(), "HEAD")
            digest = "sha256:" + "a" * 64
            with (
                mock.patch.object(controller, "GitHub"),
                mock.patch.object(controller, "record_at", return_value={"Run": "42"}),
                mock.patch.object(controller, "finalized_tag", return_value=None),
                mock.patch.object(controller, "verify_published_image", return_value=digest),
                mock.patch.object(controller, "publish_verified_images") as publish,
                mock.patch.object(script, "github_release", return_value=None),
                mock.patch.object(script, "docker_login"),
                mock.patch.object(script, "output") as output,
                mock.patch.object(script, "command") as commands,
                mock.patch.dict(os.environ, {"RELEASE_SHA": "fixture-sha", "GITHUB_RUN_ID": "42",
                                             "GITHUB_RUN_ATTEMPT": "1", "GITHUB_REF": "refs/heads/main"}),
            ):
                draft_notes = []

                def capture_notes(*argv, env=None):
                    if argv[-1] == "create":
                        draft_notes.append(Path(env["RELEASE_NOTES_PATH"]).read_text())

                commands.side_effect = capture_notes
                script.release(plan, controller, {"publication": publication}, build)
            calls = [c.args for c in commands.call_args_list]
            self.assertEqual(calls[0], (
                "docker", "tag", "repo-template-extended:pr", "fixture/example-image:rt-candidate-42-1-0",
            ))
            self.assertEqual(calls[1], ("docker", "push", "fixture/example-image:rt-candidate-42-1-0"))
            self.assertEqual(calls[2], ("python3", "-I", ".github/scripts/release.py", "create"))
            self.assertEqual(publish.call_args.args[-1], {"extended": digest})
            self.assertEqual(draft_notes, [""])
            output.assert_called_once_with("promote_latest", "true")

    def test_build_declaration_and_hook_are_exclusive_and_commit_scoped(self):
        self.numbered()
        controller = self.import_script("release")
        git = controller.Git(self.repo)
        declaration = self.repo / ".github/docker-project-build.json"
        hook = self.repo / ".github/scripts/docker-image-project.sh"
        initial = git.text("rev-parse", "HEAD")
        original = json.loads(declaration.read_text())

        def commit():
            self.git("add", ".")
            self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "commit", "-qm", "Change build inputs")
            return git.text("rev-parse", "HEAD")

        declaration.unlink()
        with self.assertRaisesRegex(controller.PreparationError, "exactly one"):
            controller.publication_at(git, commit())
        hook.write_text("#!/bin/sh\nexit 0\n")
        self.assertEqual(controller.publication_at(git, commit())["release_paths"], [
            "version", "revision", "Dockerfile", ".github/release.json",
            ".github/scripts/docker-image-project.sh",
        ])
        declaration.write_text(json.dumps(original))
        with self.assertRaisesRegex(controller.PreparationError, "exactly one"):
            controller.publication_at(git, commit())
        hook.unlink()
        entry = original["images"]["extended"]
        entry["context"] = "scripts"
        declaration.write_text(json.dumps(original))
        with self.assertRaisesRegex(controller.PreparationError, "repository root"):
            controller.publication_at(git, commit())
        entry["context"] = "."
        declaration.write_text(json.dumps(original))
        self.assertEqual(controller.publication_at(git, initial), controller.publication_at(git, commit()))
        for path in ("../Dockerfile", ".git/config", "docker/./Dockerfile", "docker/*",
                     "missing/Dockerfile"):
            with self.subTest(path=path):
                original["images"]["extended"]["dockerfile"] = path
                declaration.write_text(json.dumps(original))
                with self.assertRaises(controller.PreparationError):
                    controller.publication_at(git, commit())
        self.assertIn("scripts/verify-version.sh",
                      controller.publication_at(git, initial)["release_paths"])

    def test_numbered_single_image_draft_has_one_generated_distribution_section(self):
        self.numbered()
        controller = self.import_script("release")
        build_path = self.repo / ".github/docker-project-build.json"
        build = json.loads(build_path.read_text())
        introduction = "Restart existing workers after upgrading."
        build["notes"]["introduction"] = introduction
        build_path.write_text(json.dumps(build))

        tag = "3.9.6-python3.14-r1"
        repository = "fixture/example-image"
        plan = {"release_tag": f"v{tag}", "is_prerelease": False, "images": [
            {"name": "extended", "tag": tag, "repository": repository},
        ]}
        generated = ("## What's Changed\n\n* Update worker by @example in https://github.com/team/app/pull/7"
                     f"\n\n**Full Changelog**: https://github.com/team/app/commits/v{tag}")
        manual = "## Docker images\n\nSee the upgrade guide.\n\n## Downloads\n\n- [Guide](guide.pdf)"
        legacy = (f"## Docker images\n\n{introduction}\n\n- Extended image: `{repository}:{tag}`"
                  f"\n\nDocker Hub: https://hub.docker.com/r/{repository}")
        example = f"## Example\n\n```markdown\n{legacy}\n```"

        for draft_body, supplement in (
            (controller.DRAFT_SUPPLEMENT + introduction + "\n\n" + manual, introduction + "\n\n" + manual),
            (controller.DRAFT_SUPPLEMENT + legacy + "\n\n" + manual, introduction + "\n\n" + manual),
            (
                controller.DRAFT_SUPPLEMENT + "\n\n".join((example, legacy, manual)),
                "\n\n".join((example, introduction, manual)),
            ),
            (controller.DRAFT_SUPPLEMENT + example, example),
            ((controller.DRAFT_SUPPLEMENT + legacy).replace("\n", "\r\n"), introduction),
            (generated + "\n\n" + legacy, introduction),
            (controller.DRAFT_SUPPLEMENT + manual, manual),
        ):
            with self.subTest(draft_body=draft_body):
                release = {"id": 42, "tag_name": plan["release_tag"], "draft": True,
                           "prerelease": False, "body": draft_body}
                gh = mock.Mock(repository="team/app")
                gh.pages.side_effect = lambda _path: [dict(release)]

                def repo(path, *, method=None, payload=None):
                    if path == "/releases/generate-notes":
                        return {"body": generated}
                    if method == "PATCH":
                        release.update(payload)
                    return dict(release)

                gh.repo.side_effect = repo
                git = controller.Git(self.repo)
                with (
                    mock.patch.dict(os.environ, {"RELEASE_ID": "42", "BUILD_RUST_BINARY": ""}),
                    mock.patch.object(controller, "image_digest", return_value="sha256:test"),
                ):
                    controller.distribution(git, gh, plan)
                    expected_notes = generated + "\n\n" + supplement
                    self.assertFalse(release["draft"])
                    self.assertEqual(release["body"], controller.distribution_body(expected_notes, plan["images"]))
                    self.assertEqual(release["body"].count("## Docker Images"), 1)
                    self.assertEqual(release["body"].count(f"docker pull {repository}:{tag}\n"), 1)
                    self.assertIn(f"[Docker Hub](https://hub.docker.com/r/{repository})", release["body"])
                    before = dict(release)
                    gh.repo.reset_mock()
                    controller.distribution(git, gh, plan)
                self.assertEqual(release, before)
                self.assertFalse(any(call.kwargs for call in gh.repo.call_args_list))

    def test_existing_docker_release_gates_render_without_local_workflow(self):
        self.render(
            use_rust=True, release_type="docker",
            docker_build_context_rules=["!tests/", "tests/**", "!tests/*.rs",
                                       "!tests/fixtures/", "!tests/fixtures/**"],
        )
        release = self.yaml("docker-release.yml")
        steps = {step.get("name"): step for step in release["jobs"]["release"]["steps"]}
        native_build = steps["Smoke test candidate image"]
        self.assertIn('docker tag "$image" release-check', native_build["run"])
        self.assertNotIn("docker run", native_build["run"])
        self.assertNotIn("DOCKER_RELEASE_ADDITIONAL_SMOKES", str(release))
        self.assertNotIn("DOCKER_RELEASE_SMOKE_SCRIPT", str(release))
        checks = release["jobs"]["docker-release-checks"]
        self.assertEqual(checks["permissions"], {"contents": "read"})
        self.assertEqual(checks["needs"], "prepare")
        self.assertIn("needs.prepare.outputs.publish == 'true'", checks["if"])
        self.assertIn("docker-release-checks", release["jobs"]["release"]["needs"])
        self.assertNotIn("secrets.", str(checks))
        checkout, hook = checks["steps"]
        self.assertEqual(checkout["with"]["persist-credentials"], "false")
        self.assertEqual(checkout["with"]["ref"], "${{ needs.prepare.outputs.release_sha }}")
        self.assertIn("needs.prepare.outputs.finalized != 'true'", hook["if"])
        self.assertIn("hashFiles('tests/docker_release_checks.sh') != ''", hook["if"])
        self.assertEqual(hook["run"], "bash -- tests/docker_release_checks.sh")
        smoke = steps["Run repository Docker smoke tests"]
        self.assertIn("steps.release-state.outputs.tag_exists != 'true'", smoke["if"])
        self.assertIn("hashFiles('tests/docker_smoke.sh') != ''", smoke["if"])
        self.assertLess(list(steps).index("Smoke test candidate image"),
                        list(steps).index("Run repository Docker smoke tests"))
        self.assertLess(list(steps).index("Run repository Docker smoke tests"),
                        list(steps).index("Finalize Git tag and publish verified image"))
        self.assertNotIn("continue-on-error", hook)
        self.assertNotIn("continue-on-error", smoke)
        self.run_smoke_script(smoke["run"])
        rust = steps["Validate Rust release"]["run"]
        self.assertIn("cargo clippy --locked", rust)
        self.assertIn("cargo test --locked", rust)
        native = release["jobs"]["rust-builds"]["steps"]
        verify = next(step for step in native if step.get("name") == "Verify packaged product behavior")
        self.assertIn("hashFiles('tests/release_smoke.py')", verify["if"])
        self.assertIn("python -I tests/release_smoke.py", verify["run"])
        self.assertIn('--output "$RUST_RELEASE_DIR" --verify-existing', verify["run"])
        self.assertNotIn("GH_TOKEN", verify["env"])
        self.assertLess(
            native.index(verify),
            next(i for i,s in enumerate(native) if s.get("name") == "Retain verified Rust distribution"),
        )
        rules = (self.repo / ".dockerignore").read_text().splitlines()
        self.assertLess(rules.index("tests/**"), rules.index("!tests/*.rs"))
        self.assertGreater(rules.index("**/.git"), rules.index("!tests/fixtures/public/**"))
        tool = shutil.which("actionlint")
        self.assertIsNotNone(tool)
        subprocess.run([tool, ".github/workflows/docker-release.yml"],
                       cwd=self.repo, check=True)

    def run_smoke_script(self, command):
        script = self.repo / "tests/docker_smoke.sh"
        script.parent.mkdir(exist_ok=True)
        credential_names = (
            "GH_TOKEN", "GITHUB_TOKEN", "DOCKERHUB_TOKEN", "DOCKER_TOKEN",
            "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
        )
        script.write_text(
            'set -eu\ntest "$#" = 1 && test "$1" = release-check || exit 1\n'
            "compgen -e\nexit 42\n"
        )
        result = subprocess.run(
            ["bash", "-e", "-c", command], cwd=self.repo, capture_output=True, text=True,
            env={"PATH": os.environ["PATH"], **dict.fromkeys(credential_names, "do-not-pass")},
        )
        self.assertEqual(result.returncode, 42, result.stderr)
        exported = set(result.stdout.splitlines())
        self.assertIn("PATH", exported)
        self.assertFalse(exported.intersection(credential_names))

    def test_docker_migrates_old_release_targets_without_dropping_arm(self):
        self.render(release_type="docker", docker_quality_platforms=[],
                    docker_release_platforms=["linux/amd64", "linux/arm64"])
        answers = yaml.safe_load((self.repo / ".copier-answers.yml").read_text())
        self.assertNotIn("docker_release_platforms", answers)
        self.assertNotIn("docker_quality_targets", answers)
        self.assertIn('platforms: "linux/amd64,linux/arm64"',
                      (self.repo / ".github/workflows/docker-release.yml").read_text())

    def test_legacy_targets_cannot_override_native_pr_or_release(self):
        self.render(release_type="docker", docker_quality_targets=["amd64"],
                    docker_release_platforms=["linux/amd64"])
        pr = self.yaml("docker-quality-checks.yml")["jobs"]["docker-quality-platforms"]
        self.assertEqual([item["runner"] for item in pr["strategy"]["matrix"]["include"]],
                         ["ubuntu-latest", "ubuntu-24.04-arm"])
        build = next(s for s in self.yaml("docker-release.yml")["jobs"]["release"]["steps"]
                     if s.get("id") == "build-image")
        self.assertEqual(build["with"]["platforms"], "linux/amd64,linux/arm64")

    def test_project_smoke_receives_tested_image_and_blocks_failures(self):
        self.numbered()
        script = self.import_pipeline()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        smoke = Path("tests/docker_smoke.sh")
        smoke.parent.mkdir(exist_ok=True)
        smoke.write_text(
            'set -eu\ntest "$#" = 1\ntest "$1" = repo-template-extended:pr\n'
            'test "$DOCKER_DEFAULT_PLATFORM" = linux/amd64\n'
            'test -z "${GITHUB_TOKEN-}${GH_TOKEN-}${DOCKERHUB_TOKEN-}"\n'
            'echo ran > smoke-result\nexit 42\n'
        )
        spec = {"images": {"extended": {"platform": "linux/amd64", "dockerfile": "Dockerfile"}}}
        plan = {"images": [{"name": "extended"}]}
        with mock.patch.dict(os.environ, {"GH_TOKEN": "x", "GITHUB_TOKEN": "x", "DOCKERHUB_TOKEN": "x"}), \
                mock.patch.object(script, "docker_build") as build:
            with self.assertRaises(script.PipelineError):
                script.build_quality(plan, "2.3.4", spec)
            build.assert_called_once()
        self.assertEqual(Path("smoke-result").read_text().strip(), "ran")

    def test_legacy_context_cannot_override_the_common_rules(self):
        self.render(
            release_type="docker",
            docker_version_scheme="upstream-revision",
            docker_build_context_rules=["!private.sh", "!../hidden", "!.env"],
        )
        self.assertEqual(set(self.yaml("release-classification.yml")["jobs"]), {"release-classification"})
        self.assertEqual(self.yaml("docker-release.yml")["on"], {"push": {"branches": ["main"]}, "workflow_dispatch": ""})
        rules = (self.repo / ".dockerignore").read_text().splitlines()
        self.assertFalse({"!private.sh", "!../hidden", "!.env"}.intersection(rules))
        answers = yaml.safe_load((self.repo / ".copier-answers.yml").read_text())
        self.assertNotIn("docker_build_context_rules", answers)

    def test_unsafe_script_is_rejected(self):
        result = self.copy(release_type="docker", use_rust=True, rust_packaged_smoke_script=".git/test.py")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(os.environ.get("REPO_TEMPLATE_DOCKER_ENGINE") == "1", "Docker engine opt-in")
    def test_numbered_pipeline_real_docker_quality(self):
        self.numbered()
        # Keep the fixture's build and release names in sync and isolate its local tag.
        name = f"smoke-{uuid4().hex}"
        for filename in ("release.json", "docker-project-build.json"):
            path = self.repo / ".github" / filename
            original = path.read_text()
            self.assertIn('"extended"', original)
            path.write_text(original.replace('"extended"', json.dumps(name)))
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qam", "Use an isolated image name")
        self.addCleanup(subprocess.run, ["docker", "image", "rm", f"repo-template-{name}:pr"],
                        capture_output=True, check=False)
        subprocess.run(
            [sys.executable, ".github/scripts/docker-image-pipeline.py", "quality"],
            cwd=self.repo, env={**os.environ, "IMAGE_REPOSITORY": "fixture/example-image"},
            check=True, timeout=180,
        )
