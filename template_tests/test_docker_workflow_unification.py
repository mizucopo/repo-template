"""Regression tests for adopting common Docker jobs without changing release policy."""
import importlib.util
import io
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

    def release_controller(self):
        spec = importlib.util.spec_from_file_location(
            "release", self.repo / ".github/scripts/release.py"
        )
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def numbered(self, scheme="upstream-revision"):
        self.render(release_type="docker", docker_version_scheme=scheme)
        if scheme == "upstream-revision-python":
            (self.repo / "version").write_text("2.3.4-python3.14\n")
        (self.repo / "revision").write_text("r1\n")
        (self.repo / "Dockerfile").write_text("FROM alpine:3.22\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "test repository")

    def test_retired_pipeline_replays_as_standard_docker(self):
        for scheme, rust in (("semver", False), ("semver", True),
                             ("upstream-revision", False), ("upstream-revision-python", False)):
            with self.subTest(scheme=scheme, rust=rust):
                outputs = []
                for mode in ("docker", "docker-project"):
                    self.repo = self.work / f"{scheme}-{rust}-{mode}"
                    self.render(release_type=mode, docker_version_scheme=scheme, use_rust=rust)
                    answers = yaml.safe_load((self.repo / ".copier-answers.yml").read_text())
                    self.assertEqual(answers["release_type"], "docker")
                    self.assertEqual(answers["docker_version_scheme"], scheme)
                    outputs.append({
                        path.relative_to(self.repo).as_posix(): path.read_bytes()
                        for path in (self.repo / ".github").rglob("*") if path.is_file()
                    })
                    self.assertFalse((self.repo / "docs/docker-project-pipeline.md").exists())
                    self.assertFalse((self.repo / "docs/examples/docker-project-n8n.sh").exists())
                self.assertEqual(outputs[0].keys(), outputs[1].keys())
                for path in outputs[0]:
                    self.assertEqual(outputs[0][path], outputs[1][path], path)
                for retired in ("scripts/docker-image-pipeline.py", "scripts/docker-image-project.sh",
                                "docker-project-build.json", "workflows/docker-project-release.yml",
                                "workflows/docker-project-quality-checks.yml"):
                    self.assertNotIn(f".github/{retired}", outputs[0])
                self.assertEqual("rust" in json.loads(outputs[0][".github/release.json"])["publication"], rust)
                self.assert_standard_workflows(rust)

    def assert_standard_workflows(self, rust):
        quality = self.yaml("docker-quality-checks.yml")
        self.assertEqual(quality["permissions"], {"contents": "read"})
        self.assertNotIn("secrets.", str(quality))
        platform_job = quality["jobs"]["docker-quality-platforms"]
        self.assertEqual(platform_job["steps"][0]["with"]["persist-credentials"], "false")
        self.assertEqual(platform_job["strategy"]["matrix"]["include"], [
            {"platform": "linux/amd64", "runner": "ubuntu-latest"},
            {"platform": "linux/arm64", "runner": "ubuntu-24.04-arm"},
        ])
        self.assertEqual(quality["jobs"]["docker-quality-checks"]["needs"], "docker-quality-platforms")
        self.assertEqual(set(self.yaml("release-classification.yml")["jobs"]), {"release-classification"})
        release = self.yaml("docker-release.yml")
        self.assertEqual(release["on"], {"push": {"branches": ["main"]}, "workflow_dispatch": ""})
        self.assertEqual(release["concurrency"]["group"], "release-main")
        self.assertEqual(release["concurrency"]["cancel-in-progress"], "false")
        jobs = release["jobs"]
        self.assertIn("prepare", jobs)
        self.assertIn("promote-latest", jobs)
        self.assertEqual("rust-builds" in jobs, rust)
        self.assertIn("docker-release-checks", jobs["release"]["needs"])
        self.assertIn("needs.prepare.outputs.publish == 'true'", jobs["release"]["if"])
        steps = jobs["release"]["steps"]
        by_id = {step["id"]: step for step in steps if "id" in step}
        build = by_id["build-image"]
        self.assertEqual(build["with"]["platforms"], "linux/amd64,linux/arm64")
        self.assertEqual(build["with"]["push"], "true")
        self.assertIn("steps.staging.outputs.stage_tag", build["with"]["tags"])
        self.assertEqual(by_id["verified-image"]["env"]["BUILT_IMAGE_DIGEST"],
                         "${{ steps.build-image.outputs.digest }}")
        self.assertEqual(by_id["create-release"]["env"]["RELEASE_DRAFT"], "true")
        self.assertEqual(by_id["create-release"]["if"], "steps.release-state.outputs.release_exists != 'true'")
        qemu = next(step for step in steps if "docker/setup-qemu-action@" in step.get("uses", ""))
        buildx = next(step for step in steps if "docker/setup-buildx-action@" in step.get("uses", ""))
        self.assertLess(steps.index(qemu), steps.index(buildx))
        self.assertLess(steps.index(buildx), steps.index(build))
        # A retry with a finalized tag uses the recorded digest and never rebuilds.
        for step in (qemu, by_id["staging"], build, by_id["verified-image"]):
            self.assertEqual(step["if"], "steps.release-state.outputs.tag_exists != 'true'")
        finalize = next(step for step in steps if "release.py publish-images" in step.get("run", ""))
        self.assertEqual(finalize["env"]["VERIFIED_IMAGE_DIGEST"],
                         "${{ steps.verified-image.outputs.digest }}")
        self.assertLess(steps.index(by_id["verified-image"]), steps.index(finalize))
        self.assertLess(steps.index(finalize), steps.index(by_id["create-release"]))

    def test_candidate_digest_must_match_the_built_image_before_publication(self):
        self.numbered()
        controller = self.release_controller()
        publication = controller.publication_at(controller.Git(self.repo), "HEAD")
        self.assertEqual(publication["release_tag"], "2.3.4-r1")
        self.assertEqual(publication["latest_image"], "extended")
        self.assertEqual(set(publication["release_paths"]), {"version", "revision", "Dockerfile"})
        image, = publication["images"]
        self.assertEqual(image["tag"], "2.3.4-r1")
        self.assertEqual(image["repository"], "fixture/example-image")
        stage = {**image, "tag": "rt-candidate-12-1-0"}
        digest = "sha256:" + "a" * 64
        for responses, error in (([None, digest], None), ([None] * 6, "after 6 attempts"),
                                 (["sha256:" + "b" * 64], "Registry candidate differs")):
            with (
                self.subTest(error=error),
                mock.patch.dict(os.environ, {"GITHUB_REF": "refs/heads/main", "GITHUB_RUN_ID": "12",
                                             "GITHUB_RUN_ATTEMPT": "1", "BUILT_IMAGE_DIGEST": digest}),
                mock.patch.object(sys, "argv", ["release.py", "image-stage-verify"]),
                mock.patch.object(controller, "GitHub"),
                mock.patch.object(controller, "checkout_plan", return_value={"publication": publication}),
                mock.patch.object(controller, "image_digest", side_effect=responses) as lookup,
                mock.patch.object(controller.time, "sleep") as sleep,
                mock.patch.object(controller, "output") as output,
                mock.patch.object(sys, "stderr", new_callable=io.StringIO),
            ):
                if error:
                    with self.assertRaisesRegex(controller.PreparationError, error):
                        controller.main()
                    output.assert_not_called()
                else:
                    controller.main()
                    output.assert_any_call("digest", digest)
                self.assertEqual(lookup.call_args_list, [mock.call(stage)] * len(responses))
                self.assertEqual(sleep.call_args_list, [mock.call(5)] * (len(responses) - 1))

    def test_numbered_single_image_draft_has_one_generated_distribution_section(self):
        self.numbered("upstream-revision-python")
        controller = self.release_controller()
        git = controller.Git(self.repo)
        plan = controller.publication_at(git, "HEAD")
        tag = "2.3.4-python3.14-r1"
        self.assertEqual(plan["release_tag"], tag)
        self.assertEqual(plan["images"][0]["tag"], tag)
        repository = "fixture/example-image"
        generated = ("## What's Changed\n\n* Update worker by @example in https://github.com/team/app/pull/7"
                     f"\n\n**Full Changelog**: https://github.com/team/app/commits/{tag}")
        manual = "## Docker images\n\nSee the upgrade guide.\n\n## Downloads\n\n- [Guide](guide.pdf)"
        manual_crlf = manual.replace("\n", "\r\n")
        for draft_body, supplement in (
            (controller.DRAFT_SUPPLEMENT + manual, manual),
            (controller.DRAFT_SUPPLEMENT.replace("\n", "\r\n") + manual_crlf, manual_crlf),
            (generated + "\n\n" + manual, manual),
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
                with (
                    mock.patch.dict(os.environ, {"RELEASE_ID": "42", "BUILD_RUST_BINARY": ""}),
                    mock.patch.object(controller, "image_digest", return_value="sha256:test"),
                ):
                    controller.distribution(git, gh, plan)
                    expected_notes = generated + "\n\n" + supplement
                    self.assertFalse(release["draft"])
                    self.assertEqual(release["body"], controller.distribution_body(expected_notes, plan["images"]))
                    self.assertEqual(release["body"].count("## Docker Images"), 1)
                    self.assertEqual(release["body"].splitlines().count(f"docker pull {repository}:{tag}"), 1)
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

    def test_pr_runs_release_checks_before_build_and_smokes_each_local_image(self):
        self.render(release_type="docker", docker_version_scheme="upstream-revision")
        pr = self.yaml("docker-quality-checks.yml")["jobs"]["docker-quality-platforms"]
        steps = {step["name"]: step for step in pr["steps"]}
        checks = steps["Run repository release checks"]
        release = self.yaml("docker-release.yml")["jobs"]["docker-release-checks"]
        self.assertEqual(checks["run"], release["steps"][-1]["run"])
        self.assertEqual(checks["if"], "hashFiles('tests/docker_release_checks.sh') != ''")
        self.assertLess(list(steps).index("Run repository release checks"),
                        list(steps).index("Run Docker build checks"))
        smoke = steps["Run repository Docker smoke tests"]
        self.assertEqual(smoke["if"], "hashFiles('tests/docker_smoke.sh') != ''")
        self.assertEqual(smoke["env"]["DOCKER_DEFAULT_PLATFORM"], "${{ matrix.platform }}")
        self.assertLess(list(steps).index("Build Docker image"),
                        list(steps).index("Run repository Docker smoke tests"))
        self.assertNotIn("continue-on-error", checks)
        self.assertNotIn("continue-on-error", smoke)
        tests = self.repo / "tests"
        tests.mkdir(exist_ok=True)
        (tests / "docker_release_checks.sh").write_text('set -eu\ntest "$#" = 0\nexit 41\n')
        (tests / "docker_smoke.sh").write_text(
            'set -eu\ntest "$#" = 1\ntest "$1" = fixture:pr\n'
            'test "$DOCKER_DEFAULT_PLATFORM" = "$DOCKER_QUALITY_PLATFORM"\nexit 42\n'
        )
        for target in pr["strategy"]["matrix"]["include"]:
            with self.subTest(platform=target["platform"]):
                env = {"PATH": os.environ["PATH"], "LOCAL_IMAGE": "fixture:pr",
                       "DOCKER_QUALITY_PLATFORM": target["platform"]}
                self.run_step(checks, env, expected=41)
                self.run_step(smoke, {**env, "DOCKER_DEFAULT_PLATFORM": target["platform"]}, expected=42)

    def run_step(self, step, env, expected=0):
        result = subprocess.run(
            ["bash", "-eo", "pipefail", "-c", step["run"]], cwd=self.repo, env=env,
            text=True, capture_output=True, timeout=90,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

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
        job = self.yaml("docker-quality-checks.yml")["jobs"]["docker-quality-platforms"]
        steps = {step["name"]: step for step in job["steps"]}
        build = steps["Build Docker image"]["with"]
        self.assertEqual(build["load"], "true")
        self.assertEqual(build["push"], "false")
        self.assertEqual(build["platforms"], "${{ matrix.platform }}")
        self.assertEqual(build["tags"], "${{ env.LOCAL_IMAGE }}")
        platform = subprocess.check_output(
            ["docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}"],
            text=True, timeout=30,
        ).strip()
        self.assertIn(platform, [item["platform"] for item in job["strategy"]["matrix"]["include"]])
        image = f"repo-template-smoke:{uuid4().hex}"
        env = {
            **os.environ, "LOCAL_IMAGE": image, "DOCKER_QUALITY_PLATFORM": platform,
            "DOCKERFILE_PATH": job["env"]["DOCKERFILE_PATH"],
            "DOCKER_BUILD_CONTEXT": job["env"]["DOCKER_BUILD_CONTEXT"],
        }
        tests = self.repo / "tests"
        tests.mkdir(exist_ok=True)
        (tests / "docker_release_checks.sh").write_text(
            'set -eu\ntest "$(cat version)" = 2.3.4\ntest -f Dockerfile\n'
        )
        (tests / "docker_smoke.sh").write_text(
            'set -eu\ntest "$1" = "$LOCAL_IMAGE"\n'
            'docker run --rm --network none "$1" /bin/sh -ec "echo ok" > smoke-result\n'
        )
        self.run_step(steps["Run repository release checks"], env)
        self.run_step(steps["Run Docker build checks"], env)
        subprocess.run(
            ["docker", "buildx", "build", "--load", "--platform", platform, "--tag", image,
             "--file", build["file"], build["context"]],
            cwd=self.repo, env=env, check=True, timeout=180,
        )
        self.addCleanup(subprocess.run, ["docker", "image", "rm", image],
                        capture_output=True, check=False)
        self.run_step(steps["Run repository Docker smoke tests"],
                      {**env, "DOCKER_DEFAULT_PLATFORM": platform})
        self.assertEqual((self.repo / "smoke-result").read_text().strip(), "ok")
