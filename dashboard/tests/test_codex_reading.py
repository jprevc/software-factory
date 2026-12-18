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
