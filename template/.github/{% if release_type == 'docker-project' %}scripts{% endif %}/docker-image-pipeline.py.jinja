#!/usr/bin/env python3
"""Shared Docker Hub release protocol for project declarations and hooks."""

import importlib.util
import json
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
from functools import cache
from pathlib import Path
from urllib import parse

HOOK = Path(".github/scripts/docker-image-project.sh")
TAG_PATTERN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}\Z")
NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]*\Z")
REPOSITORY_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.-]*/[a-z0-9][a-z0-9_.-]*\Z")


class PipelineError(Exception):
    """A state cannot be confirmed or a release contract is violated."""


def command(
    *args: str, capture: bool = False, env: dict[str, str] | None = None
) -> str:
    # Call sites select the runner tool and pass project data as separate arguments.
    result = subprocess.run(  # nosec B603
        args,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        env=env,
    )
    if result.returncode != 0:
        raise PipelineError(f"Command failed ({result.returncode}): {args[0]}")
    return result.stdout if capture else ""


def required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise PipelineError(f"{name} is required")
    return value


def project_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key not in {
            "GH_TOKEN", "GITHUB_TOKEN", "DOCKERHUB_TOKEN", "DOCKER_TOKEN",
            "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
        }
    }


def output(name: str, value: str) -> None:
    if "\n" in value or "\r" in value:
        raise PipelineError(f"Invalid output value for {name}")
    with Path(required_env("GITHUB_OUTPUT")).open("a") as stream:
        stream.write(f"{name}={value}\n")


def repository() -> str:
    value = required_env("IMAGE_REPOSITORY")
    if not REPOSITORY_PATTERN.fullmatch(value):
        raise PipelineError(
            "IMAGE_REPOSITORY must be a Docker Hub namespace/repository"
        )
    return value


def validate_tag(tag: object, label: str) -> str:
    if not isinstance(tag, str) or not TAG_PATTERN.fullmatch(tag) or tag == "latest":
        raise PipelineError(f"{label} is not an immutable Docker tag")
    return tag


def resolve_plan() -> dict:
    plan = declared_plan()
    return validate_plan(plan)


