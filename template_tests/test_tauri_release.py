import json
import os
import sys
import unittest
from pathlib import Path
from zipfile import ZipFile

import yaml

from template_tests import test_template


NOTES = "## What's Changed\n\n**Full Changelog**: https://github.example/owner/project/commits/0.1.0\n"


FAKE_PYTHON = '''
import io
import json
import os
import runpy
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib import error, request
from urllib.parse import parse_qs, urlsplit

path = Path(os.environ["FAKE_GITHUB_STATE"])

def transport(req, *, timeout):
    state = json.loads(path.read_text())
    url = urlsplit(req.full_url)
    prefix = "/repos/owner/project"
    assert req.method == "GET" and url.path.startswith(prefix)
    endpoint = url.path.removeprefix(prefix)
    page = parse_qs(url.query).get("page", [None])[0]
    key = endpoint if page is None else f"{endpoint}?page={page}"
    state["calls"].append(["read", key])
    failures = state.get("read_failures", {}).get(key, [])
    status = failures.pop(0) if failures else 200
    path.write_text(json.dumps(state))
    if status == "timeout":
        raise error.URLError(TimeoutError())
    if status != 200:
        raise error.HTTPError(req.full_url, status, "", {}, None)

    releases = state["releases"]
    headers = {}
    if endpoint.startswith("/releases/tags/"):
        if state.get("tag_transport_failure"):
            raise error.URLError(OSError())
        payload = next((r for r in releases if not r["draft"] and
                        r["tag_name"] == endpoint.rsplit("/", 1)[-1]), None)
        status = state.get("tag_status", 200 if payload else 404)
        if status != 200:
            raise error.HTTPError(req.full_url, status, "", {}, None)
    elif endpoint == "/releases":
        if state.get("list_failure"):
            raise error.HTTPError(req.full_url, 500, "", {}, None)
        if page == "1":
            headers["Link"] = f'<{req.full_url[:-1]}2>; rel="next"'
            payload = [{"id": 9, "tag_name": "older", "draft": False, "assets": []}]
        else:
            assert page == "2"
            payload = [] if state.get("hide_created") and state.get("created") else releases
    elif endpoint.startswith("/git/ref/tags/"):
        if state.get("missing_remote_tag"):
            raise error.HTTPError(req.full_url, 404, "", {}, None)
        ref = "refs/tags/0.1.0"
        sha = subprocess.check_output(["git", "rev-parse", ref], text=True).strip()
        payload = {"ref": ref, "object": {"sha": sha}}
    else:
        release_id = int(endpoint.rsplit("/", 1)[-1])
        release = next(r for r in releases if r["id"] == release_id)
        overrides = state.get("get_response", {})
        if not release["draft"]:
            overrides = {**overrides, **state.get("published_get_response", {})}
        payload = {**release, **overrides}
    response = io.BytesIO(json.dumps(payload).encode())
    response.status = 200
    response.headers = headers
    return response

if sys.argv[1:3] == ["-I", ".github/scripts/tauri-updater.py"]:
    # This shell fixture supplies a complete signed draft. Test the real identity
    # guard here and the transport and signatures in TauriUpdaterPublicationTest.
    assert sys.argv[3] in ("draft", "verify-draft")
    updater = runpy.run_path(sys.argv[2])["ReleaseUpdater"]
    updater.validate_release(SimpleNamespace(tag=os.environ["TAG"]), json.loads(Path(sys.argv[4]).read_text()), draft=True)
    sys.exit()

if sys.argv[1:4] == ["-I", ".github/scripts/release.py", "read-api"]:
    request.build_opener = lambda *handlers: SimpleNamespace(open=transport)
    time.sleep = lambda _: None
    sys.argv = sys.argv[2:]
    runpy.run_path(sys.argv[0], run_name="__main__")
    sys.exit()

if sys.argv[1:4] == ["-I", ".github/scripts/release.py", "verify-uploads"]:
    # This fixture models releases made before tags carried artifact digests.
    sys.exit()

if sys.argv[1:] != ["-I", ".github/scripts/release.py", "notes"]:
    raise SystemExit("Unexpected Python command")
state = json.loads(path.read_text())
state["notes_attempts"] = state.get("notes_attempts", 0) + 1
failed = state.pop("fail_notes", False)
path.write_text(json.dumps(state))
if failed:
    raise SystemExit("Could not generate notes")
sys.stdout.write(os.environ["TEST_RELEASE_NOTES"])
'''


