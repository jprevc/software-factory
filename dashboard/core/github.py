"""A small GitHub REST client: ETag-cached GETs, rate-limit awareness, and one transport seam for tests."""

import json
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

API = "https://api.github.com"
LOW_RATE_FRACTION = 0.2



@dataclass
class Response:
    status: int
    headers: dict[str, str]  # names in lower case
    body: bytes


# (url, request headers) -> Response. It never raises on an HTTP status.
Transport = Callable[[str, dict[str, str]], Response]


class GitHubError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def urllib_transport(url: str, headers: dict[str, str]) -> Response:
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as resp:
            return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read())


def mint_token() -> str:
    """The factory's GitHub App token, minted the way the host scripts do: host/factory-github-token."""
    script = Path(__file__).resolve().parents[2] / "host" / "factory-github-token"
    return subprocess.run([str(script)], check=True, capture_output=True, text=True, timeout=60).stdout.strip()


@dataclass
class Client:
    transport: Transport
    token: str = ""
    cache: dict[str, tuple[str, str]] = field(default_factory=dict)  # url -> (etag, body)
    api_calls: int = 0
    not_modified: int = 0
    errors: int = 0
    last_error: str = ""
    remaining: int | None = None
    limit: int | None = None
    requested: set[str] = field(default_factory=set)

    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory-dashboard"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _note_rate(self, headers: dict[str, str]) -> None:
        if "x-ratelimit-remaining" in headers:
            self.remaining = int(headers["x-ratelimit-remaining"])
            if "x-ratelimit-limit" in headers:
                self.limit = int(headers["x-ratelimit-limit"])

    @property
    def low_rate_limit(self) -> bool:
        """Below 20% of the limit left: collect only what Now needs."""
        return self.remaining is not None and self.limit is not None and self.remaining < LOW_RATE_FRACTION * self.limit

    def get(self, path: str) -> Any:
        """GET and decode JSON. A 304 reuses the cached body and costs nothing."""
        url = path if path.startswith("http") else API + path
        self.requested.add(url)
        headers = self._headers()
        cached = self.cache.get(url)
        if cached:
            headers["If-None-Match"] = cached[0]
        resp = self.transport(url, headers)
        self._note_rate(resp.headers)
        status, resp_headers, body = resp.status, resp.headers, resp.body
        if status == 304 and cached:
            self.not_modified += 1
            return json.loads(cached[1])
        self.api_calls += 1
        if status != 200:
            self.errors += 1
            self.last_error = f"GET {url}: HTTP {status}"
            raise GitHubError(self.last_error)
        text = body.decode()
        if "etag" in resp_headers:
            self.cache[url] = (resp_headers["etag"], text)
        return json.loads(text)

    def get_zip(self, path: str) -> bytes | None:
        """An artifact's zip: GitHub redirects to blob storage, which must not see the token.

        None for an artifact that is gone (404, 410), which is not an error: it expired or was deleted.
        """
        url = API + path
        self.api_calls += 1
        resp = self.transport(url, self._headers())
        self._note_rate(resp.headers)
        if resp.status in (301, 302, 307) and "location" in resp.headers:
            resp = self.transport(resp.headers["location"], {"User-Agent": "factory-dashboard"})
        status, body = resp.status, resp.body
        if status in (404, 410):
            return None
        if status != 200:
            self.errors += 1
            self.last_error = f"GET {url}: HTTP {status}"
            raise GitHubError(self.last_error)
        return body

    def trimmed_cache(self) -> dict[str, tuple[str, str]]:
        """The cache at the end of a run: URLs not requested in it are dropped."""
        return {u: v for u, v in self.cache.items() if u in self.requested}
