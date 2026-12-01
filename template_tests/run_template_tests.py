"""Run the template regression suite with per-file and subprocess timings."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from inspect import getattr_static
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

from template_tests.pr_suite import CORE_MODULES, FULL_ONLY_CASES, REPRESENTATIVE_CASES

TEST_DIRECTORY = Path(__file__).parent
PR_SHARDS = 4
PR_WORKERS = 2


def pr_tests(suite):
    tests = {}
    for module in suite:
        for test_class in module:
            for test in test_class:
                test_id = test.id()
                if test_id in tests:
                    raise ValueError(f"duplicate discovered test: {test_id}")
                tests[test_id] = test

    representatives = {
        f"{class_name}.{method}"
        for class_name, methods in REPRESENTATIVE_CASES.items()
        for method in methods
    }
    core = {test_id for test_id in tests if test_id.split(".", 1)[0] in CORE_MODULES}
    stale = CORE_MODULES - {test_id.split(".", 1)[0] for test_id in core}
    stale |= FULL_ONLY_CASES - core
    stale |= representatives - tests.keys()
    if stale:
        raise ValueError("unknown PR suite entries: " + ", ".join(sorted(stale)))
    overlap = representatives & core
    if overlap:
        raise ValueError("duplicate PR suite entries: " + ", ".join(sorted(overlap)))
    return {test_id: tests[test_id] for test_id in sorted((core - FULL_ONLY_CASES) | representatives)}


def pr_lanes(suite, timings):
    tests = pr_tests(suite)
    units = {}
    for test_id, test in tests.items():
        cls = type(test)
        module = sys.modules[cls.__module__]
        if hasattr(module, "setUpModule") or hasattr(module, "tearDownModule"):
            key = cls.__module__
        elif (
            getattr_static(cls, "setUpClass") is not getattr_static(unittest.TestCase, "setUpClass")
            or getattr_static(cls, "tearDownClass") is not getattr_static(unittest.TestCase, "tearDownClass")
        ):
            key = test_id.rsplit(".", 1)[0]
        else:
            key = test_id
        units.setdefault(key, []).append(test_id)

    weighted = [
        (sum(timings.get(test_id, 0.7) for test_id in ids), ids)
        for ids in units.values()
    ]
    lanes = [[] for _ in range(PR_SHARDS * PR_WORKERS)]
    totals = [0.0] * len(lanes)
    for seconds, ids in sorted(weighted, key=lambda unit: (-unit[0], unit[1])):
        lane = min(range(len(lanes)), key=totals.__getitem__)
        lanes[lane].extend(ids)
        totals[lane] += seconds
    if not all(lanes):
        raise ValueError("the PR suite has an empty lane")
    return [unittest.TestSuite(tests[test_id] for test_id in sorted(ids)) for ids in lanes]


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
    workers = args.jobs
    if args.pr_shard or args.list_pr_shards:
        timings = json.loads((TEST_DIRECTORY / "pr_test_timings.json").read_text(encoding="utf-8"))
        try:
            lanes = pr_lanes(suite, timings)
        except ValueError as error:
            parser.error(str(error))
        if args.list_pr_shards:
            for index, lane in enumerate(lanes):
                shard = index % PR_SHARDS + 1
                worker = index // PR_SHARDS + 1
                for test in lane:
                    print(f"{shard}\t{worker}\t{test.id()}")
            return 0
        workers = PR_WORKERS
        groups = [
            (f"PR shard {args.pr_shard}/{PR_SHARDS}, worker {worker}", lane)
            for worker, lane in enumerate(lanes[args.pr_shard - 1::PR_SHARDS], 1)
        ]
    else:
        groups = sorted(test_groups(suite, workers), key=lambda group: -group[1].countTestCases())
    if not groups:
        parser.error("no template tests discovered")

    rows = []
    tests = skipped = failed = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        durations = 0 if args.pr_shard else 3
        pending = {pool.submit(run_group, group, durations): name for name, group in groups}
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
        "| File / worker | Tests | Skipped | Result | Time | Subprocess breakdown |",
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
