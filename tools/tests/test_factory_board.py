"""bin/factory-board's pure parts: the caller template and the create-or-repair decisions. No gh."""
import re
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
board = SourceFileLoader("factory_board", str(ROOT / "bin" / "factory-board")).load_module()

PRIVATE = {"private": True}
WANTED = board.render_caller_workflow("me/software-factory")


def test_render_points_board_job_at_the_factory_and_ref():
    out = board.render_caller_workflow("me/software-factory", "v2")
    assert re.findall(r"uses: (\S+)", out) == [
        "me/software-factory/.github/workflows/board.yml@v2",
    ]
    assert "schedule:" not in out and "workflow_dispatch:" not in out
    assert "@FACTORY@" not in out and "@REF@" not in out
    assert "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}" in out


def test_setup_doc_does_not_keep_a_second_copy():
    assert "security-sweep.yml@" not in (ROOT / "docs" / "setup.md").read_text()


@pytest.mark.parametrize("url", [
    "git@github.com:me/software-factory.git", "https://github.com/me/software-factory.git",
    "https://github.com/me/software-factory", "https://x-access-token:t@github.com/me/software-factory/",
])
def test_parse_remote(url):
    assert board.parse_remote(url) == "me/software-factory"


def test_parse_remote_other_host():
    assert board.parse_remote("git@example.com:me/x.git") is None


def test_missing_repo_creates_everything():
    steps = board.decide_init_steps(None, set(), None, WANTED, False)
    assert {what for _, what in steps} == {"created"}
    assert len(steps) == 1 + 3 + 1 + 1


def test_healthy_board_changes_nothing():
    steps = board.decide_init_steps(PRIVATE, set(board.LABELS), WANTED, WANTED, True)
    assert {what for _, what in steps} == {"fine"}


def test_missing_label_and_stale_caller_and_secret_are_repaired():
    steps = dict(board.decide_init_steps(PRIVATE, {"incident", "retro", "other"}, "old", WANTED, False))
    assert steps["label report"] == "repaired"
    assert "label security" not in steps
    assert steps["label incident"] == "fine"
    assert steps[board.WORKFLOW] == "repaired"
    assert steps["secrets"] == "repaired"
    assert steps["repo"] == "fine"


def test_existing_repo_without_workflow_creates_it():
    assert dict(board.decide_init_steps(PRIVATE, set(board.LABELS), None, WANTED, True))[board.WORKFLOW] == "created"


def test_public_repo_is_refused():
    with pytest.raises(board.BoardError, match="public"):
        board.decide_init_steps({"private": False}, set(), None, WANTED, False)
