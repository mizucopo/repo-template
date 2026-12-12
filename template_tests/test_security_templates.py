"""Runtime-specific security workflows, fail-closed scanners, and Copier ownership contracts."""

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_template
import yaml


class SecurityTemplateTest(unittest.TestCase):
    def setUp(self):
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)

    def render(self, *answers):
        result, root = self.helper.copy_template(*answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        return root

    def test_security_checks_follow_runtimes_even_with_obsolete_answers(self):
        for runtime in ("python", "rust", "tauri", "chrome_extension"):
            with self.subTest(runtime=runtime):
                enabled = runtime == "chrome_extension"
                root = self.render(
                    f"use_{runtime}=true",
                    f"use_gh_actions_bandit={enabled}", f"use_gh_actions_cargo_audit={enabled}",
                )
                answers = yaml.safe_load((root / ".copier-answers.yml").read_text())
                self.assertNotIn("use_gh_actions_bandit", answers)
                self.assertNotIn("use_gh_actions_cargo_audit", answers)
                python = runtime == "python"
                rust = runtime in ("rust", "tauri")
                for path, expected in (
                    (".github/workflows/security-checks.yml", python or rust),
                    ("docs/security-checks.md", python or rust),
                    (".bandit.yml", python),
                    (".github/scripts/run-bandit.py", python),
                    (".github/scripts/run-cargo-audit.py", rust),
                ):
                    self.assertEqual((root / path).is_file(), expected, path)

    def scheduled_audit_fixture(self):
        root = self.render("use_rust=true")
        workflow = yaml.safe_load((root / ".github/workflows/security-checks.yml").read_text())
        job = workflow["jobs"]["notify-rust-audit"]
        self.assertEqual(job["permissions"], {"issues": "write"})
        script = job["steps"][0]["run"]
        tools = root.parent / "tools"
        tools.mkdir()
        python = tools / "python3"
        python.write_text(f"#!{sys.executable}\n" + '''
import io
import json
import os
import sys
import time
from types import SimpleNamespace
from urllib import error, request
from urllib.parse import parse_qs, urlsplit

outcomes = json.loads(os.environ["TEST_ISSUE_RESPONSES"])

def transport(req, *, timeout):
    page, status, payload = outcomes.pop(0)
    url = urlsplit(req.full_url)
    assert req.method == "GET" and url.path == "/repos/owner/project/issues"
    assert parse_qs(url.query) == {"page": [str(page)], "per_page": ["100"], "state": ["open"]}
    with open(os.environ["TEST_CALLS"], "a") as calls:
        print(page, file=calls)
    if status != 200:
        raise error.HTTPError(req.full_url, status, "", {}, None)
    response = io.BytesIO(json.dumps(payload).encode())
    response.status = 200
    response.headers = (
        {"Link": '<next>; rel="next"'} if any(row[0] > page for row in outcomes) else {}
    )
    return response

request.build_opener = lambda *handlers: SimpleNamespace(open=transport)
time.sleep = lambda _: None
assert sys.argv[1:3] == ["-I", "-"]
sys.argv = sys.argv[2:]
exec(compile(sys.stdin.read(), "<workflow>", "exec"), {"__name__": "__main__"})
''')
        python.chmod(0o755)
        gh = tools / "gh"
        gh.write_text("""#!/bin/bash
set -e
[[ "$1 $2" == "issue create" ]]
printf '%s\\n' "$@" > "$CREATED_ISSUE"
echo create >> "$TEST_CALLS"
""")
        gh.chmod(0o755)
        calls = tools / "calls"
        created = tools / "created-issue"
        env = {
            **os.environ,
            "PATH": str(tools) + os.pathsep + os.environ["PATH"],
            "GH_TOKEN": "test-token",
            "GITHUB_REPOSITORY": "owner/project",
            "GITHUB_SERVER_URL": "https://github.example",
            "GITHUB_API_URL": "https://api.github.example",
            "GITHUB_RUN_ID": "123",
            "AUDIT_ASSIGNEE": "maintainer",
            "TEST_CALLS": str(calls),
            "CREATED_ISSUE": str(created),
        }
        return root, script, env, calls, created

    def test_scheduled_audit_decides_after_all_issue_pages_are_read(self):
        root, script, env, calls, _ = self.scheduled_audit_fixture()
        issue = {"number": 7, "user": {"type": "Bot"}, "body": "<!-- scheduled-rust-audit:test -->"}
        for second_page, exit_success, expected in (
            ([[2, 503, None], [2, 200, [issue]]], True, ["1", "2", "2"]),
            ([[2, 504, None], [2, 200, []]], True, ["1", "2", "2", "create"]),
            ([[2, 502, None], [2, 503, None], [2, 504, None]], False, ["1", "2", "2", "2"]),
            ([[2, 403, None]], False, ["1", "2"]),
            ([[2, 200, [{}]]], False, ["1", "2"]),
        ):
            with self.subTest(responses=second_page):
                calls.write_text("")
                result = self.helper.run_process(
                    ["bash", "-e", "-o", "pipefail"],
                    root,
                    env={
                        **env,
                        "AUDIT_FINGERPRINT": "test",
                        "TEST_ISSUE_RESPONSES": json.dumps([[1, 200, []], *second_page]),
                    },
                    script=script,
                )
                self.assertEqual(result.returncode == 0, exit_success, result.stdout)
                self.assertEqual(calls.read_text().splitlines(), expected)

    def test_real_bandit_accepts_reviewed_release_scripts_but_rejects_findings(self):
        updater_key = base64.b64encode(b"untrusted comment: minisign public key: test").decode()
        cases = (
            (["use_gh_actions_release=true"], 3),
            (["use_docker=true", "use_gh_actions_docker_release=true"], 3),
            (["use_docker=true", "use_gh_actions_docker_release=true", "use_aws_ecr=true"], 3),
            (["use_docker=true", "use_gh_actions_docker_project_pipeline=true"], 4),
            (["use_rust=true", "use_gh_actions_release=true"], 5),
            (["use_rust=true", "use_tauri=true"], 4),
            ([
                "use_tauri=true", "use_gh_actions_tauri_build=true",
                'tauri_updater_targets=["aarch64-apple-darwin"]',
                "tauri_updater_repository=owner/project", f"tauri_updater_public_key={updater_key}",
            ], 6),
        )
        for answers, file_count in cases:
            with self.subTest(answers=answers):
                root = self.render("use_python=true", *answers)
                python = os.environ.get("BANDIT_PYTHON", sys.executable)

                def scan(python=python, root=root):
                    return subprocess.run(
                        [python, "-I", ".github/scripts/run-bandit.py"],
                        cwd=root,
                        check=False,
                        capture_output=True,
                        text=True,
                    )

                clean = scan()
                self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
                self.assertNotIn("not a test name or id", clean.stderr)
                self.assertTrue(
                    (root / ".github/scripts/check-template-policy.py").is_file()
                )
                self.assertIn(f"{file_count} Python files scanned", clean.stdout)
                # A reviewed shared script must not exclude new project findings.
                (root / "src/unsafe.py").write_text(
                    "import pickle\npickle.loads(b'unsafe')\n"
                )
                finding = scan()
                self.assertNotEqual(finding.returncode, 0)
                self.assertIn("B301", finding.stdout + finding.stderr)

    def test_bandit_and_template_policy_work_together(self):
        root = self.render("use_python=true")
        self.assertTrue((root / ".github/scripts/check-template-policy.py").is_file())
        scan = subprocess.run(
            [os.environ.get("BANDIT_PYTHON", sys.executable), "-I",
             ".github/scripts/run-bandit.py"],
            cwd=root, check=False, capture_output=True, text=True,
        )
        self.assertEqual(scan.returncode, 0, scan.stdout + scan.stderr)
        self.assertIn("2 Python files scanned", scan.stdout)

    def test_release_api_rejects_non_https_or_credential_urls_before_request(self):
        root = self.render("use_gh_actions_release=true")
        spec = importlib.util.spec_from_file_location(
            "security_release", root / ".github/scripts/release.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for endpoint in (
            "file:///etc/passwd",
            "http://api.example.test",
            "https:///missing-host",
            "https://user:password@api.example.test",
        ):
            for path in ("/repos/owner/project", "/graphql"):
                with (
                    self.subTest(endpoint=endpoint, path=path),
                    mock.patch.dict(
                        os.environ,
                        {
                            "GITHUB_API_URL": endpoint,
                            "GITHUB_GRAPHQL_URL": endpoint,
                        },
                    ),
                    mock.patch.object(module, "github_open") as opened,
                ):
                    client = module.GitHub("owner/project")
                    with self.assertRaisesRegex(module.PreparationError, "HTTPS"):
                        client.api(path)
                    opened.assert_not_called()
        with (
            mock.patch.dict(
                os.environ,
                {
                    "GITHUB_API_URL": "https://git.example.test/api/v3",
                    "GH_TOKEN": "fixture",
                },
            ),
            mock.patch.object(module, "github_open") as opened,
        ):
            opened.return_value.__enter__.return_value.status = 200
            opened.return_value.__enter__.return_value.read.return_value = b"{}"
            self.assertEqual(
                module.GitHub("owner/project").api("/repos/owner/project"), {}
            )
            self.assertEqual(
                opened.call_args.args[0].full_url,
                "https://git.example.test/api/v3/repos/owner/project",
            )

    def test_enabled_combinations_are_secretless_valid_workflows(self):
        cases = [
            (["use_python=true"], {"bandit"}, ""),
            (["use_rust=true"], {"cargo-audit"}, "Cargo.lock"),
            (["use_tauri=true"], {"cargo-audit"}, "src-tauri/Cargo.lock"),
            (["use_python=true", "use_rust=true"], {"bandit", "cargo-audit"}, "Cargo.lock"),
            (["use_python=true", "use_tauri=true"], {"bandit", "cargo-audit"}, "src-tauri/Cargo.lock"),
            (["use_python=true", "use_rust=true", "use_tauri=true"],
             {"bandit", "cargo-audit"}, "Cargo.lock src-tauri/Cargo.lock"),
        ]
        for answers, expected, locks in cases:
            with self.subTest(answers=answers):
                root = self.render(*answers)
                path = root / ".github/workflows/security-checks.yml"
                text = path.read_text()
                workflow = yaml.safe_load(text)
                self.assertEqual(workflow["permissions"], {"contents": "read"})
                triggers = workflow[True]
                for trigger in ("push", "pull_request"):
                    self.assertEqual(triggers[trigger], {"branches": ["main"]})
                expected_crons = ["37 3 * * 1"]
                if "cargo-audit" in expected:
                    if "bandit" in expected:
                        expected_crons.append("37 3 * * 0,2-6")
                        self.assertEqual(
                            workflow["jobs"]["bandit"]["if"],
                            "github.event_name != 'schedule' || "
                            "github.event.schedule == '37 3 * * 1'",
                        )
                    else:
                        expected_crons = ["37 3 * * *"]
                    notify = workflow["jobs"]["notify-rust-audit"]
                    self.assertEqual(notify["needs"], "cargo-audit")
                    self.assertEqual(notify["permissions"], {"issues": "write"})
                    self.assertEqual(
                        notify["if"],
                        "${{ !cancelled() && github.event_name == 'schedule' && "
                        "needs.cargo-audit.outputs.fingerprint != '' }}",
                    )
                    self.assertNotIn("uses", notify["steps"][0])
                    expected = expected | {"notify-rust-audit"}
                self.assertEqual(
                    triggers["schedule"], [{"cron": cron} for cron in expected_crons]
                )
                self.assertIn("workflow_dispatch", triggers)
                self.assertNotIn("pull_request_target", triggers)
                self.assertEqual(set(workflow["jobs"]), expected)
                self.assertNotIn("secrets.", text)
                self.assertNotIn("continue-on-error", text)
                for job_id, job in workflow["jobs"].items():
                    self.assertEqual(job["runs-on"], "ubuntu-latest")
                    self.assertGreater(job["timeout-minutes"], 0)
                    if job_id != "notify-rust-audit":
                        self.assertNotIn("permissions", job)
                    for step in job["steps"]:
                        if "uses" in step:
                            self.assertRegex(step["uses"], r"^[^@]+@[0-9a-f]{40}$")
                            if step["uses"].startswith("actions/checkout@"):
                                self.assertIs(
                                    step["with"]["persist-credentials"], False
                                )
                if "bandit" in expected:
                    self.assertIn(
                        "uv run --isolated --no-project --with bandit==1.9.4", text
                    )
                    self.assertIn("python -I .github/scripts/run-bandit.py", text)
                    self.assertTrue((root / ".bandit.yml").is_file())
                if "cargo-audit" in expected:
                    job = workflow["jobs"]["cargo-audit"]
                    self.assertNotIn("defaults", job)
                    self.assertTrue(
                        (root / ".github/scripts/run-cargo-audit.py").is_file()
                    )
                    self.assertEqual(
                        job["steps"][0]["with"]["fetch-depth"],
                        "${{ github.event_name == 'pull_request' && 2 || 1 }}",
                    )
                    installer = next(
                        step
                        for step in job["steps"]
                        if step["name"] == "Install cargo-audit"
                    )
                    self.assertEqual(
                        installer["working-directory"], "${{ runner.temp }}"
                    )
                    self.assertEqual(
                        installer["run"],
                        "cargo install cargo-audit --version 0.22.2 --locked "
                        '--root "$RUNNER_TEMP/security-tools"',
                    )
                    audit = next(
                        step
                        for step in job["steps"]
                        if step["name"] == "Audit Rust dependencies"
                    )
                    self.assertEqual(
                        audit["run"],
                        'python3 -I "$GITHUB_WORKSPACE/.github/scripts/run-cargo-audit.py" '
                        '"$RUNNER_TEMP/security-tools/bin/cargo-audit" '
                        f"{locks}",
                    )
                    self.assertEqual(
                        audit["env"]["AUDIT_BASE_SHA"],
                        "${{ github.event.pull_request.base.sha }}",
                    )
                    self.assertEqual(
                        job["outputs"]["fingerprint"],
                        "${{ steps.audit.outputs.fingerprint }}",
                    )
                    self.assertNotIn("working-directory", audit)
                    self.assertNotIn("cargo +stable", text)
                self.assertFalse((root / ".github/workflows/codeql.yml").exists())
                linted = subprocess.run(
                    ["actionlint", str(path)],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(linted.returncode, 0, linted.stdout + linted.stderr)

    def test_generated_security_files_are_prettier_formatted(self):
        cases = [
            ("use_python=true",), ("use_rust=true",), ("use_tauri=true",),
            ("use_python=true", "use_rust=true"), ("use_python=true", "use_tauri=true"),
            ("use_python=true", "use_rust=true", "use_tauri=true"),
        ]
        with tempfile.TemporaryDirectory() as tools_directory:
            tools = Path(tools_directory)
            installed = subprocess.run(
                [
                    "npm",
                    "install",
                    "--no-audit",
                    "--no-fund",
                    "--ignore-scripts",
                    "--prefix",
                    str(tools),
                    "prettier@3.9.6",
                ],
                check=False,
                capture_output=True,
                text=True,
                env={**os.environ, "npm_config_cache": str(test_template.NPM_CACHE)},
            )
            self.assertEqual(
                installed.returncode, 0, installed.stdout + installed.stderr
            )
            prettier = str(tools / "node_modules/.bin/prettier")
            for answers in cases:
                with self.subTest(answers=answers):
                    root = self.render(*answers)
                    paths = [
                        ".github/workflows/security-checks.yml",
                        "docs/security-checks.md",
                    ]
                    if (root / ".bandit.yml").exists():
                        paths.append(".bandit.yml")
                    if "use_tauri=true" in answers:
                        # Tauri's format:check checks the entire generated project.
                        paths = ["."]
                    checked = subprocess.run(
                        [prettier, "--check", *paths],
                        cwd=root,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(
                        checked.returncode, 0, checked.stdout + checked.stderr
                    )

    def test_scheduled_notification_opens_an_issue_only_if_needed(self):
        root, script, env, _, created = self.scheduled_audit_fixture()
        fingerprint = "a" * 64
        for prior, status in ((fingerprint, 200), ("", 403), ("b" * 64, 200)):
            with self.subTest(prior=prior, status=status):
                created.unlink(missing_ok=True)
                issues = [
                    {
                        "number": 42,
                        "user": {"type": "Bot"},
                        "body": f"<!-- scheduled-rust-audit:{prior} -->",
                    }
                ]
                result = self.helper.run_process(
                    ["bash", "-e", "-o", "pipefail"],
                    root,
                    env={
                        **env,
                        "AUDIT_FINGERPRINT": fingerprint,
                        "TEST_ISSUE_RESPONSES": json.dumps([[1, status, issues]]),
                    },
                    script=script,
                )
                self.assertEqual(result.returncode, 0 if status == 200 else 1, result.stdout)
                if prior == fingerprint or status != 200:
                    self.assertFalse(created.exists())
                else:
                    arguments = created.read_text()
                    self.assertIn("--assignee=maintainer", arguments)
                    self.assertIn("owner/project/actions/runs/123", arguments)
                    self.assertIn(f"<!-- scheduled-rust-audit:{fingerprint} -->", arguments)

    def test_copier_update_preserves_project_sources_and_custom_config(self):
        template = self.helper.copy_template_repository()
        config = template / "copier.yml"
        current = config.read_text()
        config.write_text(current + "\nuse_gh_actions_bandit: true\nuse_gh_actions_cargo_audit: false\n")
        # Simulate a Python + Rust project where only Bandit was enabled.
        github = template / "template/.github"
        audit = next(github.glob("*scripts*/run-cargo-audit.py"))
        script = audit.read_bytes()
        audit.unlink()
        workflow = next(github.glob("workflows/*security-checks.yml*"))
        combined = workflow.read_text()
        workflow.write_text(combined.replace("use_rust or use_tauri", "use_gh_actions_cargo_audit"))
        self.helper.commit_repository(template, "legacy answers")
        project = self.helper.create_versioned_project(template, "use_python=true", "use_rust=true")
        self.assertFalse((project / ".github/scripts/run-cargo-audit.py").exists())
        module = project / "src/config.py"
        module.write_text("PROJECT_SETTING = 'preserved'\n")
        bandit = project / ".bandit.yml"
        custom = "exclude_dirs: ['src/generated']\nskips: []\n"
        bandit.write_text(custom)
        self.helper.commit_repository(project, "customize security")
        config.write_text(current)
        audit.write_bytes(script)
        workflow.write_text(combined)
        self.helper.commit_repository(template, "derive security checks from languages")
        result = self.helper.update_versioned_project(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(bandit.read_text(), custom)
        answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
        self.assertNotIn("use_gh_actions_bandit", answers)
        self.assertNotIn("use_gh_actions_cargo_audit", answers)
        self.assertTrue((project / ".github/scripts/run-cargo-audit.py").exists())
        jobs = yaml.safe_load((project / ".github/workflows/security-checks.yml").read_text())["jobs"]
        self.assertIn("cargo-audit", jobs)
        self.assertIn("bandit", jobs)
        self.assertEqual(module.read_text(), "PROJECT_SETTING = 'preserved'\n")


class BanditRunnerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "src").mkdir()
        scripts = self.root / ".github/scripts"
        scripts.mkdir(parents=True)
        source = (
            test_template.TEMPLATE
            / ".github/{% if use_python %}scripts{% endif %}/run-bandit.py"
        )
        self.runner = scripts / "run-bandit.py"
        shutil.copyfile(source, self.runner)
        self.config = self.root / ".bandit.yml"
        self.config.write_text("exclude_dirs: []\nskips: []\n")
        spec = importlib.util.spec_from_file_location(
            "security_test_runner", self.runner
        )
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def run_bandit(self):
        python = os.environ.get("BANDIT_PYTHON", sys.executable)
        version = subprocess.run(
            [python, "-m", "bandit", "--version"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertRegex(version.stdout.splitlines()[0], r"\b1\.9\.4$")
        return subprocess.run(
            [python, "-I", str(self.runner)],
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
        )

    def test_real_bandit_clean_and_empty_src(self):
        for content in (None, "VALUE = 42\n"):
            with self.subTest(content=content):
                if content:
                    (self.root / "src/clean.py").write_text(content)
                result = self.run_bandit()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("Python files scanned", result.stdout)

    def test_real_bandit_large_scan_suppresses_progress_in_json(self):
        # Bandit 1.9.4 enables rich progress output above 50 discovered files.
        for index in range(51):
            (self.root / f"src/safe_{index}.py").write_text(f"VALUE = {index}\n")
        python = os.environ.get("BANDIT_PYTHON", sys.executable)
        command = [
            python,
            "-I",
            "-m",
            "bandit",
            "--recursive",
            "src",
            ".github/scripts",
            "--exclude",
            "",
            "--configfile",
            str(self.config),
            "--format",
            "json",
        ]
        noisy = subprocess.run(
            command, cwd=self.root, check=False, capture_output=True, text=True
        )
        self.assertEqual(noisy.returncode, 0, noisy.stdout + noisy.stderr)
        self.assertIn("Working...", noisy.stdout)
        with self.assertRaises(json.JSONDecodeError):
            json.loads(noisy.stdout)
        quiet = subprocess.run(
            [*command, "--quiet"],
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(quiet.returncode, 0, quiet.stdout + quiet.stderr)
        report = json.loads(quiet.stdout)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["results"], [])
        self.assertEqual(
            len([name for name in report["metrics"] if name != "_totals"]), 52
        )
        result = self.run_bandit()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("52 Python files scanned", result.stdout)
        for source, diagnostic in (
            ("import pickle\npickle.loads(b'unsafe')\n", "B301"),
            ("def broken(:\n", "Bandit scan error"),
        ):
            with self.subTest(source=source):
                (self.root / "src/safe_0.py").write_text(source)
                failed = self.run_bandit()
                self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
                self.assertIn(diagnostic, failed.stdout + failed.stderr)

    def test_real_bandit_vulnerability_and_syntax_error_fail(self):
        for source in ("import pickle\npickle.loads(b'unsafe')\n", "def broken(:\n"):
            with self.subTest(source=source):
                (self.root / "src/check.py").write_text(source)
                result = self.run_bandit()
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_real_bandit_scans_nested_github_scripts(self):
        (self.root / "src/clean.py").write_text("VALUE = 42\n")
        nested = self.root / ".github/scripts/nested"
        nested.mkdir()
        (nested / "unsafe.py").write_text("import pickle\npickle.loads(b'unsafe')\n")
        result = self.run_bandit()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("unsafe.py", result.stdout + result.stderr)

    def test_real_bandit_missing_target_and_config_fail(self):
        (self.root / "src").rmdir()
        result = self.run_bandit()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("target directory is missing", result.stderr)
        (self.root / "src").mkdir()
        self.config.unlink()
        result = self.run_bandit()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("configuration is missing", result.stderr)

    def test_real_bandit_invalid_config_and_narrow_exclusion(self):
        self.config.write_text("exclude_dirs: [\n")
        self.assertNotEqual(self.run_bandit().returncode, 0)
        generated = self.root / "src/generated"
        generated.mkdir()
        (generated / "unsafe.py").write_text("import pickle\npickle.loads(b'unsafe')\n")
        self.config.write_text("exclude_dirs: ['src/generated']\nskips: []\n")
        result = self.run_bandit()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (self.root / "src/unsafe.py").write_text(
            "import pickle\npickle.loads(b'unsafe')\n"
        )
        self.assertNotEqual(self.run_bandit().returncode, 0)

    def test_real_bandit_never_imports_project_shadow_modules(self):
        marker = self.root / "executed-marker"
        source = (
            "from pathlib import Path\n"
            "(Path.cwd() / 'executed-marker').write_text('executed')\n"
        )
        (self.root / "bandit.py").write_text(source)
        (self.root / ".github/scripts/json.py").write_text(source)
        result = self.run_bandit()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(marker.exists())

    def test_unreadable_directory_fails_before_scanning(self):
        with (
            mock.patch.object(
                self.module.os, "walk", side_effect=PermissionError("unreadable")
            ),
            mock.patch.object(self.module.subprocess, "run") as process,
        ):
            self.assertNotEqual(self.module.main(), 0)
            process.assert_not_called()
        blocked = self.root / "src/blocked"
        blocked.mkdir()
        (blocked / "unsafe.py").write_text("import pickle\npickle.loads(b'unsafe')\n")
        blocked.chmod(0)
        try:
            result = self.run_bandit()
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            # Root may bypass chmod; the deterministic mocked failure is mandatory.
            if os.geteuid() != 0:
                self.assertIn("Could not traverse Bandit targets", result.stderr)
        finally:
            blocked.chmod(0o700)

    def test_report_and_process_fail_closed(self):
        clean = {
            "errors": [],
            "results": [],
            "metrics": {"src/clean.py": {}, "_totals": {}},
        }
        cases = [
            ("not json", 0, ""),
            ("[]", 0, ""),
            ("{}", 0, ""),
            (json.dumps(clean), 2, ""),
            (json.dumps(clean), 0, "[tester] ERROR internal failure\n"),
            (json.dumps({**clean, "errors": ["syntax error"]}), 0, ""),
            (json.dumps({**clean, "results": [{}]}), 0, ""),
            (
                json.dumps(
                    {
                        **clean,
                        "results": [
                            {
                                "filename": "src/unsafe.py",
                                "line_number": 1,
                                "test_id": "B301",
                                "issue_severity": "MEDIUM",
                                "issue_confidence": "HIGH",
                                "issue_text": "synthetic finding",
                            }
                        ],
                    }
                ),
                0,
                "",
            ),
            (json.dumps({**clean, "errors": {}}), 0, ""),
            (json.dumps({**clean, "metrics": []}), 0, ""),
            (json.dumps({**clean, "metrics": {"_totals": {}}}), 0, ""),
        ]
        for stdout, code, stderr in cases:
            with self.subTest(stdout=stdout, code=code, stderr=stderr):
                result = subprocess.CompletedProcess([], code, stdout, stderr)
                with mock.patch.object(
                    self.module.subprocess, "run", return_value=result
                ):
                    self.assertNotEqual(self.module.main(), 0)
        with mock.patch.object(
            self.module.subprocess, "run", side_effect=OSError("cannot execute")
        ):
            self.assertNotEqual(self.module.main(), 0)
        with mock.patch.object(
            self.module.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, json.dumps(clean), ""),
        ) as process:
            self.assertEqual(self.module.main(), 0)
            argv = process.call_args.args[0]
            self.assertEqual(
                argv[:7],
                [sys.executable, "-I", "-m", "bandit", "--quiet", "--recursive", "src"],
            )
            self.assertEqual(argv[7], ".github/scripts")
            self.assertIn("--quiet", argv)
            exclude_index = argv.index("--exclude")
            self.assertEqual(argv[exclude_index + 1], "")
            self.assertEqual(process.call_args.kwargs["cwd"], self.root)
            self.assertFalse(process.call_args.kwargs.get("shell", False))


class CargoAuditRuntimeTest(unittest.TestCase):
    """Exercise the pinned binary without registry or RustSec network access."""

    def setUp(self):
        self.binary = os.environ.get("CARGO_AUDIT", "cargo-audit")
        version = subprocess.run(
            [self.binary, "--version"], check=False, capture_output=True, text=True
        )
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertIn("0.22.2", version.stdout)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.database = self.root / "advisory-db"
        advisory = self.database / "crates/security-fixture/RUSTSEC-2026-0001.md"
        advisory.parent.mkdir(parents=True)
        advisory.write_text("""```toml
[advisory]
id = "RUSTSEC-2026-0001"
package = "security-fixture"
date = "2026-01-01"
url = "https://example.com/security-fixture"
categories = ["memory-corruption"]

[versions]
patched = [">= 1.0.1"]
```

# Synthetic test advisory

This is an offline regression fixture, not a real advisory.
""")
        advisory.with_name("RUSTSEC-2026-0002.md").write_text("""```toml
[advisory]
id = "RUSTSEC-2026-0002"
package = "security-fixture"
date = "2026-01-01"
informational = "unmaintained"

[versions]
patched = []
```

# Synthetic maintenance advisory

This is an offline regression fixture, not a real advisory.
""")
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)
        self.helper.commit_repository(self.database, "offline advisory fixture")

    def write_lock(self, version, workdir=None):
        lock = (workdir or self.root) / "Cargo.lock"
        lock.write_text(f'''version = 3

[[package]]
name = "security-fixture"
version = "{version}"
source = "registry+https://github.com/rust-lang/crates.io-index"
''')
        return lock

    def configure_audit(self, workdir):
        config = workdir / ".cargo/audit.toml"
        config.parent.mkdir(exist_ok=True)
        config.write_text(
            '[database]\n'
            f'path = "{self.database}"\n'
            'fetch = false\n'
            'stale = false\n'
        )

    def generated_gate(self, runtime):
        result, project = self.helper.copy_template(f"use_{runtime}=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        workdir = project / "src-tauri" if runtime == "tauri" else project
        self.configure_audit(workdir)
        self.helper.commit_repository(project, "generated audit fixture")
        return project, workdir

    def run_gate(self, project, base="", event="pull_request", summary=None):
        workflow = yaml.safe_load(
            (project / ".github/workflows/security-checks.yml").read_text()
        )
        step = next(
            step for step in workflow["jobs"]["cargo-audit"]["steps"]
            if step.get("id") == "audit"
        )
        tools = self.root / "security-tools/bin"
        tools.mkdir(parents=True, exist_ok=True)
        scanner = tools / "cargo-audit"
        if not scanner.exists():
            scanner.symlink_to(shutil.which(self.binary))
        output = self.root / "github-output"
        output.unlink(missing_ok=True)
        return subprocess.run(
            ["bash", "-e", "-c", step["run"]],
            cwd=project,
            env={
                **os.environ,
                "AUDIT_BASE_SHA": base,
                "GITHUB_EVENT_NAME": event,
                "GITHUB_OUTPUT": str(output),
                "GITHUB_STEP_SUMMARY": str(summary or self.root / "step-summary"),
                "GITHUB_WORKSPACE": str(project),
                "RUNNER_TEMP": str(self.root),
            },
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_combined_audit_checks_both_locks_and_reports_one_scheduled_result(self):
        result, project = self.helper.copy_template("use_rust=true", "use_tauri=true")
        self.assertEqual(result.returncode, 0, result.stdout)
        tauri = project / "src-tauri"
        for directory in (project, tauri):
            self.configure_audit(directory)
            self.write_lock("1.0.1", directory)
        self.helper.commit_repository(project, "two clean locks")
        base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
        clean = self.run_gate(project, base)
        self.assertEqual(clean.returncode, 0, clean.stderr)
        fingerprints = set()
        for affected, other in ((project, tauri), (tauri, project)):
            self.write_lock("1.0.0", affected)
            self.write_lock("1.0.1", other)
            run = self.run_gate(project, base)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("PRで新規", run.stdout)
            self.assertIn("src-tauri/Cargo.lock", run.stdout)
            self.assertIn("ブロック対象は検出されませんでした", run.stdout)
            scheduled = self.run_gate(project, event="schedule")
            self.assertNotEqual(scheduled.returncode, 0)
            output = (self.root / "github-output").read_text()
            self.assertRegex(output, r"^fingerprint=[0-9a-f]{64}\n$")
            fingerprints.add(output)
        self.assertEqual(len(fingerprints), 2)
        (project / "Cargo.lock").unlink()
        run = self.run_gate(project, base)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("未確認", run.stdout)
        self.assertIn("PRで新規", run.stdout)

    def test_generated_pr_audit_classifies_base_existing_new_and_unavailable(self):
        for runtime in ("rust", "tauri"):
            with self.subTest(runtime=runtime):
                project, workdir = self.generated_gate(runtime)
                missing = subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=project, text=True
                ).strip()
                self.write_lock("1.0.1", workdir)
                self.helper.commit_repository(project, "clean base lock")
                clean = subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=project, text=True
                ).strip()
                self.write_lock("1.0.0", workdir)
                self.helper.commit_repository(project, "vulnerable base lock")
                affected = subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=project, text=True
                ).strip()
                for base, label in (
                    (affected, "ベースにも存在"),
                    (clean, "PRで新規"),
                    (missing, "未確認"),
                    ("0" * 40, "未確認"),
                ):
                    with self.subTest(base=base, label=label):
                        result = self.run_gate(project, base)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(
                            f"{label} / security-fixture 1.0.0 / RUSTSEC-2026-0001",
                            result.stdout,
                            result.stderr,
                        )
                        self.assertIn(
                            "警告 / security-fixture 1.0.0 / RUSTSEC-2026-0002",
                            result.stdout,
                        )
                        self.assertIn(
                            result.stdout.strip(),
                            (self.root / "step-summary").read_text(),
                        )
                        self.assertFalse((self.root / "github-output").exists())

    def test_generated_audit_preserves_denied_warnings_and_reports_scheduled_blockers(self):
        project, workdir = self.generated_gate("rust")
        self.write_lock("1.0.1", workdir)
        self.helper.commit_repository(project, "nonblocking base warning")
        base = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=project, text=True
        ).strip()
        result = self.run_gate(project, event="schedule")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = self.root / "github-output"
        self.assertFalse(output.exists())
        result = self.run_gate(project, event="schedule", summary=self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())
        config = workdir / ".cargo/audit.toml"
        with config.open("a") as stream:
            stream.write('\n[output]\ndeny = ["unmaintained"]\nquiet = false\n')
        result = self.run_gate(project, base)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "ベースにも存在 / security-fixture 1.0.1 / RUSTSEC-2026-0002",
            result.stdout,
            result.stderr,
        )
        result = self.run_gate(project, event="schedule")
        self.assertNotEqual(result.returncode, 0)
        initial = output.read_text()
        self.assertRegex(initial, r"^fingerprint=[0-9a-f]{64}\n$")
        result = self.run_gate(project, event="schedule")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_text(), initial)
        self.write_lock("1.0.0", workdir)
        result = self.run_gate(project, event="schedule")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotEqual(output.read_text(), initial)

    def test_generated_preflight_and_scan_errors_fail_without_scheduled_alert(self):
        project, workdir = self.generated_gate("rust")
        result = self.run_gate(project)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("未確認", result.stdout)
        self.assertIn("committed Cargo.lock", result.stderr)
        lock = self.write_lock("1.0.0", workdir)
        result = self.run_gate(project)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("committed Cargo.lock", result.stderr)
        self.helper.commit_repository(project, "track lock")
        inconsistent = '''version = 3

[[package]]
name = "dependency-fixture"
version = "1.0.0"
dependencies = ["other-fixture 2.0.0"]

[[package]]
name = "other-fixture"
version = "1.0.0"
'''
        for content in ("", "[[package]\nmalformed\n", inconsistent):
            with self.subTest(content=content):
                lock.write_text(content)
                result = self.run_gate(project, event="schedule")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / "github-output").exists())
        self.helper.commit_repository(project, "inconsistent base lock")
        base = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=project, text=True
        ).strip()
        self.write_lock("1.0.0", workdir)
        result = self.run_gate(project, base)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "未確認 / security-fixture 1.0.0 / RUSTSEC-2026-0001",
            result.stdout,
            result.stderr,
        )

    def audit(self, *extra):
        return subprocess.run(
            [
                self.binary,
                "audit",
                "--file",
                "Cargo.lock",
                "--no-yanked",
                "--db",
                str(self.database),
                "--no-fetch",
                *extra,
            ],
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
        )

    def test_clean_and_vulnerable_locks(self):
        self.write_lock("1.0.1")
        clean = self.audit()
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.write_lock("1.0.0")
        vulnerable = self.audit()
        self.assertNotEqual(vulnerable.returncode, 0)
        self.assertIn("RUSTSEC-2026-0001", vulnerable.stdout + vulnerable.stderr)

    def test_missing_and_malformed_locks_fail(self):
        self.assertNotEqual(self.audit().returncode, 0)
        (self.root / "Cargo.lock").write_text("[[package]\nmalformed\n")
        self.assertNotEqual(self.audit().returncode, 0)

    def test_unavailable_advisory_database_fails(self):
        self.write_lock("1.0.1")
        result = subprocess.run(
            [
                self.binary,
                "audit",
                "--file",
                "Cargo.lock",
                "--no-yanked",
                "--db",
                str(self.root / "missing-db"),
                "--url",
                (self.root / "missing-upstream.git").as_uri(),
            ],
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