FAKE_GITHUB = '''
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

path = Path(os.environ["FAKE_GITHUB_STATE"])
state = json.loads(path.read_text())
args = sys.argv[1:]
state["calls"].append([Path(sys.argv[0]).name, *args])

def finish(value=None, code=0):
    path.write_text(json.dumps(state))
    if value is not None:
        print(json.dumps(value))
    sys.exit(code)

def reject(message):
    print(message, file=sys.stderr)
    finish(code=1)

def release_for_tag(tag):
    return next((r for r in state["releases"] if r["tag_name"] == tag), None)

if args[0] == "api":
    endpoint = next(a for a in args[1:] if a.startswith(("/repos/", "https://")))
    method = args[args.index("--method") + 1]
    fields = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a in ("-f", "-F"))
    if endpoint.endswith("/releases") and method == "POST":
        if release_for_tag(fields["tag_name"]) is not None:
            reject("A draft already exists for this tag")
        if fields.get("draft") != "true" or fields.get("make_latest") != "false":
            reject("Release must be created as a non-latest draft")
        release = {"id": 41, "tag_name": fields["tag_name"], "draft": True,
                   "prerelease": fields["prerelease"] == "true", "assets": [],
                   "upload_url": "https://uploads.github.example/repos/owner/project/releases/41/assets{?name,label}"}
        state["releases"].append(release)
        state["created"] = True
        if state.pop("fail_create_response", False):
            reject("Draft created but the response was lost")
        finish({**release, **state.get("create_response", {})})
    if "/releases/assets/" in endpoint and method == "DELETE":
        asset_id = int(endpoint.rsplit("/", 1)[-1])
        for release in state["releases"]:
            for asset in release["assets"]:
                if asset["id"] == asset_id:
                    if not release["draft"] or (asset["state"] == "uploaded" and
                                                isinstance(asset["size"], int) and asset["size"] > 0):
                        reject("Only incomplete draft assets may be deleted")
                    release["assets"].remove(asset)
                    finish()
        reject("Unknown asset ID")
    if endpoint.startswith("https://uploads.github.example/"):
        url = urlparse(endpoint)
        release_id = int(url.path.split("/")[-2])
        release = next(r for r in state["releases"] if r["id"] == release_id)
        asset_path = Path(args[args.index("--input") + 1])
        content_type = "application/octet-stream" if asset_path.suffix == ".AppImage" else "application/zip"
        if method != "POST" or not release["draft"] or "Content-Type: " + content_type not in args:
            reject("Invalid draft distribution upload")
        asset_name = parse_qs(url.query)["name"][0]
        if not asset_path.is_file() or asset_path.name != asset_name:
            reject("Missing local asset or invalid name query")
        if any(a["name"] == asset_name for a in release["assets"]):
            reject("Asset name already exists")
        asset = {"id": 100 + state.setdefault("upload_count", 0), "name": asset_name,
                 "state": "uploaded", "size": asset_path.stat().st_size}
        state["upload_count"] += 1
        uploaded = sum(a["state"] == "uploaded" for a in release["assets"])
        if state.get("fail_upload_after") == uploaded:
            state.pop("fail_upload_after")
            release["assets"].append({**asset, "state": "starter", "size": 0})
            reject("Upload interrupted")
        release["assets"].append(asset)
        finish(asset)
    release_id = int(endpoint.rsplit("/", 1)[-1])
    release = next((r for r in state["releases"] if r["id"] == release_id), None)
    if release is None:
        reject("Unknown release ID")
    if method == "PATCH":
        if fields.get("draft") != "false" or fields.get("make_latest") != "false":
            reject("Publication must explicitly avoid Latest")
        if not all(any(a["name"] == name and a["state"] == "uploaded" and a["size"] > 0
                       for a in release["assets"]) for name in state["expected_assets"]):
            reject("Cannot publish incomplete assets")
        note_path = fields.get("body", "")
        if not note_path.startswith("@"):
            reject("Expected a release notes file")
        release["body"] = Path(note_path[1:]).read_text()
        release["draft"] = False
        release["prerelease"] = fields.get("prerelease") == "true"
        if state.pop("fail_publish_response", False):
            reject("Publication succeeded but the response was lost")
    finish(release)

reject("Unexpected GitHub command: " + repr(args))
'''


