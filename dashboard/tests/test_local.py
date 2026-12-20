import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.core.management import call_command

from core.github import Client
from core.local import (
    HostRow,
    Paths,
    PushState,
    UnitState,
    autodeploy_apps,
    collect_local,
    deployed_at,
    import_deploys,
    import_local,
    read_host,
    store_host,
)
from core.models import Deploy, Event, HostState, Report, Run, WorkItem
from tests.fakegithub import BOARD, FakeGitHub

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
CFG = {"apps": [
    {"name": "web", "repo": "o/web", "deploy": "x", "deploy_also": [{"repo": "o/plugin"}]},
    {"name": "factory-dashboard", "repo": "jprevc/software-factory", "deploy": "y"},
]}
APPS = autodeploy_apps(CFG)


def pr(repo: str = "o/web", number: int = 1, merged: datetime = T0) -> WorkItem:
    return WorkItem.objects.create(kind="agent_pr", repo=repo, number=number, state="merged", closed_at=merged)


def deploy(at: datetime, app: str = "web", result: str = "deployed") -> None:
    Deploy.objects.create(at=at, app=app, sha="abc", result=result, subject="s")


# -- deploy matching

def test_a_pr_is_deployed_by_the_first_deployed_deploy_after_the_merge() -> None:
    deploy(T0 - timedelta(minutes=1))  # just before the merge: not this PR's
    deploy(T0 + timedelta(minutes=2), result="failed")
    deploy(T0 + timedelta(minutes=5))
    deploy(T0 + timedelta(minutes=9))
    assert deployed_at(pr(), APPS) == T0 + timedelta(minutes=5)


def test_only_a_deploy_before_the_merge_means_not_deployed_yet() -> None:
    deploy(T0 - timedelta(minutes=1))
    assert deployed_at(pr(), APPS) is None


def test_a_plugin_repo_maps_to_its_apps_deploys() -> None:
    deploy(T0 + timedelta(minutes=1))
    assert deployed_at(pr(repo="o/plugin"), APPS) == T0 + timedelta(minutes=1)


def test_a_repo_without_autodeploy_ends_at_merged() -> None:
    deploy(T0 + timedelta(minutes=1), app="factory-dashboard")
    assert deployed_at(pr(repo="jprevc/software-factory"), APPS) == T0
    assert deployed_at(pr(repo="o/unknown"), APPS) == T0


def test_an_unmerged_pr_is_not_deployed() -> None:
    item = pr()
    item.state = "open"
    assert deployed_at(item, APPS) is None


# -- deploys.jsonl

def line(at: str, sha: str = "abc") -> str:
    return json.dumps({"at": at, "app": "web", "sha": sha, "result": "deployed", "subject": "s"})


def test_each_run_appends_only_lines_past_the_last_stored_at(tmp_path: Path) -> None:
    f = tmp_path / "deploys.jsonl"
    f.write_text(line("2026-12-01T10:00:00Z") + "\n" + line("2026-12-01T11:00:00Z", "def") + "\nnot json\n")
    assert import_deploys(f, all_lines=False) == 2
    f.write_text(f.read_text() + line("2026-12-01T12:00:00Z", "ghi") + "\n")
    assert import_deploys(f, all_lines=False) == 1
    assert import_deploys(f, all_lines=True) == 0  # the full import twice makes no duplicates
    assert (Deploy.objects.count(), Event.objects.filter(kind="deploy").count()) == (3, 3)


# -- host state

def rows(result: str = "success", paused: Sequence[str] = ()) -> dict[str, HostRow]:
    return {"unit:factory-relay": UnitState(result), **{f"paused:{p}": {} for p in paused}, "relay": {"filed_count": 1}}


