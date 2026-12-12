"""Run the template regression suite with per-worker and subprocess timings."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from inspect import getattr_static
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

TEST_DIRECTORY = Path(__file__).parent
PR_SHARDS = 4
PR_WORKERS = 2


def test_cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_cases(item)
        else:
            yield item


def fixture_group(test):
    """Keep shared setup and teardown in one process."""
    cls = type(test)
    module = sys.modules[cls.__module__]
    if hasattr(module, "setUpModule") or hasattr(module, "tearDownModule"):
        return module
    for hook in ("setUpClass", "tearDownClass"):
        if getattr_static(cls, hook) is not getattr_static(unittest.TestCase, hook):
            return cls
    return test.id()


def test_lanes(suite, count):
    groups = {}
    seen = set()
    for test in test_cases(suite):
        if test.id() in seen:
            raise ValueError(f"duplicate discovered test: {test.id()}")
        seen.add(test.id())
        groups.setdefault(fixture_group(test), []).append(test)

    lanes = [[] for _ in range(count)]
    for group in groups.values():
        min(lanes, key=len).extend(group)
    return [unittest.TestSuite(lane) for lane in lanes if lane]


def pr_shards(suite):
    lanes = test_lanes(suite, PR_SHARDS * PR_WORKERS)
    if len(lanes) != PR_SHARDS * PR_WORKERS:
        raise ValueError("the PR suite has an empty lane")
    return [lanes[index::PR_SHARDS] for index in range(PR_SHARDS)]


def command_type(argv):
    if not isinstance(argv, (list, tuple)) or not argv:
        return "Other commands"
    executable = Path(os.fsdecode(argv[0])).name
    args = list(argv[1:])
    if args[:2] == ["-m", "copier"]:
        executable, args = "copier", args[2:]
    if executable == "copier":
        return "Copier generation" if args[:1] == ["copy"] else "Copier update / recopy"
    if executable == "cargo" and args[:1] == ["build"]:
        return "Cargo build"
    if executable in {"npm", "npx"}:
        return "npm / npx"
    if executable in {"git", "bash", "cargo", "cargo-audit", "actionlint", "docker"}:
        return executable
    return "Other commands"


def run_group(suite, durations=3):
    commands = Counter()
    run = subprocess.run

    def timed_run(*args, **kwargs):
        started = time.monotonic()
        try:
            return run(*args, **kwargs)
        finally:
            argv = args[0] if args else kwargs.get("args")
            commands[command_type(argv)] += time.monotonic() - started

    log = StringIO()
    started = time.monotonic()
    with mock.patch.object(subprocess, "run", timed_run):
        result = unittest.TextTestRunner(stream=log, buffer=True, durations=durations).run(suite)
    return (
        time.monotonic() - started,
        result.testsRun,
        len(result.skipped),
        result.wasSuccessful(),
        commands,
        log.getvalue(),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--jobs", type=int, default=1)
    mode.add_argument("--pr-shard", type=int, choices=range(1, PR_SHARDS + 1))
    mode.add_argument("--list-pr-shards", action="store_true")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")

    started = time.monotonic()
    loader = unittest.TestLoader()
    suite = loader.discover(str(TEST_DIRECTORY), pattern="test_*.py")
    if loader.errors:
        parser.exit(1, "\n".join(loader.errors))
    try:
        if args.pr_shard or args.list_pr_shards:
            shards = pr_shards(suite)
            if args.list_pr_shards:
                for shard, lanes in enumerate(shards, 1):
                    for worker, lane in enumerate(lanes, 1):
                        for test in lane:
                            print(f"{shard}\t{worker}\t{test.id()}")
                return 0
            lanes = shards[args.pr_shard - 1]
        else:
            lanes = test_lanes(suite, args.jobs)
    except ValueError as error:
        parser.error(str(error))
    if not lanes:
        parser.error("no template tests discovered")

    workers = len(lanes)
    rows = []
    tests = skipped = failed = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        durations = 0 if args.pr_shard else 3
        pending = {
            pool.submit(run_group, lane, durations): f"Worker {index}"
            for index, lane in enumerate(lanes, 1)
        }
        for task in as_completed(pending):
            name = pending[task]
            elapsed, count, omissions, success, commands, log = task.result()
            print(f"\n--- {name} ---\n{log}", end="", flush=True)
            tests += count
            skipped += omissions
            failed += not success
            breakdown = ", ".join(f"{label} {seconds:.1f}s" for label, seconds in commands.most_common())
            status = "PASS" if success else "FAIL"
            rows.append((elapsed, f"| {name} | {count} | {omissions} | {status} | {elapsed:.1f}s | {breakdown} |"))

    total = time.monotonic() - started
    summary = [
        "## Template regression tests",
        "",
        f"{tests} tests, {skipped} skipped, {failed} failing groups in {total:.1f}s ({workers} workers).",
        "",
        "Subprocess timings cover direct test calls and include time waiting for those commands.",
        "",
        "| Worker | Tests | Skipped | Result | Time | Subprocess breakdown |",
        "| --- | ---: | ---: | --- | ---: | --- |",
        *(row for _, row in sorted(rows, reverse=True)),
    ]
    report = "\n".join(summary) + "\n"
    print(report, end="")
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary_path).open("a", encoding="utf-8") as stream:
            stream.write(report)
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