class TauriReleaseFixture(unittest.TestCase):
    platforms = ("windows-x64", "windows-arm64", "macos-arm64")
    package = "project-0.1.0-linux-x86_64.AppImage"

    def setUp(self) -> None:
        self.harness = test_template.TemplateTest()
        self.addCleanup(self.harness.doCleanups)
        copied, self.project = self.harness.copy_template(
            "use_tauri=true", "release_type=tauri",
        )
        self.assertEqual(copied.returncode, 0, copied.stdout)
        workflow_path = self.project / ".github/workflows/tauri-build.yml"
        self.jobs = yaml.safe_load(workflow_path.read_text())["jobs"]
        self.harness.commit_repository(self.project, "Release source")
        origin = self.project.parent / "origin.git"
        for args in (
            ["git", "tag", "0.1.0"],
            ["git", "init", "--bare", str(origin)],
            ["git", "remote", "add", "origin", str(origin)],
        ):
            result = self.harness.run_process(args, self.project)
            self.assertEqual(result.returncode, 0, result.stdout)
        mock_bin = self.project.parent / "mock-bin"
        mock_bin.mkdir()
        for command, script in (("gh", FAKE_GITHUB), ("python3", FAKE_PYTHON), ("python", FAKE_PYTHON)):
            mock = mock_bin / command
            mock.write_text(f"#!{sys.executable}\n" + script)
            mock.chmod(0o755)
        self.asset_names = [
            f"project-0.1.0-{platform}.zip" for platform in self.platforms
        ]
        self.output = self.project.parent / "state-output.txt"
        self.state_path = self.project.parent / "github-state.json"
        self.write_state(releases=[])
        self.env = {
            **os.environ,
            "PATH": f"{mock_bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_GITHUB_STATE": str(self.state_path),
            "TEST_RELEASE_NOTES": NOTES,
            "GITHUB_API_URL": "https://api.github.example",
            "GITHUB_REPOSITORY": "owner/project",
            "GITHUB_OUTPUT": str(self.output),
            "GH_TOKEN": "test-token",
            "TAG": "0.1.0",
            "ZIP_PREFIX": "project-0.1.0",
            "IS_PRERELEASE": "false",
            "INSPECT_DRAFT_RELEASES": "true",
            "RUNNER_TEMP": str(self.project.parent),
        }
        inspect_step = next(
            step for step in self.jobs["preflight"]["steps"]
            if step.get("name") == "Inspect release state"
        )
        self.env["RELEASE_ASSET_NAMES"] = inspect_step["env"]["RELEASE_ASSET_NAMES"].replace(
            "${{ steps.metadata.outputs.zip_prefix }}", self.env["ZIP_PREFIX"],
        )
        self.plan_path = self.project.parent / "release-plan.json"
        self.plan_path.write_text(json.dumps({"publication": {"is_prerelease": False}}))
        self.env["RELEASE_PLAN_OUTPUT"] = str(self.plan_path)
        self.asset_dir = self.project.parent / "release-assets"
        self.asset_dir.mkdir()
        for name in self.asset_names:
            with ZipFile(self.asset_dir / name, "w") as archive:
                archive.writestr("application", b"test application")

    def write_state(self, **values: object) -> None:
        self.state_path.write_text(json.dumps({
            "calls": [], "expected_assets": self.asset_names, **values,
        }))

    def state(self) -> dict:
        return json.loads(self.state_path.read_text())

    def release(self, count: int | None = None, *, draft: bool = True) -> dict:
        return {
            "id": 41, "tag_name": "0.1.0", "draft": draft, "prerelease": self.env["IS_PRERELEASE"] == "true",
            "upload_url": "https://uploads.github.example/repos/owner/project/releases/41/assets{?name,label}",
            "assets": [
                {"id": 10 + i, "name": name, "state": "uploaded", "size": 100}
                for i, name in enumerate(self.asset_names[:count])
            ],
        }

    def run_step(self, name: str, **env: str):
        self.output.unlink(missing_ok=True)
        return self.harness.run_process(
            ["bash", "-e"], self.project, env={**self.env, **env},
            script=self.harness.workflow_step_script(self.project, "tauri-build.yml", name),
        )

    def api_calls(self, method: str) -> list[list[str]]:
        return [c for c in self.state()["calls"] if "--method" in c
                and c[c.index("--method") + 1] == method]

    def uploads(self) -> list[list[str]]:
        return [c for c in self.api_calls("POST") if "--input" in c]

    def inspect(self) -> dict[str, str]:
        result = self.run_step("Inspect release state")
        self.assertEqual(result.returncode, 0, result.stdout)
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def assert_published(self, *, prerelease: bool = True) -> None:
        releases = self.state()["releases"]
        self.assertEqual(len(releases), 1)
        self.assertFalse(releases[0]["draft"])
        self.assertEqual(releases[0]["prerelease"], prerelease)
        self.assertEqual(releases[0]["body"], NOTES)
        self.assertEqual(
            {a["name"] for a in releases[0]["assets"]}, set(self.asset_names)
        )
        self.assertTrue(all(
            a["state"] == "uploaded" and a["size"] > 0 for a in releases[0]["assets"]
        ))


class UnsignedTauriReleaseFixture(TauriReleaseFixture):
    # Exercise publication and recovery with the unsigned four-platform set.
    # The signed upload, re-use and promotion paths have separate Minisign fixtures.
    def setUp(self):
        super().setUp()
        self.env["IS_PRERELEASE"] = "true"
        self.plan_path.write_text(json.dumps({"publication": {"is_prerelease": True}}))
        self.asset_names.insert(0, self.package)
        (self.asset_dir / self.package).write_bytes(b"AppImage")
        self.write_state(releases=[])


