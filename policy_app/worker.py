"""Inspect GitHub's merge object with the existing checker in an offline container."""

import os
import re
import runpy
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from policy_app.github import Retry

CHECKER = ".github/scripts/check-template-policy.py"
CANONICAL = "https://github.com/mizucopo/repo-template.git"
GIT_ENV = {
    "PATH": os.defpath, "HOME": "/tmp", "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
}
SHA = re.compile(r"[0-9a-f]{40}")


def git(repository, *args, env=None, timeout=90):
    try:
        return subprocess.run(
            ["git", "-C", str(repository), *args], env=env,
            capture_output=True, check=True, timeout=timeout,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise Retry("could not read the Git objects needed for this check") from None


def offline_check(repository, canonical, base, head, merge):
    if not all(SHA.fullmatch(value) for value in (base, head, merge)):
        raise Retry("invalid candidate commit IDs")
    if git(repository, "rev-parse", "HEAD").decode().strip() != base:
        raise Retry("fetched base does not match the current base")
    obj = git(repository, "cat-file", "commit", merge).split(b"\n\n", 1)[0]
    parents = [line[7:].decode() for line in obj.splitlines() if line.startswith(b"parent ")]
    if parents != [base, head]:
        raise Retry("test merge commit parents do not match the current PR")
    entry = git(repository, "ls-tree", base, "--", CHECKER).split()
    if len(entry) != 4 or entry[:2] not in ([b"100644", b"blob"], [b"100755", b"blob"]):
        raise Retry("trusted base does not contain a regular policy checker")
    with tempfile.TemporaryDirectory() as temporary:
        script = Path(temporary) / "checker.py"
        script.write_bytes(git(repository, "cat-file", "blob", entry[2].decode()))
        return run_checker(script, repository, canonical, merge)


def run_checker(script, repository, canonical, merge):
    # Import inside the offline worker. The controller uses only the standard library.
    from yaml import YAMLError

    try:
        check = runpy.run_path(str(script))["check"]
        check(repository, repository, canonical, merge)
    except (OSError, subprocess.SubprocessError):
        raise Retry("policy checker encountered an execution error") from None
    except (ValueError, TypeError, YAMLError) as error:
        # Older checkers wrap a nonzero Copier exit without distinguishing a
        # bad answer from a render failure. Leave that result open to retry.
        if str(error).startswith("canonical Copier render failed"):
            raise Retry("canonical Copier render did not finish successfully") from None
        return False
    return True


class DockerWorker:
    def __init__(self, image):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:@-]*", image):
            raise ValueError("invalid worker image")
        self.image = image

    def __call__(self, candidate):
        with tempfile.TemporaryDirectory(prefix="policy-app-") as root:
            repo = Path(root) / "repo"
            repo.mkdir()
            canonical = Path(root) / "canonical"
            git(repo, "init", "--bare", "--initial-branch=base", env=GIT_ENV)
            url = f"https://github.com/{candidate.target.repository}.git"
            git(repo, "fetch", "--depth=2", "--no-tags", url,
                f"refs/heads/{candidate.branch}:refs/heads/base",
                f"refs/pull/{candidate.number}/merge:refs/policy/merge", env=GIT_ENV)
            if git(repo, "rev-parse", "refs/policy/merge", env=GIT_ENV).decode().strip() != candidate.merge:
                raise Retry("PR merge ref moved during retrieval")
            git(root, "clone", "--single-branch", "--branch=main",
                CANONICAL, str(canonical), env=GIT_ENV)
            name = "repo-template-policy-" + uuid.uuid4().hex
            command = [
                "docker", "run", "--name", name, "--rm", "--pull=never", "--network=none",
                "--read-only", "--user=65532:65532", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", "--memory=768m", "--cpus=2",
                "--pids-limit=96", "--tmpfs=/tmp:rw,nosuid,nodev,size=512m",
                "--mount", f"type=bind,src={repo},dst=/inputs/repo,readonly",
                "--mount", f"type=bind,src={canonical},dst=/inputs/canonical,readonly",
                self.image, candidate.base, candidate.head, candidate.merge,
            ]
            try:
                result = subprocess.run(command, capture_output=True, timeout=240)
            except subprocess.TimeoutExpired:
                try:
                    subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                raise Retry("offline worker timed out") from None
            except OSError:
                raise Retry("offline worker could not start") from None
            if result.returncode == 0 and result.stdout == b"success\n":
                return True
            if result.returncode == 1 and result.stdout == b"failure\n":
                return False
            raise Retry("offline worker could not verify the candidate")


if __name__ == "__main__":
    try:
        passed = offline_check(Path("/inputs/repo"), Path("/inputs/canonical"), *sys.argv[1:])
    except (Retry, OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from None
    print("success" if passed else "failure")
    raise SystemExit(0 if passed else 1)
