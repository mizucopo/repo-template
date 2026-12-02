import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from contextlib import contextmanager
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "owner/worker"
VERSION = "3.9.5-python3.14"
REF = f"{REPOSITORY}:{VERSION}"
SPEC = {
    "version_forbidden_prefix": "worker-",
    "shellcheck": True,
    "images": {
        "base": {
            "dockerfile": "images/base/Dockerfile",
            "check": True,
            "args": {"UPSTREAM_TAG": {"version": True}},
            "dockerfile_contains": ["ARG UPSTREAM_TAG"],
            "smoke": [["test", "-x", "/usr/bin/psql"]],
        },
        "process": {
            "dockerfile": "images/process/Dockerfile",
            "args": {"BASE_IMAGE": {"image": "base"}},
            "smoke": [["docker", "--version"]],
        },
    },
    "notes": {"heading": "Worker Images", "labels": {"base": "Base Worker Image"}},
}
ANSWERS = {
    "use_docker": True,
    "docker_registry": "owner",
    "docker_image_name": "worker",
    "use_gh_actions_docker_project_pipeline": True,
    "docker_project_version_scheme": "upstream-revision",
    "docker_project_release_layout": "base-process",
    "docker_project_authored_revision": True,
    "docker_project_filter_release_push": True,
    "docker_project_release_paths": [
        "images/base/Dockerfile",
        "images/process/Dockerfile",
    ],
    "docker_project_build": SPEC,
}


