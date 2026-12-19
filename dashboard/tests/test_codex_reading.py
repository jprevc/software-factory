import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any


def load() -> Any:  # the script has no .py suffix
    path = Path(__file__).resolve().parents[2] / "host/codex-reading"
    spec = importlib.util.spec_from_loader("codex_reading", importlib.machinery.SourceFileLoader("codex_reading", str(path)))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_windows_are_named_by_length_and_a_missing_one_is_left_out() -> None:
    result = {"rateLimits": {"primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": 1900000000}, "secondary": None}}
    windows = load().windows_from(result)
    assert list(windows) == ["five_hour"] and windows["five_hour"]["utilization"] == 0.25


def test_an_unknown_window_length_is_not_guessed() -> None:
    assert load().windows_from({"rateLimits": {"primary": {"usedPercent": 5, "windowDurationMins": 60}}}) == {}


# Like codex 0.179's app-server: answers initialize at once, the rate limits a moment later, and exits at end of
# input, dropping anything still pending.
STUB = """#!/usr/bin/env python3
import json, sys, threading, time
def answer(m):
    time.sleep(0.3)
    print(json.dumps({"id": m["id"], "result": {"rateLimits": {"primary": {"usedPercent": 40, "windowDurationMins": 300, "resetsAt": 1900000000}}}}), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize":
        print(json.dumps({"id": m["id"], "result": {}}), flush=True)
    elif m.get("method") == "account/rateLimits/read":
        threading.Thread(target=answer, args=(m,), daemon=True).start()
sys.exit(0)
"""


def test_the_input_stays_open_until_the_answer_arrives(tmp_path: Path, monkeypatch: Any) -> None:
    stub = tmp_path / "codex"
    stub.write_text(STUB)
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    result = load().read_limits()
    assert result["rateLimits"]["primary"]["usedPercent"] == 40


def test_no_answer_in_time_gives_nothing(tmp_path: Path, monkeypatch: Any) -> None:
    stub = tmp_path / "codex"
    stub.write_text("#!/bin/sh\nexec sleep 30\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    module = load()
    monkeypatch.setattr(module, "TIMEOUT_S", 1)
    assert module.read_limits() == {}
