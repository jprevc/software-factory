import subprocess
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core import handoffs, sessions
from core.github import GitHubError

pytestmark = pytest.mark.django_db
REPO = "jprevc/app"


class FakeGitHub:
    def __init__(self, prs: list[dict[str, Any]] | None = None, fail: bool = False) -> None:
        self.prs, self.fail = prs or [], fail

    def get(self, path: str) -> Any:
        if self.fail:
            raise GitHubError("HTTP 500")
        return self.prs


def git(work: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("FACTORY_HANDOFF_DIR", str(tmp_path / "store"))
    w = tmp_path / "w"
    w.mkdir()
    git(w, "init", "-q", "-b", "agent/1")
    git(w, "config", "user.email", "a@b.c")
    git(w, "config", "user.name", "a")
    (w / "CLAUDE.md").write_text("rules v1")
    (w / "plan.md").write_text("plan v1")
    git(w, "add", ".")
    git(w, "commit", "-qm", "one")
    return w


def pr(sha: str, state: str = "open") -> dict[str, Any]:
    return {"number": 7, "state": state, "merged_at": None, "head": {"sha": sha}}


def save(work: Path, provider: str = "claude", **kw: Any) -> dict[str, Any]:
    return handoffs.save(session="s1", provider=provider, repo=REPO, kind="milestone", summary="tests written", workdir=work,
                         decisions=["which store?"], artifacts=["plan.md"], **kw)


def test_other_provider_resumes_and_sees_changed_rules_artifacts_and_decisions(work: Path) -> None:
    saved = save(work)
    (work / "CLAUDE.md").write_text("rules v2")
    (work / "plan.md").write_text("plan v2")
    git(work, "commit", "-qam", "two")
    head = git(work, "rev-parse", "HEAD")
    report = handoffs.resume(saved["id"], repo=REPO, as_session="s2", as_provider="codex", workdir=work, client=FakeGitHub([pr(head)]))  # type: ignore[arg-type]
    text = "\n".join(report.lines())
    assert (report.changed_rules, report.changed_artifacts) == (["CLAUDE.md"], ["plan.md"])
    assert "unresolved decision: which store?" in text and "1 new commit(s)" in text and "status: verified" in text
    assert not report.pending


def test_offline_resume_is_usable_but_blocks_claims_until_reconciled(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(work)
    report = handoffs.resume("", repo=REPO, as_session="s2", as_provider="codex", workdir=work, client=None)
    assert report.offline and handoffs.pending_for("s2", REPO)
    _, token = sessions.register("s2", provider="codex", repo=REPO)
    monkeypatch.setenv("FACTORY_SESSION_TOKEN", token)
    with pytest.raises(CommandError, match="reconcile handoff"):
        call_command("session", "claim", "s2", "implementation", "#1", stdout=StringIO())
    head = git(work, "rev-parse", "HEAD")
    assert handoffs.reconcile("", repo=REPO, workdir=work, client=FakeGitHub(fail=True)).offline  # type: ignore[arg-type]
    assert handoffs.pending_for("s2", REPO)
    assert not handoffs.reconcile("", repo=REPO, workdir=work, client=FakeGitHub([pr(head)])).pending  # type: ignore[arg-type]
    assert handoffs.pending_for("s2", REPO) == []


def test_github_ahead_of_the_handoff_conflicts_until_an_outcome_is_recorded(work: Path) -> None:
    save(work)
    client = FakeGitHub([pr("f" * 40)])
    report = handoffs.resume("", repo=REPO, as_session="s2", as_provider="codex", workdir=work, client=client)  # type: ignore[arg-type]
    assert report.conflict and "GitHub has progress" in report.github
    assert handoffs.reconcile("", repo=REPO, workdir=work, client=client).pending  # type: ignore[arg-type]
    assert not handoffs.reconcile("", repo=REPO, workdir=work, client=client, outcome="rebased onto GitHub").pending  # type: ignore[arg-type]
    assert handoffs.pending_for("s2", REPO) == []


def test_integration_off_keeps_handoffs_working(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_SESSIONS", "off")
    out = StringIO()
    call_command("session", "checkpoint", "s1", "handover", "next: wire the CLI", "--provider", "claude", "--repo", REPO, "--directory", str(work), stdout=out)
    listing = StringIO()
    call_command("session", "handoffs", "--repo", REPO, stdout=listing)
    assert "handover" in listing.getvalue()
    with pytest.raises(CommandError, match="disabled"):
        call_command("session", "activity", "s1", "x", stdout=StringIO())
    with pytest.raises(CommandError, match="pending"):
        call_command("session", "takeover", "--repo", REPO, "--as", "s2", "--provider", "codex", "--directory", str(work), "--offline", stdout=out)
    assert "status: PENDING" in out.getvalue()


def test_a_handoff_needs_a_known_kind_and_a_summary(work: Path) -> None:
    with pytest.raises(handoffs.HandoffError):
        handoffs.save(session="s", provider="claude", repo=REPO, kind="nap", summary="x", workdir=work)
    with pytest.raises(handoffs.HandoffError):
        handoffs.save(session="s", provider="claude", repo=REPO, kind="milestone", summary=" ", workdir=work)


def test_factory_session_reads_the_same_workspace_facts_as_the_dashboard(work: Path) -> None:
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader

    loader = SourceFileLoader("factory_session", str(Path(__file__).parents[2] / "bin" / "factory-session"))
    spec = spec_from_loader("factory_session", loader)
    assert spec
    wrapper = module_from_spec(spec)
    loader.exec_module(wrapper)
    (work / "dirty.txt").write_text("x")
    assert wrapper.RULE_GLOBS == handoffs.RULE_GLOBS and wrapper.HISTORY == handoffs.HISTORY
    assert wrapper.workspace_facts(str(work), ["plan.md", "missing.md"]) == handoffs.workspace_facts(work, artifacts=["plan.md", "missing.md"])


def test_settle_uses_host_token_after_offline_takeover(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import patch

    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    save(work)
    args = ["--repo", REPO, "--directory", str(work)]
    out = StringIO()
    with patch("core.management.commands.session.mint_token") as mint:
        with pytest.raises(CommandError, match="pending"):
            call_command("session", "takeover", "--as", "s2", "--provider", "codex", "--offline", *args, stdout=out)
        mint.assert_not_called()
        mint.side_effect = OSError("no host credentials")
        with pytest.raises(CommandError, match="pending"):
            call_command("session", "settle", *args, stdout=out)
        assert handoffs.pending_for("s2", REPO)

        mint.side_effect = None
        mint.return_value = "host-token"
        with patch("core.management.commands.session.Client", return_value=FakeGitHub()) as client:
            call_command("session", "settle", *args, stdout=out)
            assert client.call_args.args[1] == "host-token"
        assert not handoffs.pending_for("s2", REPO)
        assert "status: verified" in out.getvalue()


def test_explicit_handoff_token_skips_host_mint(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import patch

    from core.management.commands.session import Command

    monkeypatch.setenv("GH_TOKEN", "explicit")
    with patch("core.management.commands.session.mint_token") as mint:
        client = Command()._client()
        assert client and client.token == "explicit"
        mint.assert_not_called()
