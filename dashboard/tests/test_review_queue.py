import json
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from pytest_django.fixtures import Settings

from core import review_queue
from core.models import ReviewRequest, ReviewSession

pytestmark = pytest.mark.django_db
PUBLIC, PRIVATE = "jprevc/open", "jprevc/closed"
CLEAN = {"reviewed": True, "findings": []}


@pytest.fixture(autouse=True)
def private_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_PRIVATE_REPOS", PRIVATE)
    monkeypatch.delenv("FACTORY_NOTIFY_URL", raising=False)
    monkeypatch.delenv("FACTORY_NOTIFY_URL_FILE", raising=False)


def make_repo(path: Path, files: dict[str, str]) -> str:
    path.mkdir(parents=True)
    git = lambda *a: subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    for name, text in files.items():
        (path / name).write_text(text)
    git("add", ".")
    git("commit", "-q", "-m", "c")
    return git("rev-parse", "HEAD")


def test_queued_on_a_public_repo_and_not_on_a_private_one() -> None:
    assert review_queue.queue(PUBLIC, 5, "abc1234") is not None
    assert review_queue.queue(PRIVATE, 6, "abc1234") is None
    assert [(r.repo, r.number) for r in review_queue.pending()] == [(PUBLIC, 5)]
    assert review_queue.queue(PUBLIC, 5, "abc1234") == ReviewRequest.objects.get()  # queueing again adds nothing


def test_a_notification_is_sent_once_with_no_measurement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_NOTIFY_URL", "https://ntfy.example/topic")
    old = timezone.now() - timedelta(hours=7)
    review_queue.queue(PUBLIC, 5, "abc1234", now=old)
    review_queue.queue(PUBLIC, 6, "def5678", now=old)
    sent: list[tuple[str, str, str]] = []
    assert review_queue.notify(send=lambda u, t, b, urgent: sent.append((u, t, b))) == 2
    assert review_queue.notify(send=lambda u, t, b, urgent: sent.append((u, t, b))) == 0
    assert "open#5" in sent[0][2] and len(sent) == 2
    text = " ".join(sent[0])
    assert "420" not in text and "min" not in text and " 2 " not in text  # no age, minutes or queue length


def test_a_failed_notification_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_NOTIFY_URL", "https://ntfy.example/topic")
    review_queue.queue(PUBLIC, 5, "abc1234")

    def down(*a: object) -> None:
        raise OSError("offline")
    assert review_queue.notify(send=down) == 0
    assert review_queue.notify(send=lambda *a: None) == 1


def test_two_prs_are_reviewed_in_one_session_with_separate_workspaces_and_verdicts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = make_repo(tmp_path / "src/x/one", {"a.txt": "one"})
    two = make_repo(tmp_path / "src/x/two", {"b.txt": "two"})
    monkeypatch.setenv("FACTORY_REVIEW_SOURCE", f"{tmp_path}/src/{{repo}}")
    a = review_queue.queue("x/one", 1, one)
    b = review_queue.queue("x/two", 2, two)
    assert a and b
    now = timezone.now()
    session, ready, failed = review_queue.start_session(root=tmp_path / "ws", now=now)
    assert not failed and [p.request for p in ready] == [a, b]
    assert ready[0].workspace != ready[1].workspace
    assert (ready[0].workspace / "a.txt").read_text() == "one" and not (ready[0].workspace / "b.txt").exists()
    assert (ready[1].workspace / "b.txt").read_text() == "two"
    with pytest.raises(PermissionError):  # read-only
        (ready[0].workspace / "a.txt").write_text("edit")
    posted: list[tuple[str, int, str]] = []
    post = lambda repo, n, body: posted.append((repo, n, body))  # noqa: E731
    finding = {"severity": "high", "location": "a.txt:1", "rationale": "Bad."}
    assert review_queue.record(a, {"reviewed": True, "findings": [finding]}, post=post) == "findings"
    assert review_queue.record(b, CLEAN, post=post) == "clean"
    assert review_queue.record(b, CLEAN, post=post) == "clean"  # a repeated verdict posts nothing more
    assert [(r, n) for r, n, _ in posted] == [("x/one", 1), ("x/two", 2)]
    assert "a.txt:1: Bad." in posted[0][2] and "no findings" in posted[1][2]
    assert (a.findings, b.findings) == ([finding], [])
    assert not review_queue.pending()
    review_queue.end_session(session, now=now + timedelta(minutes=25))
    assert review_queue.measure().minutes == [25]
    start = review_queue.start_session(root=tmp_path / "ws")  # a new session replaces old workspaces without trouble
    assert start[1] == []


