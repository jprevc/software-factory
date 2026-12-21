"""The retirement's one-click approval: the page shows the exact change, and only a matching Owner POST signs and publishes it once."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.test import Client

from core import publication
from core.local import FACTORY_REPO

pytestmark = pytest.mark.django_db
KEY = "owner-signing-key-do-not-show"
TOKEN = "publish-token-do-not-show"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def prepared(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Path]:
    """A workdir on agent/7 with one workflow change against a local bare origin, as factory-publish's selftest builds it."""
    for k, v in {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}.items():
        monkeypatch.setenv(k, v)
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True, capture_output=True)
    git(work, "checkout", "-q", "-b", "main")
    (work / "a.txt").write_text("1")
    git(work, "add", ".")
    git(work, "commit", "-qm", "first")
    git(work, "push", "-q", "origin", "main")
    git(work, "fetch", "-q")
    git(work, "checkout", "-q", "-b", "agent/7")
    (work / ".github" / "workflows").mkdir(parents=True)
    (work / ".github" / "workflows" / "update.yml").write_text("on: push\n# <script>alert(1)</script>\n")
    git(work, "add", ".")
    git(work, "commit", "-qm", "wf")
    key = tmp_path / "publish-key"
    key.write_text(KEY + "\n")
    audit = tmp_path / "state" / "audit.jsonl"
    monkeypatch.setenv("FACTORY_PUBLISH_WORKDIR", str(work))
    monkeypatch.setenv("FACTORY_PUBLISH_KEY", str(key))
    monkeypatch.setenv("FACTORY_PUBLISH_AUDIT", str(audit))
    monkeypatch.setenv("FACTORY_PUBLISH_TOKEN", TOKEN)
    monkeypatch.delenv("FACTORY_PUBLISH_TARGET", raising=False)
    monkeypatch.setattr(publication, "remote_url", lambda repo: str(remote))
    return {"remote": remote, "work": work, "audit": audit}


def page() -> Any:
    return Client().get("/retirement/approve", HTTP_HOST=settings.CANONICAL_HOST)


def post(data: dict[str, str], origin: str | None = None) -> Any:
    headers = {"Tailscale-User-Login": "owner@example.com"}
    if origin != "":
        headers["Origin"] = origin if origin is not None else f"http://{settings.CANONICAL_HOST}"
    return Client().post("/retirement/approve", data, HTTP_HOST=settings.CANONICAL_HOST, headers=headers)


def remote_branches(remote: Path) -> str:
    return git(remote, "for-each-ref", "--format=%(refname)")


def shown(prepared: dict[str, Path]) -> dict[str, str]:
    change = publication.review().change
    return {"digest": change["digest"], "head": change["head"]}


def test_the_page_shows_the_digest_files_and_escaped_patch(prepared: dict[str, Path]) -> None:
    body = page().content.decode()
    change = publication.review().change
    assert change["repository"] == FACTORY_REPO.lower() and change["target"] == "agent/7"
    for text in (change["digest"], change["head"], change["base"], ".github/workflows/update.yml", "Approve and publish"):
        assert text in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body and "<script>alert(1)" not in body