def test_a_changed_unit_result_appends_one_event_and_no_change_appends_none() -> None:
    assert store_host(rows(), T0) == 0  # first sight is not a change
    assert store_host({**rows(), "relay": {"filed_count": 2}}, T0 + timedelta(minutes=5)) == 0
    assert store_host(rows("failed"), T0 + timedelta(minutes=10)) == 1
    assert store_host(rows("failed"), T0 + timedelta(minutes=15)) == 0
    assert list(Event.objects.values_list("detail", flat=True)) == ["factory-relay: success → failed"]
    assert HostState.objects.get(key="unit:factory-relay").value == {"result": "failed"}


def test_pause_and_unpause_are_events() -> None:
    store_host(rows(), T0)
    assert store_host(rows(paused=["autodeploy-paused"]), T0 + timedelta(minutes=1)) == 1
    assert store_host(rows(), T0 + timedelta(minutes=2)) == 1
    assert [e.detail for e in Event.objects.order_by("at")] == ["paused autodeploy-paused", "unpaused autodeploy-paused"]
    assert not HostState.objects.filter(key__startswith="paused:").exists()


def test_read_host(tmp_path: Path) -> None:
    (tmp_path / "autodeploy-paused-web").touch()
    (tmp_path / "relay.json").write_text('{"filed_count": 3}')

    def systemctl(args: list[str]) -> str:
        return "Result=success\nExecMainStatus=0\n" if args[0] == "show" else "active\n"

    got = read_host(tmp_path, tmp_path, run=systemctl)
    assert got["unit:factory-relay"] == UnitState("success", "0", "", "active")
    assert got["push"] == PushState("active")
    assert got["paused:autodeploy-paused-web"] == {} and got["relay"] == {"filed_count": 3}
    assert "drill" not in got and "unit:factory-drill" in got
    (tmp_path / "drill.json").write_text('{"ok": true, "checks": []}')
    assert read_host(tmp_path, tmp_path, run=systemctl)["drill"] == {"ok": True, "checks": []}


def test_store_host_writes_the_same_json_for_every_row_kind() -> None:
    store_host({"unit:a": UnitState("success", "0", "", "active"), "unit:b": UnitState("unknown (OSError)"),
                "push": PushState("active"), "paused:flag": {}, "relay": {"filed_count": 1}}, T0)
    stored = {h.key: h.value for h in HostState.objects.all()}
    assert stored == {"unit:a": {"result": "success", "exit": "0", "last": "", "timer": "active"},
                      "unit:b": {"result": "unknown (OSError)"}, "push": {"active": "active"},
                      "paused:flag": {}, "relay": {"filed_count": 1}}


# -- Reports

def latest(week: str = "2026-11-24") -> dict:
    return {"week": week, "filed": "2026-12-01T08:00:00", "board": BOARD, "issue": 5, "url": "u",
            "factory": {"runs": 3}, "sessions": {"n": 2}, "detail": [{"s": 1}]}


def comment(cid: int, body: str, kind: str = "Bot") -> dict:
    return {"id": cid, "user": {"type": kind}, "body": body, "html_url": f"https://c/{cid}", "created_at": f"2026-12-0{cid}T09:00:00Z"}


def block(text: str, version: str = "v1") -> str:
    return f"answer\n<!-- factory-audit:{version} {text} -->"


def fake_with_comments(comments: list[dict]) -> FakeGitHub:
    f = FakeGitHub()
    f.route(f"/repos/{BOARD}/issues/5/comments", comments)
    return f


def paths(tmp_path: Path) -> Paths:
    return Paths(tmp_path / "cfg", tmp_path / "relay", tmp_path / "report", tmp_path / "metrics")


def collect_with(tmp_path: Path, comments: list[dict]) -> dict[str, int]:
    p = paths(tmp_path)
    p.report.mkdir(exist_ok=True)
    (p.report / "latest.json").write_text(json.dumps(latest()))
    p.config.mkdir(exist_ok=True)
    return collect_local(Client(fake_with_comments(comments)), CFG, p, T0)


def test_a_report_with_a_valid_block_stores_the_parsed_block_and_the_markdown(tmp_path: Path) -> None:
    collect_with(tmp_path, [comment(2, "🏭 working"), comment(3, block('{"summary":"ok"}'))])
    r = Report.objects.get()
    assert r.audit == {"summary": "ok"} and r.audit_url == "https://c/3" and "answer" in r.audit_markdown
    assert (r.factory, r.detail, r.work_item.number) == ({"runs": 3}, [{"s": 1}], 5)  # type: ignore[union-attr]


