"""Select the template PR's native macOS checks from the tested merge diff."""

import os
from pathlib import Path
import subprocess


# Only these audited paths can reduce the native coverage. Shared includes,
# generation settings, and any new or otherwise unknown paths keep both checks.
RUST_ONLY = {
    "{% if use_rust %}Cargo.toml{% endif %}.jinja",
    "_release_rust_builds.yml.jinja",
    "_rust_packaged_pr.yml.jinja",
    "_rust_quality_steps.yml.jinja",
    "_rust_verified_jobs.yml.jinja",
    "_rust_verified_steps.yml.jinja",
    ".github/workflows/{% if use_rust %}rust-quality-checks.yml{% endif %}.jinja",
}
TAURI_ONLY = {
    "_tauri_distribution.yml.jinja",
    "_tauri_linux_dependencies.yml.jinja",
    "_tauri_platforms.jinja",
    "_tauri_release_monitor.py.jinja",
    ".github/workflows/{% if use_tauri %}tauri-quality-checks.yml{% endif %}.jinja",
    ".github/workflows/{% if use_tauri and use_gh_actions_tauri_build %}tauri-build.yml{% endif %}.jinja",
    ".github/workflows/{% if use_tauri and use_gh_actions_tauri_build %}tauri-release-monitor.yml{% endif %}.jinja",
    "template_tests/tauri_distribution_smoke.py",
}


def select_scope(paths):
    rust = tauri = False
    for path in paths:
        if path in {"README.md", "CONTEXT.md"} or (
            path.startswith("docs/") and path.endswith(".md")
        ):
            continue
        if path in RUST_ONLY or path.startswith("{% if use_rust %}src{% endif %}/"):
            rust = True
        elif path in TAURI_ONLY or path.startswith("{% if use_tauri %}"):
            tauri = True
        else:
            return "both", "Shared or unclassified path changed."
    if rust and tauri:
        return "both", "Rust and Tauri paths changed."
    if rust:
        return "rust", "Only Rust inputs and/or documentation changed. Skipping Tauri on macOS."
    if tauri:
        return "tauri", "Only Tauri inputs and/or documentation changed. Skipping Rust on macOS."
    return "none", "Only documentation changed. Skipping macOS."


def merge_scope(base_sha, head_sha):
    try:
        # The PR workflow tests GitHub's merge commit. Verify both parents before
        # using its tree so a moving base/ref or a different checkout cannot skip CI.
        parents = subprocess.check_output(
            ["git", "rev-list", "--parents", "-n", "1", "HEAD"], text=True, timeout=20
        ).split()[1:]
        if not base_sha or not head_sha or parents != [base_sha, head_sha]:
            return "both", "Checkout does not match the PR event's merge parents."
        diff = subprocess.check_output(
            ["git", "diff", "--no-renames", "--name-only", "-z", base_sha, "HEAD", "--"],
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return "both", "Could not read the PR diff."
    if not diff:
        return "both", "PR diff is empty."
    return select_scope(os.fsdecode(diff).removesuffix("\0").split("\0"))


def main():
    scope, reason = merge_scope(os.environ.get("BASE_SHA"), os.environ.get("HEAD_SHA"))
    message = f"macOS checks: `{scope}`. {reason}\n"
    print(message, end="")
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        summary.write(message)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"scope={scope}\n")


if __name__ == "__main__":
    main()
