"""The Runs form on the Config tab: the Model setting, read from and written to every repo through the fake GitHub."""

from pathlib import Path

import pytest
from django.test import Client as WebClient

from core import model_setting
from core.github import Client
from tests.fakegithub import FakeGitHub

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
REPOS = ["o/a", "o/b", "o/c"]


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeGitHub:
    fake = FakeGitHub()
    fake.installed = list(REPOS)
    (tmp_path / "dashboard-app.json").write_text("{}")
    (tmp_path / "dashboard-app-key.pem").write_text("")
    monkeypatch.setenv("FACTORY_RELAY_CONFIG", str(tmp_path))
    monkeypatch.setattr(model_setting, "make_client", lambda: Client(fake, "t"))
    return fake


def page() -> str:
    return WebClient().get("/config", HTTP_HOST=HOST).content.decode()


def save(model: str) -> str:
    r = WebClient().post("/config/model", {"model": model}, HTTP_HOST=HOST, HTTP_ORIGIN=f"http://{HOST}")
    assert r.status_code == 200
    return r.content.decode()


def test_all_agreeing(gh: FakeGitHub) -> None:
    gh.variables = dict.fromkeys(REPOS, "sonnet")
    html = page()
    assert '<option value="sonnet" selected>' in html and "Mixed" not in html
    assert "Applies to Runs that start after you save." in html


def test_no_variable_anywhere_is_the_account_default(gh: FakeGitHub) -> None:
    assert '<option value="" selected>Account default' in page()


def test_repos_that_disagree_show_mixed_and_list_the_differing(gh: FakeGitHub) -> None:
    gh.variables = {"o/a": "opus", "o/b": "opus", "o/c": "haiku"}
    html = page()
    assert '<option value="" disabled selected>Mixed' in html
    assert "o/c (Haiku)" in html and "o/a (" not in html


def test_saving_writes_every_repo_and_reports_each(gh: FakeGitHub) -> None:
    gh.variables = {"o/a": "opus"}
    html = save("haiku")
    assert gh.variables == dict.fromkeys(REPOS, "haiku")
    assert all(f"{r}: saved" in html for r in REPOS)
    assert ("POST", "/repos/o/b/actions/variables") in gh.writes  # created where missing
    assert ("PATCH", "/repos/o/a/actions/variables/FACTORY_MODEL") in gh.writes  # updated where present


def test_one_repo_failing_does_not_stop_the_others_and_leaves_mixed(gh: FakeGitHub) -> None:
    gh.refuse_writes = {"o/b"}
    html = save("sonnet")
    assert gh.variables == {"o/a": "sonnet", "o/c": "sonnet"}
    assert "o/a: saved" in html and "o/b: failed, HTTP 403" in html and "o/c: saved" in html
    assert '<option value="" disabled selected>Mixed' in html
    gh.refuse_writes = set()
    assert "o/b: saved" in save("sonnet") and gh.variables == dict.fromkeys(REPOS, "sonnet")


def test_account_default_deletes_the_variable(gh: FakeGitHub) -> None:
    gh.variables = dict.fromkeys(REPOS, "opus")
    html = save("")
    assert gh.variables == {} and all(m == "DELETE" for m, _ in gh.writes) and len(gh.writes) == 3
    assert all(f"{r}: saved" in html for r in REPOS)


def test_missing_app_files_disable_the_form(gh: FakeGitHub, tmp_path: Path) -> None:
    (tmp_path / "dashboard-app-key.pem").unlink()
    html = page()
    assert "dashboard-app-key.pem is missing" in html and "<button type=\"submit\" disabled>Save</button>" in html
    gh.calls.clear()
    r = WebClient().post("/config/model", {"model": "opus"}, HTTP_HOST=HOST, HTTP_ORIGIN=f"http://{HOST}")
    assert r.status_code == 422 and gh.writes == [] and gh.variables == {}


def test_a_cross_site_post_is_refused(gh: FakeGitHub) -> None:
    r = WebClient().post("/config/model", {"model": "opus"}, HTTP_HOST=HOST, HTTP_ORIGIN="http://evil.example")
    assert r.status_code == 403 and gh.writes == []


def test_the_dashboard_keeps_no_copy(gh: FakeGitHub) -> None:
    from core.models import DisplaySettings

    save("opus")
    assert not DisplaySettings.objects.exists()
