"""Run the template regression suite with per-file and subprocess timings."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from io import StringIO
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest import mock


def test_groups(suite, jobs):
    for module in suite:
        tests = [test for test_class in module for test in test_class]
        if not tests:
            continue
        name = tests[0].__class__.__module__
        if name == "test_template" and jobs > 1:
            # TemplateTest has independent method fixtures and no class/module setup.
            for number in range(jobs):
                shard = tests[number::jobs]
                if shard:
                    yield f"{name} [{number + 1}/{jobs}]", unittest.TestSuite(shard)
        else:
            yield name, module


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


def run_group(suite):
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
        result = unittest.TextTestRunner(stream=log, buffer=True, durations=3).run(suite)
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
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")

    started = time.monotonic()
    loader = unittest.TestLoader()
    suite = loader.discover(str(Path(__file__).parent), pattern="test_*.py")
    if loader.errors:
        parser.exit(1, "\n".join(loader.errors))
    groups = sorted(test_groups(suite, args.jobs), key=lambda group: -group[1].countTestCases())
    if not groups:
        parser.error("no template tests discovered")

    rows = []
    tests = skipped = failed = 0
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        pending = {pool.submit(run_group, group): name for name, group in groups}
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
        f"{tests} tests, {skipped} skipped, {failed} failing groups in {total:.1f}s ({args.jobs} workers).",
        "",
        "Subprocess timings cover direct test calls and include time waiting for those commands.",
        "",
        "| File / shard | Tests | Skipped | Result | Time | Subprocess breakdown |",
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
