"""Create isolated Copier fixtures from the current working tree."""

from pathlib import Path
import shutil

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = REPO_ROOT / "template"


def copy_template_source(destination: Path) -> None:
    destination.mkdir()
    shutil.copyfile(REPO_ROOT / "copier.yml", destination / "copier.yml")
    shutil.copyfile(REPO_ROOT / "tauri.jinja", destination / "tauri.jinja")
    shutil.copyfile(REPO_ROOT / "compose.jinja", destination / "compose.jinja")
    for directory in ("template", "includes"):
        shutil.copytree(
            REPO_ROOT / directory,
            destination / directory,
            ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"),
        )
