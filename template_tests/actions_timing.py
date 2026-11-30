"""Report timings for explicit Template Quality Checks run/attempt pairs."""

import argparse
from datetime import datetime
import json
import subprocess


def fetch(*args):
    return json.loads(subprocess.check_output(["gh", "api", *args]))


def seconds(start, end):
    if not start or not end:
        return None
    return int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


def format_seconds(duration):
    return "—" if duration is None else f"{duration}s"


def print_attempt(repo, run_id, attempt):
    endpoint = f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}"
    run = fetch(endpoint)
    if run["path"].partition("@")[0] != ".github/workflows/template-quality-checks.yml":
        raise SystemExit(f"{run_id}/{attempt} is not a Template Quality Checks run")
    pages = fetch(f"{endpoint}/jobs?per_page=100", "--paginate", "--slurp")
    jobs = {job["name"]: job for page in pages for job in page["jobs"]}
    timestamp_field = "created_at" if attempt == 1 else "run_started_at"
    origin = run[timestamp_field]
    completed = None
    if run["status"] == "completed":
        completed = max((job["completed_at"] for job in jobs.values() if job["completed_at"]), default=None)
    print(f"\n### [{run_id}/{attempt}]({run['html_url']}/attempts/{attempt})")
    print(f"\n{run['event']} · {run['head_sha'][:12]} · {run['conclusion'] or run['status']}")
    print(f"Timing origin ({timestamp_field}): {origin}. Total through last job: {format_seconds(seconds(origin, completed))}.\n")
    print("| Job | Result | From timing origin to start | From dependency completion to start | Execution | Longest steps |")
    print("| --- | --- | ---: | ---: | ---: | --- |")
    fixture = jobs.get("rust-release-fixture")
    original_main = jobs.get("template-quality-checks")
    if fixture is None and original_main and any(
        step["name"] == "Export generated Rust distribution fixture" for step in original_main["steps"]
    ):
        fixture = original_main
    for name, job in jobs.items():
        # The API can populate started_at on a queued job before it has a runner.
        started = job["started_at"] if job.get("runner_name") else None
        ready = fixture["completed_at"] if fixture and name.startswith("rust-release-smoke (") else None
        steps = []
        for step in job["steps"]:
            elapsed = seconds(step["started_at"], step["completed_at"])
            if elapsed is not None and step["conclusion"] != "skipped":
                steps.append((elapsed, step["name"]))
        longest = ", ".join(f"{label} ({elapsed}s)" for elapsed, label in sorted(steps, reverse=True)[:3])
        print(f"| {name} | {job['conclusion'] or job['status']} "
              f"| {format_seconds(seconds(origin, started))} | {format_seconds(seconds(ready, started))} "
              f"| {format_seconds(seconds(started, job['completed_at']))} | {longest} |")


def parse_attempt(value):
    run, separator, attempt = value.partition("/")
    if not separator or not run.isdecimal() or not attempt.isdecimal() or int(attempt) < 1:
        raise argparse.ArgumentTypeError("expected RUN_ID/ATTEMPT (e.g. 12345/1)")
    return int(run), int(attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="mizucopo/repo-template")
    parser.add_argument("attempts", nargs="+", type=parse_attempt)
    args = parser.parse_args()
    for run_id, attempt in args.attempts:
        try:
            print_attempt(args.repo, run_id, attempt)
        except subprocess.CalledProcessError as error:
            parser.exit(error.returncode, f"Could not read Actions attempt {run_id}/{attempt}.\n")


if __name__ == "__main__":
    main()
