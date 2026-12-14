"""factory-shots compare: this worktree against the default branch, each served by the repo's adapter."""
import os
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .shoot import find_chromium, make_sheets, shoot_pages

DEFAULT_PORT = 8600
PORT_TRIES = 100

# (base url, host map or None, pages name -> path, folder to write the screenshots into)
Shooter = Callable[[str, str | None, dict[str, str], Path], None]


class ShotsError(Exception):
    """A failure to report in one line, without a traceback."""


def port_taken(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def free_port(start: int, reserved: set[int]) -> int:
    for port in range(start, start + PORT_TRIES):
        if port not in reserved and not port_taken(port):
            return port
    raise ShotsError(f"no free port in {start}-{start + PORT_TRIES - 1}")


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if r.returncode:
        raise ShotsError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


class Server:
    """A running copy of the app, for the "before" or the "after" side of a comparison.

    The "before" side is the default branch, the "after" side is the working tree being compared.
    Starting it runs the adapter's serve command in that side's checkout, in its own process group
    so that `stop` can end the shell and everything it started.
    """

    def __init__(self, side: str, checkout: Path, serve: str, port: int, db: Path, log: Path, host: str | None):
        self.side, self.port, self.log, self.host = side, port, log, host
        cmd = serve.format(port=port, db=shlex.quote(str(db)))
        with log.open("wb") as fh:
            self.proc = subprocess.Popen(cmd, shell=True, cwd=checkout, stdout=fh, stderr=subprocess.STDOUT,
                                         start_new_session=True)

    def wait_healthy(self, health: str, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{health}")
        if self.host:
            req.add_header("Host", self.host)
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                tail = "\n".join(self.log.read_text(errors="replace").splitlines()[-20:])
                raise ShotsError(f"the {self.side} server exited ({self.proc.returncode}):\n{tail}")
            try:
                with urllib.request.urlopen(req, timeout=2):
                    return
            except (urllib.error.URLError, OSError):
                time.sleep(0.25)
        raise ShotsError(f"the {self.side} server did not answer {health} within {timeout:.0f}s")

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        for _ in range(50):  # children of the shell may outlive it a moment: wait for the port
            if not port_taken(self.port):
                break
            time.sleep(0.1)


def _start_side(servers: list[Server], side: str, checkout: Path, port: int, serve: str, tmp: Path,
                host: str | None) -> Server:
    """Start one side's server on `port`, with its database and log in `tmp`, and add it to `servers` to be stopped."""
    srv = Server(side, checkout, serve, port, tmp / f"{side}.sqlite3", tmp / f"{side}.log", host)
    servers.append(srv)
    return srv


def _shoot_side(srv: Server, checkout: Path, shooter: Shooter, pages: dict[str, str], out: Path,
                host: str | None, state: str | None) -> None:
    """Screenshot the pages of one running side into `out/<side>`, then run the --state script on it, if any.

    With `host` set the browser asks for http://<host> and maps that name to the side's local port.
    The state script runs in the side's checkout and gets FACTORY_SHOTS_HOST_MAP in its environment.
    """
    base_url = f"http://{host}" if host else f"http://127.0.0.1:{srv.port}"
    host_map = f"{host}=127.0.0.1:{srv.port}" if host else None
    dest = out / srv.side
    shooter(base_url, host_map, pages, dest)
    if state:
        dest.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "FACTORY_SHOTS_HOST_MAP": host_map or ""}
        r = subprocess.run([str(Path(state).resolve()), srv.side, base_url, str(dest)], cwd=checkout, env=env)
        if r.returncode:
            raise ShotsError(f"the state script failed on the {srv.side} side ({r.returncode})")


def compare(n: str, out: Path, page_names: list[str], state: str | None = None, shooter: Shooter | None = None,
            default_port: int = DEFAULT_PORT, health_timeout: float = 60) -> None:
    """Screenshot the pages on the default branch (before) and on this worktree (after), and build the sheets.

    Reads the adapter `.factory/shots.toml`. Each side is served from its own checkout: the default branch from a
    temporary git worktree (or `$BASE`, if set). Without `host` both servers run at once on free ports;
    with `host` they take turns on that host's port. Everything temporary is removed, even on failure.
    """
    repo = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
    conf_path = repo / ".factory" / "shots.toml"
    if not conf_path.is_file():
        raise ShotsError(f"{conf_path} not found: see docs/agents/screenshots.md in the software-factory repo")
    conf = tomllib.loads(conf_path.read_text())
    known: dict[str, str] = conf.get("pages", {})
    unknown = [p for p in page_names if p not in known]
    if unknown:
        raise ShotsError(f"unknown page {', '.join(unknown)}; known pages: {', '.join(known)}")
    pages = {p: known[p] for p in page_names or known}
    serve, health, host = conf["serve"], conf.get("health", "/"), conf.get("host")

    if shooter is None:
        chromium = find_chromium()

        def shooter(base_url: str, host_map: str | None, pages: dict[str, str], dest: Path) -> None:
            shoot_pages(base_url, host_map, pages, dest, chromium)

    base = os.environ.get("BASE")
    if not base:
        try:
            base = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        except ShotsError:
            base = "origin/main"
    out = out.resolve()
    tmp = Path(tempfile.mkdtemp(prefix="factory-shots-"))
    servers: list[Server] = []
    worktree = tmp / "base"
    try:
        git(repo, "worktree", "add", "--detach", str(worktree), base)
        print(f"compare #{n}: before = {base}, after = this worktree")
        sides = [("before", worktree), ("after", repo)]
        for side, _ in sides:
            shutil.rmtree(out / side, ignore_errors=True)
            shutil.rmtree(out / "cmp", ignore_errors=True)

        if host:
            # The app only answers to this host:port, so the sides take turns on it.
            port = int(host.rsplit(":", 1)[1]) if ":" in host else 80
            for side, checkout in sides:
                if port_taken(port):
                    raise ShotsError(f"port {port} is taken, and {host} must be served on it")
                srv = _start_side(servers, side, checkout, port, serve, tmp, host)
                srv.wait_healthy(health, health_timeout)
                _shoot_side(srv, checkout, shooter, pages, out, host, state)
                srv.stop()
        else:
            reserved: set[int] = set()
            for side, checkout in sides:
                port = free_port(default_port, reserved)
                reserved.add(port)
                _start_side(servers, side, checkout, port, serve, tmp, host)
            for srv in servers:
                srv.wait_healthy(health, health_timeout)
            for srv, (_, checkout) in zip(servers, sides):
                _shoot_side(srv, checkout, shooter, pages, out, host, state)
        make_sheets(out)
        print(f"shots in {out}/before, {out}/after and {out}/cmp")
    finally:
        for srv in servers:
            srv.stop()
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(worktree)], capture_output=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)
