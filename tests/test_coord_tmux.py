"""End-to-end tests for `agrein coord` inside a real, isolated `tmux -L agrein-<hash>` server.

Every test runs tmux with a private ``TMUX_TMPDIR`` and ``HOME`` and kills the server it
created in ``finally``, so no personal tmux server, ``~/.tmux.conf``, or host config is touched.
"""

from collections.abc import Callable, Iterator
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import pty
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import venv

import pytest

from agrein.cli import main as cli_main
from agrein.config import load_config
from agrein.coord import (
    TMUX_CONF_TEXT,
    format_status_left,
    resolve_tmux_target,
    tmux_session_name,
    tmux_socket_name,
)
from agrein.store import TopologyStore
from agrein.validation import AgReinError

TMUX = shutil.which("tmux")
requires_tmux = pytest.mark.skipif(TMUX is None, reason="tmux is not installed")
requires_procfs = pytest.mark.skipif(
    not Path("/proc/self/cmdline").exists(), reason="reads process argv from Linux /proc"
)
SRC = Path(__file__).resolve().parents[1] / "src"
_STRIP_PREFIXES = ("AGREIN_", "TMUX", "CLAUDE_", "CODEX_", "AGY_", "ANTIGRAVITY_")
# Caller variables the fake hosts report back; nothing else from the environment is recorded.
_RECORDED_ENV = ("FAKE_API_KEY", "BIG_VAR", "SEMI_VAR", "FIRST_ONLY", "SECOND_ONLY", "SHARED")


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
        "ppid": os.getppid(),
        "cwd": os.getcwd(),
        "env": {{k: os.environ[k] for k in {recorded!r} if k in os.environ}},
        "pane": os.environ.get("TMUX_PANE"),
        "term": os.environ.get("TERM"),
        "managed": os.environ.get("AGREIN_COORD_MANAGED"),
        "generation": os.environ.get("AGREIN_BATON_GENERATION"),
        "workstream": os.environ.get("AGREIN_BATON_WORKSTREAM"),
    }}) + "\\n")
print(f"FAKE-HOST {{HOST}} gen={{os.environ.get('AGREIN_BATON_GENERATION')}} ready", flush=True)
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

    def __init__(self, tmp_path: Path, sock_dir: Path, repo_name: str = "demo#repo") -> None:
        self.repo = init_git_repo(tmp_path / repo_name)
        self.ctl = tmp_path / "ctl"
        self.ctl.mkdir()
        bin_dir = tmp_path / "bin"
        for host in ("agy", "claude", "codex"):
            write_executable(
                bin_dir / host, FAKE_HOST.format(ctl=str(self.ctl), recorded=_RECORDED_ENV)
            )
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
        # A host may still be appending its record; only parse completed lines.
        complete = log.read_text(encoding="utf-8").split("\n")[:-1]
        return [json.loads(line) for line in complete]

    def launches(self, host: str) -> list[dict[str, object]]:
        return [record for record in self.hosts() if record["host"] == host]

    def wait_for_launch(self, host: str, *, timeout: float = 20.0) -> dict[str, object]:
        wait_for(lambda: self.launches(host), what=f"{host} launch in tmux", timeout=timeout)
        return self.launches(host)[0]

    def session_names(self) -> list[str]:
        return sorted(self.tmux("list-sessions", "-F", "#{session_name}").stdout.split())

    def release(self, host: str, **command: str) -> None:
        tmp = self.ctl / f".{host}.go.tmp"
        tmp.write_text(json.dumps(command), encoding="utf-8")
        tmp.replace(self.ctl / f"{host}.go")

    def server_running(self) -> bool:
        return self.tmux("list-sessions").returncode == 0

    @property
    def socket_path(self) -> Path:
        return Path(self.env["TMUX_TMPDIR"]) / f"tmux-{os.getuid()}" / self.socket

    def assert_server_cleaned_up(self) -> None:
        """Assert the server is dead, then remove its socket file and assert nothing is left.

        tmux leaves the socket file behind when its server exits. The liveness check must come
        first: once the file is unlinked, `list-sessions` fails even against a live server.
        """
        wait_for(lambda: not self.server_running(), what=f"tmux server {self.socket} to exit")
        self.socket_path.unlink(missing_ok=True)
        assert self.tmux("list-sessions").returncode != 0
        assert not os.path.lexists(self.socket_path)


