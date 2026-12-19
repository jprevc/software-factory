import pytest

from core import advice, policy
from core.models import Advice, Task

pytestmark = pytest.mark.django_db

ITEMS = {"rules": "r1", "skills": "s1", "glossary": "g1", "adrs": "a1", "map": "m1", "decisions": "d1", "ticket": "t1"}


@pytest.fixture
def task() -> Task:
    return Task.objects.create(repo="jprevc/app", number=1, request_id="issue", title="Issue 1")


def setting(value: str) -> None:
    assert policy.change_overrides(policy.Actor(policy.OWNER), "global", "", {"advice": value}).granted


@pytest.mark.parametrize(("requester", "adviser"), [("claude", "codex"), ("codex", "claude")])
def test_either_coordinator_asks_the_other_vendor(task: Task, requester: str, adviser: str) -> None:
    row = advice.request(task, kind="opinion", requester=requester, items=ITEMS)
    assert (row.requester, row.adviser, row.status) == (requester, adviser, "queued")


def test_both_directions_get_the_same_versioned_context(task: Task) -> None:
    a = advice.request(task, kind="critique", requester="claude", items=ITEMS, proposal="plan")
    b = advice.request(task, kind="critique", requester="codex", items=ITEMS, proposal="plan")
    assert a.context_version == b.context_version and a.context == b.context


def test_an_opinion_withholds_the_proposal_and_a_critique_includes_it(task: Task) -> None:
    opinion = advice.request(task, kind="opinion", requester="claude", items=ITEMS, proposal="secret plan")
    critique = advice.request(task, kind="critique", requester="claude", items=ITEMS, proposal="secret plan")
    assert "proposal" not in opinion.context and "secret plan" not in str(opinion.context)
    assert critique.context["proposal"] == "secret plan"


def test_changed_inputs_flag_the_advice_stale_and_the_response_is_kept(task: Task) -> None:
    row = advice.request(task, kind="opinion", requester="claude", items=ITEMS)
    fresh = advice.deliver(row, "looks fine", ITEMS)
    assert not fresh.stale and fresh.response == "looks fine"
    other = advice.request(task, kind="opinion", requester="codex", items=ITEMS)
    late = advice.deliver(other, "ok", {**ITEMS, "adrs": "a2"})
    assert late.stale and "stale" in late.reason and late.response == "ok"


def test_the_owner_judgment_is_stored_apart_from_the_response(task: Task) -> None:
    row = advice.deliver(advice.request(task, kind="opinion", requester="claude", items=ITEMS), "do X", ITEMS)
    with pytest.raises(advice.Refused):
        advice.judge(advice.request(task, kind="opinion", requester="claude", items=ITEMS), "no")
    judged = advice.judge(row, "do Y instead")
    assert (judged.response, judged.owner_judgment) == ("do X", "do Y instead") and judged.judged_at


def test_automatic_is_the_default_and_stays_within_the_budget(task: Task) -> None:
    assert policy.resolve(task).advice == "automatic"
    for _ in range(policy.resolve(task).budget_runs):
        assert advice.request(task, kind="opinion", requester="claude", items=ITEMS).status == "queued"
    over = advice.request(task, kind="opinion", requester="claude", items=ITEMS)
    assert over.status == "refused" and "budget" in over.reason


def test_automatic_respects_the_disclosure_policy(task: Task) -> None:
    row = advice.request(task, kind="opinion", requester="claude", items=ITEMS, disclosable=frozenset({"rules", "ticket"}))
    assert row.status == "refused" and "disclosure" in row.reason


def test_ask_first_waits_for_the_owner(task: Task) -> None:
    setting("ask")
    row = advice.request(task, kind="opinion", requester="claude", items=ITEMS)
    assert row.status == "awaiting_owner"
    assert advice.approve(row).status == "queued"
    with pytest.raises(advice.Refused):
        advice.approve(row)


def test_disabled_skips_optional_advice_but_never_a_formal_review(task: Task) -> None:
    setting("disabled")
    assert advice.request(task, kind="opinion", requester="claude", items=ITEMS).status == "skipped"
    assert advice.request(task, kind="critique", requester="codex", items=ITEMS, proposal="p").status == "skipped"
    assert advice.request(task, kind="review", requester="claude", items=ITEMS, proposal="p").status == "queued"


def test_ask_first_does_not_hold_back_a_formal_review(task: Task) -> None:
    setting("ask")
    assert advice.request(task, kind="review", requester="codex", items=ITEMS, proposal="p").status == "queued"


def test_unavailable_optional_advice_queues_or_proceeds_without(task: Task) -> None:
    row = advice.request(task, kind="opinion", requester="claude", items=ITEMS, available=False)
    assert row.status == "queued" and "unavailable" in row.reason
    assert advice.proceed_without(row).status == "skipped"
    with pytest.raises(advice.Refused):
        advice.deliver(row, "late", ITEMS)


def test_an_unavailable_adviser_makes_a_formal_review_wait(task: Task) -> None:
    row = advice.request(task, kind="review", requester="claude", items=ITEMS, proposal="p", available=False)
    assert row.status == "queued" and "waits" in row.reason
    with pytest.raises(advice.Refused):
        advice.proceed_without(row)
    assert Advice.objects.get(pk=row.pk).status == "queued"


@pytest.mark.parametrize("bad", [{"kind": "poll"}, {"requester": "gpt"}, {"items": {"secrets": "x"}}])
def test_malformed_requests_are_refused(task: Task, bad: dict[str, object]) -> None:
    args: dict[str, object] = {"kind": "opinion", "requester": "claude", "items": ITEMS, **bad}
    with pytest.raises(advice.Refused):
        advice.request(task, **args)  # type: ignore[arg-type]
