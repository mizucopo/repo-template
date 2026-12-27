"""Exercise the generated result reader against GitHub-shaped API responses."""

import contextlib
import io
import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from template_tests.test_template_policy import create_canonical_template
from template_tests.test_template_policy_workflow import render


REPO = "example/project"
BASE, HEAD, MERGE, OTHER = (c * 40 for c in "abcd")
AUTO = "repo-template-policy-target.yml"
MANUAL = "repo-template-policy.yml"


def run(number, workflow=AUTO, *, attempt=1, started=1):
    auto = workflow == AUTO
    return {
        "id": number, "run_attempt": attempt, "status": "completed", "conclusion": "success",
        "run_started_at": f"2026-12-01T01:00:{started:02d}Z",
        "path": f".github/workflows/{workflow}", "head_sha": HEAD if auto else BASE,
        "event": "pull_request_target" if auto else "workflow_dispatch",
        "head_branch": "fix/topic" if auto else "trunk",
        "display_title": "Repository Template Policy PR #17" if auto else "Repository Template Policy",
    }


def row(pr=17, head=HEAD, base=BASE, merge=MERGE, result="Passed"):
    return (f"2026-12-01T01:00:03.0133531Z repo-template-policy pr={pr} head={head} "
            f"base={base} merge={merge} result={result}\n")


class PolicyResultTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        canonical, project = (Path(tmp.name) / d for d in ("canonical", "project"))
        create_canonical_template(canonical)
        render(project, template=canonical)
        cls.target = yaml.load((project / ".github/workflows" / AUTO).read_text(), Loader=yaml.BaseLoader)
        cls.reader = runpy.run_path(str(project / ".github/scripts/verify-template-policy.py"))

    def setUp(self):
        repo = {"full_name": REPO, "default_branch": "trunk"}
        self.pr = {
            "number": 17, "state": "open",
            "base": {"ref": "trunk", "sha": BASE, "repo": repo},
            "head": {"ref": "fix/topic", "sha": HEAD, "repo": repo},
        }
        self.refs = {"heads/trunk": BASE, "heads/fix/topic": HEAD, "pull/17/merge": MERGE}
        self.parents = [BASE, HEAD]
        self.runs = {AUTO: [run(12)], MANUAL: []}
        self.job = {"id": 34, "name": "check-pr / repo-template-policy", "conclusion": "success",
                    "status": "completed", "run_attempt": 1, "run_id": 12}
        self.log = row()
        self.calls = []

    def response(self, path, *, log=False):
        self.calls.append(path)
        if log:
            self.assertEqual("/actions/jobs/34/logs", path)
            return self.log() if callable(self.log) else self.log
        if path == "/pulls/17":
            return self.pr
        if path.startswith("/git/ref/"):
            return {"object": {"sha": self.refs[path.removeprefix("/git/ref/")]}}
        if path.startswith("/git/commits/"):
            return {"sha": path.split("/")[-1], "parents": [{"sha": sha} for sha in self.parents]}
        if path.startswith("/actions/workflows/"):
            runs = self.runs[path.split("/")[3]]
            page = runs[100:] if "&page=2" in path else runs[:100]
            return {"total_count": len(runs), "workflow_runs": page}
        if path.startswith("/actions/runs/"):
            return {"total_count": 1, "jobs": [self.job]}
        self.fail(path)

    def verify(self, success=False):
        output = io.StringIO()
        with patch.object(self.reader["PolicyAPI"], "read", side_effect=self.response), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = self.reader["main"]([REPO, "17"])
        self.assertEqual(success, result == 0, output.getvalue())
        self.assertIn("PR #17", output.getvalue())
        return output.getvalue()

    def test_target_and_manual_attempt(self):
        self.assertEqual("Repository Template Policy PR #${{ github.event.pull_request.number }}",
                         self.target["run-name"])
        self.runs[AUTO].append({**run(13, started=3), "display_title": "Repository Template Policy PR #18"})
        self.assertIn(MERGE, self.verify(True))
        self.assertIn(f"/actions/workflows/{AUTO}/runs?event=pull_request_target&head_sha={HEAD}"
                      "&branch=fix%2Ftopic&per_page=100", self.calls)
        self.assertIn(f"/actions/workflows/{MANUAL}/runs?event=workflow_dispatch&head_sha={BASE}"
                      "&branch=trunk&per_page=100", self.calls)
        self.runs[MANUAL] = [run(11, MANUAL, attempt=2, started=2)]
        self.job.update(name="repo-template-policy", run_id=11, run_attempt=2)
        self.log = row(18) + row()
        self.assertIn("Passed", self.verify(True))
        self.assertTrue(any("/runs/11/attempts/2/jobs" in path for path in self.calls))
        self.log = row(18) + row(result="Not checked")
        self.assertIn("Not checked", self.verify())

    def test_ambiguous_runs_and_wrong_scope(self):
        self.runs[MANUAL] = [run(11, MANUAL)]
        self.assertIn("Ambiguous", self.verify())
        self.runs[MANUAL] = []
        with patch.dict(self.pr, state="closed"):
            self.verify()
        with patch.dict(self.pr["head"], repo={"full_name": "fork/project"}):
            self.verify()
        with patch.dict(self.runs[AUTO][0], event="push"):
            self.verify()

    def test_rerun_of_older_run_on_second_page_takes_precedence(self):
        self.runs[AUTO] = [run(i) for i in range(100, 200)] + [run(12, attempt=2, started=3)]
        self.job.update(run_attempt=2)
        self.verify(True)
        self.assertTrue(any("&page=2" in path for path in self.calls))

    def test_requires_unique_current_result(self):
        for log in ("", row(18), row(head=OTHER), row(base=OTHER), row(merge=OTHER),
                    row() + row(), row(result="Policy violation"), row(result="Not checked"),
                    "Template policy: no unapproved managed changes\n"):
            with self.subTest(log=log):
                self.log = log
                self.verify()

    def test_failed_batch_preserves_the_verified_pr_result(self):
        self.runs[MANUAL] = [{**run(13, MANUAL, started=2), "conclusion": "failure"}]
        self.job.update(name="repo-template-policy", run_id=13, conclusion="failure")
        self.log = row(18, merge="-", result="Not checked") + row()
        self.assertIn("Passed (batch failed)", self.verify())
        self.log = row(18) + row(merge="-", result="Not checked")
        self.assertIn("Not checked", self.verify())
        self.log = row(18) + row(result="Policy violation")
        self.assertIn("Policy violation", self.verify())
        for stale in (row(base=OTHER, result="Policy violation"), row(merge=OTHER, result="Not checked"),
                      row(head=OTHER, merge="-", result="Not checked"), row(merge="-", result="Passed")):
            self.log = stale
            self.assertIn("does not match", self.verify())

    def test_no_fallback_to_an_earlier_success(self):
        for change in ({"status": "queued"}, {"conclusion": "cancelled"}, {"conclusion": "failure"}):
            with self.subTest(change=change):
                self.runs[AUTO] = [run(12), {**run(13, started=2), **change}]
                self.verify()
        self.runs[AUTO] = [run(12)]
        for change in ({"name": "other"}, {"conclusion": "skipped"}, {"run_attempt": 2}):
            with self.subTest(change=change), patch.dict(self.job, change):
                self.verify()
        self.runs[AUTO] = []
        self.verify()

    def test_requires_current_refs_and_ordered_parents(self):
        for parents in ([HEAD, BASE], [OTHER, HEAD], [BASE, OTHER], [BASE, HEAD, OTHER]):
            with self.subTest(parents=parents):
                self.parents = parents
                self.verify()
        self.parents = [BASE, HEAD]
        for ref in self.refs:
            with self.subTest(ref=ref), patch.dict(self.refs):
                def moved():
                    self.refs[ref] = OTHER
                    return row()

                self.log = moved
                self.verify()

    def test_rerun_during_lookup(self):
        def rerun():
            self.runs[AUTO] = [run(12, attempt=2)]
            return row()

        self.log = rerun
        self.verify()

    def test_log_redirect_does_not_forward_token(self):
        api = self.reader["PolicyAPI"](REPO)
        with patch.dict(os.environ, GH_TOKEN="test-only"), \
                patch.object(self.reader["request"], "build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = row().encode()
            self.assertEqual(row(), api.read("/actions/jobs/34/logs", log=True))
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual("Bearer test-only", req.get_header("Authorization"))
            redirect = opener.call_args.args[0]
            other = redirect.redirect_request(req, None, 302, "", {}, "https://logs.example/file")
            self.assertIsNone(other.get_header("Authorization"))
            with self.assertRaises(self.reader["PreparationError"]):
                redirect.redirect_request(req, None, 302, "", {}, "http://logs.example/file")

    def test_gh_log_with_terminal_escapes_is_captured_only(self):
        api = self.reader["PolicyAPI"](REPO)
        denied = subprocess.CompletedProcess([], 1, b"", b"pass --allow-escape-sequences")
        log = "\x1b[36;1mcommand\x1b[0m\n" + row()
        ok = subprocess.CompletedProcess([], 0, log.encode(), b"")
        with patch.dict(os.environ, GH_TOKEN=""), patch("shutil.which", return_value="/bin/gh"), \
                patch("subprocess.run", side_effect=[denied, ok]) as get:
            self.assertEqual(log, api.read("/actions/jobs/34/logs", log=True))
            initial, retried = get.call_args_list
            self.assertEqual(initial.args[0] + ["--allow-escape-sequences"], retried.args[0])
            self.assertTrue(retried.kwargs["capture_output"])