def test_no_workdir_says_so_and_offers_no_button(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("FACTORY_PUBLISH_WORKDIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert publication.workdir() == tmp_path / "home" / ".local" / "state" / "factory-relay" / "publish" / "software-factory"
    body = page().content.decode()
    assert "does not exist" in body and "Approve and publish" not in body


def test_the_token_comes_from_its_file_when_the_variable_is_unset(prepared: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("FACTORY_PUBLISH_TOKEN")
    file = tmp_path / "publish-token"
    file.write_text(TOKEN + "\n")
    monkeypatch.setenv("FACTORY_PUBLISH_TOKEN_FILE", str(file))
    assert publication.token() == TOKEN
    pushed: list[str | None] = []
    real = publication.factory_publish().publish

    def spy(*a: Any) -> str:
        pushed.append(a[-1])
        return str(real(*a))

    monkeypatch.setattr(publication.factory_publish(), "publish", spy)
    response = post(shown(prepared))
    assert response.status_code == 200 and pushed == [TOKEN] and TOKEN not in response.content.decode()


def test_an_unreadable_or_empty_token_file_signs_and_pushes_nothing(prepared: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("FACTORY_PUBLISH_TOKEN")
    before = remote_branches(prepared["remote"])
    for content in (None, "  \n"):
        file = tmp_path / "publish-token"
        if content is not None:
            file.write_text(content)
        monkeypatch.setenv("FACTORY_PUBLISH_TOKEN_FILE", str(file))
        response = post(shown(prepared))
        assert response.status_code == 409 and "publish token could not be read" in response.content.decode()
    assert remote_branches(prepared["remote"]) == before and not prepared["audit"].exists()


def test_a_change_that_touches_no_workflow_is_refused_with_no_button(prepared: dict[str, Path]) -> None:
    git(prepared["work"], "checkout", "-q", "-b", "agent/9", "origin/main")
    body = page().content.decode()
    assert "Refused:" in body and "touches no workflow" in body and "Approve and publish" not in body


def test_a_mismatched_digest_signs_and_pushes_nothing(prepared: dict[str, Path]) -> None:
    before = remote_branches(prepared["remote"])
    response = post({**shown(prepared), "digest": "0" * 64})
    assert response.status_code == 409 and "differs from the one the page showed" in response.content.decode()
    assert remote_branches(prepared["remote"]) == before and not prepared["audit"].exists()


def test_a_moved_head_signs_and_pushes_nothing(prepared: dict[str, Path]) -> None:
    seen = shown(prepared)
    git(prepared["work"], "commit", "-q", "--allow-empty", "-m", "after review")
    before = remote_branches(prepared["remote"])
    assert post(seen).status_code == 409
    assert remote_branches(prepared["remote"]) == before and not prepared["audit"].exists()


@pytest.mark.parametrize("origin", ["", "http://evil.example"])
def test_a_post_not_from_the_canonical_host_is_refused(prepared: dict[str, Path], origin: str) -> None:
    before = remote_branches(prepared["remote"])
    assert post(shown(prepared), origin=origin).status_code == 403
    assert remote_branches(prepared["remote"]) == before and not prepared["audit"].exists()


def test_a_get_never_publishes(prepared: dict[str, Path]) -> None:
    before = remote_branches(prepared["remote"])
    page()
    assert remote_branches(prepared["remote"]) == before and not prepared["audit"].exists()


def test_a_valid_post_publishes_once_and_a_replay_is_refused(prepared: dict[str, Path]) -> None:
    seen = shown(prepared)
    first = post(seen)
    body = first.content.decode()
    assert first.status_code == 200 and f"Published {seen['head']} to agent/7" in body and "session opens the PR" in body
    assert git(prepared["remote"], "rev-parse", "agent/7").strip() == seen["head"]
    assert git(prepared["remote"], "rev-parse", "main").strip() != seen["head"]
    lines = [json.loads(x) for x in prepared["audit"].read_text().splitlines()]
    assert [x["outcome"] for x in lines] == ["spent", "published"] and lines[-1]["approver"] == "owner@example.com"
    assert "Approve and publish" not in body
    assert not any(s in text for s in (KEY, TOKEN) for text in (body, prepared["audit"].read_text()))
    replay = post(seen)
    assert replay.status_code == 409 and "already published" in replay.content.decode()
    assert len(prepared["audit"].read_text().splitlines()) == 2


def test_the_key_and_token_never_reach_the_page(prepared: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    seen = shown(prepared)
    # A push that fails, and whose error would echo the secrets, still shows neither.
    monkeypatch.setattr(publication, "remote_url", lambda repo: f"/nonexistent/{KEY}/{TOKEN}")
    failed = post(seen).content.decode()
    monkeypatch.setattr(publication, "remote_url", lambda repo: str(prepared["remote"]))
    bodies = [page().content.decode(), failed]
    assert "Refused:" in failed
    for body in bodies:
        assert KEY not in body and TOKEN not in body
