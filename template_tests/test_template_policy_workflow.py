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
        standard = render(self.trusted, "use_repo_template_policy=true")
        strict = render(
            self.required, "use_repo_template_policy=true",
            "repo_template_policy_ruleset_source=true",
        )
        self.assertEqual({"pull_request"}, set(standard["on"]))
        self.assertEqual({"pull_request", "merge_group"}, set(strict["on"]))
        self.assertEqual(["repo-template-policy"], list(standard["jobs"]))
        self.assertEqual(["repo-template-policy-required"], list(strict["jobs"]))
        for directory, workflow in ((self.trusted, standard), (self.required, strict)):
            with self.subTest(workflow=directory.name):
                lint = subprocess.run(
                    ["actionlint", str(directory / WORKFLOW)], cwd=directory,
                    text=True, capture_output=True, timeout=30,
                )
                self.assertEqual(0, lint.returncode, lint.stdout + lint.stderr)
                self.assertEqual({"contents": "read"}, workflow["permissions"])
                job = next(iter(workflow["jobs"].values()))
                self.assertNotIn("permissions", job)
                self.assertEqual("ubuntu-latest", job["runs-on"])
                self.assertFalse(any("secrets." in str(step) for step in job["steps"]))
                self.assertEqual(
                    ["trusted-base", "candidate", "canonical-template"],
                    [step["with"]["path"] for step in job["steps"]
                     if step.get("uses", "").startswith("actions/checkout@")],
                )
                checkouts = [step["with"] for step in job["steps"]
                             if step.get("uses", "").startswith("actions/checkout@")]
                self.assertTrue(all(step["persist-credentials"] == "false" for step in checkouts))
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
