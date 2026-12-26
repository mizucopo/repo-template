"""Windows CI pins and the optional native hook, without network or emulation."""

import hashlib
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from template_tests import test_template
from template_tests.template_source import TEMPLATE


SCRIPT = Path(".github/scripts/install-native-ffmpeg.py")
BUILD = "n8.1.3-1018-g945159fc5b-gpl-8.1"
X64 = "x86_64-pc-windows-msvc"
ARM64 = "aarch64-pc-windows-msvc"
TRIM = ["libx264", "libx264rgb", "libx265", "aac", "alac"]
OVERLAP = ["libx264", "aac"]


class NativeFFmpegTest(unittest.TestCase):
    def test_only_native_projects_receive_the_idle_helper(self):
        helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(helper.doCleanups)
        for answers in ([], ["use_python=true"], ["use_rust=true"], ["use_tauri=true"],
                        ["use_rust=true", "use_tauri=true", "release_type=tauri"]):
            with self.subTest(answers=answers):
                result, project = helper.copy_template(*answers)
                self.assertEqual(result.returncode, 0, result.stdout)
                native = "use_rust=true" in answers or "use_tauri=true" in answers
                self.assertEqual((project / SCRIPT).is_file(), native)
                self.assertFalse((project / "scripts/native-pr-hook.sh").exists())
                for workflow in (project / ".github/workflows").glob("*.yml"):
                    self.assertNotIn(SCRIPT.name, workflow.read_text())

    def test_copier_adds_helper_without_changing_project_hooks_or_workflows(self):
        helper = test_template.TemplateTest(methodName="runTest")
        self.addCleanup(helper.doCleanups)
        template = helper.copy_template_repository()
        source = next((template / "template/.github").glob(f"*/{SCRIPT.name}"))
        current = source.read_bytes()
        source.unlink()
        helper.commit_repository(template, "Before Windows CI helper")
        project = helper.create_versioned_project(template, "use_tauri=true", "release_type=tauri")
        (project / "scripts").mkdir()
        for phase in ("pr", "release"):
            (project / f"scripts/native-{phase}-hook.sh").write_text(f"echo {phase}\n")
        helper.commit_repository(project, "Product hooks")
        source.write_bytes(current)
        helper.commit_repository(template, "Add Windows CI helper")
        result = helper.update_versioned_project(project)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual((project / SCRIPT).read_bytes(), current)
        unchanged = subprocess.check_output(
            ["git", "diff", "HEAD", "--", "scripts", ".github/workflows"], cwd=project,
        )
        self.assertEqual(unchanged, b"")
        self.assertFalse(list(project.rglob("*.rej")))


