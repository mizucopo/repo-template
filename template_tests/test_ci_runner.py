from collections import Counter
import os
import subprocess
import unittest

import yaml

from template_tests import run_template_tests as runner


def quality_workflow():
    path = runner.TEST_DIRECTORY.parent / ".github/workflows/template-quality-checks.yml"
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


class TemplateCIRunnerTest(unittest.TestCase):
    def test_pr_and_full_runs_cover_every_discovered_test_once(self):
        loader = unittest.TestLoader()
        suite = loader.discover(str(runner.TEST_DIRECTORY))
        self.assertFalse(loader.errors)
        expected = Counter(test.id() for module in suite for cls in module for test in cls)
        self.assertEqual(len(expected), suite.countTestCases())
        shards = runner.pr_shards(suite)
        self.assertEqual(len(shards), runner.PR_SHARDS)
        self.assertTrue(all(len(shard) == runner.PR_WORKERS for shard in shards))
        pr_lanes = [lane for shard in shards for lane in shard]
        for lanes in (pr_lanes, runner.test_lanes(suite, 3)):
            with self.subTest(workers=len(lanes)):
                self.assertTrue(all(lanes))
                self.assertEqual(Counter(test.id() for lane in lanes for test in lane), expected)
                fixture = "test_docker_project_pipeline.DockerProjectPipelineTest."
                self.assertEqual(sum(any(test.id().startswith(fixture) for test in lane) for lane in lanes), 1)
                numbering = "test_release.NumberMainTest."
                self.assertGreater(sum(any(test.id().startswith(numbering) for test in lane) for lane in lanes), 1)

    def test_duplicate_discovery_is_an_error(self):
        test = unittest.FunctionTestCase(lambda: None)
        with self.assertRaisesRegex(ValueError, "duplicate discovered test"):
            runner.test_lanes(unittest.TestSuite([test, test]), 1)

    def test_regression_failure_survives_worker_aggregation(self):
        def fail():
            raise AssertionError("intentional regression")

        _, executed, skipped, success, _, log = runner.run_group(
            unittest.TestSuite([unittest.FunctionTestCase(fail)])
        )
        self.assertEqual((executed, skipped, success), (1, 0, False))
        self.assertIn("intentional regression", log)

    def test_workflow_runs_all_shards_and_requires_success(self):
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
        self.assertRegex(workflow["env"]["COPIER_VERSION"], r"^\d+\.\d+\.\d+$")
        self.assertIn('"copier==$COPIER_VERSION"', steps["Install Python template test tools"]["run"])
        self.assertEqual(steps["Run the full regression suite"]["if"], "matrix.shard == 0")
        self.assertEqual(steps["Run the full regression suite"]["run"],
                         "python -m template_tests.run_template_tests --jobs 3")
        self.assertEqual(steps["Run the PR regression shard"]["if"], "matrix.shard != 0")

        gate = jobs["template-quality-checks"]
        self.assertEqual(gate["needs"], ["template-regression-tests"])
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

    def test_native_distribution_matrices_exclude_macos_on_prs(self):
        jobs = quality_workflow()["jobs"]
        for name in ("rust-release-smoke", "tauri-distribution-smoke"):
            with self.subTest(job=name):
                matrix = jobs[name]["strategy"]["matrix"]
                self.assertEqual(matrix["runner"].count("macos-latest"), 1)
                self.assertEqual(matrix["exclude"], [
                    {"runner": "${{ github.event_name == 'pull_request' && 'macos-latest' || '' }}"},
                ])
                self.assertNotIn("macos-latest", [entry["runner"] for entry in matrix["include"]])
