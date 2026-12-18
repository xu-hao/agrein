"""A topology.sqlite3 written by agrein 0.8.0 keeps working for the surviving commands.

tests/fixtures/topology-0.8.0.sql is a dump of a database the 0.8.0 CLI wrote (its header
lists the commands). It still holds the delegation tables and columns that later releases
no longer read or write; those must be left alone, never dropped or required.
"""

import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from agrein.cli import main as cli_main

FIXTURE = Path(__file__).parent / "fixtures" / "topology-0.8.0.sql"
LEGACY_SESSION_COLUMNS = (
    "host", "session_id", "role", "parent_session_id", "route_id", "worker_name", "epic", "ticket",
    "status", "created_at", "updated_at",
)
CURRENT_SESSION_KEYS = {"host", "session_id", "role", "status", "created_at", "updated_at"}
_STRIP_ENV_KEYS = frozenset(
    {
        "CLAUDE_SESSION_ID",
        "CLAUDE_ENV_FILE",
        "CODEX_THREAD_ID",
        "AGY_CONVERSATION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
    }
)


def run_cli(
    argv: list[str], *, cwd: Path, env: dict[str, str] | None = None, stdin_text: str = ""
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    clean_env = {
        k: v for k, v in os.environ.items() if not k.startswith("AGREIN_") and k not in _STRIP_ENV_KEYS
    }
    clean_env.update(env or {})
    code = cli_main(
        argv, stdin=io.StringIO(stdin_text), stdout=out, stderr=err, env=clean_env, cwd=cwd
    )
    return code, out.getvalue(), err.getvalue()


def write_executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture(autouse=True)
def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Hermetic ``tmux``, host shims, and an ``agr`` quota stub ahead of everything on PATH."""
    bin_dir = tmp_path / "_fake_bin"
    write_executable(
        bin_dir / "tmux",
        "import sys\nsys.exit(1 if 'has-session' in sys.argv or 'display-message' in sys.argv else 0)\n",
    )
    for host in ("agy", "claude", "codex"):
        write_executable(bin_dir / host, "")
    snapshot = {
        "format": "agroute-usage-snapshot-v1",
        "evaluated_at": "2026-12-15T10:00:00Z",
        "agents": {
            name: {
                "enabled": True,
                "rate_limited": False,
                "cooldown_until": None,
                "eligible_as_host_native": True,
                "host_native_exclusion_reason": None,
                "session_5h": {"used_pct": used, "reset_at": None},
                "weekly_7d": {"used_pct": used, "reset_at": None},
            }
            for name, used in (("agy", 95.0), ("claude", 10.0), ("codex", 10.0))
        },
        "warnings": [],
    }
    write_executable(bin_dir / "agr", f"import sys\nsys.stdout.write({json.dumps(snapshot)!r})\n")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    return bin_dir


def init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    for argv in (
        ["git", "init", "-b", "main", str(path)],
        ["git", "-C", str(path), "commit", "--allow-empty", "-m", "init"],
    ):
        subprocess.run(argv, check=True, capture_output=True, env=git_env)
    return path


@pytest.fixture
def legacy(tmp_path: Path) -> tuple[Path, Path]:
    """A project whose state directory holds the database written by 0.8.0."""
    repo = init_git_repo(tmp_path / "repo")
    # Claiming the state directory is the current CLI's job; only the database is replaced.
    code, out, err = run_cli(
        ["session", "register", "--host", "codex", "--session-id", "claim", "--role", "reviewer", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    code, out, err = run_cli(["paths", "--json"], cwd=repo)
    assert code == 0, err
    state = Path(json.loads(out)["state_root"])
    for suffix in ("", "-wal", "-shm"):
        (state / f"topology.sqlite3{suffix}").unlink(missing_ok=True)
    with sqlite3.connect(state / "topology.sqlite3") as conn:
        conn.executescript(FIXTURE.read_text(encoding="utf-8"))
    conn.close()
    return repo, state


def state_files(state: Path) -> dict[str, bytes]:
    return {str(p.relative_to(state)): p.read_bytes() for p in sorted(state.rglob("*")) if p.is_file()}


def table_rows(state: Path, sql: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(state / "topology.sqlite3")
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_fixture_is_a_0_8_0_database() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(FIXTURE.read_text(encoding="utf-8"))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"sessions", "epics", "planned_dispatches", "coordinator_baton", "coordinator_handoffs"} <= tables
    columns = tuple(r[1] for r in conn.execute("PRAGMA table_info(sessions)"))
    assert columns == LEGACY_SESSION_COLUMNS
    assert conn.execute("SELECT count(*) FROM planned_dispatches").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM epics").fetchone()[0] == 2


def test_read_only_commands_report_the_legacy_state_without_writing(legacy: tuple[Path, Path]) -> None:
    repo, state = legacy
    before = state_files(state)

    code, out, err = run_cli(["status", "--json"], cwd=repo)
    assert code == 0, err
    status = json.loads(out)
    assert status["format"] == "agrein-status-v2"
    assert set(status) == {
        "format", "capture_root", "state_root", "active_sessions", "historical_sessions",
        "coordinator_batons",
    }
    assert [s["session_id"] for s in status["active_sessions"]] == [
        "legacy-coord", "legacy-epic", "legacy-leaf",
    ]
    assert [s["session_id"] for s in status["historical_sessions"]] == ["legacy-reviewer"]
    for session in (*status["active_sessions"], *status["historical_sessions"]):
        assert set(session) == CURRENT_SESSION_KEYS
    assert status["historical_sessions"][0]["status"] == "completed"
    [baton] = status["coordinator_batons"]
    assert (baton["workstream"], baton["generation"], baton["host"], baton["status"]) == (
        "default", 2, "agy", "pending_launch",
    )
    assert baton["pending_prompt"] == "Continue coordinating."

    code, text, err = run_cli(["status"], cwd=repo)
    assert code == 0, err
    assert "active_sessions (3):" in text
    assert "default gen=2 host=agy status=pending_launch" in text

    code, out, err = run_cli(
        ["session", "show", "--host", "codex", "--session-id", "legacy-leaf", "--json"], cwd=repo
    )
    assert code == 0, err
    assert json.loads(out) == {
        "host": "codex",
        "session_id": "legacy-leaf",
        "role": "leaf-worker",
        "status": "active",
        "created_at": "2026-12-10T09:02:00Z",
        "updated_at": "2026-12-10T09:02:00Z",
    }
    for argv in (["config", "show"], ["paths"]):
        assert run_cli(argv, cwd=repo)[0] == 0
    code, out, err = run_cli(
        ["handoff", "--check", "--now", "2026-12-15T10:05:00Z", "--json"],
        cwd=repo,
        env={"AGREIN_HOST": "agy", "AGREIN_SESSION_ID": "legacy-coord"},
    )
    assert code == 0, err
    check = json.loads(out)
    assert (check["generation"], check["baton_status"], check["active_host"]) == (2, "pending_launch", "agy")
    assert check["last_handoff_at"] == "2026-12-10T09:20:00Z"
    assert (check["decision"], check["recommended_target"]) == ("handoff_recommended", "claude")

    assert state_files(state) == before


def test_coordinator_continuity_works_on_the_legacy_state(legacy: tuple[Path, Path]) -> None:
    repo, state = legacy

    code, out, err = run_cli(["coord", "--no-attach", "--json"], cwd=repo)
    assert code == 0, err
    reattached = json.loads(out)
    assert reattached["action"] == "reattach"
    assert reattached["baton"]["generation"] == 2
    assert reattached["baton"]["host"] == "agy"

    # The legacy coordinator session (an agy row written by 0.8.0) is still recognized
    # as the baton holder and released by the handoff.
    code, out, err = run_cli(
        ["handoff", "--to", "codex", "--prompt", "Take over.", "--json"],
        cwd=repo,
        env={"AGREIN_HOST": "agy", "AGREIN_SESSION_ID": "legacy-coord"},
    )
    assert code == 0, err
    handed = json.loads(out)
    assert handed["baton"]["generation"] == 3
    assert handed["baton"]["host"] == "codex"
    assert handed["released_sessions"] == ["agy:legacy-coord"]
    assert table_rows(
        state, "SELECT status FROM sessions WHERE session_id = 'legacy-coord'"
    ) == [("released",)]

    code, out, err = run_cli(["handoff", "--release", "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["baton"]["status"] == "released"
    assert table_rows(state, "SELECT count(*) FROM coordinator_handoffs") == [(3,)]


def test_writes_keep_the_legacy_tables_and_columns(legacy: tuple[Path, Path]) -> None:
    repo, state = legacy
    legacy_rows = table_rows(
        state, "SELECT * FROM sessions WHERE session_id IN ('legacy-epic', 'legacy-leaf') ORDER BY session_id"
    )
    dispatch_rows = table_rows(state, "SELECT * FROM planned_dispatches")
    epic_rows = table_rows(state, "SELECT * FROM epics ORDER BY epic")
    assert len(dispatch_rows) == 1 and len(epic_rows) == 2

    # Registering a new session and re-registering a legacy one both work.
    code, out, err = run_cli(
        ["session", "register", "--host", "claude", "--session-id", "new-coord",
         "--role", "workstream-coordinator", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    assert set(json.loads(out)) == CURRENT_SESSION_KEYS
    code, out, err = run_cli(
        ["session", "register", "--host", "codex", "--session-id", "legacy-reviewer",
         "--role", "reviewer", "--now", "2026-12-15T09:00:00Z", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    assert json.loads(out)["created_at"] == "2026-12-10T09:03:00Z"

    # Session hooks work for a session 0.8.0 registered, keep its role, and never reach for
    # the ownership columns.
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "codex"],
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "legacy-leaf", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=leaf-worker"
    for sid, host in (("legacy-leaf", "codex"), ("legacy-epic", "claude")):
        code, out, err = run_cli(
            ["session", "release", "--host", host, "--session-id", sid, "--json"], cwd=repo
        )
        assert code == 0, err
        assert json.loads(out)["status"] == "released"

    # Nothing but the touched session status changed: legacy columns, dispatches, and epics are intact.
    assert table_rows(state, "SELECT * FROM planned_dispatches") == dispatch_rows
    assert table_rows(state, "SELECT * FROM epics ORDER BY epic") == epic_rows
    after = table_rows(
        state,
        "SELECT host, session_id, role, parent_session_id, route_id, worker_name, epic, ticket "
        "FROM sessions WHERE session_id IN ('legacy-epic', 'legacy-leaf') ORDER BY session_id",
    )
    assert after == [row[:8] for row in legacy_rows]
    assert table_rows(state, "PRAGMA integrity_check") == [("ok",)]
