import importlib.util
import io
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from template_tests import test_template


class TauriReleaseMonitorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness = test_template.TemplateTest()
        cls.addClassCleanup(harness.doCleanups)
        result, cls.project = harness.copy_template(
            "use_tauri=true", "use_gh_actions_tauri_build=true",
        )
        if result.returncode:
            raise AssertionError(result.stdout)
        spec = importlib.util.spec_from_file_location(
            "tauri_monitor", cls.project / ".github/scripts/release.py",
        )
        cls.release = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.release)

    def setUp(self):
        self.repository = "owner/renamed"
        self.receipt = {
            "tag": "3.1.0", "version": "3.1.0", "repository": "owner/original",
            "run": "123", "head": "a" * 40, "commit": "b" * 40, "oid": "c" * 40,
            "created": 100, "prerelease": False,
            "platforms": ["windows-x64", "windows-arm64", "macos-arm64"],
        }
        self.run_state = {
            "id": 123, "head_sha": self.receipt["head"], "head_branch": "main",
            "path": self.release.TAURI_WORKFLOW, "event": "push",
            "status": "completed", "conclusion": "failure", "run_attempt": 1,
        }
        self.jobs = [{
            "id": 1234, "name": "Build macos-arm64", "status": "completed",
            "conclusion": "cancelled", "runner_id": 0, "runner_name": "", "steps": [],
        }]
        self.annotations = []
        self.releases = []
        self.issues = []
        self.statuses = []
        self.writes = []
        self.failed_post = False
        self.failed_status = False
        self.before_retry = None
        self.before_alert = None
        self.tag_oid = self.receipt["oid"]
        self.other_tags = {}

    def pages(self, path, key=None):
        if path == "/releases":
            return self.releases
        if path.startswith("/issues?state=all&creator="):
            if self.before_alert:
                self.before_alert()
            return self.issues
        if path == f"/commits/{self.receipt['commit']}/statuses":
            return self.statuses
        if path == "/actions/runs/123/attempts/1/jobs" and key == "jobs":
            return self.jobs
        if path == "/check-runs/1234/annotations":
            return self.annotations
        self.fail(f"Unexpected GET {path}")

    def repo(self, path, method="GET", payload=None, missing=False):
        if method == "GET":
            if path == "/actions/runs/123":
                return self.run_state
            if path == f"/git/ref/tags/{self.receipt['tag']}":
                return {"object": {"type": "tag", "sha": self.tag_oid}}
            if path.startswith("/git/ref/tags/"):
                return self.other_tags.get(path.removeprefix("/git/ref/tags/"))
            if path.startswith("/actions/runs/"):
                return None
            if path == "/check-runs/1234":
                return {
                    "status": "completed", "head_sha": self.receipt["head"],
                    "app": {"slug": "github-actions"}, "conclusion": self.jobs[0]["conclusion"],
                }
        elif method == "POST":
            self.writes.append(path)
            if path == "/issues":
                self.issues.append({**payload, "user": {"login": "github-actions[bot]"}})
                return
            if path == f"/statuses/{self.receipt['commit']}":
                if self.failed_status:
                    raise self.release.PreparationError("Status write denied")
                self.statuses.append(payload)
                if self.before_retry:
                    self.before_retry()
                return
            if path == "/actions/runs/123/rerun-failed-jobs":
                if self.failed_post:
                    raise self.release.PreparationError("Response lost")
                self.run_state.update(status="queued", conclusion=None, run_attempt=2)
                return
        self.fail(f"Unexpected {method} {path}")

    def scan(self, *, age=60, receipts=True, other=(), git=None):
        data = {
            f"refs/tags/{receipt['tag']}".encode(): receipt
            for receipt in (self.receipt, *other)
        } if receipts else {}
        with (
            patch.object(self.release, "tauri_tag_annotations", return_value=list(data)),
            patch.object(self.release, "tauri_tag_receipt", side_effect=lambda _, row: data[row]),
        ):
            self.release.monitor_tauri_releases(git, self, self.receipt["created"] + age)

    def publication(self, receipt=None, *, draft=False, missing=(), prerelease=False):
        receipt = receipt or self.receipt
        name = receipt["repository"].split("/")[1]
        return {
            "tag_name": receipt["tag"], "draft": draft, "prerelease": prerelease,
            "assets": [
                {"name": f"{name}-{receipt['version']}-{platform}.zip",
                 "state": "starter" if platform in missing else "uploaded", "size": 42}
                for platform in receipt["platforms"]
            ],
        }

    def release_history(self):
        git = self.release.Git(self.enterContext(tempfile.TemporaryDirectory()))
        git.command("init", "-q")
        git.command("config", "user.name", "Template Test")
        git.command("config", "user.email", "test@example.com")
        tree = git.text("mktree")
        base = git.text("commit-tree", tree, "-m", "base")
        source = git.commit(tree, base, "3.1.0 source")
        # In tag mode neither numbering commit is an ancestor of the other.
        self.receipt.update(source=source, commit=git.commit(tree, source, "number 3.1.0"))
        next_source = git.commit(tree, source, "3.1.1 source")
        successor = {
            **self.receipt,
            "tag": "3.1.1", "version": "3.1.1", "run": "124", "source": next_source,
            "commit": git.commit(tree, next_source, "number 3.1.1"), "oid": "d" * 40,
            "repository": self.repository,
        }
        self.other_tags[successor["tag"]] = {
            "object": {"type": "tag", "sha": successor["oid"]},
        }
        return git, successor, base

    def tag_release(self, git, source, version, run):
        release = self.release
        policy = release.policy_at(git, source)
        tree = release.update_versions(git, source, policy, version, None)
        commit = git.commit(
            tree, source,
            f"Number {version}\n\nRepo-Template-Release: 1\nRelease-Source: {source}\n"
            f"Release-Run: {run}\nRelease-Tag: {version}\nRelease-Version: {version}\nRelease-PRs: 1",
        )
        receipt = {
            "repository": self.repository, "version": version, "run": run,
            "head": source, "platforms": self.receipt["platforms"], "prerelease": False,
        }
        message = f"Number {version}\n\n{release.TAURI_RECEIPT}: {release.canonical(receipt).decode()}"
        git.command("tag", "--annotate", "--message", message, version, commit)
        oid = git.text("rev-parse", f"refs/tags/{version}")
        return {**receipt, "tag": version, "commit": commit, "oid": oid}

    def checkout_before_successor(self):
        self.enterContext(patch.dict(os.environ, {
            "GH_TOKEN": "fixture-token", "GITHUB_SERVER_URL": "https://example.test",
        }))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        remote = self.release.Git(root / "remote")
        Path(remote.root).mkdir()
        remote.command("init", "-q", "--initial-branch=main")
        remote.command("config", "user.name", "Template Test")
        remote.command("config", "user.email", "test@example.com")
        (Path(remote.root) / ".github").mkdir()
        (Path(remote.root) / ".github/release.json").write_bytes(self.release.canonical({
            "version": {"scheme": "semver", "sources": [{"path": "version", "format": "text"}]},
            "publication": {
                "release_tag": "{version}", "github_release": True, "images": [],
                "release_paths": ["version"], "tauri_tag_numbering": True,
            },
        }))
        (Path(remote.root) / "version").write_text("3.0.0\n")
        remote.command("add", ".")
        remote.command("commit", "-qm", "Original source")
        source = remote.text("rev-parse", "HEAD")
        old = self.tag_release(remote, source, "3.1.0", "123")
        self.receipt.update(old)
        self.tag_oid = old["oid"]
        self.run_state["head_sha"] = source

        checkout = self.release.Git(root / "checkout")
        remote.command("clone", "--quiet", "--no-local", remote.root, checkout.root)
        # Exercise the real Git fetch and receipt validation against a local remote.
        checkout.command("config", f"url.file://{remote.root}.insteadOf",
                         f"https://example.test/{self.repository}.git")
        self.assertEqual(checkout.text("tag", "--list"), "3.1.0")

        def publish_successor():
            remote.command("commit", "--allow-empty", "-qm", "Successor source")
            successor = self.tag_release(remote, remote.text("rev-parse", "HEAD"), "3.1.1", "124")
            self.other_tags["3.1.1"] = {"object": {"type": "tag", "sha": successor["oid"]}}
            self.releases.append(self.publication(successor))

        return checkout, publish_successor

    def runner_evidence(self):
        self.annotations = [
            {"annotation_level": "failure", "message": self.release.HOSTED_RUNNER_UNACQUIRED},
            {"annotation_level": "notice", "message": "Longer runner queues"},
        ]

    def test_workflow_runs_independently_on_main_with_draft_release_visibility(self):
        path = self.project / ".github/workflows/tauri-release-monitor.yml"
        workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"schedule", "workflow_dispatch"})
        self.assertEqual(workflow["concurrency"]["group"], "tauri-release-monitor")
        self.assertEqual(workflow["permissions"], {})
        job = workflow["jobs"]["monitor"]
        self.assertEqual(job["if"], "github.ref == 'refs/heads/main'")
        self.assertEqual(job["permissions"]["contents"], "write")
        self.assertEqual(job["steps"][0]["with"]["persist-credentials"], "false")

    def test_cancelled_build_alerts_once_across_scans_even_if_issue_closed(self):
        self.scan()
        self.issues[0]["state"] = "closed"
        self.scan()
        self.assertEqual(self.writes, ["/issues"])
        issue, = self.issues
        self.assertIn("3.1.0", issue["title"])
        for platform in self.receipt["platforms"]:
            self.assertIn(f"original-3.1.0-{platform}.zip", issue["body"])
        self.assertIn("https://github.com/owner/renamed/actions/runs/123", issue["body"])

    def test_confirmed_runner_failure_retries_same_run_only_once_and_reports_remaining_failure(self):
        self.runner_evidence()
        self.scan()
        self.scan(age=7200)
        self.assertEqual(self.writes, [
            f"/statuses/{self.receipt['commit']}", "/actions/runs/123/rerun-failed-jobs",
        ])
        self.run_state.update(status="completed", conclusion="failure")
        self.scan()
        self.scan()
        self.assertEqual(len(self.issues), 1)
        self.assertEqual(self.writes.count("/actions/runs/123/rerun-failed-jobs"), 1)

    def test_linux_zip_is_monitored_and_linux_runner_failure_is_retried(self):
        self.receipt["platforms"].insert(0, "linux-x86_64")
        self.releases = [self.publication(draft=True, missing=("linux-x86_64",))]
        self.jobs[0]["name"] = "Build linux-x86_64"
        self.runner_evidence()
        self.scan()
        self.assertIn("/actions/runs/123/rerun-failed-jobs", self.writes)
        self.run_state.update(status="completed", conclusion="failure")
        self.scan()
        issue, = self.issues
        self.assertIn("original-3.1.0-linux-x86_64.zip", issue["body"])

    def test_lost_retry_response_leaves_a_durable_reservation(self):
        self.runner_evidence()
        self.failed_post = True
        self.scan()
        self.scan()
        self.assertEqual(self.writes.count("/actions/runs/123/rerun-failed-jobs"), 1)
        self.assertEqual(len(self.issues), 1)

    def test_manual_stop_and_mixed_product_failure_never_retry(self):
        self.runner_evidence()
        self.run_state["conclusion"] = "cancelled"
        self.scan()
        self.run_state["conclusion"] = "failure"
        self.jobs.append({
            "id": 1235, "name": "Build windows-x64", "status": "completed",
            "conclusion": "failure", "runner_id": 42, "runner_name": "hosted",
            "steps": [{"name": "Build Windows application", "conclusion": "failure"}],
        })
        self.scan()
        self.assertEqual(self.writes, ["/issues"])

    def test_moved_tag_or_denied_retry_reservation_only_alerts(self):
        self.runner_evidence()
        self.tag_oid = "d" * 40
        self.scan()
        self.assertEqual(self.writes, ["/issues"])
        self.tag_oid = self.receipt["oid"]
        self.failed_status = True
        self.scan()
        self.assertEqual(self.writes, ["/issues", f"/statuses/{self.receipt['commit']}"])

    def test_run_or_release_can_recover_during_retry_reservation(self):
        self.runner_evidence()
        for recover in (
            lambda: self.run_state.update(status="queued", conclusion=None, run_attempt=2),
            lambda: self.releases.append(self.publication()),
        ):
            with self.subTest(recover=recover):
                self.run_state.update(status="completed", conclusion="failure", run_attempt=1)
                self.releases.clear()
                self.statuses.clear()
                self.writes.clear()
                self.before_retry = recover
                self.scan()
                self.assertEqual(self.writes, [f"/statuses/{self.receipt['commit']}"])

    def test_complete_stable_successor_covers_unpublished_and_draft_release(self):
        git, successor, _ = self.release_history()
        self.runner_evidence()
        complete = self.publication(successor)
        for old in ([], [self.publication(draft=True)]):
            with self.subTest(old=old), redirect_stdout(io.StringIO()) as log:
                expected_state = "draft" if old else "unpublished"
                self.releases = [*old, complete]
                self.scan(other=[successor], git=git)
                self.assertEqual(self.writes, [])
                self.assertIn(
                    f"Tauri tag 3.1.0 is {expected_state}; "
                    "distribution recovered by stable release 3.1.1",
                    log.getvalue(),
                )
                self.assertEqual(self.run_state["run_attempt"], 1)
                self.assertEqual(self.releases, [*old, complete])

    def test_successor_available_during_retry_reservation_prevents_rerun_and_alert(self):
        git, successor, _ = self.release_history()
        self.runner_evidence()
        self.before_retry = lambda: self.releases.append(self.publication(successor))
        self.scan(other=[successor], git=git)
        self.assertEqual(self.writes, [f"/statuses/{self.receipt['commit']}"])

    def assert_late_recovery(self, git, expected_writes):
        refs = git.text("show-ref")
        config = git.text("config", "--local", "--list")
        with redirect_stdout(io.StringIO()) as log:
            self.release.monitor_tauri_releases(git, self, int(time.time()))
        self.assertEqual(self.writes, expected_writes)
        self.assertIn(
            "Tauri tag 3.1.0 is unpublished; distribution recovered by stable release 3.1.1",
            log.getvalue(),
        )
        self.assertEqual(git.text("show-ref"), refs)
        self.assertEqual(git.text("config", "--local", "--list"), config)

    def test_successor_created_during_retry_reservation_prevents_rerun(self):
        git, self.before_retry = self.checkout_before_successor()
        self.runner_evidence()
        self.assert_late_recovery(git, [f"/statuses/{self.receipt['commit']}"])

    def test_successor_created_during_issue_lookup_prevents_notification(self):
        git, self.before_alert = self.checkout_before_successor()
        self.assert_late_recovery(git, [])

    def test_unavailable_new_tag_does_not_block_retry(self):
        git, _ = self.checkout_before_successor()
        self.runner_evidence()
        self.before_retry = lambda: self.releases.append(self.publication({
            **self.receipt, "tag": "3.1.1", "version": "3.1.1",
        }))
        refs = git.text("show-ref")
        self.release.monitor_tauri_releases(git, self, int(time.time()))
        self.assertEqual(self.writes, [
            f"/statuses/{self.receipt['commit']}", "/actions/runs/123/rerun-failed-jobs",
        ])
        self.assertEqual(git.text("show-ref"), refs)

    def test_successor_fetch_timeout_does_not_block_notification(self):
        git, publish_successor = self.checkout_before_successor()
        self.before_alert = publish_successor
        run = subprocess.run

        def stalled_fetch(args, **kwargs):
            if "fetch" in args:
                timeout = kwargs.get("timeout")
                self.assertIsNotNone(timeout)
                self.assertGreater(timeout, 0)
                raise subprocess.TimeoutExpired(args, timeout)
            return run(args, **kwargs)

        with patch.object(subprocess, "run", side_effect=stalled_fetch):
            self.release.monitor_tauri_releases(git, self, int(time.time()))
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("3.1.0 is unpublished", self.issues[0]["title"])

    def test_unconfirmed_successor_does_not_suppress_alert(self):
        git, successor, base = self.release_history()
        old_platforms = self.receipt["platforms"]
        cases = {
            "lower version": ({"tag": "3.0.9", "version": "3.0.9"}, {}),
            "divergent": ({"source": git.commit(git.text("mktree"), base, "unrelated")}, {}),
            "draft": ({}, {"draft": True}),
            "prerelease": ({}, {"prerelease": True}),
            "missing target": ({"platforms": old_platforms[:-1]}, {}),
            "incomplete asset": ({}, {"missing": {"macos-arm64"}}),
            "incomplete extra target": (
                {"platforms": [*old_platforms, "linux-x86_64"]},
                {"missing": {"linux-x86_64"}},
            ),
        }
        for reason, (receipt_update, release_options) in cases.items():
            with self.subTest(reason=reason):
                candidate = {**successor, **receipt_update}
                self.other_tags[candidate["tag"]] = self.other_tags[successor["tag"]]
                self.releases = [self.publication(candidate, **release_options)]
                self.writes.clear()
                self.issues.clear()
                self.scan(other=[candidate], git=git)
                self.assertEqual(self.writes, ["/issues"])
                self.assertIn("3.1.0 is unpublished", self.issues[0]["title"])

    def test_published_but_incomplete_release_still_alerts(self):
        git, successor, _ = self.release_history()
        self.releases = [
            self.publication(missing={"macos-arm64"}),
            self.publication(successor),
        ]
        self.scan(other=[successor], git=git)
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("3.1.0 is published with missing ZIPs", self.issues[0]["title"])

    def test_moved_successor_tag_keeps_limited_retry(self):
        git, successor, _ = self.release_history()
        self.runner_evidence()
        self.releases = [self.publication(successor)]
        self.other_tags[successor["tag"]]["object"]["sha"] = "e" * 40
        self.scan(other=[successor], git=git)
        self.assertEqual(self.writes, [
            f"/statuses/{self.receipt['commit']}", "/actions/runs/123/rerun-failed-jobs",
        ])

    def test_draft_and_incomplete_public_release_are_distinct_states(self):
        self.releases = [self.publication(draft=True, missing={"macos-arm64"})]
        self.scan()
        self.releases[0]["draft"] = False
        self.runner_evidence()
        self.scan()
        self.scan()
        self.releases = [self.publication()]
        self.scan()
        self.assertEqual(self.writes, ["/issues", "/issues"])
        self.assertIn("is draft", self.issues[0]["title"])
        self.assertIn("published with missing ZIPs", self.issues[1]["title"])
        self.assertIn("original-3.1.0-macos-arm64.zip", self.issues[1]["body"])
        self.assertNotIn("windows-x64.zip", self.issues[1]["body"])

    def test_prerelease_and_original_target_subset_complete_without_latest(self):
        self.receipt.update(tag="3.1.0-rc.1", version="3.1.0-rc.1", prerelease=True,
                            platforms=["macos-arm64"])
        self.releases = [self.publication(prerelease=True)]
        self.scan()
        self.assertEqual(self.writes, [])

    def test_ambiguous_release_does_not_block_notifications_for_other_tags(self):
        older = {**self.receipt, "tag": "3.0.0", "run": "122"}
        self.releases = [
            {**self.publication(), "tag_name": older["tag"]},
            {**self.publication(draft=True), "tag_name": older["tag"]},
        ]
        errors = io.StringIO()
        with (
            redirect_stderr(errors),
            self.assertRaisesRegex(self.release.PreparationError, "could not be checked"),
        ):
            self.scan(other=[older])
        self.assertIn("Multiple GitHub Releases match Tauri tag 3.0.0", errors.getvalue())
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("3.1.0 is unpublished", self.issues[0]["title"])

    def test_unneeded_in_progress_and_grace_period_do_not_alert(self):
        self.scan(receipts=False, age=7200)
        self.run_state.update(status="in_progress", conclusion=None)
        self.scan(age=7200)
        self.run_state.update(status="completed", conclusion="success")
        self.scan(age=3599)
        self.run_state = None
        self.scan(age=3599)
        self.assertEqual(self.writes, [])
        self.scan(age=3600)
        self.assertEqual(self.writes, ["/issues"])
