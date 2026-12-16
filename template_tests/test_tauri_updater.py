"""Regression tests for mandatory Tauri updater packaging and publication."""

import base64
from copy import deepcopy
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

import yaml

from template_tests import test_template


WINDOWS = "x86_64-pc-windows-msvc"
WINDOWS_ARM = "aarch64-pc-windows-msvc"
LINUX = "x86_64-unknown-linux-gnu"
MACOS = "aarch64-apple-darwin"
VERSION = "1.2.3"
REPO = "mizucopo/test-project"


def minisign(*args):
    return subprocess.run(["minisign", *args], check=True, capture_output=True, text=True).stdout


PUBLIC_KEY = test_template.TEST_PUBLIC_KEY


def render_project(fixture, *answers, key=None):
    project = Path(fixture.enterContext(tempfile.TemporaryDirectory())) / "test-project"
    if key is not None:
        config = project / "src-tauri/tauri.conf.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"plugins": {"updater": {
            "pubkey": key, "endpoints": [], "requireSignedVersion": True,
        }}}))
    result = fixture.copy_template_into(project, "use_tauri=true", "release_type=tauri", *answers, overwrite=True)
    return result, project


class TauriUpdaterTemplateTest(unittest.TestCase):
    def render(self, *answers, key=None):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        return render_project(fixture, *answers, key=key)

    def test_distribution_always_includes_updater_even_before_key_setup(self):
        result, project = self.render("homebrew_tap_repository=owner/tap")
        self.assertEqual(result.returncode, 0, result.stdout)
        config = json.loads((project / "src-tauri/tauri.conf.json").read_text())
        self.assertEqual(config["plugins"]["updater"],
                         {"pubkey": "", "endpoints": [], "requireSignedVersion": True})
        for path in (".github/scripts/tauri-updater.py", "docs/tauri-updater.md", "src/lib/updater.ts",
                     "src/lib/update-dialog.ts", "src/lib/update-dialog.css",
                     "src/lib/update-preferences.ts", "src-tauri/src/update_policy.rs",
                     "src-tauri/src/update_commands.rs", "src-tauri/src/macos_app_update.rs",
                     "src-tauri/src/macos_replace.jxa", "tests/updater.test.ts"):
            self.assertTrue((project / path).is_file(), path)
        workflow = (project / ".github/workflows/tauri-build.yml").read_text()
        self.assertIn("TAURI_SIGNING_PRIVATE_KEY", workflow)
        self.assertIn("notify-homebrew:", workflow)
        self.assertNotIn("Create Linux distribution ZIP", workflow)

    def test_unpublished_app_does_not_need_a_signing_key(self):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        result, project = fixture.copy_template("use_tauri=true", "release_type=none")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("updater", (project / "src-tauri/tauri.conf.json").read_text())
        for path in ("src/lib/updater.ts", "src/lib/update-dialog.ts", "src/lib/update-dialog.css"):
            self.assertFalse((project / path).exists(), path)
        self.assertFalse((project / "src-tauri/src/macos_replace.jxa").exists())

    def test_signed_targets_are_release_only(self):
        key = PUBLIC_KEY
        result, project = self.render(key=key)
        answers = (project / ".copier-answers.yml").read_text()
        self.assertNotIn(key, answers)
        self.assertNotIn("repo_template_tauri_updater_detected", answers)
        for option in ("tauri_updater_targets", "tauri_updater_public_key", "tauri_release_targets",
                       "tauri_release_commit", "tauri_distribution_licenses"):
            self.assertNotIn(option, answers)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue((project / "tests/updater.test.ts").read_text().startswith(
            "// @vitest-environment jsdom\n"
        ))
        self.assertIn("jsdom", json.loads((project / "package.json").read_text())["devDependencies"])
        self.assertIn('dependency-name: "jsdom"', (project / ".github/dependabot.yml").read_text())
        release = yaml.safe_load((project / ".github/workflows/tauri-build.yml").read_text())
        jobs = release["jobs"]
        targets = jobs["build"]["strategy"]["matrix"]["include"]
        self.assertEqual({row["target"] for row in targets if row["updater"]}, {MACOS, LINUX})
        steps = jobs["build"]["steps"]
        signing_steps = [step for step in steps if "TAURI_SIGNING_PRIVATE_KEY" in step.get("env", {})]
        self.assertEqual(len(signing_steps), 2)
        for step in signing_steps:
            self.assertIn("matrix.updater", step["if"])
            self.assertIn("needs.preflight.outputs.is_prerelease == 'false'", step["if"])
        names = [step.get("name") for step in steps]
        self.assertEqual({row["target"] for row in targets}, {MACOS, LINUX, WINDOWS, WINDOWS_ARM})
        self.assertNotIn("Build signed Windows updater bundle", names)
        self.assertIn("Build signed Linux updater bundle", names)
        self.assertLess(names.index("Build signed macOS updater bundle"),
                        names.index("Create macOS distribution ZIP"))
        quality = (project / ".github/workflows/tauri-quality-checks.yml").read_text()
        self.assertNotIn("TAURI_SIGNING", quality)
        self.assertIn("stage-unsigned-appimage", quality)
        self.assertEqual(json.loads((project / "src-tauri/tauri.conf.json").read_text())["plugins"]["updater"],
                         {"pubkey": key, "endpoints": [], "requireSignedVersion": True})
        subprocess.run(["actionlint", str(project / ".github/workflows/tauri-build.yml")],
                       cwd=project, check=True)

    def test_guide_matches_distributed_formats_and_signed_targets(self):
        key = PUBLIC_KEY
        platforms = {
            WINDOWS: ("Windows x64", "windows-x64.zip"),
            WINDOWS_ARM: ("Windows ARM64", "windows-arm64.zip"),
            LINUX: ("Linux x86_64", "linux-x86_64.zip"),
            MACOS: ("macOS ARM64", "macos-arm64.zip"),
        }
        for tap in ("owner/tap", ""):
            with self.subTest(tap=tap):
                result, project = self.render(f"homebrew_tap_repository={tap}", key=key)
                self.assertEqual(result.returncode, 0, result.stdout)
                guide = (project / "docs/tauri-updater.md").read_text()
                self.assertNotIn("\n\n\n", guide)
                for target, (name, archive) in platforms.items():
                    self.assertIn(name, guide)
                    self.assertIn(target, guide)
                    self.assertEqual(archive in guide, target != LINUX, archive)
                for token in ("NSIS", "windows-x86_64-setup.exe"):
                    self.assertNotIn(token, guide)
                for token in ("linux-x86_64.AppImage", ".app.tar.gz", "## macOS ARM64 の更新と起動確認", "Gatekeeper"):
                    self.assertIn(token, guide)
                for token in ("Homebrew", "Cask", "homebrew-tap-notification.md", "auto_updates true"):
                    self.assertEqual(token in guide, bool(tap), token)

    def test_updater_repository_is_derived_and_cannot_change_silently(self):
        key = PUBLIC_KEY
        options = ("project_name=sample-app",)
        result, project = self.render(*options, "tauri_updater_repository=mizucopo/sample-app", key=key)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("tauri_updater_repository", (project / ".copier-answers.yml").read_text())
        self.assertIn('REPOSITORY = "mizucopo/sample-app"',
                      (project / ".github/scripts/tauri-updater.py").read_text())
        mismatch, _ = self.render(*options, "tauri_updater_repository=other/sample-app", key=key)
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn("mizucopo/sample-app", mismatch.stdout)

    def test_linux_appimage_and_macos_update_gate(self):
        result, project = self.render(key=PUBLIC_KEY)
        self.assertEqual(result.returncode, 0, result.stdout)
        capability = json.loads((project / "src-tauri/capabilities/updater.json").read_text())
        self.assertEqual(capability["platforms"], ["linux", "macOS"])
        # No platform should expose a direct installer or restart around the Rust gate.
        self.assertEqual(capability["permissions"], ["updater:allow-check"])
        self.assertFalse((project / "src-tauri/capabilities/updater-install.json").exists())
        guide = (project / "docs/tauri-updater.md").read_text()
        for path in ("src/lib/update-preferences.ts", "src-tauri/src/update_policy.rs",
                     "src-tauri/src/update_commands.rs"):
            self.assertTrue((project / path).is_file())
            self.assertIn(path, guide)
        for token in ("begin_work()", "begin_update()", "skipped-update-version",
                      "tauri-updater.skipped-version", "isBusy"):
            self.assertIn(token, guide)
        self.assertTrue((project / "src-tauri/src/appimage.rs").exists())
        self.assertIn("src-tauri/src/appimage.rs", guide)
        for path in ("src-tauri/Cargo.toml", "src-tauri/src/lib.rs"):
            self.assertIn('target_os = "linux"', (project / path).read_text())
        release, pr = [project / f".github/workflows/tauri-{name}.yml"
                       for name in ("build", "quality-checks")]
        subprocess.run(["actionlint", str(release), str(pr)], cwd=project, check=True)
        self.assertNotIn("TAURI_SIGNING", pr.read_text())
        for workflow in (release, pr):
            text = workflow.read_text()
            self.assertNotIn("Create Linux distribution ZIP", text)
            self.assertIn("Smoke test Linux AppImage", text)
            self.assertIn("--bundles appimage", text)
        jobs = yaml.safe_load(release.read_text())["jobs"]
        steps = {step["name"]: step for step in jobs["build"]["steps"]}
        self.assertIn("is_prerelease == 'false'", steps["Build signed Linux updater bundle"]["if"])
        self.assertIn("is_prerelease == 'true'", steps["Build Linux AppImage"]["if"])
        self.assertIn("is_prerelease == 'false'", steps["Upload updater signature"]["if"])
        self.assertIn("stage-unsigned-appimage", pr.read_text())
        self.assertEqual(steps["Upload distribution ZIP"]["if"], "runner.os != 'Linux'")
        publish = [s["name"] for s in jobs["publish"]["steps"]]
        self.assertLess(publish.index("Verify signed updater artifacts"),
                        publish.index("Finalize verified Git tag"))

    def test_updater_configuration_is_checked_before_distribution(self):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = project / "src-tauri/tauri.conf.json"
        config.parent.mkdir()
        for contents in ({}, {"plugins": {}}, {"plugins": {"updater": None}}):
            config.write_text(json.dumps(contents))
            result = fixture.copy_template_into(project, "use_tauri=true", "release_type=tauri", overwrite=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("plugins.updater.pubkey", result.stdout)
        valid = {"pubkey": PUBLIC_KEY, "endpoints": [], "requireSignedVersion": True}
        for overrides, files, expected in (
            ({"endpoints": None}, {}, "endpoints"),
            ({"requireSignedVersion": None}, {}, "requireSignedVersion"),
            ({"endpoints": ["https://example.invalid/"]}, {}, "endpoints"),
            ({"requireSignedVersion": False}, {}, "requireSignedVersion"),
            ({}, {"./Resources/licenses/OFL.txt": "../OFL.txt"}, "bundle.resources"),
        ):
            with self.subTest(expected=expected):
                config.write_text(json.dumps({
                    "plugins": {"updater": {k: v for k, v in {**valid, **overrides}.items() if v is not None}},
                    "bundle": {"macOS": {"files": files}},
                }))
                result = fixture.copy_template_into(project, "use_tauri=true", "release_type=tauri", overwrite=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stdout)

    def test_invalid_keys_are_rejected_as_public_input(self):
        keys = {
            "empty": "",
            "malformed": "invalid-public-key!",
            "truncated": base64.b64encode(b"untrusted comment: minisign public key: fixture\n").decode(),
            "wrong_packet": base64.b64encode(
                b"untrusted comment: minisign public key: fixture\n" + base64.b64encode(b"SL" + bytes(40))
            ).decode(),
            "secret": base64.b64encode(b"untrusted comment: minisign encrypted secret key").decode(),
            "SLH-DSA": base64.b64encode(
                b"untrusted comment: minisign2 public key 0000000000000000\n"
                + base64.b64encode(b"SL" + bytes(40)) + b"\n"
            ).decode(),
        }
        for kind, key in keys.items():
            with self.subTest(kind=kind):
                result, _ = self.render(key=key)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("plugins.updater.pubkey", result.stdout)


@unittest.skipUnless(shutil.which("minisign"), "Minisign is required for signed Tauri fixtures")
class TauriUpdaterPublicationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = test_template.TemplateTest()
        cls.addClassCleanup(fixture.doCleanups)
        keys = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        public, cls.secret = keys / "public", keys / "secret"
        version = minisign("-v").split()[1]
        # Minisign 2 defaults to SLH-DSA. Older versions only support Ed25519.
        algorithm_flag = ("-E",) if int(version.split(".", 1)[0]) >= 2 else ()
        minisign("-G", *algorithm_flag, "-W", "-p", str(public), "-s", str(cls.secret))
        key = base64.b64encode(public.read_bytes()).decode()
        result, cls.project = render_project(fixture, f"project_version={VERSION}", key=key)
        if result.returncode:
            raise RuntimeError(result.stdout)
        spec = importlib.util.spec_from_file_location("tauri_updater", cls.project / ".github/scripts/tauri-updater.py")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def setUp(self):
        self.plan = {"generated_version": VERSION, "publication": {"release_tag": VERSION, "is_prerelease": False}}
        with patch.object(self.module, "public_key", return_value=base64.b64decode(
            json.loads((self.project / "src-tauri/tauri.conf.json").read_text())["plugins"]["updater"]["pubkey"]
        )):
            self.updater = self.module.ReleaseUpdater(self.plan, "project-" + VERSION)
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.build = scratch / "build"
        self.work = scratch / "work"
        self.build.mkdir()
        self.work.mkdir()
        self.linux = self.updater.packages["linux-x86_64"]
        self.mac = self.updater.packages["darwin-aarch64"]
        (self.build / self.linux).write_bytes(b"\x7fELF signed Linux AppImage")
        self.sign(self.linux, VERSION)
        self.write_mac_build(b"macOS test app")
        self.release = {"id": 11, "tag_name": VERSION, "draft": True, "prerelease": False, "assets": []}
        self.uploaded = []
        self.contents = {}
        self.enterContext(patch.object(self.updater, "upload", side_effect=self.upload))
        self.enterContext(patch.object(self.updater, "download", side_effect=self.download))
        self.enterContext(patch.object(self.updater, "read_release", return_value=self.release))

    def write_mac_build(self, payload):
        name = "Example.app/Contents/MacOS/app"
        with tarfile.open(self.build / self.mac, "w:gz") as package:
            entry = tarfile.TarInfo(name)
            entry.mode = 0o755
            entry.size = len(payload)
            package.addfile(entry, BytesIO(payload))
        with ZipFile(self.build / self.updater.mac_zip, "w") as package:
            entry = ZipInfo(name)
            entry.external_attr = 0o100755 << 16
            package.writestr(entry, payload)
            package.writestr("Example.app/Contents/MacOS/._app", b"\x00\x05\x16\x07AppleDouble")
        self.sign(self.mac, VERSION)

    def sign(self, name, version):
        sig = self.build / (name + ".minisig")
        minisign("-S", "-s", str(self.secret), "-m", str(self.build / name), "-x", str(sig),
                 "-t", f"timestamp:123\tfile:{name}\tversion:{version}")
        sig.with_suffix(".sig").write_bytes(base64.b64encode(sig.read_bytes()))

    def upload(self, release_id, path, *, replace=False):
        self.assertEqual(release_id, self.release["id"])
        previous = self.updater.uploaded_asset(self.release, path.name)
        self.assertEqual(replace, previous is not None)
        if previous:
            self.release["assets"].remove(previous)
        payload = path.read_bytes()
        self.release["assets"].append(
            {"id": len(self.contents) + 100, "name": path.name, "state": "uploaded",
             "size": len(payload), "browser_download_url": self.updater.url(path.name)}
        )
        self.contents[path.name] = payload
        self.uploaded.append(path.name)

    def download(self, release, name, directory):
        if not self.updater.uploaded_asset(release, name):
            raise ValueError("Missing uploaded asset")
        path = directory / name
        path.write_bytes(self.contents[name])
        return path

    def test_appimage_staging_keeps_one_executable_and_its_signature(self):
        bundle = self.work / LINUX / "release/bundle/appimage"
        bundle.mkdir(parents=True)
        for suffix in ("", ".sig"):
            shutil.copyfile(self.build / (self.linux + suffix), bundle / ("Example.AppImage" + suffix))
        metadata = json.dumps({"target_directory": str(self.work)})
        with patch.dict(os.environ, RUST_TARGET=LINUX), patch.object(subprocess, "check_output", return_value=metadata):
            staged = self.module.stage_assets("project-" + VERSION, self.work)
            self.assertEqual(staged.name, self.linux)
            self.assertTrue(os.access(staged, os.X_OK))
            for suffix in ("", ".sig"):
                self.assertEqual((self.work / (self.linux + suffix)).read_bytes(),
                                 (self.build / (self.linux + suffix)).read_bytes())
            (bundle / "Example.AppImage.sig").unlink()
            with self.assertRaisesRegex(ValueError, "Missing updater file"):
                self.module.stage_assets("incomplete", self.work)
            preview = self.module.stage_assets("preview", self.work, unsigned_appimage=True)
            self.assertEqual(preview.name, "preview-linux-x86_64.AppImage")
            self.assertFalse(Path(str(preview) + ".sig").exists())
            (bundle / "another.AppImage").touch()
            with self.assertRaisesRegex(ValueError, "Expected one"):
                self.module.stage_assets("ambiguous", self.work)

    def test_local_signatures_and_mac_bundle_are_checked_before_tagging(self):
        manifest = self.updater.verify_local(self.build)
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(set(manifest["platforms"]), {"linux-x86_64", "darwin-aarch64"})
        (self.build / self.linux).write_bytes(b"changed after signing")
        with self.assertRaises(subprocess.CalledProcessError):
            self.updater.verify_local(self.build)
        self.assertEqual(self.uploaded, [])

    def test_build_config_rejects_missing_or_invalid_public_key_packets(self):
        config = json.loads((self.project / "src-tauri/tauri.conf.json").read_text())
        config["version"] = VERSION
        with patch.object(self.module, "load", return_value=config):
            self.assertEqual(self.module.public_key(VERSION), self.updater.key)
            for packet in (b"", b"SL" + bytes(40), b"Ed" + bytes(39)):
                with self.subTest(packet=packet):
                    raw = b"untrusted comment: minisign public key: test\n" + base64.b64encode(packet)
                    config["plugins"]["updater"]["pubkey"] = base64.b64encode(raw).decode() if packet else ""
                    with self.assertRaises(ValueError):
                        self.module.public_key(VERSION)

    def test_stable_plan_can_finish_a_draft_with_an_outdated_prerelease_flag(self):
        self.release["prerelease"] = True
        self.updater.update_draft(self.release, self.build, self.work)
        self.upload(self.release["id"], self.build / self.updater.mac_zip)
        self.updater.verify_uploaded(self.release, self.work, create_manifest=True)
        self.assertIn("latest.json", self.contents)
        for invalid in (None, 0, "true"):
            with self.assertRaisesRegex(ValueError, "publication state"):
                self.updater.validate_release({**self.release, "prerelease": invalid}, draft=True)
        with self.assertRaisesRegex(ValueError, "publication state"):
            self.updater.validate_release({**self.release, "draft": False}, draft=False)

    def test_verified_draft_resumes_without_replacing_complete_assets(self):
        names = list(self.updater.packages.values())
        for name in names[0], names[0] + ".sig", names[1]:
            self.upload(self.release["id"], self.build / name)
        before = deepcopy(self.release["assets"][:2])
        (self.build / names[0]).unlink()
        self.uploaded.clear()
        self.updater.update_draft(self.release, self.build, self.work)
        self.assertEqual(self.release["assets"][:2], before)
        self.assertEqual(self.uploaded, [leaf for name in names[1:] for leaf in (name, name + ".sig")])
        self.upload(self.release["id"], self.build / self.updater.mac_zip)
        self.updater.verify_uploaded(self.release, self.work, create_manifest=True)
        self.assertEqual(self.uploaded[-1], "latest.json")
        self.assertCountEqual(self.updater.zips, [
            f"project-{VERSION}-windows-x64.zip", f"project-{VERSION}-windows-arm64.zip", self.updater.mac_zip,
        ])
        self.assertEqual(self.linux, f"project-{VERSION}-linux-x86_64.AppImage")
        manifest = json.loads(self.contents["latest.json"])
        self.assertEqual(manifest["platforms"]["linux-x86_64"], {
            "url": f"https://github.com/{REPO}/releases/download/{VERSION}/{self.linux}",
            "signature": self.contents[self.linux + ".sig"].decode(),
        })
        self.uploaded.clear()
        self.updater.update_draft(self.release, self.build, self.work)
        self.assertEqual(self.uploaded, [])

    def test_bad_signature_wrong_version_and_missing_target_never_upload(self):
        name = self.linux
        artifact = self.build / name
        artifact.write_bytes(b"changed after signing")
        with self.assertRaises(subprocess.CalledProcessError):
            self.updater.update_draft(self.release, self.build, self.work)
        self.sign(name, "1.2.2")
        with self.assertRaisesRegex(ValueError, "signature version differs"):
            self.updater.update_draft(self.release, self.build, self.work)
        artifact.unlink()
        with self.assertRaises(FileNotFoundError):
            self.updater.update_draft(self.release, self.build, self.work)
        self.assertEqual(self.uploaded, [])

    def test_remote_url_and_manifest_are_verified_before_promotion(self):
        self.updater.update_draft(self.release, self.build, self.work)
        self.upload(self.release["id"], self.build / self.updater.mac_zip)
        self.updater.verify_uploaded(self.release, self.work, create_manifest=True)
        asset = self.release["assets"][0]
        correct_url = asset["browser_download_url"]
        asset["browser_download_url"] = "https://example.invalid/another-file"
        with self.assertRaisesRegex(ValueError, "Unexpected distribution URL"):
            self.updater.verify_uploaded(self.release, self.work)
        asset["browser_download_url"] = correct_url
        manifest = json.loads(self.contents["latest.json"])
        manifest["version"] = "9.9.9"
        self.contents["latest.json"] = json.dumps(manifest).encode()
        with self.assertRaisesRegex(ValueError, "differs from verified updater assets"):
            self.updater.verify_uploaded(self.release, self.work)

    def test_draft_temporary_urls_are_verified_without_putting_them_in_the_manifest(self):
        self.updater.update_draft(self.release, self.build, self.work)
        self.upload(self.release["id"], self.build / self.updater.mac_zip)
        draft_ref = "untagged-0123456789abcdef0123"
        origin = f"https://github.com/{REPO}/releases"
        self.release["html_url"] = f"{origin}/tag/{draft_ref}"
        for asset in self.release["assets"]:
            asset["browser_download_url"] = f"{origin}/download/{draft_ref}/{asset['name']}"
        self.updater.verify_uploaded(self.release, self.work, create_manifest=True)
        manifest = json.loads(self.contents["latest.json"])
        self.assertEqual(manifest["platforms"]["darwin-aarch64"]["url"], self.updater.url(self.mac))
        self.release["assets"][-1]["browser_download_url"] = f"{origin}/download/{draft_ref}/latest.json"
        self.updater.verify_uploaded(self.release, self.work)
        self.uploaded.clear()
        self.updater.update_draft(self.release, self.build, self.work)
        self.assertEqual(self.uploaded, [])

        asset = self.release["assets"][0]
        with self.assertRaisesRegex(ValueError, "Unexpected distribution URL"):
            self.updater.uploaded_asset({**self.release, "draft": False}, asset["name"])
        for wrong_url in (
            asset["browser_download_url"].replace(draft_ref, "untagged-deadbeef"),
            asset["browser_download_url"].replace("https://github.com/", "https://example.invalid/"),
            asset["browser_download_url"] + "?another=path",
        ):
            with self.subTest(url=wrong_url), patch.dict(asset, browser_download_url=wrong_url):
                with self.assertRaisesRegex(ValueError, "Unexpected distribution URL"):
                    self.updater.uploaded_asset(self.release, asset["name"])
        with patch.dict(self.release, html_url=draft_ref):
            with self.assertRaisesRegex(ValueError, "Unexpected distribution URL"):
                self.updater.uploaded_asset(self.release, asset["name"])

    def test_draft_prerelease_and_older_release_cannot_be_made_latest(self):
        latest = {"id": 12, "tag_name": "v1.3.0+build.7", "draft": False, "prerelease": False}
        with patch.object(self.module, "gh_api") as api:
            for state in self.release, {**self.release, "draft": False, "prerelease": True}:
                with self.assertRaisesRegex(ValueError, "publication state"):
                    self.updater.promote(state, latest)
            stable = {**self.release, "draft": False}
            self.assertFalse(self.updater.promote(stable, latest))
            self.assertTrue(self.updater.promote(stable, stable))
            api.assert_not_called()
            api.return_value = stable
            self.assertTrue(self.updater.promote(stable, None))
            self.assertIn("make_latest=true", api.call_args.args)


    def test_unsigned_mac_zip_is_matched_to_the_same_signed_bundle_after_rebuild(self):
        self.updater.update_draft(self.release, self.build, self.work)
        self.write_mac_build(b"rebuilt macOS app")
        self.uploaded.clear()
        self.updater.update_draft(self.release, self.build, self.work)
        self.assertEqual(self.uploaded, [self.mac, self.mac + ".sig"])
        self.upload(self.release["id"], self.build / self.updater.mac_zip)
        self.updater.verify_uploaded(self.release, self.work, create_manifest=True)

        self.write_mac_build(b"another app build")
        self.contents[self.updater.mac_zip] = (self.build / self.updater.mac_zip).read_bytes()
        with self.assertRaisesRegex(ValueError, "different application bundles"):
            self.updater.verify_uploaded(self.release, self.work)

    def test_stable_build_metadata_uses_exact_version_and_encoded_url(self):
        version = VERSION + "+build.7"
        self.assertEqual(self.module.stable_version(version), (1, 2, 3))
        plan = {**self.plan, "generated_version": version, "publication": {
            "release_tag": "v" + version, "is_prerelease": False
        }}
        prefix = "project-" + version
        with patch.object(self.module, "public_key", return_value=self.updater.key):
            release = self.module.ReleaseUpdater(plan, prefix)
        self.sign(self.linux, version)
        self.module.verify_signature(
            self.build / self.linux, self.build / (self.linux + ".sig"), release.key, version
        )
        self.assertIn("v1.2.3%2Bbuild.7/project-1.2.3%2Bbuild.7-", release.url(next(iter(release.packages.values()))))
