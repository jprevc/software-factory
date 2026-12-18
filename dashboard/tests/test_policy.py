import pytest
from django.test import Client as WebClient

from core.models import AuditEntry, SettingsVersion, Task
from core.policy import (
    Actor,
    change_overrides,
    parse_value,
    reconstruct,
    request_child_task,
    resolve,
)

OWNER = Actor("owner")


@pytest.fixture
def task(db: None) -> Task:
    return Task.objects.create(repo="jprevc/app", number=1, request_id="issue", title="T")


def agent_for(task: Task) -> Actor:
    return Actor("agent", task.id)


def test_defaults_come_from_the_role(task: Task) -> None:
    effective = resolve(task)
    assert (effective.tier, effective.minimum_tier, effective.mode, effective.advice) == ("expert", "advanced", "automatic", "automatic")
    assert "create_pr" in effective.permissions and "merge" not in effective.permissions
    assert effective.sources["tier"] == "default"


def test_repo_overrides_global_and_task_overrides_repo(task: Task) -> None:
    change_overrides(OWNER, "global", "", {"priority": 2, "advice": "ask"})
    change_overrides(OWNER, "repo", task.repo, {"priority": 3})
    change_overrides(OWNER, "task", str(task.id), {"budget_runs": 7})
    effective = resolve(task)
    assert (effective.priority, effective.advice, effective.budget_runs) == (3, "ask", 7)
    assert (effective.sources["priority"], effective.sources["advice"], effective.sources["budget_runs"]) == (task.repo, "global", "task")


def test_tier_is_raised_to_the_minimum(task: Task) -> None:
    change_overrides(OWNER, "task", str(task.id), {"tier": "standard", "minimum_tier": "advanced"})
    assert resolve(task).tier == "advanced"


def test_an_agent_may_raise_its_minimum_but_not_lower_it(task: Task) -> None:
    assert change_overrides(agent_for(task), "task", str(task.id), {"minimum_tier": "expert"}).granted
    denied = change_overrides(agent_for(task), "task", str(task.id), {"minimum_tier": "advanced"})
    assert not denied.granted and "only the Owner may lower" in denied.reason
    assert change_overrides(OWNER, "task", str(task.id), {"minimum_tier": "standard"}).granted


def test_an_agent_cannot_override_other_scopes_tasks_or_keys(task: Task) -> None:
    other = Task.objects.create(repo="jprevc/app", number=2, request_id="issue")
    assert not change_overrides(agent_for(task), "global", "", {"priority": 1}).granted
    assert not change_overrides(agent_for(task), "task", str(other.id), {"minimum_tier": "expert"}).granted
    assert not change_overrides(agent_for(task), "task", str(task.id), {"budget_runs": 20}).granted
    assert resolve(task).budget_runs == 3


def test_hard_restrictions_hold_even_for_the_owner(task: Task) -> None:
    assert not change_overrides(OWNER, "task", str(task.id), {"permissions": ["merge"]}).granted
    assert not change_overrides(OWNER, "global", "", {"nonsense": 1}).granted
    with pytest.raises(ValueError):
        parse_value("permissions", "workflow_write")


def test_a_malformed_value_is_denied_and_audited(task: Task) -> None:
    assert not change_overrides(agent_for(task), "task", str(task.id), {"minimum_tier": "bogus"}).granted
    assert AuditEntry.objects.get().granted is False


def test_permissions_only_narrow_and_follow_the_role(task: Task) -> None:
    change_overrides(OWNER, "repo", task.repo, {"permissions": ["read", "experiment", "push_branch"]})
    assert resolve(task).permissions == ("push_branch", "read")  # an implementation Task has no experiment capability


def test_child_cannot_escalate_past_its_parent(task: Task) -> None:
    change_overrides(OWNER, "task", str(task.id), {"permissions": ["read", "run_checks"]})
    denied, none = request_child_task(agent_for(task), task, role="implementation", permissions=["push_branch"])
    assert not denied.granted and none is None and "privilege escalation" in denied.reason
    granted, child = request_child_task(agent_for(task), task, role="implementation")
    assert granted.granted and child is not None
    assert resolve(child).permissions == ("read", "run_checks")  # a handoff to a stronger role stays inside the parent's grant


def test_a_later_parent_narrowing_also_narrows_the_child(task: Task) -> None:
    _, child = request_child_task(agent_for(task), task, role="implementation")
    assert child is not None and "push_branch" in resolve(child).permissions
    change_overrides(OWNER, "task", str(task.id), {"permissions": ["read"]})
    assert resolve(child).permissions == ("read",)


def test_only_the_parents_agent_may_split(task: Task) -> None:
    other = Task.objects.create(repo="jprevc/app", number=2, request_id="issue")
    decision, child = request_child_task(agent_for(other), task, role="review")
    assert not decision.granted and child is None


def test_audit_records_grants_and_denials_without_credentials(task: Task) -> None:
    change_overrides(OWNER, "task", str(task.id), {"priority": 4})
    change_overrides(agent_for(task), "task", str(task.id), {"token": "ghp_secret123"})
    granted, denied = AuditEntry.objects.all()
    assert (granted.actor, granted.granted, granted.scope, granted.scope_key, granted.action) == ("owner", True, "task", str(task.id), "change_settings")
    assert not denied.granted and denied.actor == "agent" and denied.role == "implementation"
    assert "ghp_secret123" not in str(AuditEntry.objects.values()) and denied.detail == {"token": "[redacted]"}


def test_prior_decision_is_reconstructed_after_a_settings_change(task: Task) -> None:
    change_overrides(OWNER, "task", str(task.id), {"minimum_tier": "expert"})
    denied = change_overrides(agent_for(task), "task", str(task.id), {"minimum_tier": "advanced"})
    change_overrides(OWNER, "task", str(task.id), {"minimum_tier": "standard"})
    then, now = reconstruct(denied.entry), resolve(task)
    assert then is not None and then.minimum_tier == "expert" and now.minimum_tier == "standard"
    assert SettingsVersion.objects.count() == 2


def test_the_page_shows_settings_and_the_owner_saves_an_override(task: Task) -> None:
    client = WebClient(HTTP_HOST="bosgame:8600", HTTP_ORIGIN="http://bosgame:8600")
    url = f"/tasks/{task.id}/settings"
    assert "Effective settings" in client.get(url).text
    page = client.post(url, {"scope": "repo", "key": "priority", "value": "2"})
    assert page.status_code == 200 and resolve(task).priority == 2
    bad = client.post(url, {"scope": "repo", "key": "priority", "value": "x"})
    assert bad.status_code == 422 and "Refused" in bad.text
    assert client.post(url, {"scope": "global", "key": "permissions", "value": "merge"}).status_code == 422
