"""Exercise the dedicated GitHub App with local webhook and GitHub API fixtures."""

import hashlib
import hmac
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from policy_app.__main__ import http_handler
from policy_app.github import GitHub, Retry, Target
from policy_app.service import CHECK_NAME, Queue, process, reconcile, resolve
from policy_app.worker import offline_check, run_checker

TARGET = Target("example/consumer", 123, 321)
BASE, HEAD, MERGE, OLD_BASE = (letter * 40 for letter in "abcd")
SECRET = b"fixture only"


class FakeGitHub:
    app_id = 77

    def __init__(self):
        self.branch_tip = BASE
        self.head = HEAD
        self.merge = MERGE
        self.mergeable = True
        self.state = "open"
        self.runs = []

    def read(self, target, suffix=""):
        if target != TARGET:
            raise AssertionError(target)
        if not suffix:
            return {"id": 123, "full_name": "example/consumer", "private": False, "default_branch": "main"}
        if suffix == "/branches/main":
            return {"commit": {"sha": self.branch_tip}}
        if suffix.startswith("/pulls?"):
            return [{"number": 14}]
        if suffix == "/pulls/14":
            return {
                "number": 14, "state": self.state, "mergeable": self.mergeable,
                "base": {"repo": {"id": 123}, "ref": "main", "sha": OLD_BASE},
                "head": {"sha": self.head}, "merge_commit_sha": self.merge,
            }
        raise AssertionError(suffix)

    def checks(self, target, suffix, data=None):
        if target != TARGET:
            raise AssertionError(target)
        if suffix == "/check-runs" and data:
            result = {**data, "app": {"id": self.app_id}}
            self.runs.append(result)
            return result
        if suffix.startswith(f"/commits/{self.merge}/check-runs?"):
            return {"check_runs": self.runs}
        raise AssertionError(suffix)


class PolicyAppTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = Queue(root / "queue.sqlite")
        self.api = FakeGitHub()

    def app_server(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), http_handler(self.queue, {TARGET.repository_id: TARGET}, SECRET)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def send(self, server, event, identifier, payload, *, valid=True):
        body = json.dumps(payload).encode()
        signature = hmac.new(SECRET if valid else b"other fixture", body, hashlib.sha256).hexdigest()
        request = Request(f"http://127.0.0.1:{server.server_port}/webhook", body, {
            "X-GitHub-Event": event, "X-GitHub-Delivery": identifier,
            "X-Hub-Signature-256": "sha256=" + signature,
        })
        try:
            with urlopen(request, timeout=5) as response:
                return response.status
        except HTTPError as error:
            with error:
                return error.code

    @staticmethod
    def pr_payload():
        return {"repository": {"id": 123, "full_name": "example/consumer", "default_branch": "main"},
                "installation": {"id": 321}, "action": "synchronize", "number": 14}

    def test_signed_http_delivery_is_durable_and_duplicate_is_idempotent(self):
        server = self.app_server()
        payload = self.pr_payload()
        self.assertEqual(401, self.send(server, "pull_request", "first", payload, valid=False))
        self.assertIsNone(self.queue.next())
        self.assertEqual(202, self.send(server, "pull_request", "first", payload))
        restarted = Queue(self.queue.path)
        started = restarted.next()
        self.assertEqual((123, 14, 0, 0), started)
        self.assertEqual(202, self.send(server, "pull_request", "first", payload))
        self.assertEqual(started, restarted.next())
        self.assertEqual(202, self.send(server, "pull_request", "replayed", payload))
        self.assertEqual(started, restarted.next())
        payload["action"] = "ready_for_review"
        self.assertEqual(202, self.send(server, "pull_request", "second", payload))
        restarted.finish(started, retry=False)
        current = restarted.next()
        self.assertEqual((123, 14, 1, 0), current)
        process(self.api, Mock(return_value=True), TARGET, current[1])
        restarted.finish(current, retry=False)
        self.assertIsNone(restarted.next())
        self.assertEqual(MERGE, self.api.runs[0]["head_sha"])

    def test_push_and_reconciliation_queue_open_pr_without_a_pr_webhook(self):
        server = self.app_server()
        payload = self.pr_payload()
        payload.update(ref="refs/heads/feature", deleted=False)
        self.assertEqual(202, self.send(server, "push", "feature", payload))
        self.assertIsNone(self.queue.next())
        payload["ref"] = "refs/heads/main"
        self.assertEqual(202, self.send(server, "push", "main", payload))
        job = self.queue.next()
        self.assertEqual((123, 0, 0, 0), job)
        reconcile(self.api, self.queue, TARGET)
        self.queue.finish(job, retry=False)
        self.assertEqual((123, 14, 0, 0), self.queue.next())
        self.assertIn(123, self.queue.status()["last_reconciliation"])

    def test_exact_current_merge_results_and_idempotent_post(self):
        for passed in (True, False):
            with self.subTest(passed=passed):
                self.api.runs.clear()
                candidate = resolve(self.api, TARGET, 14)
                self.assertEqual((BASE, HEAD, MERGE), (candidate.base, candidate.head, candidate.merge))
                worker = Mock(return_value=passed)
                process(self.api, worker, TARGET, 14)
                process(self.api, worker, TARGET, 14)
                worker.assert_called_once_with(candidate)
                result, = self.api.runs
                self.assertEqual((CHECK_NAME, MERGE, "success" if passed else "failure"),
                                 (result["name"], result["head_sha"], result["conclusion"]))
                self.assertEqual(candidate.key, result["external_id"])

    def test_moved_or_unavailable_candidate_is_never_reported(self):
        def move(_candidate):
            self.api.branch_tip = OLD_BASE
            return True

        with self.assertRaisesRegex(Retry, "changed"):
            process(self.api, move, TARGET, 14)
        self.api.mergeable = None
        with self.assertRaisesRegex(Retry, "no current merge candidate"):
            process(self.api, Mock(), TARGET, 14)
        self.api.state = "closed"
        worker = Mock()
        process(self.api, worker, TARGET, 14)
        worker.assert_not_called()
        self.assertEqual([], self.api.runs)

    def test_mismatched_parent_stops_before_loading_checker(self):
        with patch("policy_app.worker.git", side_effect=[
            (BASE + "\n").encode(), f"tree {MERGE}\nparent {OLD_BASE}\nparent {HEAD}\n\n".encode(),
        ]) as git:
            with self.assertRaisesRegex(Retry, "parents do not match"):
                offline_check("/input", "/template", BASE, HEAD, MERGE)
            self.assertEqual(2, git.call_count)

    def test_checker_execution_errors_are_retried_and_policy_violations_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "checker.py"
            for message in (
                'raise OSError("temporary read failure")',
                'raise ValueError("canonical Copier render failed; check the approved answers and revision")',
            ):
                with self.subTest(message=message):
                    script.write_text(f"def check(*args):\n    {message}\n")
                    with self.assertRaises(Retry):
                        run_checker(script, "/input", "/template", MERGE)
            script.write_text('def check(*args):\n    raise ValueError("unapproved local changes")\n')
            self.assertFalse(run_checker(script, "/input", "/template", MERGE))

    def test_installation_tokens_use_one_repo_and_separate_permissions(self):
        api = GitHub(77)
        api.jwt = Mock(return_value="fixture jwt")
        api.request = Mock(return_value={"token": "fixture token", "expires_at": "2999-01-01T00:00:00Z"})
        api.token(TARGET, checks=False)
        api.token(TARGET, checks=False)
        api.token(TARGET, checks=True)
        arguments = [call.args for call in api.request.call_args_list]
        self.assertEqual([
            ("/app/installations/321/access_tokens", "fixture jwt",
             {"repository_ids": [123], "permissions": {"contents": "read", "pull_requests": "read"}}),
            ("/app/installations/321/access_tokens", "fixture jwt",
             {"repository_ids": [123], "permissions": {"checks": "write"}}),
        ], arguments)
