"""`factory-token --create-app`'s pure parts: no network, no keyring."""
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
import factory_app as fa  # type: ignore[import-not-found]  # noqa: E402


def test_manifest_has_exactly_the_permissions_and_no_webhook():
    m = fa.manifest("me", "http://127.0.0.1:1/callback")
    assert m["default_permissions"] == {
        "contents": "write", "issues": "write", "pull_requests": "write", "actions": "read", "checks": "read"}
    assert "workflows" not in m["default_permissions"]
    assert m["public"] is False and "hook_attributes" not in m and m["default_events"] == []
    assert m["name"] == "me-factory" and m["redirect_url"] == "http://127.0.0.1:1/callback"


def test_form_posts_the_manifest_with_state():
    page = fa.form_page(fa.manifest("me", "http://x/cb"), "st&1")
    assert fa.NEW_APP + "?state=st%261" in page and 'name=manifest' in page and "submit()" in page


def test_callback_code_checks_state_and_code():
    assert fa.callback_code("code=abc&state=s", "s") == "abc"
    for q in ("code=abc&state=bad", "code=abc", "state=s", ""):
        with pytest.raises(fa.AppError):
            fa.callback_code(q, "s")


def test_convert_reads_id_and_key_and_rejects_odd_answers():
    got = fa.convert("c", lambda code: {"id": 7, "pem": "KEY\n", "html_url": "https://github.com/apps/x"})
    assert got == ("7", "KEY\n", "https://github.com/apps/x")
    with pytest.raises(fa.AppError):
        fa.convert("c", lambda code: {"message": "Not Found"})


def test_server_returns_the_code_once_and_rejects_a_wrong_state():
    def run(path_for):
        out = {}

        def ready(url):
            def go():
                form = urllib.request.urlopen(url).read().decode()
                assert "manifest" in form
                state = form.split("state=")[1].split('"')[0]
                try:
                    urllib.request.urlopen(url + path_for(state)).read()
                except urllib.error.HTTPError as e:
                    out["status"] = e.code
            threading.Thread(target=go).start()
        return out, ready

    out, ready = run(lambda s: f"callback?code=abc&state={s}")
    assert fa.wait_for_callback("me", timeout=10, on_ready=ready) == "abc"
    out, ready = run(lambda s: "callback?code=abc&state=wrong")
    with pytest.raises(fa.AppError):
        fa.wait_for_callback("me", timeout=10, on_ready=ready)


def test_timeout_raises():
    with pytest.raises(fa.AppError, match="timed out"):
        fa.wait_for_callback("me", timeout=0.1, on_ready=lambda url: None)