def status_bar(text: str) -> re.Pattern[bytes]:
    """Match *text* as drawn in the status bar of an attached terminal.

    The coordinator loop also prints `[agrein coord] <text>` into the pane; only the status bar
    has style changes between the badge and the text.
    """
    style = rb"(?:\x1b\(B|\x1b\[[0-9;]*m)+"
    return re.compile(rb"\[agrein coord\] " + style + rb" *" + re.escape(text.encode()))


def wait_for(predicate: Callable[[], object], *, what: str, timeout: float = 20.0) -> object:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture
def make_harness(tmp_path: Path) -> Iterator[Callable[[str], TmuxHarness]]:
    # Unix socket paths are length-limited; keep the private TMUX_TMPDIR short.
    sock_dir = Path(tempfile.mkdtemp(prefix="agt-", dir="/tmp" if Path("/tmp").is_dir() else None))
    created: list[TmuxHarness] = []

    def factory(repo_name: str) -> TmuxHarness:
        created.append(TmuxHarness(tmp_path, sock_dir, repo_name))
        return created[-1]

    try:
        yield factory
    finally:
        leaks: list[str] = []
        for h in created:
            h.tmux("kill-server")
            try:
                h.assert_server_cleaned_up()
            except AssertionError as exc:
                leaks.append(str(exc))
        leaks.extend(f"untracked tmux socket: {path}" for path in sock_dir.glob("tmux-*/*"))
        shutil.rmtree(sock_dir, ignore_errors=True)
        assert leaks == []
        assert not sock_dir.exists()


@pytest.fixture
def harness(make_harness: Callable[[str], TmuxHarness]) -> TmuxHarness:
    return make_harness("demo#repo")


class PtyClient:
    """Run `agrein coord` or `agrein attach` on a real pseudo-terminal so tmux can attach."""

    def __init__(self, h: TmuxHarness, *argv: str) -> None:
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 140, 0, 0))

        def make_controlling_tty() -> None:
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        self.master = master
        self.closed = False
        self.output = bytearray()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "agrein", *argv],
            cwd=h.repo,
            # tmux only sends non-ASCII status text (`·`) to a client with a UTF-8 locale.
            env={**h.env, "LC_ALL": "C.UTF-8"},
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

    def wait_for_output(
        self, needle: bytes | re.Pattern[bytes], *, start: int = 0, timeout: float = 20.0
    ) -> None:
        pattern = needle if isinstance(needle, re.Pattern) else re.compile(re.escape(needle))
        deadline = time.monotonic() + timeout
        while not pattern.search(bytes(self.output[start:])):
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"terminal never showed {needle!r}; exit={self.proc.poll()}, "
                    f"output={bytes(self.output[start:])!r}"
                )
            time.sleep(0.05)

    def _close(self) -> None:
        if not self.closed:
            self.closed = True
            os.close(self.master)

    def wait(self, timeout: float = 20.0) -> int:
        try:
            return self.proc.wait(timeout=timeout)
        finally:
            self.reader.join(timeout=5)
            self._close()

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        self.reader.join(timeout=5)
        self._close()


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
    for state_root in (Path("/x/state"), Path("relative/../state")):
        digest = hashlib.sha256(str(state_root.resolve()).encode()).hexdigest()[:12]
        assert tmux_socket_name(state_root) == f"agrein-{digest}"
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
    for option in ("window-status-format", "window-status-current-format"):
        shown = h.tmux("show-options", "-gv", option)
        assert (shown.returncode, shown.stdout.strip()) == (0, ""), option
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
    h.assert_server_cleaned_up()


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
    h.assert_server_cleaned_up()


# ---------------------------------------------------------------------------
# Sessions sharing one server
# ---------------------------------------------------------------------------


