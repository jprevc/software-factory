"""The private Board's cutover across the scheduler's account and the executor's: each account has its own home, so the dashboard
must ask the executor what it opts in instead of reading its own files, and must find the outcome file where the executor writes it."""

import json
import os
from pathlib import Path

import pytest

from core import roles, rollout

EXECUTE = Path(__file__).resolve().parents[2] / "host" / "factory-execute"
BOARD = "acme/board"


def executor_home(tmp_path: Path, **files: str) -> Path:
    home = tmp_path / "executor-home"
    cfg = home / ".config" / "factory-relay"
    cfg.mkdir(parents=True)
    for name, text in files.items():
        (cfg / name.replace("_", "-")).write_text(text)
    return home


@pytest.fixture
def two_homes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The dashboard's home is empty; the executor command runs with the other home."""
    own = tmp_path / "dashboard-home"
    own.mkdir()
    monkeypatch.setenv("HOME", str(own))
    for var in ("FACTORY_EXECUTE_OUTCOMES", "FACTORY_EXECUTE_BOARD_INCIDENTS", "FACTORY_EXECUTE_SECURITY_SWEEP", "FACTORY_BOARD_TARGETS",
                "FACTORY_EXECUTE_STATE", "FACTORY_RUN_TARGETS"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def ask_executor(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    monkeypatch.setenv("FACTORY_EXECUTE_COMMAND", f"env HOME={home} {EXECUTE}")


def test_the_dashboard_reports_the_opt_ins_of_the_executors_account_not_its_own_home(two_homes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = executor_home(two_homes, board_incidents=f"{BOARD}\nacme/unrelated\n", security_sweep=f"{BOARD}\n", board_targets=f"{BOARD}\n",
                         run_targets="acme/app\n")
    ask_executor(monkeypatch, home)
    told = rollout.executor_optins()
    assert told is not None
    assert told["incident"] == ["acme/board", "acme/unrelated"] and told["security"] == BOARD and told["boards"] == [BOARD]
    assert set(told) == {"incident", "security", "boards", "outcomes_file"}  # names and one path: no token, no other file's text
    assert roles.opted_in("incident", BOARD, told, True) is True
    assert roles.opted_in("security", BOARD, told, True) is True
    assert roles.opted_in("security", BOARD, told, False) is False  # the dashboard's own switch is still needed
    assert not (Path.home() / ".config").exists()  # nothing was read from the dashboard's own home


def test_an_opt_in_without_the_owners_board_targets_authorization_is_not_on(two_homes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = executor_home(two_homes, board_incidents=f"{BOARD}\nacme/unrelated\n", security_sweep="acme/unrelated\n", board_targets=f"{BOARD}\n")
    ask_executor(monkeypatch, home)
    told = rollout.executor_optins()
    assert roles.opted_in("incident", "acme/unrelated", told, True) is False  # opted in, but never authorized: the mint would refuse it
    assert roles.opted_in("security", "acme/unrelated", told, True) is False
    assert roles.opted_in("security", BOARD, told, True) is False  # the file names another Board
    assert roles.opted_in("incident", "", told, True) is False


def test_an_executor_that_cannot_be_asked_leaves_the_decision_to_the_local_files(two_homes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_EXECUTE_COMMAND", "false")
    assert rollout.executor_optins() is None
    assert roles.opted_in("incident", BOARD, None, True) is None
    monkeypatch.setenv("FACTORY_EXECUTE_COMMAND", "echo not-json")
    assert rollout.executor_optins() is None


def test_the_outcome_file_is_the_one_the_executor_writes_in_its_own_account(two_homes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = executor_home(two_homes)
    ask_executor(monkeypatch, home)
    written = home / ".local" / "state" / "factory-execute" / "outcomes.jsonl"
    written.parent.mkdir(parents=True)
    written.write_text(json.dumps({"route": "incident", "outcome": "done"}) + "\nnot json\n")
    told = rollout.executor_optins()
    assert told is not None and Path(told["outcomes_file"]) == written
    assert rollout.outcomes_path() == written
    assert rollout.HostPorts().outcomes() == [{"route": "incident", "outcome": "done"}]


def test_the_outcome_variable_wins_and_the_shared_directory_is_the_fallback(two_homes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_EXECUTE_OUTCOMES", str(two_homes / "x.jsonl"))
    assert rollout.outcomes_path(asked=lambda: {"outcomes_file": "/elsewhere"}) == two_homes / "x.jsonl"
    monkeypatch.delenv("FACTORY_EXECUTE_OUTCOMES")
    assert rollout.outcomes_path(asked=lambda: {"outcomes_file": "/elsewhere/o.jsonl"}) == Path("/elsewhere/o.jsonl")
    fallback = rollout.outcomes_path(asked=lambda: None)
    shared = Path("/var/lib/factory-outcomes/outcomes.jsonl")
    assert fallback == (shared if shared.exists() else Path.home() / ".local" / "state" / "factory-execute" / "outcomes.jsonl")
    assert os.environ.get("FACTORY_EXECUTE_OUTCOMES") is None


def test_a_dashboard_with_no_command_set_asks_the_bridge_on_a_bootstrapped_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FACTORY_EXECUTE_COMMAND", raising=False)
    monkeypatch.setattr(rollout, "INSTALLED_WRAPPER", tmp_path / "missing")
    assert rollout._executor() == [str(Path(rollout.__file__).resolve().parents[2] / "host" / "factory-execute")]  # not bootstrapped: the checkout's copy
    bridge = tmp_path / "factory-exec-run"
    bridge.write_text("#!/bin/sh\n")
    monkeypatch.setattr(rollout, "INSTALLED_WRAPPER", bridge)
    assert rollout._executor() == ["/usr/bin/sudo", "-n", "-u", "factory-exec", str(bridge)]  # the Owner's environment alone crosses to factory-exec
    monkeypatch.setenv("FACTORY_EXECUTE_COMMAND", "echo hi")
    assert rollout._executor() == ["echo", "hi"]  # an explicit command still wins
