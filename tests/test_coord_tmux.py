"""End-to-end tests for `agrein coord` inside a real, isolated `tmux -L agrein-<hash>` server.

Every test runs tmux with a private ``TMUX_TMPDIR`` and ``HOME`` and kills the server it
created in ``finally``, so no personal tmux server, ``~/.tmux.conf``, or host config is touched.
"""

from collections.abc import Callable, Iterator
import fcntl
import io
import json
import os
from pathlib import Path
import pty
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time

import pytest

from agrein.cli import main as cli_main
from agrein.coord import format_status_left, resolve_tmux_target, tmux_session_name, tmux_socket_name
from agrein.validation import AgReinError

TMUX = shutil.which("tmux")
requires_tmux = pytest.mark.skipif(TMUX is None, reason="tmux is not installed")
_STRIP_PREFIXES = ("AGREIN_", "TMUX", "CLAUDE_", "CODEX_", "AGY_", "ANTIGRAVITY_")


def init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True, env=git_env)
    subprocess.run(
        ["git", "-C", str(path), "commit", "-q", "--allow-empty", "-m", "init"],
        check=True,
        env=git_env,
    )
    return path


def write_executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)


FAKE_HOST = """
import json, os, subprocess, sys, time
from pathlib import Path
HOST = Path(sys.argv[0]).name
CTL = Path({ctl!r})
with open(CTL / "hosts.jsonl", "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{
        "host": HOST,
        "argv": sys.argv[1:],
        "pid": os.getpid(),
        "pane": os.environ.get("TMUX_PANE"),
        "term": os.environ.get("TERM"),
        "managed": os.environ.get("AGREIN_COORD_MANAGED"),
        "generation": os.environ.get("AGREIN_BATON_GENERATION"),
        "workstream": os.environ.get("AGREIN_BATON_WORKSTREAM"),
    }}) + "\\n")
go = CTL / f"{{HOST}}.go"
while not go.exists():
    time.sleep(0.05)
command = json.loads(go.read_text(encoding="utf-8") or "{{}}")
go.unlink()
if command.get("handoff_to"):
    subprocess.run(
        [sys.executable, "-m", "agrein", "handoff", "--to", command["handoff_to"],
         "--workstream", os.environ["AGREIN_BATON_WORKSTREAM"], "--prompt", command["prompt"]],
        check=True,
    )
"""


class TmuxHarness:
    """Isolated tmux socket dir, fake hosts, and helpers for one test."""

    def __init__(self, tmp_path: Path, sock_dir: Path) -> None:
        self.repo = init_git_repo(tmp_path / "demo#repo")
        self.ctl = tmp_path / "ctl"
        self.ctl.mkdir()
        bin_dir = tmp_path / "bin"
        for host in ("agy", "claude", "codex"):
            write_executable(bin_dir / host, FAKE_HOST.format(ctl=str(self.ctl)))
        home = tmp_path / "home"
        home.mkdir()
        self.env = {
            k: v for k, v in os.environ.items() if not k.startswith(_STRIP_PREFIXES)
        }
        self.env.update(
            {
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "TMUX_TMPDIR": str(sock_dir),
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "TERM": "xterm-256color",
            }
        )
        self.state_root = (self.repo / ".git" / "agrein").resolve()
        self.socket = tmux_socket_name(self.state_root)

    def cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli_main(list(argv), stdout=out, stderr=err, env=self.env, cwd=self.repo)
        return code, out.getvalue(), err.getvalue()

    def tmux(self, *args: str) -> subprocess.CompletedProcess[str]:
        assert TMUX is not None
        return subprocess.run(
            [TMUX, "-L", self.socket, *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def hosts(self) -> list[dict[str, object]]:
        log = self.ctl / "hosts.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def release(self, host: str, **command: str) -> None:
        tmp = self.ctl / f".{host}.go.tmp"
        tmp.write_text(json.dumps(command), encoding="utf-8")
        tmp.replace(self.ctl / f"{host}.go")

    def server_running(self) -> bool:
        return self.tmux("list-sessions").returncode == 0


def wait_for(predicate: Callable[[], object], *, what: str, timeout: float = 20.0) -> object:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[TmuxHarness]:
    # Unix socket paths are length-limited; keep the private TMUX_TMPDIR short.
    sock_dir = Path(tempfile.mkdtemp(prefix="agt-", dir="/tmp" if Path("/tmp").is_dir() else None))
    h = TmuxHarness(tmp_path, sock_dir)
    try:
        yield h
    finally:
        h.tmux("kill-server")
        shutil.rmtree(sock_dir, ignore_errors=True)


class PtyClient:
    """Run `agrein attach` on a real pseudo-terminal so tmux can attach and detach."""

    def __init__(self, h: TmuxHarness, *argv: str) -> None:
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 140, 0, 0))

        def make_controlling_tty() -> None:
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        self.master = master
        self.output = bytearray()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "agrein", *argv],
            cwd=h.repo,
            env=h.env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            preexec_fn=make_controlling_tty,
        )
        os.close(slave)
        self.reader = threading.Thread(target=self._drain, daemon=True)
        self.reader.start()

    def _drain(self) -> None:
        while True:
            try:
                chunk = os.read(self.master, 4096)
            except OSError:
                return
            if not chunk:
                return
            self.output.extend(chunk)

    def send(self, data: bytes) -> None:
        os.write(self.master, data)

    def wait(self, timeout: float = 20.0) -> int:
        try:
            return self.proc.wait(timeout=timeout)
        finally:
            self.reader.join(timeout=5)
            os.close(self.master)

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()


