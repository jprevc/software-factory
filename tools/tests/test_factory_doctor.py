"""factory-doctor's parsing and its run with gh faked."""
import json
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

_loader = SourceFileLoader("factory_doctor", str(Path(__file__).parents[2] / "bin" / "factory-doctor"))
_spec = spec_from_loader("factory_doctor", _loader)
assert _spec
doctor = module_from_spec(_spec)
_loader.exec_module(doctor)

CALLER = """name: factory
on:
  workflow_run:
    # The repo's CI workflows, by name.
    workflows: [CI, "Build & test"]
    types: [completed]
jobs:
  factory:
    uses: me/software-factory/.github/workflows/factory.yml@main
"""


def test_parse_caller():
    assert doctor.called_repo(CALLER) == "me/software-factory"
    assert doctor.called_repo("name: x") is None
    assert doctor.ci_names(CALLER) == ["CI", "Build & test"]
    assert doctor.ci_names("on:\n  workflow_run:\n    workflows:\n      - CI\n      - Lint # x\n") == ["CI", "Lint"]
    assert doctor.ci_names("on: push") == []


def test_matching():
    assert doctor.find_missing(("a", "b"), ["a"]) == ["b"]
    assert doctor.find_unmatched(["CI", "x"], ["CI"]) == ["x"]


def test_app_signal():
    bot = {"headRefName": "agent/1", "author": {"is_bot": True, "login": "app/factory"}}
    gha = {"headRefName": "agent/1", "author": {"is_bot": True, "login": "app/github-actions"}}
    assert doctor.app_signal([bot])
    assert not doctor.app_signal([gha, {"headRefName": "x", "author": {"is_bot": False}}])


def fake_gh(secrets, labels, workflows, caller=CALLER, target_vis="PUBLIC"):
    def gh(*a):
        if a[0] == "repo" and a[2] == "me/app":
            return 0, json.dumps({"nameWithOwner": "me/app", "defaultBranchRef": {"name": "main"}}), ""
        if a[0] == "repo":
            return 0, json.dumps({"visibility": target_vis}), ""
        if a[0] == "api":
            return (0, caller, "") if caller else (1, "", "404")
        if a[0] == "secret":
            return 0, json.dumps([{"name": s} for s in secrets]), ""
        if a[0] == "label":
            return 0, json.dumps([{"name": s} for s in labels]), ""
        if a[0] == "workflow":
            return 0, json.dumps([{"name": s} for s in workflows]), ""
        return 0, "[]", ""
    return gh


def statuses(monkeypatch, **kw):
    monkeypatch.setattr(doctor, "run_github_cli", fake_gh(**kw))
    return {name: s for s, name, _ in doctor.run_checks("me/app")}


def test_all_ok(monkeypatch):
    s = statuses(monkeypatch, secrets=doctor.SECRETS, labels=doctor.LABELS, workflows=["CI", "Build & test"])
    assert set(s.values()) == {"ok", "unknown"} and s["apps"] == "unknown"


def test_failures(monkeypatch):
    s = statuses(
        monkeypatch, secrets=["ANTHROPIC_API_KEY"], labels=["wontfix"], workflows=["CI"], target_vis="PRIVATE"
    )
    assert [k for k, v in s.items() if v == "FAIL"] == ["caller", "secrets", "no API key", "labels", "ci names"]


def test_no_caller_and_unreadable_repo(monkeypatch, capsys):
    s = statuses(monkeypatch, secrets=[], labels=[], workflows=[], caller=None)
    assert s["caller"] == "FAIL" and "ci names" not in s
    monkeypatch.setattr(doctor, "run_github_cli", lambda *a: (1, "", "not found"))
    assert doctor.main(["x", "me/app"]) == 1
    assert "FAIL" in capsys.readouterr().out
