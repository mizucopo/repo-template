import importlib.util
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

import yaml

from template_tests import test_template


class TauriReleaseMonitorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness = test_template.TemplateTest()
        cls.addClassCleanup(harness.doCleanups)
        result, cls.project = harness.copy_template(
            "use_tauri=true", "release_type=tauri",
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
            "source": "a" * 40,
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
        self.latest = self.publication()
        self.latest_reads = 0
        self.issues = []
        self.statuses = []
        self.writes = []
        self.failed_post = False
        self.failed_status = False
        self.before_retry = None
        self.on_release_read = None
        self.on_issue_read = None
        self.tag_oid = self.receipt["oid"]
        self.successor_oid = "f" * 40
        self.main_history = [self.receipt["source"]]
        self.fetched_receipts = []
        self.unavailable_tags = set()

    def pages(self, path, key=None):
        if path == "/releases":
            if self.on_release_read:
                self.on_release_read()
            return self.releases
        if path.startswith("/issues?state=all&creator="):
            if self.on_issue_read:
                self.on_issue_read()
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
            if path == "/releases/latest":
                self.assertTrue(missing)
                self.latest_reads += 1
                return self.latest
            if path == "/actions/runs/123":
                return self.run_state
            if path == "/actions/runs/124" and missing:
                return None
            if path == f"/git/ref/tags/{self.receipt['tag']}":
                return {"object": {"type": "tag", "sha": self.tag_oid}}
            if path == "/git/ref/tags/3.1.1":
                return {"object": {"type": "tag", "sha": self.successor_oid}}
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

    def scan(self, *, age=60, receipts=True, others=()):
        data = {
            f"refs/tags/{receipt['tag']}".encode(): receipt
            for receipt in (*others, self.receipt)
        } if receipts else {}
        with (
            patch.object(self.release, "tauri_tag_annotations", return_value=list(data)),
            patch.object(self.release, "tauri_tag_receipt", side_effect=lambda _, row: data[row]),
            patch.object(
                self.release, "tauri_fetch_successor", side_effect=self.fetch_successor,
            ) as fetch,
        ):
            git = Mock(ancestors=Mock(return_value=self.main_history))
            self.release.monitor_tauri_releases(git, self, self.receipt["created"] + age)
            return fetch

    def fetch_successor(self, git, gh, tag):
        if tag in self.unavailable_tags:
            raise self.release.PreparationError("Could not fetch tag")
        return (
            [receipt for receipt in self.fetched_receipts if receipt["tag"] == tag],
            {sha: index for index, sha in enumerate(self.main_history)},
        )

    def publication(self, receipt=None, *, draft=False, missing=(), prerelease=False):
        receipt = receipt or self.receipt
        return {
            "tag_name": receipt["tag"], "draft": draft, "prerelease": prerelease,
            "assets": [
                {"name": f"{receipt['repository'].split('/')[1]}-{receipt['version']}-{platform}.zip",
                 "state": "starter" if platform in missing else "uploaded", "size": 42}
                for platform in receipt["platforms"]
            ],
        }

    def successor(self):
        source = "d" * 40
        self.main_history.insert(0, source)
        return {
            **self.receipt, "tag": "3.1.1", "version": "3.1.1", "run": "124",
            "source": source, "created": 110, "oid": self.successor_oid,
        }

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

    def test_linux_format_is_taken_from_each_tag_even_after_configuration_changes(self):
        legacy = dict(self.receipt, platforms=["linux-x86_64"])
        receipt = dict(legacy, linux_appimage=True)
        publication = self.publication(legacy)
        state = self.release.tauri_release_state
        self.assertEqual(state(legacy, [publication]), ("complete", [], True))
        package = "original-3.1.0-linux-x86_64.AppImage"
        names = [package, package + ".sig", "latest.json"]
        self.assertEqual(state(receipt, [publication])[1], names)
        publication["assets"] = [{"name": n, "state": "uploaded", "size": 1} for n in names]
        self.assertEqual(state(receipt, [publication]), ("complete", [], True))
        self.assertEqual(state(legacy, [publication])[1], ["original-3.1.0-linux-x86_64.zip"])
        publication["assets"] = publication["assets"][:1]
        self.assertEqual(state(receipt, [publication])[1], names[1:])
        publication["prerelease"] = True
        self.assertEqual(state(dict(receipt, prerelease=True), [publication]), ("complete", [], True))

    def test_distribution_annotation_records_zip_downloads_for_every_release(self):
        event = Mock()
        event.read_text.return_value = json.dumps({"repository": {"full_name": self.repository}})
        for prerelease in (True, False):
            trailer = self.release.tauri_tag_trailers(
                {"is_prerelease": prerelease}, "3.1.0", "123", self.receipt["head"], event,
            )
            record = json.loads(trailer.split(": ", 1)[1])
            self.assertIs(record["zip_download"], True)
            self.assertNotIn("linux_appimage", record)
            self.assertNotIn("macos_updater", record)
            self.assertEqual(record["platforms"], self.release.TAURI_PLATFORMS)

    def test_historical_signed_tags_require_the_macos_archive_and_signature(self):
        legacy = dict(self.receipt, platforms=["macos-arm64"])
        receipt = dict(legacy, macos_updater=True)
        publication = self.publication(legacy)
        state = self.release.tauri_release_state
        self.assertEqual(state(legacy, [publication]), ("complete", [], True))
        archive = "original-3.1.0-darwin-aarch64.app.tar.gz"
        required = [archive, archive + ".sig", "latest.json"]
        for missing in required:
            partial = self.publication(legacy)
            partial["assets"].extend({"name": n, "state": "uploaded", "size": 1}
                                     for n in required if n != missing)
            self.assertEqual(state(receipt, [partial])[1], [missing])
        publication["assets"].extend({"name": n, "state": "uploaded", "size": 1} for n in required)
        self.assertEqual(state(receipt, [publication]), ("complete", [], True))
        prerelease = dict(legacy, prerelease=True, macos_updater=False)
        self.assertEqual(state(prerelease, [self.publication(legacy, prerelease=True)])[0], "complete")

    def test_zip_only_successor_does_not_resolve_a_missing_appimage(self):
        self.receipt.update(platforms=["linux-x86_64"], linux_appimage=True)
        successor = self.successor()
        positions = {commit: i for i, commit in enumerate(self.main_history)}
        candidates = [dict(successor, linux_appimage=False), successor]
        self.assertEqual(self.release.tauri_stable_successors(self.receipt, candidates, positions), [successor])

    def test_zip_migration_can_supersede_a_failed_signed_release(self):
        self.receipt.update(platforms=self.release.TAURI_PLATFORMS, linux_appimage=True, macos_updater=True)
        successor = dict(self.successor(), zip_download=True, linux_appimage=False, macos_updater=False)
        positions = {commit: i for i, commit in enumerate(self.main_history)}
        self.assertEqual(self.release.tauri_stable_successors(self.receipt, [successor], positions), [successor])
        self.assertEqual(self.release.tauri_release_state(successor, [self.publication(successor)])[0], "complete")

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

    def test_unreadable_runner_evidence_prevents_rerun(self):
        self.runner_evidence()
        with patch.object(
            self, "pages", side_effect=self.release.PreparationError("Read budget exhausted")
        ):
            self.assertFalse(self.release.tauri_retry(self, self.receipt, Mock()))
        self.assertEqual(self.writes, [])

    def test_invalid_release_list_or_run_cannot_be_treated_as_missing(self):
        self.runner_evidence()
        for releases, run in (
            ([{}], self.run_state),
            ([], {}),
            ([], {**self.run_state, "id": 999}),
        ):
            with self.subTest(releases=releases, run=run):
                self.releases = releases
                self.run_state = run
                with (
                    redirect_stderr(io.StringIO()),
                    self.assertRaises(self.release.PreparationError),
                ):
                    self.scan(age=7200)
                self.assertEqual(self.writes, [])

    def test_unreadable_or_invalid_issue_list_prevents_alert(self):
        original_pages = self.pages
        for result in (self.release.PreparationError("Read budget exhausted"), [{}]):
            with self.subTest(result=result):
                def pages(path, key=None):
                    if path.startswith("/issues?"):
                        if isinstance(result, Exception):
                            raise result
                        return result
                    return original_pages(path, key)

                with (
                    patch.object(self, "pages", side_effect=pages),
                    redirect_stderr(io.StringIO()),
                    self.assertRaisesRegex(self.release.PreparationError, "could not be checked"),
                ):
                    self.scan()
                self.assertEqual(self.writes, [])

    def test_original_release_completed_during_issue_lookup_prevents_alert(self):
        self.on_issue_read = lambda: self.releases.append(self.publication())
        with redirect_stdout(io.StringIO()) as log:
            self.scan()
        self.assertEqual(self.writes, [])
        self.assertIn("Distribution for Tauri release 3.1.0 is complete", log.getvalue())

    def test_successor_published_during_issue_lookup_prevents_alert(self):
        successor = {**self.successor(), "repository": self.repository}
        self.fetched_receipts = [successor]
        self.on_issue_read = lambda: self.releases.append(self.publication(successor))
        with redirect_stdout(io.StringIO()) as log:
            fetch = self.scan()
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[-1], "3.1.1")
        self.assertEqual(self.writes, [])
        self.assertIn("Distribution recovered in stable 3.1.1", log.getvalue())

    def test_incomplete_or_unverified_successor_during_issue_lookup_still_alerts(self):
        successor = {**self.successor(), "repository": self.repository}
        for missing, verifiable in ((["macos-arm64"], True), ([], False)):
            with self.subTest(missing=missing, verifiable=verifiable):
                self.fetched_receipts = [successor] if verifiable else []
                self.releases.clear()
                self.issues.clear()
                self.writes.clear()
                self.on_issue_read = lambda missing=missing: self.releases.append(
                    self.publication(successor, missing=missing)
                )
                with redirect_stdout(io.StringIO()) as log:
                    fetch = self.scan()
                self.assertEqual(fetch.call_count, 0 if missing else 1)
                self.assertEqual(self.writes, ["/issues"])
                self.assertIn("3.1.0 is unpublished", self.issues[0]["title"])
                self.assertNotIn("Distribution recovered", log.getvalue())

    def test_issue_lookup_uses_latest_alert_state_and_deduplicates_it(self):
        self.scan()
        self.on_issue_read = lambda: self.releases.append(
            self.publication(draft=True, missing=["macos-arm64"])
        )
        self.scan()
        self.releases.clear()
        self.scan()
        self.assertEqual(self.writes, ["/issues", "/issues"])
        issue = self.issues[1]
        self.assertIn("3.1.0 is draft", issue["title"])
        self.assertIn("original-3.1.0-macos-arm64.zip", issue["body"])
        self.assertNotIn("windows-x64.zip", issue["body"])

    def test_unreadable_release_refresh_after_issue_lookup_prevents_alert(self):
        def failed_read():
            raise self.release.PreparationError("Read budget exhausted")

        self.on_issue_read = lambda: setattr(self, "on_release_read", failed_read)
        with (
            redirect_stderr(io.StringIO()) as errors,
            self.assertRaisesRegex(self.release.PreparationError, "could not be checked"),
        ):
            self.scan()
        self.assertEqual(self.writes, [])
        self.assertIn("Read budget exhausted", errors.getvalue())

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

    def test_complete_successor_suppresses_retry_and_alert_but_logs_old_failure(self):
        self.runner_evidence()
        successor = self.successor()
        self.releases = [self.publication(successor)]
        for attempt in (1, 3):
            with self.subTest(attempt=attempt), redirect_stdout(io.StringIO()) as log:
                self.run_state["run_attempt"] = attempt
                self.scan(others=[successor])
                self.assertIn("Tauri release 3.1.0 is unpublished", log.getvalue())
                self.assertIn("original-3.1.0-macos-arm64.zip", log.getvalue())
                self.assertIn(f"Original run 123 (failure, attempt {attempt})", log.getvalue())
                self.assertIn("Distribution recovered in stable 3.1.1", log.getvalue())
        self.assertEqual(self.writes, [])

    def test_complete_successor_after_repository_rename_covers_old_zip_platforms(self):
        self.runner_evidence()
        successor = {**self.successor(), "repository": self.repository}
        self.releases = [self.publication(successor)]
        with redirect_stdout(io.StringIO()) as log:
            self.scan(others=[successor])
        self.assertEqual(self.writes, [])
        self.assertIn("Distribution recovered in stable 3.1.1", log.getvalue())

    def test_candidate_without_complete_stable_coverage_leaves_old_release_tracked(self):
        successor = self.successor()
        for candidate, options in (
            (successor, {"draft": True}),
            ({**successor, "tag": "3.1.1-rc.1", "version": "3.1.1-rc.1", "prerelease": True},
             {"prerelease": True}),
            (successor, {"missing": ["macos-arm64"]}),
            ({**successor, "platforms": ["windows-x64"]}, {}),
            ({**successor, "source": "e" * 40}, {}),
            ({**successor, "source": self.receipt["source"]}, {}),
            ({**successor, "oid": "e" * 40}, {}),
            ({**successor, "tag": "3.0.0", "version": "3.0.0"}, {}),
        ):
            with self.subTest(candidate=candidate, release=options):
                self.releases = [self.publication(candidate, **options)]
                self.issues.clear()
                self.writes.clear()
                self.scan(others=[candidate])
                self.assertEqual(self.writes, ["/issues"])
                self.assertIn("3.1.0 is unpublished", self.issues[0]["title"])

    def test_successor_published_during_retry_reservation_prevents_rerun(self):
        self.runner_evidence()
        successor = self.successor()
        self.before_retry = lambda: self.releases.append(self.publication(successor))
        with redirect_stdout(io.StringIO()) as log:
            self.scan(others=[successor])
        self.assertEqual(self.writes, [f"/statuses/{self.receipt['commit']}"])
        self.assertIn("Distribution recovered in stable 3.1.1", log.getvalue())

    def test_successor_tag_created_after_checkout_is_verified_before_rerun(self):
        self.runner_evidence()
        successor = {**self.successor(), "repository": self.repository}
        self.fetched_receipts = [successor]
        self.before_retry = lambda: self.releases.append(self.publication(successor))
        with redirect_stdout(io.StringIO()) as log:
            fetch = self.scan()
        self.assertEqual(fetch.call_args.args[-1], "3.1.1")
        self.assertEqual(self.writes, [f"/statuses/{self.receipt['commit']}"])
        self.assertIn("Distribution recovered in stable 3.1.1", log.getvalue())

    def test_appimage_successor_after_checkout_recovers_zip_only_when_tag_confirms_format(self):
        self.receipt["platforms"].append("linux-x86_64")
        successor = dict(self.successor(), repository=self.repository)
        publication = self.publication(successor)
        package = "renamed-3.1.1-linux-x86_64.AppImage"
        publication["assets"][-1:] = [
            {"name": name, "state": "uploaded", "size": 42}
            for name in (package, package + ".sig", "latest.json")
        ]
        self.releases = [publication]
        self.fetched_receipts = [successor]
        self.scan()
        self.assertEqual(self.writes, ["/issues"])
        self.writes.clear()
        self.fetched_receipts = [dict(successor, linux_appimage=True)]
        with redirect_stdout(io.StringIO()) as log:
            self.scan()
        self.assertIn("Distribution recovered in stable 3.1.1", log.getvalue())
        self.assertEqual(self.writes, [])

    def test_unavailable_newer_tag_keeps_old_alert_or_recovers_through_other_tag(self):
        successor = {**self.successor(), "repository": self.repository}
        unavailable = {**successor, "tag": "3.1.2", "version": "3.1.2"}
        self.unavailable_tags = {unavailable["tag"]}
        self.releases = [{"tag_name": "3.1.3"}, self.publication(unavailable)]
        self.scan()
        self.assertEqual(self.writes, ["/issues"])
        self.writes.clear()
        self.fetched_receipts = [successor]
        self.releases.append(self.publication(successor))
        with redirect_stdout(io.StringIO()) as log:
            self.scan()
        self.assertEqual(self.writes, [])
        self.assertIn("Distribution recovered in stable 3.1.1", log.getvalue())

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

    def test_retry_checks_original_run_after_reloading_publication_state(self):
        self.runner_evidence()
        self.before_retry = lambda: setattr(self, "on_release_read", self.manually_retry)
        self.scan()
        self.assertEqual(self.writes, [f"/statuses/{self.receipt['commit']}"])

    def manually_retry(self):
        self.on_release_read = None
        self.run_state.update(status="queued", conclusion=None, run_attempt=2)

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
        self.assertEqual(self.latest_reads, 0)

    def test_failed_promotion_alerts_once_per_observed_latest_without_retrying(self):
        self.releases = [self.publication()]
        self.latest = dict(self.publication(), tag_name="v3.0.9")
        self.runner_evidence()
        self.scan()
        self.issues[0]["state"] = "closed"
        self.scan(age=7200)
        self.assertEqual(self.writes, ["/issues"])
        issue, = self.issues
        self.assertIn("3.1.0 is published but not Latest", issue["title"])
        self.assertIn("Observed GitHub Latest: `v3.0.9`", issue["body"])
        self.assertIn("https://github.com/owner/renamed/actions/runs/123", issue["body"])
        self.assertNotIn("missing or incompletely uploaded", issue["body"])

        self.run_state["conclusion"] = "cancelled"
        self.latest = None
        self.scan()
        self.scan()
        self.assertEqual(self.writes, ["/issues", "/issues"])
        self.assertIn("Observed GitHub Latest: not set", self.issues[1]["body"])
        self.assertIn("(cancelled)", self.issues[1]["body"])

    def test_waiting_or_running_promotion_is_not_a_failure_even_after_grace(self):
        self.releases = [self.publication()]
        self.latest = None
        for status in ("queued", "waiting", "in_progress"):
            self.run_state.update(status=status, conclusion=None)
            self.scan(age=7200)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.latest_reads, 0)

    def test_promoted_or_superseded_release_never_requests_a_rollback(self):
        self.releases = [self.publication()]
        for tag in ("3.1.0", "3.1.1", "v3.1.1", "3.10.0"):
            self.latest = dict(self.publication(), tag_name=tag)
            self.scan()
        self.assertEqual(self.writes, [])

    def test_same_version_on_a_different_tag_is_not_a_successful_promotion(self):
        self.releases = [dict(self.publication(), id=20)]
        for tag in ("v3.1.0", "3.1.0+other"):
            self.latest = dict(self.publication(), id=10, tag_name=tag)
            self.scan()
            self.assertIn(f"Observed GitHub Latest: `{tag}`", self.issues[-1]["body"])
        self.assertEqual(self.writes, ["/issues", "/issues"])

    def test_legacy_latest_tag_is_reported_without_semver_comparison(self):
        self.releases = [self.publication()]
        self.latest = dict(self.publication(), tag_name="release-3.0.9")
        self.scan()
        self.scan()
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("Observed GitHub Latest: `release-3.0.9`", self.issues[0]["body"])

    def test_unavailable_tag_does_not_hide_latest_alert_or_verified_successor(self):
        self.latest = None
        successor = self.successor()
        unavailable = dict(successor, tag="3.1.2", version="3.1.2")
        self.unavailable_tags = {unavailable["tag"]}
        self.releases = [self.publication(), self.publication(unavailable)]
        self.scan()
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("3.1.0 is published but not Latest", self.issues[0]["title"])

        self.issues.clear()
        self.writes.clear()
        self.fetched_receipts = [successor]
        self.releases.append(self.publication(successor))
        fetch = self.scan()
        self.assertEqual([call.args[2] for call in fetch.call_args_list], ["3.1.2", "3.1.1"])
        self.assertEqual(self.writes, [])

    def test_new_stable_after_checkout_prevents_an_obsolete_latest_alert(self):
        self.releases = [self.publication()]
        self.latest = None
        successor = dict(self.successor(), platforms=["macos-arm64"])
        self.fetched_receipts = [successor]
        self.on_issue_read = lambda: self.releases.append(self.publication(successor))
        fetch = self.scan()
        fetch.assert_called_once()
        self.assertEqual(self.writes, [])

    def test_ambiguous_older_publication_does_not_block_latest_alert(self):
        older = dict(self.receipt, tag="3.0.0", version="3.0.0", run="122", source="e" * 40)
        self.main_history.append(older["source"])
        self.latest = None
        self.releases = [self.publication(older), self.publication(older, draft=True), self.publication()]
        with (
            redirect_stderr(io.StringIO()),
            self.assertRaisesRegex(self.release.PreparationError, "could not be checked"),
        ):
            self.scan(others=[older])
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("3.1.0 is published but not Latest", self.issues[0]["title"])

    def test_only_newest_published_stable_on_main_needs_promotion(self):
        successor = dict(self.successor(), platforms=["macos-arm64"])
        self.latest = None
        self.releases = [self.publication(), self.publication(successor)]
        # The successor's original run is unavailable. Do not promote or alert on the older tag.
        self.scan(others=[successor])
        self.assertEqual(self.writes, [])
        self.releases[1]["draft"] = True
        self.scan(others=[successor])
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("3.1.0 is published but not Latest", self.issues[0]["title"])

    def test_latest_alert_rechecks_promotion_and_run_after_issue_lookup(self):
        self.releases = [self.publication()]
        for recover in (
            lambda: setattr(self, "latest", self.publication()),
            lambda: setattr(self, "latest", dict(self.publication(), tag_name="3.1.1")),
            self.manually_retry,
        ):
            with self.subTest(recover=recover):
                self.latest = None
                self.on_issue_read = recover
                self.scan()
                self.assertEqual(self.writes, [])

    def test_latest_alert_rechecks_published_assets_and_tag_identity(self):
        self.latest = None
        self.releases = [self.publication()]
        self.tag_oid = "0" * 40
        self.scan()
        self.tag_oid = self.receipt["oid"]
        self.on_issue_read = lambda: self.releases[0]["assets"].clear()
        self.scan()
        self.assertEqual(self.writes, [])
        self.scan()
        self.assertEqual(self.writes, ["/issues"])
        self.assertIn("published with missing ZIPs", self.issues[0]["title"])

    def test_latest_alert_uses_refreshed_evidence_and_rejects_invalid_responses(self):
        self.releases = [self.publication()]
        self.latest = None
        self.on_issue_read = lambda: setattr(self, "latest", dict(self.publication(), tag_name="3.0.1"))
        self.scan()
        self.assertIn("Observed GitHub Latest: `3.0.1`", self.issues[0]["body"])
        self.on_issue_read = lambda: setattr(self, "latest", {})
        errors = io.StringIO()
        with redirect_stderr(errors), self.assertRaises(self.release.PreparationError):
            self.scan()
        self.assertIn("Invalid GitHub Latest release", errors.getvalue())
        self.assertEqual(self.writes, ["/issues"])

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
            self.scan(others=[older])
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