def test_missing_tmux_fails_closed_before_recording_a_baton(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    bin_dir = tmp_path / "bin"
    write_executable(bin_dir / "codex", "")
    env = {"PATH": str(bin_dir), "HOME": str(tmp_path)}

    with pytest.raises(AgReinError, match="tmux is required but was not found on PATH"):
        resolve_tmux_target(state_root=tmp_path, workstream="default", env=env, action="coord")

    for argv in (
        ["coord", "--host", "codex", "--no-attach"],
        ["coord", "--host", "codex"],
        ["attach"],
        ["attach", "--print-command"],
    ):
        out, err = io.StringIO(), io.StringIO()
        assert cli_main(argv, stdout=out, stderr=err, env=env, cwd=repo) == 1
        assert "tmux is required" in err.getvalue()
    status_out, status_err = io.StringIO(), io.StringIO()
    assert cli_main(["status", "--json"], stdout=status_out, stderr=status_err, env=env, cwd=repo) == 0
    assert json.loads(status_out.getvalue())["coordinator_batons"] == []


def test_session_names_and_status_text_cannot_break_tmux_targets_or_formats() -> None:
    assert tmux_session_name("default") == "agrein-default"
    dotted = tmux_session_name("a.b:c")
    assert dotted.startswith("agrein-a_b_c-") and "." not in dotted and ":" not in dotted
    assert dotted == tmux_session_name("a.b:c")
    assert dotted != tmux_session_name("a_b_c") == "agrein-a_b_c"
    assert tmux_socket_name(Path("/x/state")) == tmux_socket_name(Path("/x/state"))
    assert tmux_socket_name(Path("/x/state")) != tmux_socket_name(Path("/y/state"))
    rendered = format_status_left(repo="r#(touch pwned)", workstream="w#{pane_id}", generation=3, host="agy")
    assert "r##(touch pwned) · ws:w##{pane_id} · gen:3 · agy" in rendered


@requires_tmux
def test_tmux_conf_symlink_is_refused_without_touching_its_target(harness: TmuxHarness) -> None:
    # Let agrein claim its state root first, then plant the symlink.
    code, _, err = harness.cli("session", "register", "--host", "codex", "--session-id", "s-1", "--role", "workstream-coordinator")
    assert code == 0, err
    victim = harness.repo.parent / "victim.conf"
    victim.write_text("keep me\n", encoding="utf-8")
    (harness.state_root / "tmux.conf").symlink_to(victim)
    code, _, err = harness.cli("coord", "--host", "codex", "--no-attach")
    assert code == 1
    assert "refusing symlink" in err
    assert victim.read_text(encoding="utf-8") == "keep me\n"
    assert not harness.server_running()


@requires_tmux
def test_canned_tmux_status_detach_reattach_handoff_switch_and_clean_exit(
    harness: TmuxHarness,
) -> None:
    h = harness
    ws = "e2e#1.x"
    session = tmux_session_name(ws)
    pane_target = f"={session}:"

    code, out, err = h.cli(
        "coord", "--workstream", ws, "--host", "codex", "--prompt", "Start work", "--no-attach", "--json"
    )
    assert code == 0, err
    started = json.loads(out)
    assert started["tmux"]["socket"] == h.socket
    assert started["tmux"]["session"] == session
    assert started["tmux"]["started"] is True
    conf = h.state_root / "tmux.conf"
    assert conf.is_file() and not conf.is_symlink()

    first = wait_for(lambda: h.hosts(), what="first host launch")
    assert isinstance(first, list)
    codex = first[0]
    assert (codex["host"], codex["argv"], codex["generation"]) == ("codex", ["Start work"], "1")
    assert codex["managed"] == "1" and codex["workstream"] == ws
    assert codex["term"] == "tmux-256color"

    # Isolated server options from the generated config.
    assert h.tmux("show-options", "-gv", "status-position").stdout.strip() == "top"
    assert h.tmux("show-options", "-gv", "prefix").stdout.strip() == "C-]"
    assert h.tmux("show-options", "-gv", "mouse").stdout.strip() == "on"
    assert h.tmux("show-options", "-sv", "extended-keys").stdout.strip() == "on"
    assert h.tmux("show-options", "-gv", "history-limit").stdout.strip() == "50000"
    assert "detach: Ctrl+] d" in h.tmux("show-options", "-gv", "status-right").stdout
    assert h.tmux("show-options", "-gv", "window-status-current-format").stdout.strip() == ""
    assert "C-] send-prefix" in h.tmux("list-keys", "-T", "prefix", "C-]").stdout
    assert "detach-client" in h.tmux("list-keys", "-T", "prefix", "d").stdout

    def status_left() -> str:
        return h.tmux("display-message", "-p", "-t", pane_target, "#{T:status-left}").stdout

    # '#' in repo/workstream renders literally (escaped), never as a tmux format.
    wait_for(lambda: "demo#repo · ws:e2e#1.x · gen:1 · codex" in status_left(), what="gen 1 status")

    # Attach on a real pty from inside an outer tmux (TMUX set), then detach with Ctrl+] d.
    h.env["TMUX"] = "/tmp/outer-tmux-socket,1,0"
    client = PtyClient(h, "attach", "--workstream", ws)
    try:
        wait_for(lambda: h.tmux("list-clients").stdout.strip(), what="client attach")
        client.send(b"\x1d")
        time.sleep(0.2)
        client.send(b"d")
        assert client.wait() == 0
    finally:
        client.kill()
    assert b"tmux session running" in client.output
    assert h.tmux("list-clients").stdout.strip() == ""
    assert h.tmux("has-session", "-t", f"={session}").returncode == 0

    # Detached: codex hands off to agy and exits; the SAME pane launches agy with the prompt.
    h.release("codex", handoff_to="agy", prompt="Successor prompt")
    agy = wait_for(lambda: [x for x in h.hosts() if x["host"] == "agy"], what="agy launch")
    assert isinstance(agy, list)
    assert agy[0]["argv"] == ["-i=Successor prompt"]
    assert agy[0]["generation"] == "2"
    assert agy[0]["pane"] == codex["pane"]
    wait_for(lambda: "demo#repo · ws:e2e#1.x · gen:2 · agy" in status_left(), what="gen 2 status")

    # agy exits without a handoff (like /exit): the loop exits 0 and the session closes.
    h.release("agy")
    wait_for(lambda: h.tmux("has-session", "-t", f"={session}").returncode != 0, what="session end")
    wait_for(lambda: not h.server_running(), what="server exit")

    # `agrein attach` recreates the session from the persisted active baton and resumes agy.
    client = PtyClient(h, "attach", "--workstream", ws)
    try:
        relaunch = wait_for(lambda: h.hosts()[2:], what="agy relaunch on attach")
        assert isinstance(relaunch, list)
        assert (relaunch[0]["host"], relaunch[0]["argv"], relaunch[0]["generation"]) == ("agy", [], "2")
        h.release("agy")
        assert client.wait() == 0
    finally:
        client.kill()
    assert b"tmux session stopped" in client.output
    wait_for(lambda: not h.server_running(), what="no leaked tmux server")


@requires_tmux
def test_force_new_kills_prior_session_and_release_closes_cleanly(harness: TmuxHarness) -> None:
    h = harness
    code, out, err = h.cli("coord", "--host", "codex", "--no-attach", "--json")
    assert code == 0, err
    first = wait_for(lambda: h.hosts(), what="codex launch")
    assert isinstance(first, list)
    old_pid = int(first[0]["pid"])

    code, out, err = h.cli("coord", "--host", "claude", "--force-new", "--no-attach", "--json")
    assert code == 0, err
    assert json.loads(out)["action"] == "override"
    claude = wait_for(lambda: [x for x in h.hosts() if x["host"] == "claude"], what="claude launch")
    assert isinstance(claude, list)
    argv = claude[0]["argv"]
    assert argv[0] == "--session-id" and argv[2:] == ["-n", "agrein coord (default · gen 2)"]
    wait_for(lambda: not _pid_alive(old_pid), what="old host killed")
    assert h.tmux("list-sessions", "-F", "#{session_name}").stdout.split() == ["agrein-default"]

    # Inside the pane, `agrein handoff --release` then exit closes the session cleanly.
    code, _, err = h.cli("handoff", "--release")
    assert code == 0, err
    h.release("claude")
    wait_for(lambda: not h.server_running(), what="server exit after release")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