class TauriReleaseTest(UnsignedTauriReleaseFixture):
    def test_inspection_finds_partial_and_complete_drafts(self) -> None:
        for count in range(len(self.asset_names) + 1):
            with self.subTest(asset_count=count):
                self.write_state(releases=[self.release(count)])
                outputs = self.inspect()
                self.assertEqual(outputs["release_exists"], "true")
                self.assertEqual(outputs["release_is_draft"], "true")
                self.assertEqual(outputs["release_asset_exists"], str(count == len(self.asset_names)).lower())

    def test_partial_draft_uploads_only_missing_or_failed_assets(self) -> None:
        release = self.release(1)
        release["assets"].append({
            "id": 11, "name": self.asset_names[1], "state": "starter", "size": 0,
        })
        self.write_state(releases=[release])
        result = self.run_step("Create GitHub Release")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_published()
        uploads = self.uploads()
        self.assertEqual([Path(c[c.index("--input") + 1]).name for c in uploads], self.asset_names[1:])
        self.assertEqual(self.state()["releases"][0]["assets"][0], release["assets"][0])
        self.assertEqual([c[-1] for c in self.api_calls("DELETE")], [
            "/repos/owner/project/releases/assets/11",
        ])
        self.assertFalse(any("tag_name=" + self.env["TAG"] in c for c in self.api_calls("POST")))

    def test_complete_draft_skips_build_and_is_published(self) -> None:
        self.write_state(releases=[self.release()])
        outputs = self.inspect()
        decision = self.run_step(
            "Decide whether to build", TAG_EXISTS=outputs["tag_exists"],
            RELEASE_ASSET_EXISTS=outputs["release_asset_exists"],
        )
        self.assertEqual(decision.returncode, 0, decision.stdout)
        self.assertEqual(self.output.read_text(), "needs_build=false\nneeds_artifacts=false\n")
        for name in self.asset_names:
            (self.project.parent / "release-assets" / name).unlink()
        result = self.run_step("Create GitHub Release")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_published()
        self.assertEqual(self.uploads(), [])

    def test_complete_published_release_rerun_skips_build_and_preserves_assets(self) -> None:
        release = self.release(draft=False)
        self.write_state(releases=[release])
        outputs = self.inspect()
        decision = self.run_step(
            "Decide whether to build", TAG_EXISTS=outputs["tag_exists"],
            RELEASE_ASSET_EXISTS=outputs["release_asset_exists"],
        )
        self.assertEqual(decision.returncode, 0, decision.stdout)
        self.assertEqual(self.output.read_text(), "needs_build=false\nneeds_artifacts=false\n")
        for name in self.asset_names:
            (self.project.parent / "release-assets" / name).unlink()
        result = self.run_step("Create GitHub Release")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.state()["releases"], [release])
        self.assertFalse(any("--method" in c for c in self.state()["calls"]))

    def test_public_classification_is_checked_before_reuse_or_mutation(self) -> None:
        for expected in (False, True):
            self.plan_path.write_text(json.dumps({"publication": {"is_prerelease": expected}}))
            for metadata in ({}, {"prerelease": not expected}, *(
                {"prerelease": value} for value in (None, "false", "true", 0, 1)
            )):
                for step in ("Inspect release state", "Create GitHub Release"):
                    with self.subTest(expected=expected, metadata=metadata, step=step):
                        release = self.release(draft=False)
                        release.pop("prerelease")
                        release.update(metadata)
                        self.write_state(releases=[release])
                        result = self.run_step(step, IS_PRERELEASE=str(expected).lower())
                        self.assertNotEqual(result.returncode, 0, result.stdout)
                        self.assertIn("classification differs from publication plan", result.stdout)
                        self.assertEqual(self.state()["releases"], [release])
                        self.assertFalse(any("--method" in c for c in self.state()["calls"]))
                        self.assertFalse(self.output.exists())

    def set_classification(self, expected):
        self.env["IS_PRERELEASE"] = str(expected).lower()
        self.plan_path.write_text(json.dumps({"publication": {"is_prerelease": expected}}))
        del self.asset_names[4:]
        if not expected:
            macos = "project-0.1.0-darwin-aarch64.app.tar.gz"
            self.asset_names.extend([self.package + ".sig", macos, macos + ".sig", "latest.json"])

    def test_matching_public_classification_preserves_completed_assets(self) -> None:
        for expected in (False, True):
            with self.subTest(expected=expected):
                self.set_classification(expected)
                release = {**self.release(draft=False), "prerelease": expected}
                self.write_state(releases=[release])
                self.assertEqual(self.inspect()["release_asset_exists"], "true")
                result = self.run_step("Create GitHub Release", IS_PRERELEASE=str(expected).lower())
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.state()["releases"], [release])
                self.assertFalse(any("--method" in c for c in self.state()["calls"]))

    def test_draft_classification_is_corrected_on_completion(self) -> None:
        for expected in (False, True):
            self.set_classification(expected)
            counts = (1, len(self.asset_names)) if expected else (len(self.asset_names),)
            for count in counts:
                with self.subTest(expected=expected, assets=count):
                    release = {**self.release(count), "prerelease": not expected}
                    self.write_state(releases=[release])
                    self.assertEqual(self.inspect()["release_is_draft"], "true")
                    result = self.run_step("Create GitHub Release", IS_PRERELEASE=str(expected).lower())
                    self.assertEqual(result.returncode, 0, result.stdout)
                    self.assert_published(prerelease=expected)
                    self.assertEqual(self.state()["releases"][0]["assets"][:count], release["assets"])

    def test_invalid_publication_classification_blocks_public_reuse(self) -> None:
        for value in (None, "false", "true", 0, 1):
            with self.subTest(value=value):
                self.plan_path.write_text(json.dumps({"publication": {"is_prerelease": value}}))
                release = self.release(draft=False)
                self.write_state(releases=[release])
                result = self.run_step("Inspect release state")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse(self.output.exists())
                self.assertEqual(self.state()["releases"], [release])
                self.assertFalse(any("--method" in c for c in self.state()["calls"]))

    def test_uploaded_asset_with_invalid_size_is_replaced(self) -> None:
        for size in (0, "100"):
            with self.subTest(size=size):
                release = self.release()
                release["assets"][1]["size"] = size
                self.write_state(releases=[release])
                self.assertEqual(self.inspect()["release_asset_exists"], "false")
                result = self.run_step("Create GitHub Release")
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assert_published()
                uploads = self.uploads()
                self.assertEqual([Path(c[c.index("--input") + 1]).name for c in uploads], [self.asset_names[1]])

    def test_new_release_and_rerun_are_idempotent(self) -> None:
        self.assertEqual(self.inspect()["release_exists"], "false")
        first = self.run_step("Create GitHub Release")
        self.assertEqual(first.returncode, 0, first.stdout)
        self.assert_published()
        self.assertEqual(len(self.api_calls("POST")), 1 + len(self.asset_names))
        self.assertEqual(len(self.uploads()), len(self.asset_names))
        creation = self.api_calls("POST")[0]
        self.assertIn("draft=true", creation)
        self.assertIn("tag_name=" + self.env["TAG"], creation)
        self.assertIn("make_latest=false", creation)
        self.assertIn("name=" + self.env["TAG"], creation)
        second = self.run_step("Create GitHub Release")
        self.assertEqual(second.returncode, 0, second.stdout)
        self.assert_published()
        self.assertEqual(len([c for c in self.state()["calls"] if "PATCH" in c]), 1)

    def test_created_draft_need_not_be_visible_in_listing(self) -> None:
        self.write_state(releases=[], hide_created=True)
        result = self.run_step("Create GitHub Release")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_published()
        listings = [c[-1] for c in self.state()["calls"] if c[-1].startswith("/releases?page=")]
        self.assertEqual(listings, ["/releases?page=1", "/releases?page=2"])

    def test_published_release_is_read_back_before_succeeding(self) -> None:
        for response in ({"draft": True}, {"assets": []}, {"prerelease": False}):
            with self.subTest(response=response):
                self.write_state(releases=[], published_get_response=response)
                result = self.run_step("Create GitHub Release")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("is not published with all required Tauri assets", result.stdout)
                self.assertEqual(len(self.api_calls("PATCH")), 1)

    def test_invalid_creation_metadata_blocks_upload_and_publication(self) -> None:
        for response in (
            {"id": None}, {"id": "41"}, {"id": 0}, {"id": -1}, {"id": 1.5},
            {"tag_name": "other"}, {"draft": False}, {"draft": "true"},
            {"prerelease": False}, {"assets": None}, {"upload_url": None},
        ):
            with self.subTest(response=response):
                self.write_state(releases=[], create_response=response)
                result = self.run_step("Create GitHub Release")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(len(self.api_calls("POST")), 1)
                self.assertEqual(self.api_calls("DELETE"), [])
                self.assertEqual(self.api_calls("PATCH"), [])
                self.assertTrue(self.state()["releases"][0]["draft"])

    def test_invalid_incomplete_asset_id_blocks_replacement(self) -> None:
        for asset_id in (None, "11", 0, -1, 1.5):
            with self.subTest(asset_id=asset_id):
                release = self.release()
                release["assets"][1].update(id=asset_id, state="starter", size=0)
                self.write_state(releases=[release])
                result = self.run_step("Create GitHub Release")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("Invalid release asset ID", result.stdout)
                self.assertFalse(any("--method" in c for c in self.state()["calls"]))

    def test_final_id_tag_draft_and_asset_checks_block_publication(self) -> None:
        for response in (
            {"id": 42}, {"tag_name": "other"}, {"draft": False}, {"assets": []},
            {"assets": [{**a, "size": 0} for a in self.release()["assets"]]},
        ):
            with self.subTest(response=response):
                self.write_state(releases=[], hide_created=True, get_response=response)
                result = self.run_step("Create GitHub Release")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("not ready for publication", result.stdout)
                self.assertEqual(len(self.uploads()), len(self.asset_names))
                self.assertEqual(self.api_calls("PATCH"), [])
                self.assertTrue(self.state()["releases"][0]["draft"])

    def test_new_release_requires_matching_existing_git_tag(self) -> None:
        deleted = self.harness.run_process(["git", "tag", "-d", "0.1.0"], self.project)
        self.assertEqual(deleted.returncode, 0, deleted.stdout)
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("must exist", result.stdout)
        self.assertFalse(any("--method" in c for c in self.state()["calls"]))
        committed = self.harness.run_process(
            ["git", "commit", "--allow-empty", "-m", "Next source"], self.project,
        )
        self.assertEqual(committed.returncode, 0, committed.stdout)
        tagged = self.harness.run_process(["git", "tag", "0.1.0", "HEAD^"], self.project)
        self.assertEqual(tagged.returncode, 0, tagged.stdout)
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("already points to", result.stdout)
        self.assertFalse(any("--method" in c for c in self.state()["calls"]))

    def test_stale_local_tag_does_not_allow_creation_without_remote_tag(self) -> None:
        self.write_state(releases=[], missing_remote_tag=True)
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("HTTP 404", result.stdout)
        self.assertFalse(any("--method" in c for c in self.state()["calls"]))

    def test_rerun_recovers_after_upload_interruption(self) -> None:
        self.write_state(releases=[], fail_upload_after=1)
        failed = self.run_step("Create GitHub Release")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Upload interrupted", failed.stdout)
        self.assertTrue(self.state()["releases"][0]["draft"])
        self.assertFalse(any("PATCH" in c for c in self.state()["calls"]))
        self.assertEqual(self.inspect()["release_asset_exists"], "false")
        recovered = self.run_step("Create GitHub Release")
        self.assertEqual(recovered.returncode, 0, recovered.stdout)
        self.assert_published()
        uploads = self.uploads()
        self.assertEqual(sum(Path(c[c.index("--input") + 1]).name == self.asset_names[0] for c in uploads), 1)

    def test_rerun_recovers_after_draft_creation_response_failure(self) -> None:
        self.write_state(releases=[], fail_create_response=True)
        failed = self.run_step("Create GitHub Release")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Draft created but the response was lost", failed.stdout)
        self.assertTrue(self.state()["releases"][0]["draft"])
        self.assertEqual(self.state()["releases"][0]["assets"], [])
        recovered = self.run_step("Create GitHub Release")
        self.assertEqual(recovered.returncode, 0, recovered.stdout)
        self.assert_published()
        self.assertEqual(sum(
            "tag_name=" + self.env["TAG"] in c for c in self.api_calls("POST")
        ), 1)

    def test_rerun_recovers_after_publication_response_failure(self) -> None:
        self.write_state(releases=[], fail_publish_response=True)
        failed = self.run_step("Create GitHub Release")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("response was lost", failed.stdout)
        self.assert_published()
        self.assertEqual(self.inspect()["release_asset_exists"], "true")
        recovered = self.run_step("Create GitHub Release")
        self.assertEqual(recovered.returncode, 0, recovered.stdout)
        self.assertEqual(len([c for c in self.state()["calls"] if "PATCH" in c]), 1)
        self.assertEqual(self.state()["notes_attempts"], 1)

    def test_rerun_after_notes_failure_retains_all_uploaded_assets(self) -> None:
        self.write_state(releases=[], fail_notes=True)
        failed = self.run_step("Create GitHub Release")
        self.assertNotEqual(failed.returncode, 0, failed.stdout)
        self.assertIn("Could not generate notes", failed.stdout)
        self.assertTrue(self.state()["releases"][0]["draft"])
        uploads = self.uploads()
        self.assertEqual(len(uploads), len(self.asset_names))
        self.assertEqual(self.api_calls("PATCH"), [])
        recovered = self.run_step("Create GitHub Release")
        self.assertEqual(recovered.returncode, 0, recovered.stdout)
        self.assert_published()
        self.assertEqual(self.uploads(), uploads)
        self.assertEqual(self.state()["notes_attempts"], 2)

    def test_published_missing_assets_is_rejected(self) -> None:
        self.write_state(releases=[self.release(2, draft=False)])
        self.assertEqual(self.inspect()["release_asset_exists"], "false")
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing", result.stdout)
        self.assertFalse(any("--method" in c for c in self.state()["calls"]))

    def test_published_release_with_duplicate_draft_blocks_mutations(self) -> None:
        self.write_state(releases=[
            self.release(draft=False), {**self.release(1), "id": 42},
        ])
        for step in ("Inspect release state", "Create GitHub Release"):
            with self.subTest(step=step):
                result = self.run_step(step)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("Multiple GitHub Releases match the tag", result.stdout)
                self.assertFalse(self.output.exists())
                self.assertFalse(any("--method" in c
                                     for c in self.state()["calls"]))

    def test_published_release_listing_failure_blocks_mutations(self) -> None:
        self.write_state(releases=[self.release(draft=False)], list_failure=True)
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Could not inspect draft GitHub Releases", result.stdout)
        self.assertFalse(any("--method" in c
                             for c in self.state()["calls"]))

    def test_read_retry_resumes_at_the_failed_page_and_verifies_the_draft(self) -> None:
        self.write_state(
            releases=[self.release()],
            read_failures={
                "/releases/tags/0.1.0": [502],
                "/releases?page=2": [504, "timeout"],
                "/releases/41": [503, 200, 504],
            },
        )
        result = self.run_step("Create GitHub Release")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_published()
        self.assertEqual(
            [c[-1] for c in self.state()["calls"] if c[0] == "read"],
            [
                "/releases/tags/0.1.0", "/releases/tags/0.1.0",
                "/releases?page=1", "/releases?page=2",
                "/releases?page=2", "/releases?page=2",
                "/releases/41", "/releases/41", "/releases/41", "/releases/41",
            ],
        )
        self.assertEqual(len(self.api_calls("PATCH")), 1)
        self.assertIn("responded on attempt 3/3", result.stdout)

    def test_exhausted_listing_or_draft_read_prevents_publication(self) -> None:
        for endpoint in ("/releases?page=2", "/releases/41"):
            with self.subTest(endpoint=endpoint):
                release = self.release()
                self.write_state(
                    releases=[release], read_failures={endpoint: [502, 503, 504]},
                )
                result = self.run_step("Create GitHub Release")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("retry budget exhausted", result.stdout)
                self.assertEqual(self.state()["calls"].count(["read", endpoint]), 3)
                self.assertEqual(self.state()["releases"], [release])
                self.assertEqual(self.api_calls("PATCH"), [])

    def test_prerelease_publication_is_explicitly_non_latest(self) -> None:
        self.write_state(releases=[self.release()])
        result = self.run_step("Create GitHub Release", IS_PRERELEASE="true")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_published(prerelease=True)
        publication = next(c for c in self.state()["calls"] if "PATCH" in c)
        self.assertIn("make_latest=false", publication)

    def test_new_prerelease_has_correct_creation_metadata(self) -> None:
        result = self.run_step("Create GitHub Release", IS_PRERELEASE="true")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_published(prerelease=True)
        creation = self.api_calls("POST")[0]
        self.assertIn("prerelease=true", creation)
        self.assertIn("draft=true", creation)
        self.assertIn("make_latest=false", creation)
        self.assertIn("name=" + self.env["TAG"], creation)

    def test_draft_without_matching_tag_is_rejected(self) -> None:
        self.write_state(releases=[self.release()])
        deleted = self.harness.run_process(["git", "tag", "-d", "0.1.0"], self.project)
        self.assertEqual(deleted.returncode, 0, deleted.stdout)
        result = self.run_step("Inspect release state")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("matching git tag was not found", result.stdout)

    def test_api_failures_and_duplicate_drafts_block_mutations(self) -> None:
        for failure in (
            {"tag_status": 500},
            {"tag_transport_failure": True},
            {"list_failure": True},
            {"releases": [self.release(1), {**self.release(1), "id": 42}]},
        ):
            with self.subTest(failure=failure):
                self.write_state(**{"releases": [], **failure})
                result = self.run_step("Create GitHub Release")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any("--method" in c for c in self.state()["calls"]))