class WindowsInstallTest(unittest.TestCase):
    def setUp(self):
        source = next((TEMPLATE / ".github").glob(f"*/{SCRIPT.name}"))
        spec = importlib.util.spec_from_file_location("native_ffmpeg", source)
        self.helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.helper)
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.temp = root / "runner temp"
        self.temp.mkdir()
        self.paths = root / "github-path"
        self.paths.write_text("previous\n")
        self.enterContext(mock.patch.dict(os.environ, {
            "GITHUB_ACTIONS": "true", "RUNNER_OS": "Windows", "RUNNER_ARCH": "X64",
            "NATIVE_PR_TARGET": X64, "RUNNER_TEMP": str(self.temp),
            "SYSTEMROOT": str(root / "Windows"), "GITHUB_PATH": str(self.paths),
        }))
        self.run_tool = self.enterContext(mock.patch.object(subprocess, "run", side_effect=self.run_command))
        self.encoders = TRIM
        self.version = "n8.1.3-1018-g945159fc5b-20261130"
        self.download_error = False
        self.payload = b""

    def run_command(self, argv, *, check, **kwargs):
        self.assertTrue(check)
        tool = Path(argv[0])
        if tool.name == "curl.exe":
            Path(argv[argv.index("--output") + 1]).write_bytes(self.payload)
            if self.download_error:
                raise subprocess.CalledProcessError(22, argv)
            return subprocess.CompletedProcess(argv, 0)
        self.assertTrue(tool.is_file() and tool.is_relative_to(self.temp))
        if argv[1:] == ["-version"]:
            output = f"{tool.stem} version {self.version} Copyright\n"
        else:
            self.assertEqual(argv[1:], ["-hide_banner", "-encoders"])
            output = "".join(f" V....D {name} description alac\n" for name in self.encoders)
        return subprocess.CompletedProcess(argv, 0, stdout=output)

    def fixture(self, platform="win64", machine=0x8664, *, probe=True, probe_machine=None):
        header = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0"
        base = f"ffmpeg-n8.1.3-1018-g945159fc5b-{platform}-gpl-8.1/bin"
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr(f"{base}/ffmpeg.exe", header + machine.to_bytes(2, "little"))
            if probe:
                archive.writestr(f"{base}/ffprobe.exe", header + (probe_machine or machine).to_bytes(2, "little"))
            archive.writestr(f"{base}/ffplay.exe", b"not requested")
            archive.writestr("../outside", b"never extract")
        self.payload = stream.getvalue()
        target = os.environ["NATIVE_PR_TARGET"]
        pin = self.helper.PINS[target]
        self.helper.PINS[target] = pin._replace(sha256=hashlib.sha256(self.payload).hexdigest())

    def install(self, encoders=OVERLAP):
        return self.helper.main(["--build", BUILD, "--encoders", *encoders])

    def assert_unpublished(self):
        self.assertEqual(self.paths.read_text(), "previous\n")
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_pins_and_product_encoder_sets(self):
        for target, arch, platform, machine, digest, required in (
            (X64, "X64", "win64", 0x8664,
             "69f58130894c67902d03a475cc3faec8ed621118f803b32a954d430035762264", OVERLAP),
            (ARM64, "ARM64", "winarm64", 0xAA64,
             "2c33782b84f6f6693a6a850a0905cfe570cc49016514c72c4c20b71ae52bfdd8", TRIM),
        ):
            with self.subTest(target=target):
                os.environ.update(NATIVE_PR_TARGET=target, RUNNER_ARCH=arch)
                self.assertEqual(self.helper.PINS[target].sha256, digest)
                self.fixture(platform, machine)
                self.encoders = required
                self.run_tool.reset_mock()
                directory = self.install(required)
                self.assertEqual(directory.parent, self.temp)
                self.assertEqual({p.name for p in directory.iterdir()}, {"ffmpeg.exe", "ffprobe.exe"})
                self.assertFalse((self.temp / "outside").exists())
                self.assertEqual(self.paths.read_text().splitlines()[-1], str(directory))
                calls = [call.args[0] for call in self.run_tool.call_args_list]
                self.assertEqual(calls[0][-1], "https://github.com/FFmpeg-Builds/FFmpeg-Builds/"
                                 "releases/download/autobuild-2026-11-30-12-45/"
                                 f"ffmpeg-n8.1.3-1018-g945159fc5b-{platform}-gpl-8.1.zip")
                self.assertCountEqual([Path(cmd[0]).name for cmd in calls if cmd[-1] == "-version"],
                                      ["ffmpeg.exe", "ffprobe.exe"])
        self.assertEqual(len(list(self.temp.iterdir())), 2)
        self.assertEqual(self.paths.read_text().splitlines()[0], "previous")

    def test_invalid_inputs_do_not_download(self):
        for key, value in (("NATIVE_PR_TARGET", "i686-pc-windows-msvc"), ("RUNNER_ARCH", "ARM64"),
                           ("RUNNER_OS", "Linux"), ("GITHUB_ACTIONS", "false"), ("RUNNER_TEMP", "")):
            with self.subTest(key=key), mock.patch.dict(os.environ, {key: value}):
                with self.assertRaises(ValueError):
                    self.install()
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
            self.helper.main(["--build", "https://example.com/latest.zip"])
        with self.assertRaises(ValueError):
            self.install(["libx264.*"])
        self.run_tool.assert_not_called()
        self.assert_unpublished()

    def test_download_or_digest_failure_never_extracts(self):
        with mock.patch.object(self.helper, "ZipFile") as unzip:
            self.download_error = True
            with self.assertRaises(subprocess.CalledProcessError):
                self.install()
            self.download_error = False
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.install()
            unzip.assert_not_called()
        self.assert_unpublished()

    def test_missing_tool_or_wrong_machine_never_starts_either_executable(self):
        for kwargs in ({"probe": False}, {"machine": 0xAA64}, {"probe_machine": 0xAA64}):
            with self.subTest(kwargs=kwargs):
                self.fixture(**kwargs)
                self.run_tool.reset_mock()
                with self.assertRaises((KeyError, ValueError)):
                    self.install()
                self.run_tool.assert_called_once()
                self.assert_unpublished()

    def test_failure_to_start_ffprobe_cleans_up_even_without_encoder_requirements(self):
        self.fixture()

        def fail_probe(argv, **kwargs):
            if Path(argv[0]).name == "ffprobe.exe":
                raise subprocess.CalledProcessError(1, argv)
            return self.run_command(argv, **kwargs)

        self.run_tool.side_effect = fail_probe
        with self.assertRaises(subprocess.CalledProcessError):
            self.helper.main(["--build", BUILD])
        self.assert_unpublished()

    def test_version_and_exact_encoder_names_are_required_before_publishing(self):
        self.fixture()
        self.encoders = ["libx264rgb", "aac"]
        with self.assertRaisesRegex(ValueError, "libx264"):
            self.install()
        self.assert_unpublished()
        self.encoders = TRIM[:-1]
        with self.assertRaisesRegex(ValueError, "alac"):
            self.install(TRIM)
        self.assert_unpublished()
        self.version = "unexpected"
        with self.assertRaisesRegex(ValueError, "version"):
            self.install()
        self.assert_unpublished()
