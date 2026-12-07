from collections import Counter
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from template_tests import run_template_tests as runner
from template_tests.pr_macos_scope import merge_scope, select_scope


def quality_workflow():
    path = runner.TEST_DIRECTORY.parent / ".github/workflows/template-quality-checks.yml"
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


class TemplateCIRunnerTest(unittest.TestCase):
    def test_pr_lanes_cover_the_selected_tests_once(self):
        loader = unittest.TestLoader()
        suite = loader.discover(str(runner.TEST_DIRECTORY))
        self.assertFalse(loader.errors)
        timings = json.loads((runner.TEST_DIRECTORY / "pr_test_timings.json").read_text())
        selected = runner.pr_tests(suite)
        lanes = runner.pr_lanes(suite, timings)
        self.assertEqual(len(lanes), runner.PR_SHARDS * runner.PR_WORKERS)
        self.assertTrue(all(lanes))
        self.assertEqual(
            Counter(test.id() for lane in lanes for test in lane),
            Counter(selected.keys()),
        )
        self.assertLess(len(selected), suite.countTestCases())

        # These cases share one generated project from setUpClass.
        fixture = "test_docker_project_pipeline.DockerProjectPipelineTest."
        self.assertEqual(sum(any(test.id().startswith(fixture) for test in lane) for lane in lanes), 1)
        numbering = "test_release.NumberMainTest."
        self.assertGreater(sum(any(test.id().startswith(numbering) for test in lane) for lane in lanes), 1)

    def test_regression_failure_survives_worker_aggregation(self):
        def fail():
            raise AssertionError("intentional regression")

        _, executed, skipped, success, _, log = runner.run_group(
            unittest.TestSuite([unittest.FunctionTestCase(fail)])
        )
        self.assertEqual((executed, skipped, success), (1, 0, False))
        self.assertIn("intentional regression", log)

    def test_workflow_runs_full_suite_off_pr_and_requires_every_shard(self):
        workflow = quality_workflow()
        self.assertEqual(workflow["on"], {
            "pull_request": "",
            "push": {"branches": ["main"]},
            "workflow_dispatch": "",
        })
        jobs = workflow["jobs"]
        regression = jobs["template-regression-tests"]
        self.assertEqual(regression["runs-on"],
                         "${{ matrix.shard == 0 && 'macos-latest' || 'ubuntu-latest' }}")
        strategy = regression["strategy"]
        pr_shards = list(range(1, runner.PR_SHARDS + 1))
        self.assertEqual(strategy["matrix"]["shard"],
                         "${{ fromJSON(github.event_name == 'pull_request' && "
                         f"'{pr_shards}' || '[0]') }}}}")
        self.assertEqual(strategy["fail-fast"], "false")
        steps = {step["name"]: step for step in regression["steps"]}
        self.assertEqual(steps["Set up uv"]["with"]["enable-cache"], "false")
        self.assertIn("copier==9.17.1", steps["Install Python template test tools"]["run"].split())
        self.assertEqual(steps["Run the full regression suite"]["if"], "matrix.shard == 0")
        self.assertEqual(steps["Run the full regression suite"]["run"],
                         "python -m template_tests.run_template_tests --jobs 3")
        self.assertEqual(steps["Run the PR regression shard"]["if"], "matrix.shard != 0")

        gate = jobs["template-quality-checks"]
        self.assertIn("template-regression-tests", gate["needs"])
        self.assertEqual(gate["if"], "always()")
        step = gate["steps"][0]
        self.assertEqual(step["env"], {
            "REGRESSION_RESULT": "${{ needs.template-regression-tests.result }}",
        })
        for result in ("success", "failure", "cancelled", "skipped"):
            with self.subTest(result=result):
                completed = subprocess.run(
                    ["bash", "-e", "-c", step["run"]],
                    env={**os.environ, "REGRESSION_RESULT": result},
                )
                self.assertEqual(completed.returncode == 0, result == "success")

    def test_macos_scope_keeps_unclassified_or_shared_inputs_conservative(self):
        cases = (
            (["README.md", "docs/agents/domain.md"], "none"),
            (["README.md", "_rust_packaged_pr.yml.jinja"], "rust"),
            (["{% if use_tauri %}src-tauri{% endif %}/src/lib.rs.jinja"], "tauri"),
            (["_tauri_distribution.yml.jinja", "_release_rust_builds.yml.jinja"], "both"),
            (["_action_pins.yml.jinja"], "both"),
            (["_rust_distribution.py.jinja"], "both"),
            (["template_tests/rust_release_smoke.py"], "both"),
            (["copier.yml"], "both"),
            (["docs/new-helper.py"], "both"),
            (["README.md\nnew-template"], "both"),
        )
        for paths, expected in cases:
            with self.subTest(paths=paths):
                self.assertEqual(select_scope(paths)[0], expected)

    def test_macos_scope_reads_the_merge_diff_and_falls_back_for_unknown_parents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", directory, *args], text=True, stderr=subprocess.PIPE
                ).strip()

            git("init", "--initial-branch=main")
            git("config", "user.name", "Template CI Test")
            git("config", "user.email", "test@example.invalid")
            git("config", "commit.gpgsign", "false")
            (root / "_tauri_distribution.yml.jinja").touch()
            git("add", ".")
            git("commit", "-m", "initial")
            git("branch", "pr")
            (root / "copier.yml").touch()
            git("add", ".")
            git("commit", "-m", "base-only shared change")
            base = git("rev-parse", "HEAD")
            git("switch", "pr")
            git("mv", "_tauri_distribution.yml.jinja", "README.md")
            git("commit", "-m", "move a distribution input to a documentation path")
            head = git("rev-parse", "HEAD")
            git("switch", "main")
            git("merge", "--no-ff", "pr", "-m", "simulated PR merge")

            # Renames must include the former input, while base-only changes are irrelevant.
            previous = Path.cwd()
            try:
                os.chdir(root)
                self.assertEqual(merge_scope(base, head)[0], "tauri")
                self.assertEqual(merge_scope(head, base)[0], "both")
                merge = git("rev-parse", "HEAD")
                empty_merge = git("commit-tree", "HEAD^{tree}", "-p", merge, "-p", head, "-m", "empty diff")
                git("switch", "--detach", empty_merge)
                self.assertEqual(merge_scope(merge, head)[0], "both")
                git("switch", "pr")
                self.assertEqual(merge_scope(base, head)[0], "both")
            finally:
                os.chdir(previous)

    def test_quality_gate_rejects_failed_cancelled_and_missing_macos_checks(self):
        gate = quality_workflow()["jobs"]["template-quality-checks"]
        self.assertIn("pr-macos-scope", gate["needs"])
        self.assertIn("macos-distribution-smoke", gate["needs"])
        step = gate["steps"][1]
        self.assertEqual(step["if"], "github.event_name == 'pull_request'")
        cases = (
            ("none", "skipped", "", "", True),
            ("none", "skipped", "skipped", "skipped", True),
            ("rust", "success", "success", "skipped", True),
            ("tauri", "success", "skipped", "success", True),
            ("both", "success", "success", "success", True),
            ("none", "success", "success", "success", False),
            ("rust", "failure", "failure", "skipped", False),
            ("tauri", "cancelled", "skipped", "cancelled", False),
            ("both", "skipped", "", "", False),
            ("both", "success", "success", "", False),
            ("both", "success", "success", "skipped", False),
            ("", "success", "success", "success", False),
        )
        for scope, macos, rust, tauri, expected in cases:
            with self.subTest(scope=scope, macos=macos, rust=rust, tauri=tauri):
                completed = subprocess.run(
                    ["bash", "-e", "-c", step["run"]],
                    env={
                        **os.environ,
                        "SCOPE_RESULT": "success",
                        "SCOPE": scope,
                        "MACOS_RESULT": macos,
                        "RUST_RESULT": rust,
                        "TAURI_RESULT": tauri,
                    },
                    capture_output=True,
                )
                self.assertEqual(completed.returncode == 0, expected, completed.stdout)
