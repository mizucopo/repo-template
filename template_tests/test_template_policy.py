import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from template_tests.template_source import copy_template_source

POLICY = ".github/repo-template-policy.json"
WORKFLOW = ".github/workflows/repo-template-policy.yml"
CHECKER = ".github/scripts/check-template-policy.py"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True,
                                   stderr=subprocess.STDOUT, timeout=30).strip()


def record(repo, message):
    git(repo, "add", "--all")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def create_canonical_template(path):
    copy_template_source(path)
    git(path, "init", "--quiet", "-b", "main")
    record(path, "Current template under test")


class TemplatePolicyTests(unittest.TestCase):
    def test_last_compose_file_retires_only_its_own_dependabot_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, head, canonical = (root / name for name in ("base", "head", "canonical"))
            create_canonical_template(canonical)
            base.mkdir()
            (base / "compose.yaml").write_text("services: {}\n")
            subprocess.run(
                [sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks",
                 "--defaults", "--vcs-ref", "HEAD", str(canonical), str(base)],
                text=True, capture_output=True, check=True, timeout=120,
            )
            answers = base / ".copier-answers.yml"
            content = answers.read_text().replace(str(canonical), "gh:mizucopo/repo-template")
            answers.write_text(content)
            git(base, "init", "--quiet")
            record(base, "Monitor a Compose-only project")
            git(root, "clone", "--quiet", str(base), str(head))
            marker = "repo_template_compose_detected: true\n"
            self.assertIn(marker, content)
            (head / ".copier-answers.yml").write_text(content.replace(marker, ""))
            (head / ".github/dependabot.yml").unlink()

            def verify(allowed):
                result = subprocess.run(
                    [sys.executable, str(base / CHECKER), "--base", str(base),
                     "--head", str(head), "--template", str(canonical)],
                    text=True, capture_output=True, timeout=240,
                )
                self.assertEqual(allowed, result.returncode == 0, result.stdout + result.stderr)
                if not allowed:
                    self.assertIn("dependabot.yml", result.stdout + result.stderr)

            record(head, "Remove only the monitoring")
            verify(False)
            (head / "compose.yaml").rename(head / "docker-compose.yml")
            record(head, "Rename the file")
            verify(False)
            (head / "docker-compose.yml").unlink()
            record(head, "Remove the last file and its monitoring")
            verify(True)
            (base / "compose.yaml").unlink()
            record(base, "Remove the last file before updating Copier")
            verify(True)

    def test_real_copier_render_and_candidate_diff(self):
        self.assertIsNotNone(shutil.which("actionlint"), "actionlint required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, head, canonical = (root / name for name in ("base", "head", "canonical"))
            create_canonical_template(canonical)
            subprocess.run(
                [sys.executable, "-m", "copier", "copy", "--trust", "--skip-tasks",
                 "--defaults", "--vcs-ref", "HEAD", "-d", "use_python=true", "-d", "use_docker=true",
                 str(canonical), str(base)],
                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                check=True, timeout=120,
            )
            lint = subprocess.run(["actionlint", str(base / WORKFLOW)], cwd=base, text=True,
                                  capture_output=True, timeout=30)
            self.assertEqual(0, lint.returncode, lint.stdout + lint.stderr)
            self.assertIn("persist-credentials: false", (base / WORKFLOW).read_text())
            answers = base / ".copier-answers.yml"
            content = answers.read_text().replace(str(canonical), "gh:mizucopo/repo-template")
            answers.write_text(content)
            git(base, "init", "--quiet")
            record(base, "Generated application")
            git(root, "clone", "--quiet", str(base), str(head))
            original = git(head, "rev-parse", "HEAD")

            def verify(success, message=""):
                result = subprocess.run(
                    [sys.executable, str(base / CHECKER), "--base", str(base),
                     "--head", str(head), "--template", str(canonical)],
                    text=True, capture_output=True, timeout=240,
                    env={**os.environ, "COPIER_CACHE_DIR": str(root / "copier-cache")},
                )
                output = result.stdout + result.stderr
                self.assertEqual(success, result.returncode == 0, output)
                self.assertIn(message, output)
                return output

            verify(True)
            for path in (".dockerignore", "Dockerfile.dockerignore", "Dockerfile.dev.dockerignore"):
                with self.subTest(path=path):
                    target = head / path
                    with target.open("a") as file:
                        file.write("!.env\n")
                    record(head, "Allow extra build inputs")
                    verify(False, path)
                    git(head, "reset", "--hard", original)
            self.assertNotIn("use_repo_template_policy:", content)
            (head / ".copier-answers.yml").write_text(content + "use_repo_template_policy: false\n")
            record(head, "Try to disable the mandatory policy with a legacy answer")
            verify(False, "cannot be disabled")
            git(head, "reset", "--hard", original)
            project = head / "pyproject.toml"
            project.write_text(project.read_text().replace('description = "Test Project"',
                                                           'description = "Local behavior"'))
            record(head, "Local project data")
            verify(True)

            project.write_text(project.read_text().replace("line-length = 88", "line-length = 77"))
            (head / POLICY).write_text(json.dumps(
                {"local_workflows": [], "local_managed_keys": ["pyproject.toml:tool.ruff.line-length"]}
            ))
            record(head, "Attempt unilateral checked-key exception")
            verify(False, "pyproject.toml:tool.ruff.line-length")
            git(head, "reset", "--hard", original)

            (head / POLICY).write_text(json.dumps(
                {"local_workflows": [".github/workflows/product.yml"], "local_managed_keys": []}
            ))
            record(head, "Attempt to authorize local workflow in advance")
            verify(False, "new downstream exceptions are not allowed")
            git(head, "reset", "--hard", original)

            custom = head / ".github/workflows/product.yml"
            custom.write_text("name: Product validation\non: push\njobs: {}\n")
            record(head, "Add a local workflow")
            verify(False, ".github/workflows/product.yml")
            (base / POLICY).write_text(json.dumps(
                {"local_workflows": [".github/workflows/product.yml"], "local_managed_keys": []}
            ))
            record(base, "Previously approved explicit product workflow")
            shutil.copyfile(base / POLICY, head / POLICY)
            record(head, "Keep inherited product exception during migration")
            verify(True)
            (head / POLICY).write_text(json.dumps({"local_workflows": [], "local_managed_keys": []}))
            custom.unlink()
            record(head, "Remove inherited product exception and workflow")
            verify(True)

            dependabot = head / ".github/dependabot.yml"
            dependabot.write_text(dependabot.read_text().replace('"weekly"', '"daily"'))
            record(head, "Make a local dependency schedule change")
            verify(False, ".github/dependabot.yml")
            git(head, "reset", "--hard", original)

            managed = head / ".github/workflows/pr-quality-checks.yml"
            managed.write_text(managed.read_text() + "\n# local duplicate step\n")
            record(head, "Modify managed workflow")
            verify(False, ".github/workflows/pr-quality-checks.yml")
            git(head, "reset", "--hard", original)
            (head / WORKFLOW).unlink()
            record(head, "Remove managed guard")
            verify(False, WORKFLOW)

            git(head, "reset", "--hard", original)
            template_path = next((canonical / "template/.github/workflows").glob(
                "*pr-quality-checks.yml*"
            ))
            note = "\n# Shared upstream change\n"
            template_path.write_text(template_path.read_text() + note)
            record(canonical, "Update the canonical workflow")
            canonical_sha = git(canonical, "rev-parse", "HEAD")
            (head / ".copier-answers.yml").write_text(
                "\n".join(
                    f"_commit: {canonical_sha}" if line.startswith("_commit:") else line
                    for line in content.splitlines()
                ) + "\n"
            )
            managed.write_text(managed.read_text() + note)
            record(head, "Apply the canonical revision")
            verify(True)
