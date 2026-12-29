import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from template_tests.template_source import REPO_ROOT
from template_tests.test_template_policy import CHECKER, WORKFLOW, create_canonical_template, git, record

PR_TARGET = ".github/workflows/repo-template-policy-target.yml"


def render(dest, *answers, template=REPO_ROOT):
    subprocess.run(
        [sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks",
         "--defaults", "--vcs-ref", "HEAD", *sum((["-d", value] for value in answers), []),
         str(template), str(dest)],
        text=True, capture_output=True, check=True, timeout=120,
    )
    return yaml.load((dest / WORKFLOW).read_text(), Loader=yaml.BaseLoader)


class TemplatePolicyWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.trusted = self.root / "trusted-base"

    def test_render_policy_workflows(self):
        self.assertIsNotNone(shutil.which("actionlint"), "actionlint required")
        standard = render(self.trusted)
        target = yaml.load((self.trusted / PR_TARGET).read_text(), Loader=yaml.BaseLoader)
        self.assertEqual({"workflow_dispatch", "workflow_call"}, set(standard["on"]))
        self.assertEqual(
            {"pull_request_target": {"types": ["opened", "reopened", "synchronize", "ready_for_review", "edited"]}},
            target["on"],
        )
        self.assertEqual(
            {"check-pr": {
                "if": "github.event.pull_request.state == 'open' && github.repository_id != '' && "
                      "github.event.pull_request.head.repo.id == github.repository_id && "
                      "github.event.pull_request.base.repo.id == github.repository_id && "
                      "github.event.pull_request.base.ref == github.event.repository.default_branch",
                "uses": f"./{WORKFLOW}",
            }},
            target["jobs"],
        )
        self.assertEqual({"contents": "read", "pull-requests": "read"}, target["permissions"])
        self.assertFalse((self.trusted / ".github/workflows/repo-template-policy-pr.yml").exists())
        self.assertFalse((self.trusted / ".github/workflows/repo-template-policy-scheduled.yml").exists())
        self.assertEqual(["resolve-policy-prs", "repo-template-policy"], list(standard["jobs"]))
        lint = subprocess.run(
            ["actionlint", WORKFLOW, PR_TARGET], cwd=self.trusted,
            text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(0, lint.returncode, lint.stdout + lint.stderr)
        self.assertEqual({"contents": "read"}, standard["permissions"])
        standard_job = standard["jobs"]["repo-template-policy"]
        self.assertNotIn("permissions", standard_job)
        self.assertEqual("ubuntu-latest", standard_job["runs-on"])
        self.assertNotIn("secrets.", str(standard))
        self.assertNotIn("secrets.", str(target))
        checkouts = [
            step["with"] for step in standard_job["steps"]
            if step.get("uses", "").startswith("actions/checkout@")
        ]
        self.assertEqual(["trusted-base", "canonical-template"], [step["path"] for step in checkouts])
        self.assertTrue(all(step["persist-credentials"] == "false" for step in checkouts))
        resolver = standard["jobs"]["resolve-policy-prs"]
        self.assertEqual("ubuntu-slim", resolver["runs-on"])
        self.assertEqual("3", resolver["timeout-minutes"])
        self.assertEqual({"pull-requests": "read"}, resolver["permissions"])
        self.assertEqual("resolve-policy-prs", standard_job["needs"])
        self.assertEqual("needs.resolve-policy-prs.outputs.prs != ''", standard_job["if"])
        self.assertEqual("${{ github.sha }}", standard_job["env"]["POLICY_BASE_SHA"])
        self.assertEqual("${{ needs.resolve-policy-prs.outputs.prs }}", standard_job["env"]["POLICY_PRS"])
        self.assertEqual("${{ env.POLICY_BASE_SHA }}", standard_job["steps"][1]["with"]["ref"])
        self.assertIn("--head-commit", standard_job["steps"][-1]["run"])
        self.assertIn("unset POLICY_READ_TOKEN", standard_job["steps"][-1]["run"])
        self.assertNotIn("cache:", str(standard))
        self.assertNotIn("download-artifact", str(standard))
        self.assertTrue(all("POLICY_READ_TOKEN" not in str(step) for step in standard_job["steps"][:-1]))

    def test_resolves_pr_from_target_event_or_lists_prs_manually(self):
        standard = render(self.trusted)
        resolver = standard["jobs"]["resolve-policy-prs"]["steps"][0]
        self.assertEqual("${{ github.event.pull_request.number }}", resolver["env"]["POLICY_PR_NUMBER"])
        self.assertEqual("${{ github.event.pull_request.head.sha }}", resolver["env"]["POLICY_PR_HEAD"])
        stub = self.root / "gh"
        stub.write_text("#!/bin/bash\n[[ $* == \"api --method GET repos/example/project/pulls --paginate "
                        "-f state=open -f base=trunk -F per_page=100\" ]] || exit 1\n"
                        "[[ $GITHUB_EVENT_NAME == workflow_dispatch ]] || exit 1\n"
                        "printf '%s\\n' \"$TEST_GH_RESPONSE\"\nexit \"$TEST_GH_STATUS\"\n")
        stub.chmod(0o755)
        head = "a" * 40
        output = self.root / "outputs"
        summary = self.root / "summary"
        env = {
            **os.environ,
            "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(summary),
            "GITHUB_REPOSITORY": "example/project",
            "POLICY_REPO_ID": "123",
            "POLICY_BASE_BRANCH": "trunk",
            "POLICY_DEFAULT_BRANCH": "trunk",
        }

        def pr(number, repo_id=123, *, sha=head, base="trunk", base_id=123, author="User"):
            return {
                "number": number,
                "state": "open",
                "user": {"type": author},
                "head": {"sha": sha, "repo": {"id": repo_id} if repo_id else None},
                "base": {"ref": base, "repo": {"id": base_id} if base_id else None},
            }

        def resolve_prs(*pages, status="0", event="workflow_dispatch", ref="refs/heads/trunk",
                        number="17", sha=head):
            output.write_text("")
            summary.write_text("")
            return subprocess.run(
                ["bash", "-eo", "pipefail", "-c", resolver["run"]], cwd=self.root,
                env={**env, "GITHUB_EVENT_NAME": event, "GITHUB_REF": ref,
                     "POLICY_PR_NUMBER": number, "POLICY_PR_HEAD": sha,
                     "TEST_GH_STATUS": status, "TEST_GH_RESPONSE": "\n".join(map(json.dumps, pages))},
                text=True, capture_output=True, timeout=30,
            )

        target = resolve_prs(event="pull_request_target", status="1")
        self.assertEqual(0, target.returncode, target.stdout + target.stderr)
        self.assertEqual([{"number": 17, "head": head}], json.loads(output.read_text().removeprefix("prs=")))
        invalid = resolve_prs(event="pull_request_target", number="0")
        self.assertNotEqual(0, invalid.returncode)
        self.assertIn("did not provide a valid PR number and head commit", invalid.stdout)
        missing_head = resolve_prs(event="pull_request_target", sha="")
        self.assertNotEqual(0, missing_head.returncode)
        self.assertEqual("", output.read_text())

        unsupported = [pr(22, 456), pr(23, None), pr(24, base_id=456), pr(25, base_id=None)]
        api_error = resolve_prs([pr(22)], status="1")
        self.assertNotEqual(0, api_error.returncode)
        self.assertEqual("", output.read_text())
        second_head = "b" * 40
        manual = resolve_prs([pr(17), *unsupported], [pr(26, sha=second_head, author="Bot")])
        self.assertEqual(0, manual.returncode, manual.stdout + manual.stderr)
        self.assertEqual(
            [{"number": 17, "head": head}, {"number": 26, "head": second_head}],
            json.loads(output.read_text().removeprefix("prs=")),
        )
        empty = resolve_prs([])
        self.assertEqual(0, empty.returncode)
        self.assertEqual("", output.read_text())
        self.assertIn("No open PRs to inspect", summary.read_text())
        missing_list = resolve_prs()
        self.assertNotEqual(0, missing_list.returncode)
        self.assertIn("Missing or invalid PR list", missing_list.stderr)
        wrong_scope = resolve_prs([pr(21, base="release")])
        self.assertNotEqual(0, wrong_scope.returncode)
        self.assertIn("outside the requested open PR list", wrong_scope.stderr)
        wrong_ref = resolve_prs([], ref="refs/heads/topic")
        self.assertNotEqual(0, wrong_ref.returncode)
        self.assertIn("Run the policy check from the default branch", wrong_ref.stdout)
        self.assertEqual("", output.read_text())

    def test_advisory_fetches_and_validates_exact_merge_without_checkout(self):
        canonical = self.root / "canonical-template"
        create_canonical_template(canonical)
        standard = render(self.trusted, template=canonical)
        steps = standard["jobs"]["repo-template-policy"]["steps"]
        answers = self.trusted / ".copier-answers.yml"
        answers.write_text(answers.read_text().replace(str(canonical), "gh:mizucopo/repo-template"))
        git(self.trusted, "init", "--quiet", "-b", "main")
        stale_base = record(self.trusted, "Install common policy")
        source = self.root / "pull-source"
        git(self.root, "clone", "--quiet", str(self.trusted), str(source))
        git(source, "switch", "-c", "topic")
        (source / "product-note.txt").write_text("Candidate data only.\n")
        head = record(source, "Update product data")
        git(source, "switch", "main")
        git(source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "merge", "--no-ff", "topic", "-m", "Simulate old GitHub merge ref")
        stale_merge = git(source, "rev-parse", "HEAD")
        # The PR can still report stale_base after the default branch advances.
        (self.trusted / "base-note.txt").write_text("Default branch advanced.\n")
        base = record(self.trusted, "Advance default branch")
        git(source, "switch", "-c", "latest-base", stale_base)
        git(source, "fetch", "origin", "main")
        git(source, "merge", "--ff-only", "FETCH_HEAD")
        git(source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "merge", "--no-ff", "topic", "-m", "Simulate current GitHub merge ref")
        merge = git(source, "rev-parse", "HEAD")
        git(source, "update-ref", "refs/heads/main", base)
        for number in (17, 18, 21):
            git(source, "update-ref", f"refs/pull/{number}/head", head)
        git(source, "update-ref", "refs/pull/17/merge", merge)
        git(source, "update-ref", "refs/pull/18/merge", stale_merge)
        git(self.trusted, "remote", "add", "origin", source.as_uri())
        env = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "COPIER_CACHE_DIR": str(self.root / "copier-cache"),
            "POLICY_BASE_SHA": base,
            "POLICY_READ_TOKEN": "test-only",
            "GITHUB_STEP_SUMMARY": str(self.root / "summary"),
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "example/project",
            "GITHUB_REF": "refs/heads/main",
        }

        def step_result(step, **overrides):
            return subprocess.run(
                ["bash", "-eo", "pipefail", "-c", step["run"]], cwd=self.root,
                env={**env, **overrides}, text=True, capture_output=True, timeout=240,
            )

        valid = step_result(steps[0])
        self.assertEqual(0, valid.returncode, valid.stdout + valid.stderr)

        def check(*prs):
            return step_result(steps[-1], POLICY_PRS=json.dumps([
                {"number": number, "head": sha} for number, sha in prs
            ]))

        def assert_results(run, *expected):
            lines = [line for line in run.stdout.splitlines() if line.startswith("repo-template-policy ")]
            self.assertEqual([
                f"repo-template-policy pr={number} head={sha} base={base} merge={candidate} result={verdict}"
                for number, sha, candidate, verdict in expected
            ], lines)

        passed = (17, head, merge, "Passed")
        result = check((17, head))
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        assert_results(result, passed)
        self.assertEqual(base, git(self.trusted, "rev-parse", "HEAD"))
        self.assertFalse((self.trusted / "product-note.txt").exists())
        self.assertFalse((self.root / "candidate").exists())
        self.assertIn("no unapproved managed changes", result.stdout)

        git(source, "switch", "-c", "unapproved-topic", head)
        trigger = source / PR_TARGET
        trigger.write_text(trigger.read_text().replace("name: Repository Template Policy PR", "name: Renamed policy", 1))
        renamed_head = record(source, "Rename managed trigger")
        trigger.unlink()
        removed_head = record(source, "Remove managed trigger")
        rejected_merges = {}
        for number, changed_head in ((19, renamed_head), (20, removed_head)):
            git(source, "switch", "-c", f"unapproved-merge-{number}", base)
            git(source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "merge", "--no-ff", changed_head, "-m", "Simulate unapproved GitHub merge ref")
            git(source, "update-ref", f"refs/pull/{number}/merge", "HEAD")
            git(source, "update-ref", f"refs/pull/{number}/head", changed_head)
            rejected_merges[number] = git(source, "rev-parse", "HEAD")
        self.assertFalse((source / PR_TARGET).exists())
        # The base workflow examines the merge candidate even when its copy of the trigger is gone.
        rejected = check((19, renamed_head), (20, removed_head), (18, head), (17, head))
        self.assertNotEqual(0, rejected.returncode)
        assert_results(
            rejected,
            (19, renamed_head, rejected_merges[19], "Policy violation"),
            (20, removed_head, rejected_merges[20], "Policy violation"),
            (18, head, "-", "Not checked"),
            passed,
        )
        self.assertEqual(2, rejected.stderr.count("unapproved local changes"))
        self.assertEqual(2, rejected.stderr.count(PR_TARGET))
        self.assertIn("no unapproved managed changes", rejected.stdout)
        self.assertTrue((self.trusted / PR_TARGET).exists())
        summary = (self.root / "summary").read_text()
        self.assertIn(f"/pull/19) at `{renamed_head}`", summary)
        self.assertIn(f"/pull/20) at `{removed_head}`", summary)
        self.assertEqual(2, summary.count("Policy violation."))
        self.assertEqual(1, summary.count("Not checked."))
        self.assertIn("stale after 3 attempts", summary)
        self.assertTrue(summary.rstrip().endswith("Passed."))

        wrong_source = check((17, base))
        self.assertNotEqual(0, wrong_source.returncode)
        assert_results(wrong_source, (17, base, "-", "Not checked"))
        self.assertIn("PR #17 not checked. Base or head changed", wrong_source.stdout)
        invalid_base = step_result(steps[0], POLICY_BASE_SHA="")
        self.assertNotEqual(0, invalid_base.returncode)
        missing_ref = check((21, head))
        self.assertNotEqual(0, missing_ref.returncode)
        assert_results(missing_ref, (21, head, "-", "Not checked"))
        self.assertIn("PR #21 not checked. Merge candidate unavailable", missing_ref.stdout)

        # Change the remote between fetches without relying on real-time races.
        pause = self.root / "sleep"
        env["PATH"] = str(self.root) + os.pathsep + env["PATH"]
        for ref, replacement in (
            ("refs/heads/main", stale_base),
            ("refs/pull/18/head", renamed_head),
            ("refs/pull/18/merge", merge),
        ):
            with self.subTest(ref=ref):
                original = git(source, "rev-parse", ref)
                pause.write_text(f"#!/bin/sh\ngit -C pull-source update-ref {ref} {replacement}\n")
                pause.chmod(0o755)
                retry = check((18, head))
                git(source, "update-ref", ref, original)
                if ref.endswith("/merge"):
                    self.assertEqual(0, retry.returncode, retry.stdout + retry.stderr)
                    assert_results(retry, (18, head, merge, "Passed"))
                else:
                    self.assertNotEqual(0, retry.returncode)
                    assert_results(retry, (18, head, "-", "Not checked"))
                    self.assertIn("PR #18 not checked. Base or head changed", retry.stdout)
                    self.assertNotIn("no unapproved managed changes", retry.stdout)

        # Neither a Git error nor Python's generic failure proves a policy violation.
        policy = runpy.run_path(str(self.trusted / CHECKER))
        with self.assertRaises(subprocess.CalledProcessError):
            policy["ancestor"](canonical, "HEAD", "missing-commit")
        checker = self.root / "python"
        checker.write_text("#!/bin/sh\nexit 1\n")
        checker.chmod(0o755)
        failed = check((17, head))
        self.assertNotEqual(0, failed.returncode)
        assert_results(failed, (17, head, merge, "Not checked"))
        self.assertIn("PR #17 not checked. The policy checker could not complete", failed.stdout)

        # The check itself may finish after the PR has advanced.
        checker.write_text(f"#!/bin/sh\ngit -C pull-source update-ref refs/pull/17/head {renamed_head}\n")
        changed = check((17, head))
        self.assertNotEqual(0, changed.returncode)
        assert_results(changed, (17, head, merge, "Not checked"))
        self.assertIn("PR #17 not checked. Base or head changed during the check", changed.stdout)

        (self.trusted / CHECKER).unlink()
        without_policy = record(self.trusted, "Represent pre-adoption base")
        missing_checker = step_result(steps[-1], POLICY_BASE_SHA=without_policy)
        self.assertNotEqual(0, missing_checker.returncode)
        self.assertIn("Bootstrap and review the policy", missing_checker.stdout)


if __name__ == "__main__":
    unittest.main()
