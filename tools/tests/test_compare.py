"""compare against a tiny fixture app in a temp git repo. No browser: a stub shooter stands in."""
import socket
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from factory_shots.compare import ShotsError, compare
from factory_shots.publish import publish

SERVE = '''\
import http.server, os, sys
print("serving", sys.argv[1], flush=True)
if os.path.exists("die"):
    print("boom: the fixture app died", flush=True)
    sys.exit(3)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path in ("/", "/healthz") else 404)
        self.end_headers()
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''
SHOTS = '''\
serve = "python3 serve.py {port} {db}"
health = "/healthz"
[pages]
now = "/"
other = "/other"
'''


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.delenv("BASE", raising=False)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "remote.git")
    r = tmp_path / "app"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "remote.git"), str(r)], check=True, capture_output=True)
    (r / "serve.py").write_text(SERVE)
    (r / ".factory").mkdir()
    (r / ".factory" / "shots.toml").write_text(SHOTS)
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    git(r, "push", "-q", "origin", "HEAD:main")
    git(r, "remote", "set-head", "origin", "main")
    monkeypatch.chdir(r)
    return r


def worktrees(repo: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True).stdout
    return out.splitlines()


class Stub:
    """Records what each side was asked for and writes a tiny PNG per page."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str], Path]] = []

    def __call__(self, base_url: str, host_map: str | None, pages: dict[str, str], dest: Path) -> None:
        self.calls.append((base_url, pages, dest))
        dest.mkdir(parents=True, exist_ok=True)
        for name in pages:
            Image.new("RGB", (1200, 100), "red" if dest.name == "before" else "blue").save(dest / f"{name}-desktop-light.png")

    def port(self, i: int) -> int:
        return int(self.calls[i][0].rsplit(":", 1)[1])


def test_shoots_both_sides_and_cleans_up(repo: Path, tmp_path: Path) -> None:
    stub = Stub()
    compare("1", tmp_path / "out", [], shooter=stub, default_port=18600)
    assert [c[2].name for c in stub.calls] == ["before", "after"]
    assert stub.port(0) != stub.port(1)
    sheet = tmp_path / "out" / "cmp" / "now-desktop-light.png"
    with Image.open(sheet) as im:
        assert im.width == 1600 and im.mode == "P"  # (1200 + 24 + 1200) scaled down, 256 colours
    assert len(worktrees(repo)) == 1


def test_taken_ports_are_skipped(repo: Path, tmp_path: Path) -> None:
    held = []
    for _ in range(2):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen()
        held.append(s)
    start = held[0].getsockname()[1]
    try:
        stub = Stub()
        compare("1", tmp_path / "out", ["now"], shooter=stub, default_port=start)
        taken = {s.getsockname()[1] for s in held}
        assert not ({stub.port(0), stub.port(1)} & taken)
        assert stub.calls[0][1] == {"now": "/"}
    finally:
        for s in held:
            s.close()


def test_a_dying_server_fails_with_its_log(repo: Path, tmp_path: Path) -> None:
    (repo / "die").write_text("")  # only the after side has it
    with pytest.raises(ShotsError, match=r"(?s)after server exited.*boom: the fixture app died"):
        compare("1", tmp_path / "out", [], shooter=Stub(), default_port=18700)
    assert len(worktrees(repo)) == 1


def test_unknown_page_lists_known_pages(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(ShotsError, match=r"unknown page nope; known pages: now, other"):
        compare("1", tmp_path / "out", ["nope"], shooter=Stub())
    assert len(worktrees(repo)) == 1


def test_host_runs_one_side_at_a_time_and_fails_on_a_taken_port(repo: Path, tmp_path: Path) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    conf = repo / ".factory" / "shots.toml"
    conf.write_text(f'host = "fixture:{port}"\n' + SHOTS)
    stub = Stub()
    compare("1", tmp_path / "out", [], shooter=stub)
    assert [c[0] for c in stub.calls] == [f"http://fixture:{port}"] * 2
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen()
        with pytest.raises(ShotsError, match="is taken"):
            compare("1", tmp_path / "out2", [], shooter=Stub())
    assert len(worktrees(repo)) == 1


def test_publish_marks_a_new_page(tmp_path: Path) -> None:
    for side, name in (("before", "a.png"), ("after", "a.png"), ("after", "b.png")):
        (tmp_path / side).mkdir(exist_ok=True)
        (tmp_path / side / name).write_bytes(b"")
    table = publish(tmp_path, "https://x/p/", ["a.png", "b.png"])
    assert "| a | ![before a.png](https://x/p/before/a.png) | ![after a.png](https://x/p/after/a.png) |" in table
    assert "| b | new |" in table
    with pytest.raises(ShotsError):
        publish(tmp_path, "u", ["c.png"])