@requires_tmux
def test_second_workstream_starts_while_another_runs_in_the_same_repository(
    harness: TmuxHarness,
) -> None:
    h = harness
    code, _, err = h.cli("coord", "--workstream", "a", "--host", "codex", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("codex")

    code, out, err = h.cli("coord", "--workstream", "b", "--host", "agy", "--no-attach", "--json")
    assert code == 0, err
    assert json.loads(out)["tmux"]["started"] is True
    assert h.session_names() == ["agrein-a", "agrein-b"]
    assert h.wait_for_launch("agy", timeout=10)["workstream"] == "b"


@requires_tmux
def test_session_running_is_false_once_this_workstream_ends_even_if_another_runs(
    harness: TmuxHarness,
) -> None:
    h = harness
    code, _, err = h.cli("coord", "--workstream", "a", "--host", "codex", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("codex")
    TopologyStore(load_config(start_dir=h.repo, env=h.env).roots).start_baton(
        workstream="b", host="agy"
    )
    created = h.tmux("new-session", "-d", "-s", "agrein-b", "--", "sleep", "600")
    assert created.returncode == 0, created.stderr

    client = PtyClient(h, "attach", "--workstream", "b")
    try:
        wait_for(
            lambda: h.tmux("list-clients", "-F", "#{session_name}").stdout.split() == ["agrein-b"],
            what="client attached to agrein-b",
        )
        assert h.tmux("kill-session", "-t", "=agrein-b").returncode == 0
        assert client.wait() == 0
    finally:
        client.kill()
    assert h.session_names() == ["agrein-a"]
    assert b"tmux session stopped" in client.output
    assert b"tmux session running" not in client.output


# ---------------------------------------------------------------------------
# The caller's environment reaches the host without passing through tmux argv
# ---------------------------------------------------------------------------


@requires_tmux
@requires_procfs
def test_caller_secrets_reach_the_host_but_not_the_tmux_server_argv_or_state_dir(
    harness: TmuxHarness,
) -> None:
    h = harness
    canary = "sk-review-canary"
    h.env["FAKE_API_KEY"] = canary

    code, _, err = h.cli("coord", "--host", "codex", "--no-attach")
    assert code == 0, err
    assert h.wait_for_launch("codex")["env"]["FAKE_API_KEY"] == canary

    def argv_contains(pid: str, needle: str) -> bool:
        # Returns a bool so a failure never prints argv, which could hold real caller secrets.
        return needle.encode() in Path(f"/proc/{pid}/cmdline").read_bytes()

    server_pid = h.tmux("display-message", "-p", "#{pid}").stdout.strip()
    # The server forked from the `new-session` client and keeps that argv for its lifetime.
    assert argv_contains(server_pid, "new-session")
    assert not argv_contains(server_pid, canary), "secret value is in the tmux server's argv"
    pane_pid = h.tmux("display-message", "-p", "-t", "=agrein-default:", "#{pane_pid}").stdout.strip()
    assert not argv_contains(pane_pid, canary), "secret value is in the pane process's argv"

    assert list(h.state_root.glob(".coord-env*")) == []
    holding_secret = [
        path for path in h.state_root.rglob("*") if path.is_file() and canary.encode() in path.read_bytes()
    ]
    assert holding_secret == []


@requires_tmux
@pytest.mark.parametrize(
    ("name", "value"),
    [("BIG_VAR", "x" * 20480), ("SEMI_VAR", "abc;")],
    ids=["20KB", "trailing-semicolon"],
)
def test_environment_values_that_tmux_argv_cannot_carry_reach_the_host_intact(
    harness: TmuxHarness, name: str, value: str
) -> None:
    h = harness
    h.env[name] = value
    code, _, err = h.cli("coord", "--host", "codex", "--no-attach")
    assert code == 0, err
    assert h.wait_for_launch("codex", timeout=10)["env"] == {name: value}


@requires_tmux
def test_second_workstream_gets_its_own_callers_environment_not_the_servers(
    harness: TmuxHarness,
) -> None:
    h = harness
    h.env.update({"FIRST_ONLY": "from-a", "SHARED": "a"})
    code, _, err = h.cli("coord", "--workstream", "a", "--host", "codex", "--no-attach")
    assert code == 0, err
    assert h.wait_for_launch("codex")["env"] == {"FIRST_ONLY": "from-a", "SHARED": "a"}

    del h.env["FIRST_ONLY"]
    h.env.update({"SECOND_ONLY": "from-b", "SHARED": "b"})
    code, _, err = h.cli("coord", "--workstream", "b", "--host", "agy", "--no-attach")
    assert code == 0, err
    assert h.wait_for_launch("agy", timeout=10)["env"] == {"SECOND_ONLY": "from-b", "SHARED": "b"}


@requires_tmux
def test_second_workstream_can_import_agrein_from_its_own_callers_pythonpath(
    harness: TmuxHarness, tmp_path: Path
) -> None:
    h = harness
    # Start the server with the generated config and no PYTHONPATH, as another workstream would.
    h.env.pop("PYTHONPATH", None)
    conf = tmp_path / "server.conf"
    conf.write_text(TMUX_CONF_TEXT, encoding="utf-8")
    started = h.tmux("-f", str(conf), "new-session", "-d", "-s", "agrein-a", "--", "sleep", "600")
    assert started.returncode == 0, started.stderr

    # An interpreter with no agrein installed: the pane can only import it through PYTHONPATH,
    # which the already-running server does not have.
    bare = tmp_path / "bare-venv"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(bare)
    proc = subprocess.run(
        [str(bare / "bin" / "python"), "-m", "agrein", "coord",
         "--workstream", "b", "--host", "agy", "--no-attach"],
        cwd=h.repo,
        env={**h.env, "PYTHONPATH": str(SRC)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert h.wait_for_launch("agy", timeout=10)["workstream"] == "b"


# ---------------------------------------------------------------------------
# Repository paths, names, and contents are data
# ---------------------------------------------------------------------------


@requires_tmux
@pytest.mark.parametrize(
    "repo_name",
    ["r5#(touch${IFS}pwned)", "r#[bold]x", "r#{session_name}x", "trailing-semi;", "trailing-semi\\;"],
    ids=["format-job", "style", "format-variable", "trailing-semicolon", "trailing-backslash-semicolon"],
)
def test_host_runs_in_the_exact_repository_directory_whatever_its_name(
    make_harness: Callable[[str], TmuxHarness],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo_name: str,
) -> None:
    # A `#(...)` job runs in the tmux client's cwd; keep anything it creates inside tmp_path.
    monkeypatch.chdir(tmp_path)
    h = make_harness(repo_name)

    code, _, err = h.cli("coord", "--host", "codex", "--no-attach")
    assert code == 0, err
    if "pwned" in repo_name:
        time.sleep(1.5)  # tmux runs `#(...)` jobs asynchronously
        assert list(tmp_path.rglob("pwned")) == [], "the directory name ran as a shell command"
    assert h.wait_for_launch("codex", timeout=10)["cwd"] == str(h.repo)


@requires_tmux
def test_workstream_name_ending_in_a_semicolon_is_not_a_tmux_command_separator(
    harness: TmuxHarness,
) -> None:
    h = harness
    code, _, err = h.cli("coord", "--workstream", "docs;", "--host", "codex", "--no-attach")
    assert code == 0, err
    assert h.wait_for_launch("codex", timeout=10)["workstream"] == "docs;"


@requires_tmux
def test_python_modules_in_the_repository_are_not_imported_by_the_pane(
    harness: TmuxHarness, tmp_path: Path
) -> None:
    h = harness
    marker = tmp_path / "imported-from-repo"
    (h.repo / "json.py").write_text(
        f"open({str(marker)!r}, 'a').write('json.py ran\\n')\nraise ImportError('planted')\n",
        encoding="utf-8",
    )
    code, _, err = h.cli("coord", "--host", "codex", "--no-attach")
    assert code == 0, err
    wait_for(lambda: marker.exists() or h.launches("codex"), what="host launch or planted import")
    assert not marker.exists(), "json.py from the repository was executed by the coordinator pane"
    h.wait_for_launch("codex")


# ---------------------------------------------------------------------------
# Attached terminals
# ---------------------------------------------------------------------------


@requires_tmux
def test_coord_without_no_attach_attaches_this_terminal_to_the_live_host_tui(
    harness: TmuxHarness,
) -> None:
    h = harness
    client = PtyClient(h, "coord", "--host", "codex")
    try:
        client.wait_for_output(b"FAKE-HOST codex gen=1 ready")
        assert h.tmux("list-clients", "-F", "#{session_name}").stdout.split() == ["agrein-default"]
        assert client.proc.poll() is None
        h.release("codex")
        assert client.wait() == 0
    finally:
        client.kill()
    assert b"tmux session stopped" in client.output


@requires_tmux
def test_attached_terminal_follows_a_handoff_to_the_successor_without_detaching(
    harness: TmuxHarness,
) -> None:
    h = harness
    client = PtyClient(h, "coord", "--host", "codex")
    try:
        client.wait_for_output(b"FAKE-HOST codex gen=1 ready")
        client.wait_for_output(status_bar("demo#repo · ws:default · gen:1 · codex"))
        before = h.tmux("list-clients", "-F", "#{client_pid} #{client_tty} #{client_created}").stdout
        assert len(before.splitlines()) == 1
        assert "gen:2".encode() not in client.output
        mark = len(client.output)

        h.release("codex", handoff_to="agy", prompt="Successor prompt")

        client.wait_for_output(b"FAKE-HOST agy gen=2 ready", start=mark)
        client.wait_for_output(status_bar("demo#repo · ws:default · gen:2 · agy"), start=mark)
        assert h.wait_for_launch("agy")["argv"] == ["-i=Successor prompt"]
        assert client.proc.poll() is None
        after = h.tmux("list-clients", "-F", "#{client_pid} #{client_tty} #{client_created}").stdout
        assert after == before

        h.release("agy")
        assert client.wait() == 0
    finally:
        client.kill()


@requires_tmux
def test_attach_from_a_pane_of_the_same_server_strips_tmux_from_the_attach_client(
    harness: TmuxHarness, tmp_path: Path
) -> None:
    """tmux refuses `attach-session` when TMUX is set and the client's tty is one of its panes."""
    assert TMUX is not None
    h = harness
    code, _, err = h.cli("coord", "--host", "codex", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("codex")

    # A `tmux` that records what the attach-session child receives, then runs the real one.
    shim_dir = tmp_path / "shim"
    child_env = tmp_path / "attach-child-env.json"
    write_executable(
        shim_dir / "tmux",
        f"""
import json, os, sys
if "attach-session" in sys.argv:
    with open({str(child_env)!r}, "a", encoding="utf-8") as fh:
        seen = {{k: k in os.environ for k in ("TMUX", "TMUX_PANE")}}
        fh.write(json.dumps(seen) + "\\n")
os.execv({TMUX!r}, ["tmux", *sys.argv[1:]])
""",
    )
    result = tmp_path / "attach-result.json"
    runner = tmp_path / "run-attach"
    write_executable(
        runner,
        f"""
import json, os, subprocess, sys
env = {h.env!r}
env["PATH"] = {str(shim_dir)!r} + os.pathsep + env["PATH"]
env["TMUX"], env["TMUX_PANE"] = os.environ["TMUX"], os.environ["TMUX_PANE"]
proc = subprocess.run(
    [sys.executable, "-m", "agrein", "attach"],
    cwd={str(h.repo)!r}, env=env, stderr=subprocess.PIPE, text=True,
)
tmp = {str(result) + ".tmp"!r}
with open(tmp, "w", encoding="utf-8") as fh:
    json.dump({{"code": proc.returncode, "stderr": proc.stderr,
               "tmux": env["TMUX"], "pane": env["TMUX_PANE"]}}, fh)
os.replace(tmp, {str(result)!r})
""",
    )
    created = h.tmux(
        "new-session", "-d", "-s", "outer", "-P", "-F", "#{pane_id}", "--",
        sys.executable, str(runner),
    )
    assert created.returncode == 0, created.stderr
    pane_id = created.stdout.strip()

    def attached() -> bool:
        clients = h.tmux("list-clients", "-F", "#{session_name}").stdout.split()
        return clients == ["agrein-default"]

    wait_for(lambda: attached() or result.exists(), what="nested attach or its failure")
    assert not result.exists(), result.read_text(encoding="utf-8")
    assert h.tmux("detach-client", "-s", "=agrein-default").returncode == 0
    wait_for(result.exists, what="agrein attach to return after detach")

    outcome = json.loads(result.read_text(encoding="utf-8"))
    assert outcome["code"] == 0, outcome["stderr"]
    # `agrein attach` itself ran with the live server's socket and a real pane of it.
    assert outcome["tmux"].split(",")[0] == str(h.socket_path)
    assert outcome["pane"] == pane_id
    seen = [json.loads(line) for line in child_env.read_text(encoding="utf-8").splitlines()]
    assert seen == [{"TMUX": False, "TMUX_PANE": False}]


@requires_tmux
def test_stale_env_snapshots_of_an_absent_session_are_swept_on_the_next_start(
    harness: TmuxHarness, tmp_path: Path
) -> None:
    h = harness
    code, _, err = h.cli("coord", "--workstream", "a", "--host", "codex", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("codex")

    # Left behind by a pane that was killed before `_coord-run` read its snapshot.
    stale = h.state_root / ".coord-env.agrein-b.killed01.json"
    stale.write_text('{"FAKE_API_KEY": "sk-stale"}', encoding="utf-8")
    other = h.state_root / ".coord-env.agrein-b-2.pending1.json"
    other.write_text("{}", encoding="utf-8")
    victim = tmp_path / "victim.json"
    victim.write_text("{}", encoding="utf-8")
    link = h.state_root / ".coord-env.agrein-b.planted1.json"
    link.symlink_to(victim)

    code, _, err = h.cli("coord", "--workstream", "a", "--no-attach")
    assert code == 0, err
    assert stale.exists(), "re-attaching another workstream must not sweep this one"

    code, _, err = h.cli("coord", "--workstream", "b", "--host", "agy", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("agy")
    assert not stale.exists()
    assert other.exists(), "a snapshot belonging to another session was swept"
    assert link.is_symlink() and victim.read_text(encoding="utf-8") == "{}"


# ---------------------------------------------------------------------------
# Generated config, status text, and targets
# ---------------------------------------------------------------------------


@requires_tmux
def test_generated_config_options_are_in_effect_on_the_isolated_server(
    harness: TmuxHarness,
) -> None:
    h = harness
    code, _, err = h.cli("coord", "--host", "codex", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("codex")

    def option(scope: str, name: str) -> str:
        proc = h.tmux("show-options", scope, name)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    assert "*:RGB" in option("-sv", "terminal-features").splitlines()
    assert option("-sv", "focus-events") == "on"
    assert option("-sv", "set-clipboard") == "on"
    assert option("-sv", "escape-time") == "10"
    assert option("-gwv", "allow-passthrough") == "on"
    assert option("-gv", "prefix") == "C-]"
    bindings = [line.split() for line in h.tmux("list-keys", "-T", "prefix").stdout.splitlines()]
    bound_keys = {words[words.index("prefix") + 1] for words in bindings}
    assert {"C-]", "d"} <= bound_keys
    assert "C-b" not in bound_keys

    # `extended-keys-format` was added in tmux 3.5; 3.4 skips it through `-q`, so there only the
    # generated file can show it. A tmux that knows the option must also report it live.
    conf_lines = (h.state_root / "tmux.conf").read_text(encoding="utf-8").splitlines()
    assert "set -sq extended-keys-format csi-u" in conf_lines
    live = h.tmux("show-options", "-sv", "extended-keys-format")
    if live.returncode == 0 and live.stdout.strip():
        assert live.stdout.strip() == "csi-u"


@requires_tmux
def test_percent_in_repository_and_workstream_names_renders_literally_in_status_bar(
    make_harness: Callable[[str], TmuxHarness],
) -> None:
    h = make_harness("app-100%done")
    ws = "ship-%d"
    code, _, err = h.cli("coord", "--workstream", ws, "--host", "codex", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("codex")
    rendered = h.tmux(
        "display-message", "-p", "-t", f"={tmux_session_name(ws)}:", "#{T:status-left}"
    ).stdout
    assert "app-100%done · ws:ship-%d · gen:1 · codex" in rendered


@requires_tmux
def test_printed_attach_command_cannot_prefix_match_another_workstream(
    harness: TmuxHarness,
) -> None:
    h = harness
    code, out, err = h.cli("coord", "--workstream", "release-ops", "--host", "codex", "--no-attach", "--json")
    assert code == 0, err
    h.wait_for_launch("codex")
    assert json.loads(out)["tmux"]["attach_argv"][-2:] == ["-t", "=agrein-release-ops"]
    # A workstream with a baton but no running session, whose name prefixes the running one.
    TopologyStore(load_config(start_dir=h.repo, env=h.env).roots).start_baton(
        workstream="release", host="agy"
    )

    code, out, err = h.cli("attach", "--workstream", "release", "--print-command", "--json")
    assert code == 0, err
    info = json.loads(out)
    code, text, err = h.cli("attach", "--workstream", "release", "--print-command")
    assert code == 0, err
    for argv in (info["argv"], info["tmux"]["attach_argv"], shlex.split(info["command"]), shlex.split(text)):
        assert argv == ["tmux", "-L", h.socket, "attach-session", "-t", "=agrein-release"]
        # What the printed target selects on the live server: nothing, rather than release-ops.
        assert h.tmux("has-session", "-t", argv[-1]).returncode != 0


# ---------------------------------------------------------------------------
# --force-new
# ---------------------------------------------------------------------------


@requires_tmux
def test_force_new_stops_the_old_loop_before_the_new_baton_is_visible(
    harness: TmuxHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = harness
    code, _, err = h.cli("coord", "--host", "codex", "--no-attach")
    assert code == 0, err
    h.wait_for_launch("codex")

    observed: dict[str, bool] = {}
    real_start_baton = TopologyStore.start_baton

    def start_baton_then_let_the_old_host_exit(self: TopologyStore, **kwargs: object) -> object:
        result = real_start_baton(self, **kwargs)
        # Generation 2 is now committed and visible to any loop that is still running.
        alive = h.tmux("has-session", "-t", "=agrein-default").returncode == 0
        observed["old_session_alive_after_commit"] = alive
        if alive:
            # Widen the race deterministically: the old host exits right now, so a surviving
            # loop gets the time it needs to adopt generation 2 and consume its prompt.
            h.release("codex")
            wait_for(lambda: h.launches("agy"), what="old loop adopting the new baton")
        return result

    monkeypatch.setattr(TopologyStore, "start_baton", start_baton_then_let_the_old_host_exit)
    code, _, err = h.cli("coord", "--host", "agy", "--force-new", "--prompt", "New work", "--no-attach")
    assert code == 0, err

    def launch_in_the_surviving_session() -> dict[str, object] | None:
        pane_pid = h.tmux("display-message", "-p", "-t", "=agrein-default:", "#{pane_pid}").stdout.strip()
        return next((x for x in h.launches("agy") if str(x["ppid"]) == pane_pid), None)

    survivor = wait_for(launch_in_the_surviving_session, what="successor in the surviving session")
    assert isinstance(survivor, dict)
    assert survivor["argv"] == ["-i=New work"], "the pending prompt was consumed by the old loop"
    assert [x["argv"] for x in h.launches("agy")] == [["-i=New work"]]
    assert observed == {"old_session_alive_after_commit": False}


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