class TauriFourTargetReleaseTest(UnsignedTauriReleaseFixture):
    def test_release_builds_and_publishes_all_four_platforms(self) -> None:
        matrix = self.jobs["build"]["strategy"]["matrix"]["include"]
        self.assertEqual([row["platform"] for row in matrix], ["linux-x86_64", *self.platforms])
        build_steps = [step.get("name") for step in self.jobs["build"]["steps"]]
        smoke_index = build_steps.index("Smoke test macOS distribution ZIP")
        self.assertLess(build_steps.index("Create macOS distribution ZIP"), smoke_index)
        self.assertLess(smoke_index, build_steps.index("Upload distribution ZIP"))
        self.assertEqual(self.inspect()["release_exists"], "false")
        publish_steps = [step.get("name") for step in self.jobs["publish"]["steps"]]
        self.assertLess(
            publish_steps.index("Verify distribution assets"),
            publish_steps.index("Create GitHub Release"),
        )
        verify = self.run_step("Verify distribution assets")
        self.assertEqual(verify.returncode, 0, verify.stdout)
        publish = self.run_step("Create GitHub Release")
        self.assertEqual(publish.returncode, 0, publish.stdout)
        self.assert_published()
        creation, *uploads = self.api_calls("POST")
        self.assertFalse(any(arg.startswith("body=") for arg in creation))
        self.assertEqual(
            [Path(upload[upload.index("--input") + 1]).name for upload in uploads],
            self.asset_names,
        )

        self.assertEqual(self.inspect()["release_asset_exists"], "true")
        self.write_state(releases=self.state()["releases"])
        (self.asset_dir / self.asset_names[0]).unlink()
        rerun = self.run_step("Create GitHub Release")
        self.assertEqual(rerun.returncode, 0, rerun.stdout)
        self.assert_published()
        self.assertFalse(any("--method" in call for call in self.state()["calls"]))

    def test_wrong_remote_asset_does_not_satisfy_selected_target(self) -> None:
        release = self.release(draft=False)
        release["assets"][0]["name"] = "project-0.1.0-linux-x86_64.zip"
        self.write_state(releases=[release])

        self.assertEqual(self.inspect()["release_asset_exists"], "false")
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.state()["releases"], [release])
        self.assertFalse(any("--method" in call for call in self.state()["calls"]))

    def test_verification_rejects_incomplete_or_invalid_asset_sets(self) -> None:
        wanted = self.asset_names[1]
        unwanted = "project-0.1.0-other.zip"
        valid_zip = (self.asset_dir / wanted).read_bytes()
        complete = {name: valid_zip for name in self.asset_names}
        for files in (
            {}, {unwanted: valid_zip}, {**complete, wanted: b"not a zip"},
            {**complete, unwanted: valid_zip},
            {**{name: valid_zip for name in self.asset_names[1:]}, unwanted: valid_zip},
        ):
            with self.subTest(filenames=list(files)):
                for path in self.asset_dir.iterdir():
                    path.unlink()
                for name, content in files.items():
                    (self.asset_dir / name).write_bytes(content)
                result = self.run_step("Verify distribution assets")
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_linux_appimage_is_required_and_only_missing_asset_is_uploaded_on_retry(self):
        self.assertIn(
            {"platform": "linux-x86_64", "runner": "ubuntu-22.04", "target": "x86_64-unknown-linux-gnu", "updater": True},
            self.jobs["build"]["strategy"]["matrix"]["include"],
        )
        linux, *others = self.release(4)["assets"]
        self.write_state(releases=[{**self.release(0), "assets": others}])
        self.assertEqual(self.inspect()["release_asset_exists"], "false")

        appimage = self.asset_dir / linux["name"]
        content = appimage.read_bytes()
        appimage.unlink()
        self.assertNotEqual(self.run_step("Verify distribution assets").returncode, 0)
        appimage.write_bytes(content)
        result = self.run_step("Verify distribution assets")
        self.assertEqual(result.returncode, 0, result.stdout)

        result = self.run_step("Create GitHub Release")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assert_published()
        upload, = self.uploads()
        self.assertEqual(Path(upload[upload.index("--input") + 1]), appimage)


