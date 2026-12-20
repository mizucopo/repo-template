"""Verify the common Tauri ZIP channel, including promotion of verified artifacts."""

import importlib.util
import json
import subprocess
import unittest
from unittest.mock import Mock, call

import yaml

from template_tests import test_template


class TauriZipDownloadTest(unittest.TestCase):
    def render(self, *answers):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        result, project = fixture.copy_template("use_tauri=true", *answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        return project

    def test_published_apps_share_the_build_targets_and_download_mapping(self):
        platforms = {
            "x86_64-unknown-linux-gnu": "linux-x86_64",
            "x86_64-pc-windows-msvc": "windows-x64",
            "aarch64-pc-windows-msvc": "windows-arm64",
            "aarch64-apple-darwin": "macos-arm64",
        }
        for tap in ("owner/tap", ""):
            with self.subTest(tap=tap):
                project = self.render("project_name=sample-app", "release_type=tauri",
                                      f"homebrew_tap_repository={tap}")
                workflow = project / ".github/workflows/tauri-build.yml"
                jobs = yaml.safe_load(workflow.read_text())["jobs"]
                rows = jobs["build"]["strategy"]["matrix"]["include"]
                self.assertEqual({row["target"]: row["platform"] for row in rows}, platforms)
                self.assertEqual("notify-homebrew" in jobs, bool(tap))
                subprocess.run(["actionlint", str(workflow)], cwd=project, check=True)
                guide = (project / "docs/tauri-updater.md").read_text()
                commands = (project / "src-tauri/src/update_commands.rs").read_text()
                self.assertIn('"mizucopo/sample-app"', commands)
                self.assertIn("tauri-plugin-dialog", (project / "src-tauri/Cargo.toml").read_text())
                builder = (project / "src-tauri/src/lib.rs").read_text()
                self.assertEqual(builder.count(".plugin(tauri_plugin_dialog::init())"), 1)
                for target, platform in platforms.items():
                    self.assertIn(target, guide)
                    self.assertIn(f"sample-app-<version>-{platform}.zip", guide)
                    os, arch = platform.split("-")[0], target.split("-")[0]
                    self.assertIn(f'("{os}", "{arch}") => Ok("{platform}")', commands)
                for token in ("Homebrew", "Cask", "homebrew-tap-notification.md"):
                    self.assertEqual(token in guide, bool(tap))
                    self.assertNotIn(token, (project / "src/lib/update-dialog.ts").read_text())
                self.assertNotIn("updater", json.loads((project / "src-tauri/tauri.conf.json").read_text()).get("plugins", {}))
                for path in ("src-tauri/src/appimage.rs", "src-tauri/src/macos_app_update.rs",
                             "src-tauri/src/macos_replace.jxa", "src-tauri/capabilities/updater.json",
                             ".github/scripts/tauri-updater.py"):
                    self.assertFalse((project / path).exists(), path)
                for obsolete in ("TAURI_SIGNING", "updater-assets", "latest.json", ".app.tar.gz", "minisign"):
                    self.assertNotIn(obsolete, workflow.read_text())
                self.assertIn("jsdom", json.loads((project / "package.json").read_text())["devDependencies"])

    def test_zip_updates_restore_system_proxy_only_on_macos(self):
        import tomllib

        project = self.render("release_type=tauri")
        manifest = tomllib.loads((project / "src-tauri/Cargo.toml").read_text())
        common = manifest["dependencies"]["reqwest"]
        self.assertIs(common["default-features"], False)
        self.assertNotIn("system-proxy", common["features"])
        proxy_targets = set()
        for target, settings in manifest["target"].items():
            dependency = settings["dependencies"].get("reqwest")
            if dependency:
                self.assertEqual(dependency["version"], common["version"])
                self.assertIs(dependency["default-features"], False)
                if "system-proxy" in dependency["features"]:
                    proxy_targets.add(target)
        self.assertEqual(proxy_targets, {'cfg(target_os = "macos")'})

    def test_unpublished_app_does_not_check_for_downloads(self):
        project = self.render("release_type=none")
        for path in ("src/main.ts", "src/examples/tauri-gui.ts"):
            self.assertNotIn("startUpdater", (project / path).read_text())
        for path in ("src/lib/updater.ts", "src/lib/update-dialog.ts", "src-tauri/src/update_commands.rs",
                     "tests/updater.test.ts", "docs/tauri-updater.md"):
            self.assertFalse((project / path).exists(), path)
        self.assertNotIn("reqwest", (project / "src-tauri/Cargo.toml").read_text())
        self.assertNotIn("tauri-plugin-dialog", (project / "src-tauri/Cargo.toml").read_text())
        self.assertNotIn("tauri_plugin_dialog", (project / "src-tauri/src/lib.rs").read_text())

    def test_mismatched_legacy_repository_is_not_silently_redirected(self):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        project = self.render("release_type=tauri")
        result = fixture.copy_template_into(project, "use_tauri=true", "release_type=tauri",
                                            "tauri_updater_repository=other/app", overwrite=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("mizucopo/test-project", result.stdout)


class TauriZipPromotionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = test_template.TemplateTest()
        cls.addClassCleanup(fixture.doCleanups)
        result, project = fixture.copy_template("use_tauri=true", "release_type=tauri")
        if result.returncode:
            raise AssertionError(result.stdout)
        spec = importlib.util.spec_from_file_location("release", project / ".github/scripts/release.py")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def setUp(self):
        self.gh = Mock(repository="owner/app")
        self.files = {f"app-1.2.3-{platform}.zip": "a" * 64 for platform in self.module.TAURI_PLATFORMS}
        self.assets = [{"name": name, "digest": "sha256:" + digest, "state": "uploaded", "size": 123}
                       for name, digest in self.files.items()]
        self.release = {"id": 123, "tag_name": "1.2.3", "assets": self.assets,
                        "draft": False, "prerelease": False}

    def promote(self):
        return self.module.promote_tauri(self.gh, self.release, self.files)

    def test_verified_stable_release_is_promoted_and_read_back(self):
        self.gh.repo.side_effect = [None, {}, self.release]
        self.assertTrue(self.promote())
        self.assertEqual(self.gh.repo.call_args_list, [
            call("/releases/latest", missing=True),
            call("/releases/123", method="PATCH", payload={"make_latest": "true"}),
            call("/releases/latest"),
        ])

    def test_missing_extra_or_modified_assets_stop_before_promotion(self):
        for assets in (self.assets[:-1], [*self.assets, {"name": "latest.json"}],
                       [*self.assets[1:], self.assets[1]],
                       [{**item, "digest": None} for item in self.assets],
                       [{**item, "digest": "sha256:" + "b" * 64} for item in self.assets]):
            self.release["assets"] = assets
            with self.assertRaises(self.module.PreparationError):
                self.promote()
        self.gh.repo.assert_not_called()

    def test_latest_never_rolls_back_or_switches_an_equal_version(self):
        self.gh.repo.side_effect = [
            self.release, dict(self.release, tag_name="1.2.4", id=124), dict(self.release, id=99),
        ]
        self.assertTrue(self.promote())
        self.assertFalse(self.promote())
        with self.assertRaises(self.module.PreparationError):
            self.promote()
        self.assertEqual(self.gh.repo.call_args_list, [call("/releases/latest", missing=True)] * 3)

    def test_promotion_requires_published_stable_release_and_readback(self):
        for key in ("draft", "prerelease"):
            self.release[key] = True
            with self.assertRaises(self.module.PreparationError):
                self.promote()
            self.release[key] = False
        self.gh.repo.assert_not_called()
        self.gh.repo.side_effect = [None, {}, dict(self.release, id=321)]
        with self.assertRaises(self.module.PreparationError):
            self.promote()
