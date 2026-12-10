"""Resolve exact PR candidates, reconcile missed deliveries, and report checks."""

import hashlib
import hmac
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from policy_app.github import Retry, Target
from policy_app.worker import SHA

CHECK_NAME = "Repository Template Policy (App)"
PR_ACTIONS = {"opened", "reopened", "synchronize", "ready_for_review", "edited", "closed"}


@dataclass(frozen=True)
class Candidate:
    target: Target
    number: int
    branch: str
    base: str
    head: str
    merge: str

    @property
    def key(self):
        return f"{self.target.repository_id}:{self.number}:{self.base}:{self.head}:{self.merge}"


def repository(api, target):
    repo = api.read(target)
    if (repo["id"] != target.repository_id or repo["private"] is not False
            or repo["full_name"].casefold() != target.repository.casefold()):
        raise Retry("installation target is not the configured public repository")
    return repo


def resolve(api, target, number):
    branch = repository(api, target)["default_branch"]
    pr = api.read(target, f"/pulls/{number}")
    if (pr["number"] != number or pr["state"] != "open" or pr["base"]["ref"] != branch
            or pr["base"]["repo"]["id"] != target.repository_id):
        return None
    # The PR API can report an older base than the current Git merge ref.
    base = api.read(target, "/branches/" + quote(branch, safe=""))["commit"]["sha"]
    head, merge = pr["head"]["sha"], pr["merge_commit_sha"]
    if (pr["mergeable"] is not True
            or not all(isinstance(oid, str) and SHA.fullmatch(oid) for oid in (base, head, merge))):
        raise Retry("GitHub has no current merge candidate for this PR")
    return Candidate(target, number, branch, base, head, merge)


def already_reported(api, candidate):
    for page in range(1, 11):
        query = urlencode({"app_id": api.app_id, "check_name": CHECK_NAME,
                           "filter": "all", "per_page": 100, "page": page})
        result = api.checks(candidate.target, f"/commits/{candidate.merge}/check-runs?{query}")
        checks = result["check_runs"]
        if any(
            run["name"] == CHECK_NAME and run["head_sha"] == candidate.merge
            and (run.get("app") or {}).get("id") == api.app_id and run.get("external_id") == candidate.key
            and run["status"] == "completed" and run["conclusion"] in {"success", "failure"}
            for run in checks
        ):
            return True
        if len(checks) < 100:
            return False
    raise Retry("could not determine whether the candidate already has a check")


def process(api, worker, target, number):
    candidate = resolve(api, target, number)
    if candidate is None or already_reported(api, candidate):
        return
    passed = worker(candidate)
    if resolve(api, target, number) != candidate:
        raise Retry("PR changed during the check")
    result = api.checks(target, "/check-runs", {
        "name": CHECK_NAME,
        "head_sha": candidate.merge,
        "external_id": candidate.key,
        "status": "completed",
        "conclusion": "success" if passed else "failure",
        "output": {
            "title": "Template policy passed" if passed else "Template policy failed",
            "summary": (
                f"PR #{number}\n\nBase `{candidate.base}`\n\n"
                f"Head `{candidate.head}`\n\nTest merge `{candidate.merge}`"
            ),
        },
    })
    if result["head_sha"] != candidate.merge or result["app"]["id"] != api.app_id:
        raise Retry("GitHub did not confirm the expected check target and sender")


class Queue:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS deliveries (
                    id TEXT PRIMARY KEY, body_hash TEXT UNIQUE NOT NULL, received REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    repository INTEGER NOT NULL, pr INTEGER NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (repository, pr)
                );
                CREATE TABLE IF NOT EXISTS reconciliations (
                    repository INTEGER PRIMARY KEY, completed_at REAL NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        try:
            with db:
                yield db
        finally:
            db.close()

    def enqueue(self, repository_id, number=0):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO jobs (repository, pr) VALUES (?, ?)",
                       (repository_id, number))

    def deliver(self, delivery_id, body_hash, repository_id, number):
        with self.connect() as db:
            inserted = db.execute("INSERT OR IGNORE INTO deliveries VALUES (?, ?, ?)",
                                  (delivery_id, body_hash, time.time())).rowcount
            if inserted:
                db.execute("""
                    INSERT INTO jobs (repository, pr) VALUES (?, ?)
                    ON CONFLICT (repository, pr) DO UPDATE SET
                        revision = revision + 1, attempts = 0, due = 0
                """, (repository_id, number))

    def next(self):
        with self.connect() as db:
            return db.execute("""
                SELECT repository, pr, revision, attempts FROM jobs
                WHERE due <= ? ORDER BY due, repository, pr LIMIT 1
            """, (time.time(),)).fetchone()

    def finish(self, job, *, retry):
        repository_id, number, revision, attempts = job
        key = (repository_id, number, revision)
        with self.connect() as db:
            if retry:
                delay = min(900, 10 * 2 ** min(attempts, 7))
                db.execute("""
                    UPDATE jobs SET attempts = attempts + 1, due = ?
                    WHERE repository = ? AND pr = ? AND revision = ?
                """, (time.time() + delay, *key))
            else:
                db.execute("DELETE FROM jobs WHERE repository = ? AND pr = ? AND revision = ?", key)

    def reconciled(self, repository_id):
        now = time.time()
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO reconciliations VALUES (?, ?)", (repository_id, now))
            db.execute("DELETE FROM deliveries WHERE received < ?", (now - 7 * 86400,))

    def status(self):
        with self.connect() as db:
            count, retries = db.execute(
                "SELECT COUNT(*), COUNT(CASE WHEN attempts > 0 THEN 1 END) FROM jobs"
            ).fetchone()
            last = dict(db.execute("SELECT repository, completed_at FROM reconciliations").fetchall())
            return {"queued": count, "retrying": retries, "last_reconciliation": last}


def reconcile(api, queue, target):
    branch = repository(api, target)["default_branch"]
    for page in range(1, 101):
        query = urlencode({"state": "open", "base": branch, "per_page": 100, "page": page})
        prs = api.read(target, "/pulls?" + query)
        if not isinstance(prs, list):
            raise Retry("invalid open PR list")
        for pr in prs:
            queue.enqueue(target.repository_id, pr["number"])
        if len(prs) < 100:
            queue.reconciled(target.repository_id)
            return
    raise Retry("open PR list exceeds the reconciliation limit")


def receive(queue, targets, secret, *, event, delivery_id, signature, raw):
    expected = "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()
    if not signature.isascii() or not hmac.compare_digest(expected, signature):
        return 401
    if event not in {"pull_request", "push"}:
        return 202
    try:
        payload = json.loads(raw)
        repo = payload["repository"]
        target = targets.get(repo["id"])
        if (target is None or repo["full_name"].casefold() != target.repository.casefold()
                or payload["installation"]["id"] != target.installation_id):
            return 202
        number = 0
        if event == "push":
            if payload["ref"] != "refs/heads/" + repo["default_branch"] or payload["deleted"]:
                return 202
        else:
            if payload["action"] not in PR_ACTIONS:
                return 202
            number = payload["number"]
            if type(number) is not int or number < 1:
                return 400
    except (ValueError, KeyError, TypeError, AttributeError):
        return 400
    if not delivery_id or len(delivery_id) > 128:
        return 400
    queue.deliver(delivery_id, hashlib.sha256(raw).hexdigest(), target.repository_id, number)
    return 202