@contextmanager
def in_directory(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def capture(*args, cwd):
    return subprocess.run(
        args, cwd=cwd, check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout.strip()


class DeclarativeSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        parent = Path(cls.temp.name)
        args = parent / "answers.json"
        args.write_text(json.dumps(ANSWERS))
        cls.render = parent / "generated"
        result = subprocess.run(
            ["copier", "copy", "--trust", "--skip-tasks", "--defaults", "--data-file",
             str(args), str(ROOT), str(cls.render)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        if result.returncode:
            raise AssertionError(result.stdout)
        module = importlib.util.spec_from_file_location(
            "source_pipeline", cls.render / ".github/scripts/docker-image-pipeline.py"
        )
        cls.pipeline = importlib.util.module_from_spec(module)
        module.loader.exec_module(cls.pipeline)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        shutil.copytree(self.render, self.root)
        self.version = self.root / "version"
        self.version.write_text(VERSION + "\n")
        self.revision = self.root / "revision"
        self.revision.write_text("r1\n")
        for name, Dockerfile in (
            ("base", "ARG UPSTREAM_TAG\nFROM ubuntu:${UPSTREAM_TAG}\n"),
            ("process", "ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\n"),
        ):
            directory = self.root / "images" / name
            directory.mkdir(parents=True)
            (directory / "Dockerfile").write_text(Dockerfile)
        capture("git", "init", "-b", "main", cwd=self.root)
        self.commit("rendered project")
        self.sha = capture("git", "rev-parse", "HEAD", cwd=self.root)
        self.enterContext(in_directory(self.root))
        self.enterContext(mock.patch.dict(os.environ, {
            "IMAGE_REPOSITORY": REPOSITORY,
            "GITHUB_REF": "refs/heads/main",
            "RELEASE_SHA": self.sha,
            "GH_TOKEN": "fixture-token",
            "DOCKERHUB_TOKEN": "fixture-registry-token",
            "GITHUB_API_URL": "https://example.invalid",
            "GITHUB_REPOSITORY": "owner/project",
        }))

    def commit(self, message):
        capture("git", "add", "-A", cwd=self.root)
        capture(
            "git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-m", message, cwd=self.root,
        )
        return capture("git", "rev-parse", "HEAD", cwd=self.root)

    def current_plan(self):
        git, tree, policy = self.pipeline.source_policy()
        version, publication = self.pipeline.source_publication(
            self.pipeline.release_controller(), git, tree, policy,
        )
        return version, self.pipeline.source_plan(publication)

    def test_generated_shared_workflows(self):
        workflows = self.render / ".github/workflows"
        quality = workflows / "docker-project-quality-checks.yml"
        release = workflows / "docker-project-release.yml"
        self.assertIn("  check:", quality.read_text())
        self.assertIn("  docker-quality-checks:", quality.read_text())
        self.assertIn(" check-tags\n", quality.read_text())
        self.assertNotIn("DOCKERHUB_TOKEN", quality.read_text())
        self.assertIn(" release-source\n", release.read_text())
        self.assertIn("workflow_dispatch:", release.read_text())
        self.assertIn('".github/docker-project-build.json"', release.read_text())
        self.assertNotIn("Number latest main", release.read_text())
        self.assertNotIn("promote-latest", release.read_text())
        self.assertFalse((self.render / "_docker_project_source_release.yml").exists())
        self.assertFalse((self.render / ".github/scripts/docker-image-project.sh").exists())
        self.assertFalse((workflows / "check-worker-image-release.yml").exists())
        self.assertFalse((workflows / "release-worker-images.yml").exists())
        if shutil.which("actionlint"):
            capture("actionlint", str(quality), str(release), cwd=self.render)

    def test_legacy_revision_and_tag_length(self):
        for revision, suffix in ((None, ""), ("", ""), ("r0", "-r0"), ("r1", "-r1"), ("r01", "-r01")):
            with self.subTest(revision=revision):
                if revision is None:
                    self.revision.unlink()
                else:
                    self.revision.write_text(revision + "\n")
                self.commit(f"revision {revision}")
                version, plan = self.current_plan()
                self.assertEqual(version, VERSION)
                self.assertEqual(plan["release_tag"], VERSION + suffix)
                self.assertEqual(
                    [image["tag"] for image in plan["images"]],
                    [f"{VERSION}-base{suffix}", f"{VERSION}-process{suffix}"],
                )
        self.version.write_text("a" * 120 + "\n")
        self.revision.write_text("\n")
        self.commit("exact 128-character process tag")
        self.assertEqual(len(self.current_plan()[1]["images"][1]["tag"]), 128)
        self.version.write_text("a" * 121 + "\n")
        self.commit("process tag off by one")
        with self.assertRaises(self.pipeline.PipelineError):
            self.current_plan()

    def test_quality_entry_point(self):
        tools = self.root / "tools"
        tools.mkdir()
        log = self.root / "commands"
        program = (
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "with open(os.environ['COMMAND_LOG'], 'a') as log:\n"
            "    log.write(json.dumps([Path(sys.argv[0]).name, *sys.argv[1:]])+'\\n')\n"
            "assert not (os.getenv('GH_TOKEN') or os.getenv('DOCKERHUB_TOKEN'))\n"
        )
        for executable in ("docker", "shellcheck"):
            path = tools / executable
            path.write_text(program)
            path.chmod(0o755)
        with mock.patch.dict(os.environ, {
            "COMMAND_LOG": str(log),
            "PATH": str(tools) + os.pathsep + os.environ["PATH"],
        }):
            capture(sys.executable, ".github/scripts/docker-image-pipeline.py", "quality", cwd=self.root)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertIn("--check", calls[1])
        self.assertEqual(calls[1][3:5], ["--builder", "default"])
        self.assertIn(f"UPSTREAM_TAG={VERSION}", calls[2])
        self.assertEqual(calls[3][-3:], ["repo-template-base:pr", "-x", "/usr/bin/psql"])
        self.assertIn("BASE_IMAGE=repo-template-base:pr", calls[4])
        self.assertEqual(calls[5][-2:], ["repo-template-process:pr", "--version"])

    @unittest.skipUnless(
        os.environ.get("REPO_TEMPLATE_DOCKER_ENGINE") == "1",
        "Real Docker engine smoke is opt-in",
    )
    def test_quality_entry_point_on_real_docker(self):
        spec = deepcopy(SPEC)
        spec["shellcheck"] = False
        spec["images"]["base"]["smoke"] = [["test", "-f", "/base-ready"]]
        spec["images"]["process"]["smoke"] = [["test", "-f", "/process-ready"]]
        spec["images"]["process"]["check"] = True
        (self.root / ".github/docker-project-build.json").write_text(json.dumps(spec))
        (self.root / "images/base/Dockerfile").write_text(
            "ARG UPSTREAM_TAG=1.37.0\nFROM busybox:${UPSTREAM_TAG}\nRUN touch /base-ready\n"
        )
        (self.root / "images/process/Dockerfile").write_text(
            "ARG BASE_IMAGE=busybox:1.37.0\nFROM ${BASE_IMAGE}\n"
            "RUN test -f /base-ready && touch /process-ready\n"
        )
        self.version.write_text("1.37.0\n")
        self.commit("runnable two-image quality fixture")
        capture(
            sys.executable, ".github/scripts/docker-image-pipeline.py", "quality",
            cwd=self.root,
        )

    def test_adoption_and_product_inputs(self):
        git, _, policy = self.pipeline.source_policy()
        paths = policy["publication"]["release_paths"]
        declaration = self.root / ".github/docker-project-build.json"
        data = declaration.read_text()
        declaration.unlink()
        before = self.commit("legacy source without declaration")
        declaration.write_text(data)
        adopt = self.commit("replace implementation")
        self.assertFalse(self.pipeline.release_inputs_changed(git, paths, before, adopt, from_pr=True))
        self.assertFalse(self.pipeline.release_inputs_changed(git, paths, before, adopt, from_pr=False))
        with declaration.open("a") as stream:
            stream.write(" ")
        altered = self.commit("change build declaration")
        self.assertTrue(self.pipeline.release_inputs_changed(git, paths, adopt, altered, from_pr=False))
        self.revision.write_text("r2\n")
        revision = self.commit("new project release")
        self.assertTrue(self.pipeline.release_inputs_changed(git, paths, altered, revision, from_pr=True))

    def test_duplicate_checker_does_not_write(self):
        self.revision.write_text("r2\n")
        head = self.commit("publish on merge")
        for status, image, fails in ((404, False, False), (200, False, True), (404, True, True)):
            with (
                self.subTest(status=status, image=image),
                mock.patch.dict(os.environ, {"PR_BASE_SHA": self.sha, "PR_HEAD_SHA": head}),
                mock.patch.object(self.pipeline, "github_read", return_value={} if status == 200 else None) as api,
                mock.patch.object(self.pipeline, "image_exists", return_value=image) as registry,
            ):
                if fails:
                    with self.assertRaisesRegex(self.pipeline.PipelineError, "already exists"):
                        self.pipeline.check_tags()
                else:
                    self.pipeline.check_tags()
                self.assertTrue(api.call_args.args[0].endswith(f"/git/ref/tags/{VERSION}-r2"))
                self.assertEqual(bool(registry.call_count), status != 200)

    def publish(self, *, tag_commit=None, exists=False, existing_tags=()):
        version, plan = self.current_plan()
        spec = self.pipeline.read_build_spec(plan)
        calls = []
        text = None
        controller = self.pipeline.release_controller()
        gh = mock.Mock()
        gh.pages.return_value = []
        gh.repo.return_value = {
            "body": f"**Full Changelog**: https://github.com/owner/project/commits/{plan['release_tag']}",
        }

        def record(*args, **kwargs):
            nonlocal text
            calls.append(args)
            if args[:3] == ("gh", "release", "create"):
                text = Path(args[-1]).read_text()

        with (
            mock.patch.object(self.pipeline, "command", side_effect=record),
            mock.patch.object(self.pipeline, "local_tag_commit", return_value=tag_commit),
            mock.patch.object(self.pipeline, "source_release_exists", return_value=exists),
            mock.patch.object(self.pipeline, "image_exists", side_effect=lambda p, tag, verify=False: verify or tag in existing_tags),
            mock.patch.object(self.pipeline, "docker_login"),
            mock.patch.object(self.pipeline, "release_controller", return_value=controller),
            mock.patch.object(controller, "GitHub", return_value=gh),
        ):
            self.pipeline.source_release(plan, version, spec, self.sha)
        return calls, text

    def test_publication_and_partial_resume(self):
        base, process = f"{REF}-base-r1", f"{REF}-process-r1"
        tag = f"{VERSION}-r1"
        calls, notes = self.publish()
        pushes = [args for args in calls if args[:2] == ("docker", "push")]
        self.assertEqual(pushes, [("docker", "push", base), ("docker", "push", process)])
        self.assertLess(calls.index(pushes[-1]), calls.index(("git", "push", "origin", f"refs/tags/{tag}")))
        self.assertTrue(any(f"BASE_IMAGE={base}" in args for args in calls))
        self.assertFalse(any(arg.startswith("refs/heads/main") for args in calls for arg in args))
        self.assertTrue(notes.startswith("## What's Changed"))
        self.assertIn("**Full Changelog**", notes)
        self.assertIn(f"Base Worker Image: `{base}`", notes)
        self.assertIn("--latest=false", calls[-1])
        calls, _ = self.publish(existing_tags=(f"{VERSION}-base-r1",))
        self.assertEqual([args for args in calls if args[:2] == ("docker", "push")], [pushes[-1]])
        self.assertEqual(calls[0][-2:], ("verify", f"{VERSION}-base-r1"))

    def test_tagged_release_recovery_and_refusal(self):
        tags = (f"{VERSION}-base-r1", f"{VERSION}-process-r1")
        calls, _ = self.publish(tag_commit=self.sha, existing_tags=tags)
        self.assertFalse(any(args[0] in {"docker", "git"} for args in calls))
        self.assertEqual(calls[-1][:3], ("gh", "release", "create"))
        self.assertEqual(self.publish(tag_commit=self.sha, exists=True, existing_tags=tags), ([], None))
        with self.assertRaisesRegex(self.pipeline.PipelineError, "different commit"):
            self.publish(tag_commit="b" * 40, existing_tags=tags)
        with self.assertRaisesRegex(self.pipeline.PipelineError, "missing"):
            self.publish(tag_commit=self.sha, existing_tags=tags[0:1])

    def test_existing_github_release_must_be_regular_and_public(self):
        tag = f"{VERSION}-r1"
        regular = {"id": 41, "tag_name": tag, "draft": False, "prerelease": False}
        with mock.patch.object(self.pipeline, "github_read", return_value=regular):
            self.assertTrue(self.pipeline.source_release_exists(tag))
        draft = {**regular, "draft": True}
        with (
            mock.patch.object(self.pipeline, "github_read", return_value=draft),
            self.assertRaisesRegex(self.pipeline.PipelineError, "Unexpected existing"),
        ):
            self.pipeline.source_release_exists(tag)

    def test_source_release_lookup_uses_the_shared_read_retry(self):
        tag = f"{VERSION}-r1"
        release = {"id": 41, "tag_name": tag, "draft": False, "prerelease": False}
        controller = self.pipeline.release_controller()
        unavailable = controller.error.HTTPError("", 503, "", {}, None)
        response = io.BytesIO(json.dumps(release).encode())
        response.status = 200
        with (
            mock.patch.dict(os.environ, {"GH_TOKEN": "test-token"}),
            mock.patch.object(self.pipeline, "release_controller", return_value=controller),
            mock.patch.object(controller.time, "sleep") as wait,
            mock.patch.object(
                controller, "github_open",
                side_effect=[unavailable, response],
            ) as transport,
        ):
            self.assertTrue(self.pipeline.source_release_exists(tag))
        self.assertEqual(transport.call_count, 2)
        self.assertTrue(all(call.args[0].method == "GET" for call in transport.call_args_list))
        wait.assert_called_once_with(1)

    def test_invalid_forward_dependency_does_not_reach_docker(self):
        _, plan = self.current_plan()
        file = self.root / ".github/docker-project-build.json"
        data = json.loads(file.read_text())
        data["images"]["base"]["args"]["UPSTREAM_TAG"] = {"image": "process"}
        file.write_text(json.dumps(data))
        with self.assertRaisesRegex(self.pipeline.PipelineError, "Invalid build argument"):
            self.pipeline.read_build_spec(plan)
