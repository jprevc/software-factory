"""The Runs form on the Config tab: the Model setting, read from and written to every repo through the fake GitHub."""

import subprocess
from pathlib import Path
from typing import Any

import pytest
from django.test import Client as WebClient

from core import config, model_setting
from core.github import Client
from tests.fakegithub import FakeGitHub

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
ORIGIN = f"http://{HOST}"
REPOS = ["o/a", "o/b", "o/c"]
DEFAULTS = {s.name: s.default for s in config.SETTINGS}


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


def post(client: WebClient | None = None, **over: object) -> Any:
    return (client or WebClient()).post("/config", DEFAULTS | over, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN)


def save(model: str) -> str:
    r = post(model=model)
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


def test_a_failing_token_script_shows_its_stderr_not_the_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "dashboard-app.json").write_text("{}")
    (tmp_path / "dashboard-app-key.pem").write_text("")
    monkeypatch.setenv("FACTORY_RELAY_CONFIG", str(tmp_path))

    def boom(cmd: list[str], **kw: Any) -> None:
        raise subprocess.CalledProcessError(22, cmd, "", "factory-dashboard-token: looking up the installation failed (HTTP 404): the app is not installed on o.\n")

    monkeypatch.setattr(subprocess, "run", boom)
    html = page()
    assert "the app is not installed on o" in html and "HTTP 404" in html
    assert "host/factory-dashboard-token" not in html and "non-zero exit status" not in html
    assert "<select id=\"model\" name=\"model\" disabled>" in html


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
    assert "dashboard-app-key.pem is missing" in html and "<select id=\"model\" name=\"model\" disabled>" in html
    gh.calls.clear()
    r = post(model="opus", fold_after=3)
    assert r.status_code == 200 and gh.writes == [] and gh.variables == {}
    assert "dashboard-app-key.pem is missing" in r.content.decode() and config.current().fold_after == 3


def test_a_cross_site_post_is_refused(gh: FakeGitHub) -> None:
    r = WebClient().post("/config", DEFAULTS | {"model": "opus"}, HTTP_HOST=HOST, HTTP_ORIGIN="http://evil.example")
    assert r.status_code == 403 and gh.writes == []


def test_the_dashboard_keeps_no_copy(gh: FakeGitHub) -> None:
    from core.models import DisplaySettings

    save("opus")
    row = DisplaySettings.objects.get()
    assert "model" not in {f.name for f in row._meta.fields} and "opus" not in str(row.__dict__)


def test_the_tab_has_one_save_and_one_reset_after_the_last_group(gh: FakeGitHub) -> None:
    html = page()
    assert html.count('type="submit"') == 2 and html.count("<form") == 1
    assert html.index("This browser") < html.index(">Save<") < html.index("Reset to defaults")


def test_saving_an_unchanged_model_makes_no_writes(gh: FakeGitHub) -> None:
    gh.variables = dict.fromkeys(REPOS, "opus")
    assert post(model="opus", fold_after=3).status_code == 200
    assert gh.writes == [] and config.current().fold_after == 3


def test_leaving_mixed_selected_writes_nothing(gh: FakeGitHub) -> None:
    gh.variables = {"o/a": "opus", "o/b": "haiku"}
    assert post(fold_after=3).status_code == 200  # a disabled "Mixed" option is not submitted
    assert gh.writes == []
    assert post(model="sonnet").status_code == 200 and gh.variables == dict.fromkeys(REPOS, "sonnet")


def test_an_invalid_display_setting_saves_nothing(gh: FakeGitHub) -> None:
    client = WebClient()
    r = post(client, model="haiku", fold_after=0, worktrees="1")
    assert r.status_code == 422 and gh.writes == [] and "worktrees" not in r.cookies
    assert not config.DisplaySettings.objects.exists()


def test_save_sets_and_clears_the_cookie_only_on_save(gh: FakeGitHub) -> None:
    client = WebClient()
    assert "worktrees" not in client.get("/config", HTTP_HOST=HOST).cookies
    on = post(client, worktrees="1")
    assert on.cookies["worktrees"].value == "1" and " checked" in on.content.decode()
    client.cookies["worktrees"] = "1"
    off = post(client)
    assert off.cookies["worktrees"]["max-age"] == 0


def test_reset_clears_the_cookie_and_sets_the_model_to_account_default(gh: FakeGitHub) -> None:
    gh.variables = dict.fromkeys(REPOS, "opus")
    client = WebClient()
    client.cookies["worktrees"] = "1"
    post(fold_after=3)
    r = client.post("/config", {"reset": "1"}, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN)
    assert r.cookies["worktrees"]["max-age"] == 0 and gh.variables == {} and config.current().fold_after == 6
    assert all(f"{repo}: saved" in r.content.decode() for repo in REPOS)
    gh.writes.clear()
    WebClient().post("/config", {"reset": "1"}, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN)
    assert gh.writes == []
