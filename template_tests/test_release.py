import atexit
import base64
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

import test_template
import yaml

ROOT = Path(__file__).resolve().parents[1]
RENDERED = tempfile.TemporaryDirectory()
atexit.register(RENDERED.cleanup)
subprocess.run(
    [
        "copier",
        "copy",
        "--trust",
        "--defaults",
        "-d",
        "release_type=standard",
        str(ROOT),
        str(Path(RENDERED.name) / "project"),
    ],
    check=True,
    capture_output=True,
)
SOURCE = Path(RENDERED.name) / "project/.github/scripts/release.py"
spec = importlib.util.spec_from_file_location("numbering", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

POLICY = {
    "version": {
        "scheme": "semver",
        "sources": [{"path": "version", "format": "text"}],
        "locks": [],
    },
    "publication": {
        "release_tag": "{version}",
        "github_release": True,
        "images": [],
        "latest_image": None,
        "release_paths": ["version"],
    },
}


def command(root, *args):
    result = subprocess.run(
        ["git", "--git-dir", str(root), *args]
        if root.name.endswith(".git")
        else ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def number_release(controller, git, gh, run_id, control_commit=None):
    """Simulate successful validation in legacy numbering and publication tests."""
    candidate = controller.prepare(git, gh, run_id, control_commit)
    if candidate["publish"] == "true":
        sha = candidate["release_sha"]
        images = controller.publication_at(git, sha)["images"]
        verified = {"images": {image["name"]: "sha256:" + "a" * 64 for image in images}} if images else {}
        controller.finalize(git, gh, sha, run_id, verification=verified)
    return candidate


class GitHubReadTest(unittest.TestCase):
    def setUp(self):
        self.api = m.GitHub("owner/project")
        self.enterContext(mock.patch.dict(os.environ, {"GH_TOKEN": "secret-test-token"}))
        self.transport = self.enterContext(mock.patch.object(m, "github_open"))
        self.sleep = self.enterContext(mock.patch.object(m.time, "sleep"))
        self.log = self.enterContext(redirect_stderr(io.StringIO()))

    def response(self, body, *, status=200, headers=None):
        response = io.BytesIO(body)
        response.status = status
        response.headers = headers or {}
        return response

    def test_rest_recovers_after_gateway_and_read_timeout(self):
        timeout = mock.MagicMock()
        timeout.__enter__.return_value.status = 200
        timeout.__enter__.return_value.read.side_effect = TimeoutError("secret-test-token")
        self.transport.side_effect = [
            HTTPError("", 503, "secret-test-token", {}, None),
            timeout,
            self.response(b'{"id":41}'),
        ]
        self.assertEqual(self.api.repo("/releases/41"), {"id": 41})
        self.assertEqual(self.transport.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [mock.call(1), mock.call(2)])
        self.assertTrue(all(c.kwargs == {"timeout": 30} for c in self.transport.call_args_list))
        self.assertNotIn("secret-test-token", self.log.getvalue())

    def test_missing_and_permanent_errors_do_not_retry(self):
        for status, missing, expected in (
            (404, True, None),
            (404, False, "HTTP 404"),
            (401, True, "HTTP 401"),
            (403, True, "HTTP 403"),
        ):
            with self.subTest(status=status, missing=missing):
                self.transport.reset_mock(side_effect=True)
                self.transport.side_effect = HTTPError("", status, "", {}, None)
                if expected:
                    with self.assertRaisesRegex(m.PreparationError, expected):
                        self.api.repo("/releases/41", missing=missing)
                else:
                    self.assertIsNone(self.api.repo("/releases/41", missing=missing))
                self.transport.assert_called_once()
        for payload in (b"", b"malformed", b"null", b"true"):
            with self.subTest(payload=payload):
                self.transport.reset_mock(side_effect=True)
                self.transport.return_value = self.response(payload)
                with self.assertRaisesRegex(m.PreparationError, "Invalid GitHub"):
                    self.api.repo("/releases/41", missing=True)
                self.transport.assert_called_once()
        self.sleep.assert_not_called()

    @unittest.skipUnless(hasattr(m.signal, "setitimer"), "requires a POSIX timer")
    def test_attempt_deadline_bounds_a_slow_body_read(self):
        stream = mock.MagicMock()
        stream.__enter__.return_value.status = 200
        stream.__enter__.return_value.read.side_effect = lambda: threading.Event().wait(0.5)
        self.transport.return_value = stream
        with (
            mock.patch.object(m, "GITHUB_REQUEST_TIMEOUT", 0.01),
            self.assertRaisesRegex(m.PreparationError, "retry budget exhausted"),
        ):
            self.api.repo("/releases/41")
        self.assertEqual(stream.__enter__.return_value.read.call_count, 3)
        self.assertEqual(self.log.getvalue().count("communication timeout"), 3)

    def test_pagination_budget_includes_failures_on_separate_pages(self):
        def transport(req, *, timeout):
            if self.transport.call_count % 2:
                raise HTTPError(req.full_url, 503, "", {}, None)
            return self.response(b"[{}]", headers={"Link": '<next>; rel="next"'})

        self.transport.side_effect = transport
        with self.assertRaisesRegex(m.PreparationError, "retry budget exhausted"):
            self.api.pages("/releases")
        self.assertEqual(self.transport.call_count, 23)
        self.assertTrue(self.transport.call_args.args[0].full_url.endswith("page=12"))

    def test_pagination_shares_elapsed_time_budget_after_first_failure(self):
        elapsed = 0.0
        responses = iter([(503, 30), (200, 10), (504, 25), (200, 10), (504, 20)])

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        def transport(req, *, timeout):
            status, duration = next(responses)
            advance(min(duration, timeout))
            if status != 200:
                raise HTTPError(req.full_url, status, "", {}, None)
            return self.response(b"[{}]", headers={"Link": '<next>; rel="next"'})

        self.sleep.side_effect = advance
        self.transport.side_effect = transport
        with (
            mock.patch.object(m.time, "monotonic", side_effect=lambda: elapsed),
            self.assertRaisesRegex(m.PreparationError, "retry budget exhausted"),
        ):
            self.api.pages("/releases")
        self.assertEqual(self.transport.call_count, 5)
        self.assertEqual(elapsed, 93)

    def test_pagination_stops_at_a_full_final_page_without_next_link(self):
        input_rows = [{"id": number} for number in range(100)]
        self.transport.return_value = self.response(json.dumps(input_rows).encode())
        self.assertEqual(self.api.pages("/releases"), input_rows)
        self.transport.assert_called_once()

    def test_partial_http_response_cannot_be_used_as_an_empty_list(self):
        self.transport.return_value = self.response(b"[]", status=206)
        with self.assertRaisesRegex(m.PreparationError, "HTTP 206"):
            self.api.pages("/issues?state=open")
        self.transport.assert_called_once()
        self.sleep.assert_not_called()

    def test_redirect_retains_credentials_only_for_same_https_origin(self):
        source = m.request.Request(
            "https://api.example.test/repos/old/project",
            headers={"Authorization": "Bearer secret-test-token"},
        )
        redirect = m.GitHubRedirect()
        target = redirect.redirect_request(
            source, None, 301, "", {}, "https://api.example.test:443/repositories/42"
        )
        self.assertEqual(target.get_header("Authorization"), "Bearer secret-test-token")
        for url in (
            "http://api.example.test/repositories/42",
            "https://other.example.test/repositories/42",
            "https://api.example.test:444/repositories/42",
        ):
            with (
                self.subTest(url=url),
                self.assertRaisesRegex(m.PreparationError, "changed the HTTPS origin"),
            ):
                redirect.redirect_request(source, None, 301, "", {}, url)


class FakeGitHub(m.GitHub):
    def __init__(self, remote):
        super().__init__("owner/project")
        self.remote = remote
        self.prs = {}
        self.associations = {}
        self.graphql_connections = {}
        self.timelines = {}
        self.releases = []

    def repo(self, path="", **kwargs):
        if not path:
            return {"default_branch": "main"}
        if path.startswith("/pulls/"):
            return next(
                p
                for p in self.prs.values()
                if p["number"] == int(path.rsplit("/", 1)[1])
            )
        if path.startswith("/git/ref/tags/"):
            tag = path.rsplit("/", 1)[1]
            result = subprocess.run(
                [
                    "git",
                    "--git-dir",
                    str(self.remote),
                    "rev-parse",
                    "--verify",
                    f"refs/tags/{tag}",
                ],
                capture_output=True,
            )
            return (
                None
                if result.returncode
                else {"object": {"sha": result.stdout.decode().strip()}}
            )
        raise AssertionError(path)

    def pulls_at(self, sha):
        if sha in self.associations:
            return self.associations[sha]
        pr = self.prs.get(sha)
        return [pr] if pr else []

    def api(self, path, method="GET", payload=None, **kwargs):
        assert path == "/graphql" and method == "POST"
        repository = {}
        for alias, sha in payload["variables"].items():
            if not alias.startswith("c") or alias.endswith("After"):
                continue
            nodes = [
                {"number": pr["number"], "merged": bool(pr.get("merged_at")),
                 "baseRefName": pr["base"]["ref"]}
                for pr in self.pulls_at(sha)
            ]
            connection = {
                "nodes": nodes,
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }
            if sha in self.graphql_connections:
                connection = json.loads(json.dumps(self.graphql_connections[sha]))
            repository[alias] = {"associatedPullRequests": connection}
        return {"data": {"repository": repository}}

    def pages(self, path):
        if path == "/releases":
            return self.releases
        if path.startswith("/commits/"):
            sha = path.split("/")[2]
            return self.pulls_at(sha)
        if path.startswith("/issues/") and path.endswith("/timeline"):
            return self.timelines.get(int(path.split("/")[2]), [])
        raise AssertionError(path)


class NumberingRepository(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "project"
        self.remote = Path(self.temp.name) / "origin.git"
        self.root.mkdir()
        self.init_repositories()
        (self.root / ".github").mkdir()
        self.git = m.Git(self.root)
        self.gh = FakeGitHub(self.remote)
        self.env = mock.patch.dict(
            os.environ,
            {
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.invalid",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def init_repositories(self):
        command(self.root, "init", "-b", "main")
        command(self.root, "config", "user.name", "Test")
        command(self.root, "config", "user.email", "test@example.invalid")
        subprocess.run(
            ["git", "init", "--bare", str(self.remote)], check=True, capture_output=True
        )
        for repository in (self.root, self.remote):
            # Detached writers can outlive subprocess.run and race temp cleanup.
            command(repository, "config", "gc.autoDetach", "false")
            command(repository, "config", "maintenance.autoDetach", "false")
        command(self.root, "remote", "add", "origin", str(self.remote))

    def commit(self, message):
        command(self.root, "add", ".")
        command(self.root, "commit", "--allow-empty", "-m", message)
        command(self.root, "push", "origin", "HEAD:main")
        return command(self.root, "rev-parse", "HEAD")

    def merge_pr(self, number, level="patch", filename=None):
        base = command(self.root, "rev-parse", "HEAD")
        (self.root / (filename or f"change-{number}")).write_text(str(number))
        sha = self.commit(f"change (#{number})")
        self.gh.prs[sha] = {
            "number": number,
            "merged_at": "now",
            "base": {"ref": "main", "sha": base},
            "labels": [{"name": f"release:{level}"}],
            "body": f"Release {level}: intended project change",
        }
        self.gh.timelines[number] = [{"event": "merged", "commit_id": sha}]
        return sha

    def sync(self):
        command(self.root, "fetch", "origin", "main", "--tags")
        command(self.root, "reset", "--hard", "FETCH_HEAD")


    def install_rendered_numbering(self, version, *answers):
        helper = test_template.TemplateTest()
        self.addCleanup(helper.doCleanups)
        result, project = helper.copy_template("use_python=false", *answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((project / m.POLICY).read_text())
        for source in policy["version"]["sources"]:
            path = source["path"]
            destination = self.root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(
                m.write_field((project / path).read_bytes(), source, version)
            )
        (self.root / m.POLICY).write_bytes((project / m.POLICY).read_bytes())
        spec = importlib.util.spec_from_file_location(
            "rendered_numbering", project / ".github/scripts/release.py"
        )
        release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(release)
        return release


class UpstreamDockerNumberingTest(NumberingRepository):
    def test_historical_manual_numbering_still_informs_single_image_publication(self):
        version = "3.9.6-python3.14"
        answers = (
            "use_docker=true",
            "release_type=docker",
            "docker_version_scheme=upstream-revision",
        )
        release = self.install_rendered_numbering(version, *answers)
        policy_file = self.root / m.POLICY
        policy = json.loads(policy_file.read_text())
        policy["version"]["revision_policy"] = "authored"
        publication = policy["publication"]
        image = publication["images"][0]
        publication.update(
            github_release_prerelease=False,
            latest_image=None,
            images=[
                {**image, "name": name, "tag": "{version}-" + name + "{revision_suffix}",
                 "aliases": []}
                for name in ("base", "process")
            ],
        )
        policy_file.write_text(json.dumps(policy))
        (self.root / "revision").write_text("r1\n")
        source = self.commit("manually selected release inputs")
        tag = version + "-r1"
        numbered = self.commit(
            f"chore(release): {tag}\n\nRepo-Template-Release: 1\n"
            f"Release-Source: {source}\nRelease-Run: 1\n"
            f"Release-Tag: {tag}\nRelease-Version: {version}\nRelease-PRs:"
        )
        command(self.remote, "tag", tag, numbered)

        with self.assertRaisesRegex(release.PreparationError, "Legacy Docker publication"):
            number_release(release, self.git, self.gh, "2")
        plan = release.publication_at(self.git, numbered)
        self.assertFalse(plan["is_prerelease"])
        self.assertEqual(
            [image["tag"] for image in plan["images"]],
            [version + "-base-r1", version + "-process-r1"],
        )
        self.assertEqual(number_release(release, self.git, self.gh, "1")["release_sha"], numbered)

        self.install_rendered_numbering(
            version, *answers[:-1], "docker_version_scheme=upstream-revision-python"
        )
        self.merge_pr(2)
        with mock.patch.object(release, "image_digest", return_value=None):
            result = number_release(release, self.git, self.gh, "2")
        self.assertEqual(result["release_tag"], version + "-r2")
        self.assertEqual(command(self.remote, "rev-parse", tag), numbered)

    def test_python_variant_migrates_to_immutable_numbered_stable_images(self):
        version = "3.9.6-python3.14"
        answers = (
            "use_docker=true",
            "release_type=docker",
            "docker_version_scheme=upstream-revision",
        )
        (self.root / "version").write_text(version + "\n")
        legacy = self.commit("source of the existing image pair")
        command(self.remote, "tag", version, legacy)
        self.gh.releases.append({"tag_name": version, "draft": False})

        release = self.install_rendered_numbering(
            version, *answers[:-1], "docker_version_scheme=upstream-revision-python",
        )

        with mock.patch.object(release, "image_digest", return_value=None):
            self.merge_pr(1)
            first = number_release(release, self.git, self.gh, "1")
            self.assertEqual(first["release_tag"], version + "-r1")
            self.assertEqual(command(self.remote, "rev-parse", f"{version}^{{commit}}"), legacy)

            self.sync()
            self.merge_pr(2)
            second = number_release(release, self.git, self.gh, "2")
            self.assertEqual(second["release_tag"], version + "-r2")

            self.sync()
            updated = "3.9.7-python3.14"
            (self.root / "version").write_text(updated + "\n")
            self.merge_pr(3)
            third = number_release(release, self.git, self.gh, "3")
            self.assertEqual(third["release_tag"], updated)
            self.assertEqual(command(self.remote, "show", "main:revision"), "r0")
            self.assertEqual(number_release(release, self.git, self.gh, "1"), first)

        for result in (first, second, third):
            plan = release.publication_at(self.git, result["release_sha"])
            self.assertFalse(plan["is_prerelease"])
            self.assertEqual(plan["latest_image"], "extended")
            self.assertEqual([image["tag"] for image in plan["images"]], [result["release_tag"]])
            self.assertEqual(
                command(self.remote, "rev-parse", f"{result['release_tag']}^{{commit}}"),
                result["release_sha"],
            )
            self.gh.releases.append({"tag_name": result["release_tag"], "draft": False})

        self.assertFalse(release.latest(self.git, self.gh, first["release_sha"]))
        self.assertTrue(release.latest(self.git, self.gh, third["release_sha"]))
        self.gh.releases[-1]["draft"] = True
        self.assertTrue(release.latest(self.git, self.gh, second["release_sha"]))


class TauriNumberingTest(NumberingRepository):
    def test_tauri_can_add_version_source_before_first_release(self):
        self.install_rendered_numbering(
            "2.1.0", "use_tauri=true", "release_type=tauri",
        )
        self.commit("Initial Tauri profile")
        tauri = self.install_rendered_numbering(
            "2.1.0", "use_tauri=true", "release_type=tauri", "use_rust=true",
        )
        self.merge_pr(1, "major")
        result = number_release(tauri, tauri.Git(self.root), self.gh, "101")
        self.assertEqual(result["version"], "3.0.0")

    def test_tauri_main_numbering_continues_from_legacy_tag_and_preserves_reruns(self):
        tauri = self.install_rendered_numbering(
            "0.1.0", "use_tauri=true", "use_rust=true", "release_type=tauri",
        )
        git = tauri.Git(self.root)
        path = self.root / tauri.POLICY
        current = path.read_text()
        old = json.loads(current)
        old["publication"]["tauri_tag_numbering"] = True
        path.write_text(json.dumps(old))
        self.commit("Legacy Tauri project")
        source = self.merge_pr(1)
        with self.assertRaisesRegex(tauri.PreparationError, "tauri_tag_numbering"):
            tauri.prepare(git, self.gh, "100")

        # The old numbering commit only exists on the candidate ref and its tag.
        # Its source on main stayed at the original version.
        old_sha = git.commit(
            tauri.update_versions(git, source, old, "3.0.6", None),
            source,
            "chore(release): 3.0.6\n\nRepo-Template-Release: 1\n"
            f"Release-Source: {source}\nRelease-Run: 101\nRelease-Tag: 3.0.6\n"
            "Release-Version: 3.0.6\nRelease-PRs: 1\nRelease-Base: -\n",
        )
        git.command("push", "origin", f"{old_sha}:{tauri.candidate_ref('101')}")
        receipt = {
            "repository": "owner/project", "head": source, "run": "101",
            "platforms": ["macos-arm64"], "version": "3.0.6", "prerelease": False,
        }
        tag = tauri.finalize(
            git, self.gh, old_sha, "101",
            tag_trailers=lambda *_: f"\n{tauri.TAURI_RECEIPT}: {json.dumps(receipt)}\n",
        )
        self.assertEqual(git.fetch_main(), source)
        self.assertEqual(tauri.read_version(git, source, old), "0.1.0")

        path.write_text(current)
        migration = self.merge_pr(2)
        self.gh.prs[migration]["labels"] = []
        self.assertEqual(tauri.prepare(git, self.gh, "102"), {"publish": "false"})
        for number, expected in ((3, "3.0.7"), (4, "3.0.8")):
            self.merge_pr(number)
            run = str(100 + number)
            result = number_release(tauri, git, self.gh, run)
            self.assertEqual(result["release_tag"], expected)
            self.assertEqual(git.fetch_main(), result["release_sha"])
            self.assertEqual(tauri.read_version(git, result["release_sha"], json.loads(current)), expected)
            self.assertEqual(number_release(tauri, git, self.gh, run), result)
            self.sync()

        # The monitor and the original run still recognize the old tag and targets.
        annotation, = tauri.tauri_tag_annotations(git)
        legacy = tauri.tauri_tag_receipt(git, annotation)
        self.assertEqual(legacy["platforms"], ["macos-arm64"])
        self.assertEqual(legacy["oid"], tag)
        self.assertEqual(number_release(tauri, git, self.gh, "101")["release_sha"], old_sha)
        self.assertEqual(git.fetch_main(), result["release_sha"])

    def test_tauri_finalize_records_original_monitor_data_in_the_remote_tag(self):
        tauri = self.install_rendered_numbering(
            "2.1.1", "use_tauri=true", "release_type=tauri",
        )
        self.commit("Initial Tauri profile")
        source = self.merge_pr(144, "major")
        git = tauri.Git(self.root)
        event = self.root.parent / "event.json"
        event.write_text(json.dumps({"repository": {"full_name": "owner/original-name"}}))
        env = {
            "GITHUB_REF": "refs/heads/main", "GITHUB_RUN_ID": "144",
            "GITHUB_SHA": source, "GITHUB_EVENT_PATH": str(event),
        }
        candidate = tauri.prepare(git, self.gh, "144", source)
        self.assertEqual(command(self.remote, "tag"), "")
        tauri.checkout_numbered(git, candidate["release_sha"], "144")
        with (
            mock.patch.dict(os.environ, {**env, "RELEASE_SHA": candidate["release_sha"]}),
            mock.patch.object(sys, "argv", ["release.py", "finalize", "--root", str(self.root)]),
            mock.patch.object(tauri, "GitHub", return_value=self.gh),
        ):
            tauri.main()
        git.fetch_main()

        annotation, = tauri.tauri_tag_annotations(git)
        receipt = tauri.tauri_tag_receipt(git, annotation)
        self.assertEqual(receipt["tag"], "3.0.0")
        self.assertEqual(receipt["run"], "144")
        self.assertEqual(receipt["head"], source)
        self.assertEqual(receipt["repository"], "owner/original-name")
        self.assertCountEqual(
            receipt["platforms"], ["linux-x86_64", "windows-x64", "windows-arm64", "macos-arm64"]
        )
        self.assertEqual(receipt["oid"], command(self.remote, "rev-parse", "3.0.0"))
        self.assertEqual(receipt["commit"], command(self.remote, "rev-parse", "3.0.0^{}"))
        self.assertEqual(receipt["source"], source)
        self.assertEqual(command(self.remote, "rev-parse", "main"), candidate["release_sha"])
        self.assertEqual(receipt["commit"], candidate["release_sha"])
        # A later run without a new merge must not write a tag or receipt.
        self.assertEqual(number_release(tauri, git, self.gh, "145"), {"publish": "false"})
        self.assertEqual(tauri.tauri_tag_annotations(git), [annotation])


class PythonReleaseTest(NumberingRepository):
    def install_python_release(self):
        helper = test_template.TemplateTest()
        self.addCleanup(helper.doCleanups)
        result, project = helper.copy_template(
            "use_python=true", "release_type=standard", "project_version=1.2.3"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        for path in ("pyproject.toml", m.POLICY, ".github/scripts/release.py"):
            destination = self.root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes((project / path).read_bytes())
        metadata = tomllib.loads((self.root / "pyproject.toml").read_text())["project"]
        (self.root / "uv.lock").write_text(
            'version = 1\nrevision = 3\n'
            f'requires-python = "{metadata["requires-python"]}"\n\n'
            '[[package]]\nname = "test-project"\n'
            f'version = "{metadata["version"]}"\nsource = {{ editable = "." }}\n'
        )
        spec = importlib.util.spec_from_file_location(
            "python_numbering", self.root / ".github/scripts/release.py"
        )
        release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(release)
        return release

    def reject_main_pushes(self):
        # Squash merges in the fixture update the ref on the receiving side.
        # The controller's real push can only create tags.
        hook = self.remote / "hooks/pre-receive"
        hook.write_text(
            "#!/bin/sh\n"
            "while read -r old new ref; do\n"
            "  if [ \"$ref\" = refs/heads/main ]; then\n"
            "    echo 'main requires a pull request' >&2\n"
            "    exit 1\n"
            "  fi\n"
            "done\n"
        )
        hook.chmod(0o755)
        # A local transport inherits the sender's -c core.hooksPath setting.
        command(
            self.root, "config", "remote.origin.receivepack",
            "env -u GIT_CONFIG_PARAMETERS git-receive-pack",
        )
        command(self.remote, "config", "core.hooksPath", str(hook.parent))

    def commit(self, message):
        command(self.root, "add", ".")
        command(self.root, "commit", "--allow-empty", "-m", message)
        commit = command(self.root, "rev-parse", "HEAD")
        command(self.root, "push", "origin", "HEAD:refs/heads/squash-fixture")
        command(self.remote, "update-ref", "refs/heads/main", commit)
        return commit

    def assert_ref_version(self, ref, expected):
        metadata = tomllib.loads(command(self.remote, "show", f"{ref}:pyproject.toml"))
        lock = tomllib.loads(command(self.remote, "show", f"{ref}:uv.lock"))
        self.assertEqual(metadata["project"]["version"], expected)
        self.assertEqual(lock["package"][0]["version"], expected)

    def test_protected_main_numbers_validates_and_resumes_python_releases(self):
        self.enterContext(mock.patch.dict(os.environ, GITHUB_REF_PROTECTED="true"))
        release = self.install_python_release()
        self.commit("Enable automatic Python numbering")
        self.reject_main_pushes()
        notes_bases = []
        release_targets = []
        original_repo = self.gh.repo

        def release_api(path="", **kwargs):
            if path == "/releases/generate-notes":
                notes_bases.append(kwargs["payload"].get("previous_tag_name"))
                return {"body": "## What's Changed\n\n* Fixture change"}
            if path == "/releases" and kwargs["method"] == "POST":
                payload = kwargs["payload"]
                release_targets.append(payload["target_commitish"])
                response = {
                    **payload, "target_commitish": "main",
                    "id": len(self.gh.releases) + 1, "published_at": "2026-12-04T00:00:00Z",
                }
                self.gh.releases.append(response)
                return response
            return original_repo(path, **kwargs)

        results = []
        with mock.patch.object(self.gh, "repo", side_effect=release_api):
            for number, level, expected in ((1, "patch", "1.2.4"), (2, "minor", "1.3.0")):
                source = self.merge_pr(number, level)
                prepared = number_release(release, release.Git(self.root), self.gh, str(number))
                tag = prepared["release_tag"]
                self.assertEqual(tag, expected)
                self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                self.assertEqual(command(self.remote, "rev-parse", f"{tag}^"), source)
                self.assert_ref_version("main", "1.2.3")
                self.assert_ref_version(tag, expected)

                # A fresh release job obtains the numbered commit and tag from origin.
                checkout = self.root.parent / f"publish-{number}"
                command(self.root, "clone", "--branch", tag, str(self.remote), str(checkout))
                git = release.Git(checkout)
                self.assertEqual(command(checkout, "rev-parse", "HEAD"), prepared["release_sha"])
                with mock.patch.dict(os.environ, {"RELEASE_SHA": prepared["release_sha"]}):
                    plan = release.checkout_plan(git)
                self.assertEqual(plan["generated_version"], expected)
                for _ in range(2):
                    release_id = release.create_release(
                        self.gh, plan["publication"], git=git,
                        target_sha=prepared["release_sha"], tag_oid=release.finalized_tag(git, release.record_at(git, prepared["release_sha"])),
                    )
                    self.assertEqual(release_id, number)
                row = self.gh.releases[-1]
                self.assertEqual((row["name"], row["tag_name"], row["draft"]), (tag, tag, False))
                changelog = f"compare/{results[-1]['release_tag']}...{tag}" if results else f"commits/{tag}"
                self.assertTrue(row["body"].endswith(f"https://github.com/owner/project/{changelog}"))
                results.append(prepared)

            git = release.Git(self.root)
            self.assertEqual(number_release(release, git, self.gh, "1"), results[0])
            self.assertEqual(number_release(release, git, self.gh, "2"), results[1])
            self.assertEqual(number_release(release, git, self.gh, "3"), {"publish": "false"})
            self.assertFalse(release.latest(git, self.gh, results[0]["release_sha"]))
            self.assertTrue(release.latest(git, self.gh, results[1]["release_sha"]))
        self.assertEqual(notes_bases, [None, results[0]["release_tag"]])
        self.assertEqual(release_targets, [result["release_sha"] for result in results])
        self.assertEqual(len(self.gh.releases), 2)
        self.assertCountEqual(command(self.remote, "tag").splitlines(), [r["release_tag"] for r in results])
        with self.assertRaisesRegex(release.PreparationError, "main requires a pull request"):
            git.command("push", "origin", f"{results[-1]['release_sha']}:refs/heads/main")

    def test_main_protection_changes_without_regenerating_the_template(self):
        self.enterContext(mock.patch.dict(os.environ, GITHUB_REF_PROTECTED="false"))
        release = self.install_python_release()
        self.commit("Enable standard Python Release")
        self.merge_pr(1)
        git = release.Git(self.root)
        first = number_release(release, git, self.gh, "1")
        self.assertEqual(first["version"], "1.2.4")
        self.assertEqual(command(self.remote, "rev-parse", "main"), first["release_sha"])
        self.assert_ref_version("main", first["version"])
        original_tag = command(self.remote, "rev-parse", first["release_tag"])
        self.sync()

        os.environ["GITHUB_REF_PROTECTED"] = "true"
        source = self.merge_pr(2)
        self.reject_main_pushes()
        second = number_release(release, release.Git(self.root), self.gh, "2")
        self.assertEqual(second["version"], "1.2.5")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "rev-parse", first["release_tag"]), original_tag)
        self.assert_ref_version("main", first["version"])
        self.assert_ref_version(second["release_tag"], second["version"])

    def test_rerun_uses_saved_destination_and_next_run_rechecks_protection(self):
        release = self.install_python_release()
        self.commit("Enable automatic Python numbering")
        git = release.Git(self.root)
        source = self.merge_pr(1)
        with mock.patch.dict(os.environ, GITHUB_REF_PROTECTED="true"):
            first = release.prepare(git, self.gh, "1")
        with mock.patch.dict(os.environ, GITHUB_REF_PROTECTED="false"):
            self.assertEqual(number_release(release, git, self.gh, "1"), first)
            self.assertEqual(command(self.remote, "rev-parse", "main"), source)
            self.assert_ref_version(first["release_tag"], "1.2.4")
            self.merge_pr(2)
            second = number_release(release, git, self.gh, "2")
            self.assertEqual(command(self.remote, "rev-parse", "main"), second["release_sha"])
            self.assert_ref_version("main", "1.2.5")

    def test_missing_or_invalid_protection_never_reserves_a_candidate(self):
        release = self.install_python_release()
        self.commit("Enable automatic Python numbering")
        git = release.Git(self.root)
        source = self.merge_pr(1)
        for value in (None, "", "unknown"):
            with self.subTest(value=value), mock.patch.dict(os.environ):
                if value is None:
                    os.environ.pop("GITHUB_REF_PROTECTED", None)
                else:
                    os.environ["GITHUB_REF_PROTECTED"] = value
                with self.assertRaisesRegex(release.PreparationError, "GITHUB_REF_PROTECTED"):
                    release.prepare(git, self.gh, "1")
                self.assertIsNone(release.remote_ref(git, release.candidate_ref("1")))
                self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                self.assertEqual(command(self.remote, "tag"), "")

    def test_legacy_main_and_tag_records_still_determine_next_version(self):
        release = self.install_python_release()
        path = self.root / m.POLICY
        policy = json.loads(path.read_text())
        policy["publication"].pop("python_tag_numbering")
        policy["version"]["locks"][0]["optional"] = True
        path.write_text(json.dumps(policy))
        self.commit("Legacy Python main policy")
        git = release.Git(self.root)
        self.merge_pr(1)
        first = number_release(release, git, self.gh, "1")
        self.sync()
        policy["publication"]["python_tag_numbering"] = True
        policy["version"]["locks"][0]["optional"] = False
        path.write_text(json.dumps(policy))
        self.merge_pr(2)
        second = number_release(release, git, self.gh, "2")
        self.assert_ref_version("main", first["version"])
        self.assert_ref_version(second["release_tag"], "1.2.5")
        policy["publication"]["python_tag_numbering"] = "auto"
        path.write_text(json.dumps(policy))
        self.merge_pr(3)
        with mock.patch.dict(os.environ, GITHUB_REF_PROTECTED="false"):
            third = number_release(release, git, self.gh, "3")
        self.assertEqual(third["version"], "1.2.6")
        self.assert_ref_version("main", third["version"])

    def test_requires_uv_lock_before_tagging(self):
        self.enterContext(mock.patch.dict(os.environ, GITHUB_REF_PROTECTED="true"))
        release = self.install_python_release()
        self.commit("Enable automatic Python numbering")
        (self.root / "uv.lock").unlink()
        self.merge_pr(1)
        with self.assertRaisesRegex(release.PreparationError, "uv.lock"):
            number_release(release, release.Git(self.root), self.gh, "1")
        self.assertEqual(command(self.remote, "tag"), "")

    def test_rejects_a_tag_moved_during_release_notes_generation(self):
        self.enterContext(mock.patch.dict(os.environ, GITHUB_REF_PROTECTED="true"))
        release = self.install_python_release()
        self.commit("Enable automatic Python numbering")
        source = self.merge_pr(1)
        git = release.Git(self.root)
        prepared = number_release(release, git, self.gh, "1")
        commit, tag = prepared["release_sha"], prepared["release_tag"]
        git.command("checkout", "--detach", commit)
        with mock.patch.dict(os.environ, {"RELEASE_SHA": commit}):
            plan = release.checkout_plan(git)

        def move_tag(path="", **kwargs):
            self.assertEqual(path, "/releases/generate-notes")
            command(self.remote, "update-ref", f"refs/tags/{tag}", source)
            return {"body": "## What's Changed\n\n* Fixture change"}

        with (
            mock.patch.object(self.gh, "repo", side_effect=move_tag),
            self.assertRaisesRegex(release.PreparationError, "Remote release tag differs"),
        ):
            release.create_release(
                self.gh, plan["publication"], git=git,
                target_sha=commit, tag_oid=release.finalized_tag(git, release.record_at(git, commit)),
            )


class NumberMainTest(NumberingRepository):
    def setUp(self):
        super().setUp()
        (self.root / m.POLICY).write_text(json.dumps(POLICY))
        (self.root / "version").write_text("0.1.0\n")
        self.seed = self.commit("initial project")

    def enable_tauri_tag_numbering(self):
        policy = json.loads((self.root / m.POLICY).read_text())
        policy["publication"]["tauri_tag_numbering"] = True
        (self.root / m.POLICY).write_text(json.dumps(policy))
        self.commit("enable Tauri tag numbering")

    def test_checkout_numbered_uses_the_reserved_commit_after_main_advances(self):
        event_sha = self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "101")
        self.sync()
        self.merge_pr(2)
        second = number_release(m, self.git, self.gh, "102")
        command(self.root, "checkout", "--detach", event_sha)

        with self.assertRaisesRegex(m.PreparationError, "this run's numbering commit"):
            m.checkout_numbered(self.git, second["release_sha"], "101")
        self.assertEqual(command(self.root, "rev-parse", "HEAD"), event_sha)
        m.checkout_numbered(self.git, first["release_sha"], "101")
        self.assertEqual(command(self.root, "rev-parse", "HEAD"), first["release_sha"])

    def test_checkout_numbered_requires_main_ancestry_and_the_candidate_ref(self):
        self.enable_tauri_tag_numbering()
        event_sha = self.merge_pr(1)
        result = number_release(m, self.git, self.gh, "101")
        sha = result["release_sha"]
        command(self.root, "update-ref", "refs/remotes/origin/main", f"{event_sha}^")
        with self.assertRaisesRegex(m.PreparationError, "first-parent history"):
            m.checkout_numbered(self.git, sha, "101")
        command(self.root, "update-ref", "refs/remotes/origin/main", event_sha)
        ref = "refs/remotes/origin/automation/release-candidates/101"
        command(self.root, "update-ref", ref, event_sha)
        with self.assertRaisesRegex(m.PreparationError, "frozen release candidate"):
            m.checkout_numbered(self.git, sha, "101")
        self.assertEqual(command(self.root, "rev-parse", "HEAD"), event_sha)
        command(self.root, "update-ref", ref, sha)
        m.checkout_numbered(self.git, sha, "101")
        self.assertEqual(command(self.root, "rev-parse", "HEAD"), sha)

    def test_tauri_tag_numbering_preserves_main_and_tracks_consecutive_releases(self):
        self.enable_tauri_tag_numbering()
        unclassified = self.merge_pr(1)
        self.gh.prs[unclassified]["labels"] = []
        self.assertEqual(number_release(m, self.git, self.gh, "101"), {"publish": "false"})
        original = self.git.command

        def reject_numbering_push_to_main(*args, **kwargs):
            if args[:2] == ("push", "--atomic") and any(
                item.endswith(":refs/heads/main") for item in args[2:]
            ):
                raise m.PreparationError("pull request required")
            return original(*args, **kwargs)

        with mock.patch.object(
            self.git, "command", side_effect=reject_numbering_push_to_main
        ):
            releases = []
            for number, version in [(2, "0.1.1"), (3, "0.1.2")]:
                source = self.merge_pr(number)
                result = number_release(m, self.git, self.gh, str(100 + number))
                self.assertEqual(result["release_tag"], version)
                self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                self.assertEqual(command(self.remote, "show", "main:version"), "0.1.0")
                self.assertEqual(command(self.remote, "show", f"{version}:version"), version)
                self.assertEqual(command(self.remote, "rev-parse", f"{version}^"), source)
                releases.append(result)

            self.assertEqual(number_release(m, self.git, self.gh, "102"), releases[0])
            self.assertEqual(number_release(m, self.git, self.gh, "104"), {"publish": "false"})
            self.gh.releases = [
                {"tag_name": result["release_tag"], "draft": False}
                for result in releases
            ]
            self.assertFalse(m.latest(self.git, self.gh, releases[0]["release_sha"]))
            self.assertTrue(m.latest(self.git, self.gh, releases[1]["release_sha"]))
            self.gh.releases[1]["draft"] = True
            self.assertTrue(m.latest(self.git, self.gh, releases[0]["release_sha"]))

    def test_tauri_tag_numbering_migrates_and_honors_a_committed_version(self):
        self.merge_pr(1)
        self.assertEqual(number_release(m, self.git, self.gh, "101")["version"], "0.1.1")
        self.sync()
        self.enable_tauri_tag_numbering()
        self.merge_pr(2)
        self.assertEqual(number_release(m, self.git, self.gh, "102")["version"], "0.1.2")
        (self.root / "version").write_text("0.2.1\n")
        self.merge_pr(3, "minor")
        self.assertEqual(number_release(m, self.git, self.gh, "103")["version"], "0.2.1")
        self.merge_pr(4)
        self.assertEqual(number_release(m, self.git, self.gh, "104")["version"], "0.2.2")

    def test_tauri_tag_numbering_recovers_a_successful_push_with_no_response(self):
        self.enable_tauri_tag_numbering()
        source = self.merge_pr(1)
        original = self.git.command
        pushes = []

        def lose_response(*args, **kwargs):
            reply = original(*args, **kwargs)
            if args[:2] == ("push", "--atomic"):
                pushes.append(args)
                raise m.PreparationError("response lost")
            return reply

        with mock.patch.object(self.git, "command", side_effect=lose_response):
            result = number_release(m, self.git, self.gh, "201")
        self.assertEqual(len(pushes), 1)
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "rev-parse", "0.1.1^{}"), result["release_sha"])
        self.assertEqual(number_release(m, self.git, self.gh, "201"), result)

    def test_tauri_tag_numbering_rejects_an_unreachable_source(self):
        self.enable_tauri_tag_numbering()
        source = self.merge_pr(1)
        self.assertEqual(number_release(m, self.git, self.gh, "201")["version"], "0.1.1")
        command(self.remote, "update-ref", "refs/heads/main", source + "^")
        with self.assertRaisesRegex(m.PreparationError, "commits on main"):
            number_release(m, self.git, self.gh, "202")

    def test_tauri_tag_numbering_does_not_number_a_source_twice(self):
        self.enable_tauri_tag_numbering()
        source = self.merge_pr(1)
        original = self.git.command
        other = m.Git(self.root)
        competing = {}

        def concurrent_push(*args, **kwargs):
            if args[:2] == ("push", "--atomic") and not competing:
                competing.update(number_release(m, other, self.gh, "201"))
            return original(*args, **kwargs)

        candidate = m.prepare(self.git, self.gh, "202")
        with mock.patch.object(self.git, "command", side_effect=concurrent_push):
            with self.assertRaises(m.PreparationError):
                m.finalize(self.git, self.gh, candidate["release_sha"], "202")
        self.assertEqual(m.prepare(self.git, self.gh, "202"), candidate)
        self.assertEqual(m.prepare(self.git, self.gh, "203"), {"publish": "false"})
        self.assertEqual(competing["release_tag"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "0.1.1^{}"), competing["release_sha"])
        self.assertEqual(command(self.remote, "tag"), "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)

    def test_tauri_tag_history_ignores_an_unrelated_annotated_tag(self):
        self.enable_tauri_tag_numbering()
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "201")
        unrelated = "preview\u2028notes"
        command(self.root, "tag", "-a", unrelated, "-m", "Notes\u2028continued")
        command(self.root, "push", "origin", f"refs/tags/{unrelated}")
        self.assertEqual(number_release(m, self.git, self.gh, "201"), first)

    def test_tauri_tag_numbering_checks_non_version_manifest_fields(self):
        self.enable_tauri_tag_numbering()
        policy_path = self.root / m.POLICY
        policy = json.loads(policy_path.read_text())
        policy["version"]["sources"] = [
            {"path": "package.json", "format": "json", "key": ["version"]}
        ]
        policy_path.write_text(json.dumps(policy))
        original = {"name": "desktop", "version": "0.1.0"}
        (self.root / "package.json").write_text(json.dumps(original))
        source = self.merge_pr(1)
        after = {"name": "different", "version": "0.1.1"}
        tree = self.git.patch_tree(source, {"package.json": json.dumps(after).encode()})
        commit = self.git.commit(
            tree,
            source,
            "chore(release): 0.1.1\n\nRepo-Template-Release: 1\n"
            f"Release-Source: {source}\nRelease-Run: 201\n"
            "Release-Tag: 0.1.1\nRelease-Version: 0.1.1\nRelease-PRs: 1\n",
        )
        tag = self.git.tag_object(commit, "0.1.1", marker=m.TAURI_NUMBERING_TAG)
        self.git.command("push", "origin", f"{tag}:refs/tags/0.1.1")
        with self.assertRaisesRegex(m.PreparationError, "beyond generated version"):
            number_release(m, self.git, self.gh, "201")

    def test_tauri_and_root_rust_share_numbering(self):
        helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(helper.doCleanups)
        result, project = helper.copy_template(
            "use_tauri=true", "use_rust=true", "release_type=tauri",
            "project_name=desktop-fixture",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        policy = json.loads((project / m.POLICY).read_text())
        (self.root / m.POLICY).write_text(json.dumps(policy))
        for source in policy["version"]["sources"]:
            path = source["path"]
            destination = self.root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes((project / path).read_bytes())
        root_package = '[[package]]\nname = "cli-fixture"\nversion = "0.1.0"\n'
        (self.root / "Cargo.toml").write_text(
            '[package]\nname = "cli-fixture"\nversion = "0.1.0"\n'
        )
        (self.root / "Cargo.lock").write_text("version = 4\n\n" + root_package)
        desktop_package = '[[package]]\nname = "desktop-fixture"\nversion = "0.1.0"\n'
        registry_package = (
            root_package + 'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
        )
        gui_lock = self.root / "src-tauri/Cargo.lock"
        gui_lock.write_text("version = 4\n\n" + registry_package + "\n" + desktop_package)
        self.commit("enable Tauri releases")

        skipped = self.merge_pr(1)
        self.gh.prs[skipped]["labels"] = []
        self.assertEqual(number_release(m, self.git, self.gh, "101"), {"publish": "false"})
        self.assertEqual(command(self.remote, "tag"), "")

        self.merge_pr(2)
        first = number_release(m, self.git, self.gh, "102")
        self.assertEqual(first["release_tag"], "0.1.1")
        self.assertEqual(m.read_version(self.git, first["release_sha"], policy), "0.1.1")
        self.assertEqual(
            self.git.blob(first["release_sha"], "src-tauri/Cargo.lock").decode(),
            "version = 4\n\n" + registry_package + "\n" + desktop_package.replace("0.1.0", "0.1.1"),
        )
        self.sync()
        local = root_package.replace("0.1.0", "0.1.1")
        registry = registry_package.replace("0.1.0", "0.1.2")
        desktop = desktop_package.replace("0.1.0", "0.1.1")
        gui_lock.write_text(
            "version = 4\n\n" + local + "\n" + registry + "\n" + desktop
            + 'dependencies = [\n "cli-fixture 0.1.1",\n "cli-fixture 0.1.2",\n]\n'
        )
        self.merge_pr(3)
        second = number_release(m, self.git, self.gh, "103")
        commit = second["release_sha"]
        self.assertEqual(second["release_tag"], "0.1.2")
        self.assertEqual(command(self.remote, "rev-parse", "0.1.2^{}"), commit)
        self.assertEqual(m.read_version(self.git, commit, policy), "0.1.2")
        self.assertEqual(
            self.git.blob(commit, "Cargo.lock").decode(),
            "version = 4\n\n" + root_package.replace("0.1.0", "0.1.2"),
        )
        self.assertEqual(
            self.git.blob(commit, "src-tauri/Cargo.lock").decode(),
            "version = 4\n\n" + local.replace("0.1.1", "0.1.2") + "\n" + registry
            + "\n" + desktop.replace("0.1.1", "0.1.2")
            + 'dependencies = [\n "cli-fixture 0.1.2",\n'
            + ' "cli-fixture 0.1.2 (registry+https://github.com/rust-lang/crates.io-index)",\n]\n',
        )
        self.sync()
        self.merge_pr(4)
        third = number_release(m, self.git, self.gh, "104")
        self.assertEqual(third["release_tag"], "0.1.3")
        self.assertIn(
            'dependencies = [\n "cli-fixture 0.1.3",\n "cli-fixture 0.1.2",\n]',
            self.git.blob(third["release_sha"], "src-tauri/Cargo.lock").decode(),
        )

    def test_release_can_opt_in_to_adding_a_version_source_after_numbering(self):
        self.merge_pr(1)
        self.assertEqual(number_release(m, self.git, self.gh, "101")["release_tag"], "0.1.1")
        self.sync()

        policy = json.loads((self.root / m.POLICY).read_text())
        policy["version"]["use_recorded_version_sources"] = True
        policy["version"]["sources"].append(
            {"path": "Cargo.toml", "format": "toml", "key": ["package", "version"]}
        )
        (self.root / m.POLICY).write_text(json.dumps(policy))
        (self.root / "Cargo.toml").write_text('[package]\nversion = "0.1.1"\n')
        self.merge_pr(2)
        result = number_release(m, self.git, self.gh, "102")
        self.assertEqual(result["release_tag"], "0.1.2")
        self.assertEqual(m.read_version(self.git, result["release_sha"], policy), "0.1.2")

    def replay_merge_history(self, name, introduce_policy=False):
        fixture = json.loads(
            (ROOT / "template_tests/fixtures/github_merge_histories.json").read_text()
        )["cases"][name]
        pr = fixture["pr"]
        base = command(self.root, "rev-parse", "HEAD")
        mapped = {pr["base"]["sha"]: base}
        for index, entry in enumerate(fixture["history"]):
            parents = []
            for parent in entry["parents"]:
                if parent not in mapped:
                    tree = self.git.patch_tree(base, {"side-branch": b"PR head\n"})
                    mapped[parent] = self.git.commit(tree, base, "original PR head")
                parents.append(mapped[parent])
            changes = {f"fixture-change-{index}": str(index).encode()}
            if introduce_policy and index == len(fixture["history"]) - 1:
                changes[m.POLICY] = json.dumps(POLICY).encode()
            tree = self.git.patch_tree(parents[0], changes)
            parent_args = [arg for parent in parents for arg in ("-p", parent)]
            sha = self.git.command(
                "commit-tree", tree, *parent_args, data=f"fixture commit {index}".encode()
            ).decode().strip()
            mapped[entry["sha"]] = sha
            self.gh.associations[sha] = [
                {**p, "base": {**p["base"], "ref": "main"}}
                for p in entry["pulls"]
            ]
            connection = entry["graphql"]
            for node in connection["nodes"]:
                node["baseRefName"] = "main"
            self.gh.graphql_connections[sha] = connection
        command(self.root, "reset", "--hard", sha)
        command(self.root, "push", "origin", "HEAD:main")
        self.gh.prs[sha] = {
            **pr,
            "base": {"ref": "main", "sha": base},
            "labels": [{"name": "release:patch"}],
            "body": "Intended patch release",
        }
        self.gh.timelines[pr["number"]] = [
            {**event, "commit_id": mapped[event["commit_id"]]}
            for event in fixture["timeline"]
        ]
        return sha

    def adopt_version_sources(self, sources, before, after, level="patch"):
        self.root = Path(tempfile.mkdtemp(dir=self.temp.name))
        self.remote = self.root.with_suffix(".git")
        self.init_repositories()
        for path, text in before.items():
            (self.root / path).write_text(text)
        self.commit("existing project before release adoption")
        policy = json.loads(json.dumps(POLICY))
        policy["version"]["sources"] = sources
        (self.root / ".github").mkdir()
        (self.root / m.POLICY).write_text(json.dumps(policy))
        for path, text in after.items():
            (self.root / path).write_text(text)
        self.git = m.Git(self.root)
        self.gh = FakeGitHub(self.remote)
        return self.merge_pr(1, level)

    def test_without_merged_pr_does_not_reserve_number_or_tag(self):
        self.assertEqual(number_release(m, self.git, self.gh, "1"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), self.seed)
        self.assertEqual(command(self.remote, "show", "main:version"), "0.1.0")
        self.assertEqual(command(self.remote, "tag"), "")

    def test_corrected_policy_can_advance_past_old_option_like_tag(self):
        policy = json.loads(json.dumps(POLICY))
        policy["publication"]["release_tag"] = "-v{version}"
        (self.root / m.POLICY).write_text(json.dumps(policy))
        source = self.merge_pr(1)
        tree = self.git.patch_tree(source, {"version": b"0.1.1\n"})
        old = self.git.commit(
            tree, source,
            f"chore(release): -v0.1.1\n\nRepo-Template-Release: 1\n"
            f"Release-Source: {source}\nRelease-Run: 1\nRelease-Tag: -v0.1.1\n"
            "Release-Version: 0.1.1\nRelease-PRs: 1\n",
        )
        tag = self.git.tag_object(old, "-v0.1.1")
        self.git.command("push", "--atomic", "origin",
                         f"{old}:refs/heads/main", f"{tag}:refs/tags/-v0.1.1")
        self.sync()
        record = m.record_at(self.git, old)
        self.assertEqual(record["Tag"], "-v0.1.1")
        with self.assertRaisesRegex(m.PreparationError, "Release tag"):
            m.prepared(self.git, record)
        policy["publication"]["release_tag"] = "v{version}"
        (self.root / m.POLICY).write_text(json.dumps(policy))
        self.merge_pr(2)
        self.assertEqual(number_release(m, self.git, self.gh, "2")["release_tag"], "v0.1.2")

    def test_automatic_maintenance_finishes_before_git_returns(self):
        for repository in (self.root, self.remote):
            command(repository, "config", "maintenance.auto", "true")
            command(repository, "config", "maintenance.loose-objects.enabled", "true")
            command(repository, "config", "maintenance.loose-objects.auto", "-1")
        # Legacy receive-pack uses gc; the next push must exceed its pack limit.
        for key in ("gc.auto", "gc.autoPackLimit", "receive.unpackLimit"):
            command(self.remote, "config", key, "1")
        command(self.remote, "config", "receive.autoGC", "true")
        command(self.remote, "repack", "-d")
        for operation in (("fetch", "origin"), ("push", "origin", "HEAD:main")):
            with self.subTest(operation=operation):
                if operation[0] == "push":
                    command(self.root, "-c", "maintenance.auto=false", "commit",
                            "--allow-empty", "-m", "maintenance fixture")
                trace = Path(self.temp.name) / f"{operation[0]}-trace.jsonl"
                with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": str(trace)}):
                    command(self.root, *operation)
                events = [json.loads(line) for line in trace.read_text().splitlines()]
                caller = next(event["sid"] for event in events if event["event"] == "start")
                returned = next(
                    event["time"] for event in events
                    if event["event"] == "exit" and event["sid"] == caller
                )
                maintenance = [
                    event for event in events
                    if event["event"] == "start" and "maintenance" in event.get("argv", [])
                ]
                if not maintenance:
                    legacy_gc = [
                        event for event in events
                        if event["event"] == "start" and "gc" in event.get("argv", [])
                        and "--auto" in event["argv"]
                    ]
                    self.assertTrue(legacy_gc)
                    for process in legacy_gc:
                        repacks = {
                            event["child_id"] for event in events
                            if event["sid"] == process["sid"]
                            and event["event"] == "child_start"
                            and "repack" in event.get("argv", [])
                        }
                        self.assertTrue(repacks)
                        completed = [
                            event for event in events
                            if event["sid"] == process["sid"]
                            and event["event"] == "child_exit"
                            and event["child_id"] in repacks and event["code"] == 0
                        ]
                        self.assertEqual(len(completed), len(repacks))
                        # A daemon's early parent exit is not its task completion.
                        finished = [
                            event for event in events
                            if event["sid"] == process["sid"] and event["event"] == "exit"
                            and event["time"] > max(task["time"] for task in completed)
                        ]
                        self.assertTrue(finished)
                        self.assertTrue(all(event["time"] < returned for event in finished))
                for process in maintenance:
                    finished = [
                        event for event in events
                        if event["sid"] == process["sid"]
                        and event["event"] == "region_leave"
                        and event.get("category") == "maintenance"
                        and event.get("label") == "loose-objects"
                    ]
                    self.assertTrue(finished)
                    self.assertTrue(all(event["time"] < returned for event in finished))

    def test_first_adoption_uses_parent_version_and_explicit_minimum(self):
        cases = [
            ("semver", "0.1.0", "1.0.0", "major", None, None, "1.0.0"),
            ("chrome", "1.2.3", "1.3.0", "minor", None, None, "1.3.0"),
            ("upstream-revision", "1.2.3", "1.2.3", "patch", "r2", "r3", "1.2.3-r3"),
        ]
        for scheme, before, after, level, old_revision, revision, tag in cases:
            with self.subTest(scheme=scheme):
                self.root = Path(self.temp.name) / scheme
                self.remote = Path(self.temp.name) / f"{scheme}.git"
                self.root.mkdir()
                self.init_repositories()
                (self.root / "version").write_text(before + "\n")
                if old_revision:
                    (self.root / "revision").write_text(old_revision + "\n")
                self.commit("existing project before release adoption")
                policy = json.loads(json.dumps(POLICY))
                policy["version"]["scheme"] = scheme
                if revision:
                    policy["version"]["revision_path"] = "revision"
                    policy["publication"]["release_tag"] = "{version}{revision_suffix}"
                    (self.root / "revision").write_text(revision + "\n")
                (self.root / ".github").mkdir()
                (self.root / m.POLICY).write_text(json.dumps(policy))
                (self.root / "version").write_text(after + "\n")
                self.git = m.Git(self.root)
                self.gh = FakeGitHub(self.remote)
                self.merge_pr(1, level)
                result = number_release(m, self.git, self.gh, "30")
                self.assertEqual(result["version"], after)
                self.assertEqual(result["release_tag"], tag)
                self.assertEqual(
                    command(self.remote, "rev-parse", tag + "^{commit}"),
                    result["release_sha"],
                )

    def test_first_adoption_normalizes_legacy_plain_version(self):
        for labelled in [True, False]:
            for before, after, expected in [
                ("v1.2.5", "1.2.5", "1.2.6"),
                ("v1.2.5-rc.2+build.7", "1.2.5-rc.2+build.7", "1.2.5-rc.3"),
            ]:
                with self.subTest(labelled=labelled, before=before):
                    source = self.adopt_version_sources(
                        [{"path": "version", "format": "text"}],
                        {"version": before + "\n"},
                        {"version": after + "\n"},
                    )
                    parent = command(self.root, "rev-parse", source + "^")
                    if not labelled:
                        self.gh.prs[source]["labels"] = []
                        self.assertEqual(
                            number_release(m, self.git, self.gh, "1940"), {"publish": "false"}
                        )
                        self.assertEqual(
                            command(self.remote, "rev-parse", "main"), source
                        )
                        self.assertEqual(command(self.remote, "tag"), "")
                        source = self.merge_pr(2)
                    result = number_release(m, self.git, self.gh, "1941")
                    self.assertEqual(result["version"], expected)
                    self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
                    self.assertEqual(command(self.remote, "show", "main:version"), expected)
                    self.assertEqual(command(self.remote, "show", parent + ":version"), before)
                    self.assertEqual(
                        command(self.remote, "rev-parse", expected + "^{commit}"),
                        result["release_sha"],
                    )
                    self.assertEqual(number_release(m, self.git, self.gh, "1941"), result)
                    self.sync()
                    self.merge_pr(3)
                    next_release = number_release(m, self.git, self.gh, "1942")
                    self.assertEqual(
                        next_release["version"], m.bump(expected, "patch", "semver")
                    )

    def test_first_adoption_legacy_plain_version_still_checks_minimum(self):
        source = self.adopt_version_sources(
            [{"path": "version", "format": "text"}],
            {"version": "v1.2.5\n"},
            {"version": "1.2.6\n"},
            "major",
        )
        with self.assertRaisesRegex(m.PreparationError, "Explicit minimum"):
            number_release(m, self.git, self.gh, "1943")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_first_adoption_legacy_prefix_does_not_relax_other_sources(self):
        cases = [
            ({"path": "version", "format": "text"}, old, "1.2.5")
            for old in ["vv1.2.5", "V1.2.5", "v01.2.5", "v1.2", "v1.2.5-rc.01", "v1.2.5+"]
        ] + [
            ({"path": "other-version", "format": "text"}, "v1.2.5", "1.2.5"),
            (
                {"path": "version", "format": "json", "key": ["version"]},
                '{"version": "v1.2.5"}', '{"version": "1.2.5"}',
            ),
            (
                {"path": "version", "format": "toml", "key": ["version"]},
                'version = "v1.2.5"', 'version = "1.2.5"',
            ),
            ({"path": "version", "format": "text"}, "v1.2.5", "v1.2.5"),
        ]
        for spec, before, after in cases:
            with self.subTest(spec=spec, before=before, after=after):
                path = spec["path"]
                source = self.adopt_version_sources([spec], {path: before}, {path: after})
                with self.assertRaisesRegex(m.PreparationError, "Invalid SemVer"):
                    number_release(m, self.git, self.gh, "1944")
                self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                self.assertEqual(command(self.remote, "tag"), "")

    def test_first_adoption_legacy_plain_version_checks_all_sources(self):
        for other, error in [
            ("1.2.5", None),
            ("1.2.4", "Declared version sources disagree"),
            ("broken", "Invalid SemVer"),
        ]:
            with self.subTest(other=other):
                source = self.adopt_version_sources(
                    [
                        {"path": "version", "format": "text"},
                        {"path": "old.json", "format": "json", "key": ["version"]},
                    ],
                    {"version": "v1.2.5\n", "old.json": json.dumps({"version": other})},
                    {"version": "1.2.5\n", "old.json": '{"version": "1.2.5"}'},
                )
                if error:
                    with self.assertRaisesRegex(m.PreparationError, error):
                        number_release(m, self.git, self.gh, "1945")
                    self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                    self.assertEqual(command(self.remote, "tag"), "")
                else:
                    self.assertEqual(number_release(m, self.git, self.gh, "1945")["version"], "1.2.6")

    def test_legacy_prefix_is_not_accepted_from_policy_root(self):
        # The initial root already contains release configuration.
        root_tree = self.git.patch_tree(self.seed, {"version": b"v1.2.5\n"})
        root = (
            self.git.command("commit-tree", root_tree, data=b"initial project")
            .decode().strip()
        )
        command(self.root, "push", "origin", root + ":refs/heads/root-fixture")
        command(self.remote, "update-ref", "refs/heads/main", root)
        self.sync()
        (self.root / "version").write_text("1.2.5\n")
        source = self.merge_pr(1)
        with self.assertRaisesRegex(m.PreparationError, "Invalid SemVer"):
            number_release(m, self.git, self.gh, "1946")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_first_adoption_legacy_prefix_is_semver_only(self):
        for scheme, error in [
            ("chrome", "Invalid Chrome version"),
            ("upstream-revision", "Invalid SemVer"),
        ]:
            with self.subTest(scheme=scheme):
                self.adopt_version_sources(
                    [{"path": "version", "format": "text"}],
                    {"version": "v1.2.5\n"},
                    {"version": "1.2.5\n"},
                )
                policy = json.loads((self.root / m.POLICY).read_text())
                policy["version"]["scheme"] = scheme
                (self.root / m.POLICY).write_text(json.dumps(policy))
                source = self.merge_pr(2)
                with self.assertRaisesRegex(m.PreparationError, error):
                    number_release(m, self.git, self.gh, "1947")
                self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                self.assertEqual(command(self.remote, "tag"), "")

    def test_first_adoption_legacy_plain_version_preserves_existing_publications(self):
        self.adopt_version_sources(
            [{"path": "version", "format": "text"}],
            {"version": "v1.2.5\n"},
            {"version": "1.2.5\n"},
        )
        policy = json.loads((self.root / m.POLICY).read_text())
        policy["publication"]["images"] = [
            {"name": "app", "repository": "owner/image", "tag": "{version}"}
        ]
        (self.root / m.POLICY).write_text(json.dumps(policy))
        source = self.merge_pr(2)
        for tag in ["v1.2.5", "1.2.6"]:
            command(self.root, "tag", tag, source)
        command(self.root, "push", "origin", "--tags")
        self.gh.releases = [{"tag_name": "1.2.7", "draft": True}]
        def existing_image(image):
            return "sha256:" + "a" * 64 if image["tag"] == "1.2.8" else None

        with mock.patch.object(m, "image_digest", side_effect=existing_image):
            result = number_release(m, self.git, self.gh, "1948")
        self.assertEqual(result["version"], "1.2.9")
        for tag in ["v1.2.5", "1.2.6"]:
            self.assertEqual(command(self.remote, "rev-parse", tag), source)
        self.assertEqual(self.gh.releases, [{"tag_name": "1.2.7", "draft": True}])

    def test_first_adoption_uses_current_version_for_new_field(self):
        cases = [
            ("toml", ["tool", "release", "version"], "[tool.other]\nenabled = true\n"),
            (
                "toml",
                ["tool", "release", "version"],
                "[tool.release]\nenabled = true\n",
            ),
            ("json", ["tool", "release", "version"], '{"tool": {}}'),
            ("json", ["tool", "release", "version"], '{"tool": {"release": {}}}'),
            ("json", ["items", 0, "version"], '{"items": []}'),
            ("json", ["items", 0, "version"], '{"items": [{}]}'),
        ]
        for fmt, key, before in cases:
            with self.subTest(format=fmt, before=before):
                path = "pyproject.toml" if fmt == "toml" else "package.json"
                if fmt == "toml":
                    after = '[tool.other]\nenabled = true\n[tool.release]\nversion = "0.1.0"\n'
                elif key[0] == "items":
                    after = json.dumps({"items": [{"version": "0.1.0"}]})
                else:
                    after = json.dumps({"tool": {"release": {"version": "0.1.0"}}})
                source = self.adopt_version_sources(
                    [{"path": path, "format": fmt, "key": key}],
                    {path: before},
                    {path: after},
                )
                result = number_release(m, self.git, self.gh, "37")
                self.assertEqual(result["version"], "0.1.1")
                self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
                self.assertEqual(
                    command(self.remote, "rev-parse", "0.1.1^{commit}"),
                    result["release_sha"],
                )

    def test_first_adoption_validates_all_present_sources_before_fallback(self):
        cases = [
            ("0.1.0", None),
            ("broken", "Invalid SemVer"),
            (None, "Invalid SemVer"),
            ([], "Invalid SemVer"),
        ]
        for version, error in cases:
            for reverse in [False, True]:
                with self.subTest(version=version, reverse=reverse):
                    sources = [
                        {"path": "new.json", "format": "json", "key": ["version"]},
                        {"path": "old.json", "format": "json", "key": ["version"]},
                    ]
                    if reverse:
                        sources.reverse()
                    source = self.adopt_version_sources(
                        sources,
                        {
                            "new.json": "{}",
                            "old.json": json.dumps({"version": version}),
                        },
                        {
                            path: '{"version": "0.1.0"}'
                            for path in ["new.json", "old.json"]
                        },
                    )
                    if error:
                        with self.assertRaisesRegex(m.PreparationError, error):
                            number_release(m, self.git, self.gh, "38")
                        self.assertEqual(
                            command(self.remote, "rev-parse", "main"), source
                        )
                        self.assertEqual(command(self.remote, "tag"), "")
                    else:
                        result = number_release(m, self.git, self.gh, "38")
                        self.assertEqual(result["version"], "0.1.1")

    def test_deferred_adoption_preserves_new_source_version_as_baseline(self):
        for before in [{}, {"package.json": "{}"}]:
            with self.subTest(before=before):
                adoption = self.adopt_version_sources(
                    [{"path": "package.json", "format": "json", "key": ["version"]}],
                    before,
                    {"package.json": '{"version": "0.1.0"}'},
                )
                self.gh.prs[adoption]["labels"] = []
                self.assertEqual(number_release(m, self.git, self.gh, "70"), {"publish": "false"})
                (self.root / "package.json").write_text('{"version": "0.2.0"}')
                skipped = self.merge_pr(2)
                self.gh.prs[skipped]["labels"] = []
                self.assertEqual(number_release(m, self.git, self.gh, "71"), {"publish": "false"})
                source = self.merge_pr(3)
                result = number_release(m, self.git, self.gh, "72")
                self.assertEqual(result["version"], "0.2.0")
                self.assertEqual(command(self.remote, "rev-parse", "main^"), source)

    def test_deferred_adoption_preserves_baseline_when_declared_sources_change(self):
        adoption = self.adopt_version_sources(
            [{"path": "old.json", "format": "json", "key": ["version"]}],
            {},
            {"old.json": '{"version": "0.1.0"}'},
        )
        self.gh.prs[adoption]["labels"] = []
        self.assertEqual(number_release(m, self.git, self.gh, "73"), {"publish": "false"})
        policy = json.loads((self.root / m.POLICY).read_text())
        policy["version"]["sources"].append(
            {"path": "new.json", "format": "json", "key": ["version"]}
        )
        (self.root / m.POLICY).write_text(json.dumps(policy))
        for path in ["old.json", "new.json"]:
            (self.root / path).write_text('{"version": "0.2.0"}')
        skipped = self.merge_pr(2)
        self.gh.prs[skipped]["labels"] = []
        self.assertEqual(number_release(m, self.git, self.gh, "74"), {"publish": "false"})
        source = self.merge_pr(3)
        result = number_release(m, self.git, self.gh, "75")
        self.assertEqual(result["version"], "0.2.0")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)

    def test_first_adoption_rejects_malformed_parent_data(self):
        cases = [
            ("toml", "[tool.release", ValueError),
            ("json", '{"tool":', ValueError),
            ("toml", "[tool]\nrelease = 1\n", m.PreparationError),
            ("json", '{"tool": {"release": null}}', m.PreparationError),
            ("json", '{"tool": {"release": ""}}', m.PreparationError),
            ("toml", '[tool.release]\nversion = "broken"\n', m.PreparationError),
            ("json", '{"tool": {"release": {"version": 1}}}', m.PreparationError),
        ]
        for fmt, before, error in cases:
            with self.subTest(format=fmt, before=before):
                path = "pyproject.toml" if fmt == "toml" else "package.json"
                after = (
                    '[tool.release]\nversion = "0.1.0"\n'
                    if fmt == "toml"
                    else '{"tool": {"release": {"version": "0.1.0"}}}'
                )
                source = self.adopt_version_sources(
                    [
                        {
                            "path": path,
                            "format": fmt,
                            "key": ["tool", "release", "version"],
                        }
                    ],
                    {path: before},
                    {path: after},
                )
                with self.assertRaises(error):
                    number_release(m, self.git, self.gh, "39")
                self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                self.assertEqual(command(self.remote, "tag"), "")

    def test_first_adoption_missing_file_still_validates_present_sources(self):
        for versions, error in [
            (["0.1.0", "0.1.0"], None),
            (["0.1.0", "broken"], "Invalid SemVer"),
            (["0.1.0", "0.2.0"], "Declared version sources disagree"),
        ]:
            with self.subTest(versions=versions):
                paths = ["new.json", "old.json", "other.json"]
                source = self.adopt_version_sources(
                    [
                        {"path": path, "format": "json", "key": ["version"]}
                        for path in paths
                    ],
                    {
                        path: json.dumps({"version": version})
                        for path, version in zip(paths[1:], versions)
                    },
                    {path: '{"version": "0.1.0"}' for path in paths},
                )
                if error:
                    with self.assertRaisesRegex(m.PreparationError, error):
                        number_release(m, self.git, self.gh, "41")
                    self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                    self.assertEqual(command(self.remote, "tag"), "")
                else:
                    result = number_release(m, self.git, self.gh, "41")
                    self.assertEqual(result["version"], "0.1.1")

    def test_first_adoption_rejects_object_in_place_of_array(self):
        source = self.adopt_version_sources(
            [
                {
                    "path": "package.json",
                    "format": "json",
                    "key": ["items", 0, "version"],
                }
            ],
            {"package.json": '{"items": {}}'},
            {"package.json": '{"items": [{"version": "0.1.0"}]}'},
        )
        with self.assertRaises(m.PreparationError):
            number_release(m, self.git, self.gh, "44")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_new_field_after_numbering_does_not_fallback(self):
        (self.root / "package.json").write_text("{}")
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "42")
        self.sync()
        policy = json.loads(json.dumps(POLICY))
        policy["version"]["sources"].append(
            {"path": "package.json", "format": "json", "key": ["version"]}
        )
        (self.root / m.POLICY).write_text(json.dumps(policy))
        (self.root / "package.json").write_text(
            json.dumps({"version": first["version"]})
        )
        source = self.merge_pr(2)
        with self.assertRaisesRegex(KeyError, "version"):
            number_release(m, self.git, self.gh, "43")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), first["release_tag"])

    def test_first_adoption_existing_field_preserves_baseline_and_minimum(self):
        for fmt in ["toml", "json"]:
            for after_version, level, expected in [
                ("0.1.0", "patch", "0.1.1"),
                ("2.0.0", "major", "2.0.0"),
                ("0.1.1", "major", None),
            ]:
                with self.subTest(format=fmt, after=after_version, level=level):
                    path = "pyproject.toml" if fmt == "toml" else "package.json"

                    def content(version):
                        return (
                            f'[tool.release]\nversion = "{version}"\n'
                            if fmt == "toml"
                            else json.dumps({"tool": {"release": {"version": version}}})
                        )

                    source = self.adopt_version_sources(
                        [
                            {
                                "path": path,
                                "format": fmt,
                                "key": ["tool", "release", "version"],
                            }
                        ],
                        {path: content("0.1.0")},
                        {path: content(after_version)},
                        level,
                    )
                    if expected:
                        result = number_release(m, self.git, self.gh, "40")
                        self.assertEqual(result["version"], expected)
                    else:
                        with self.assertRaisesRegex(
                            m.PreparationError, "Explicit minimum"
                        ):
                            number_release(m, self.git, self.gh, "40")
                        self.assertEqual(
                            command(self.remote, "rev-parse", "main"), source
                        )
                        self.assertEqual(command(self.remote, "tag"), "")

    def test_latest_merged_pr_alone_classifies_current_main(self):
        older = self.merge_pr(20, "major")
        source = self.merge_pr(2, "patch")
        self.gh.prs[older]["created_at"] = "2026-10-05T00:00:00Z"
        self.gh.prs[source]["created_at"] = "2026-10-01T00:00:00Z"
        result = number_release(m, self.git, self.gh, "2")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "show", "main:version"), "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "2")
        self.assertEqual(command(self.remote, "show", "main:change-20"), "20")
        self.assertEqual(command(self.remote, "show", "main:change-2"), "2")
        self.assertEqual(
            command(self.remote, "rev-parse", "0.1.1^{commit}"), result["release_sha"]
        )
        self.assertEqual(
            set(
                command(
                    self.remote, "diff", "--name-only", "main^", "main"
                ).splitlines()
            ),
            {"version"},
        )

    def test_older_unclassified_prs_do_not_block_first_or_later_release(self):
        for first_release in [True, False]:
            with self.subTest(first_release=first_release):
                if not first_release:
                    self.sync()
                older = self.merge_pr(len(self.gh.prs) + 1)
                self.gh.prs[older]["labels"] = []
                self.gh.prs[older]["body"] = None
                source = self.merge_pr(len(self.gh.prs) + 1, "minor")
                original = self.gh.pages

                def pages(path):
                    self.assertNotEqual(path, f"/commits/{older}/pulls")
                    return original(path)

                with mock.patch.object(self.gh, "pages", side_effect=pages):
                    result = number_release(m, self.git, self.gh, str(50 + first_release))
                self.assertEqual(
                    result["version"], "0.2.0" if first_release else "0.3.0"
                )
                self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
                self.assertEqual(
                    m.record_at(self.git, result["release_sha"])["PRs"],
                    str(self.gh.prs[source]["number"]),
                )

    def test_newer_unmerged_association_is_skipped_and_latest_main_is_published(self):
        source = self.merge_pr(1, "minor")
        (self.root / "later-change").write_text("current main")
        current = self.commit("later main commit")
        self.gh.prs[current] = {
            **self.gh.prs[source],
            "number": 2,
            "merged_at": None,
            "labels": [],
            "body": None,
        }
        result = number_release(m, self.git, self.gh, "52")
        self.assertEqual(result["version"], "0.2.0")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), current)
        self.assertEqual(
            command(self.remote, "show", "main:later-change"), "current main"
        )
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "1")

    def test_no_new_merged_pr_does_not_renumber_after_direct_commit(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "53")
        self.sync()
        (self.root / "later-change").write_text("current main")
        current = self.commit("later main commit")
        self.assertEqual(number_release(m, self.git, self.gh, "54"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), current)
        self.assertEqual(command(self.remote, "tag"), first["release_tag"])

    def test_numbering_commit_is_not_a_classification_target(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "55")
        with mock.patch.object(
            self.gh, "pages", side_effect=AssertionError("No PR lookup")
        ):
            self.assertEqual(number_release(m, self.git, self.gh, "56"), {"publish": "false"})
            self.assertEqual(number_release(m, self.git, self.gh, "55"), first)
        self.assertEqual(command(self.remote, "rev-parse", "main"), first["release_sha"])
        self.assertEqual(command(self.remote, "tag"), first["release_tag"])

    def test_commit_association_without_merge_commit_sha_numbers_merged_pr(self):
        source = self.merge_pr(1)
        self.assertNotIn("merge_commit_sha", self.gh.prs[source])
        result = number_release(m, self.git, self.gh, "31")
        self.assertEqual(result["publish"], "true")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)

    def test_commit_association_ignores_unmerged_and_other_base_prs(self):
        source = self.merge_pr(1)
        merged = self.gh.prs[source]
        candidates = [
            {**merged, "number": 2, "merged_at": None},
            {**merged, "number": 3, "base": {"ref": "develop"}},
        ]
        self.gh.associations[source] = candidates
        self.assertEqual(number_release(m, self.git, self.gh, "32"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")
        candidates.append(merged)
        result = number_release(m, self.git, self.gh, "32")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "1")

    def test_commit_association_with_multiple_merged_prs_stops(self):
        source = self.merge_pr(1)
        merged = self.gh.prs[source]
        self.gh.timelines[2] = [{"event": "merged", "commit_id": source}]
        self.gh.associations[source] = [merged, {**merged, "number": 2}]
        with self.assertRaisesRegex(m.PreparationError, "squash-merged PR"):
            number_release(m, self.git, self.gh, "33")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_rebase_merge_intermediate_commit_stops(self):
        first = self.merge_pr(1)
        (self.root / "second-change").write_text("second commit from PR #1")
        last = self.commit("second change (#1)")
        self.gh.prs[last] = self.gh.prs[first]
        self.gh.timelines[1] = [{"event": "merged", "commit_id": last}]
        with self.assertRaisesRegex(m.PreparationError, "Use squash merge only"):
            number_release(m, self.git, self.gh, "34")
        self.assertEqual(command(self.remote, "rev-parse", "main"), last)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_github_multiple_commit_squash_numbers_and_reruns(self):
        source = self.replay_merge_history("squash")
        self.assertEqual(self.gh.prs[source]["commits"], 3)
        self.assertEqual(m.intent(self.git, self.gh, "71"), {"publish": "true"})
        result = number_release(m, self.git, self.gh, "71")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "147")
        self.assertEqual(number_release(m, self.git, self.gh, "71"), result)
        self.assertEqual(number_release(m, self.git, self.gh, "72"), {"publish": "false"})

    def test_github_squash_accepts_unrelated_updates_after_recorded_base(self):
        self.merge_pr(1, "major")
        source = self.replay_merge_history("squash_after_base_advanced")
        result = number_release(m, self.git, self.gh, "73")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "64598")
        for index in range(3):
            self.assertEqual(
                command(self.remote, "show", f"main:fixture-change-{index}"), str(index)
            )
        self.assertEqual(command(self.remote, "show", "main:change-1"), "1")

    def test_github_rebase_and_merge_commit_stop_before_numbering(self):
        for name in ["rebase", "merge_commit"]:
            with self.subTest(merge=name):
                source = self.replay_merge_history(name)
                for operation in [m.intent, m.prepare]:
                    with self.assertRaisesRegex(m.PreparationError, "Use squash merge only"):
                        operation(self.git, self.gh, "74")
                    self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                    self.assertEqual(command(self.remote, "show", "main:version"), "0.1.0")
                    self.assertEqual(command(self.remote, "tag"), "")

    def test_first_adoption_inside_rebase_still_checks_earlier_commits(self):
        tree = self.git.patch_tree(self.seed, {m.POLICY: None})
        base = self.git.command("commit-tree", tree, data=b"existing project").decode().strip()
        command(self.root, "reset", "--hard", base)
        # Replace only the disposable test remote's seed to start without policy.
        command(self.remote, "fetch", str(self.root), base)
        command(self.remote, "update-ref", "refs/heads/main", base)
        source = self.replay_merge_history("rebase", introduce_policy=True)
        for operation in [m.intent, m.prepare]:
            with self.assertRaisesRegex(m.PreparationError, "Use squash merge only"):
                operation(self.git, self.gh, "75")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_original_rerun_ignores_later_rebase_but_new_run_rejects_it(self):
        self.replay_merge_history("squash")
        result = number_release(m, self.git, self.gh, "76")
        self.sync()
        source = self.replay_merge_history("rebase")
        with mock.patch.object(self.gh, "pages", side_effect=AssertionError("No PR lookup")):
            self.assertEqual(number_release(m, self.git, self.gh, "76"), result)
            self.assertEqual(m.intent(self.git, self.gh, "76"), result)
        with self.assertRaisesRegex(m.PreparationError, "Use squash merge only"):
            number_release(m, self.git, self.gh, "77")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), result["release_tag"])

    def test_latest_squash_does_not_revalidate_older_rebase(self):
        self.replay_merge_history("rebase")
        source = self.merge_pr(1)
        result = number_release(m, self.git, self.gh, "78")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "1")

    def test_older_associations_at_or_before_base_are_not_rebase_evidence(self):
        older = self.merge_pr(1)
        source = self.merge_pr(2)
        self.gh.prs[older] = self.gh.prs[source]
        self.gh.prs[self.seed] = self.gh.prs[source]
        result = number_release(m, self.git, self.gh, "79")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "2")

    def test_unverifiable_base_stops_without_using_older_classification(self):
        self.merge_pr(1, "major")
        source = self.merge_pr(2)
        for base in [None, "invalid", "0" * 40, source]:
            self.gh.prs[source]["base"]["sha"] = base
            with (
                self.subTest(base=base),
                self.assertRaisesRegex(m.PreparationError, "verifiable main base SHA"),
            ):
                number_release(m, self.git, self.gh, "80")
            self.assertEqual(command(self.remote, "rev-parse", "main"), source)
            self.assertEqual(command(self.remote, "tag"), "")

    def test_squash_history_lookup_failure_stops(self):
        source = self.replay_merge_history("squash_after_base_advanced")
        with mock.patch.object(self.gh, "api", side_effect=m.PreparationError("API unavailable")):
            with self.assertRaisesRegex(m.PreparationError, "API unavailable"):
                number_release(m, self.git, self.gh, "81")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def use_graphql_transport(self, transport):
        self.enterContext(
            mock.patch.dict(os.environ, {"GH_TOKEN": "secret-test-token"})
        )
        api = super(FakeGitHub, self.gh).api
        self.enterContext(mock.patch.object(self.gh, "api", wraps=api))
        return self.enterContext(mock.patch.object(m, "github_open", transport))

    def test_commit_association_recovers_from_http_504_and_read_timeout(self):
        source = self.merge_pr(1)
        # Use the fixture's GraphQL response before replacing its api method.
        original = self.gh.api

        def transport(req, *, timeout):
            if calls.call_count == 1:
                raise HTTPError(req.full_url, 504, "secret-test-token", {}, None)
            if calls.call_count == 2:
                stream = mock.MagicMock()
                stream.__enter__.return_value.read.side_effect = TimeoutError(
                    "secret-test-token"
                )
                return stream
            result = original("/graphql", "POST", json.loads(req.data))
            return io.BytesIO(json.dumps(result).encode())

        calls = self.use_graphql_transport(mock.Mock(side_effect=transport))
        log = io.StringIO()
        with mock.patch.object(m.time, "sleep") as sleep, redirect_stderr(log):
            result = number_release(m, self.git, self.gh, "810")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(calls.call_count, 3)
        self.assertEqual(sleep.call_args_list, [mock.call(1), mock.call(2)])
        self.assertIn("HTTP 504", log.getvalue())
        self.assertIn("communication timeout", log.getvalue())
        self.assertIn("responded", log.getvalue())
        self.assertNotIn("secret-test-token", log.getvalue())

    def test_commit_association_split_preserves_pagination_and_newest_merge(self):
        self.merge_pr(1, "major")
        source = self.merge_pr(2)
        self.commit("direct update")
        original = self.gh.api
        query_sizes = []

        def transport(req, *, timeout):
            payload = json.loads(req.data)
            variables = payload["variables"]
            shas = {
                key: value
                for key, value in variables.items()
                if key.startswith("c") and not key.endswith("After")
            }
            query_sizes.append(len(shas))
            if len(shas) > 1:
                raise HTTPError(req.full_url, 502, "", {}, None)
            alias, sha = next(iter(shas.items()))
            if "first:100" in payload["query"] and sha == source:
                raise URLError(TimeoutError())
            result = original("/graphql", "POST", payload)
            if sha == source and variables[f"{alias}After"] is None:
                result["data"]["repository"][alias]["associatedPullRequests"] = {
                    "nodes": [{"number": 1, "merged": True, "baseRefName": "main"}],
                    "pageInfo": {"hasNextPage": True, "endCursor": "next-page"},
                }
            return io.BytesIO(json.dumps(result).encode())

        calls = self.use_graphql_transport(mock.Mock(side_effect=transport))
        log = io.StringIO()
        with mock.patch.object(m.time, "sleep"), redirect_stderr(log):
            result = number_release(m, self.git, self.gh, "811")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "2")
        self.assertIn("HTTP 502", log.getvalue())
        self.assertIn("responded", log.getvalue())
        self.assertGreater(query_sizes[0], 1)
        self.assertEqual(query_sizes[:3], [query_sizes[0]] * 3)
        self.assertTrue(all(size == 1 for size in query_sizes[3:]))
        last_payload = json.loads(calls.call_args.args[0].data)
        self.assertIn("next-page", last_payload["variables"].values())
        self.assertNotIn("first:100", last_payload["query"])

    def test_commit_association_retry_budget_covers_all_pages(self):
        source = self.merge_pr(1)
        original = self.gh.api
        page = 0

        def transport(req, *, timeout):
            nonlocal page
            if calls.call_count % 2:
                raise HTTPError(req.full_url, 503, "", {}, None)
            payload = json.loads(req.data)
            result = original("/graphql", "POST", payload)
            page += 1
            association = result["data"]["repository"]["c0"]["associatedPullRequests"]
            association["pageInfo"] = {"hasNextPage": True, "endCursor": f"page-{page}"}
            return io.BytesIO(json.dumps(result).encode())

        calls = self.use_graphql_transport(mock.Mock(side_effect=transport))
        with (
            mock.patch.object(m.time, "sleep"),
            redirect_stderr(io.StringIO()),
            self.assertRaisesRegex(m.PreparationError, "retry budget exhausted"),
        ):
            number_release(m, self.git, self.gh, "812")
        self.assertEqual(page, 11)
        self.assertEqual(calls.call_count, 23)
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_commit_association_recovery_budget_includes_successful_split_pages(self):
        source = self.merge_pr(1)
        original = self.gh.api

        def transport(req, *, timeout):
            payload = json.loads(req.data)
            if {"c0", "c1"} <= payload["variables"].keys():
                raise HTTPError(req.full_url, 504, "", {}, None)
            result = original("/graphql", "POST", payload)
            connection = result["data"]["repository"].get("c0")
            if connection:
                connection["associatedPullRequests"]["pageInfo"] = {
                    "hasNextPage": True,
                    "endCursor": f"page-{calls.call_count}",
                }
            return io.BytesIO(json.dumps(result).encode())

        calls = self.use_graphql_transport(mock.Mock(side_effect=transport))
        with (
            mock.patch.object(self.gh, "ASSOCIATION_RECOVERY_LIMIT", 4),
            mock.patch.object(m.time, "sleep"),
            redirect_stderr(io.StringIO()),
            self.assertRaisesRegex(m.PreparationError, "recovery request budget exhausted"),
        ):
            number_release(m, self.git, self.gh, "816")
        self.assertEqual(calls.call_count, 5)
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_commit_association_stops_if_even_the_smallest_query_times_out(self):
        source = self.merge_pr(1)
        calls = self.use_graphql_transport(mock.Mock(side_effect=URLError(TimeoutError())))
        with (
            mock.patch.object(m.time, "sleep"),
            redirect_stderr(io.StringIO()),
            self.assertRaisesRegex(m.PreparationError, "single commit with a reduced page size"),
        ):
            number_release(m, self.git, self.gh, "815")
        self.assertEqual(calls.call_count, 9)
        self.assertIn("first:25", json.loads(calls.call_args.args[0].data)["query"])
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_commit_association_and_release_writes_do_not_retry_other_errors(self):
        source = self.merge_pr(1)
        transport = mock.Mock()
        self.use_graphql_transport(transport)
        failures = (
            (HTTPError("https://api.github.com/graphql", 403, "", {}, None), "HTTP 403"),
            (io.BytesIO(b"malformed"), "Invalid GitHub commit association JSON"),
            (
                io.BytesIO(b'{"data": null, "errors": [{"message": "permission denied"}]}'),
                "association query failed",
            ),
        )
        with mock.patch.object(m.time, "sleep") as sleep:
            for response, message in failures:
                with self.subTest(message=message):
                    transport.side_effect = [response]
                    transport.reset_mock()
                    with self.assertRaisesRegex(m.PreparationError, message):
                        number_release(m, self.git, self.gh, "813")
                    transport.assert_called_once()
            for status in (502, 503, 504):
                with self.subTest(status=status):
                    transport.side_effect = HTTPError(
                        "https://api.github.com/repos/owner/project/releases", status, "", {}, None
                    )
                    transport.reset_mock()
                    with self.assertRaisesRegex(m.PreparationError, f"HTTP {status}"):
                        m.GitHub("owner/project").repo("/releases", method="POST", payload={})
                    transport.assert_called_once()
            sleep.assert_not_called()
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_old_squash_base_does_not_exhaust_ecr_two_phase_api_budget(self):
        base = self.merge_pr(1, "major")
        tree = command(self.root, "rev-parse", "HEAD^{tree}")
        source = base
        for index in range(500):
            source = self.git.commit(tree, source, f"unrelated main update {index}")
        command(self.root, "reset", "--hard", source)
        command(self.root, "push", "origin", "HEAD:main")
        source = self.merge_pr(2)
        self.gh.prs[source]["base"]["sha"] = base
        with (
            mock.patch.object(self.gh, "pages", wraps=self.gh.pages) as calls,
            mock.patch.object(self.gh, "api", wraps=self.gh.api) as graphql,
        ):
            self.assertEqual(m.intent(self.git, self.gh, "82"), {"publish": "true"})
            result = number_release(m, self.git, self.gh, "82")
        association_requests = sum(
            call.args[0].startswith("/commits/") for call in calls.call_args_list
        ) + graphql.call_count
        self.assertLessEqual(association_requests, 25)
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)

    def assert_latest_pr_after_direct_updates(self, two_phase):
        self.merge_pr(1)
        (self.root / "later-change").write_text("current main")
        command(self.root, "add", ".")
        tree = command(self.root, "write-tree")
        source = command(self.root, "rev-parse", "HEAD")
        for index in range(500):
            source = self.git.commit(tree, source, f"direct main update {index}")
        command(self.root, "reset", "--hard", source)
        command(self.root, "push", "origin", "HEAD:main")
        with (
            mock.patch.object(self.gh, "pages", wraps=self.gh.pages) as calls,
            mock.patch.object(self.gh, "api", wraps=self.gh.api) as graphql,
        ):
            if two_phase:
                self.assertEqual(m.intent(self.git, self.gh, "86"), {"publish": "true"})
            result = number_release(m, self.git, self.gh, "86")
        association_requests = sum(
            call.args[0].startswith("/commits/") for call in calls.call_args_list
        ) + graphql.call_count
        self.assertLessEqual(association_requests, 25 if two_phase else 12)
        self.assertFalse(any(
            call.args[0].startswith("/commits/") for call in calls.call_args_list
        ))
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(command(self.remote, "show", "main:later-change"), "current main")
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "1")
        self.assertEqual(
            command(self.remote, "rev-parse", "0.1.1^{commit}"), result["release_sha"]
        )

    def test_direct_updates_do_not_exhaust_ecr_two_phase_api_budget(self):
        self.assert_latest_pr_after_direct_updates(two_phase=True)

    def test_direct_updates_do_not_exhaust_single_phase_api_budget(self):
        self.assert_latest_pr_after_direct_updates(two_phase=False)

    def test_latest_pr_selection_waits_for_all_association_pages(self):
        older = self.merge_pr(1, "major")
        self.gh.prs[older]["labels"] = []
        source = self.merge_pr(2)
        original = self.gh.api

        def api(path, **kwargs):
            result = original(path, **kwargs)
            variables = kwargs["payload"]["variables"]
            if variables["c0After"] is None:
                result["data"]["repository"]["c0"]["associatedPullRequests"] = {
                    "nodes": [
                        {"number": 1, "merged": True, "baseRefName": "main"}
                    ],
                    "pageInfo": {"hasNextPage": True, "endCursor": "latest-page"},
                }
            return result

        with mock.patch.object(self.gh, "api", side_effect=api) as calls:
            result = number_release(m, self.git, self.gh, "87")
        self.assertEqual(calls.call_count, 2)
        variables = calls.call_args_list[1].kwargs["payload"]["variables"]
        self.assertEqual(variables["c0After"], "latest-page")
        self.assertNotIn("c1", variables)
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "2")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)

    def test_latest_pr_ambiguity_on_later_association_page_stops(self):
        source = self.merge_pr(1)
        self.gh.timelines[2] = [{"event": "merged", "commit_id": source}]
        original = self.gh.api

        def api(path, **kwargs):
            result = original(path, **kwargs)
            connection = result["data"]["repository"]["c0"]["associatedPullRequests"]
            if kwargs["payload"]["variables"]["c0After"] is None:
                connection["pageInfo"] = {
                    "hasNextPage": True, "endCursor": "other-merge",
                }
            else:
                connection["nodes"][0]["number"] = 2
            return result

        with mock.patch.object(self.gh, "api", side_effect=api) as calls:
            with self.assertRaisesRegex(m.PreparationError, "squash-merged PR"):
                number_release(m, self.git, self.gh, "88")
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "show", "main:version"), "0.1.0")
        self.assertEqual(command(self.remote, "tag"), "")

    def test_rebase_association_on_later_graphql_page_stops(self):
        source = self.replay_merge_history("rebase")
        earlier = command(self.root, "rev-parse", f"{source}^")
        original = self.gh.api

        def api(path, **kwargs):
            result = original(path, **kwargs)
            variables = kwargs["payload"]["variables"]
            if variables["c0"] == earlier and variables["c0After"] is None:
                result["data"]["repository"]["c0"]["associatedPullRequests"] = {
                    "nodes": [
                        {"number": 1000 + index, "merged": True, "baseRefName": "main"}
                        for index in range(100)
                    ],
                    "pageInfo": {"hasNextPage": True, "endCursor": "next-page"},
                }
            return result

        with mock.patch.object(self.gh, "api", side_effect=api) as calls:
            with self.assertRaisesRegex(m.PreparationError, "Use squash merge only"):
                number_release(m, self.git, self.gh, "83")
        self.assertEqual(calls.call_count, 3)
        variables = calls.call_args_list[2].kwargs["payload"]["variables"]
        self.assertEqual(variables["c0After"], "next-page")
        self.assertNotIn("c1", variables)
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_incomplete_graphql_evidence_stops_before_numbering(self):
        source = self.replay_merge_history("squash_after_base_advanced")
        original = self.gh.api
        for failure in [
            "errors", "repository", "commit", "connection", "cursor", "nodes",
            "node", "merged", "base", "number", "page", "hasNextPage", "endCursor",
        ]:
            def api(path, **kwargs):
                result = original(path, **kwargs)
                if failure == "errors":
                    result["errors"] = [{"message": "Partial query failure"}]
                elif failure == "repository":
                    result["data"]["repository"] = None
                elif failure == "commit":
                    result["data"]["repository"]["c0"] = None
                elif failure == "connection":
                    result["data"]["repository"]["c0"]["associatedPullRequests"] = None
                elif failure == "cursor":
                    result["data"]["repository"]["c0"]["associatedPullRequests"]["pageInfo"] = {
                        "hasNextPage": True, "endCursor": None,
                    }
                else:
                    connection = result["data"]["repository"]["c0"]["associatedPullRequests"]
                    if failure == "nodes":
                        connection["nodes"] = None
                    elif failure == "node":
                        connection["nodes"] = [None]
                    elif failure in ["merged", "base", "number"]:
                        key = "baseRefName" if failure == "base" else failure
                        connection["nodes"][0].pop(key)
                    elif failure == "page":
                        connection["pageInfo"] = None
                    else:
                        connection["pageInfo"].pop(failure)
                return result

            with (
                self.subTest(failure=failure),
                mock.patch.object(self.gh, "api", side_effect=api),
                self.assertRaises(m.PreparationError),
            ):
                number_release(m, self.git, self.gh, "84")
            self.assertEqual(command(self.remote, "rev-parse", "main"), source)
            self.assertEqual(command(self.remote, "tag"), "")

    def test_graphql_repeated_cursor_stops(self):
        source = self.replay_merge_history("squash_after_base_advanced")
        original = self.gh.api

        def api(path, **kwargs):
            result = original(path, **kwargs)
            result["data"]["repository"]["c0"]["associatedPullRequests"]["pageInfo"] = {
                "hasNextPage": True, "endCursor": "unchanged",
            }
            return result

        with mock.patch.object(self.gh, "api", side_effect=api) as calls:
            with self.assertRaisesRegex(m.PreparationError, "Invalid PR association cursor"):
                number_release(m, self.git, self.gh, "85")
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_missing_merge_event_stops_and_other_commit_is_not_classified(self):
        source = self.merge_pr(1)
        for events in [
            [],
            [{"event": "merged", "commit_id": None}],
            [{"event": "referenced", "commit_id": source}],
        ]:
            self.gh.timelines[1] = events
            with (
                self.subTest(events=events),
                self.assertRaisesRegex(m.PreparationError, "merge event"),
            ):
                number_release(m, self.git, self.gh, "35")
            self.assertEqual(command(self.remote, "rev-parse", "main"), source)
            self.assertEqual(command(self.remote, "tag"), "")
        self.gh.timelines[1] = [{"event": "merged", "commit_id": self.seed}]
        self.assertEqual(number_release(m, self.git, self.gh, "35"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_merge_event_lookup_failure_stops(self):
        source = self.merge_pr(1)
        original = self.gh.pages

        def pages(path):
            if path == "/issues/1/timeline":
                raise m.PreparationError("API unavailable")
            return original(path)

        with mock.patch.object(self.gh, "pages", side_effect=pages):
            with self.assertRaisesRegex(m.PreparationError, "API unavailable"):
                number_release(m, self.git, self.gh, "36")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_unverifiable_newest_merge_event_never_uses_older_classification(self):
        for has_prior_release in [False, True]:
            with self.subTest(has_prior_release=has_prior_release):
                if has_prior_release:
                    number_release(m, self.git, self.gh, "58")
                    self.sync()
                tags = command(self.remote, "tag")
                self.merge_pr(len(self.gh.prs) + 1, "patch")
                source = self.merge_pr(len(self.gh.prs) + 1, "major")
                number = self.gh.prs[source]["number"]
                for events in [
                    [],
                    [{"event": "merged", "commit_id": None}],
                    [{"event": "merged", "commit_id": "invalid"}],
                ]:
                    self.gh.timelines[number] = events
                    with (
                        self.subTest(events=events),
                        self.assertRaisesRegex(m.PreparationError, "merge event"),
                    ):
                        number_release(m, self.git, self.gh, "57")
                    self.assertEqual(command(self.remote, "rev-parse", "main"), source)
                    self.assertEqual(command(self.remote, "tag"), tags)
                self.gh.timelines[number] = [{"event": "merged", "commit_id": source}]

    def test_rerun_reuses_commit_after_new_pr_and_does_not_renumber(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "3")
        self.sync()
        newer = self.merge_pr(2, "minor")
        self.gh.prs[newer]["labels"] = []
        self.assertEqual(number_release(m, self.git, self.gh, "3"), first)
        self.assertEqual(command(self.remote, "rev-parse", "main"), newer)
        self.assertEqual(number_release(m, self.git, self.gh, "4"), {"publish": "false"})
        self.gh.prs[newer]["labels"] = [{"name": "release:minor"}]
        second = number_release(m, self.git, self.gh, "4")
        self.assertEqual(second["version"], "0.2.0")
        self.assertEqual(number_release(m, self.git, self.gh, "5"), {"publish": "false"})

    def test_prepare_retains_the_same_untagged_candidate_for_retry(self):
        source = self.merge_pr(1)
        first = m.prepare(self.git, self.gh, "4")
        self.assertEqual(command(self.remote, "tag"), "")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        m.checkout_numbered(self.git, first["release_sha"], "4")
        self.assertEqual(command(self.root, "rev-parse", "HEAD"), first["release_sha"])
        self.assertEqual(m.prepare(self.git, self.gh, "4"), first)
        oid = m.finalize(self.git, self.gh, first["release_sha"], "4")
        self.assertEqual(m.finalize(self.git, self.gh, first["release_sha"], "4"), oid)
        self.assertEqual(command(self.remote, "rev-parse", "0.1.1^{}"), first["release_sha"])
        self.assertEqual(command(self.remote, "rev-parse", "main"), first["release_sha"])

    def test_finalize_installs_the_local_tag_for_release_notes(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "4")
        self.sync()
        self.merge_pr(2)
        candidate = m.prepare(self.git, self.gh, "5")
        tag = candidate["release_tag"]
        self.assertNotIn(tag, command(self.root, "tag").splitlines())
        m.finalize(self.git, self.gh, candidate["release_sha"], "5")
        release = {
            "tag_name": first["release_tag"], "draft": False, "prerelease": False,
            "published_at": "2026-12-10T00:00:00Z",
        }
        self.assertEqual(m.previous_release_tag(self.git, tag, False, [release]), first["release_tag"])

    def test_concurrent_merge_keeps_the_original_candidate_without_tagging(self):
        for mode in ("main", "tag"):
            with self.subTest(mode=mode):
                if mode == "tag":
                    self.enable_tauri_tag_numbering()
                run = "6" if mode == "main" else "8"
                self.merge_pr(int(run))
                candidate = m.prepare(self.git, self.gh, run)
                newer = self.merge_pr(int(run) + 1, "minor")
                self.assertEqual(m.prepare(self.git, self.gh, run), candidate)
                with self.assertRaisesRegex(m.PreparationError, "main advanced"):
                    m.finalize(self.git, self.gh, candidate["release_sha"], run)
                self.assertEqual(command(self.remote, "tag"), "")
                self.assertEqual(command(self.remote, "rev-parse", "main"), newer)

    def test_concurrent_tag_creation_does_not_move_main_or_replace_tag(self):
        source = self.merge_pr(1)
        first = m.prepare(self.git, self.gh, "20")
        original = self.git.command

        def collision(*args, **kwargs):
            if args[:2] == ("push", "--atomic"):
                command(self.root, "tag", "0.1.1", source)
                command(self.root, "push", "origin", "refs/tags/0.1.1")
            return original(*args, **kwargs)

        with mock.patch.object(self.git, "command", side_effect=collision):
            with self.assertRaises(m.PreparationError):
                m.finalize(self.git, self.gh, first["release_sha"], "20")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "rev-parse", "refs/tags/0.1.1"), source)
        self.assertEqual(m.prepare(self.git, self.gh, "20"), first)

    def test_finalized_artifact_receipt_rejects_replacement_and_wrong_run(self):
        self.merge_pr(1)
        candidate = m.prepare(self.git, self.gh, "20")
        sha = candidate["release_sha"]
        with self.assertRaisesRegex(m.PreparationError, "this run"):
            m.finalize(self.git, self.gh, sha, "21")
        self.assertEqual(command(self.remote, "tag"), "")
        m.finalize(self.git, self.gh, sha, "20", verification={"files": {"a": "original"}})
        with self.assertRaisesRegex(m.PreparationError, "artifacts differ"):
            m.finalize(self.git, self.gh, sha, "20", verification={"files": {"a": "changed"}})

    def test_docker_publication_retries_use_frozen_digests_without_retagging_git(self):
        policy = json.loads((self.root / m.POLICY).read_text())
        policy["publication"]["images"] = [
            {"name": "app", "repository": "owner/app", "tag": "{version}"},
        ]
        (self.root / m.POLICY).write_text(json.dumps(policy))
        source = self.merge_pr(1)
        digest = "sha256:" + "a" * 64
        interrupted = False
        registry = {}
        original_run = m.run
        ownership = mock.Mock()

        def publish(*args, **kwargs):
            nonlocal interrupted
            if args[0] == "git":
                return original_run(*args, **kwargs)
            if args[0] == "bash":
                self.assertEqual(Path(args[1]).name, "manage-docker-image-owner.sh")
                ownership(*args[2:])
            if args[:4] == ("docker", "buildx", "imagetools", "create"):
                ownership.assert_called_once_with("record", "0.1.1")
                self.assertEqual(args[-1], f"owner/app@{digest}")
                if not interrupted:
                    interrupted = True
                    raise m.PreparationError("interrupted publishing the fixed tag")
                registry["0.1.1"] = digest
            return b""

        with (
            mock.patch.object(m, "image_digest", side_effect=lambda image: registry.get(image["tag"])),
            mock.patch.object(m, "run", side_effect=publish),
        ):
            candidate = m.prepare(self.git, self.gh, "20")
            sha = candidate["release_sha"]
            with self.assertRaisesRegex(m.PreparationError, "digest is unavailable"):
                m.publish_verified_images(self.git, self.gh, sha, "20", {"app": digest})
            self.assertEqual(command(self.remote, "tag"), "")
            self.assertEqual(command(self.remote, "rev-parse", "main"), source)

            registry[digest] = digest
            with self.assertRaisesRegex(m.PreparationError, "interrupted"):
                m.publish_verified_images(self.git, self.gh, sha, "20", {"app": digest})
            oid = command(self.remote, "rev-parse", "refs/tags/0.1.1")
            self.assertNotIn("0.1.1", registry)
            ownership.reset_mock()
            m.publish_verified_images(self.git, self.gh, sha, "20")
            self.assertEqual(registry["0.1.1"], digest)
            self.assertEqual(command(self.remote, "rev-parse", "refs/tags/0.1.1"), oid)
            self.assertEqual(command(self.remote, "rev-parse", "0.1.1^{}"), sha)

            ownership.reset_mock()
            ownership.side_effect = m.PreparationError("unowned fixed tag")
            with self.assertRaisesRegex(m.PreparationError, "unowned fixed tag"):
                m.publish_verified_images(self.git, self.gh, sha, "20")
            ownership.assert_called_once_with("verify", "0.1.1")

            registry["0.1.1"] = "sha256:" + "b" * 64
            with self.assertRaisesRegex(m.PreparationError, "Image digest collision"):
                m.publish_verified_images(self.git, self.gh, sha, "20")

    def test_lost_push_response_is_resolved_without_another_push(self):
        self.merge_pr(1)
        original = self.git.command
        pushes = []

        def lost_response(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[:2] == ("push", "--atomic"):
                pushes.append(args)
                raise m.PreparationError("response lost")
            return result

        with mock.patch.object(self.git, "command", side_effect=lost_response):
            result = number_release(m, self.git, self.gh, "7")
        self.assertEqual(len(pushes), 1)
        self.assertEqual(
            result["release_sha"], command(self.remote, "rev-parse", "main")
        )

    def test_rejected_push_does_not_create_remote_commit_or_tag(self):
        source = self.merge_pr(1)
        original = self.git.command

        def rejection(*args, **kwargs):
            if args[:2] == ("push", "--atomic"):
                raise m.PreparationError("protected branch")
            return original(*args, **kwargs)

        with mock.patch.object(self.git, "command", side_effect=rejection):
            with self.assertRaisesRegex(m.PreparationError, "protected branch"):
                number_release(m, self.git, self.gh, "8")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_multiple_or_unknown_labels_stop_and_no_merged_pr_skips(self):
        source = self.merge_pr(1)
        for labels in [["release:patch", "release:minor"], ["release:none"]]:
            self.gh.prs[source]["labels"] = [{"name": label} for label in labels]
            with (
                self.subTest(labels=labels),
                self.assertRaisesRegex(m.PreparationError, "exactly one"),
            ):
                number_release(m, self.git, self.gh, "9")
        self.gh.prs.clear()
        self.assertEqual(number_release(m, self.git, self.gh, "9"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_unlabelled_latest_pr_skips_until_next_labelled_pr(self):
        older = self.merge_pr(1, "major")
        source = self.merge_pr(2)
        self.gh.prs[source]["labels"] = [{"name": "dependencies"}]
        self.gh.prs[source]["body"] = None
        original = self.gh.pages

        def pages(path):
            self.assertNotEqual(path, f"/commits/{older}/pulls")
            return original(path)

        with (
            mock.patch.object(self.gh, "pages", side_effect=pages),
            mock.patch.object(
                m, "remote_collisions", side_effect=AssertionError("No reservation")
            ),
        ):
            for run_id in ["59", "60"]:
                self.assertEqual(
                    number_release(m, self.git, self.gh, run_id), {"publish": "false"}
                )
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "show", "main:version"), "0.1.0")
        self.assertEqual(command(self.remote, "tag"), "")

        source = self.merge_pr(3, "patch")
        result = number_release(m, self.git, self.gh, "61")
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(m.record_at(self.git, result["release_sha"])["PRs"], "3")
        for number in [1, 2, 3]:
            self.assertEqual(
                command(self.remote, "show", f"main:change-{number}"), str(number)
            )
        self.assertEqual(number_release(m, self.git, self.gh, "61"), result)
        self.assertEqual(number_release(m, self.git, self.gh, "62"), {"publish": "false"})

    def configure_upstream(self, *, initial_zero=False, revision="r0"):
        policy = json.loads(json.dumps(POLICY))
        policy["version"].update(scheme="upstream-revision", revision_path="revision")
        if initial_zero:
            policy["version"]["initial_revision_zero"] = True
        policy["publication"]["release_tag"] = "{version}{revision_suffix}"
        (self.root / m.POLICY).write_text(json.dumps(policy))
        if revision is not None:
            (self.root / "revision").write_text(f"{revision}\n")

    def unlabelled_merge(self, number, filename=None):
        source = self.merge_pr(number, filename=filename)
        self.gh.prs[source]["labels"] = []
        self.gh.prs[source]["body"] = None
        return source

    def test_upstream_release_requires_classification_on_latest_merge(self):
        self.configure_upstream()
        self.merge_pr(1)
        skipped = self.unlabelled_merge(2, filename="README.md")
        self.assertEqual(m.intent(self.git, self.gh, "2170"), {"publish": "false"})
        self.assertEqual(m.prepare(self.git, self.gh, "2170"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), skipped)
        self.assertEqual(command(self.remote, "tag"), "")

        pr = self.gh.prs[skipped]
        pr["labels"] = [{"name": "dependencies"}]
        self.assertEqual(m.prepare(self.git, self.gh, "2170"), {"publish": "false"})
        for labels, body, error in (
            (["release:none"], "Unknown classification", "exactly one"),
            (["release:major", "release:minor"], "Conflicting classifications", "exactly one"),
            (["release:patch"], None, "reason"),
        ):
            with self.subTest(labels=labels, body=body):
                pr.update(labels=[{"name": label} for label in labels], body=body)
                with self.assertRaisesRegex(m.PreparationError, error):
                    m.prepare(self.git, self.gh, "2170")
        self.assertEqual(command(self.remote, "tag"), "")

        source = self.merge_pr(3, "major", filename="CHANGELOG.md")
        self.assertEqual(m.intent(self.git, self.gh, "2171"), {"publish": "true"})
        result = number_release(m, self.git, self.gh, "2171")
        self.assertEqual(result["release_tag"], "0.1.0-r1")
        self.assertEqual(command(self.remote, "show", "main:version"), "0.1.0")
        self.assertEqual(command(self.remote, "show", "main:README.md"), "2")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(number_release(m, self.git, self.gh, "2172"), {"publish": "false"})

    def test_upstream_new_version_and_pending_merges_survive_replay(self):
        self.configure_upstream()
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "2181")
        self.sync()
        (self.root / "version").write_text("2.46.4\n")
        self.unlabelled_merge(2)
        source = self.merge_pr(3)
        second = number_release(m, self.git, self.gh, "2182")
        self.assertEqual(second["release_tag"], "2.46.4")
        self.assertEqual(command(self.remote, "show", "main:revision"), "r0")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        for number in [1, 2, 3]:
            self.assertEqual(command(self.remote, "show", f"main:change-{number}"), str(number))
        self.sync()
        newer = self.merge_pr(4)
        self.assertEqual(number_release(m, self.git, self.gh, "2181"), first)
        self.assertEqual(number_release(m, self.git, self.gh, "2182"), second)
        self.assertEqual(command(self.remote, "rev-parse", "main"), newer)
        third = number_release(m, self.git, self.gh, "2183")
        self.assertEqual(third["release_tag"], "2.46.4-r1")
        self.assertEqual(number_release(m, self.git, self.gh, "2184"), {"publish": "false"})

    def test_first_zero_profile_preserves_numbering_and_retries(self):
        self.configure_upstream(initial_zero=True, revision=None)
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "4161")
        self.assertEqual(first["release_tag"], "0.1.0")
        self.assertEqual(command(self.remote, "show", "main:revision"), "r0")

        self.sync()
        self.merge_pr(2, filename="README.md")
        second = number_release(m, self.git, self.gh, "4162")
        self.assertEqual(second["release_tag"], "0.1.0-r1")
        self.assertEqual(number_release(m, self.git, self.gh, "4161"), first)
        self.assertEqual(number_release(m, self.git, self.gh, "4162"), second)
        self.assertEqual(number_release(m, self.git, self.gh, "4163"), {"publish": "false"})

        self.sync()
        (self.root / "version").write_text("2.0.0\n")
        (self.root / "revision").write_text("")
        self.merge_pr(3)
        third = number_release(m, self.git, self.gh, "4164")
        self.assertEqual(third["release_tag"], "2.0.0")
        self.assertEqual(command(self.remote, "show", "main:revision"), "r0")

    def test_first_zero_profile_does_not_reuse_occupied_release(self):
        self.configure_upstream(initial_zero=True)
        prior = command(self.remote, "rev-parse", "main")
        command(self.remote, "tag", "0.1.0", prior)
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "4165")
        self.assertEqual(first["release_tag"], "0.1.0-r1")
        self.assertEqual(command(self.remote, "rev-parse", "refs/tags/0.1.0"), prior)
        self.assertEqual(command(self.remote, "show", "main:revision"), "r1")

    def test_first_zero_profile_respects_existing_numbering_record(self):
        self.configure_upstream()
        self.merge_pr(1)
        old = number_release(m, self.git, self.gh, "4166")
        self.assertEqual(old["release_tag"], "0.1.0-r1")
        self.sync()

        self.configure_upstream(initial_zero=True, revision="r1")
        self.merge_pr(2)
        current = number_release(m, self.git, self.gh, "4167")
        self.assertEqual(current["release_tag"], "0.1.0-r2")
        self.assertEqual(number_release(m, self.git, self.gh, "4166"), old)

    def test_upstream_direct_commit_without_new_pr_does_not_renumber(self):
        self.configure_upstream()
        self.merge_pr(1)
        number_release(m, self.git, self.gh, "2185")
        self.sync()
        (self.root / "README.md").write_text("Direct edit\n")
        source = self.commit("direct edit")
        self.assertEqual(number_release(m, self.git, self.gh, "2186"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)

    def test_upstream_concurrent_push_requires_a_new_candidate(self):
        self.configure_upstream()
        self.merge_pr(1)
        first = m.prepare(self.git, self.gh, "2187")
        original = self.git.command

        def competing_push(*args, **kwargs):
            if args[:2] == ("push", "--atomic"):
                (self.root / "version").write_text("2.46.4\n")
                self.merge_pr(2)
            return original(*args, **kwargs)

        with mock.patch.object(self.git, "command", side_effect=competing_push):
            with self.assertRaisesRegex(m.PreparationError, "atomic push failed"):
                m.finalize(self.git, self.gh, first["release_sha"], "2187")
        self.assertEqual(m.prepare(self.git, self.gh, "2187"), first)
        self.assertEqual(command(self.remote, "tag"), "")
        next_release = number_release(m, self.git, self.gh, "2189")
        self.assertEqual(next_release["release_tag"], "2.46.4")
        self.assertEqual(command(self.remote, "tag"), "2.46.4")

    def test_upstream_verification_and_lookup_failures_still_stop(self):
        self.configure_upstream()
        source = self.merge_pr(1)
        with mock.patch.object(m, "remote_collisions", side_effect=m.PreparationError("Registry unavailable")):
            with self.assertRaisesRegex(m.PreparationError, "Registry unavailable"):
                number_release(m, self.git, self.gh, "2188")
        self.gh.prs[source]["base"]["sha"] = source
        with self.assertRaisesRegex(m.PreparationError, "verifiable main base"):
            number_release(m, self.git, self.gh, "2188")
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")

    def test_unlabelled_pr_after_numbering_skips_without_changing_reservation(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "63")
        self.sync()
        source = self.merge_pr(2)
        self.gh.prs[source]["labels"] = []
        self.gh.prs[source]["body"] = None
        for run_id in ["64", "65"]:
            self.assertEqual(number_release(m, self.git, self.gh, run_id), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), first["release_tag"])
        self.assertEqual(command(self.remote, "show", "main:version"), first["version"])

    def test_first_labelled_pr_uses_initial_version_and_explicit_minimum(self):
        (self.root / "version").write_text("0.2.0\n")
        skipped = self.merge_pr(1)
        self.gh.prs[skipped]["labels"] = []
        self.assertEqual(number_release(m, self.git, self.gh, "66"), {"publish": "false"})
        source = self.merge_pr(2)
        result = number_release(m, self.git, self.gh, "67")
        self.assertEqual(result["version"], "0.2.0")
        self.assertEqual(command(self.remote, "rev-parse", "main^"), source)
        self.assertEqual(command(self.remote, "show", "main:change-1"), "1")

    def test_release_intent_needs_no_registry_access_and_does_not_reserve(self):
        with mock.patch.object(m, "remote_collisions", side_effect=AssertionError("No registry access")):
            self.assertEqual(m.intent(self.git, self.gh, "68"), {"publish": "false"})
            self.merge_pr(1, "major")
            source = self.merge_pr(2)
            self.gh.prs[source]["labels"] = []
            self.gh.prs[source]["body"] = None
            self.assertEqual(m.intent(self.git, self.gh, "68"), {"publish": "false"})
            self.gh.prs[source]["labels"] = [{"name": "release:patch"}]
            self.gh.prs[source]["body"] = "Intended patch release"
            self.assertEqual(m.intent(self.git, self.gh, "68"), {"publish": "true"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "show", "main:version"), "0.1.0")
        self.assertEqual(command(self.remote, "tag"), "")
        self.assertEqual(command(self.remote, "show", "main:change-1"), "1")

    def test_intent_rechecks_before_numbering_and_preserves_original_rerun(self):
        source = self.merge_pr(1)
        self.assertEqual(m.intent(self.git, self.gh, "69"), {"publish": "true"})
        self.gh.prs[source]["labels"] = []
        self.assertEqual(number_release(m, self.git, self.gh, "69"), {"publish": "false"})
        self.gh.prs[source]["labels"] = [{"name": "release:patch"}]
        first = number_release(m, self.git, self.gh, "69")
        self.sync()
        source = self.merge_pr(2)
        self.gh.prs[source]["labels"] = []
        self.assertEqual(m.intent(self.git, self.gh, "69"), first)
        self.assertEqual(m.intent(self.git, self.gh, "70"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), first["release_tag"])

    def test_occupied_number_advances_but_lookup_failure_stops(self):
        self.merge_pr(1)
        command(self.root, "tag", "0.1.1")
        command(self.root, "push", "origin", "refs/tags/0.1.1")
        result = number_release(m, self.git, self.gh, "10")
        self.assertEqual(result["version"], "0.1.2")
        self.sync()
        self.merge_pr(2)
        with mock.patch.object(
            self.gh, "pages", side_effect=m.PreparationError("API unavailable")
        ):
            with self.assertRaisesRegex(m.PreparationError, "API unavailable"):
                number_release(m, self.git, self.gh, "11")

    def test_explicit_version_below_required_increment_stops(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "21")
        self.sync()
        for value, level in [("0.0.5", "patch"), ("0.2.0", "major")]:
            (self.root / "version").write_text(value + "\n")
            source = self.merge_pr(len(self.gh.prs) + 1, level)
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(m.PreparationError, "Explicit minimum"),
            ):
                number_release(m, self.git, self.gh, "22")
            self.assertEqual(command(self.remote, "rev-parse", "main"), source)
            self.assertEqual(command(self.remote, "tag"), first["release_tag"])

    def test_explicit_prerelease_transitions_number_and_tag_main(self):
        self.merge_pr(6)
        number_release(m, self.git, self.gh, "30")
        self.sync()
        for number, level, version in [
            (1, "patch", "0.1.2-rc.1"),
            (2, "patch", "0.1.2-rc.2"),
            (3, "minor", "0.2.0-rc.1"),
            (4, "major", "1.0.0-rc.1"),
            (5, "patch", "1.0.0"),
        ]:
            with self.subTest(level=level, version=version):
                if number != 2:
                    (self.root / "version").write_text(version + "\n")
                source = self.merge_pr(number, level)
                result = number_release(m, self.git, self.gh, str(30 + number))
                self.assertEqual(result["version"], version)
                self.assertEqual(result["release_tag"], version)
                self.assertEqual(
                    command(self.remote, "rev-parse", f"{version}^{{commit}}"),
                    result["release_sha"],
                )
                self.assertEqual(
                    command(self.remote, "rev-parse", "main^"), source
                )
                self.sync()
                self.assertEqual((self.root / "version").read_text(), version + "\n")

    def test_nonnumeric_prerelease_explicit_transition_numbers_main(self):
        for version in ["1.20.0-beta.1", "1.20.0"]:
            with self.subTest(version=version):
                source = self.adopt_version_sources(
                    [{"path": "version", "format": "text"}],
                    {"version": "1.20.0-alpha\n"},
                    {"version": version + "\n"},
                )
                result = number_release(m, self.git, self.gh, "91")
                self.assertEqual(result["version"], version)
                self.assertEqual(result["release_tag"], version)
                self.assertEqual(
                    command(self.remote, "rev-parse", f"{version}^{{commit}}"),
                    result["release_sha"],
                )
                self.assertEqual(command(self.remote, "rev-parse", "main^"), source)

    def test_old_run_cannot_roll_back_latest(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "12")
        self.sync()
        self.merge_pr(2)
        second = number_release(m, self.git, self.gh, "13")
        self.gh.releases = [
            {"tag_name": first["release_tag"], "draft": False},
            {"tag_name": second["release_tag"], "draft": False},
        ]
        self.assertFalse(m.latest(self.git, self.gh, first["release_sha"]))
        self.assertTrue(m.latest(self.git, self.gh, second["release_sha"]))
        self.gh.releases[1]["draft"] = True
        self.assertTrue(m.latest(self.git, self.gh, first["release_sha"]))

    def test_description_markers_are_not_numbering_records(self):
        for message in [
            "docs: explain releases\n\nRepo-Template-Release: 1",
            "fix: explain a release failure\n\nRepo-Template-Release: 1\n\nMore explanation.",
            "docs: quote the marker\n\n```text\nRepo-Template-Release: 1\n```",
            "chore(release): explain the marker\n\nRepo-Template-Release: 1",
        ]:
            with self.subTest(message=message):
                commit = self.commit(message)
                self.assertIsNone(m.record_at(self.git, commit))
                self.assertEqual(m.records(self.git, commit), [])
                self.assertEqual(m.intent(self.git, self.gh, "71"), {"publish": "false"})
                self.assertEqual(number_release(m, self.git, self.gh, "71"), {"publish": "false"})
                with mock.patch.dict(os.environ, {"RELEASE_SHA": commit}):
                    with self.assertRaisesRegex(m.PreparationError, "not a numbering commit"):
                        m.checkout_plan(self.git)
        self.assertEqual(command(self.remote, "tag"), "")
        with self.assertRaisesRegex(m.PreparationError, "No completed release exists on main"):
            m.latest(self.git, self.gh, commit)

    def test_numbering_reruns_and_latest_survive_description_markers_in_history(self):
        self.commit("docs: explain releases\n\nRepo-Template-Release: 1")
        self.merge_pr(1)
        self.assertEqual(m.intent(self.git, self.gh, "72"), {"publish": "true"})
        first = number_release(m, self.git, self.gh, "72")
        self.assertEqual(first["version"], "0.1.1")
        self.sync()
        self.commit("docs: explain reruns\n\nRepo-Template-Release: 1\n\nMore explanation.")
        following = self.commit("docs: follow up")
        self.gh.releases = [{"tag_name": first["release_tag"], "draft": False}]
        self.assertEqual(m.intent(self.git, self.gh, "72"), first)
        self.assertEqual(number_release(m, self.git, self.gh, "72"), first)
        self.assertEqual(number_release(m, self.git, self.gh, "73"), {"publish": "false"})
        self.assertEqual(command(self.remote, "rev-parse", "main"), following)
        self.assertTrue(m.latest(self.git, self.gh, first["release_sha"]))

        source = self.merge_pr(2)
        self.assertEqual(m.intent(self.git, self.gh, "73"), {"publish": "true"})
        second = number_release(m, self.git, self.gh, "73")
        self.assertEqual(second["version"], "0.1.2")
        self.sync()
        self.commit("docs: quote a marker\n\n```text\nRepo-Template-Release: 1\n```")
        self.commit("docs: another follow up")
        self.assertEqual(number_release(m, self.git, self.gh, "73"), second)
        self.assertEqual(number_release(m, self.git, self.gh, "72"), first)
        self.assertEqual(
            [r["commit"] for r in m.records(self.git, self.git.fetch_main())],
            [second["release_sha"], first["release_sha"]],
        )
        self.assertEqual(m.record_at(self.git, second["release_sha"])["Source"], source)
        self.assertEqual(command(self.remote, "tag"), "0.1.1\n0.1.2")
        self.assertTrue(m.latest(self.git, self.gh, first["release_sha"]))
        self.gh.releases.append({"tag_name": second["release_tag"], "draft": False})
        self.assertFalse(m.latest(self.git, self.gh, first["release_sha"]))
        self.assertTrue(m.latest(self.git, self.gh, second["release_sha"]))

    def test_malformed_numbering_records_still_stop_numbering_and_latest(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "74")
        self.sync()
        self.gh.releases = [{"tag_name": first["release_tag"], "draft": False}]
        original = command(self.root, "show", "-s", "--format=%B", first["release_sha"])
        source = m.record_at(self.git, first["release_sha"])["Source"]
        for corruption, error in [
            ("source", "Release source must be the sole parent"),
            ("version", "Release version differs from its record"),
            ("legacy-version", "Invalid SemVer"),
            ("tag", "Release tag differs from its record"),
            ("missing", "Invalid release commit record"),
            ("truncated", "Invalid release commit record"),
            ("duplicate", "Invalid release commit trailers"),
            ("trailer", "Invalid release commit trailers"),
            ("run", "Invalid release source/run"),
            ("files", "Release commit changes files outside version metadata"),
        ]:
            with self.subTest(corruption=corruption):
                parent = command(self.root, "rev-parse", "HEAD")
                message = original.replace(f"Release-Source: {source}", f"Release-Source: {parent}")
                if corruption == "source":
                    message = message.replace(f"Release-Source: {parent}", f"Release-Source: {self.seed}")
                elif corruption == "version":
                    message = message.replace("Release-Version: 0.1.1", "Release-Version: 0.1.2")
                elif corruption == "legacy-version":
                    (self.root / "version").write_text("v0.1.1\n")
                    message = message.replace("Release-Version: 0.1.1", "Release-Version: v0.1.1")
                elif corruption == "tag":
                    message = message.replace("Release-Tag: 0.1.1", "Release-Tag: 0.1.2")
                elif corruption == "missing":
                    message = message.replace("Release-Version: 0.1.1\n", "")
                elif corruption == "truncated":
                    message = message.split("Release-Run:")[0]
                elif corruption == "duplicate":
                    message += "\nRelease-Version: 0.1.1\n"
                elif corruption == "trailer":
                    message = message.replace("Release-Version: 0.1.1", "Release-Version 0.1.1")
                elif corruption == "run":
                    message = message.replace("Release-Run: 74", "Release-Run: invalid")
                else:
                    (self.root / "unrelated").write_text("Not version metadata\n")
                invalid = self.commit(message)
                with self.assertRaisesRegex(m.PreparationError, error):
                    m.record_at(self.git, invalid)
                for action in [m.intent, m.prepare, m.latest]:
                    argument = first["release_sha"] if action is m.latest else "75"
                    with self.assertRaisesRegex(m.PreparationError, error):
                        action(self.git, self.gh, argument)
                self.assertEqual(command(self.remote, "rev-parse", "main"), invalid)
                self.assertEqual(command(self.remote, "tag"), first["release_tag"])
                command(self.remote, "update-ref", "refs/heads/main", first["release_sha"])
                self.sync()

    def test_chrome_draft_recovery_preserves_newer_latest(self):
        helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(helper.doCleanups)
        result, project = helper.copy_template(
            "use_python=false",
            "use_chrome_extension=true",
            "release_type=chrome-extension",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        jobs = yaml.safe_load(
            (project / ".github/workflows/chrome-extension-release.yml").read_text()
        )["jobs"]
        publish = next(
            step["run"] for step in jobs["release"]["steps"]
            if step["name"] == "Publish complete draft"
        )
        promote = next(
            step for step in jobs["promote-latest"]["steps"]
            if step["name"] == "Mark GitHub Release as latest"
        )
        self.assertEqual(promote["if"], "steps.latest-state.outputs.promote_latest == 'true'")

        policy = json.loads((self.root / m.POLICY).read_text())
        policy["version"]["scheme"] = "chrome"
        (self.root / m.POLICY).write_text(json.dumps(policy))
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "12")
        self.sync()
        self.merge_pr(2)
        second = number_release(m, self.git, self.gh, "13")
        state_path = project / "releases.json"
        state_path.write_text(json.dumps({
            "latest": None,
            "releases": [
                {"id": index, "tag_name": release["release_tag"], "draft": True,
                 "assets": [{"name": "extension.zip", "state": "uploaded", "size": 10}]}
                for index, release in enumerate((first, second), 1)
            ],
        }))
        mock_bin = project / "mock-bin"
        mock_bin.mkdir()
        api_mock = f"#!{sys.executable}\n" + '''
import json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

path = Path(os.environ["MOCK_RELEASES"])
state = json.loads(path.read_text())
args = sys.argv[1:]
if Path(sys.argv[0]).name == "python3":
    if args[:3] == ["-I", ".github/scripts/release.py", "read-api"]:
        if args[3:] == ["--paginate", "--path", "/releases"]:
            print(json.dumps(state["releases"]))
        else:
            tag = os.environ["TAG"]
            assert args[3:] == ["--missing", "--path", f"/releases/tags/{tag}"]
            release = next(r for r in state["releases"] if r["tag_name"] == tag)
            print(json.dumps(None if release["draft"] else release))
    else:
        if args[:4] == ["-I", ".github/scripts/release.py", "verify-uploads", "--draft-response"]:
            sys.exit()
        assert args[:4] == ["-I", ".github/scripts/release.py", "notes", "--draft-response"]
        draft = json.loads(Path(args[4]).read_text())
        assert draft["draft"] and draft["tag_name"] == os.environ["TAG"]
        print("## What's Changed")
elif args[:3] == ["api", "--method", "PATCH"]:
    release_id = int(args[3].rsplit("/", 1)[1])
    release = next(r for r in state["releases"] if r["id"] == release_id)
    assert "draft=false" in args
    notes = next(a.removeprefix("body=@") for a in args if a.startswith("body=@"))
    release["body"] = Path(notes).read_text()
    assert release["body"].startswith("## What's Changed")
    release["draft"] = False
    release["prerelease"] = next(a.split("=", 1)[1] == "true" for a in args if a.startswith("prerelease="))
    if "make_latest=false" not in args:
        state["latest"] = release["tag_name"]
    path.write_text(json.dumps(state))
elif args[:2] == ["release", "edit"]:
    release = next(r for r in state["releases"] if r["tag_name"] == args[2])
    if "--draft=false" in args:
        release["draft"] = False
        # Publishing defaults to Latest unless the caller explicitly disables it.
        if "--latest=false" not in args:
            state["latest"] = args[2]
    elif args[3:] == ["--latest"]:
        assert not release["draft"]
        state["latest"] = args[2]
    else:
        raise AssertionError(args)
    path.write_text(json.dumps(state))
else:
    raise AssertionError(args)
'''
        for name in ("gh", "python3"):
            executable = mock_bin / name
            executable.write_text(api_mock)
            executable.chmod(0o755)
        env = {
            **os.environ,
            "PATH": str(mock_bin) + os.pathsep + os.environ["PATH"],
            "GH_TOKEN": "test-token",
            "GITHUB_API_URL": "https://api.github.invalid",
            "GITHUB_REPOSITORY": "owner/extension",
            "GITHUB_OUTPUT": str(project / "outputs"),
            "RELEASE_ASSET_NAME": "extension.zip",
            "INSPECT_DRAFT_RELEASES": "true",
            "MOCK_RELEASES": str(state_path),
            "RUNNER_TEMP": str(project),
            "RELEASE_PLAN_OUTPUT": str(project / "release-plan.json"),
        }

        # Leave the older draft unfinished, publish the newer release, then recover it.
        state = json.loads(state_path.read_text())
        for release in (second, first):
            with self.subTest(tag=release["release_tag"]):
                command(self.root, "checkout", "--detach", release["release_sha"])
                with mock.patch.dict(os.environ, {"RELEASE_SHA": release["release_sha"]}):
                    plan = m.checkout_plan(self.git)
                Path(env["RELEASE_PLAN_OUTPUT"]).write_text(json.dumps(plan))
                env["TAG"] = release["release_tag"]
                result = subprocess.run(
                    ["bash", "-e", "-o", "pipefail"], input=publish,
                    cwd=self.root, env=env, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                state = json.loads(state_path.read_text())
                self.gh.releases = state["releases"]
                published = next(r for r in self.gh.releases if r["tag_name"] == release["release_tag"])
                self.assertFalse(published["draft"], result.stdout + result.stderr)
                if m.latest(self.git, self.gh, release["release_sha"]):
                    result = subprocess.run(
                        ["bash", "-e"], input=promote["run"], cwd=self.root,
                        env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                state = json.loads(state_path.read_text())
                self.assertEqual(state["latest"], second["release_tag"])
        self.assertTrue(all(not release["draft"] for release in state["releases"]))

    def test_new_control_definition_is_left_for_its_own_run(self):
        control = self.seed
        (self.root / ".github/workflows").mkdir()
        (self.root / ".github/workflows/release.yml").write_text("updated workflow")
        source = self.merge_pr(1)
        log = io.StringIO()
        with mock.patch.object(self.gh, "api") as api, redirect_stderr(log):
            self.assertEqual(
                number_release(m, self.git, self.gh, "15", control), {"publish": "false"}
            )
        api.assert_not_called()
        self.assertIn("main has updated release", log.getvalue())
        self.assertIn("this run will not publish", log.getvalue())
        self.assertEqual(command(self.remote, "rev-parse", "main"), source)
        self.assertEqual(command(self.remote, "tag"), "")
        result = number_release(m, self.git, self.gh, "16", source)
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(
            command(self.root, "show", "-s", "--format=%an", result["release_sha"]),
            "Test",
        )

    def test_later_prerelease_does_not_block_stable_latest(self):
        self.merge_pr(1)
        first = number_release(m, self.git, self.gh, "17")
        self.sync()
        (self.root / "version").write_text("0.2.0-rc.1\n")
        self.merge_pr(2)
        second = number_release(m, self.git, self.gh, "18")
        self.gh.releases = [
            {"tag_name": first["release_tag"], "draft": False},
            {"tag_name": second["release_tag"], "draft": False, "prerelease": True},
        ]
        self.assertTrue(m.latest(self.git, self.gh, first["release_sha"]))
        # Older workflows published RCs with incorrect GitHub metadata.
        self.gh.releases[1]["prerelease"] = False
        self.assertTrue(m.latest(self.git, self.gh, first["release_sha"]))
        self.assertFalse(m.latest(self.git, self.gh, second["release_sha"]))
        self.gh.releases = [self.gh.releases[1]]
        self.assertFalse(m.latest(self.git, self.gh, second["release_sha"]))
        self.gh.releases = [{"tag_name": first["release_tag"], "draft": False}]
        self.gh.releases.append(dict(self.gh.releases[0]))
        with self.assertRaisesRegex(m.PreparationError, "Ambiguous"):
            m.latest(self.git, self.gh, first["release_sha"])

    def test_misclassified_current_stable_requires_metadata_recovery_before_latest(self):
        self.merge_pr(1)
        previous = number_release(m, self.git, self.gh, "1970")
        self.sync()
        self.merge_pr(2)
        current = number_release(m, self.git, self.gh, "1971")
        plan = m.publication_at(self.git, current["release_sha"])
        for have_previous in (False, True):
            with self.subTest(have_previous=have_previous):
                release = {"id": 42, "tag_name": current["release_tag"], "draft": False,
                           "prerelease": True, "body": "Completed notes"}
                releases = [release]
                if have_previous:
                    releases.append({"id": 41, "tag_name": previous["release_tag"],
                                     "draft": False, "prerelease": False})
                gh = mock.Mock()
                gh.pages.side_effect = lambda path: releases if path == "/releases" else []
                gh.repo.side_effect = lambda path: dict(release)
                if have_previous:
                    self.assertFalse(m.latest(self.git, gh, current["release_sha"]))
                else:
                    with self.assertRaisesRegex(m.PreparationError, "No completed release"):
                        m.latest(self.git, gh, current["release_sha"])
                with self.assertRaisesRegex(m.PreparationError, "classification"):
                    m.create_release(gh, plan)
                with mock.patch.dict(os.environ, {"RELEASE_ID": "42", "BUILD_RUST_BINARY": ""}):
                    with self.assertRaisesRegex(m.PreparationError, "classification"):
                        m.distribution(self.git, gh, plan)
                    gh.repo.assert_not_called()
                    self.assertTrue(release["prerelease"])
                    # The operator corrects GitHub metadata to the recorded stable plan.
                    release["prerelease"] = False
                    self.assertEqual(m.create_release(gh, plan), 42)
                    m.distribution(self.git, gh, plan)
                self.assertFalse(any(c.kwargs for c in gh.repo.call_args_list))
                self.assertTrue(m.latest(self.git, gh, current["release_sha"]))
                self.assertFalse(m.latest(self.git, gh, previous["release_sha"]))

    def test_image_ownership_reservation_is_retained_and_cannot_be_stolen(self):
        self.merge_pr(1)
        result = number_release(m, self.git, self.gh, "19")
        image = "image-" + result["release_tag"]
        owner = next(
            test_template.TEMPLATE.joinpath(".github").rglob("manage-docker-image-owner.sh.jinja")
        )
        env = {**os.environ, "RELEASE_SHA": result["release_sha"]}
        for action in ["record", "record", "verify"]:
            subprocess.run(
                ["bash", str(owner), action, image],
                cwd=self.root,
                env=env,
                check=True,
                capture_output=True,
            )
        ref = "refs/heads/automation/docker-images/" + image
        self.assertEqual(command(self.remote, "rev-parse", ref), result["release_sha"])
        env["RELEASE_SHA"] = self.seed
        for action in ["record", "verify"]:
            response = subprocess.run(
                ["bash", str(owner), action, image],
                cwd=self.root,
                env=env,
                check=False,
                capture_output=True,
            )
            self.assertNotEqual(response.returncode, 0)
        self.assertEqual(command(self.remote, "rev-parse", ref), result["release_sha"])

    def test_checkout_must_use_numbered_sha_and_tag(self):
        self.merge_pr(1)
        result = number_release(m, self.git, self.gh, "14")
        with mock.patch.dict(os.environ, {"RELEASE_SHA": result["release_sha"]}):
            with self.assertRaisesRegex(m.PreparationError, "prepared release SHA"):
                m.checkout_plan(self.git)
            self.sync()
            plan = m.checkout_plan(self.git)
        self.assertEqual(plan["generated_version"], result["version"])
        self.assertEqual(plan["publication"]["release_tag"], result["release_tag"])


class ClassificationTest(unittest.TestCase):
    def test_untouched_template_and_hidden_comments_are_not_classification_reasons(self):
        template = (SOURCE.parents[1] / "pull_request_template.md").read_text()
        for level in ["patch", "minor", "major"]:
            for body in [template, "<!-- hidden reason -->", "<!-- unfinished reason"]:
                pr = {"number": 1, "labels": [{"name": "release:" + level}], "body": body}
                with self.subTest(level=level, body=body):
                    with self.assertRaisesRegex(m.PreparationError, "reason"):
                        m.classification(pr)
                    pr["body"] = "Visible classification reason\n" + body
                    self.assertEqual(m.classification(pr), level)

    def test_unlabelled_prs_skip_and_valid_classifications_are_accepted(self):
        for author in ["contributor", "dependabot[bot]"]:
            for labels, expected in [
                ([], None),
                (["dependencies"], None),
                (["dependencies", "implementation:cloud", "blocked", "ready-for-agent"], None),
                (["dependencies", "rust", "release:patch"], "patch"),
                (["release:patch"], "patch"),
                (["dependencies", "release:minor"], "minor"),
                (["release:major"], "major"),
            ]:
                with self.subTest(author=author, labels=labels):
                    pr = {
                        "number": 1,
                        "user": {"login": author},
                        "labels": [{"name": label} for label in labels],
                        "body": "Intended release impact" if expected else None,
                    }
                    self.assertEqual(m.classification(pr), expected)

    def test_unknown_or_multiple_classifications_fail(self):
        for author in ["contributor", "dependabot[bot]"]:
            for labels in [
                ["release:none"],
                ["release:patch", "release:minor"],
                ["release:patch", "release:unknown"],
            ]:
                with self.subTest(author=author, labels=labels):
                    with self.assertRaisesRegex(m.PreparationError, "exactly one"):
                        m.classification(
                            {
                                "number": 1,
                                "user": {"login": author},
                                "labels": [{"name": label} for label in labels],
                                "body": "Intended release impact",
                            }
                        )

    def test_labelled_pr_still_requires_a_reason(self):
        with self.assertRaisesRegex(m.PreparationError, "reason"):
            m.classification(
                {"number": 1, "labels": [{"name": "release:patch"}], "body": None}
            )

    def test_classification_action_succeeds_without_labels_or_release_context(self):
        with tempfile.TemporaryDirectory() as directory:
            event = Path(directory) / "event.json"
            event.write_text(json.dumps({"number": 1, "pull_request": {"state": "open"}}))
            gh = mock.Mock()
            gh.repo.return_value = {"number": 1, "state": "open", "labels": [], "body": None}
            with (
                mock.patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(event)}),
                mock.patch.object(sys, "argv", [str(SOURCE), "classification"]),
                mock.patch.object(m, "GitHub", return_value=gh),
            ):
                m.main()
            gh.repo.assert_called_once_with("/pulls/1")

    def run_classification_action(self, payload, gh):
        with tempfile.TemporaryDirectory() as directory:
            event = Path(directory) / "event.json"
            event.write_text(json.dumps(payload))
            with (
                mock.patch.dict(os.environ, {"GITHUB_EVENT_PATH": str(event)}),
                mock.patch.object(sys, "argv", [str(SOURCE), "classification"]),
                mock.patch.object(m, "GitHub", return_value=gh),
            ):
                m.main()

    def test_generated_classification_job_only_runs_for_open_prs(self):
        workflow = yaml.load(
            (SOURCE.parents[1] / "workflows/release-classification.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        self.assertEqual(
            set(workflow["on"]["pull_request"]["types"]),
            {"opened", "reopened", "synchronize", "edited", "labeled", "unlabeled"},
        )
        job = workflow["jobs"]["release-classification"]
        self.assertEqual(job["runs-on"], "ubuntu-slim")
        self.assertEqual(workflow["permissions"], {"contents": "read", "pull-requests": "read"})
        self.assertEqual(job["if"], "github.event.pull_request.state == 'open'")
        self.assertEqual(
            job["steps"][-1]["run"],
            "python3 -I .github/scripts/release.py classification",
        )

    def test_closed_event_skips_lookup_even_if_pr_was_reopened(self):
        for action in ["edited", "labeled", "unlabeled"]:
            for merged in [False, True]:
                with self.subTest(action=action, merged=merged):
                    gh = mock.Mock()
                    gh.repo.return_value = {
                        "number": 1, "state": "open", "labels": [{"name": "release:none"}],
                    }
                    with mock.patch.object(m, "classification") as classify:
                        self.run_classification_action(
                            {"action": action, "number": 1,
                             "pull_request": {"state": "closed", "merged": merged}},
                            gh,
                        )
                    gh.repo.assert_not_called()
                    classify.assert_not_called()

    def test_open_event_skips_pr_closed_before_lookup(self):
        for merged in [False, True]:
            with self.subTest(merged=merged):
                gh = mock.Mock()
                gh.repo.return_value = {
                    "number": 1, "state": "closed", "merged": merged,
                    "labels": [{"name": "release:none"}],
                }
                with mock.patch.object(m, "classification") as classify:
                    self.run_classification_action(
                        {"action": "edited", "number": 1,
                         "pull_request": {"state": "open", "merged": False}},
                        gh,
                    )
                gh.repo.assert_called_once_with("/pulls/1")
                classify.assert_not_called()

    def test_open_events_validate_current_classification(self):
        for action in ["opened", "reopened", "synchronize", "edited", "labeled", "unlabeled"]:
            for labels, body, error in [
                ([], None, None),
                (["release:patch"], "Compatible fix", None),
                (["release:none"], "Not supported", "exactly one"),
                (["release:patch", "release:minor"], "Ambiguous", "exactly one"),
                (["release:patch"], None, "reason"),
            ]:
                with self.subTest(action=action, labels=labels, body=body):
                    gh = mock.Mock()
                    gh.repo.return_value = {
                        "number": 1, "state": "open", "merged": False,
                        "labels": [{"name": label} for label in labels], "body": body,
                    }
                    # The current API response, not stale event labels, is validated.
                    payload = {"action": action, "number": 1,
                               "pull_request": {"state": "open", "merged": False,
                                                "labels": []}}
                    if error:
                        with self.assertRaisesRegex(m.PreparationError, error):
                            self.run_classification_action(payload, gh)
                    else:
                        self.run_classification_action(payload, gh)
                    gh.repo.assert_called_once_with("/pulls/1")

    def test_merged_pr_is_still_classified_for_release_numbering(self):
        self.assertEqual(
            m.classification({
                "number": 1, "state": "closed", "merged": True,
                "labels": [{"name": "release:minor"}], "body": "New feature",
            }),
            "minor",
        )


class VersionDataTest(unittest.TestCase):
    def test_option_like_release_tags_stop_before_publication_lookup(self):
        for tag in ["-foo", "--generate-notes"]:
            with self.subTest(tag=tag):
                policy = json.loads(json.dumps(POLICY))
                policy["publication"]["release_tag"] = tag
                occupied = mock.Mock(return_value=[])
                with self.assertRaisesRegex(m.PreparationError, "Release tag"):
                    m.choose(policy, "1.2.3", "patch", None, occupied)
                occupied.assert_not_called()

    def test_publication_classifies_source_version_and_encodes_only_image_metadata(self):
        for scheme, version, revision, prerelease in [
            ("semver", "1.2.3", None, False),
            ("semver", "1.2.3-r1", None, True),
            ("semver", "1.2.3+build-x", None, False),
            ("semver", "1.2.3-rc.1+build-x", None, True),
            ("upstream-revision", "1.2.3", "r1", False),
            ("upstream-revision", "1.2.3+build-x", "r1", False),
            ("upstream-revision", "1.2.3-rc.1+build-x", "r1", True),
            ("chrome", "1.2.3.4", None, False),
        ]:
            with self.subTest(scheme=scheme, version=version):
                policy = json.loads(json.dumps(POLICY))
                policy["version"]["scheme"] = scheme
                policy["publication"].update({
                    "release_tag": "{version}{revision_suffix}",
                    "images": [{"name": "extended", "repository": "owner/image", "tag": "{version}{revision_suffix}"}],
                    "latest_image": "extended",
                })
                plan = m.publication(policy, version, revision)
                tag = version + ("-" + revision if revision else "")
                self.assertEqual(plan["release_tag"], tag)
                self.assertEqual(plan["images"][0]["tag"], tag.replace("+", "_"))
                self.assertEqual(plan["is_prerelease"], prerelease)

    def test_python_variant_preserves_upstream_prerelease_precedence(self):
        policy = json.loads(json.dumps(POLICY))
        policy["version"]["scheme"] = "upstream-revision"
        policy["publication"]["release_tag"] = "{version}{revision_suffix}"
        prerelease = "3.9.6-rc.1-python3.14"
        stable = "3.9.6-python3.14"
        self.assertTrue(m.publication(policy, stable)["is_prerelease"])

        policy["version"]["upstream_format"] = "semver-python"
        self.assertTrue(m.publication(policy, prerelease)["is_prerelease"])
        self.assertFalse(m.publication(policy, stable)["is_prerelease"])
        self.assertEqual(m.choose(policy, prerelease, None, None, lambda _: [],
                                  input_version=stable)[:2], (stable, "r0"))
        self.assertEqual(m.choose(policy, "3.9.6-python3.9", None, None, lambda _: [],
                                  input_version=stable)[:2], (stable, "r0"))
        with self.assertRaisesRegex(m.PreparationError, "Upstream version would decrease"):
            m.choose(policy, stable, None, None, lambda _: [], input_version=prerelease)
        with self.assertRaisesRegex(m.PreparationError, "Python variant"):
            m.publication(policy, "3.9.6")

    def test_metadata_image_tags_are_distinct_rerunnable_and_collision_checked(self):
        policy = json.loads(json.dumps(POLICY))
        policy["publication"]["images"] = [{"name": "extended", "repository": "owner/image", "tag": "{version}"}]
        tags = [m.publication(policy, version)["images"][0]["tag"] for version in
                ["1.2.4+build.1", "1.2.4-build.1", "1.2.4+build-1", "1.2.4+build.2"]]
        self.assertEqual(len(set(tags)), len(tags))
        version, _, plan = m.choose(policy, "1.2.3", "patch", "1.2.4+build.1", lambda _: [])
        self.assertEqual(version, "1.2.4+build.1")
        self.assertEqual(plan, m.publication(policy, version))
        version, _, plan = m.choose(policy, "1.2.3", "patch", "1.2.4+build.1",
                                    lambda p: ["extended"] if p["images"][0]["tag"] == tags[0] else [])
        self.assertEqual(version, "1.2.5")
        self.assertEqual(plan["images"][0]["tag"], "1.2.5")

    def test_semver_identifiers_and_build_metadata(self):
        for version, expected in [
            ("0.0.0", ((0, 0, 0), 1, ())),
            ("1.2.3+001.build-7", ((1, 2, 3), 1, ())),
            ("1.2.3-0.10", ((1, 2, 3), 0, ((0, 0), (0, 10)))),
            (
                "1.2.3-00alpha.01-.--.a0+001.build-7",
                ((1, 2, 3), 0, ((1, "00alpha"), (1, "01-"), (1, "--"), (1, "a0"))),
            ),
        ]:
            with self.subTest(version=version):
                self.assertEqual(m.version_key(version, "semver"), expected)
        for version in [
            "01.2.3", "1.02.3", "1.2.03", "1.2", "v1.2.3",
            "1.2.3-00", "1.2.3-alpha.01", "1.2.3-", "1.2.3-alpha.",
            "1.2.3-alpha..1", "1.2.3+", "1.2.3+build.", "1.2.3+build..7",
            "1.2.3-alpha_1", "1.2.3-\u03b1", "1.2.3+\u0661", "1.2.3\n", None,
        ]:
            with (
                self.subTest(version=version),
                self.assertRaisesRegex(m.PreparationError, "Invalid SemVer"),
            ):
                m.version_key(version, "semver")
        self.assertEqual(
            m.bump("1.2.3-00alpha.--.9+001", "patch", "semver"),
            "1.2.3-00alpha.--.10",
        )
        self.assertEqual(m.bump("1.2.3+001", "patch", "semver"), "1.2.4")
        with self.assertRaisesRegex(m.PreparationError, "numeric channel sequence"):
            m.bump("1.2.3-alpha", "patch", "semver")

    def test_semver_prerelease_precedence(self):
        versions = [
            "1.0.0-0", "1.0.0-2", "1.0.0-10", "1.0.0-alpha",
            "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta",
            "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0",
        ]
        keys = [m.version_key(version, "semver") for version in versions]
        for before, after in zip(keys, keys[1:]):
            self.assertLess(before, after)
        for version in versions:
            with self.subTest(version=version):
                self.assertEqual(
                    m.version_key(version + "+001.build", "semver"),
                    m.version_key(version, "semver"),
                )

    def test_malformed_semver_rejection_has_bounded_runtime(self):
        code = """
import runpy
import sys
m = runpy.run_path(sys.argv[1])
valid = "0.0.0-0." + "--." * 1000 + "1+001"
assert m["version_key"](valid, "semver")[2][-1] == (0, 1)
assert m["bump"](valid, "patch", "semver") == valid.removesuffix("1+001") + "2"
versions = [
    "0.0.0-0." + "--." * 24,
    "0.0.0-0." + "--." * 1000,
    "0.0.0-" + "aa." * 1000 + "!",
    "0.0.0-" + "a" * 100000 + "!",
    "0.0.0-" + "0" * 100000 + ".",
    "0.0.0+" + "--." * 1000,
]
for version in versions:
    assert m["SEMVER"].fullmatch(version) is None
    for validate in [
        lambda: m["version_key"](version, "semver"),
        lambda: m["bump"](version, "patch", "semver"),
    ]:
        try:
            validate()
        except m["PreparationError"] as exc:
            assert str(exc).startswith("Invalid SemVer:")
        else:
            raise AssertionError("Malformed SemVer was accepted")
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(SOURCE)],
            capture_output=True,
            text=True,
            timeout=3,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_explicit_prerelease_can_start_at_required_core(self):
        for level, core in [
            ("patch", "0.2.4"),
            ("minor", "0.3.0"),
            ("major", "1.0.0"),
        ]:
            with self.subTest(level=level):
                version = f"{core}-rc.1"
                chosen, revision, plan = m.choose(
                    POLICY, "0.2.3", level, version, lambda _: []
                )
                self.assertEqual(chosen, version)
                self.assertIsNone(revision)
                self.assertEqual(plan["release_tag"], version)

    def test_explicit_prerelease_below_required_core_stops(self):
        for level, version in [
            ("patch", "0.2.3-rc.99"),
            ("minor", "0.2.99-rc.1"),
            ("major", "0.99.99-rc.1"),
        ]:
            with (
                self.subTest(level=level),
                self.assertRaisesRegex(m.PreparationError, "Explicit minimum"),
            ):
                m.choose(POLICY, "0.2.3", level, version, lambda _: [])

    def test_existing_prerelease_sequence_cannot_rewind(self):
        for version in ["0.2.4-rc.1", "0.2.4-rc.2", "0.2.4-beta.99"]:
            with (
                self.subTest(version=version),
                self.assertRaisesRegex(m.PreparationError, "Explicit minimum"),
            ):
                m.choose(POLICY, "0.2.4-rc.2", "patch", version, lambda _: [])

    def test_semver_automatic_numbering_is_unchanged(self):
        for base, level, expected in [
            ("0.2.3", "patch", "0.2.4"),
            ("0.2.3", "minor", "0.3.0"),
            ("0.2.3", "major", "1.0.0"),
            ("0.2.4-rc.2", "patch", "0.2.4-rc.3"),
        ]:
            with self.subTest(base=base, level=level):
                self.assertEqual(
                    m.choose(POLICY, base, level, None, lambda _: [])[0], expected
                )
        for level in ["minor", "major"]:
            with (
                self.subTest(level=level),
                self.assertRaisesRegex(m.PreparationError, "explicit version"),
            ):
                m.choose(POLICY, "0.2.4-rc.2", level, None, lambda _: [])

    def test_explicit_semver_transitions_preserve_increment_floor(self):
        for base, level, version in [
            ("0.2.3", "minor", "0.3.0"),
            ("0.2.3", "minor", "0.3.1-rc.1"),
            ("0.2.4-rc.2", "patch", "0.2.4-rc.3"),
            ("0.2.4-rc.2", "patch", "0.2.4-rc.9"),
            ("0.2.4-alpha.2", "patch", "0.2.4-beta.1"),
            ("0.2.4-rc.2", "patch", "0.2.4"),
            ("0.2.4-rc.2", "minor", "0.3.0-rc.1"),
            ("0.2.4-rc.2", "major", "1.0.0-rc.1"),
        ]:
            with self.subTest(base=base, level=level, version=version):
                self.assertEqual(
                    m.choose(POLICY, base, level, version, lambda _: [])[0], version
                )

    def test_occupied_explicit_prerelease_advances_within_series(self):
        for level, core in [
            ("patch", "0.2.4"),
            ("minor", "0.3.0"),
            ("major", "1.0.0"),
        ]:
            with self.subTest(level=level):
                occupied = mock.Mock(side_effect=[["release_tag"], []])
                version, _, plan = m.choose(
                    POLICY, "0.2.3", level, f"{core}-rc.1", occupied
                )
                self.assertEqual(version, f"{core}-rc.2")
                self.assertEqual(plan["release_tag"], version)
                self.assertEqual(
                    [call.args[0]["release_tag"] for call in occupied.call_args_list],
                    [f"{core}-rc.1", f"{core}-rc.2"],
                )

    def test_nonnumeric_prerelease_accepts_higher_explicit_versions(self):
        for version in ["1.20.0-alpha.1", "1.20.0-beta.1", "1.20.0", "1.20.1-rc.1"]:
            with self.subTest(version=version):
                self.assertEqual(
                    m.choose(POLICY, "1.20.0-alpha", "patch", version, lambda _: [])[0],
                    version,
                )

    def test_nonnumeric_prerelease_rejects_missing_same_or_lower_versions(self):
        for version in [None, "1.20.0-alpha", "1.20.0-alpha+build-1", "1.20.0-0", "1.19.9"]:
            occupied = mock.Mock(return_value=[])
            with self.subTest(version=version), self.assertRaises(m.PreparationError):
                m.choose(POLICY, "1.20.0-alpha", "patch", version, occupied)
            occupied.assert_not_called()

    def test_nonnumeric_prerelease_explicit_collisions_remain_safe(self):
        for minimum, expected in [
            ("1.20.0-beta.1", "1.20.0-beta.2"),
            ("1.20.0", "1.20.1"),
        ]:
            with self.subTest(minimum=minimum):
                occupied = mock.Mock(side_effect=[["release_tag"], []])
                self.assertEqual(
                    m.choose(POLICY, "1.20.0-alpha", "patch", minimum, occupied)[0],
                    expected,
                )
        with self.assertRaisesRegex(m.PreparationError, "numeric channel sequence"):
            m.choose(POLICY, "1.20.0-alpha", "patch", "1.20.0-beta", lambda _: ["release_tag"])

    def test_semver_chrome_and_upstream_revision_rules(self):
        self.assertEqual(m.bump("0.2.3", "major", "semver"), "1.0.0")
        self.assertEqual(m.bump("1.2.3-rc.1", "patch", "semver"), "1.2.3-rc.2")
        self.assertEqual(m.bump("1.2.3.4", "patch", "chrome"), "1.2.3.5")
        with self.assertRaises(m.PreparationError):
            m.bump("1.2.65535", "patch", "chrome")
        policy = json.loads(json.dumps(POLICY))
        policy["version"]["scheme"] = "upstream-revision"
        policy["publication"]["release_tag"] = "{version}{revision_suffix}"
        self.assertEqual(
            m.choose(
                policy,
                "2.3.4",
                "major",
                None,
                lambda _: [],
                base_revision="r2",
                input_version="2.3.4",
            )[:2],
            ("2.3.4", "r3"),
        )
        self.assertEqual(
            m.choose(
                policy,
                "2.3.4",
                "patch",
                None,
                lambda _: [],
                base_revision="r2",
                input_version="2.4.0",
            )[:2],
            ("2.4.0", "r0"),
        )

    def test_json_toml_and_lock_updates_preserve_other_data(self):
        cases = [
            (
                b'{"version":"1.2.3","dependencies":{"x":"9.0"}}',
                {"format": "json", "key": ["version"], "path": "package.json"},
            ),
            (
                b'[project]\nname="app"\nversion="1.2.3"\n[tool.example]\nversion="9"\n',
                {
                    "format": "toml",
                    "key": ["project", "version"],
                    "path": "pyproject.toml",
                },
            ),
            (
                b'[[package]]\nname="app"\nversion="1.2.3"\n[[package]]\nname="other"\nversion="9"\n',
                {"format": "toml-lock", "package": "app", "path": "uv.lock"},
            ),
        ]
        for blob, spec in cases:
            with self.subTest(format=spec["format"]):
                updated = m.write_field(blob, spec, "1.2.4")
                self.assertEqual(m.read_field(updated, spec), "1.2.4")
                self.assertIn(b"9", updated)

    def test_json_updates_preserve_formatting_and_other_versions(self):
        cases = [
            (
                b'{ "version": "1.2.3", "permissions": ["tabs", "storage"] }\n',
                ["version"],
            ),
            (
                b'{"version":"9","packages":{"":{"version":"1.2.3"},"other":{"version":"9"}}}\n',
                ["packages", "", "version"],
            ),
            (
                b'{"items": [{"version": "9"}, {"version": "1.2.3"}]}\n',
                ["items", 1, "version"],
            ),
        ]
        for blob, keys in cases:
            with self.subTest(keys=keys):
                updated = m.write_field(
                    blob,
                    {"format": "json", "path": "manifest.json", "key": keys},
                    "1.2.4",
                )
                self.assertEqual(updated, blob.replace(b'"1.2.3"', b'"1.2.4"'))
        with self.assertRaises(m.PreparationError):
            m.write_field(
                b'{"version":"old","version":"1.2.3"}',
                {"format": "json", "path": "manifest.json", "key": ["version"]},
                "1.2.4",
            )

    def test_registry_auth_and_unverifiable_digest_are_not_absence(self):
        image = {"name": "base", "repository": "owner/image", "tag": "1.2.3"}
        with mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}):
            with mock.patch.object(
                m, "registry_json", side_effect=m.PreparationError("HTTP 403")
            ):
                with self.assertRaises(m.PreparationError):
                    m.image_digest(image)
            with mock.patch.object(
                m, "registry_json", side_effect=[{}, {"token": "registry-bearer"}]
            ), mock.patch.object(m, "registry_head_digest", return_value="unknown"):
                with self.assertRaisesRegex(m.PreparationError, "verifiable digest"):
                    m.image_digest(image)
            with mock.patch.object(
                m, "registry_json", side_effect=[{}, {"token": "registry-bearer"}]
            ), mock.patch.object(m, "registry_head_digest", return_value=None):
                self.assertIsNone(m.image_digest(image))

    def published_image_lookup(self, manifest_results):
        image = {"name": "base", "repository": "owner/image", "tag": "1.2.3"}
        results = iter(manifest_results)

        def lookup(req):
            if req.full_url.startswith("https://hub.docker.com/"):
                self.assertNotIn("/tags/", req.full_url)
                return io.BytesIO(b"{}")
            if req.full_url.startswith("https://auth.docker.io/token?"):
                return io.BytesIO(b'{"token":"registry-bearer"}')
            self.assertEqual(
                req.full_url,
                "https://registry-1.docker.io/v2/owner/image/manifests/1.2.3",
            )
            self.assertEqual(req.get_method(), "HEAD")
            value = next(results)
            if isinstance(value, Exception):
                raise value
            response = io.BytesIO(b"")
            response.status = value.get("status", 200)
            response.headers = value.get("headers", {})
            return response

        return image, lookup

    def manifest_error(self, status):
        return m.error.HTTPError(
            "https://registry-1.docker.io/v2/owner/image/manifests/1.2.3",
            status, "response omitted", {}, io.BytesIO(b"private-response-body"),
        )

    def test_published_image_verification_succeeds_immediately_without_wait(self):
        digest = "sha256:" + "a" * 64
        image, lookup = self.published_image_lookup([
            {"headers": {"Docker-Content-Digest": digest}},
        ])
        with mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
            m, "registry_open", side_effect=lookup
        ) as requested, mock.patch.object(time, "sleep") as sleep:
            self.assertEqual(m.verify_published_image(image), digest)
            self.assertEqual(requested.call_count, 3)
            sleep.assert_not_called()

    def test_published_image_verification_waits_for_manifest_404_then_succeeds(self):
        digest = "sha256:" + "b" * 64
        image, lookup = self.published_image_lookup([
            self.manifest_error(404), self.manifest_error(404),
            {"headers": {"Docker-Content-Digest": digest}},
        ])
        with mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
            m, "registry_open", side_effect=lookup
        ) as requested, mock.patch.object(time, "sleep") as sleep, mock.patch.object(
            m.sys, "stderr", new_callable=io.StringIO
        ) as diagnostic:
            self.assertEqual(m.verify_published_image(image), digest)
            self.assertEqual(requested.call_count, 9)
            self.assertEqual(sleep.call_args_list, [mock.call(5), mock.call(5)])
            self.assertIn("1/6", diagnostic.getvalue())
            self.assertIn("2/6", diagnostic.getvalue())
            self.assertNotIn("private-response-body", diagnostic.getvalue())

    def test_published_image_verification_stops_after_six_absent_results(self):
        image, lookup = self.published_image_lookup([self.manifest_error(404)] * 6)
        with mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
            m, "registry_open", side_effect=lookup
        ) as requested, mock.patch.object(time, "sleep") as sleep, mock.patch.object(
            m.sys, "stderr", new_callable=io.StringIO
        ):
            with self.assertRaisesRegex(m.PreparationError, "after 6 attempts"):
                m.verify_published_image(image)
            self.assertEqual(requested.call_count, 18)
            self.assertEqual(sleep.call_args_list, [mock.call(5)] * 5)

    def test_published_image_verification_never_retries_lookup_errors_or_invalid_digest(self):
        failures = [self.manifest_error(status) for status in (401, 403, 429, 500, 503)]
        failures.extend([
            m.error.URLError("timed out"), TimeoutError("timed out"), OSError("offline"),
            ValueError("private-malformed-header"),
            {"headers": {"Docker-Content-Digest": "sha256:invalid"}}, {},
            {"status": 201, "headers": {"Docker-Content-Digest": "sha256:" + "a" * 64}},
        ])
        for failure in failures:
            with self.subTest(failure=failure):
                image, lookup = self.published_image_lookup([failure])
                with mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
                    m, "registry_open", side_effect=lookup
                ) as requested, mock.patch.object(time, "sleep") as sleep:
                    with self.assertRaises(m.PreparationError):
                        m.verify_published_image(image)
                    self.assertEqual(requested.call_count, 3)
                    sleep.assert_not_called()
        with mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
            m, "registry_open", side_effect=self.manifest_error(404)
        ) as requested, mock.patch.object(time, "sleep") as sleep:
            with self.assertRaises(m.PreparationError):
                m.verify_published_image(image)
            requested.assert_called_once()
            sleep.assert_not_called()


    def test_ecr_published_image_verification_uses_bounded_absence_retry(self):
        image = {"name": "main", "registry": "ecr", "account": "123456789012",
                 "region": "ap-northeast-1", "repository": "app", "tag": "1.2.3"}
        absent = subprocess.CompletedProcess([], 1, b"", b"ImageNotFoundException")
        digest = "sha256:" + "d" * 64
        present = subprocess.CompletedProcess([], 0, json.dumps({
            "imageDetails": [{"imageDigest": digest}],
        }).encode(), b"")
        with mock.patch.object(m.subprocess, "run", side_effect=[absent, present]) as run, mock.patch.object(
            time, "sleep"
        ) as sleep:
            self.assertEqual(m.verify_published_image(image), digest)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0], run.call_args_list[1])
            sleep.assert_called_once_with(5)

    def test_image_verification_cli_preserves_single_lookup_and_fails_closed(self):
        image = {"name": "base", "repository": "owner/image", "tag": "1.2.3"}
        publication = {"images": [image]}
        for action, results, expected, calls in (
            ("image-state", [None], False, 1),
            ("image-verify", [None, "sha256:" + "c" * 64], True, 2),
            ("image-verify", [None] * 6, None, 6),
        ):
            with self.subTest(action=action, expected=expected), mock.patch.object(
                m.sys, "argv", ["release.py", action]
            ), mock.patch.dict(os.environ, {"GITHUB_REF": "refs/heads/main"}), mock.patch.object(
                m, "Git"
            ) as git, mock.patch.object(m, "GitHub") as gh, mock.patch.object(
                m, "checkout_plan", return_value={"publication": publication}
            ), mock.patch.object(m, "image_digest", side_effect=results) as digest, mock.patch.object(
                time, "sleep"
            ), mock.patch.object(m, "output") as output, mock.patch.object(
                m.sys, "stderr", new_callable=io.StringIO
            ):
                if expected is None:
                    with self.assertRaises(m.PreparationError):
                        m.main()
                    output.assert_not_called()
                else:
                    m.main()
                    self.assertEqual(output.call_args_list, [
                        mock.call("version_exists", str(expected).lower()),
                        mock.call("image_tag", "1.2.3"),
                    ])
                self.assertEqual(digest.call_count, calls)
                self.assertFalse(git.return_value.method_calls)
                self.assertFalse(gh.return_value.method_calls)


class DockerHubRegistryTest(unittest.TestCase):
    image = {"name": "main", "repository": "owner/image", "tag": "1.2.3"}
    digest = "sha256:" + "a" * 64
    hub_jwt = "private-hub-jwt"
    registry_token = "private-registry-bearer"
    pat = "private-personal-access-token"
    hub_repository = "https://hub.docker.com/v2/repositories/owner/image/"
    manifest_url = "https://registry-1.docker.io/v2/owner/image/manifests/1.2.3"
    media_types = {
        "application/vnd.docker.distribution.manifest.v2+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.oci.image.index.v1+json",
    }

    def response(self, payload=..., *, digest=None, status=200):
        response = io.BytesIO(json.dumps(payload).encode() if payload is not ... else b"")
        response.status = status
        response.headers = {"Docker-Content-Digest": digest} if digest is not None else {}
        return response

    def http_error(self, url, status):
        return m.error.HTTPError(
            url, status, "private-error-reason", {}, io.BytesIO(b"private-response-body")
        )

    def lookup(self, requests, *, registry_auth=..., repository_payload=..., manifest_results=None, failure_at=None):
        results = iter(manifest_results or [self.digest])

        def transport(req, **kwargs):
            # The old implementation calls urlopen directly; accepting its timeout
            # here keeps the stale-Hub regression meaningful before the fix.
            self.assertIn(kwargs, ({}, {"timeout": 30}))
            requests.append(req)
            url = req.full_url
            if failure_at is not None and failure_at[0] in url:
                raise failure_at[1]
            if url == "https://hub.docker.com/v2/auth/token":
                return self.response({"access_token": self.hub_jwt})
            if url == self.hub_repository:
                return self.response({} if repository_payload is ... else repository_payload)
            if "/tags/" in url:
                raise self.http_error(url, 404)
            if url.startswith("https://auth.docker.io/token?"):
                return self.response(
                    {"token": self.registry_token} if registry_auth is ... else registry_auth
                )
            self.assertEqual(url, self.manifest_url)
            self.assertEqual(req.get_method(), "HEAD")
            result = next(results)
            if isinstance(result, Exception):
                raise result
            return self.response(digest=result)

        return transport

    def test_registry_manifest_exists_even_when_hub_tag_metadata_is_missing(self):
        requests = []
        transport = self.lookup(requests)
        with mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
            m, "registry_open", side_effect=transport, create=True
        ), mock.patch.object(m.request, "urlopen", side_effect=transport):
            self.assertEqual(m.image_digest(self.image), self.digest)
        self.assertEqual([req.full_url for req in requests if "/tags/" in req.full_url], [])
        self.assertEqual(requests[-1].full_url, self.manifest_url)

    def test_registry_anonymous_and_pat_auth_use_separate_hosts_and_tokens(self):
        for pat in ("", self.pat):
            for field in ("token", "access_token"):
                with self.subTest(authenticated=bool(pat), token_field=field):
                    requests = []
                    transport = self.lookup(requests, registry_auth={field: self.registry_token})
                    with mock.patch.dict(os.environ, {
                        "DOCKERHUB_TOKEN": pat, "DOCKERHUB_USERNAME": "owner",
                    }), mock.patch.object(m, "registry_open", side_effect=transport):
                        self.assertEqual(m.image_digest(self.image), self.digest)
                    by_host = {}
                    for req in requests:
                        by_host.setdefault(m.parse.urlsplit(req.full_url).hostname, []).append(req)
                        self.assertNotIn(self.pat, req.full_url)
                        self.assertNotIn(self.hub_jwt, req.full_url)
                        self.assertNotIn(self.registry_token, req.full_url)
                    hub = by_host["hub.docker.com"]
                    if pat:
                        self.assertEqual(len(hub), 2)
                        self.assertEqual(hub[0].full_url, "https://hub.docker.com/v2/auth/token")
                        self.assertEqual(hub[0].get_method(), "POST")
                        self.assertEqual(json.loads(hub[0].data), {"identifier": "owner", "secret": pat})
                        self.assertIsNone(hub[0].get_header("Authorization"))
                        self.assertEqual(hub[1].get_header("Authorization"), "Bearer " + self.hub_jwt)
                    else:
                        self.assertEqual(len(hub), 1)
                        self.assertIsNone(hub[0].get_header("Authorization"))
                    self.assertEqual(hub[-1].full_url, self.hub_repository)
                    auth, = by_host["auth.docker.io"]
                    self.assertEqual(auth.get_method(), "GET")
                    self.assertIsNone(auth.data)
                    url = m.parse.urlsplit(auth.full_url)
                    self.assertEqual((url.scheme, url.netloc, url.path), ("https", "auth.docker.io", "/token"))
                    self.assertEqual(m.parse.parse_qs(url.query), {
                        "service": ["registry.docker.io"], "scope": ["repository:owner/image:pull"],
                    })
                    basic = "Basic " + base64.b64encode(("owner:" + pat).encode()).decode() if pat else None
                    self.assertEqual(auth.get_header("Authorization"), basic)
                    head, = by_host["registry-1.docker.io"]
                    self.assertEqual(head.get_header("Authorization"), "Bearer " + self.registry_token)
                    self.assertEqual({v.strip() for v in head.get_header("Accept").split(",")}, self.media_types)
                    self.assertIsNone(head.data)

    def test_registry_repository_404_is_an_error_but_manifest_404_is_absent(self):
        for target, absent in ((self.hub_repository, False), (self.manifest_url, True)):
            requests = []
            error = self.http_error(target, 404)
            transport = self.lookup(requests, failure_at=(target, error))
            with self.subTest(target=target), mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
                m, "registry_open", side_effect=transport
            ):
                if absent:
                    self.assertIsNone(m.image_digest(self.image))
                else:
                    with self.assertRaises(m.PreparationError):
                        m.image_digest(self.image)
                    self.assertEqual(len(requests), 1)

    def test_registry_repository_guard_rejects_non_object_responses(self):
        for payload in (None, [], "bad-repository"):
            requests = []
            transport = self.lookup(requests, repository_payload=payload)
            with self.subTest(payload=payload), mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
                m, "registry_open", side_effect=transport
            ):
                with self.assertRaises(m.PreparationError):
                    m.image_digest(self.image)
                self.assertEqual(len(requests), 1)

    def test_registry_auth_errors_and_bad_tokens_never_fall_back_to_anonymous(self):
        failures = [self.http_error("https://auth.docker.io/token", status) for status in (401, 403, 404, 429, 500, 503)]
        failures.extend([m.error.URLError("offline"), TimeoutError("timed out"), OSError("offline")])
        for target, expected_requests in (("https://hub.docker.com/v2/auth/token", 1), ("https://auth.docker.io/token?", 3)):
            for failure in failures:
                requests = []
                transport = self.lookup(requests, failure_at=(target, failure))
                with self.subTest(target=target, failure=type(failure).__name__), mock.patch.dict(os.environ, {
                    "DOCKERHUB_TOKEN": self.pat, "DOCKERHUB_USERNAME": "owner",
                }), mock.patch.object(m, "registry_open", side_effect=transport), mock.patch.object(time, "sleep") as sleep:
                    with self.assertRaises(m.PreparationError):
                        m.verify_published_image(self.image)
                    self.assertEqual(len(requests), expected_requests)
                    if expected_requests == 3:
                        self.assertTrue(requests[-1].get_header("Authorization").startswith("Basic "))
                    sleep.assert_not_called()
        for payload in (None, {}, {"token": ""}, {"token": 123}, {"access_token": ""}, [], "bad-token"):
            requests = []
            transport = self.lookup(requests, registry_auth=payload)
            with self.subTest(payload=payload), mock.patch.dict(os.environ, {"DOCKERHUB_TOKEN": ""}), mock.patch.object(
                m, "registry_open", side_effect=transport
            ):
                with self.assertRaises(m.PreparationError):
                    m.image_digest(self.image)
                self.assertEqual(len(requests), 2)

    def test_registry_manifest_failure_diagnostics_exclude_secrets_and_response_body(self):
        errors = [self.http_error(self.manifest_url, status) for status in (401, 403, 429, 500, 503)]
        errors.append(self.http_error(self.manifest_url, 404))
        for error in errors:
            requests = []
            results = [error] * 6 if error.code == 404 else [error]
            transport = self.lookup(requests, manifest_results=results)
            with self.subTest(status=error.code), mock.patch.dict(os.environ, {
                "DOCKERHUB_TOKEN": self.pat, "DOCKERHUB_USERNAME": "owner",
            }), mock.patch.object(m, "registry_open", side_effect=transport), mock.patch.object(
                time, "sleep"
            ), mock.patch.object(m.sys, "stdout", new_callable=io.StringIO) as stdout, mock.patch.object(
                m.sys, "stderr", new_callable=io.StringIO
            ) as stderr:
                with self.assertRaises(m.PreparationError) as raised:
                    m.verify_published_image(self.image)
                diagnostic = str(raised.exception) + stdout.getvalue() + stderr.getvalue()
                for secret in (self.pat, self.hub_jwt, self.registry_token, "private-response-body", "private-error-reason"):
                    self.assertNotIn(secret, diagnostic)

    def test_registry_open_rejects_redirects_before_forwarding_credentials(self):
        forwarded = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/redirect/"):
                    self.send_response(int(self.path.rsplit("/", 1)[-1]))
                    self.send_header("Location", "/sink")
                    self.end_headers()
                else:
                    forwarded.append(self.headers.get("Authorization"))
                    self.send_response(200)
                    self.end_headers()

            do_HEAD = do_GET

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            for status in (301, 302, 303, 307, 308):
                for method, authorization in (("GET", "Basic private-credential"), ("HEAD", "Bearer private-token")):
                    with self.subTest(status=status, method=method):
                        url = f"http://127.0.0.1:{server.server_port}/redirect/{status}"
                        req = m.request.Request(url, headers={"Authorization": authorization}, method=method)
                        with self.assertRaises(m.error.HTTPError) as raised:
                            m.registry_open(req)
                        self.assertEqual(raised.exception.code, status)
                        raised.exception.close()
                        self.assertEqual(forwarded, [])
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


if __name__ == "__main__":
    unittest.main()
