"""The pure parts of `factory-token --create-app`: GitHub's app manifest flow, with no keyring.

The network and the clock are arguments, so the tests run without either.
"""
import html
import http.server
import json
import secrets
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

NEW_APP = "https://github.com/settings/apps/new"
CONVERSION = "https://api.github.com/app-manifests/{code}/conversions"
REPO_URL = "https://github.com/jprevc/software-factory"
# ADR 0014: never `workflows`. Metadata read is implicit.
PERMISSIONS = {"contents": "write", "issues": "write", "pull_requests": "write", "actions": "read", "checks": "read"}


class AppError(Exception):
    """Nothing was saved; the message says why."""


def manifest(user: str, redirect_url: str) -> dict[str, Any]:
    """Returns the GitHub App manifest for the user's factory app: its name, permissions and redirect URL."""
    return {
        "name": f"{user}-factory",
        "url": REPO_URL,
        "redirect_url": redirect_url,
        "public": False,
        "default_permissions": dict(PERMISSIONS),
        "default_events": [],
    }


def form_page(man: Mapping[str, Any], state: str) -> str:
    """Returns the HTML page that posts the manifest to GitHub as soon as it loads."""
    action = f"{NEW_APP}?state={urllib.parse.quote(state)}"
    return (
        "<!doctype html><meta charset=utf-8><title>Create the factory app</title>"
        f'<form id=f method=post action="{html.escape(action)}">'
        f'<input type=hidden name=manifest value="{html.escape(json.dumps(man))}">'
        "<noscript><button>Create the GitHub App</button></noscript></form>"
        "<p>Sending you to GitHub…</p><script>document.getElementById('f').submit()</script>"
    )


def callback_code(query: str, state: str) -> str:
    """The `code` of a callback's query string, or AppError when the state is wrong or the code missing."""
    q = urllib.parse.parse_qs(query)
    got = q.get("state", [""])[0]
    if not got or not secrets.compare_digest(got, state):
        raise AppError("the callback's state doesn't match: not saving anything")
    code = q.get("code", [""])[0]
    if not code:
        raise AppError("the callback has no code: not saving anything")
    return code


def post_conversion(code: str) -> dict[str, Any]:
    """Returns GitHub's answer for the manifest code (the app's id, key and page); raises AppError when GitHub refuses it."""
    req = urllib.request.Request(CONVERSION.format(code=urllib.parse.quote(code)), data=b"", method="POST",
                                 headers={"Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (fixed https URL)
            return json.load(r)
    except Exception as e:
        raise AppError(f"GitHub refused the code ({type(e).__name__}): not saving anything") from None


def convert(code: str, post: Callable[[str], dict[str, Any]] = post_conversion) -> tuple[str, str, str]:
    """Exchange the code: (app id, private key, the app's page)."""
    data = post(code)
    try:
        return str(data["id"]), data["pem"], data["html_url"]
    except (KeyError, TypeError):
        raise AppError("GitHub's answer has no id or key: not saving anything") from None


def wait_for_callback(user: str, timeout: float = 300, on_ready: Callable[[str], None] = print) -> str:
    """Serve the form on 127.0.0.1 until one callback arrives; return its code. Raises AppError."""
    state = secrets.token_urlsafe(24)
    result: dict[str, Any] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urllib.parse.urlsplit(self.path)
            if url.path == "/":
                man = manifest(user, f"http://127.0.0.1:{server.server_port}/callback")
                self.reply(200, form_page(man, state))
            elif url.path == "/callback" and not done.is_set():
                try:
                    result["code"] = callback_code(url.query, state)
                    self.reply(200, "<p>The factory app is created. You can close this tab.</p>")
                except AppError as e:
                    result["error"] = str(e)
                    self.reply(400, "<p>Something went wrong; see your terminal.</p>")
                done.set()
            else:
                self.reply(404, "")

        def reply(self, status: int, body: str) -> None:
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        on_ready(f"http://127.0.0.1:{server.server_port}/")
        if not done.wait(timeout):
            raise AppError("timed out waiting for GitHub: not saving anything")
    finally:
        server.shutdown()
        server.server_close()
    if "error" in result:
        raise AppError(result["error"])
    return result["code"]