def test_a_report_with_no_block_or_an_unknown_version_keeps_only_the_markdown(tmp_path: Path) -> None:
    collect_with(tmp_path, [comment(3, "plain answer")])
    assert (Report.objects.get().audit, Report.objects.get().audit_markdown) == (None, "plain answer")
    collect_with(tmp_path, [comment(4, block('{"summary":"x"}', "v2"))])
    r = Report.objects.get()
    assert r.audit is None and "v2" in r.audit_markdown


def test_the_last_of_two_audit_comments_wins_and_a_rerun_makes_no_duplicate(tmp_path: Path) -> None:
    comments = [comment(2, block('{"summary":"first"}')), comment(3, block('{"summary":"second"}')), comment(4, "owner", "User")]
    collect_with(tmp_path, comments)
    collect_with(tmp_path, comments)
    assert Report.objects.count() == 1 and WorkItem.objects.count() == 1
    assert Report.objects.get().audit == {"summary": "second"}


# -- import

def test_the_import_twice_creates_no_duplicates(tmp_path: Path) -> None:
    p = paths(tmp_path)
    for d in (p.metrics, p.relay, p.report):
        d.mkdir()
    (p.metrics / "1.json").write_text(json.dumps({
        "repo": "o/web", "issue": 7, "kind": "implement", "run": "99", "result": "pr", "turns": 4, "duration_ms": 60000,
        "cost_estimate_usd": 0.5, "tools": {"Bash": 2}}))
    (p.metrics / "2.json").write_text('{"error": "bad zip"}')
    (p.relay / "deploys.jsonl").write_text(line("2026-12-01T10:00:00Z") + "\n")
    (p.report / "history.jsonl").write_text(
        json.dumps({"week": "2026-11-17", "factory": {"runs": 1}, "sessions": {}}) + "\n"
        + json.dumps({"week": "2026-11-24", "factory": {"runs": 3}, "sessions": {"n": 2}}) + "\n")
    (p.report / "latest.json").write_text(json.dumps(latest()))
    first = import_local(p)
    assert first == {"runs": 1, "deploys": 1, "history weeks": 2}
    again = import_local(p)
    assert again == {"runs": 0, "deploys": 0, "history weeks": 2}
    assert (Run.objects.count(), Deploy.objects.count(), Report.objects.count()) == (1, 1, 2)
    run = Run.objects.get()
    assert (run.run_id, run.result, run.cost_usd, run.finished_at is not None) == (99, "pr", 0.5, True)
    assert Report.objects.get(week="2026-11-24").detail == [{"s": 1}] and Report.objects.get(week="2026-11-17").detail == []


def test_the_import_skips_a_run_the_collection_already_has(tmp_path: Path) -> None:
    Run.objects.create(repo="o/web", run_id=99, job="factory / implement / implement (7)", kind="implement")
    p = paths(tmp_path)
    p.metrics.mkdir()
    (p.metrics / "1.json").write_text(json.dumps({"repo": "o/web", "issue": 7, "kind": "implement", "run": "99"}))
    assert import_local(p)["runs"] == 0


def test_the_import_reads_a_run_given_as_its_url(tmp_path: Path) -> None:
    p = paths(tmp_path)
    p.metrics.mkdir()
    (p.metrics / "1.json").write_text(json.dumps(
        {"repo": "o/web", "issue": 7, "kind": "triage", "run": "https://github.com/o/web/actions/runs/48554389494"}))
    assert import_local(p)["runs"] == 1
    assert Run.objects.get().run_id == 48554389494


def test_the_import_command_prints_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    call_command("import_local", metrics_dir=str(tmp_path), relay_state=str(tmp_path), report_state=str(tmp_path))
    assert "deploys: 0" in capsys.readouterr().out
