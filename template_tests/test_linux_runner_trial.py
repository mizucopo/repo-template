"""Exercise the opt-in manual workflow without connecting to a runner."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml
from jinja2 import Environment

from template_tests.template_source import copy_template_source


class LinuxRunnerTrialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        source = cls.root / "template"
        copy_template_source(source)
        cls.workflows = {}
        for mode in ("smoke", "python"):
            project = cls.root / mode
            subprocess.run(
                [sys.executable, "-m", "copier", "copy", "--defaults", "-d", "use_python=true",
                 "-d", f"linux_runner_trial={mode}", str(source), str(project)],
                capture_output=True, check=True, timeout=60,
            )
            path = project / ".github/workflows/start-runner.yml"
            cls.workflows[mode] = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        cls.start = cls.workflows["smoke"]["jobs"]["start"]

    def test_only_opted_in_private_main_dispatch_can_start(self):
        self.assertEqual(self.start, self.workflows["python"]["jobs"]["start"])
        # These guards use just conjunctions and equality on typed context fields.
        expression = self.start["if"]
        self.assertNotIn("ref_protected", expression)
        allowed = Environment().compile_expression(expression.replace("&&", "and"))
        # The workflow path is composed with the GitHub Actions format function.
        def matches(github, variables):
            return allowed(github=github, vars=variables, format=str.format)

        repository = dict(default_branch="main", visibility="private", private=True)
        github = dict(event_name="workflow_dispatch", ref="refs/heads/main", ref_protected=False,
                      workflow_ref="owner/project/.github/workflows/start-runner.yml@refs/heads/main",
                      workflow_sha="a" * 40, sha="a" * 40,
                      event={"repository": repository}, repository="owner/project", repository_id="123")
        opt_in = dict(LINUX_RUNNER_TRIAL_REPOSITORY_ID="123", LINUX_RUNNER_TRIAL_REPOSITORY="owner/project")
        self.assertTrue(matches(github, opt_in))
        self.assertFalse(matches(github, {}))
        for change in (
            {"event_name": "pull_request"}, {"ref": "refs/tags/main"}, {"ref": "refs/heads/topic"},
            {"workflow_ref": "owner/project/.github/workflows/other.yml@refs/heads/main"},
            {"workflow_sha": "b" * 40}, {"workflow_sha": "", "sha": ""},
            {"repository": "other/project"}, {"repository_id": "456"},
        ):
            with self.subTest(change=change):
                self.assertFalse(matches(github | change, opt_in))
        for data in (
            {"visibility": "public", "private": False}, {"visibility": "internal", "private": True},
            {"private": True}, {"visibility": "private"}, {}, repository | {"default_branch": "trunk"},
        ):
            with self.subTest(data=data):
                event = {"repository": {"default_branch": "main"} | data}
                self.assertFalse(matches(github | {"event": event}, opt_in))

    def test_only_start_can_connect(self):
        self.assertEqual(self.start["runs-on"], "ubuntu-latest")
        self.assertEqual(self.start["permissions"], {"id-token": "write"})
        self.assertNotIn("environment", self.start)
        for legacy in ("secrets.", "RUNNER_LABEL", "RUNNER_START_USER", "ssh "):
            self.assertNotIn(legacy, str(self.start))
        self.assertNotIn("actions/checkout", str(self.start))
        _, connect, start = self.start["steps"]
        self.assertTrue(connect["uses"].startswith("tailscale/github-action@"))
        self.assertEqual(connect["with"]["audience"], "${{ vars.TS_AUDIENCE }}")
        self.assertEqual(connect["with"]["args"], "--accept-dns=false --accept-routes=false")
        self.assertEqual(start["id"], "start")
        self.assertTrue(start["uses"].startswith("actions/github-script@"))
        self.assertEqual(self.start["env"], {
            "TARGET_ID": "${{ vars.RUNNER_TAILSCALE_NODE_ID }}",
            "TARGET_IP": "${{ vars.RUNNER_TAILSCALE_IP }}",
            "START_AUDIENCE": "${{ vars.RUNNER_START_AUDIENCE }}",
            "TARGET_PORT": "${{ vars.RUNNER_START_PORT }}",
        })
        self.assertEqual(self.start["outputs"], {
            "label": "${{ steps.start.outputs.label }}",
            "attempt": "${{ steps.start.outputs.attempt }}",
        })

    def test_one_isolated_job_per_successful_start(self):
        hosted = self.root / "python/.github/workflows/pr-quality-checks.yml"
        quality = yaml.load(hosted.read_text(), Loader=yaml.BaseLoader)["jobs"]["quality-checks"]
        self.assertEqual(quality["runs-on"], "ubuntu-latest")
        for mode, workflow in self.workflows.items():
            with self.subTest(mode=mode):
                self.assertEqual(set(workflow["on"]), {"workflow_dispatch"})
                self.assertEqual(workflow["permissions"], {})
                self.assertEqual(workflow["concurrency"], {
                    "group": "linux-runner-trial", "cancel-in-progress": "false",
                })
                self.assertEqual(set(workflow["jobs"]), {"start", "trial"})
                trial = workflow["jobs"]["trial"]
                self.assertEqual(trial["needs"], "start")
                allowed = Environment().compile_expression(trial["if"].replace("&&", "and"))
                for status, label, attempt, expected in (
                    ("success", "trial-ready", "2", True), ("failure", "trial-ready", "2", False),
                    ("cancelled", "", "", False), ("skipped", "", "", False),
                    ("success", "", "2", False), ("success", "trial-ready", "1", False),
                ):
                    start = dict(result=status, outputs=dict(label=label, attempt=attempt))
                    self.assertEqual(allowed(needs={"start": start}, github={"run_attempt": "2"}), expected)
                self.assertEqual(trial["runs-on"], "${{ needs.start.outputs.label }}")
                self.assertNotIn("environment", trial)
                self.assertNotIn("secrets.", str(trial))
                self.assertNotIn("tailscale", str(trial))
                self.assertIn("ACTIONS_ID_TOKEN_REQUEST_URL", trial["steps"][0]["run"])
                if mode == "smoke":
                    self.assertEqual(len(trial["steps"]), 1)
                    self.assertNotIn("permissions", trial)
                else:
                    self.assertEqual(trial["permissions"], {"contents": "read"})
                    self.assertEqual(trial["steps"][1:], quality["steps"])

    def test_bad_connection_settings_fail_before_joining(self):
        check = self.start["steps"][0]["run"]
        env = dict(os.environ, GITHUB_REF="refs/heads/main", RUNNER_ENVIRONMENT="github-hosted",
                   GITHUB_REPOSITORY="owner/project", GITHUB_SHA="a" * 40, GITHUB_WORKFLOW_SHA="a" * 40,
                   GITHUB_WORKFLOW_REF="owner/project/.github/workflows/start-runner.yml@refs/heads/main",
                   CLIENT_ID="client", AUDIENCE="tailnet", TAG="tag:trial",
                   TARGET_IP="100.64.0.1", TARGET_ID="node1", TARGET_PORT="1234",
                   START_AUDIENCE="urn:example:trial")
        subprocess.run(["bash", "-c", check], env=env, check=True)
        for key, invalid in (
            ("GITHUB_REF", "refs/heads/MAIN"), ("RUNNER_ENVIRONMENT", "self-hosted"),
            ("GITHUB_WORKFLOW_REF", "other"), ("GITHUB_WORKFLOW_SHA", "b" * 40),
            ("CLIENT_ID", ""), ("AUDIENCE", ""), ("TAG", "tag:trial,tag:extra"),
            ("TARGET_IP", "100.63.0.1"), ("TARGET_IP", "100.128.0.1"), ("TARGET_IP", "100.64.1.256"),
            ("TARGET_IP", "100.64.0.1 -x"), ("TARGET_ID", ""), ("TARGET_PORT", "0"),
            ("TARGET_PORT", "65536"), ("TARGET_PORT", "-v"), ("START_AUDIENCE", ""),
            ("START_AUDIENCE", "urn:example:bad&arg"), ("AUDIENCE", env["START_AUDIENCE"]),
        ):
            with self.subTest(key=key, value=invalid):
                result = subprocess.run(["bash", "-c", check], env={**env, key: invalid})
                self.assertNotEqual(result.returncode, 0)

    def test_launch_protocol(self):
        script = self.start["steps"][-1]["with"]["script"]
        fixture = Path(__file__).parent / "fixtures/linux-runner-trial.cjs"
        result = subprocess.run(["node", str(fixture)], input=script, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