@cache
def release_controller():
    module_path = Path(__file__).with_name("release.py")
    spec = importlib.util.spec_from_file_location("numbering", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def declared_plan() -> dict:
    """Resolve the PR declaration from the committed tree."""
    module = release_controller()
    git = module.Git()
    return publication_plan(module.publication_at(git, git.text("rev-parse", "HEAD")))


def publication_plan(publication):
    repositories = {image["repository"] for image in publication["images"]}
    if repositories != {repository()}:
        raise PipelineError("Image destination differs from the fixed declaration")
    return {
        "release_tag": publication["release_tag"],
        "images": [
            {"name": image["name"], "tag": image["tag"]}
            for image in publication["images"]
        ],
        "latest_image": publication["latest_image"],
        "release_paths": publication["release_paths"],
    }


def validate_plan(plan: dict) -> dict:
    plan = json.loads(json.dumps(plan))
    repo = repository()
    if not isinstance(plan, dict) or set(plan) != {
        "release_tag",
        "images",
        "latest_image",
        "release_paths",
    }:
        raise PipelineError("Project plan must contain exactly the documented fields")
    release_tag = plan["release_tag"]
    if (
        not isinstance(release_tag, str)
        or not release_tag
        or release_tag.startswith("-")
        or release_tag == "latest"
    ):
        raise PipelineError("release_tag is not an immutable Git tag")
    command("git", "check-ref-format", f"refs/tags/{release_tag}")
    images = plan["images"]
    if not isinstance(images, list) or not 1 <= len(images) <= 16:
        raise PipelineError("images must contain 1 to 16 ordered entries")
    names: set[str] = set()
    tags: set[str] = set()
    for image in images:
        if not isinstance(image, dict) or set(image) != {"name", "tag"}:
            raise PipelineError("Each image must contain name and tag")
        name = image["name"]
        tag = validate_tag(image["tag"], "image tag")
        marker_ref = f"refs/heads/automation/docker-images/{tag}"
        # Validate the ref with the runner's Git, without shell expansion.
        marker_check = subprocess.run(  # nosec B603, B607
            ["git", "check-ref-format", marker_ref],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if marker_check.returncode != 0:
            raise PipelineError(
                f"Image tag cannot be used as an ownership marker: {tag}"
            )
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
            raise PipelineError("Image name must be lowercase letters, digits, _ or -")
        if name in names or tag in tags:
            raise PipelineError("Image names and tags must be unique")
        names.add(name)
        tags.add(tag)
    latest = plan["latest_image"]
    if latest is not None and (not isinstance(latest, str) or latest not in names):
        raise PipelineError("latest_image must name a listed image or be null")
    paths = plan["release_paths"]
    if not isinstance(paths, list) or not paths:
        raise PipelineError("release_paths must be a nonempty array")
    for path in paths:
        if (
            not isinstance(path, str)
            or not path
            or "\n" in path
            or "\r" in path
            or path.startswith("/")
            or "\\" in path
            or ".." in Path(path).parts
        ):
            raise PipelineError(
                "release_paths must contain repository-relative Git paths"
            )
    plan["image_repository"] = repo
    return plan


def hook(action: str, plan: dict, *args: str, capture: bool = False) -> str:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "docker-release-plan.json"
        path.write_text(json.dumps(plan) + "\n")
        env = {**project_env(), "DOCKER_RELEASE_PLAN": str(path)}
        return command("bash", str(HOOK), action, *args, capture=capture, env=env)


def github_read(path):
    required_env("GH_TOKEN")
    controller = release_controller()
    try:
        return controller.GitHubAPI().read_json(path, missing=True)
    except controller.PreparationError as exc:
        raise PipelineError(str(exc)) from None


def github_release(tag: str) -> dict | None:
    release = github_read(f"/releases/tags/{parse.quote(tag, safe='')}")
    if release is not None and (
        release.get("tag_name") != tag
        or type(release.get("id")) is not int
        or release["id"] <= 0
        or type(release.get("draft")) is not bool
    ):
        raise PipelineError(f"Unexpected existing GitHub Release state for {tag}")
    return release


def docker_login() -> None:
    # Use the runner's Docker CLI and supply the token only on stdin.
    result = subprocess.run(  # nosec B603, B607
        [
            "docker",
            "login",
            "--username",
            required_env("DOCKERHUB_USERNAME"),
            "--password-stdin",
        ],
        input=required_env("DOCKERHUB_TOKEN"),
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise PipelineError("Could not log in to Docker Hub")


def stage_images(plan, numbering, publication, spec=None):
    staged = [
        {
            **image,
            "tag": numbering.staged_image_tag(
                required_env("GITHUB_RUN_ID"), required_env("GITHUB_RUN_ATTEMPT"), index
            ),
        }
        for index, image in enumerate(publication["images"])
    ]
    stage_plan = {
        **plan, "images": [{"name": image["name"], "tag": image["tag"]} for image in staged],
        "latest_image": None,
    }
    digests = {}
    for image in staged:
        name = image["name"]
        ref = f"{plan['image_repository']}:{image['tag']}"
        if spec is None:
            hook("publish", stage_plan, name, ref)
        else:
            command("docker", "tag", f"repo-template-{name}:pr", ref, env=project_env())
            command("docker", "push", ref, env=project_env())
        digests[name] = numbering.verify_published_image(image)
    return digests


def release(plan, numbering, recorded, spec=None):
    if required_env("GITHUB_REF") != "refs/heads/main":
        raise PipelineError("Docker project releases must run from main")
    git, gh = numbering.Git(), numbering.GitHub()
    commit = required_env("RELEASE_SHA")
    run_id = required_env("GITHUB_RUN_ID")
    record = numbering.record_at(git, commit)
    publication = recorded["publication"]
    tagged = numbering.finalized_tag(git, record)
    # A retry starts in a fresh runner and can still need to push a missing tag.
    docker_login()
    images = None if tagged else stage_images(plan, numbering, publication, spec)
    numbering.publish_verified_images(git, gh, commit, run_id, images)
    existing_release = github_release(plan["release_tag"])
    is_prerelease = publication["is_prerelease"]
    if existing_release is None:
        if spec is None:
            notes = hook("notes", plan, capture=True)
            if not notes.strip():
                raise PipelineError("Project release notes must not be empty")
        else:
            notes = spec.get("notes", {}).get("introduction", "")
        with tempfile.TemporaryDirectory() as directory:
            notes_file = Path(directory) / "release-notes.md"
            notes_file.write_text(notes)
            command(
                "python3",
                "-I",
                ".github/scripts/release.py",
                "create",
                env={
                    **os.environ,
                    "RELEASE_NOTES_PATH": str(notes_file),
                    "RELEASE_DRAFT": "true",
                },
            )
    else:
        output("release_id", str(existing_release["id"]))
    latest = plan["latest_image"]
    if latest is None or is_prerelease:
        output("promote_latest", "false")
    else:
        output("promote_latest", "true")


BUILD_SPEC = Path(".github/docker-project-build.json")
BUILD_ARG = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def build_path(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value):
        raise PipelineError("Invalid build path")
    path = Path(value)
    if (
        path.is_absolute()
        or any(part in (".", "..") or part.casefold() == ".git" for part in path.parts)
        or not path.resolve().is_relative_to(Path.cwd().resolve())
        or not path.is_file()
    ):
        raise PipelineError(f"Missing or unsafe build path: {value}")
    return value


def string_value(value):
    return (
        isinstance(value, str)
        and bool(value)
        and not any(ch in value for ch in "\0\r\n")
    )


def read_build_spec(plan):
    spec = json.loads(BUILD_SPEC.read_text())
    if not isinstance(spec, dict) or set(spec) - {"images", "notes", "shellcheck", "verify_script"}:
        raise PipelineError("Unexpected fields in the image build declaration")
    if "verify_script" in spec:
        script = build_path(spec["verify_script"])
        if not script.endswith(".sh") or script not in plan["release_paths"]:
            raise PipelineError("The validation script must be a shell script in release_paths")
    images = spec.get("images")
    names = [image["name"] for image in plan["images"]]
    if not isinstance(images, dict) or set(images) != set(names):
        raise PipelineError("Build declaration must match all published images")
    preceding = set()
    for name in names:
        entry = images[name]
        if not isinstance(entry, dict) or set(entry) - {
            "dockerfile", "context", "args", "check", "smoke", "dockerfile_contains", "platform"
        }:
            raise PipelineError(f"Invalid build fields for {name}")
        dockerfile = build_path(entry.get("dockerfile"))
        if dockerfile not in plan["release_paths"]:
            raise PipelineError(f"Missing {dockerfile} in release_paths")
        if entry.get("context", ".") != ".":
            raise PipelineError("Docker build context must be the repository root")
        if "platform" in entry and entry["platform"] not in ("linux/amd64", "linux/arm64"):
            raise PipelineError(f"Unsupported build platform for {name}")
        args = entry.get("args", {})
        if not isinstance(args, dict):
            raise PipelineError(f"Invalid build arguments for {name}")
        for arg, value in args.items():
            if not BUILD_ARG.fullmatch(arg) or not (
                string_value(value)
                or isinstance(value, dict) and (
                    value == {"version": True} and value["version"] is True
                    or set(value) == {"image"}
                    and isinstance(value["image"], str)
                    and value["image"] in preceding
                )
            ):
                raise PipelineError(f"Invalid build argument for {name}: {arg}")
        if type(entry.get("check", False)) is not bool:
            raise PipelineError(f"Invalid build check setting for {name}")
        smoke = entry.get("smoke", [])
        if not isinstance(smoke, list) or not all(
            isinstance(argv, list) and argv and all(string_value(arg) for arg in argv)
            for argv in smoke
        ):
            raise PipelineError(f"Invalid smoke command list for {name}")
        needles = entry.get("dockerfile_contains", [])
        if not isinstance(needles, list) or not all(string_value(s) for s in needles):
            raise PipelineError(f"Invalid Dockerfile assertions for {name}")
        preceding.add(name)
    notes = spec.get("notes", {})
    if not isinstance(notes, dict) or set(notes) - {"heading", "introduction", "labels"}:
        raise PipelineError("Invalid release notes declaration")
    if not all(string_value(notes[key]) for key in ("heading", "introduction") if key in notes):
        raise PipelineError("Invalid release notes text")
    labels = notes.get("labels", {})
    if not isinstance(labels, dict) or set(labels) - set(names) or not all(
        string_value(value) for value in labels.values()
    ):
        raise PipelineError("Invalid release image labels")
    if type(spec.get("shellcheck", False)) is not bool:
        raise PipelineError("Invalid ShellCheck setting")
    return spec


def docker_build(entry, version, refs, image_ref):
    args = []
    if "platform" in entry:
        args.extend(("--platform", entry["platform"]))
    for name, value in entry.get("args", {}).items():
        if isinstance(value, dict):
            value = refs[value["image"]] if "image" in value else version
        args.extend(("--build-arg", f"{name}={value}"))
    args.extend(("--file", entry["dockerfile"], "--", "."))
    env = project_env()
    build = ("docker", "buildx", "build")
    if entry.get("check", False):
        command(*build, "--check", *args, env=env)
    command(*build, "--load", "--tag", image_ref, *args, env=env)


def build_quality(plan, version, spec):
    if "verify_script" in spec:
        command("bash", "--", spec["verify_script"], version, env=project_env())
    if spec.get("shellcheck", False):
        scripts = sorted(
            str(path)
            for directory in ("scripts", "tests", ".github/scripts")
            for path in Path(directory).glob("*.sh")
        )
        if scripts:
            command("shellcheck", "--", *scripts, env=project_env())
    refs = {}
    for image in plan["images"]:
        name = image["name"]
        entry = spec["images"][name]
        if entry.get("dockerfile_contains"):
            content = Path(entry["dockerfile"]).read_text()
            if any(needle not in content for needle in entry["dockerfile_contains"]):
                raise PipelineError(f"Dockerfile requirements are missing for {name}")
        image_ref = f"repo-template-{name}:pr"
        docker_build(entry, version, refs, image_ref)
        for program, *args in entry.get("smoke", []):
            platform = (("--platform", entry["platform"]) if "platform" in entry else ())
            command("docker", "run", "--rm", *platform, "--entrypoint", program, "--",
                    image_ref, *args, env=project_env())
        if Path("tests/docker_smoke.sh").is_file():
            env = project_env()
            if "platform" in entry:
                env["DOCKER_DEFAULT_PLATFORM"] = entry["platform"]
            command("bash", "--", "tests/docker_smoke.sh", image_ref, env=env)
        refs[name] = image_ref


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in {"quality", "release"}:
        raise PipelineError("Usage: docker-image-pipeline.py {quality|release}")
    action = sys.argv[1]
    frozen = os.environ.get("RELEASE_PLAN_OUTPUT")
    if action == "release" and not frozen:
        raise PipelineError("Numbered publication data is missing")
    numbering = release_controller()
    git = numbering.Git()
    tree = git.text("rev-parse", "HEAD")
    if frozen:
        recorded = numbering.checkout_plan(git)
        if json.loads(Path(frozen).read_text()) != recorded:
            raise PipelineError("Publication data differs from the numbered commit")
        plan = validate_plan(publication_plan(recorded["publication"]))
    else:
        plan = resolve_plan()
    declared = str(BUILD_SPEC) in plan["release_paths"]
    if declared == (str(HOOK) in plan["release_paths"]):
        raise PipelineError("Expected exactly one Docker project build mode")
    selected, unused = (BUILD_SPEC, HOOK) if declared else (HOOK, BUILD_SPEC)
    if unused.exists() or selected.is_symlink() or selected.read_bytes() != git.blob(tree, str(selected)):
        raise PipelineError("Docker build inputs differ from the committed plan")
    spec = read_build_spec(plan) if declared else None
    if action == "release":
        release(plan, numbering, recorded, spec)
    elif spec is None:
        hook("quality", plan)
    else:
        version = recorded["generated_version"] if frozen else numbering.read_version(
            git, tree, numbering.policy_at(git, tree)
        )
        build_quality(plan, version, spec)


if __name__ == "__main__":
    try:
        main()
    except (PipelineError, release_controller().PreparationError, OSError, ValueError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
