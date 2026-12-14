"""A fake GitHub built from the recorded fixtures, behind the Client's transport seam."""

import copy
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from core.github import API, Response

FIXTURES = Path(__file__).parent / "fixtures"
BLOB = "https://blob.example/artifact.zip"
APP_REPO = "jprevc/software-factory"
BOARD = "jprevc/factory-board"


def fixture(name: str) -> Any:
    return copy.deepcopy(json.loads((FIXTURES / f"{name}.json").read_text())["body"])


def _normal(path: str) -> str:
    """Drops the paging parameters: fixtures hold page 1, and every list is shorter than a page."""
    path = path.removeprefix(API)
    return re.sub(r"[?&](per_page|page)=\d+", "", path).replace("?&", "?").rstrip("?")


class FakeGitHub:
    def __init__(self) -> None:
        self.routes: dict[str, Any] = {}
        self.zips: dict[str, bytes] = {}
        self.calls: list[str] = []
        self.blob_headers: list[dict[str, str]] = []
        self.remaining = 5000
        self.limit = 5000
        self.statuses: dict[str, int] = {}
        self.installed: list[str] = []  # repos the Dashboard app is installed on
        self.variables: dict[str, str] = {}  # repo -> FACTORY_MODEL
        self.refuse_writes: set[str] = set()  # repos whose variable writes get a 403
        self.writes: list[tuple[str, str]] = []  # (method, path)

    def route(self, path: str, body: Any) -> None:
        self.routes[_normal(path)] = body

    def _variables(self, method: str, path: str, body: bytes | None) -> Response | None:
        """The installation's repos and the repository variables API; None for any other path."""
        if path == "/installation/repositories":
            return Response(200, {}, json.dumps({"repositories": [{"full_name": r} for r in self.installed]}).encode())
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/actions/variables(?:/(\w+))?", path)
        if not m:
            return None
        repo, name = m.groups()
        if method != "GET":
            self.writes.append((method, path))
            if repo in self.refuse_writes:
                return Response(403, {}, b"{}")
        have = repo in self.variables
        if method == "GET":
            return Response(200, {}, json.dumps({"name": name, "value": self.variables[repo]}).encode()) if have else Response(404, {}, b"{}")
        if method == "DELETE":
            self.variables.pop(repo, None)
            return Response(204 if have else 404, {}, b"")
        value = json.loads(body or b"{}")["value"]
        if method == "PATCH":
            if not have:
                return Response(404, {}, b"{}")
            self.variables[repo] = value
            return Response(204, {}, b"")
        self.variables[repo] = value  # POST creates
        return Response(201, {}, b"{}")

    def __call__(self, url: str, headers: dict[str, str], method: str = "GET", body: bytes | None = None) -> Response:
        if url == BLOB:
            self.blob_headers.append(headers)
            return Response(200, {}, self.zips[url])
        path = _normal(url)
        if (resp := self._variables(method, path, body)) is not None:
            return resp
        self.calls.append(path)
        rate = {"x-ratelimit-remaining": str(self.remaining), "x-ratelimit-limit": str(self.limit)}
        if path in self.statuses:
            return Response(self.statuses[path], rate, b"{}")
        if path.endswith("/zip"):
            self.zips[BLOB] = self.zips[path]
            return Response(302, {**rate, "location": BLOB}, b"")
        if path == "/rate_limit":
            core = {"limit": self.limit, "remaining": self.remaining}
            return Response(200, rate, json.dumps({"resources": {"core": core}}).encode())
        if path not in self.routes:
            return Response(404, rate, b"{}")
        body = json.dumps(self.routes[path]).encode()
        etag = '"' + hashlib.sha1(body).hexdigest() + '"'
        if headers.get("If-None-Match") == etag:
            return Response(304, rate, b"")
        return Response(200, {**rate, "etag": etag}, body)

    # -- worlds

    def empty_repo(self, repo: str) -> None:
        for state in ("open", "all"):
            self.route(f"/repos/{repo}/issues?state={state}&sort=updated&direction=desc", [])
            self.route(f"/repos/{repo}/pulls?state={state}&sort=updated&direction=desc", [])
        for status in ("in_progress", "queued", "completed"):
            self.route(f"/repos/{repo}/actions/runs?status={status}", {"workflow_runs": []})
        self.route(f"/repos/{repo}/actions/artifacts", {"artifacts": []})

    def software_factory(self) -> None:
        """The recorded software-factory: issue #28 (closed), #29 (open), PR #47 (agent/28, merged) and two runs."""
        repo = APP_REPO
        issues = fixture("issues")
        self.route(f"/repos/{repo}/issues?state=open&sort=updated&direction=desc", [i for i in issues if i["state"] == "open"])
        self.route(f"/repos/{repo}/issues?state=all&sort=updated&direction=desc", issues)
        self.route(f"/repos/{repo}/pulls?state=open&sort=updated&direction=desc", [])
        self.route(f"/repos/{repo}/pulls?state=all&sort=updated&direction=desc", fixture("pulls"))
        self.route(f"/repos/{repo}/issues/28/events", fixture("events_28"))
        self.route(f"/repos/{repo}/issues/28/comments", fixture("comments_28"))
        self.route(f"/repos/{repo}/issues/29/events", [])
        self.route(f"/repos/{repo}/issues/29/comments", [])
        self.route(f"/repos/{repo}/issues/47/events", [])
        self.route(f"/repos/{repo}/issues/47/comments", [])
        for status in ("in_progress", "queued"):
            self.route(f"/repos/{repo}/actions/runs?status={status}", {"workflow_runs": []})
        self.route(f"/repos/{repo}/actions/runs?status=completed", fixture("runs"))
        self.route(f"/repos/{repo}/actions/runs/48831315595/jobs", fixture("jobs_implement"))
        self.route(f"/repos/{repo}/actions/runs/48826634640/jobs", fixture("jobs_steward"))
        self.route(f"/repos/{repo}/actions/artifacts", fixture("artifacts"))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("factory-metrics.json", json.dumps(fixture("metrics_implement")))
        self.zips[f"/repos/{repo}/actions/artifacts/16548040183/zip"] = buf.getvalue()
        self.zips[f"/repos/{repo}/actions/artifacts/16546160743/zip"] = b"not a zip"
        self.empty_repo(BOARD)

    def open_pr(self, ci: str = "pending", dirty: bool = False) -> None:
        """PR #47 as an open Agent PR whose head SHA has the recorded checks, in the given state."""
        repo = APP_REPO
        pr = fixture("pulls")[0]
        pr.update(state="open", merged_at=None, closed_at=None)
        self.route(f"/repos/{repo}/pulls?state=open&sort=updated&direction=desc", [pr])
        self.route(f"/repos/{repo}/pulls?state=all&sort=updated&direction=desc", [pr])
        self.route(f"/repos/{repo}/pulls/47", {"number": 47, "mergeable_state": "dirty" if dirty else "clean"})
        checks = fixture("check_runs")
        for c in checks["check_runs"]:
            if c["name"] == "check":
                if ci == "pending":
                    c.update(status="in_progress", conclusion=None)
                elif ci == "red":
                    c.update(conclusion="failure")
        self.route(f"/repos/{repo}/commits/{pr['head']['sha']}/check-runs", checks)