def test_a_push_makes_the_request_stale_and_queues_a_new_one() -> None:
    old = review_queue.queue(PUBLIC, 5, "aaaaaaa")
    new = review_queue.queue(PUBLIC, 5, "bbbbbbb")
    assert old and new
    old.refresh_from_db()
    assert old.status == "stale" and new.status == "pending"
    assert review_queue.pending() == [new]
    with pytest.raises(review_queue.Invalid, match="moved past"):
        review_queue.record(old, CLEAN, post=lambda *a: None)
    assert not review_queue.approved(PUBLIC, 5, "aaaaaaa")
    review_queue.queue(PUBLIC, 9, "ccccccc")
    assert review_queue.stale(PUBLIC, 9, "ddddddd") == 1  # a push seen elsewhere also stales it


def test_no_approval_without_a_verdict() -> None:
    request = review_queue.queue(PUBLIC, 5, "abc1234", now=timezone.now() - timedelta(days=30))
    assert request
    assert review_queue.state(PUBLIC, 5, "abc1234") == "pending" and not review_queue.approved(PUBLIC, 5, "abc1234")
    review_queue.notify()
    review_queue.measure()
    request.refresh_from_db()
    assert request.status == "pending"  # a month later it still waits
    assert review_queue.state(PUBLIC, 5, "other00") == "none"
    review_queue.record(request, CLEAN, post=lambda *a: None)
    assert review_queue.approved(PUBLIC, 5, "abc1234")


def test_a_clean_review_is_told_apart_from_missing_evidence() -> None:
    request = review_queue.queue(PUBLIC, 5, "abc1234")
    assert request
    posted: list[str] = []
    assert review_queue.record(request, {"reviewed": False, "findings": [{"severity": "low", "location": "", "rationale": "could not read"}]}, post=lambda *a: posted.append(a[2])) == "pending"
    assert not posted and request.blocked == 1 and not review_queue.approved(PUBLIC, 5, "abc1234")
    assert review_queue.record(request, CLEAN, post=lambda *a: posted.append(a[2])) == "clean"
    assert review_queue.approved(PUBLIC, 5, "abc1234") and len(posted) == 1


@pytest.mark.parametrize("bad", [[], {"reviewed": True}, {"reviewed": "yes", "findings": []}, {"reviewed": True, "findings": [{"severity": "huge", "location": "", "rationale": "x"}]},
                                 {"reviewed": True, "findings": [{"severity": "low", "rationale": "x"}]}])
def test_a_malformed_verdict_is_refused(bad: object) -> None:
    request = review_queue.queue(PUBLIC, 5, "abc1234")
    assert request
    with pytest.raises(review_queue.Invalid):
        review_queue.record(request, bad, post=lambda *a: None)
    assert review_queue.state(PUBLIC, 5, "abc1234") == "pending"


def test_a_comment_that_failed_to_post_goes_out_on_the_next_record() -> None:
    request = review_queue.queue(PUBLIC, 5, "abc1234")
    assert request

    def down(*a: object) -> None:
        raise OSError("gh down")
    with pytest.raises(OSError):
        review_queue.record(request, CLEAN, post=down)
    posted: list[str] = []
    assert review_queue.record(request, CLEAN, post=lambda *a: posted.append(a[2])) == "clean" and len(posted) == 1


