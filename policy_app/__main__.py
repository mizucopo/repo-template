"""Run the webhook service or inspect a public PR without writing to GitHub."""

import argparse
import fcntl
import json
import logging
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from policy_app.github import GitHub, Retry, Target
from policy_app.service import Queue, process, receive, reconcile, resolve
from policy_app.worker import DockerWorker

LOGGER = logging.getLogger(__name__)
MAX_WEBHOOK_BYTES = 2 * 1024 * 1024


def http_handler(queue, targets, secret):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def do_POST(self):
            if self.path != "/webhook":
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self.send_error(411)
                return
            if not 0 < size <= MAX_WEBHOOK_BYTES:
                self.send_error(413)
                return
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    self.send_error(400)
                    return
                code = receive(
                    queue, targets, secret, raw=raw, event=self.headers.get("X-GitHub-Event", ""),
                    signature=self.headers.get("X-Hub-Signature-256", ""),
                    delivery_id=self.headers.get("X-GitHub-Delivery", ""),
                )
            except (OSError, sqlite3.Error):
                self.send_error(503)
                return
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            # Queue and reconciliation logs carry the useful operational data.
            pass

    return Handler


def work_loop(queue, targets, api, worker, interval, stopped):
    next_scan = 0.0
    while not stopped.is_set():
        if time.monotonic() >= next_scan:
            for repository_id in targets:
                queue.enqueue(repository_id)
            LOGGER.info("queue status %s", queue.status())
            next_scan = time.monotonic() + interval
        job = queue.next()
        if job is None:
            stopped.wait(1)
            continue
        repository_id, number, _, _ = job
        target = targets.get(repository_id)
        try:
            if target and number:
                process(api, worker, target, number)
            elif target:
                reconcile(api, queue, target)
        except (Retry, ValueError, KeyError, TypeError) as error:
            LOGGER.warning("repository=%s pr=%s check deferred (%s)", repository_id, number,
                           str(error) if isinstance(error, Retry) else type(error).__name__)
            queue.finish(job, retry=True)
        else:
            queue.finish(job, retry=False)


def serve(args):
    configured = [Target(**values) for values in json.loads(args.targets.read_text())]
    targets = {target.repository_id: target for target in configured}
    if not targets or len(targets) != len(configured):
        raise ValueError("configure at least one target with unique repository IDs")
    secret = args.webhook_secret.read_bytes().strip()
    if not secret or args.app_id < 1 or args.interval < 60:
        raise ValueError("configure a webhook secret, a positive App ID and an interval of at least 60s")
    args.database.parent.mkdir(parents=True, exist_ok=True)
    with args.database.with_suffix(args.database.suffix + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        queue = Queue(args.database)
        api = GitHub(args.app_id, args.private_key.resolve())
        worker = DockerWorker(args.image)
        stopped = threading.Event()
        with ThreadingHTTPServer(("127.0.0.1", args.port), http_handler(queue, targets, secret)) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                work_loop(queue, targets, api, worker, args.interval, stopped)
            except KeyboardInterrupt:
                pass
            finally:
                stopped.set()
                server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    service = commands.add_parser("serve")
    service.add_argument("--app-id", type=int, required=True)
    service.add_argument("--private-key", type=Path, required=True)
    service.add_argument("--webhook-secret", type=Path, required=True)
    service.add_argument("--targets", type=Path, required=True)
    service.add_argument("--database", type=Path, required=True)
    service.add_argument("--image", required=True)
    service.add_argument("--port", type=int, default=8080)
    service.add_argument("--interval", type=int, default=300)
    verify = commands.add_parser("verify-public")
    verify.add_argument("repository")
    verify.add_argument("number", type=int)
    verify.add_argument("--image", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        if args.command == "serve":
            serve(args)
            return 0
        if args.number < 1:
            raise ValueError("expected a positive PR number")
        api = GitHub()
        provisional = Target(args.repository, 1, 1)
        repo = api.read(provisional)
        target = Target(args.repository, repo["id"], 1)
        candidate = resolve(api, target, args.number)
        if candidate is None:
            raise Retry("no open PR for the configured default branch")
        passed = DockerWorker(args.image)(candidate)
        if resolve(api, target, args.number) != candidate:
            raise Retry("PR changed during the check")
        print(f"{target.repository} #{candidate.number} base={candidate.base} "
              f"head={candidate.head} merge={candidate.merge} "
              f"result={'success' if passed else 'failure'}")
        return 0 if passed else 1
    except (Retry, ValueError, OSError) as error:
        LOGGER.error("%s", error)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
