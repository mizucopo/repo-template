import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote, urljoin

import test_template
import yaml


class ReleaseTemplateTest(unittest.TestCase):
    def setUp(self):
        self.helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(self.helper.doCleanups)

    def render(self, *answers):
        result, root = self.helper.copy_template(*answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        return root

    def test_tauri_release_checks_out_verified_numbering_without_shared_caches(self):
        for legacy in ((), ("tauri_release_commit=tag",)):
            with self.subTest(legacy=legacy):
                root = self.render("use_tauri=true", "release_type=tauri", *legacy)
                policy = json.loads((root / ".github/release.json").read_text())
                self.assertNotIn("tauri_tag_numbering", policy["publication"])
                workflow = yaml.safe_load(
                    (root / ".github/workflows/tauri-build.yml").read_text()
                )
                self.assertEqual(workflow["cache-mode"], "none")
                jobs = workflow["jobs"]
                prepared_sha = "${{ needs.prepare.outputs.release_sha }}"
                preflight_sha = "${{ needs.preflight.outputs.release_sha }}"
                self.assertEqual(jobs["preflight"]["outputs"]["release_sha"], prepared_sha)
                for name in ("preflight", "quality", "build", "publish", "promote-latest"):
                    job = jobs[name]
                    read_only = name in ("quality", "build")
                    self.assertEqual(
                        job["env"]["RELEASE_SHA"],
                        prepared_sha if name == "preflight" else preflight_sha,
                    )
                    self.assertNotIn("cache-mode", job)
                    self.assertEqual(
                        job["permissions"]["contents"], "read" if read_only else "write"
                    )
                    checkout, setup_python, verify, *_ = job["steps"]
                    self.assertTrue(checkout["uses"].startswith("actions/checkout@"))
                    self.assertEqual(
                        checkout["with"],
                        {
                            "ref": "${{ github.sha }}",
                            "fetch-depth": 0,
                            "persist-credentials": not read_only,
                        },
                    )
                    self.assertEqual(
                        setup_python["uses"].split("@", 1)[0], "actions/setup-python"
                    )
                    self.assertEqual(setup_python["with"], {"python-version": "3.14"})
                    self.assertNotIn("if", setup_python)
                    self.assertNotIn("continue-on-error", setup_python)
                    self.assertEqual(
                        verify["run"], "python -I .github/scripts/release.py checkout-numbered"
                    )
                    self.assertNotIn("if", verify)
                    self.assertNotIn("continue-on-error", verify)
                    if read_only:
                        setup = next(
                            step for step in job["steps"]
                            if step.get("uses", "").startswith("actions/setup-node@")
                        )
                        self.assertIs(setup["with"]["package-manager-cache"], False)
                        self.assertNotIn("cache", setup["with"])

    def test_docker_release_verifies_after_push_before_publication(self):
        for extra in ((), ("use_rust=true",), ("use_aws_ecr=true",)):
            with self.subTest(extra=extra):
                root = self.render("use_docker=true", "release_type=docker", *extra)
                workflow = yaml.safe_load((root / ".github/workflows/docker-release.yml").read_text())
                steps = workflow["jobs"]["release"]["steps"]
                names = [step["name"] for step in steps]
                build = steps[names.index("Build candidate image")]
                verified = steps[names.index("Verify candidate image digest")]
                finalize = steps[names.index("Finalize Git tag and publish verified image")]
                # publish-images reserves new tags and checks ownership of tags found on rerun.
                self.assertEqual(finalize["run"], "python3 -I .github/scripts/release.py publish-images")
                self.assertEqual(finalize["env"]["GH_TOKEN"], "${{ github.token }}")
                self.assertNotIn("if", finalize)
                self.assertNotIn("continue-on-error", finalize)
                self.assertIn("steps.staging.outputs.stage_tag", build["with"]["tags"])
                self.assertIn("steps.build-image.outputs.digest", verified["env"]["BUILT_IMAGE_DIGEST"])
                self.assertIn("steps.verified-image.outputs.digest", finalize["env"]["VERIFIED_IMAGE_DIGEST"])
                self.assertLess(names.index("Build candidate image"), names.index("Smoke test candidate image"))
                self.assertLess(names.index("Smoke test candidate image"), names.index(finalize["name"]))
                self.assertLess(names.index(finalize["name"]), names.index("Create GitHub Release"))
                self.assertLess(
                    names.index("Create GitHub Release"),
                    names.index("Complete GitHub Release distribution"),
                )
                self.assertNotIn("continue-on-error", verified)
                self.assertIn("release", workflow["jobs"]["promote-latest"]["needs"])
                self.assertEqual(build["if"], "steps.release-state.outputs.tag_exists != 'true'")

    def test_docker_owner_cleanup_waits_for_publication_and_latest(self):
        cases = [
            ("docker-release.yml", ("release_type=docker",)),
            ("docker-release.yml", ("release_type=docker", "use_aws_ecr=true")),
            ("docker-release.yml", ("release_type=docker", "use_rust=true")),
            ("docker-release.yml", ("release_type=docker-project",)),
        ]
        for name, answers in cases:
            with self.subTest(name=name, answers=answers):
                root = self.render("use_docker=true", *answers)
                workflow = yaml.safe_load((root / ".github/workflows" / name).read_text())
                cleanup = workflow["jobs"]["cleanup-image-owners"]
                self.assertEqual(cleanup["needs"], ["prepare", "release", "promote-latest"])
                self.assertEqual(
                    cleanup["if"],
                    "${{ !cancelled() && needs.prepare.outputs.publish == 'true' "
                    "&& needs.release.result == 'success' "
                    "&& (needs.promote-latest.result == 'success' "
                    "|| needs.promote-latest.result == 'skipped') }}",
                )
                self.assertEqual(cleanup["permissions"]["actions"], "read")
                self.assertNotIn("actions", workflow["permissions"])
                self.assertEqual(workflow["concurrency"]["group"], "release-main")
                self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
                steps = cleanup["steps"]
                self.assertEqual(steps[-1]["run"], "python3 -I .github/scripts/release.py image-owner-complete")
                self.assertNotIn("continue-on-error", steps[-1])
                self.assertFalse((root / "_docker_image_owner_cleanup.yml").exists())

    def test_standard_docker_without_latest_skips_promotion_and_allows_cleanup(self):
        for extra in ((), ("use_aws_ecr=true",)):
            root = self.render(
                "use_docker=true", "release_type=docker", *extra
            )
            jobs = yaml.safe_load(
                (root / ".github/workflows/docker-release.yml").read_text()
            )["jobs"]
            metadata = next(
                s for s in jobs["release"]["steps"] if s.get("id") == "metadata"
            )
            self.assertEqual(
                jobs["release"]["outputs"]["has_latest_image"],
                "${{ steps.metadata.outputs.has_latest_image }}",
            )
            self.assertIn(
                "needs.release.outputs.has_latest_image == 'true'",
                jobs["promote-latest"]["if"],
            )
            self.assertIn(
                "needs.promote-latest.result == 'skipped'",
                jobs["cleanup-image-owners"]["if"],
            )
            for image in (None, "main"):
                for prerelease in (False, True):
                    with (
                        self.subTest(extra=extra, latest=image, prerelease=prerelease),
                        tempfile.TemporaryDirectory() as directory,
                    ):
                        plan = Path(directory) / "plan.json"
                        output = Path(directory) / "output"
                        plan.write_text(
                            json.dumps(
                                {
                                    "publication": {
                                        "is_prerelease": prerelease,
                                        "latest_image": image,
                                    }
                                }
                            )
                        )
                        result = subprocess.run(
                            ["bash", "-e", "-o", "pipefail"],
                            input=metadata["run"],
                            text=True,
                            capture_output=True,
                            check=False,
                            env={
                                **os.environ,
                                "RELEASE_PLAN_OUTPUT": str(plan),
                                "GITHUB_OUTPUT": str(output),
                            },
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        values = dict(
                            line.split("=", 1)
                            for line in output.read_text().splitlines()
                        )
                        self.assertEqual(
                            values["has_latest_image"], str(image is not None).lower()
                        )
                        self.assertEqual(
                            values["is_prerelease"], str(prerelease).lower()
                        )

    def test_representative_publication_projects_are_already_formatted(self):
        self.assert_publication_projects_are_formatted([
            ("use_chrome_extension=true", "release_type=chrome-extension"),
            ("use_tauri=true", "use_rust=true", "release_type=tauri"),
            ("use_tauri=true", "use_docker=true", "release_type=docker-project"),
        ])

    def test_remaining_publication_projects_are_already_formatted(self):
        chrome = (
            "use_chrome_extension=true",
            "release_type=chrome-extension",
        )
        tauri = ("use_tauri=true", "release_type=tauri")
        docker = (
            "use_tauri=true",
            "use_docker=true",
            "release_type=docker",
        )
        self.assert_publication_projects_are_formatted([
            ("use_chrome_extension=true", "use_rust=true", "release_type=standard"),
            chrome,
            tauri,
            tauri + ("use_rust=true",),
            docker,
            docker + ("use_aws_ecr=true",),
            ("use_chrome_extension=true", "release_type=standard"),
            ("use_tauri=true", "release_type=standard"),
            (
                "use_chrome_extension=true", "use_docker=true",
                "release_type=docker",
            ),
            (
                "use_chrome_extension=true", "use_docker=true",
                "release_type=docker-project",
            ),
        ])

    def assert_publication_projects_are_formatted(self, cases):
        with tempfile.TemporaryDirectory() as tools_directory:
            tools = Path(tools_directory)
            prettier_cli = tools / "node_modules/.bin/prettier"
            env = {
                **os.environ,
                "npm_config_cache": str(test_template.NPM_CACHE),
                "PATH": str(prettier_cli.parent) + os.pathsep + os.environ["PATH"],
            }
            for answers in cases:
                with self.subTest(answers=answers):
                    root = self.render(*answers)
                    package = json.loads((root / "package.json").read_text())
                    prettier = package["devDependencies"]["prettier"]
                    if not prettier_cli.exists():
                        installed = subprocess.run(
                            [
                                "npm", "install", "--no-audit", "--no-fund",
                                "--ignore-scripts", "--prefix", str(tools),
                                "prettier@" + prettier,
                            ],
                            capture_output=True,
                            text=True,
                            env=env,
                        )
                        self.assertEqual(
                            installed.returncode, 0, installed.stdout + installed.stderr
                        )
                    checked_paths = ["CONTRIBUTING.md", "docs/release.md", ".github/release.json"]
                    if "release_type=tauri" in answers:
                        checked_paths.append(".github/workflows/tauri-build.yml")
                    if "release_type=docker-project" in answers:
                        checked_paths.append(".github/workflows/docker-quality-checks.yml")
                    for path in checked_paths:
                        self.assertTrue((root / path).is_file(), path)
                        info = subprocess.run(
                            [str(prettier_cli), "--file-info", path],
                            cwd=root,
                            capture_output=True,
                            text=True,
                            env=env,
                        )
                        self.assertEqual(info.returncode, 0, info.stdout + info.stderr)
                        self.assertFalse(json.loads(info.stdout)["ignored"], path)
                    self.assertEqual(package["scripts"]["format:check"], "prettier --check .")
                    checked = subprocess.run(
                        ["npm", "run", "format:check"],
                        cwd=root,
                        capture_output=True,
                        text=True,
                        env=env,
                    )
                    self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_release_paths_follow_runtime_sources_and_publication(self):
        runtimes = [
            ((), ["version"]),
            (("use_python=true",), ["pyproject.toml"]),
            (("use_rust=true",), ["Cargo.toml"]),
            (
                ("use_chrome_extension=true",),
                ["package.json", "src/manifest.json"],
            ),
            (
                ("use_tauri=true",),
                ["package.json", "src-tauri/tauri.conf.json", "src-tauri/Cargo.toml"],
            ),
        ]
        publications = [
            (("release_type=standard",), []),
            (
                ("use_docker=true", "release_type=docker"),
                ["Dockerfile"],
            ),
            (
                ("use_docker=true", "release_type=docker-project"),
                ["Dockerfile"],
            ),
        ]
        for runtime, sources in runtimes:
            for publication, build_inputs in publications:
                with self.subTest(runtime=runtime, publication=publication):
                    root = self.render(*runtime, *publication)
                    policy = json.loads((root / ".github/release.json").read_text())
                    self.assertEqual(
                        [source["path"] for source in policy["version"]["sources"]],
                        sources,
                    )
                    self.assertEqual(
                        policy["publication"]["release_paths"], sources + build_inputs
                    )
                    for source in sources:
                        self.assertTrue((root / source).is_file(), source)
                    self.assertNotIn("revision_path", policy["version"])
                    self.assertFalse((root / "revision").exists())
                    if runtime == ("use_python=true",) and publication == ("release_type=standard",):
                        self.assertEqual(policy["publication"]["python_tag_numbering"], "auto")
                        self.assertFalse(policy["version"]["locks"][0]["optional"])
                    else:
                        self.assertNotIn("python_tag_numbering", policy["publication"])
                    if "use_docker=true" in publication:
                        self.assertFalse((root / ".github/scripts/docker-image-pipeline.py").exists())
                        # The destination owns the Dockerfile required by this workflow.
                        workflow = (root / ".github/workflows/docker-release.yml").read_text()
                        self.assertIn("docker build --check .", workflow)

    def test_release_paths_follow_runtime_source_precedence(self):
        cases = [
            (
                ("use_python=true", "use_rust=true"),
                ["pyproject.toml"],
            ),
            (
                ("use_python=true", "use_rust=true", "use_chrome_extension=true"),
                ["package.json", "src/manifest.json"],
            ),
            (
                ("use_python=true", "use_tauri=true"),
                ["package.json", "src-tauri/tauri.conf.json", "src-tauri/Cargo.toml"],
            ),
        ]
        for answers, sources in cases:
            with self.subTest(answers=answers):
                root = self.render(*answers, "release_type=standard")
                policy = json.loads((root / ".github/release.json").read_text())
                self.assertEqual(policy["publication"]["release_paths"], sources)
                self.assertNotIn("python_tag_numbering", policy["publication"])
                for source in sources:
                    self.assertTrue((root / source).is_file(), source)

    def test_distribution_release_paths_follow_runtime_and_package_root(self):
        root = self.render("use_chrome_extension=true", "release_type=chrome-extension")
        policy = json.loads((root / ".github/release.json").read_text())
        self.assertEqual(policy["publication"]["release_paths"], ["package.json", "src/manifest.json"])
        self.assertEqual({lock["path"] for lock in policy["version"]["locks"]}, {"package-lock.json"})
        root = self.render("use_tauri=true", "release_type=tauri")
        policy = json.loads((root / ".github/release.json").read_text())
        self.assertEqual(
            policy["publication"]["release_paths"],
            ["package.json", "src-tauri/tauri.conf.json", "src-tauri/Cargo.toml"],
        )

    def test_release_source_and_path_fields_match_project_formatter(self):
        def value_text(document, field):
            match = re.search(rf'"{field}":\s*', document)
            self.assertIsNotNone(match, field)
            start = match.end()
            _, length = json.JSONDecoder().raw_decode(document[start:])
            return document[start:start + length]

        cases = [
            ("use_chrome_extension=true", "release_type=chrome-extension"),
            ("use_tauri=true", "release_type=tauri"),
            (
                "use_tauri=true", "use_docker=true",
                "release_type=docker",
            ),
        ]
        for answers in cases:
            with self.subTest(answers=answers):
                root = self.render(*answers)
                package = json.loads((root / "package.json").read_text())
                result = subprocess.run(
                    [
                        "npm", "exec", "--yes", "--package",
                        "prettier@" + package["devDependencies"]["prettier"],
                        "--", "prettier", ".github/release.json",
                    ],
                    cwd=root,
                    env={**os.environ, "npm_config_cache": str(test_template.NPM_CACHE)},
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                original = (root / ".github/release.json").read_text()
                # Other publication formatting is tracked in #162.
                for field in ("sources", "release_paths"):
                    self.assertEqual(
                        value_text(original, field), value_text(result.stdout, field),
                        field,
                    )

    def test_release_guide_matches_generated_publication(self):
        cases = [
            ("release_type=tauri", "use_tauri=true"),
            ("release_type=tauri", "use_tauri=true", "use_docker=true", "use_aws_ecr=true"),
            (
                "release_type=tauri", "use_tauri=true", "use_rust=true", "use_docker=true",
                "homebrew_tap_repository=owner/homebrew-app",
            ),
            ("release_type=standard",),
            ("release_type=standard", "use_rust=true"),
            ("release_type=standard", "use_python=true", "use_docker=true"),
            ("release_type=docker", "use_docker=true"),
            ("release_type=docker", "use_docker=true", "use_rust=true"),
            ("release_type=docker", "use_docker=true", "docker_version_scheme=upstream-revision-python"),
            (
                "release_type=docker-project", "use_docker=true", "use_rust=true",
                "use_aws_ecr=true", "docker_version_scheme=upstream-revision",
            ),
            ("release_type=docker", "use_docker=true", "use_tauri=true"),
            ("release_type=chrome-extension", "use_chrome_extension=true", "use_rust=true"),
        ]
        for answers in cases:
            with self.subTest(answers=answers):
                root = self.render(*answers)
                policy = json.loads((root / ".github/release.json").read_text())
                publication = policy["publication"]
                workflows = root / ".github/workflows"
                guide = (root / "docs/release.md").read_text()
                self.assertIn("## 通常の流れ", guide)
                self.assertIn("refs/heads/automation/release-candidates/", guide)
                self.assertIn("## 失敗と復旧", guide)
                self.assertIn("../CONTRIBUTING.md#リリース分類", guide)

                registries = {image["registry"] for image in publication["images"]}
                rust = "rust" in publication
                tauri = (workflows / "tauri-build.yml").exists()
                chrome = (workflows / "chrome-extension-release.yml").exists()
                tap = (root / "docs/homebrew-tap-notification.md").exists()
                aws_auth = any(
                    "secrets.AWS_ROLE_ARN" in path.read_text()
                    for path in workflows.glob("*.yml")
                )
                sections = [
                    (rust or tauri or chrome or bool(registries), ("## 配布案内",)),
                    (rust or tauri, ("native-distribution-configuration.md",)),
                    (rust, (
                        "Rust CLI", "<package>-<tag>-linux-x86_64.tar.gz", "<archive>.sha256",
                        "tests/release_smoke.py", "publication.rust.stage_command",
                    )),
                    (bool(registries), (
                        "Docker Release", "docker-build-context.md", "image-verify",
                        "cleanup-image-owners", "automation/docker-images/", "docker pull",
                    )),
                    ("dockerhub" in registries, ("Docker Hub", "DOCKERHUB_TOKEN")),
                    ("ecr" in registries, ("ECR",)),
                    (aws_auth, ("AWS_ROLE_ARN", "OIDC")),
                    (policy["version"]["scheme"] == "upstream-revision", (
                        "## upstream-revision への更新", "version や revision を元に戻さない",
                    )),
                    ("python_tag_numbering" in publication, ("## Python と保護された main",)),
                    (tauri, (
                        "### Tauri 配布", "linux-x86_64.zip", "tests/gui-smoke.sh",
                        "tauri-updater.md", "Tauri Release Monitor", "Source code",
                    )),
                    (tap, ("homebrew-tap-notification.md",)),
                    (chrome, ("<repository>-<version>.zip",)),
                ]
                for enabled, markers in sections:
                    for marker in markers:
                        self.assertEqual(marker in guide, enabled, marker)
                if not registries:
                    self.assertNotRegex(guide, r"Docker|image tag|イメージ")
                if not rust:
                    self.assertNotRegex(guide, r"rust-release-|Rust manifest|rust-builds|RUST_RELEASE_")
                if tauri and "use_rust=true" in answers:
                    self.assertIn('path = ".."', guide)
                if "use_docker=true" in answers:
                    docker_guide = (root / "docs/docker-build-context.md").read_text()
                    self.assertEqual("Docker Release" in docker_guide, bool(registries))
                    self.assertEqual("tests/release_smoke.py" in docker_guide, bool(registries) and rust)
                for link in re.findall(r"\]\(([^)]+)\)", guide):
                    if not link.startswith("https://"):
                        self.assertTrue((root / "docs" / link.split("#")[0]).is_file(), link)

    def test_contribution_policy_is_generated_and_all_reader_links_resolve(self):
        cases = [
            ("release_type=standard",),
            ("use_docker=true", "release_type=docker"),
            ("use_docker=true", "release_type=docker-project"),
            (
                "use_chrome_extension=true",
                "release_type=chrome-extension",
            ),
            ("use_tauri=true", "release_type=tauri"),
            (
                "use_tauri=true", "release_type=tauri",
                "homebrew_tap_repository=owner/homebrew-app",
            ),
            (),
            ("project_version=",),
            ("use_tauri=true", "use_rust=true", "use_docker=true", "release_type=none"),
        ]
        for answers in cases:
            with self.subTest(answers=answers):
                root = self.render(*answers)
                guide = root / "CONTRIBUTING.md"
                self.assertTrue(guide.is_file())
                for name in ("commits", "create-pr", "codex-review"):
                    path = f"docs/agents/{name}.md"
                    self.assertIn(f"]({path})", guide.read_text())
                    self.assertTrue((root / path).is_file())
                publication = any(a.startswith("release_type=") and a != "release_type=none" for a in answers)
                readers = [
                    root / "AGENTS.md",
                    root / "docs/agents/create-pr.md",
                    root / ".github/pull_request_template.md",
                ]
                if any(a.startswith("homebrew_tap_repository=") for a in answers):
                    readers.append(root / "docs/homebrew-tap-notification.md")
                if publication:
                    readers.append(root / "docs/release.md")
                    for level in ("patch", "minor", "major"):
                        self.assertIn(f"`release:{level}`", guide.read_text())
                    text = guide.read_text()
                    self.assertIn("SemVer・Chrome・upstream-revision は同じ分類ラベル", text)
                    self.assertIn("分類ラベルがなければ", text)
                    self.assertIn("成功扱いでスキップ", text)
                    self.assertIn("](docs/release.md)", text)
                else:
                    self.assertFalse((root / "docs/release.md").exists())
                    self.assertNotIn("docs/release.md", guide.read_text())
                    self.assertNotIn("`release:patch`", guide.read_text())
                    self.assertIn(
                        "このテンプレートの回答では公開 workflow を生成しません。",
                        guide.read_text(),
                    )
                    self.assertNotIn(
                        "このプロジェクトには公開 workflow がないため",
                        guide.read_text(),
                    )
                for reader in readers:
                    links = re.findall(r"\]\(([^)]+)\)", reader.read_text())
                    policy_links = [link for link in links if "CONTRIBUTING.md" in link]
                    self.assertTrue(policy_links, reader)
                    for link in policy_links:
                        path, _, fragment = link.partition("#")
                        if reader.name == "pull_request_template.md":
                            self.assertEqual(
                                urljoin("https://github.com/owner/project/pull/123", path),
                                "https://github.com/owner/project/blob/main/CONTRIBUTING.md",
                            )
                        else:
                            self.assertEqual(
                                (reader.parent / path).resolve(), guide.resolve()
                            )
                        if fragment:
                            self.assertIn("## " + unquote(fragment), guide.read_text())
                for document in root.rglob("*.md"):
                    if document != guide:
                        self.assertNotRegex(
                            document.read_text(), r"release:(?:patch|minor|major)", document
                        )

    def test_copier_update_migrates_upstream_classification_without_resetting_project(self):
        script_path = next(test_template.TEMPLATE.glob(".github/*scripts*/release.py.jinja"))
        current_script = script_path.read_text()
        rendered = self.render(
            "use_python=false", "use_docker=true",
            "release_type=docker-project",
        )
        current_rendered_script = (rendered / ".github/scripts/release.py").read_text()
        # The former upstream-revision classification command exited without a PR event.
        previous_script = "#!/usr/bin/env python3\n"
        template, template_script = self.helper.create_versioned_template(
            str(script_path.relative_to(test_template.TEMPLATE)), previous_script
        )
        project = self.helper.create_versioned_project(
            template, "use_python=false", "use_docker=true",
            "release_type=docker-project",
        )
        policy_file = project / ".github/release.json"
        policy = json.loads(policy_file.read_text())
        policy["version"].update(scheme="upstream-revision", revision_path="revision")
        policy["publication"].update(
            release_tag="{version}{revision_suffix}",
            release_paths=["version", "revision", "Dockerfile", "scripts/build.sh"],
            latest_image="custom",
            images=[{
                "name": "custom", "repository": "owner/project-custom",
                "registry": "dockerhub", "tag": "{version}-custom{revision_suffix}",
                "aliases": ["latest"],
            }],
        )
        policy_file.write_text(json.dumps(policy, indent=2) + "\n")
        saved_policy = policy_file.read_bytes()
        (project / "version").write_text("2.46.4\n")
        (project / "revision").write_text("r7\n")
        self.helper.commit_repository(project, "retain upstream version and custom publication")
        script = project / ".github/scripts/release.py"
        env = {
            key: value for key, value in os.environ.items()
            if key not in {"GH_TOKEN", "GITHUB_TOKEN", "GITHUB_EVENT_PATH"}
        }
        env["GITHUB_REPOSITORY"] = "owner/project"

        def classify():
            return subprocess.run(
                [sys.executable, "-I", str(script), "classification"], cwd=project,
                env=env, capture_output=True, text=True,
            )

        previous = classify()
        self.assertEqual(previous.returncode, 0, previous.stdout + previous.stderr)
        template_script.write_text(current_script)
        self.helper.commit_repository(template, "require classification for all release schemes")
        updated = self.helper.update_versioned_project(project)
        self.assertEqual(updated.returncode, 0, updated.stdout)
        self.assertEqual(script.read_text(), current_rendered_script)
        self.assertEqual(policy_file.read_bytes(), saved_policy)
        self.assertEqual((project / "version").read_text(), "2.46.4\n")
        self.assertEqual((project / "revision").read_text(), "r7\n")
        workflow = yaml.safe_load(
            (project / ".github/workflows/release-classification.yml").read_text()
        )
        steps = workflow["jobs"]["release-classification"]["steps"]
        self.assertTrue(any(
            step.get("run") == "python3 -I .github/scripts/release.py classification"
            for step in steps
        ))
        # The updated command reads the PR event even with a custom upstream policy.
        result = classify()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GITHUB_EVENT_PATH", result.stderr)
        self.assertFalse(list(project.rglob("*.rej")))

    def test_copier_update_preserves_project_owned_release_policy(self):
        current_guide = (test_template.TEMPLATE / "CONTRIBUTING.md.jinja").read_text()
        previous_guide = (
            current_guide.rsplit("{% else %}", 1)[0]
            + "{% else %}\n"
            + "このプロジェクトには公開 workflow がないため、PR のリリース分類は不要です。\n"
            + "{% endif -%}\n"
        )
        custom_workflow = """name: Project-owned release
on:
  workflow_dispatch:
    inputs:
      upstream_n8n_version:
        required: true
      extended_image_revision:
        required: true
jobs:
  publish:
    runs-on: ubuntu-latest
    steps:
      - run: ./scripts/project-release.sh
"""
        custom_policy = (
            "# 独自リリース方針\n\n"
            "タグは Upstream n8n Version と Extended Image Revision から決定します。\n"
            "release:* ラベルによる汎用採番は利用しません。\n"
        )
        custom_guidance = (
            "\n## 独自リリース\n\n"
            "[独自リリース方針](docs/project-release.md) に従って公開してください。\n"
        )
        for version_management in (False, True):
            with self.subTest(version_management=version_management):
                template, template_guide = self.helper.create_versioned_template(
                    "CONTRIBUTING.md.jinja", previous_guide
                )
                project = self.helper.create_versioned_project(
                    template,
                    "use_python=false",
                    "use_docker=true",
                    "project_version=0.1.0" if version_management else "project_version=",
                )
                workflow = project / ".github/workflows/release-n8n-extended.yml"
                workflow.write_text(custom_workflow)
                policy = project / "docs/project-release.md"
                policy.write_text(custom_policy)
                guide = project / "CONTRIBUTING.md"
                guide.write_text(
                    guide.read_text().replace(
                        "# コントリビューション\n",
                        "# コントリビューション\n" + custom_guidance,
                        1,
                    )
                )
                self.helper.commit_repository(project, "project-owned release policy")

                template_guide.write_text(current_guide)
                self.helper.commit_repository(template, "update contribution guidance")
                updated = self.helper.update_versioned_project(project)

                self.assertEqual(updated.returncode, 0, updated.stdout)
                self.assertEqual(workflow.read_text(), custom_workflow)
                self.assertEqual(policy.read_text(), custom_policy)
                updated_guide = guide.read_text()
                self.assertIn(custom_guidance, updated_guide)
                self.assertNotIn("<<<<<<<", updated_guide)
                self.assertIn(
                    "このテンプレートの回答では公開 workflow を生成しません。",
                    updated_guide,
                )
                self.assertNotIn(
                    "このプロジェクトには公開 workflow がないため", updated_guide
                )
                self.assertIn(
                    "独自の公開 workflow がある場合は、プロジェクトのリリース方針に従ってください。",
                    updated_guide,
                )
                self.assertIn("CONTRIBUTING.md", (project / "AGENTS.md").read_text())
                self.assertFalse((project / ".github/release.json").exists())
                self.assertFalse(
                    (project / ".github/workflows/release-classification.yml").exists()
                )
                answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
                self.assertEqual(bool(answers["project_version"]), version_management)
                self.assertEqual(answers["release_type"], "none")
                self.assertNotIn("use_version_management", answers)

    def test_all_publication_workflows_reject_non_main_before_preparation(self):
        cases = [
            ("release.yml", ("release_type=standard",)),
            (
                "docker-release.yml",
                ("use_docker=true", "release_type=docker"),
            ),
            (
                "docker-release.yml",
                (
                    "use_docker=true",
                    "release_type=docker",
                    "use_aws_ecr=true",
                ),
            ),
            (
                "chrome-extension-release.yml",
                (
                    "use_chrome_extension=true",
                    "release_type=chrome-extension",
                ),
            ),
            (
                "tauri-build.yml",
                ("use_tauri=true", "release_type=tauri"),
            ),
            (
                "docker-release.yml",
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker-project",
                ),
            ),
        ]
        for name, answers in cases:
            with self.subTest(name=name, answers=answers):
                root = self.render(*answers)
                workflow = yaml.safe_load(
                    (root / ".github/workflows" / name).read_text()
                )
                triggers = workflow.get("on", workflow.get(True))
                self.assertEqual(triggers["push"]["branches"], ["main"])
                self.assertIn("workflow_dispatch", triggers)
                prepare = workflow["jobs"]["prepare"]
                self.assertNotIn("if", prepare)
                self.assertFalse(prepare.get("continue-on-error"))
                guard = prepare["steps"][0]
                self.assertNotIn("if", guard)
                self.assertNotIn("uses", guard)
                self.assertFalse(guard.get("continue-on-error"))
                for event, ref, success in [
                    ("push", "refs/heads/main", True),
                    ("workflow_dispatch", "refs/heads/main", True),
                    ("workflow_dispatch", "refs/heads/feature", False),
                    ("workflow_dispatch", "refs/heads/main/feature", False),
                    ("workflow_dispatch", "refs/tags/main", False),
                    ("workflow_dispatch", "", False),
                ]:
                    with self.subTest(event=event, ref=ref):
                        result = subprocess.run(
                            ["bash", "-e", "-o", "pipefail"],
                            input=guard["run"],
                            cwd=root,
                            env={
                                **os.environ,
                                "GITHUB_EVENT_NAME": event,
                                "GITHUB_REF": ref,
                            },
                            text=True,
                            capture_output=True,
                        )
                        self.assertEqual(result.returncode == 0, success, result.stderr)
                        if not success:
                            self.assertIn(
                                "::error::Release requires main. Select the main branch",
                                result.stdout + result.stderr,
                            )
                for job_name, job in workflow["jobs"].items():
                    if job_name == "prepare":
                        continue
                    needs = job["needs"]
                    needs = [needs] if isinstance(needs, str) else needs
                    self.assertTrue(needs)
                    pending, ancestors = list(needs), set()
                    while pending:
                        dependency = pending.pop()
                        if dependency in ancestors:
                            continue
                        ancestors.add(dependency)
                        parents = workflow["jobs"][dependency].get("needs", [])
                        pending.extend([parents] if isinstance(parents, str) else parents)
                    self.assertIn("prepare", ancestors)
                    self.assertFalse(job.get("continue-on-error"))
                    if "always()" in job.get("if", ""):
                        self.assertIn("needs.preflight.result == 'success'", job["if"])

    def test_release_classifies_version_and_skips_prerelease_latest(self):
        for name, answers in [
            ("release.yml", ("release_type=standard",)),
            ("docker-release.yml", ("use_docker=true", "release_type=docker")),
            ("docker-release.yml", ("use_docker=true", "release_type=docker", "use_aws_ecr=true")),
        ]:
            with self.subTest(name=name, answers=answers):
                self.assert_release_classification(self.render(*answers), name)

    def assert_release_classification(self, root, name):
        jobs = yaml.safe_load((root / ".github/workflows" / name).read_text())["jobs"]
        release = jobs["release"]
        steps = {step["name"]: step for step in release["steps"]}
        metadata = steps["Classify release version"]
        spec = importlib.util.spec_from_file_location("publication", root / ".github/scripts/release.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        policy = json.loads((root / ".github/release.json").read_text())
        self.assertEqual(release["outputs"]["is_prerelease"], "${{ steps.metadata.outputs.is_prerelease }}")
        self.assertEqual(
            steps["Create GitHub Release"]["env"]["IS_PRERELEASE"],
            "${{ steps.metadata.outputs.is_prerelease }}",
        )
        promotion = jobs["promote-latest"]
        expected_guard = "needs.release.outputs.is_prerelease == 'false'"
        if name == "docker-release.yml":
            expected_guard = "needs.prepare.outputs.publish == 'true' && " + expected_guard + " && needs.release.outputs.has_latest_image == 'true'"
        self.assertEqual(promotion["if"], expected_guard)
        latest_steps = {step["name"]: step for step in promotion["steps"]}
        self.assertEqual(
            latest_steps["Mark GitHub Release as latest"]["if"],
            "steps.latest-state.outputs.promote_latest == 'true'",
        )
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            output, state = temp / "output", temp / "state.json"
            plan_path = temp / "plan.json"
            stub = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
path = Path(os.environ["RELEASE_TEST_STATE"])
state = json.loads(path.read_text())
args = sys.argv[1:]
state["calls"].append(args)
if args[:2] == ["release", "create"]:
    state["prerelease"] = "--prerelease" in args
elif args[:2] == ["release", "edit"]:
    state["latest"] = args[2]
path.write_text(json.dumps(state))
'''
            for command in ("gh", "docker"):
                executable = temp / command
                executable.write_text(stub.replace("/usr/bin/env python3", sys.executable))
                executable.chmod(0o755)
            python = temp / "python3"
            python.write_text(f"#!{sys.executable}\n" + '''
import json, os, sys
from pathlib import Path
if sys.argv[-1] == "create":
    path = Path(os.environ["RELEASE_TEST_STATE"])
    state = json.loads(path.read_text())
    state["prerelease"] = json.loads(Path(os.environ["RELEASE_PLAN_OUTPUT"]).read_text())["publication"]["is_prerelease"]
    state["calls"].append(["create", "--latest=false"])
    path.write_text(json.dumps(state))
else:
    if os.environ["IS_PRERELEASE"] != "false":
        raise SystemExit(1)
    with Path(os.environ["RELEASE_TEST_LOOKUPS"]).open("a") as stream:
        stream.write("lookup\\n")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as stream:
        stream.write("promote_latest=" + os.environ["RELEASE_TEST_PROMOTE"] + "\\n")
''')
            python.chmod(0o755)
            lookups = temp / "lookups"
            for version, tag, prerelease in [
                ("1.20.0", "1.20.0", False),
                ("1.20.0-rc.1", "1.20.0-rc.1", True),
                ("1.20.0+build-x", "1.20.0+build-x", False),
                ("1.20.0-rc.1+build-x", "1.20.0-rc.1+build-x", True),
                ("1.2.3-r1", "1.2.3-r1", True),
                # upstream-revision keeps VERSION separate from its public -rN tag.
                ("1.2.3", "1.2.3-r1", False),
                ("1.2.3-rc.1", "1.2.3-rc.1-r1", True),
                ("1.2.3+build-x", "release-1.2.3-r1", False),
                ("1.2.3.4", "1.2.3.4", False),
            ]:
                for previous_latest in [None, "legacy-stable"]:
                    for promote in [False, True]:
                        with self.subTest(version=version, tag=tag, latest=previous_latest, promote=promote):
                            output.unlink(missing_ok=True)
                            lookups.unlink(missing_ok=True)
                            state.write_text(json.dumps({"calls": [], "latest": previous_latest}))
                            policy["version"]["scheme"] = "chrome" if version == "1.2.3.4" else "semver"
                            plan_path.write_text(json.dumps({"publication": module.publication(policy, version)}))
                            env = {
                                **os.environ, "PATH": str(temp) + os.pathsep + os.environ["PATH"],
                                "VERSION": version, "TAG": tag, "GITHUB_OUTPUT": str(output),
                                "RELEASE_PLAN_OUTPUT": str(plan_path),
                                "RELEASE_TEST_STATE": str(state), "RELEASE_TEST_LOOKUPS": str(lookups),
                                "RELEASE_TEST_PROMOTE": str(promote).lower(),
                            }
                            def run_step(step):
                                result = subprocess.run(
                                    ["bash", "-e", "-o", "pipefail"], input=step["run"],
                                    cwd=root, env=env, text=True, capture_output=True,
                                )
                                self.assertEqual(result.returncode, 0, result.stderr)
                            run_step(metadata)
                            env["IS_PRERELEASE"] = dict(
                                line.split("=", 1) for line in output.read_text().splitlines()
                            )["is_prerelease"]
                            self.assertEqual(env["IS_PRERELEASE"], str(prerelease).lower())
                            run_step(steps["Create GitHub Release"])
                            if env["IS_PRERELEASE"] == "false":
                                run_step(latest_steps["Check newest completed release"])
                                if promote:
                                    if "Publish latest image" in latest_steps:
                                        env["IMAGE_REPOSITORY"] = "owner/image"
                                        run_step(latest_steps["Publish latest image"])
                                    run_step(latest_steps["Mark GitHub Release as latest"])
                            actual = json.loads(state.read_text())
                            self.assertEqual(actual["prerelease"], prerelease)
                            self.assertIn("--latest=false", actual["calls"][0])
                            self.assertEqual(lookups.exists(), not prerelease)
                            self.assertEqual(actual["latest"], tag if not prerelease and promote else previous_latest)
                            self.assertEqual(
                                any(call[:3] == ["buildx", "imagetools", "create"] for call in actual["calls"]),
                                name == "docker-release.yml" and not prerelease and promote,
                            )

    def test_all_publication_jobs_checkout_numbered_commit(self):
        cases = [
            ("release.yml", ("use_python=true", "release_type=standard")),
            (
                "release.yml",
                ("use_python=false", "use_rust=true", "release_type=standard"),
            ),
            ("release.yml", ("use_tauri=true", "release_type=standard")),
            (
                "docker-release.yml",
                (
                    "use_tauri=true",
                    "use_docker=true",
                    "release_type=docker",
                ),
            ),
            (
                "docker-release.yml",
                ("use_docker=true", "release_type=docker"),
            ),
            (
                "docker-release.yml",
                ("use_rust=true", "use_docker=true", "release_type=docker"),
            ),
            (
                "docker-release.yml",
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker",
                    "use_aws_ecr=true",
                ),
            ),
            (
                "chrome-extension-release.yml",
                (
                    "use_chrome_extension=true",
                    "release_type=chrome-extension",
                ),
            ),
            (
                "tauri-build.yml",
                (
                    "use_tauri=true",
                    "release_type=tauri",
                    "homebrew_tap_repository=owner/homebrew-app",
                ),
            ),
            (
                "docker-release.yml",
                (
                    "use_python=false",
                    "use_docker=true",
                    "release_type=docker-project",
                ),
            ),
        ]
        for name, answers in cases:
            with self.subTest(name=name, answers=answers):
                root = self.render(*answers)
                source = root / ".github/workflows" / name
                workflow = yaml.safe_load(source.read_text())
                self.assertEqual(
                    workflow["concurrency"],
                    {
                        "group": "release-main",
                        "cancel-in-progress": False,
                        "queue": "max",
                    },
                )
                jobs = workflow["jobs"]
                self.assertEqual(jobs["prepare"]["permissions"]["contents"], "write")
                for job_name, job in jobs.items():
                    if job_name == "prepare":
                        continue
                    for step in job["steps"]:
                        if step.get("uses", "").startswith("actions/checkout@"):
                            ref = step["with"]["ref"]
                            if name == "tauri-build.yml" or job_name == "cleanup-candidate":
                                self.assertEqual(ref, "${{ github.sha }}")
                            else:
                                self.assertIn("outputs.release_sha", ref)
                                self.assertEqual(job["env"]["RELEASE_SHA"], ref)
                if "use_tauri=true" in answers and name != "tauri-build.yml":
                    commands = "\n".join(
                        step.get("run", "") for step in jobs["release"]["steps"]
                    )
                    self.assertIn("libwebkit2gtk-4.1-dev", commands)
                    self.assertIn("rustup show", commands)
                policy = json.loads((root / ".github/release.json").read_text())
                self.assertEqual(set(policy), {"version", "publication"})
                self.assertTrue((root / "docs/release.md").is_file())
                self.assertFalse((root / ".github/merge-preparation.json").exists())
                self.assertFalse(
                    (root / ".github/workflows/merge-preparation.yml").exists()
                )
                self.assertEqual((root / ".codex/project.md").stat().st_size, 0)
                result = subprocess.run(
                    ["actionlint", "-shellcheck=", str(source)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_actionlint_enforces_queue_contract(self):
        workflow = """on: push
concurrency:
  group: release-main
  queue: {queue}
  cancel-in-progress: {cancel}
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - run: echo smoke
"""
        for queue, cancel, valid in (
            ("max", "false", True),
            ("single", "false", True),
            ("invalid", "false", False),
            ("max", "true", False),
        ):
            with self.subTest(queue=queue, cancel=cancel):
                result = subprocess.run(
                    ["actionlint", "-shellcheck=", "-"],
                    input=workflow.format(queue=queue, cancel=cancel),
                    capture_output=True,
                    text=True,
                )
                diagnostics = result.stdout + result.stderr
                self.assertEqual(result.returncode == 0, valid, diagnostics)
                if not valid:
                    self.assertIn("queue", diagnostics)

    def test_ecr_authentication_and_numbering_are_skipped_without_publication(self):
        for python in ["true", "false"]:
            with self.subTest(python=python):
                name, option = "docker-release.yml", "release_type=docker"
                root = self.render(f"use_python={python}", "use_docker=true", "use_aws_ecr=true", option)
                workflow = yaml.safe_load((root / ".github/workflows" / name).read_text())
                prepare = workflow["jobs"]["prepare"]
                steps = prepare["steps"]
                intent = next(step for step in steps if step.get("id") == "intent")
                auth = next(step for step in steps if "configure-aws-credentials@" in step.get("uses", ""))
                number = next(step for step in steps if step.get("id") == "prepare")
                self.assertLess(steps.index(intent), steps.index(auth))
                self.assertLess(steps.index(auth), steps.index(number))
                self.assertEqual(intent["run"], "python3 -I .github/scripts/release.py intent")
                self.assertNotIn("AWS_ROLE_ARN", str(intent))
                self.assertNotIn("if", intent)
                self.assertEqual(auth["if"], "${{ steps.intent.outputs.publish == 'true' }}")
                self.assertEqual(number["if"], auth["if"])
                self.assertEqual(prepare["outputs"]["publish"], "${{ steps.prepare.outputs.publish || 'false' }}")
                for job in workflow["jobs"].values():
                    if job is not prepare and "prepare" in job.get("needs", []):
                        if "if" in job:
                            self.assertIn("needs.prepare.outputs.publish == 'true'", job["if"])
                        else:
                            self.assertIn("release", job["needs"])

    def test_pr_ci_uses_local_quality_commands_and_read_only_permissions(self):
        for answers, name, expected in [
            (("use_python=true",), "pr-quality-checks.yml", "uv run task check"),
            (
                ("use_python=false", "use_chrome_extension=true"),
                "chrome-extension-quality-checks.yml",
                "npm run check",
            ),
            (("use_tauri=true",), "tauri-quality-checks.yml", "npm run check"),
            (
                ("use_python=false", "use_rust=true"),
                "rust-quality-checks.yml",
                "cargo test --locked --all-targets --all-features",
            ),
        ]:
            with self.subTest(name=name):
                root = self.render(*answers)
                workflow = yaml.safe_load(
                    (root / ".github/workflows" / name).read_text()
                )
                self.assertEqual(workflow["permissions"], {"contents": "read"})
                steps = next(iter(workflow["jobs"].values()))["steps"]
                self.assertTrue(any(expected in step.get("run", "") for step in steps))
                self.assertFalse(any(step.get("continue-on-error") for step in steps))

    def test_chrome_uses_original_event_identity_and_validates_dist(self):
        root = self.render(
            "use_chrome_extension=true",
            "release_type=chrome-extension",
            "project_version=1.2.3",
        )
        workflow = yaml.safe_load(
            (root / ".github/workflows/chrome-extension-release.yml").read_text()
        )
        job = workflow["jobs"]["release"]
        self.assertEqual(job["env"]["PACKAGE_ROOT"], ".")
        metadata = next(
            step["run"]
            for step in job["steps"]
            if step["name"] == "Prepare distribution metadata"
        )
        runner = root / "runner-temp"
        runner.mkdir()
        event = root / "event.json"
        output = root / "outputs"
        env = {
            **os.environ,
            "VERSION": "1.2.3",
            "NOTES_TEMPLATE": next(step["env"]["NOTES_TEMPLATE"] for step in job["steps"]
                                   if step.get("name") == "Prepare distribution metadata"),
            "RUNNER_TEMP": str(runner),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_REPOSITORY": "new-owner/new-name",
            "GITHUB_EVENT_PATH": str(event),
        }
        event.write_text(
            json.dumps({"repository": {"full_name": "old-owner/original-name"}})
        )
        result = subprocess.run(
            ["bash", "-e"],
            input=metadata,
            cwd=root,
            env=env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("zip_name=original-name-1.2.3.zip", output.read_text())
        self.assertEqual((runner / "release-notes.md").read_text(), "Chrome Extension distribution package for 1.2.3.")
        for invalid in [
            {},
            {"repository": {"full_name": "invalid"}},
            {"repository": {"full_name": None}},
            *[
                {"repository": {"full_name": value}}
                for value in [
                    "",
                    "owner/",
                    "owner/project/extra",
                    "owner/project\n",
                    "owner/project#label",
                    "owner/project\\path",
                ]
            ],
        ]:
            event.write_text(json.dumps(invalid))
            output.unlink(missing_ok=True)
            result = subprocess.run(
                ["bash", "-e"],
                input=metadata,
                cwd=root,
                env=env,
                text=True,
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output.exists())
        build = next(
            step
            for step in job["steps"]
            if step["name"] == "Build and validate distribution"
        )
        self.assertEqual(build["working-directory"], "${{ env.PACKAGE_ROOT }}")
        script = (
            build["run"]
            .split("node --input-type=module <<'NODE'\n", 1)[1]
            .split("\nNODE", 1)[0]
        )
        (root / "dist").mkdir()
        manifest = root / "dist/manifest.json"
        for version, success in [("1.2.3", True), ("1.2.4", False), (None, False)]:
            manifest.write_text(json.dumps({"version": version}))
            result = subprocess.run(
                ["node", "--input-type=module"],
                input=script,
                cwd=root,
                env=env,
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode == 0, success, result.stderr)


if __name__ == "__main__":
    unittest.main()