def test_the_schema_file_and_the_severities_agree() -> None:
    schema = json.loads((Path(__file__).parents[2] / "config/review-schema.json").read_text())
    assert tuple(schema["properties"]["findings"]["items"]["properties"]["severity"]["enum"]) == review_queue.SEVERITIES


def test_measurements_are_stored_and_shown_and_in_no_public_output(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_NOTIFY_URL", "https://ntfy.example/topic")
    now = timezone.now()
    review_queue.queue(PUBLIC, 5, "abc1234", now=now - timedelta(minutes=90))
    review_queue.queue(PUBLIC, 6, "def5678", now=now - timedelta(minutes=40))
    m = review_queue.measure(now=now)
    assert m.length == 2 and [age for _, age in m.ages] == [90, 40]
    session = review_queue.start_session(root=Path("/nonexistent-root-for-test"), now=now, fetch=lambda *a: None)[0]
    review_queue.end_session(session, now=now + timedelta(minutes=17))
    assert review_queue.measure(now=now).minutes == [17]
    page = Client().get("/tasks", HTTP_HOST="bosgame:8600").content.decode()
    assert "2 waiting" in page and "waiting 90 min" in page and "17 min" in page
    out: list[str] = []
    review_queue.notify(send=lambda u, t, b, urgent: out.append(f"{t} {b}"))
    request = ReviewRequest.objects.get(number=5)
    review_queue.record(request, CLEAN, post=lambda r, n, body: out.append(body))
    public = " ".join(out)
    assert not any(token in public for token in ("90", "17", "40", "minute", "queue length"))


def test_the_command_queues_lists_and_records(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    call_command("reviews", "queue", PRIVATE, "3", "abc1234")
    call_command("reviews", "queue", PUBLIC, "3", "abc1234")
    call_command("reviews", "list")
    out = capsys.readouterr().out
    assert "private" in out and "queued" in out and f"{PUBLIC}#3" in out
    verdict = tmp_path / "v.json"
    verdict.write_text("{not json")
    from django.core.management.base import CommandError
    with pytest.raises(CommandError):
        call_command("reviews", "record", str(ReviewRequest.objects.get().pk), str(verdict))
    with pytest.raises(CommandError):
        call_command("reviews", "queue", PUBLIC, "x", "abc1234")


def test_a_pr_that_goes_back_to_a_stale_revision_waits_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_NOTIFY_URL", "https://ntfy.example/topic")
    review_queue.queue(PUBLIC, 5, "aaaaaaa")
    review_queue.notify(send=lambda *a: None)
    review_queue.queue(PUBLIC, 5, "bbbbbbb")
    again = review_queue.queue(PUBLIC, 5, "aaaaaaa")
    assert again and again.status == "pending" and again.notified_at is None
    assert ReviewRequest.objects.get(revision="bbbbbbb").status == "stale"


def test_a_recorded_verdict_survives_queueing_the_same_revision_again(capsys: pytest.CaptureFixture[str]) -> None:
    request = review_queue.queue(PUBLIC, 5, "abc1234")
    assert request
    review_queue.record(request, CLEAN, post=lambda *a: None)
    call_command("reviews", "queue", PUBLIC, "5", "abc1234")
    assert "recorded clean" in capsys.readouterr().out


def test_a_session_with_nothing_pending_is_not_kept(tmp_path: Path) -> None:
    _, ready, _ = review_queue.start_session(root=tmp_path)
    assert ready == [] and review_queue.measure().minutes == [] and not ReviewSession.objects.exists()


def test_a_broken_notification_channel_does_not_fail_queueing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_NOTIFY_URL_FILE", "/nonexistent/url")
    review_queue.queue(PUBLIC, 5, "abc1234")
    assert review_queue.notify() == 0
    monkeypatch.delenv("FACTORY_NOTIFY_URL_FILE")
    monkeypatch.setenv("FACTORY_NOTIFY_URL", "https://ntfy.example/topic")

    def bad(*a: object) -> None:
        raise ValueError("unknown url type")
    assert review_queue.notify(send=bad) == 0
