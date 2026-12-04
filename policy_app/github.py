"""GitHub API access for a configured, public repository installation."""

import base64
import json
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class Retry(Exception):
    """The check could not establish a current result."""


@dataclass(frozen=True)
class Target:
    repository: str
    repository_id: int
    installation_id: int

    def __post_init__(self):
        if not isinstance(self.repository, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", self.repository
        ) or self.repository.split("/")[1] in {".", ".."}:
            raise ValueError("expected GitHub owner/repository")
        if any(type(value) is not int or value < 1 for value in
               (self.repository_id, self.installation_id)):
            raise ValueError("expected positive repository and installation IDs")

    @property
    def path(self):
        return f"/repos/{self.repository}"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


class GitHub:
    def __init__(self, app_id=None, key_file: Path | None = None):
        self.app_id = app_id
        self.key_file = key_file
        self.tokens = {}
        self.opener = build_opener(NoRedirect())

    def request(self, path, token=None, data=None):
        headers = {"Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "repository-template-policy-app"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(data).encode()
        request = Request("https://api.github.com" + path, payload, headers)
        try:
            with self.opener.open(request, timeout=15) as response:
                return json.load(response)
        except (URLError, OSError, ValueError) as error:
            status = getattr(error, "code", None)
            raise Retry(f"GitHub API unavailable ({status or type(error).__name__})") from None

    def jwt(self):
        now = int(time.time())
        claims = encode(json.dumps({"iat": now - 60, "exp": now + 480,
                                    "iss": str(self.app_id)}).encode())
        message = encode(b'{"alg":"RS256","typ":"JWT"}') + b"." + claims
        try:
            result = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", str(self.key_file)],
                input=message, capture_output=True, check=True, timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            raise Retry("could not sign GitHub App authentication") from None
        return (message + b"." + encode(result.stdout)).decode()

    def token(self, target, *, checks):
        if self.app_id is None and not checks:
            return None
        permissions = {"checks": "write"} if checks else {
            "contents": "read", "pull_requests": "read"
        }
        key = target, checks
        cached = self.tokens.get(key)
        if cached and cached[1] > time.time() + 120:
            return cached[0]
        response = self.request(
            f"/app/installations/{target.installation_id}/access_tokens",
            self.jwt(), {"repository_ids": [target.repository_id], "permissions": permissions},
        )
        token = response["token"]
        expires = datetime.fromisoformat(response["expires_at"]).timestamp()
        self.tokens[key] = token, expires
        return token

    def read(self, target, suffix=""):
        return self.request(target.path + suffix, self.token(target, checks=False))

    def checks(self, target, suffix, data=None):
        if self.app_id is None:
            raise ValueError("a GitHub App is required to report a check")
        return self.request(target.path + suffix, self.token(target, checks=True), data)
