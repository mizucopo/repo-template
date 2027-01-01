"""Exercise generated release commands against isolated bare origins and fake Actions."""

import json
import os
import subprocess
import sys
from functools import partial
from pathlib import Path
from unittest import mock

import test_homebrew_notification
import test_release
import test_template
import yaml
from test_release import command, m


class CandidateTest(test_release.NumberingRepository):
    def start(self, *answers, version="1.2.3", python=False):
        if python:
            release = test_release.PythonReleaseTest.install_python_release(self)
        elif answers:
            release = self.install_rendered_numbering(version, *answers)
        else:
            (self.root / m.POLICY).write_text(json.dumps(test_release.POLICY))
            (self.root / "version").write_text(version + "\n")
            release = m
        self.release = release
        script = self.root / ".github/scripts/release.py"
        script.parent.mkdir(exist_ok=True)
        script.write_bytes(Path(release.__file__).read_bytes())
        self.git = release.Git(self.root)
        self.commit("Source")
        self.head = self.merge_pr(1)
        self.ref = release.candidate_ref("42")
        self.output = self.root.parent / "output"
        self.plan_file = self.root.parent / "plan"
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "GITHUB_REPOSITORY": "owner/project",
                    "GITHUB_RUN_ID": "42",
                    "GITHUB_RUN_ATTEMPT": "1",
                    "GITHUB_ACTIONS": "true",
                    "GITHUB_REF": "refs/heads/main",
                    "GITHUB_REF_PROTECTED": "true",
                    "GITHUB_SHA": self.head,
                    "GITHUB_OUTPUT": str(self.output),
                    "RELEASE_PLAN_OUTPUT": str(self.plan_file),
                    "NOTIFICATION_RESULT": "success",
                },
            )
        )
        self.enterContext(mock.patch.object(release, "GitHub", return_value=self.gh))
        self.enterContext(mock.patch.object(release, "image_digest", return_value=None))
        self.prepared = self.cli("prepare")
        self.sha = self.prepared["release_sha"]
        self.tag = self.prepared["release_tag"]
        os.environ.update(
            RELEASE_SHA=self.sha, RELEASE_TAG=self.tag, RELEASE_VERSION=self.prepared["version"]
        )
        self.assertEqual(self.cli("checkout-numbered"), {"tag_exists": "false"})
        self.plan = release.publication_at(self.git, self.sha)
        self.assertEqual(self.cli("plan")["version"], self.prepared["version"])
        self.verification = {}
        version = self.prepared["version"]
        self.public = {
            "id": 7,
            "draft": False,
            "tag_name": self.tag,
            "assets": [],
            "prerelease": self.plan["is_prerelease"],
        }
        if "use_tauri=true" in answers:
            files = [f"project-{version}-{platform}.zip" for platform in release.TAURI_PLATFORMS]
        elif "use_chrome_extension=true" in answers:
            files = [f"project-{version}.zip"]
        elif self.plan.get("rust"):
            files = [
                "rust-release-linux/manifest.json",
                "rust-release-linux/project.tar.gz",
                "rust-release-linux/project.tar.gz.sha256",
            ]
        else:
            files = []
        if files:
            self.verification["files"] = {path: "a" * 64 for path in files}
            self.public["assets"] = [
                {"name": Path(path).name, "size": 15, "state": "uploaded", "digest": "sha256:" + "a" * 64}
                for path in files
                if not path.endswith("manifest.json")
            ]
        if self.plan["images"]:
            (image,) = self.plan["images"]
            digest = "sha256:" + "b" * 64
            self.verification["images"] = {image["name"]: digest}
            receipt = {
                "schema": 1,
                "release_sha": self.sha,
                "release_tag": self.tag,
                "images": [{**image, "digest": digest}],
            }
            self.public["body"] = release.IMAGE_OWNER_START + json.dumps(receipt) + release.IMAGE_OWNER_END
        self.oid = release.finalize(self.git, self.gh, self.sha, "42", verification=self.verification)
        os.environ["RELEASE_TAG_OID"] = self.oid
        self.latest = {"id": 7}
        if not self.plan["images"] and not self.plan["is_prerelease"]:
            os.environ["RELEASE_PROMOTED"] = "true"
        self.state = {
            "id": 42,
            "status": "in_progress",
            "conclusion": None,
            "run_attempt": 1,
            "head_sha": self.head,
            "head_branch": "main",
        }
        self.branch_query = "/actions/runs?branch=automation%2Frelease-candidates%2F42&per_page=100"
        self.sha_query = f"/actions/runs?head_sha={self.sha}&per_page=100"
        self.search = mock.Mock(return_value=self.run_list())
        self.sleep = self.enterContext(mock.patch.object(release.time, "sleep"))
        self.name = f"cleanup-candidate {self.sha} {self.oid}"
        self.jobs = [{"name": self.name, "status": "in_progress", "conclusion": None, "run_attempt": 1}]
        jobs = ["prepare", "promote-latest"]
        jobs.extend(
            ["preflight", "publish", "notify-homebrew"] if "use_tauri=true" in answers else ["release"]
        )
        if self.plan["images"]:
            jobs.append("cleanup-image-owners")
        for job in jobs:
            self.jobs.append(
                {
                    "name": job,
                    "status": "completed",
                    "run_attempt": 1,
                    "conclusion": "skipped"
                    if job == "promote-latest" and self.plan["is_prerelease"]
                    else "success",
                }
            )
        self.history = []
        self.enterContext(mock.patch.object(self.gh, "repo", side_effect=self.repo))
        self.enterContext(mock.patch.object(self.gh, "pages", side_effect=self.pages))

    @staticmethod
    def run_list(*statuses):
        runs = [{"name": "CodeQL", "status": status} for status in statuses]
        return {"total_count": len(runs), "workflow_runs": runs}, False

    def repo(self, path="", *, budget=None):
        if path == "/actions/runs/42":
            return self.state
        if path == "/releases/latest":
            return self.latest
        if path == "/releases/tags/" + self.tag:
            return self.public
        if path in (self.branch_query, self.sha_query):
            self.assertIsInstance(budget, self.release.GitHubReadBudget)
            return self.search(path)
        self.assertEqual(path, "")
        return {"default_branch": "main"}

    def pages(self, path, key):
        self.assertEqual(key, "jobs")
        if path == "/actions/runs/42/jobs?filter=all":
            return self.history
        self.assertEqual(path, f"/actions/runs/42/attempts/{os.environ['GITHUB_RUN_ATTEMPT']}/jobs")
        return self.jobs

    def cli(self, action, *, job=None, root=None):
        self.output.write_text("")
        args = ["release.py", action, "--root", str(root or self.root)]
        with mock.patch.object(sys, "argv", args), mock.patch.dict(os.environ, GITHUB_JOB=job or action):
            if action in ("checkout-numbered", "plan", "finalize"):
                subprocess.run(
                    [sys.executable, "-I", ".github/scripts/release.py", action],
                    cwd=root or self.root,
                    check=True,
                    capture_output=True,
                    text=True,
                )
            else:
                self.release.main()
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def refs(self):
        return dict(line.split(" ")[::-1] for line in command(self.remote, "show-ref").splitlines())

    def exercise_replays(self):
        command(self.remote, "update-ref", "refs/heads/automation/docker-images/unrelated", self.head)
        command(self.remote, "update-ref", self.release.candidate_ref("420"), self.head)
        expected = self.refs()
        self.assertEqual(expected.pop(self.ref), self.sha)
        self.cli("cleanup-candidate")
        self.assertEqual(self.refs(), expected)
        self.history = [{**self.jobs[0], "status": "completed", "conclusion": "success"}]
        command(self.root, "checkout", "main")
        self.sync()
        expected["refs/heads/main"] = self.merge_pr(2)
        self.state["run_attempt"] = 2
        os.environ.update(GITHUB_RUN_ATTEMPT="2", GITHUB_REF_PROTECTED="false")
        for replay in ("downstream", "all"):
            with self.subTest(replay=replay):
                root = self.root.parent / replay
                command(self.root, "clone", "-b", "main", str(self.remote), str(root))
                command(root, "checkout", "--detach", self.head)
                # In particular a tag-only commit is unreachable from main.
                self.assertNotIn("release-candidates/42\n", command(root, "branch", "-r") + "\n")
                if replay == "all":
                    for action in ("intent", "prepare"):
                        self.assertEqual(self.cli(action, root=root), self.prepared)
                # The individual rerun never calls prepare and uses its old outputs.
                for job in ("build", "publish"):
                    self.assertEqual(
                        self.cli("checkout-numbered", root=root, job=job), {"tag_exists": "true"}
                    )
                    self.assertEqual(command(root, "rev-parse", "HEAD"), self.sha)
                self.assertEqual(self.cli("plan", root=root), {"version": self.prepared["version"]})
                self.assertEqual(json.loads(self.plan_file.read_text())["publication"], self.plan)
                self.assertEqual(self.cli("finalize", root=root), {"tag_oid": self.oid})
                self.cli("cleanup-candidate", root=root)
                self.assertEqual(self.refs(), expected)

    def test_standard_prerelease_skips_latest(self):
        self.start(version="1.2.3-rc.1")
        self.assertTrue(self.plan["is_prerelease"])
        self.cli("cleanup-candidate")
        self.sleep.assert_not_called()
        self.assertNotIn(self.ref, self.refs())

    def test_protected_python_recovers_from_tag_only(self):
        self.start(python=True)
        self.assertEqual(self.refs()["refs/heads/main"], self.head)
        self.exercise_replays()
        self.assertNotIn(self.sha, self.refs().values())

    def test_cli_recovers_with_archives_and_internal_manifests(self):
        self.start("release_type=standard", "use_rust=true")
        self.exercise_replays()

    def test_chrome_recovers_after_verified_zip(self):
        self.start("release_type=chrome-extension", "use_chrome_extension=true")
        with mock.patch.dict(self.public, assets=[]), self.assertRaises(self.release.PreparationError):
            self.cli("cleanup-candidate")
        self.exercise_replays()

    def test_tauri_recovers_after_promotion_and_notification(self):
        self.start("release_type=tauri", "use_tauri=true", "homebrew_tap_repository=owner/homebrew-app")
        with (
            mock.patch.dict(self.jobs[-1], conclusion="skipped"),
            self.assertRaises(self.release.PreparationError),
        ):
            self.cli("cleanup-candidate")
        self.exercise_replays()

    def test_docker_recovers_after_ownership_completion(self):
        self.start("release_type=docker", "use_docker=true")
        with mock.patch.dict(self.public, body=""), self.assertRaises(self.release.PreparationError):
            self.cli("cleanup-candidate")
        self.exercise_replays()

    def test_docker_project_recovers_after_revision_numbering(self):
        self.start(
            "release_type=docker-project", "use_docker=true", "docker_version_scheme=upstream-revision"
        )
        self.exercise_replays()

    def test_cleanup_rejects_conflicts_incomplete_or_active_work(self):
        self.start()
        expected = self.refs()
        for target, changes in (
            (self.public, {"draft": True}),
            (self.public, {"tag_name": "another"}),
            (self.latest, {"id": 8}),
            (self.state, {"head_sha": self.sha}),
            (self.state, {"run_attempt": 2}),
            (self.state, {"status": "completed", "conclusion": "cancelled"}),
            (self.jobs[0], {"name": "different"}),
            (self.jobs[1], {"conclusion": "failure"}),
            (self.jobs[2], {"conclusion": "skipped"}),
            (self.jobs[3], {"status": "in_progress"}),
            (self.jobs[3], {"conclusion": "cancelled"}),
            (os.environ, {"RELEASE_VERSION": "0.0.1"}),
            (os.environ, {"RELEASE_TAG_OID": self.sha}),
            (os.environ, {"RELEASE_SHA": self.head}),
            (os.environ, {"GITHUB_RUN_ID": "43"}),
        ):
            with self.subTest(changes=changes), mock.patch.dict(target, changes):
                with self.assertRaises(m.PreparationError):
                    self.cli("cleanup-candidate")
                self.assertEqual(self.refs(), expected)
        with (
            mock.patch.object(self.gh, "pages", side_effect=m.PreparationError("unavailable")),
            self.assertRaises(m.PreparationError),
        ):
            self.cli("cleanup-candidate")
        self.assertEqual(self.refs(), expected)
        command(self.remote, "update-ref", "refs/tags/" + self.tag, self.head)
        with self.assertRaises(m.PreparationError):
            self.cli("cleanup-candidate")
        self.assertEqual(self.refs()[self.ref], self.sha)

    def test_cleanup_waits_for_codeql_and_rechecks_both_searches(self):
        self.start("release_type=docker", "use_docker=true")
        expected = self.refs()
        done = self.run_list("completed")
        with mock.patch.dict(self.public):
            self.search.side_effect = [done, self.run_list("in_progress"), done, done]
            self.sleep.side_effect = lambda seconds: self.public.update(body="")
            with self.assertRaisesRegex(self.release.PreparationError, "image ownership receipt"):
                self.cli("cleanup-candidate")
            self.assertEqual(self.refs(), expected)
        self.search.reset_mock()
        self.sleep.reset_mock()
        self.search.side_effect = [
            done, self.run_list("in_progress"),
            self.run_list("queued"), done,
            done, done,
        ]
        self.sleep.side_effect = lambda seconds: self.assertEqual(self.refs(), expected)
        self.cli("cleanup-candidate")
        self.assertEqual(self.sleep.call_args_list, [mock.call(15)] * 2)
        self.assertEqual(
            self.search.call_args_list, [mock.call(self.branch_query), mock.call(self.sha_query)] * 3
        )
        expected.pop(self.ref)
        self.assertEqual(self.refs(), expected)

    def test_tauri_cleanup_waits_for_long_running_sha_check(self):
        self.start("release_type=tauri", "use_tauri=true", "homebrew_tap_repository=owner/homebrew-app")
        expected = self.refs()
        done = self.run_list("completed")
        # A Rust analysis lasting 8m08s finishes between polls 32 and 33.
        self.search.side_effect = [done, self.run_list("in_progress")] * 33 + [done, done]
        self.cli("cleanup-candidate")
        self.assertEqual(self.sleep.call_args_list, [mock.call(15)] * 33)
        self.assertEqual(
            self.search.call_args_list, [mock.call(self.branch_query), mock.call(self.sha_query)] * 34
        )
        expected.pop(self.ref)
        self.assertEqual(self.refs(), expected)

    def test_cleanup_times_out_with_candidate_intact(self):
        self.start()
        expected = self.refs()
        self.search.return_value = self.run_list("completed", "in_progress")
        with self.assertRaisesRegex(m.PreparationError, f"still in use.*600s.*keeping {self.ref}"):
            self.cli("cleanup-candidate")
        self.assertEqual(self.sleep.call_args_list, [mock.call(15)] * 40)
        self.assertEqual(
            self.search.call_args_list, [mock.call(self.branch_query), mock.call(self.sha_query)] * 41
        )
        self.assertEqual(self.refs(), expected)

    def test_cleanup_counts_slow_checks_against_deadline(self):
        self.start()
        expected = self.refs()
        done = self.run_list("completed")
        active = self.run_list("in_progress")
        for status, elapsed in ((active, 590), (done, 601)):
            with self.subTest(elapsed=elapsed), mock.patch.object(m, "time", sleep=self.sleep) as clock:
                clock.monotonic.return_value = 0
                self.sleep.reset_mock()

                def search(path):
                    if self.sleep.called and path == self.sha_query:
                        clock.monotonic.return_value = elapsed
                        return status
                    return active if path == self.sha_query else done

                self.search.side_effect = search
                with self.assertRaisesRegex(m.PreparationError, f"600s.*keeping {self.ref}"):
                    self.cli("cleanup-candidate")
                self.sleep.assert_called_once_with(15)
                self.assertEqual(self.refs(), expected)

    def test_active_run_never_masks_incomplete_or_invalid_search(self):
        self.start()
        expected = self.refs()
        active = self.run_list("in_progress")
        for bad in (
            m.PreparationError("unavailable"),
            ({"total_count": 2, "workflow_runs": [{"status": "completed"}]}, False),
            ({"total_count": True, "workflow_runs": [{"status": "completed"}]}, False),
            ({"total_count": 1, "workflow_runs": [{}]}, False),
            ({"total_count": 1, "workflow_runs": [None]}, False),
            (self.run_list("completed")[0], True),
            self.run_list(*(["completed"] * 100)),
            self.run_list("queued", "unknown"),
        ):
            with self.subTest(bad=bad):
                self.search.side_effect = [active, bad]
                with self.assertRaises(m.PreparationError):
                    self.cli("cleanup-candidate")
                self.sleep.assert_not_called()
                self.assertEqual(self.refs(), expected)

    def test_cleanup_stops_on_failed_or_incomplete_refresh(self):
        self.start()
        expected = self.refs()
        active = self.run_list("pending")
        done = self.run_list("completed")
        for refresh in ([m.PreparationError("unavailable")], [active, (done[0], True)]):
            with self.subTest(refresh=refresh):
                self.sleep.reset_mock()
                self.search.side_effect = [done, active] + refresh
                with self.assertRaises(m.PreparationError):
                    self.cli("cleanup-candidate")
                self.sleep.assert_called_once_with(15)
                self.assertEqual(self.refs(), expected)

    def test_cleanup_rechecks_evidence_after_waiting(self):
        self.start()
        expected = self.refs()
        for target, change in (
            (self.public, {"draft": True}),
            (self.latest, {"id": 8}),
            (self.state, {"run_attempt": 2}),
            (self.jobs[1], {"conclusion": "failure"}),
        ):
            with self.subTest(change=change), mock.patch.dict(target):
                self.search.side_effect = [self.run_list("queued")] + [self.run_list()] * 3
                self.sleep.reset_mock()
                self.sleep.side_effect = lambda seconds: target.update(change)
                with self.assertRaises(m.PreparationError):
                    self.cli("cleanup-candidate")
                self.sleep.assert_called_once_with(15)
                self.assertEqual(self.refs(), expected)

        def replace_release(seconds):
            self.public.update(id=8)
            self.latest.update(id=8)

        self.search.side_effect = [self.run_list("in_progress")] + [self.run_list()] * 3
        self.sleep.side_effect = replace_release
        with self.assertRaisesRegex(m.PreparationError, "Published release changed"):
            self.cli("cleanup-candidate")
        self.assertEqual(self.refs(), expected)

    def test_cleanup_rechecks_remote_refs_after_waiting(self):
        self.start()
        for ref, replacement in (("refs/tags/" + self.tag, self.sha), (self.ref, self.head)):
            with self.subTest(ref=ref):
                expected = self.refs()
                original = expected[ref]
                expected[ref] = replacement
                self.search.side_effect = [self.run_list("in_progress")] + [self.run_list()] * 3
                self.sleep.side_effect = lambda seconds: command(self.remote, "update-ref", ref, replacement)
                with self.assertRaisesRegex(m.PreparationError, "changed before cleanup"):
                    self.cli("cleanup-candidate")
                self.assertEqual(self.refs(), expected)
                command(self.remote, "update-ref", ref, original)

    def test_deletion_lease_rejects_last_moment_change(self):
        self.start()
        self.search.side_effect = [self.run_list("in_progress")] + [self.run_list()] * 3
        original = m.Git.command
        pushes = []

        def race(git, *args, **kwargs):
            if args[0] == "push":
                pushes.append(args)
                command(self.remote, "update-ref", self.ref, self.head)
            return original(git, *args, **kwargs)

        with mock.patch.object(m.Git, "command", race), self.assertRaises(m.PreparationError):
            self.cli("cleanup-candidate")
        self.sleep.assert_called_once_with(15)
        self.assertEqual(
            pushes, [("push", f"--force-with-lease={self.ref}:{self.sha}", "origin", ":" + self.ref)]
        )
        self.assertEqual(self.refs()[self.ref], self.head)

    def test_rerun_requires_verified_history_even_when_main_has_new_work(self):
        self.start(python=True)
        self.cli("cleanup-candidate")
        self.state["run_attempt"] = 2
        os.environ["GITHUB_RUN_ATTEMPT"] = "2"
        self.history = [{"name": self.name + "different", "run_attempt": 1, "conclusion": "success"}]
        with self.assertRaisesRegex(self.release.PreparationError, "cleanup history"):
            self.cli("prepare")
        for change in ({"RELEASE_VERSION": "9.9.9"}, {"RELEASE_TAG": "other"}, {"GITHUB_RUN_ID": "43"}):
            with mock.patch.dict(os.environ, change), self.assertRaises(subprocess.CalledProcessError):
                self.cli("plan")
        command(self.root, "checkout", "main")
        self.merge_pr(2)
        command(self.remote, "update-ref", "-d", "refs/tags/" + self.tag)
        root = self.root.parent / "no-tag"
        command(self.root, "clone", "-b", "main", str(self.remote), str(root))
        expected = self.refs()
        for action in ("intent", "prepare", "checkout-numbered"):
            error = (
                subprocess.CalledProcessError
                if action == "checkout-numbered"
                else self.release.PreparationError
            )
            with self.subTest(action=action), self.assertRaises(error):
                self.cli(action, root=root)
        self.assertEqual(self.refs(), expected)

    def test_retry_before_numbering_requires_known_failed_prepare(self):
        job = {"name": "prepare", "run_attempt": 1, "conclusion": "failure", "steps": []}
        with mock.patch.object(self.gh, "pages", return_value=[job]):
            m.verify_unprepared_attempts(self.gh, "42", 2)
            with self.assertRaises(m.PreparationError):
                m.verify_unprepared_attempts(self.gh, "42", 3)
            job["steps"].append({"name": "Prepare an immutable release candidate", "conclusion": "success"})
            with self.assertRaises(m.PreparationError):
                m.verify_unprepared_attempts(self.gh, "42", 2)

    def test_retry_cleanup_with_retained_ancestors_only_uses_latest_results(self):
        self.start()
        self.state["run_attempt"] = 3
        os.environ["GITHUB_RUN_ATTEMPT"] = "3"
        self.history = self.jobs[1:]
        self.jobs = [{**self.jobs[0], "run_attempt": 3}]
        self.history.append({**self.history[-1], "run_attempt": 2, "conclusion": "failure"})
        with self.assertRaises(m.PreparationError):
            self.cli("cleanup-candidate")
        self.assertEqual(self.refs()[self.ref], self.sha)
        self.history[-1]["conclusion"] = "success"
        self.cli("cleanup-candidate")
        self.assertNotIn(self.ref, self.refs())

    def test_final_job_waits_for_all_applicable_operations(self):
        evaluate = test_homebrew_notification.HomebrewNotificationTest().job_runs
        helper = test_template.TemplateTest()
        self.addCleanup(helper.doCleanups)
        for workflow, options in (
            ("release", ["release_type=standard", "use_rust=true"]),
            ("docker-release", ["release_type=docker", "use_docker=true", "use_rust=true"]),
            ("docker-release", ["release_type=docker-project", "use_docker=true", "use_aws_ecr=true"]),
            ("tauri-build", ["release_type=tauri", "use_tauri=true", "homebrew_tap_repository=owner/tap"]),
            ("chrome-extension-release", ["release_type=chrome-extension", "use_chrome_extension=true"]),
        ):
            with self.subTest(workflow=workflow, options=options):
                result, project = helper.copy_template(*options)
                self.assertEqual(result.returncode, 0, result.stdout)
                jobs = yaml.safe_load((project / f".github/workflows/{workflow}.yml").read_text())["jobs"]
                cleanup = jobs["cleanup-candidate"]
                self.assertEqual(cleanup["permissions"], {"contents": "write", "actions": "read"})
                self.assertEqual(
                    cleanup["steps"][-1]["run"], "python3 -I .github/scripts/release.py cleanup-candidate"
                )
                self.assertEqual(set(cleanup["needs"]), jobs.keys() - {"cleanup-candidate"})
                publishing = "publish" if "publish" in jobs else "release"
                self.assertEqual(
                    jobs[publishing]["outputs"]["tag_oid"], "${{ steps.finalize.outputs.tag_oid }}"
                )
                self.assertIn(f"needs.{publishing}.outputs.tag_oid", cleanup["env"]["RELEASE_TAG_OID"])
                results = dict.fromkeys(cleanup["needs"], "success")
                outputs = {
                    "prepare": {"publish": "true"},
                    "release": {"is_prerelease": "false", "has_latest_image": "true"},
                    "preflight": {"needs_build": "true", "is_prerelease": "false", "version": "1.2.3"},
                    "promote-latest": {"promoted": "true"},
                }

                eligible = partial(evaluate, jobs, "cleanup-candidate", results, outputs)

                self.assertTrue(eligible())
                self.assertFalse(eligible(cancelled=True))
                for job in results.copy():
                    for status in ("failure", "cancelled", "skipped", ""):
                        with self.subTest(job=job, status=status), mock.patch.dict(results, {job: status}):
                            self.assertFalse(eligible())
                with mock.patch.dict(outputs["prepare"], publish="false"):
                    self.assertFalse(eligible())
                if "rust-builds" in jobs:
                    upload = jobs["rust-builds"]["steps"][-1]
                    self.assertIn("steps.numbering.outputs.tag_exists == 'false'", upload["if"])
                if "publish" in jobs:
                    self.assertIn(
                        "steps.numbering.outputs.tag_exists == 'false'", jobs["build"]["steps"][-1]["if"]
                    )
                    outputs["preflight"]["needs_build"] = "false"
                    results.update(quality="skipped", build="skipped")
                    self.assertTrue(eligible())
                    results["notify-homebrew"] = "skipped"
                    self.assertFalse(eligible())
                    outputs["promote-latest"]["promoted"] = "false"
                    self.assertTrue(eligible())
                if "cleanup-image-owners" in jobs:
                    with (
                        mock.patch.dict(outputs["release"], has_latest_image="false"),
                        mock.patch.dict(results, {"promote-latest": "skipped"}),
                    ):
                        self.assertTrue(eligible())
                if workflow != "chrome-extension-release":
                    for key in ("preflight", "release"):
                        outputs[key]["is_prerelease"] = "true"
                    results["promote-latest"] = "skipped"
                    self.assertTrue(eligible())