class TauriAppImageReleaseTest(TauriReleaseFixture):
    def test_stable_preflight_requires_all_zips_and_signed_updater_assets(self):
        macos = "project-0.1.0-darwin-aarch64.app.tar.gz"
        self.asset_names.extend([self.package, self.package + ".sig", macos, macos + ".sig", "latest.json"])
        complete = self.release()
        self.write_state(releases=[complete])
        self.assertEqual(self.inspect()["release_asset_exists"], "true")
        for name in self.asset_names:
            with self.subTest(missing=name):
                partial = [a for a in complete["assets"] if a["name"] != name]
                self.write_state(releases=[{**complete, "assets": partial}])
                self.assertEqual(self.inspect()["release_asset_exists"], "false")
        (self.asset_dir / self.package).write_bytes(b"AppImage")
        self.assertEqual(self.run_step("Verify distribution assets").returncode, 0)
        duplicate = self.package.replace(".AppImage", ".zip")
        (self.asset_dir / duplicate).write_bytes(b"unwanted ZIP")
        self.assertNotEqual(self.run_step("Verify distribution assets").returncode, 0)
        self.asset_names.append(duplicate)
        self.write_state(releases=[self.release()])
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unselected Tauri target", result.stdout)
        self.assertEqual(self.api_calls("PATCH"), [])


class TauriPrereleaseTest(UnsignedTauriReleaseFixture):
    def test_appimage_draft_with_linux_zip_is_left_unpublished(self) -> None:
        unselected_zip = {
            "id": 20, "name": self.package.replace(".AppImage", ".zip"), "state": "uploaded", "size": 100,
        }
        for selected_assets in (0, len(self.asset_names)):
            with self.subTest(selected_assets=selected_assets):
                draft = self.release(selected_assets)
                draft["assets"].append(unselected_zip)
                self.write_state(releases=[draft])
                result = self.run_step("Create GitHub Release")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.state()["releases"], [draft])
                self.assertFalse(any("--method" in call for call in self.state()["calls"]))

        draft_assets = [*self.release()["assets"], unselected_zip]
        self.write_state(releases=[], get_response={"assets": draft_assets})
        result = self.run_step("Create GitHub Release")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(len(self.uploads()), len(self.asset_names))
        self.assertEqual(self.api_calls("PATCH"), [])
        self.assertTrue(self.state()["releases"][0]["draft"])
