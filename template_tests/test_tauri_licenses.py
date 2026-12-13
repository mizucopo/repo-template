"""Exercise the license checks on generated files, including native hook output."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from template_tests import test_template


class TauriLicenseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helper = test_template.TemplateTest()
        cls.addClassCleanup(helper.doCleanups)
        result, project = helper.copy_template("use_tauri=true", "release_type=tauri")
        if result.returncode:
            raise AssertionError(result.stdout)
        cls.script = project / ".github/scripts/tauri-licenses.py"

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "application with spaces"
        self.config = self.root / "src-tauri/tauri.conf.json"
        self.config.parent.mkdir(parents=True)
        self.stage = self.root / "ZIP input"

    def configure(self, **bundle):
        self.config.write_text(json.dumps({"bundle": bundle}), encoding="utf-8")

    def run_helper(self, action, path, *, error=None):
        result = subprocess.run(
            [sys.executable, "-I", str(self.script), action, str(path)],
            cwd=self.root, env={**os.environ, "RUNNER_TEMP": str(self.root)},
            capture_output=True, text=True, timeout=15,
        )
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)

    def test_zip_and_macos_use_the_same_destinations_and_generated_bytes(self):
        self.configure(
            resources={"../docs/font.txt": "licenses/OFL.txt", "../unrelated": "assets/info"},
            macOS={"files": {
                "Resources/licenses/BUILD-INFO.md": "../target/evidence/build.md",
                "Resources/icons/app.ico": "../unrelated",
            }},
        )
        docs = self.root / "docs"
        docs.mkdir()
        (docs / "font.txt").write_bytes(b"font\r\n")
        self.run_helper("stage", self.stage, error="build.md")
        # The project creates this ignored file only after the native hook runs.
        generated = self.root / "target/evidence/build.md"
        generated.parent.mkdir(parents=True)
        generated.write_bytes(b"build\n")
        self.run_helper("stage", self.stage)
        self.assertEqual({p.name: p.read_bytes() for p in self.stage.iterdir()},
                         {"OFL.txt": b"font\r\n", "BUILD-INFO.md": b"build\n"})
        self.run_helper("verify", self.stage)
        bundle = self.root / "Fixture.app/Contents/Resources/licenses"
        bundle.parent.mkdir(parents=True)
        self.stage.rename(bundle)
        self.run_helper("verify", bundle)
        (bundle / "OFL.txt").write_bytes(b"fake\r\n")
        self.run_helper("verify", bundle, error="OFL.txt")
        (bundle / "OFL.txt").write_bytes(b"font\r\n")
        (bundle / "BUILD-INFO.md").unlink()
        self.run_helper("verify", bundle, error="BUILD-INFO.md")

    def test_macos_zip_requires_the_generated_license_inside_the_app(self):
        helper = test_template.TemplateTest()
        self.addCleanup(helper.doCleanups)
        result, project = helper.copy_template("use_tauri=true", "release_type=tauri")
        self.assertEqual(result.returncode, 0, result.stdout)
        config = project / "src-tauri/tauri.conf.json"
        data = json.loads(config.read_text())
        data["bundle"]["macOS"] = {"files": {"Resources/licenses/LICENSE.txt": "../target/notice.txt"}}
        config.write_text(json.dumps(data))
        source = project / "target/notice.txt"
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b"generated")
        target = "aarch64-apple-darwin"
        bundle = project / f"src-tauri/target/{target}/release/bundle/macos"
        resource = Path("Example.app/Contents/Resources/licenses/LICENSE.txt")
        (bundle / resource).parent.mkdir(parents=True)
        failed, output = helper.run_tauri_artifact_preparation(project, target, "macos-arm64")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("LICENSE.txt", failed.stdout)
        self.assertEqual(output.read_text(), "")
        (bundle / resource).write_bytes(source.read_bytes())
        prepared, output = helper.run_tauri_artifact_preparation(project, target, "macos-arm64")
        self.assertEqual(prepared.returncode, 0, prepared.stdout)
        extracted = helper.unpack_tauri_app(project, helper.uploaded_tauri_artifact(output))
        self.assertEqual((extracted / resource).read_bytes(), source.read_bytes())

    def test_array_resources_and_existing_application_collision(self):
        self.configure(resources=["licenses/NOTICE.txt", "icons/*.ico"])
        source = self.config.parent / "licenses/NOTICE.txt"
        source.parent.mkdir()
        source.write_bytes(b"notice")
        self.stage.mkdir()
        application = self.stage / "notice.TXT"
        application.write_bytes(b"application")
        self.run_helper("stage", self.stage, error="collision")
        self.assertEqual(application.read_bytes(), b"application")
        application.unlink()
        self.run_helper("stage", self.stage)
        self.assertEqual((self.stage / "NOTICE.txt").read_bytes(), b"notice")
        self.assertFalse(os.access(self.stage / "NOTICE.txt", os.X_OK))

    def test_non_license_resources_need_no_files_or_appimage_extraction(self):
        self.configure(resources={"../icon.png": "assets/icon.png"})
        self.run_helper("stage", self.stage)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.run_helper("verify", self.root / "missing")
        self.run_helper("appimage", self.root / "missing.AppImage")

    def test_duplicate_destinations_and_repeated_json_keys_are_rejected(self):
        (self.root / "A.txt").write_bytes(b"notice")
        self.configure(resources={"../A.txt": "licenses/LICENSE.txt"},
                       macOS={"files": {"Resources/licenses/license.txt": "../A.txt"}})
        self.run_helper("stage", self.stage, error="Duplicate distribution filename")
        self.config.write_text(
            '{"bundle":{"resources":{"../A.txt":"licenses/A.txt","../A.txt":"licenses/B.txt"}}}'
        )
        self.run_helper("stage", self.stage, error="Duplicate Tauri configuration key")

    def test_unsafe_paths_and_links_are_not_distributed(self):
        notice = self.root / "notice.txt"
        notice.write_bytes(b"notice")
        for source in ("../../notice.txt", "../docs/../notice.txt", str(notice),
                       r"..\notice.txt", "C:/notice.txt", "../.env", "../*.txt"):
            with self.subTest(source=source):
                self.configure(resources={source: "licenses/notice.txt"})
                self.run_helper("stage", self.stage, error="Invalid license mapping")
        for name in ("../notice.txt", "nested/notice.txt", "notice.exe", ".env", "x;echo.txt"):
            with self.subTest(name=name):
                self.configure(resources={"../notice.txt": f"licenses/{name}"})
                self.run_helper("stage", self.stage, error="Invalid license mapping")
        outside = self.root.parent / "outside.txt"
        outside.write_bytes(b"private")
        (self.root / "link.txt").symlink_to(outside)
        self.configure(resources={"../link.txt": "licenses/notice.txt"})
        self.run_helper("stage", self.stage, error="unsafe license source")

        self.configure(resources={"../notice.txt": "licenses/notice.txt"})
        self.stage.symlink_to(self.root, target_is_directory=True)
        self.run_helper("verify", self.stage, error="symlink")
        self.run_helper("stage", self.stage, error="symlink")

    def test_appimage_extraction_checks_the_actual_bundled_file(self):
        self.configure(resources={"../notice.txt": "licenses/NOTICE.txt"})
        source = self.root / "notice.txt"
        source.write_bytes(b"notice")
        package = self.root / "Fixture App.AppImage"
        package.write_text(
            "#!/bin/sh\nset -eu\n"
            'test "$1" = --appimage-extract\ntest "$2" = "usr/lib/*/licenses/*"\n'
            "dir=squashfs-root/usr/lib/example/licenses\n"
            'mkdir -p "$dir"\nprintf notice > "$dir/NOTICE.txt"\n'
        )
        package.chmod(0o755)
        self.run_helper("appimage", package)
        source.write_bytes(b"new notice")
        self.run_helper("appimage", package, error="NOTICE.txt")
        package.write_text("#!/bin/sh\nexit 0\n")
        self.run_helper("appimage", package, error="license directory")
        package.write_text("#!/bin/sh\nexit 23\n")
        self.run_helper("appimage", package, error="23")
