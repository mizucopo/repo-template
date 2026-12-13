"""Regression tests for opt-in Tauri updater packaging and publication."""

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


class TauriUpdaterTemplateTest(unittest.TestCase):
    def render(self, *answers):
        fixture = test_template.TemplateTest()
        self.addCleanup(fixture.doCleanups)
        result, project = fixture.copy_template(
            "use_tauri=true", "release_type=tauri", *answers,
        )
        return result, project

    def test_updater_is_opt_in(self):
        result, project = self.render("homebrew_tap_repository=owner/tap")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse((project / ".github/scripts/tauri-updater.py").exists())
        self.assertFalse((project / "docs/tauri-updater.md").exists())
        self.assertFalse((project / "src/lib/updater.ts").exists())
        self.assertFalse((project / "src/lib/update-preferences.ts").exists())
        self.assertFalse((project / "src-tauri/src/update_policy.rs").exists())
        self.assertFalse((project / "src-tauri/src/update_commands.rs").exists())
        self.assertFalse((project / "tests/updater.test.ts").exists())
        workflow = (project / ".github/workflows/tauri-build.yml").read_text()
        self.assertNotIn("TAURI_SIGNING", workflow)
        self.assertIn("notify-homebrew:", workflow)
        self.assertIn("Upload distribution ZIP", workflow)

    def test_selected_targets_are_release_only(self):
        key = base64.b64encode(b"untrusted comment: minisign public key: test\nPUBLIC").decode()
        result, project = self.render(
            f"tauri_updater_targets=[{WINDOWS},{MACOS}]",
            f"tauri_updater_public_key={key}",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue((project / "tests/updater.test.ts").read_text().startswith(
            "// @vitest-environment jsdom\n"
        ))
        self.assertIn("jsdom", json.loads((project / "package.json").read_text())["devDependencies"])
        self.assertIn('dependency-name: "jsdom"', (project / ".github/dependabot.yml").read_text())
        release = yaml.safe_load((project / ".github/workflows/tauri-build.yml").read_text())
        jobs = release["jobs"]
        targets = jobs["build"]["strategy"]["matrix"]["include"]
        self.assertEqual({row["target"] for row in targets if row["updater"]}, {MACOS, WINDOWS})
        steps = jobs["build"]["steps"]
        signing_steps = [step for step in steps if "TAURI_SIGNING_PRIVATE_KEY" in step.get("env", {})]
        self.assertEqual(len(signing_steps), 2)
        for step in signing_steps:
            self.assertIn("matrix.updater", step["if"])
            self.assertIn("needs.preflight.outputs.is_prerelease == 'false'", step["if"])
        names = [step.get("name") for step in steps]
        self.assertLess(names.index("Create Windows distribution ZIP"),
                        names.index("Build signed Windows updater bundle"))
        self.assertLess(names.index("Build signed macOS updater bundle"),
                        names.index("Create macOS distribution ZIP"))
        quality = (project / ".github/workflows/tauri-quality-checks.yml").read_text()
        self.assertNotIn("TAURI_SIGNING", quality)
        self.assertNotIn("updater.py", quality)
        self.assertEqual(json.loads((project / "src-tauri/tauri.conf.json").read_text())["plugins"]["updater"],
                         {"pubkey": key, "endpoints": [], "requireSignedVersion": True})
        subprocess.run(["actionlint", str(project / ".github/workflows/tauri-build.yml")],
                       cwd=project, check=True)

    def test_guide_matches_distributed_formats_and_signed_targets(self):
        key = base64.b64encode(b"untrusted comment: minisign public key: test\nPUBLIC").decode()
        platforms = {
            WINDOWS: ("Windows x64", "windows-x64.zip"),
            WINDOWS_ARM: ("Windows ARM64", "windows-arm64.zip"),
            LINUX: ("Linux x86_64", "linux-x86_64.zip"),
            MACOS: ("macOS ARM64", "macos-arm64.zip"),
        }
        for distributed, updated, tap in (
            (list(platforms), [LINUX, MACOS], "owner/tap"),
            ([WINDOWS, LINUX, MACOS], [WINDOWS], "owner/tap"),
            ([WINDOWS], [WINDOWS], ""),
            ([LINUX], [LINUX], ""),
            ([MACOS], [MACOS], ""),
        ):
            with self.subTest(distributed=distributed, updated=updated, tap=tap):
                result, project = self.render(
                    "tauri_release_targets=" + json.dumps(distributed),
                    "tauri_updater_targets=" + json.dumps(updated),
                    f"tauri_updater_public_key={key}",
                    f"homebrew_tap_repository={tap}",
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                guide = (project / "docs/tauri-updater.md").read_text()
                self.assertNotIn("\n\n\n", guide)
                for target, (name, archive) in platforms.items():
                    self.assertEqual(name in guide, target in distributed, name)
                    self.assertEqual(target in guide, target in distributed, target)
                    zip_expected = target in distributed and not (target == LINUX and LINUX in updated)
                    self.assertEqual(archive in guide, zip_expected, archive)
                for token in ("NSIS", "windows-x86_64-setup.exe"):
                    self.assertEqual(token in guide, WINDOWS in updated, token)
                for token in ("AppImage", "linux-x86_64.AppImage"):
                    self.assertEqual(token in guide, LINUX in updated, token)
                for token in (".app.tar.gz", "## macOS ARM64 で有効にする", "Gatekeeper"):
                    self.assertEqual(token in guide, MACOS in updated, token)
                for token in ("Homebrew", "Cask", "homebrew-tap-notification.md"):
                    self.assertEqual(token in guide, bool(tap), token)
                self.assertEqual("auto_updates true" in guide, bool(tap) and MACOS in updated)
                if distributed == [LINUX]:
                    self.assertNotIn("ZIP", guide)

    def test_updater_repository_is_derived_and_cannot_change_silently(self):
        key = base64.b64encode(b"untrusted comment: minisign public key: test\nPUBLIC").decode()
        options = ("project_name=sample-app", f"tauri_updater_targets=[{WINDOWS}]",
                   f"tauri_updater_public_key={key}")
        result, project = self.render(*options, "tauri_updater_repository=mizucopo/sample-app")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("tauri_updater_repository", (project / ".copier-answers.yml").read_text())
        self.assertIn('REPOSITORY = "mizucopo/sample-app"',
                      (project / ".github/scripts/tauri-updater.py").read_text())
        mismatch, _ = self.render(*options, "tauri_updater_repository=other/sample-app")
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn("mizucopo/sample-app", mismatch.stdout)

    def test_updater_target_must_be_distributed(self):
        for target in (WINDOWS, LINUX):
            with self.subTest(target=target):
                result, _ = self.render(f"tauri_release_targets=[{MACOS}]", f"tauri_updater_targets=[{target}]")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Updater の対象は tauri_release_targets にも含めてください", result.stdout)

    def test_linux_appimage_is_selected_only_by_the_linux_updater(self):
        key = base64.b64encode(b"untrusted comment: minisign public key: test\nPUBLIC").decode()
        for targets, expected in (
            ([WINDOWS, MACOS], ["windows", "macOS"]),
            ([LINUX], ["linux"]),
            ([LINUX, MACOS], ["linux", "macOS"]),
            ([WINDOWS, MACOS, LINUX], ["linux", "windows", "macOS"]),
        ):
            with self.subTest(targets=targets):
                release_targets = [LINUX] if targets == [LINUX] else [LINUX, WINDOWS, MACOS]
                result, project = self.render(
                    "tauri_release_targets=" + json.dumps(release_targets),
                    "tauri_updater_targets=" + json.dumps(targets),
                    f"tauri_updater_public_key={key}",
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                capability = json.loads((project / "src-tauri/capabilities/updater.json").read_text())
                self.assertEqual(capability["platforms"], expected)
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
                self.assertEqual((project / "src-tauri/src/appimage.rs").exists(), LINUX in targets)
                self.assertEqual("src-tauri/src/appimage.rs" in guide, LINUX in targets)
                for path in ("src-tauri/Cargo.toml", "src-tauri/src/lib.rs"):
                    self.assertEqual('target_os = "linux"' in (project / path).read_text(), LINUX in targets)
                release, pr = [project / f".github/workflows/tauri-{name}.yml"
                               for name in ("build", "quality-checks")]
                subprocess.run(["actionlint", str(release), str(pr)], cwd=project, check=True)
                self.assertNotIn("TAURI_SIGNING", pr.read_text())
                for workflow in (release, pr):
                    text = workflow.read_text()
                    self.assertEqual("Create Linux distribution ZIP" in text, LINUX not in targets)
                    self.assertEqual("Smoke test Linux AppImage" in text, LINUX in targets)
                    self.assertEqual("--bundles appimage" in text, LINUX in targets)
                if LINUX not in targets:
                    continue
                jobs = yaml.safe_load(release.read_text())["jobs"]
                steps = {step["name"]: step for step in jobs["build"]["steps"]}
                self.assertIn("is_prerelease == 'false'", steps["Build signed Linux updater bundle"]["if"])
                self.assertIn("is_prerelease == 'true'", steps["Build Linux AppImage"]["if"])
                self.assertIn("is_prerelease == 'false'", steps["Upload updater signature"]["if"])
                self.assertIn("stage-unsigned-appimage", pr.read_text())
                if targets == [LINUX]:
                    self.assertNotIn("Upload distribution ZIP", steps)
                    spec = importlib.util.spec_from_file_location("release", project / ".github/scripts/release.py")
                    release_script = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(release_script)
                    event = project / "event.json"
                    event.write_text(json.dumps({"repository": {"full_name": REPO}}))
                    trailer = release_script.tauri_tag_trailers({"is_prerelease": False}, VERSION, "1", "a" * 40, event)
                    receipt = json.loads(trailer.split(": ", 1)[1])
                    self.assertIs(receipt["linux_appimage"], True)
                    self.assertEqual(receipt["platforms"], ["linux-x86_64"])
                else:
                    self.assertEqual(steps["Upload distribution ZIP"]["if"], "runner.os != 'Linux'")
                publish = [s["name"] for s in jobs["publish"]["steps"]]
                self.assertLess(publish.index("Verify signed updater artifacts"),
                                publish.index("Finalize verified Git tag"))

    def test_invalid_keys_are_rejected_as_public_input(self):
        keys = {
            "malformed": "invalid-public-key!",
            "secret": base64.b64encode(b"untrusted comment: minisign encrypted secret key").decode(),
            "SLH-DSA": base64.b64encode(
                b"untrusted comment: minisign2 public key 0000000000000000\n"
                + base64.b64encode(b"SL" + bytes(40)) + b"\n"
            ).decode(),
        }
        for kind, key in keys.items():
            with self.subTest(kind=kind):
                result, _ = self.render(
                    f"tauri_updater_targets=[{WINDOWS}]",
                    f"tauri_updater_public_key={key}",
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Tauri が生成した Base64 形式の公開鍵", result.stdout)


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
        result, cls.project = fixture.copy_template(
            "use_tauri=true", "release_type=tauri",
            f"project_version={VERSION}", f"tauri_updater_targets=[{LINUX},{WINDOWS},{MACOS}]",
            f"tauri_release_targets=[{LINUX},{WINDOWS},{MACOS}]",
            f"tauri_updater_public_key={key}",
        )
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
        self.windows = self.updater.packages["windows-x86_64"]
        self.mac = self.updater.packages["darwin-aarch64"]
        (self.build / self.linux).write_bytes(b"\x7fELF signed Linux AppImage")
        self.sign(self.linux, VERSION)
        (self.build / self.windows).write_text("signed Windows installer")
        self.sign(self.windows, VERSION)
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
        (self.build / self.windows).write_bytes(b"changed after signing")
        with self.assertRaises(subprocess.CalledProcessError):
            self.updater.verify_local(self.build)
        self.assertEqual(self.uploaded, [])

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
        self.assertEqual(self.updater.zips, [f"project-{VERSION}-windows-x64.zip", self.updater.mac_zip])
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
        self.sign(self.windows, version)
        self.module.verify_signature(
            self.build / self.windows, self.build / (self.windows + ".sig"), release.key, version
        )
        self.assertIn("v1.2.3%2Bbuild.7/project-1.2.3%2Bbuild.7-", release.url(next(iter(release.packages.values()))))
