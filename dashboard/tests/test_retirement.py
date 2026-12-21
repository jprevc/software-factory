import json
from pathlib import Path

import pytest

from core import inbox, retirement

REPO = "jprevc/software-factory"
DOC = """## Variables

| Name | Used by | Replacement | Status |
|---|---|---|---|
| `FACTORY_LOCAL_ROUTES` | router | switch | **keep** |
| `FACTORY_MODEL` | old sweep | setting | to transfer |
| `FACTORY_GONE` | nothing | none | to transfer |

## Secrets and credentials

| Name | Used by | Replacement | Status |
|---|---|---|---|
| `FACTORY_PING_URL` | outside check | none | **keep** |
| `FACTORY_OLD_TOKEN` | nothing | none | drop |
"""


class Fake:
    def __init__(self) -> None:
        self.have = {("a/x", "FACTORY_GONE"), ("a/y", "FACTORY_GONE"), ("a/x", "FACTORY_LOCAL_ROUTES")}
        self.deleted: list[tuple[str, str]] = []

    def repos(self) -> list[str]:
        return ["a/x", "a/y"]

    def has_variable(self, repo: str, name: str) -> bool:
        return (repo, name) in self.have

    def delete_variable(self, repo: str, name: str) -> None:
        self.deleted.append((repo, name))


def tree(tmp_path: Path, *, retired: bool) -> Path:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "retirement.md").write_text(DOC)
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "factory.yml").write_text("x: ${{ vars.FACTORY_LOCAL_ROUTES }} ${{ secrets.FACTORY_PING_URL }}\n")
    if retired:
        (wf / "update.yml").write_text("x: ${{ vars.FACTORY_GONE }}\n")
    return tmp_path


def audit(tmp_path: Path, outcome: str = "published", approver: str = "owner") -> Path:
    path = tmp_path / "audit.jsonl"
    path.write_text(json.dumps({"outcome": outcome, "repository": REPO, "approver": approver}) + "\n")
    return path


def test_plan_names_unused_and_kept(tmp_path: Path) -> None:
    p = retirement.plan(root=tree(tmp_path, retired=False))
    assert p.unused == ["FACTORY_MODEL", "FACTORY_GONE"] and p.kept == ["FACTORY_LOCAL_ROUTES"]
    assert p.secrets == ["FACTORY_OLD_TOKEN"] and not p.pending_publication


def test_nothing_deleted_without_approval(tmp_path: Path) -> None:
    root, fake = tree(tmp_path, retired=False), Fake()
    for log in (tmp_path / "none.jsonl", audit(tmp_path, "denied"), audit(tmp_path, "spent")):
        assert retirement.step(fake, REPO, audit=log, root=root) == []
    assert fake.deleted == []


def test_nothing_deleted_before_the_change_is_merged(tmp_path: Path) -> None:
    fake = Fake()
    assert retirement.step(fake, REPO, audit=audit(tmp_path), root=tree(tmp_path, retired=True)) == []
    assert fake.deleted == []


def test_approved_deletes_unused_and_keeps_variable_in_use(tmp_path: Path) -> None:
    fake = Fake()
    done = retirement.step(fake, REPO, audit=audit(tmp_path), root=tree(tmp_path, retired=False))
    assert done == fake.deleted == [("a/x", "FACTORY_GONE"), ("a/y", "FACTORY_GONE")]
    assert ("a/x", "FACTORY_LOCAL_ROUTES") not in fake.deleted


@pytest.mark.django_db
def test_one_inbox_entry_asks_for_the_approval(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(retirement, "ROOT", tree(tmp_path, retired=True))
    inbox.refresh()
    keys = [e.key for e in inbox.InboxEntry.objects.filter(resolved_at=None)]
    assert keys.count("retirement:approve") == 1


@pytest.mark.django_db
def test_after_publication_no_entry_asks_the_owner_for_anything(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # The unused secrets are the session's to delete after the Owner confirms: no entry hands the Owner a command.
    monkeypatch.setattr(retirement, "ROOT", tree(tmp_path, retired=False))
    inbox.refresh()
    assert not inbox.InboxEntry.objects.filter(resolved_at=None, key__startswith="retirement:").exists()


@pytest.mark.django_db
def test_the_entry_links_to_the_approval_page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from django.conf import settings
    from django.test import Client

    monkeypatch.setattr(retirement, "ROOT", tree(tmp_path, retired=True))
    inbox.refresh()
    page = Client().get("/now/body", HTTP_HOST=settings.CANONICAL_HOST).content.decode()
    assert 'href="/retirement/approve"' in page and "gh secret delete" not in page
