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
            "use_version_management": True,
            "docker_registry": "fixture",
            "docker_image_name": "example-image",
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
        spec = importlib.util.spec_from_file_location(
            "pipeline", self.repo / ".github/scripts/docker-image-pipeline.py"
        )
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def numbered(self):
        self.render(
            use_gh_actions_docker_project_pipeline=True,
            docker_project_version_scheme="upstream-revision",
            docker_project_release_layout="single",
            docker_project_release_paths=["Dockerfile", "scripts/verify-version.sh"],
            docker_release_classification_job="check",
            docker_project_build={
                "verify_script": "scripts/verify-version.sh",
                "images": {
                    "extended": {
                        "platform": "linux/amd64", "dockerfile": "Dockerfile",
                        "args": {"UPSTREAM_VERSION": {"version": True}},
                        "check": True, "smoke": [["/bin/sh", "-ec", "test -x /bin/sh"]],
                    }
                },
                "notes": {"labels": {"extended": "Extended image"}},
            },
        )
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

    def test_numbered_single_image_keeps_existing_jobs_and_auto_publication(self):
        self.numbered()
        script = self.import_pipeline()
        quality = self.yaml("docker-project-quality-checks.yml")
        self.assertEqual(set(quality["jobs"]), {"docker-quality-checks"})
        steps = quality["jobs"]["docker-quality-checks"]["steps"]
        self.assertEqual(steps[0]["with"]["persist-credentials"], "false")
        self.assertEqual(set(self.yaml("release-classification.yml")["jobs"]), {"check"})
        release = self.yaml("docker-project-release.yml")
        self.assertEqual(release["on"], {"push": {"branches": ["main"]}, "workflow_dispatch": ""})
        self.assertIn("prepare", release["jobs"])
        self.assertIn("promote-latest", release["jobs"])
        policy = json.loads((self.repo / ".github/release.json").read_text())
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
                self.assertIn("UPSTREAM_VERSION=2.3.4", check)
                self.assertEqual(check[check.index("--platform") + 1], "linux/amd64")
                self.assertTrue(any(x[:3] == ("docker", "run", "--rm") for x in calls))
                self.assertTrue(all(
                    "GH_TOKEN" not in c.kwargs["env"] and "DOCKERHUB_TOKEN" not in c.kwargs["env"]
                    for c in cli.call_args_list if "env" in c.kwargs
                ))
            plan = script.resolve_plan()
            build = script.read_build_spec(plan)
            with mock.patch.object(script, "local_tag_commit", return_value="fixture-sha"), \
                    mock.patch.object(script, "github_release_exists", return_value=False), \
                    mock.patch.object(script, "image_exists", side_effect=[False, True]), \
                    mock.patch.object(script, "docker_login"), \
                    mock.patch.object(script, "output") as output, \
                    mock.patch.object(script, "command") as commands, \
                    mock.patch.dict(os.environ, {"RELEASE_SHA": "fixture-sha",
                                                 "GITHUB_REF": "refs/heads/main"}):
                script.release(plan, is_prerelease=False, spec=build, version="2.3.4")
            calls = [c.args for c in commands.call_args_list]
            self.assertEqual(calls[0][-2:], ("record", "2.3.4"))
            self.assertEqual(calls[2], ("docker", "push", "fixture/example-image:2.3.4"))
            self.assertEqual(calls[3], ("python3", "-I", ".github/scripts/release.py", "create"))
            output.assert_called_once_with("promote_latest", "true")

    def test_existing_docker_release_gates_render_without_local_workflow(self):
        self.render(
            use_rust=True, use_gh_actions_docker_release=True,
            use_gh_actions_docker_quality=True, docker_release_smoke_offline=True,
            docker_smoke_command="example-image --version",
            docker_release_additional_smokes=[["example-image", "--help"],
                                            ["example-image", '$unsafe "value"']],
            docker_release_smoke_script="tests/docker-smoke.sh",
            docker_release_rust_locked_quality=True,
            rust_release_verify_existing_script="tests/release_smoke.py",
            docker_build_context_rules=["!tests/", "tests/**", "!tests/*.rs",
                                       "!tests/fixtures/", "!tests/fixtures/**"],
        )
        release = self.yaml("docker-release.yml")
        steps = {step.get("name"): step for step in release["jobs"]["release"]["steps"]}
        native_build = steps["Build and validate native image"]
        self.assertIn("docker run --rm --network none release-check example-image --version",
                      native_build["run"])
        self.assertIn("bash \"./$DOCKER_RELEASE_SMOKE_SCRIPT\" release-check", native_build["run"])
        self.assertEqual(json.loads(native_build["env"]["DOCKER_RELEASE_ADDITIONAL_SMOKES"])[1][1],
                         '$unsafe "value"')
        rust = steps["Validate Rust release"]["run"]
        self.assertIn("cargo clippy --locked", rust)
        self.assertIn("cargo test --locked", rust)
        native = release["jobs"]["rust-builds"]["steps"]
        verify = next(step for step in native if step.get("name") == "Verify packaged product behavior")
        self.assertEqual(verify["env"]["RUST_RELEASE_VERIFY_SCRIPT"], "tests/release_smoke.py")
        self.assertIn('--output "$RUST_RELEASE_DIR" --verify-existing', verify["run"])
        self.assertNotIn("GH_TOKEN", verify["env"])
        self.assertLess(
            native.index(verify),
            next(i for i,s in enumerate(native) if s.get("name") == "Retain verified Rust distribution"),
        )
        rules = (self.repo / ".dockerignore").read_text().splitlines()
        self.assertLess(rules.index("tests/**"), rules.index("!tests/*.rs"))
        self.assertGreater(rules.index("**/.git"), rules.index("!tests/fixtures/**"))
        tool = shutil.which("actionlint")
        self.assertIsNotNone(tool)
        subprocess.run([tool, ".github/workflows/docker-release.yml"],
                       cwd=self.repo, check=True)

    def test_context_for_copy_only_includes_declared_paths_and_no_classification(self):
        self.render(
            use_gh_actions_docker_release=True, use_gh_actions_docker_quality=True,
            docker_project_version_scheme="upstream-revision", docker_skip_classify=True,
            docker_release_push_only=True, docker_release_unittest=True,
            docker_build_context_rules=["!docker/", "docker/**", "!docker/ffmpeg.sh"],
        )
        self.assertFalse((self.repo / ".github/workflows/release-classification.yml").exists())
        self.assertEqual(self.yaml("docker-release.yml")["on"], {"push": {"branches": ["main"]}})
        rules = (self.repo / ".dockerignore").read_text().splitlines()
        self.assertIn("!docker/ffmpeg.sh", rules)
        self.assertNotIn("!docker/**", rules)

    def test_python_context_matches_narrow_source_copy(self):
        self.render(
            use_python=True, use_gh_actions_docker_quality=True,
            docker_build_context_rules=["!Dockerfile.dev", "!README.md",
                                       "src/**", "!src/*.py"],
        )
        rules = (self.repo / ".dockerignore").read_text().splitlines()
        for name in ("!Dockerfile.dev", "!README.md", "!.python-version",
                     "!pyproject.toml", "!uv.lock", "!src/*.py"):
            self.assertIn(name, rules)
        self.assertGreater(rules.index("src/**"), rules.index("!src/**"))
        self.assertGreater(rules.index("**/.env.*"), rules.index("!src/*.py"))

    def test_unsafe_script_or_context_is_rejected(self):
        for answers in (
            {"docker_release_smoke_script": "../build.sh"},
            {"rust_release_verify_existing_script": ".git/test.py"},
            {"docker_build_context_rules": ["!../hidden"]},
            {"docker_release_additional_smokes": [["", "bad"]]},
        ):
            with self.subTest(answers=answers):
                result = self.copy(use_gh_actions_docker_release=True, use_rust=True, **answers)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(os.environ.get("REPO_TEMPLATE_DOCKER_ENGINE") == "1", "Docker engine opt-in")
    def test_numbered_pipeline_real_docker_quality(self):
        self.numbered()
        subprocess.run(
            [sys.executable, ".github/scripts/docker-image-pipeline.py", "quality"],
            cwd=self.repo, env={**os.environ, "IMAGE_REPOSITORY": "fixture/example-image"},
            check=True, timeout=180,
        )
