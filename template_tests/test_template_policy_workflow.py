import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = ".github/workflows/repo-template-policy.yml"
PR_EVENT = ".github/workflows/repo-template-policy-pr.yml"
SCHEDULED = ".github/workflows/repo-template-policy-scheduled.yml"
CHECKER = ".github/scripts/check-template-policy.py"


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), *args],
        text=True, stderr=subprocess.STDOUT, timeout=30,
    ).strip()


def record(repo, message):
    git(repo, "add", "--all")
    git(
        repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", message,
    )
    return git(repo, "rev-parse", "HEAD")


def render(dest, *answers):
    subprocess.run(
        [sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks",
         "--defaults", "--vcs-ref", "HEAD", *sum((["-d", value] for value in answers), []),
         str(REPO), str(dest)],
        text=True, capture_output=True, check=True, timeout=120,
    )
    return yaml.load((dest / WORKFLOW).read_text(), Loader=yaml.BaseLoader)


class TemplatePolicyWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.trusted = self.root / "trusted-base"
        self.required = self.root / "ruleset-source"

    def test_render_advisory_and_required_workflows(self):
        self.assertIsNotNone(shutil.which("actionlint"), "actionlint required")
        # The plain profile gets the same guard without opting in.
        standard = render(self.trusted)
        strict = render(
            self.required, "use_repo_template_policy=true",
            "repo_template_policy_ruleset_source=true",
        )
        signal = yaml.load((self.trusted / PR_EVENT).read_text(), Loader=yaml.BaseLoader)
        scheduled = yaml.load((self.trusted / SCHEDULED).read_text(), Loader=yaml.BaseLoader)
        self.assertEqual({"workflow_run", "workflow_dispatch", "workflow_call"}, set(standard["on"]))
        self.assertEqual({"pull_request"}, set(signal["on"]))
        self.assertEqual(
            ["opened", "reopened", "synchronize", "ready_for_review", "edited"],
            signal["on"]["pull_request"]["types"],
        )
        self.assertEqual({"workflows": [signal["name"]], "types": ["completed"]}, standard["on"]["workflow_run"])
        self.assertEqual({}, signal["permissions"])
        self.assertEqual([{"name": "Signal the default-branch policy workflow", "run": "exit 0"}],
                         signal["jobs"]["signal"]["steps"])
        self.assertEqual({"schedule": [{"cron": "23 * * * *"}]}, scheduled["on"])
        self.assertEqual({"contents": "read", "pull-requests": "read"}, scheduled["permissions"])
        self.assertEqual({"check-open-prs": {"uses": f"./{WORKFLOW}"}}, scheduled["jobs"])
        self.assertEqual({"pull_request", "merge_group"}, set(strict["on"]))
        self.assertFalse((self.required / PR_EVENT).exists())
        self.assertFalse((self.required / SCHEDULED).exists())
        self.assertEqual(["resolve-policy-prs", "repo-template-policy"], list(standard["jobs"]))
        self.assertEqual(["repo-template-policy-required"], list(strict["jobs"]))
        for directory, workflow in ((self.trusted, standard), (self.required, strict)):
            with self.subTest(workflow=directory.name):
                paths = [str(directory / WORKFLOW)]
                if directory == self.trusted:
                    paths.extend(str(directory / path) for path in (PR_EVENT, SCHEDULED))
                lint = subprocess.run(
                    ["actionlint", *paths], cwd=directory,
                    text=True, capture_output=True, timeout=30,
                )
                self.assertEqual(0, lint.returncode, lint.stdout + lint.stderr)
                self.assertEqual({"contents": "read"}, workflow["permissions"])
                job = list(workflow["jobs"].values())[-1]
                self.assertNotIn("permissions", job)
                self.assertEqual("ubuntu-latest", job["runs-on"])
                self.assertFalse(any("secrets." in str(step) for step in job["steps"]))
                self.assertEqual(
                    (["trusted-base", "candidate", "canonical-template"] if directory == self.required
                     else ["trusted-base", "canonical-template"]),
                    [step["with"]["path"] for step in job["steps"]
                     if step.get("uses", "").startswith("actions/checkout@")],
                )
                checkouts = [step["with"] for step in job["steps"]
                             if step.get("uses", "").startswith("actions/checkout@")]
                self.assertTrue(all(step["persist-credentials"] == "false" for step in checkouts))
        standard_job = standard["jobs"]["repo-template-policy"]
        resolver = standard["jobs"]["resolve-policy-prs"]
        self.assertIn(f"github.event.workflow_run.path == '{PR_EVENT}'", resolver["if"])
        self.assertIn("github.event.workflow_run.event == 'pull_request'", resolver["if"])
        self.assertIn("github.event_name == 'schedule'", resolver["if"])
        self.assertIn("github.event_name == 'workflow_dispatch'", resolver["if"])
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
        job = strict["jobs"]["repo-template-policy-required"]
        self.assertEqual(
            "github.event_name == 'pull_request' || github.event_name == 'merge_group'",
            job["if"],
        )
        self.assertEqual(
            "${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha }}",
            job["env"]["POLICY_BASE_SHA"],
        )
        self.assertEqual("${{ github.sha }}", job["env"]["POLICY_CANDIDATE_SHA"])
        self.assertEqual("${{ env.POLICY_BASE_SHA }}", job["steps"][1]["with"]["ref"])
        self.assertEqual("${{ env.POLICY_CANDIDATE_SHA }}", job["steps"][2]["with"]["ref"])

    def test_resolves_prs_from_signals_and_independent_events(self):
        standard = render(self.trusted)
        resolve = standard["jobs"]["resolve-policy-prs"]["steps"][0]["run"]
        stub = self.root / "gh"
        stub.write_text("#!/bin/bash\n[[ $* == \"api --method GET repos/example/project/pulls --paginate "
                        "-f state=open -f $TEST_GH_FILTER -F per_page=100\" ]] || exit 1\n"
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
            "POLICY_BASE_REPO_ID": "123",
            "POLICY_BASE_BRANCH": "trunk",
        }

        def pr(number, repo_id, *, sha=head, base="trunk"):
            return {"number": number, "state": "open", "head": {"sha": sha, "ref": "topic", "repo": {"id": repo_id}},
                    "base": {"ref": base, "repo": {"id": 123}}}

        def resolve_pages(repo_id, *pages, status="0", event="workflow_run", ref="refs/heads/trunk"):
            output.write_text("")
            summary.write_text("")
            signal = event == "workflow_run"
            return subprocess.run(
                ["bash", "-eo", "pipefail", "-c", resolve], cwd=self.root,
                env={**env, "GITHUB_EVENT_NAME": event, "GITHUB_REF": ref,
                     "POLICY_HEAD_OWNER": "example" if signal else "",
                     "POLICY_HEAD_BRANCH": "topic" if signal else "",
                     "POLICY_HEAD_SHA": head if signal else "",
                     "POLICY_HEAD_REPO_ID": str(repo_id) if signal else "",
                     "POLICY_DEFAULT_BRANCH": "" if event == "schedule" else "trunk",
                     "TEST_GH_FILTER": "head=example:topic" if signal else "base=trunk",
                     "TEST_GH_STATUS": status,
                     "TEST_GH_RESPONSE": "\n".join(map(json.dumps, pages))},
                text=True, capture_output=True, timeout=30,
            )

        same_repo = resolve_pages(123, [pr(17, 123)])
        self.assertEqual(0, same_repo.returncode, same_repo.stdout + same_repo.stderr)
        self.assertEqual(f'prs=[{{"number":17,"head":"{head}"}}]\n', output.read_text())
        fork = resolve_pages(456, [pr(17, 123)], [pr(21, 456, base="release"), pr(22, 456)])
        self.assertEqual(0, fork.returncode, fork.stdout + fork.stderr)
        self.assertEqual(f'prs=[{{"number":22,"head":"{head}"}}]\n', output.read_text())
        other_base = resolve_pages(456, [pr(21, 456, base="release")])
        self.assertEqual(0, other_base.returncode, other_base.stdout + other_base.stderr)
        self.assertEqual("", output.read_text())
        stale = resolve_pages(456, [pr(22, 456, sha="b" * 40)])
        self.assertNotEqual(0, stale.returncode)
        self.assertIn("No open PR matches", stale.stderr)
        ambiguous = resolve_pages(456, [pr(22, 456), pr(23, 456)])
        self.assertNotEqual(0, ambiguous.returncode)
        self.assertIn("More than one open PR matches", ambiguous.stderr)
        api_error = resolve_pages(456, [pr(22, 456)], status="1")
        self.assertNotEqual(0, api_error.returncode)
        self.assertEqual("", output.read_text())
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                second_head = "b" * 40
                result = resolve_pages(None, [pr(17, 123)], [pr(22, 456, sha=second_head)], event=event)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertEqual(
                    [{"number": 17, "head": head}, {"number": 22, "head": second_head}],
                    json.loads(output.read_text().removeprefix("prs=")),
                )
        empty = resolve_pages(None, [], event="schedule")
        self.assertEqual(0, empty.returncode, empty.stdout + empty.stderr)
        self.assertEqual("", output.read_text())
        self.assertIn("No open PRs to inspect", summary.read_text())
        missing_list = resolve_pages(None, event="schedule")
        self.assertNotEqual(0, missing_list.returncode)
        self.assertIn("Missing or invalid PR list", missing_list.stderr)
        wrong_scope = resolve_pages(None, [pr(21, 456, base="release")], event="schedule")
        self.assertNotEqual(0, wrong_scope.returncode)
        self.assertIn("outside the requested open PR list", wrong_scope.stderr)
        wrong_ref = resolve_pages(None, [], event="workflow_dispatch", ref="refs/heads/topic")
        self.assertNotEqual(0, wrong_ref.returncode)
        self.assertIn("Run the policy check from the default branch", wrong_ref.stdout)
        self.assertEqual("", output.read_text())

    def test_advisory_fetches_and_validates_exact_merge_without_checkout(self):
        standard = render(self.trusted, "use_repo_template_policy=true")
        steps = standard["jobs"]["repo-template-policy"]["steps"]
        answers = self.trusted / ".copier-answers.yml"
        answers.write_text(answers.read_text().replace(str(REPO), "gh:mizucopo/repo-template"))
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
        git(source, "update-ref", "refs/pull/17/merge", merge)
        git(source, "update-ref", "refs/pull/18/merge", stale_merge)
        git(self.trusted, "remote", "add", "origin", source.as_uri())
        git(self.root, "clone", "--quiet", "--no-local", str(REPO), "canonical-template")
        env = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "COPIER_CACHE_DIR": str(self.root / "copier-cache"),
            "POLICY_BASE_SHA": base,
            "POLICY_READ_TOKEN": "test-only",
            "GITHUB_STEP_SUMMARY": str(self.root / "summary"),
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "example/project",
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

        result = check((17, head))
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(base, git(self.trusted, "rev-parse", "HEAD"))
        self.assertFalse((self.trusted / "product-note.txt").exists())
        self.assertFalse((self.root / "candidate").exists())
        self.assertIn("no unapproved managed changes", result.stdout)

        git(source, "switch", "-c", "unapproved-topic", head)
        signal = source / PR_EVENT
        signal.write_text(signal.read_text().replace("name: Repository Template Policy PR Event", "name: Renamed notification", 1))
        renamed_head = record(source, "Rename managed notification")
        (source / PR_EVENT).unlink()
        removed_head = record(source, "Remove managed notification")
        for number, changed_head in ((19, renamed_head), (20, removed_head)):
            git(source, "switch", "-c", f"unapproved-merge-{number}", base)
            git(source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "merge", "--no-ff", changed_head, "-m", "Simulate unapproved GitHub merge ref")
            git(source, "update-ref", f"refs/pull/{number}/merge", "HEAD")
        self.assertFalse((source / PR_EVENT).exists())
        # A scheduled run receives the head from GitHub's PR list, even when
        # the proposed merge contains no notification workflow to run.
        rejected = check((19, renamed_head), (20, removed_head), (17, head))
        self.assertNotEqual(0, rejected.returncode)
        self.assertEqual(2, rejected.stderr.count("unapproved local changes"))
        self.assertEqual(2, rejected.stderr.count(PR_EVENT))
        self.assertIn("no unapproved managed changes", rejected.stdout)
        self.assertTrue((self.trusted / PR_EVENT).exists())
        summary = (self.root / "summary").read_text()
        self.assertIn(f"/pull/19) at `{renamed_head}`", summary)
        self.assertIn(f"/pull/20) at `{removed_head}`", summary)
        self.assertEqual(2, summary.count("Failed. See the job log for details."))

        wrong_source = check((17, base))
        self.assertNotEqual(0, wrong_source.returncode)
        self.assertIn("does not match the selected base and head", wrong_source.stdout)
        wrong_base = check((18, head))
        self.assertNotEqual(0, wrong_base.returncode)
        self.assertIn("does not match the selected base and head", wrong_base.stdout)
        invalid_base = step_result(steps[0], POLICY_BASE_SHA="")
        self.assertNotEqual(0, invalid_base.returncode)
        missing_ref = check((21, head))
        self.assertNotEqual(0, missing_ref.returncode)
        self.assertIn("Could not read the proposed merge for PR #21", missing_ref.stdout)

    def test_required_job_runs_checker_and_fails_closed(self):
        render(self.trusted, "use_repo_template_policy=true")
        strict = render(
            self.required, "use_repo_template_policy=true",
            "repo_template_policy_ruleset_source=true",
        )
        steps = strict["jobs"]["repo-template-policy-required"]["steps"]
        self.assertIn("python -I trusted-base/", steps[-1]["run"])
        answers = self.trusted / ".copier-answers.yml"
        answers.write_text(answers.read_text().replace(str(REPO), "gh:mizucopo/repo-template"))
        git(self.trusted, "init", "--quiet")
        base_sha = record(self.trusted, "Install normal policy on base")
        candidate = self.root / "candidate"
        git(self.root, "clone", "--quiet", str(self.trusted), str(candidate))
        (candidate / "product-note.txt").write_text("Ordinary candidate data.\n")
        candidate_sha = record(candidate, "Update project data")
        git(self.root, "clone", "--quiet", "--no-local", str(REPO), "canonical-template")
        env = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "COPIER_CACHE_DIR": str(self.root / "copier-cache"),
            "POLICY_BASE_SHA": base_sha,
            "POLICY_CANDIDATE_SHA": candidate_sha,
        }

        def step_result(step, **overrides):
            return subprocess.run(
                ["bash", "-eo", "pipefail", "-c", step["run"]], cwd=self.root,
                env={**env, **overrides}, text=True, capture_output=True, timeout=240,
            )

        valid_input = step_result(steps[0])
        self.assertEqual(0, valid_input.returncode, valid_input.stdout + valid_input.stderr)
        missing_input = step_result(steps[0], POLICY_CANDIDATE_SHA="")
        self.assertEqual(1, missing_input.returncode, missing_input.stdout + missing_input.stderr)
        self.assertIn("did not provide both exact policy input commits", missing_input.stdout)

        success = step_result(steps[-1])
        self.assertEqual(0, success.returncode, success.stdout + success.stderr)
        self.assertIn("Template policy: no unapproved managed changes", success.stdout)
        wrong_commit = step_result(steps[-1], POLICY_CANDIDATE_SHA=base_sha)
        self.assertEqual(1, wrong_commit.returncode, wrong_commit.stdout + wrong_commit.stderr)
        self.assertIn("do not match the GitHub event", wrong_commit.stdout)

        (self.trusted / CHECKER).unlink()
        without_policy = record(self.trusted, "Represent pre-adoption base")
        missing_checker = step_result(steps[-1], POLICY_BASE_SHA=without_policy)
        self.assertEqual(1, missing_checker.returncode, missing_checker.stdout + missing_checker.stderr)
        self.assertIn("Bootstrap and review the policy", missing_checker.stdout)


if __name__ == "__main__":
    unittest.main()
