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

    def test_only_protected_private_main_dispatch_can_start(self):
        self.assertEqual(self.start, self.workflows["python"]["jobs"]["start"])
        # These guards use just conjunctions and equality on typed context fields.
        allowed = Environment().compile_expression(self.start["if"].replace("&&", "and"))
        repository = dict(default_branch="main", visibility="private", private=True)
        github = dict(event_name="workflow_dispatch", ref="refs/heads/main", ref_protected=True,
                      event={"repository": repository}, repository="owner/project", repository_id="123")
        opt_in = dict(LINUX_RUNNER_TRIAL_REPOSITORY_ID="123", LINUX_RUNNER_TRIAL_REPOSITORY="owner/project")
        self.assertTrue(allowed(github=github, vars=opt_in))
        self.assertFalse(allowed(github=github, vars={}))
        for change in (
            {"event_name": "pull_request"}, {"ref": "refs/tags/main"}, {"ref": "refs/heads/topic"},
            {"ref_protected": False}, {"repository": "other/project"}, {"repository_id": "456"},
        ):
            with self.subTest(change=change):
                self.assertFalse(allowed(github=github | change, vars=opt_in))
        for data in (
            {"visibility": "public", "private": False}, {"visibility": "internal", "private": True},
            {"private": True}, {"visibility": "private"}, {}, repository | {"default_branch": "trunk"},
        ):
            with self.subTest(data=data):
                event = {"repository": {"default_branch": "main"} | data}
                self.assertFalse(allowed(github=github | {"event": event}, vars=opt_in))

    def test_only_start_can_connect(self):
        self.assertEqual(self.start["runs-on"], "ubuntu-latest")
        self.assertEqual(self.start["permissions"], {"id-token": "write"})
        self.assertEqual(self.start["environment"], "runner-start")
        _, connect, start = self.start["steps"]
        self.assertTrue(connect["uses"].startswith("tailscale/github-action@"))
        self.assertEqual(connect["with"]["audience"], "${{ vars.TS_AUDIENCE }}")
        self.assertEqual(connect["with"]["args"], "--accept-dns=false --accept-routes=false")
        self.assertEqual(start["id"], "start")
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
                self.assertEqual(trial["if"], "needs.start.result == 'success' && "
                                 "needs.start.outputs.label != '' && needs.start.outputs.attempt == github.run_attempt")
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
                   CLIENT_ID="client", AUDIENCE="audience", TAG="tag:trial", START_USER="trial",
                   LABEL="isolated-trial", HOST="100.64.0.1", HAS_KEYS="true")
        subprocess.run(["bash", "-c", check], env=env, check=True)
        for key, invalid in (
            ("GITHUB_REF", "refs/heads/MAIN"), ("RUNNER_ENVIRONMENT", "self-hosted"),
            ("CLIENT_ID", ""), ("AUDIENCE", ""), ("TAG", "tag:trial,tag:extra"),
            ("HOST", "100.63.0.1"), ("HOST", "100.128.0.1"), ("HOST", "100.64.1.256"),
            ("HOST", "100.64.0.1 -oProxyCommand=x"), ("START_USER", "-other"), ("START_USER", "root"),
            ("LABEL", ""), ("LABEL", "self-hosted"), ("LABEL", "ubuntu-latest"),
            ("LABEL", "worker\nattempt=7"), ("HAS_KEYS", "false"),
        ):
            with self.subTest(key=key, value=invalid):
                result = subprocess.run(["bash", "-c", check], env={**env, key: invalid})
                self.assertNotEqual(result.returncode, 0)

    def test_pinned_ssh_start_only_publishes_label_after_success(self):
        ssh = self.root / "ssh"
        ssh.write_text("""#!/bin/bash
set -eu
test -z "${START_KEY:-}${HOST_KEY:-}"
printf '%s\\n' "$@" > "$TRACE"
exit "$STATUS"
""")
        ssh.chmod(0o700)
        trace = self.root / "trace"
        output = self.root / "output"
        host_key = "ssh-ed25519 " + "A" * 68
        for key, status in ((host_key + "\nextra", 0), (host_key, 1), (host_key, 0)):
            with self.subTest(key=key, status=status):
                trace.unlink(missing_ok=True)
                output.write_text("")
                result = subprocess.run(
                    ["bash", "-c", self.start["steps"][-1]["run"]],
                    env=dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}", TRACE=str(trace),
                             STATUS=str(status), HOST="100.64.0.1", START_USER="trial",
                             HOST_KEY=key, START_KEY="test-key", LABEL="isolated-trial",
                             GITHUB_RUN_ATTEMPT="2", GITHUB_OUTPUT=str(output)),
                    timeout=10,
                )
                success = key == host_key and status == 0
                self.assertEqual(result.returncode == 0, success)
                self.assertEqual(output.read_text(), "label=isolated-trial\nattempt=2\n" if success else "")
                self.assertEqual(trace.exists(), key == host_key)
                if trace.exists():
                    args = trace.read_text().splitlines()
                    self.assertEqual(args[-2:], ["trial@100.64.0.1", "start"])
                    self.assertIn("StrictHostKeyChecking=yes", args)
                    self.assertIn("GlobalKnownHostsFile=/dev/null", args)
                    self.assertIn("ClearAllForwardings=yes", args)
                    self.assertFalse(Path(args[args.index("-i") + 1]).parent.exists())
