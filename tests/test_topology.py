"""Behavioral tests for worktree-shared state, `agrein.toml`, sessions, and status."""

import io
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event, Thread

import pytest

from agrein import state as state_module, validation
from agrein.cli import main as cli_main
from agrein.config import load_config
from agrein.store import TopologyStore
from agrein.validation import AgReinError

def run_cli(
    argv: list[str],
    *,
    cwd: Path,
    stdin_text: str = "",
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Invoke ``agrein.cli.main`` in-process with isolated streams and environment."""
    out = io.StringIO()
    err = io.StringIO()
    clean_env = {
        k: v for k, v in os.environ.items() if not k.startswith("AGREIN_")
        and k not in ("CLAUDE_SESSION_ID", "CODEX_THREAD_ID", "AGY_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID")
    }
    if env:
        clean_env.update(env)
    code = cli_main(
        argv,
        stdin=io.StringIO(stdin_text),
        stdout=out,
        stderr=err,
        env=clean_env,
        cwd=cwd,
    )
    return code, out.getvalue(), err.getvalue()


def init_git_repo(path: Path) -> Path:
    """Create a real isolated Git repository with one commit."""
    path.mkdir(parents=True, exist_ok=True)
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True, capture_output=True, env=git_env)
    (path / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True, capture_output=True, env=git_env)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "init"], check=True, capture_output=True, env=git_env)
    return path

def register_args(session_id: str = "s1") -> list[str]:
    """A write command; it claims and opens the state store."""
    return [
        "session", "register", "--host", "codex", "--session-id", session_id,
        "--role", "workstream-coordinator",
    ]


def subprocess_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("AGREIN_")
            and key not in ("CLAUDE_SESSION_ID", "CODEX_THREAD_ID", "AGY_CONVERSATION_ID",
                            "ANTIGRAVITY_CONVERSATION_ID")}


# Waits for the barrier file, so every interpreter has started before any of them touches the store.
_BARRIER_RUNNER = (
    "import pathlib, sys, time\n"
    "go = pathlib.Path(sys.argv[1])\n"
    "while not go.exists():\n"
    "    time.sleep(0.005)\n"
    "from agrein.cli import main\n"
    "sys.exit(main(sys.argv[2:]))\n"
)


def concurrent_registers(
    barrier: Path, jobs: list[tuple[Path, Path, str]]
) -> list[tuple[int, str, str]]:
    """Register one session per job from separate processes released together."""
    processes = []
    try:
        for repo, state, session_id in jobs:
            processes.append(subprocess.Popen(
                [sys.executable, "-c", _BARRIER_RUNNER, str(barrier),
                 *register_args(session_id), "--state-dir", str(state)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=repo, env=subprocess_env(), text=True,
            ))
        barrier.touch()
        results = []
        for proc in processes:
            out, err = proc.communicate(timeout=30)
            results.append((proc.returncode, out, err))
        return results
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


# ---------------------------------------------------------------------------
# 1. Worktree state discovery, isolation, symlink safety, and foreign stores
# ---------------------------------------------------------------------------


def test_git_worktrees_share_git_common_dir_state(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    wt = tmp_path / "repo-wt"
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", str(wt), "-b", "feature-1"],
        check=True,
        capture_output=True,
    )

    code_a, out_a, err_a = run_cli(["paths", "--json"], cwd=repo)
    assert code_a == 0, err_a
    paths_a = json.loads(out_a)

    code_b, out_b, err_b = run_cli(["paths", "--json"], cwd=wt)
    assert code_b == 0, err_b
    paths_b = json.loads(out_b)

    assert Path(paths_a["capture_root"]) == repo.resolve()
    assert Path(paths_b["capture_root"]) == wt.resolve()
    assert Path(paths_a["state_root"]) == (repo / ".git" / "agrein").resolve()
    assert paths_a["state_root"] == paths_b["state_root"]
    assert paths_a["identity_path"] == paths_b["identity_path"]
    # Read-only commands must not create files before first write.
    assert paths_a["store_exists"] is False
    assert not (repo / ".git" / "agrein").exists()
    assert not (repo / ".git" / "agrein-project.json").exists()

    # Register from linked worktree and observe from primary checkout.
    code, out, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "agy",
            "--session-id",
            "wt-sess",
            "--role",
            "workstream-coordinator",
            "--now",
            "2026-12-15T08:00:00Z",
            "--json",
        ],
        cwd=wt,
    )
    assert code == 0, err
    assert json.loads(out)["role"] == "workstream-coordinator"

    code_s, out_s, err_s = run_cli(["status", "--json"], cwd=repo)
    assert code_s == 0, err_s
    status = json.loads(out_s)
    assert status["format"] == "agrein-status-v2"
    assert [s["session_id"] for s in status["active_sessions"]] == ["wt-sess"]

    # Verify WAL journal mode is active on the SQLite database.
    db_path = Path(paths_a["database_path"])
    with sqlite3.connect(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"


def test_non_git_directory_uses_local_dot_agrein_without_polluting_on_readonly(tmp_path: Path) -> None:
    proj = tmp_path / "plain"
    proj.mkdir()

    code, out, err = run_cli(["paths", "--json"], cwd=proj)
    assert code == 0, err
    paths = json.loads(out)
    assert Path(paths["capture_root"]) == proj.resolve()
    assert Path(paths["state_root"]) == (proj / ".agrein").resolve()
    assert Path(paths["identity_path"]) == (proj / ".agrein" / "agrein-project.json").resolve()
    assert not (proj / ".agrein").exists()

    code, out, err = run_cli(["status", "--json"], cwd=proj)
    assert code == 0, err
    assert json.loads(out)["active_sessions"] == []
    assert not (proj / ".agrein").exists()


def test_state_dir_precedence_and_flag_positions(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    cfg_state = tmp_path / "cfg-state"
    env_state = tmp_path / "env-state"
    cli_state = tmp_path / "cli-state"
    (repo / "agrein.toml").write_text(f'state_dir = "{cfg_state}"\n', encoding="utf-8")

    # Config state_dir applies when env and CLI are unset.
    code, out, err = run_cli(["paths", "--json"], cwd=repo)
    assert code == 0, err
    assert Path(json.loads(out)["state_root"]) == cfg_state.resolve()

    # Env overrides config.
    code, out, err = run_cli(["paths", "--json"], cwd=repo, env={"AGREIN_STATE_DIR": str(env_state)})
    assert code == 0, err
    assert Path(json.loads(out)["state_root"]) == env_state.resolve()

    # CLI --state-dir overrides env, both before and after the subcommand.
    for argv in (
        ["--state-dir", str(cli_state), "--json", "paths"],
        ["paths", "--state-dir", str(cli_state), "--json"],
    ):
        code, out, err = run_cli(argv, cwd=repo, env={"AGREIN_STATE_DIR": str(env_state)})
        assert code == 0, err
        assert Path(json.loads(out)["state_root"]) == cli_state.resolve()


def test_foreign_project_store_is_rejected(tmp_path: Path) -> None:
    repo_a = init_git_repo(tmp_path / "repo-a")
    repo_b = init_git_repo(tmp_path / "repo-b")
    plain_c = tmp_path / "plain-c"
    plain_c.mkdir()
    shared_state = tmp_path / "shared-state"

    code, _, err = run_cli([*register_args("a-1"), "--state-dir", str(shared_state)], cwd=repo_a)
    assert code == 0, err

    # Another Git repo must be refused on both read and write.
    for argv in (
        ["status", "--state-dir", str(shared_state), "--json"],
        [*register_args("b-1"), "--state-dir", str(shared_state)],
    ):
        code, _, err = run_cli(argv, cwd=repo_b)
        assert code == 1
        assert "another project" in err

    # A non-Git directory must also be refused.
    code, _, err = run_cli(["status", "--state-dir", str(shared_state)], cwd=plain_c)
    assert code == 1
    assert "another project" in err


def test_refuses_symlinks_unrelated_dirs_unclaimed_db_and_containing_root(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # 1. Symlinked --state-dir (both existing target and dangling target).
    real_dir = tmp_path / "real-store"
    real_dir.mkdir()
    sym_dir = tmp_path / "sym-store"
    sym_dir.symlink_to(real_dir)
    code, _, err = run_cli(["paths", "--state-dir", str(sym_dir)], cwd=repo)
    assert code == 1
    assert "symlink" in err

    dangling = tmp_path / "dangling-store"
    dangling.symlink_to(tmp_path / "does-not-exist")
    code, _, err = run_cli(["paths", "--state-dir", str(dangling)], cwd=repo)
    assert code == 1
    assert "symlink" in err

    # 2. Unrelated non-empty directory.
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "notes.txt").write_text("keep me\n", encoding="utf-8")
    code, _, err = run_cli([*register_args(), "--state-dir", str(unrelated)], cwd=repo)
    assert code == 1
    assert "unrelated" in err
    assert not (unrelated / "store.json").exists()

    # 3. Unclaimed topology.sqlite3 without store.json.
    unclaimed = tmp_path / "unclaimed"
    unclaimed.mkdir()
    (unclaimed / "topology.sqlite3").write_bytes(b"")
    code, _, err = run_cli(["status", "--state-dir", str(unclaimed)], cwd=repo)
    assert code == 1
    assert "unclaimed" in err

    # 4. State dir equal to or containing capture_root.
    code, _, err = run_cli(["paths", "--state-dir", str(repo)], cwd=repo)
    assert code == 1
    assert "capture root" in err
    code, _, err = run_cli(["paths", "--state-dir", str(tmp_path)], cwd=repo)
    assert code == 1
    assert "capture root" in err

    # 5. Symlinked SQLite DB and WAL sidecar inside a claimed store.
    claimed = tmp_path / "claimed"
    code, _, err = run_cli([*register_args(), "--state-dir", str(claimed)], cwd=repo)
    assert code == 0, err
    wal_target = tmp_path / "fake-wal"
    wal_target.write_bytes(b"")
    wal_path = claimed / "topology.sqlite3-wal"
    if wal_path.exists():
        wal_path.unlink()
    wal_path.symlink_to(wal_target)
    code, _, err = run_cli(["status", "--state-dir", str(claimed)], cwd=repo)
    assert code == 1
    assert "symlink" in err
    wal_path.unlink()

    db_backup = tmp_path / "db-backup.sqlite3"
    (claimed / "topology.sqlite3").rename(db_backup)
    (claimed / "topology.sqlite3").symlink_to(db_backup)
    code, _, err = run_cli(["status", "--state-dir", str(claimed)], cwd=repo)
    assert code == 1
    assert "symlink" in err

# ---------------------------------------------------------------------------
# 2. Configuration and removed commands
# ---------------------------------------------------------------------------


def test_config_loading_and_strict_validation(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # Defaults when no agrein.toml exists.
    code, out, err = run_cli(["config", "show", "--json"], cwd=repo)
    assert code == 0, err
    defaults = json.loads(out)
    assert defaults["format"] == "agrein-config-v2"
    assert defaults["config_path"] is None
    assert set(defaults) == {"format", "config_path", "capture_root", "state_root", "state_dir", "coord"}

    # Valid agrein.toml with a relative state_dir and [coord] overrides.
    cfg_path = repo / "agrein.toml"
    cfg_path.write_text(
        'state_dir = "../custom-agrein-state"\n'
        "\n"
        "[coord]\n"
        'host_priority = ["codex", "claude"]\n'
        "low_headroom_pct = 5\n",
        encoding="utf-8",
    )
    code, out, err = run_cli(["config", "show", "--json"], cwd=repo)
    assert code == 0, err
    loaded = json.loads(out)
    assert Path(loaded["config_path"]) == cfg_path.resolve()
    assert Path(loaded["state_root"]) == (tmp_path / "custom-agrein-state").resolve()
    assert loaded["coord"]["host_priority"] == ["codex", "claude"]
    assert loaded["coord"]["low_headroom_pct"] == 5.0

    # Text output works too.
    code, text_out, err = run_cli(["config", "show"], cwd=repo)
    assert code == 0, err
    assert "host_priority = codex, claude" in text_out
    assert "policy" not in text_out and "profiles" not in text_out

    # Invalid configs must fail closed.
    bad_configs = [
        ("unknown_top = 1\n", "unknown top-level"),
        ("[coord]\nunknown_flag = true\n", "unknown \\[coord\\]"),
        ("not valid toml = = =\n", "invalid TOML"),
    ]
    for content, expected_msg in bad_configs:
        bad_file = tmp_path / "bad.toml"
        bad_file.write_text(content, encoding="utf-8")
        with pytest.raises(AgReinError, match=expected_msg):
            load_config(start_dir=repo, config_path=bad_file, env={})

    # Missing explicit --config fails closed.
    code, _, err = run_cli(["config", "show", "--config", str(tmp_path / "nope.toml")], cwd=repo)
    assert code == 1
    assert "file not found" in err


@pytest.mark.parametrize(
    "content,tables",
    [
        ("[policy]\nforbid_duplicate_ownership = true\n", "[policy]"),
        ('[profiles]\nepic_coordinator = "coordinator"\n', "[profiles]"),
        ('state_dir = "x"\n[policy]\nrequire_routed_spawns = false\n[profiles]\nreviewer = "r"\n', "[policy] and [profiles]"),
    ],
    ids=["policy", "profiles", "both"],
)
def test_removed_policy_and_profiles_tables_are_refused_naming_the_removal(
    tmp_path: Path, content: str, tables: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    config = repo / "agrein.toml"
    config.write_text(content, encoding="utf-8")

    for argv in (["config", "show"], ["paths"], ["status"], register_args()):
        code, out, err = run_cli(argv, cwd=repo)
        assert code == 1, argv
        assert out == ""
        assert f"agrein.toml still has removed settings ({tables})" in err
        assert f"Delete {tables} from the file." in err
    assert not (repo / ".git" / "agrein").exists()

    # Hooks never block a session on a configuration error; they stay silent and write nothing.
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "removed-tables", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert not (repo / ".git" / "agrein").exists()

    # Deleting the tables is the whole migration.
    config.write_text("[coord]\nlow_headroom_pct = 5\n", encoding="utf-8")
    code, out, err = run_cli(["config", "show", "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["coord"]["low_headroom_pct"] == 5.0


@pytest.mark.parametrize(
    "argv,removed",
    [
        (["pre-plan"], "`agrein pre-plan` was removed"),
        (["--json", "pre-plan"], "`agrein pre-plan` was removed"),
        (["epic", "list", "--json"], "`agrein epic` was removed"),
        (["epic", "register", "#58", "--single-ticket"], "`agrein epic` was removed"),
        (["dispatch", "release", "--route-id", "route-1"], "`agrein dispatch` was removed"),
    ],
)
def test_removed_commands_fail_with_a_message_naming_the_removal(
    tmp_path: Path, argv: list[str], removed: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, out, err = run_cli(
        argv, cwd=repo, stdin_text='{"format": "agroute-pre-plan-v1", "tool_name": "Bash"}'
    )
    assert code == 1
    assert out == ""
    assert removed in err
    for argparse_wording in ("usage:", "unrecognized arguments", "invalid choice"):
        assert argparse_wording not in err
    assert not (repo / ".git" / "agrein").exists()


@pytest.mark.parametrize(
    "argv,removed",
    [
        (["pre-plan", "--help"], "`agrein pre-plan` was removed"),
        (["pre-plan", "-h"], "`agrein pre-plan` was removed"),
        (["--json", "pre-plan", "--help"], "`agrein pre-plan` was removed"),
        (["epic", "--help"], "`agrein epic` was removed"),
        (["epic", "register", "--help"], "`agrein epic` was removed"),
        (["dispatch", "release", "-h"], "`agrein dispatch` was removed"),
    ],
)
def test_help_of_removed_commands_shows_the_removal(tmp_path: Path, argv: list[str], removed: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, out, err = run_cli(argv, cwd=repo)
    assert code == 0
    assert err == ""
    assert removed in out
    for generic_usage in ("usage:", "options:", "--config"):
        assert generic_usage not in out
    assert not (repo / ".git" / "agrein").exists()

    # Unknown arguments of a live command still fail as before.
    assert run_cli(["status", "--help-me"], cwd=repo)[0] == 2


def test_removed_commands_are_not_listed_in_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["--help"]) == 0
    assert cli_main(["hook", "--help"]) == 0
    shown = capsys.readouterr().out
    for command in ("paths", "session", "status", "coord", "attach", "handoff", "hook"):
        assert command in shown
    for removed in ("pre-plan", "epic", "dispatch", "pre-tool", "post-tool"):
        assert removed not in shown


# ---------------------------------------------------------------------------
# 3. Session CLI lifecycle and status
# ---------------------------------------------------------------------------


def test_session_cli_lifecycle(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # A session records only its host, id, role, and status; role aliases normalize.
    code, out, err = run_cli(
        ["session", "register", "--host", "codex", "--session-id", "w1", "--role", "leaf_worker",
         "--now", "2026-12-15T08:02:00Z", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    w1 = json.loads(out)
    assert w1 == {
        "host": "codex",
        "session_id": "w1",
        "role": "leaf-worker",
        "status": "active",
        "created_at": "2026-12-15T08:02:00Z",
        "updated_at": "2026-12-15T08:02:00Z",
    }

    # Registering again updates the role and preserves created_at.
    code, out, err = run_cli(
        ["session", "register", "--host", "codex", "--session-id", "w1", "--role", "reviewer",
         "--now", "2026-12-15T08:03:00Z", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    updated = json.loads(out)
    assert updated["role"] == "reviewer"
    assert updated["created_at"] == "2026-12-15T08:02:00Z"
    assert updated["updated_at"] == "2026-12-15T08:03:00Z"

    # Nothing enforces unique ownership any more: it comes from the tracker's assignee.
    for host, sid in (("claude", "w2"), ("agy", "w3")):
        code, out, err = run_cli(
            ["session", "register", "--host", host, "--session-id", sid, "--role", "leaf-worker", "--json"],
            cwd=repo,
        )
        assert code == 0, err
        assert json.loads(out)["status"] == "active"

    # The ownership options were removed with the layer that read them.
    for option in (["--ticket", "#59"], ["--epic", "#58"], ["--route-id", "route-1"],
                   ["--worker-name", "n"], ["--parent-session-id", "p"], ["--handoff"]):
        assert run_cli([*register_args("w4"), *option], cwd=repo)[0] == 2, option
        assert "unrecognized arguments" in capsys.readouterr().err
    assert run_cli(["session", "show", "--host", "codex", "--session-id", "w4"], cwd=repo)[0] == 1

    # session show works and a missing session fails.
    code, out, err = run_cli(["session", "show", "--host", "codex", "--session-id", "w1"], cwd=repo)
    assert code == 0, err
    assert out == "codex:w1 role=reviewer status=active\n"
    code, _, err = run_cli(["session", "show", "--host", "codex", "--session-id", "missing"], cwd=repo)
    assert code == 1
    assert "session not found" in err

    # Release w1 as completed and w2 as released.
    code, out, err = run_cli(
        ["session", "release", "--host", "codex", "--session-id", "w1", "--status", "completed", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    assert json.loads(out)["status"] == "completed"
    code, out, err = run_cli(["session", "release", "--host", "claude", "--session-id", "w2", "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["status"] == "released"
    code, _, err = run_cli(["session", "release", "--host", "claude", "--session-id", "nope"], cwd=repo)
    assert code == 1
    assert "session not found" in err

    # Status lists active and historical sessions and the batons, nothing else.
    code, out, err = run_cli(["status", "--json"], cwd=repo)
    assert code == 0, err
    status = json.loads(out)
    assert status["format"] == "agrein-status-v2"
    assert set(status) == {
        "format", "capture_root", "state_root", "active_sessions", "historical_sessions",
        "coordinator_batons",
    }
    assert [s["session_id"] for s in status["active_sessions"]] == ["w3"]
    assert {s["session_id"] for s in status["historical_sessions"]} == {"w1", "w2"}
    code, text, err = run_cli(["status"], cwd=repo)
    assert code == 0, err
    assert "active_sessions (1):\n  agy:w3 role=leaf-worker status=active\n" in text
    assert "coordinator_batons (0):" in text
    assert "dispatch" not in text and "epics" not in text


# ---------------------------------------------------------------------------
# 4. First-initialization races, store identity, and path isolation
# ---------------------------------------------------------------------------


def test_empty_state_dir_and_relative_state_dir_handling(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, _, err = run_cli(["paths", "--state-dir", "   "], cwd=repo)
    assert code == 1
    assert "non-empty" in err

    code, out, err = run_cli(["paths", "--state-dir", "../rel-state", "--json"], cwd=repo)
    assert code == 0, err
    assert Path(json.loads(out)["state_root"]) == (tmp_path / "rel-state").resolve()


@pytest.mark.parametrize("git_project", [True, False])
def test_concurrent_first_init_subprocesses(tmp_path: Path, git_project: bool) -> None:
    repo = tmp_path / "repo"
    if git_project:
        init_git_repo(repo)
    else:
        repo.mkdir()
    assert not any(path.is_symlink() for path in (tmp_path, *tmp_path.parents))
    state = tmp_path / "new-state"
    results = concurrent_registers(
        tmp_path / "go", [(repo, state, f"init-{idx}") for idx in range(8)]
    )
    assert all(rc == 0 for rc, _, _ in results), results
    code, out, err = run_cli(["status", "--state-dir", str(state), "--json"], cwd=repo)
    assert code == 0, err
    assert len(json.loads(out)["active_sessions"]) == 8


def _first_init_project(tmp_path: Path, git_project: bool) -> Path:
    if git_project:
        return init_git_repo(tmp_path / "repo")
    (tmp_path / "repo").mkdir()
    return tmp_path / "repo"


@contextmanager
def _paused_writer(monkeypatch, lock_name: str, write):
    """Run *write(pause)* in a thread and resume it once a reader blocks on *lock_name*.

    Yields ``(start, blocked)``. ``start()`` returns once the writer has reached ``pause()``;
    ``blocked`` records each time a shared lock on *lock_name* found the writer holding it.
    """
    paused, resume = Event(), Event()
    blocked: list[bool] = []
    errors: list[BaseException] = []
    real_flock = fcntl.flock

    def flock(handle, operation: int) -> None:
        if operation == fcntl.LOCK_SH and Path(handle.name).name == lock_name:
            try:
                real_flock(handle, operation | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                blocked.append(True)
                resume.set()
        real_flock(handle, operation)

    def pause() -> None:
        paused.set()
        assert resume.wait(10), "writer was never resumed"

    def target() -> None:
        try:
            write(pause)
        except BaseException as exc:
            errors.append(exc)
        finally:
            paused.set()

    thread = Thread(target=target)

    def start() -> None:
        thread.start()
        assert paused.wait(10), "writer never reached its pause point"

    monkeypatch.setattr(fcntl, "flock", flock)
    try:
        yield start, blocked
    finally:
        resume.set()
        if thread.ident is not None:
            thread.join(10)
            assert not thread.is_alive()
    assert errors == []


@pytest.mark.parametrize("git_project", [True, False])
@pytest.mark.parametrize("claim_after", ["read_identity", "read_store_project"])
def test_resolve_roots_with_claim_between_identity_reads(
    tmp_path: Path, monkeypatch, git_project: bool, claim_after: str,
) -> None:
    repo = _first_init_project(tmp_path, git_project)
    state = tmp_path / "new-state"
    env = subprocess_env()
    writer_roots = state_module.resolve_roots(repo, state_dir=state, env=env)
    fired: list[bool] = []
    real = getattr(state_module, claim_after)

    def read_then_claim(path: Path):
        value = real(path)
        target = writer_roots.identity_path if claim_after == "read_identity" else writer_roots.state_root
        if not fired and path == target:
            fired.append(True)
            with TopologyStore(writer_roots).write_transaction():
                pass
        return value

    monkeypatch.setattr(state_module, claim_after, read_then_claim)
    roots = state_module.resolve_roots(repo, state_dir=state, env=env)
    assert fired
    # The lock files appeared during the lockless pass, so the result must come from a locked one.
    assert roots.project_identity == writer_roots.project_identity != ""


@pytest.mark.parametrize("git_project", [True, False])
def test_check_identity_read_order_tolerates_concurrent_claim(
    tmp_path: Path, monkeypatch, git_project: bool,
) -> None:
    repo = _first_init_project(tmp_path, git_project)
    env = subprocess_env()
    writer_roots = state_module.resolve_roots(repo, state_dir=tmp_path / "new-state", env=env)
    reader_roots = state_module.resolve_roots(repo, state_dir=tmp_path / "new-state", env=env)
    fired: list[bool] = []

    def claim_after_first(real):
        def wrapped(path: Path):
            value = real(path)
            if not fired:
                fired.append(True)
                with TopologyStore(writer_roots).write_transaction():
                    pass
            return value
        return wrapped

    for name in ("read_identity", "read_store_project"):
        monkeypatch.setattr(state_module, name, claim_after_first(getattr(state_module, name)))
    state_module.check_identity(reader_roots)
    assert fired


@pytest.mark.parametrize("reader", ["resolve_roots", "validate_store_dir", "snapshot"])
def test_lockless_reader_waits_when_store_lock_appears(
    tmp_path: Path, monkeypatch, reader: str,
) -> None:
    repo = _first_init_project(tmp_path, git_project=False)
    state = tmp_path / "new-state"
    state.mkdir()
    env = subprocess_env()
    writer_roots = state_module.resolve_roots(repo, state_dir=state, env=env)
    reader_store = TopologyStore(state_module.resolve_roots(repo, state_dir=state, env=env))
    readers = {
        "resolve_roots": lambda: state_module.resolve_roots(repo, state_dir=state, env=env),
        "validate_store_dir": lambda: state_module.validate_store_dir(state, repo),
        "snapshot": reader_store.snapshot,
    }

    def write(pause) -> None:
        # Paused here: the store is claimed, the database exists, and its schema is uncommitted.
        with TopologyStore(writer_roots).write_transaction():
            pause()

    real = state_module.read_store_project
    fired: list[bool] = []

    with _paused_writer(monkeypatch, "store.lock", write) as (start, blocked):
        def start_writer_then_read(path: Path):
            if not fired:
                fired.append(True)
                assert not (state / "store.lock").exists()
                start()
            return real(path)

        monkeypatch.setattr(state_module, "read_store_project", start_writer_then_read)
        result = readers[reader]()
        assert fired
        assert blocked == [True]

    if reader == "resolve_roots":
        assert result.project_identity == writer_roots.project_identity != ""
    elif reader == "snapshot":
        assert result.sessions == []


def test_lockless_reader_retries_error_when_identity_lock_appears(
    tmp_path: Path, monkeypatch,
) -> None:
    # A non-git project keeps its identity in the default store directory, even when the
    # first writer claims an override store and so never creates <default>/store.lock.
    repo = _first_init_project(tmp_path, git_project=False)
    (repo / ".agrein").mkdir()
    env = subprocess_env()
    writer_roots = state_module.resolve_roots(repo, state_dir=tmp_path / "override", env=env)
    real_replace = os.replace

    def write(pause) -> None:
        def replace(source, target) -> None:
            if Path(target) == writer_roots.identity_path:
                pause()
            real_replace(source, target)

        monkeypatch.setattr(os, "replace", replace)
        with TopologyStore(writer_roots).write_transaction():
            pass

    real_validate = state_module.validate_store_dir
    fired: list[bool] = []

    with _paused_writer(monkeypatch, "agrein-project.lock", write) as (start, blocked):
        def start_writer_then_validate(*args, **kwargs):
            if not fired:
                fired.append(True)
                start()
                assert list((repo / ".agrein").glob(".agrein-project.json.*.tmp"))
            return real_validate(*args, **kwargs)

        monkeypatch.setattr(state_module, "validate_store_dir", start_writer_then_validate)
        roots = state_module.resolve_roots(repo, env=env)
        assert fired
        assert blocked == [True]

    assert roots.project_identity == writer_roots.project_identity != ""


def test_lockless_reader_fails_closed_when_foreign_project_claims_mid_read(
    tmp_path: Path, monkeypatch,
) -> None:
    repos = [init_git_repo(tmp_path / f"repo-{idx}") for idx in range(2)]
    state = tmp_path / "shared"
    env = subprocess_env()
    foreign_roots = state_module.resolve_roots(repos[1], state_dir=state, env=env)
    real = state_module.read_identity
    fired: list[bool] = []

    def read_then_foreign_claim(path: Path) -> str:
        value = real(path)
        if not fired and path == repos[0].resolve() / ".git" / "agrein-project.json":
            fired.append(True)
            with TopologyStore(foreign_roots).write_transaction():
                pass
        return value

    monkeypatch.setattr(state_module, "read_identity", read_then_foreign_claim)
    with pytest.raises(AgReinError, match="another project or lacks this project's identity"):
        state_module.resolve_roots(repos[0], state_dir=state, env=env)
    assert fired


@pytest.mark.parametrize("locks_present", [False, True])
@pytest.mark.parametrize("identity", [None, "a" * 32])
@pytest.mark.parametrize("git_project", [True, False])
def test_settled_foreign_or_unidentified_store_fails_closed(
    tmp_path: Path, git_project: bool, identity: str | None, locks_present: bool,
) -> None:
    repo = _first_init_project(tmp_path, git_project)
    env = subprocess_env()
    state = tmp_path / "foreign"
    identity_path = state_module.resolve_roots(repo, state_dir=state, env=env).identity_path
    state.mkdir()
    (state / "store.json").write_text(json.dumps({"format": "agrein-store-v1", "project": "b" * 32}))
    identity_path.parent.mkdir(exist_ok=True)
    if identity is not None:
        identity_path.write_text(json.dumps({"format": "agrein-project-v1", "id": identity}))
    if locks_present:
        (state / "store.lock").touch()
        identity_path.with_suffix(".lock").touch()
    with pytest.raises(AgReinError, match="another project or lacks this project's identity"):
        state_module.resolve_roots(repo, state_dir=state, env=env)


@pytest.mark.parametrize("state_exists", [False, True])
@pytest.mark.parametrize("git_project", [True, False])
def test_read_only_commands_create_nothing_for_unclaimed_store(
    tmp_path: Path, git_project: bool, state_exists: bool,
) -> None:
    repo = _first_init_project(tmp_path, git_project)
    state = tmp_path / "unclaimed"
    if state_exists:
        state.mkdir()
    before = sorted(tmp_path.rglob("*"))
    state_module.resolve_roots(repo, state_dir=state, env=subprocess_env())
    assert sorted(tmp_path.rglob("*")) == before
    for command in ("paths", "status"):
        for override in ([], ["--state-dir", str(state)]):
            code, _, err = run_cli([command, *override, "--json"], cwd=repo)
            assert code == 0, err
            assert sorted(tmp_path.rglob("*")) == before


@pytest.mark.parametrize("entry", [".store.json.initial.tmp", ".agrein-project.json.initial.tmp"])
def test_reader_waits_for_first_claim_lock(tmp_path: Path, entry: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    state = tmp_path / "initializing"
    state.mkdir()
    with (state / "store.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        temporary = state / entry
        temporary.write_text("in flight")
        proc = subprocess.Popen(
            [sys.executable, "-m", "agrein", "paths", "--state-dir", str(state), "--json"],
            cwd=repo, env=subprocess_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            # The lock is the synchronization point; timeout confirms the reader waits.
            with pytest.raises(subprocess.TimeoutExpired):
                proc.communicate(timeout=0.5)
            temporary.unlink()
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            out, err = proc.communicate(timeout=10)
    assert proc.returncode == 0, out + err


def test_cross_project_concurrent_claim_fails_before_foreign_db_write(tmp_path: Path) -> None:
    repos = [init_git_repo(tmp_path / f"repo-{idx}") for idx in range(2)]
    state = tmp_path / "shared"
    results = concurrent_registers(
        tmp_path / "go", [(repo, state, f"claim-{idx}") for idx, repo in enumerate(repos)]
    )
    assert sorted(rc for rc, _, _ in results) == [0, 1], results
    assert "another project" in next(err for rc, _, err in results if rc == 1)
    with sqlite3.connect(state / "topology.sqlite3") as conn:
        assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1


def test_isolation_refuses_ancestor_symlinks_and_generic_project_json(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "sym_parent"
    link.symlink_to(real, target_is_directory=True)
    for argv, env in [(["paths", "--state-dir", str(link / "store")], {}),
                      (["paths"], {"AGREIN_STATE_DIR": str(link / "store")})]:
        code, _, err = run_cli(argv, cwd=repo, env=env)
        assert code == 1
        assert "symlink" in err
    assert list(real.iterdir()) == []
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "project.json").write_text('{"name": "workspace"}')
    for command in (["paths"], register_args()):
        code, _, err = run_cli([*command, "--state-dir", str(unrelated)], cwd=repo)
        assert code == 1
        assert "unrelated" in err
    assert not (unrelated / "store.json").exists()


@pytest.mark.parametrize("command", [["paths"], register_args()], ids=["paths", "register"])
@pytest.mark.parametrize("location", ["git-dir", "project-ancestor", "logical-cwd"])
def test_git_roots_refuse_symlinked_ancestors(tmp_path: Path, command: list[str], location: str) -> None:
    repo = init_git_repo(tmp_path / "projects" / "repo")
    metadata = repo / ".git"
    cwd = repo
    if location == "git-dir":
        metadata = repo.parent / "real-git"
        (repo / ".git").rename(metadata)
        (repo / ".git").symlink_to("../real-git", target_is_directory=True)
    else:
        link = tmp_path / "projects-link"
        link.symlink_to(repo.parent, target_is_directory=True)
        cwd = link / repo.name

    code, _, err = run_cli([*command, "--state-dir", str(cwd / ".git" / "agrein")], cwd=repo)
    assert code == 1 and "refusing symlink" in err

    if location == "logical-cwd":
        proc = subprocess.run(
            [sys.executable, "-m", "agrein", *command], cwd=cwd,
            env={**subprocess_env(), "PWD": str(cwd)}, capture_output=True, text=True, timeout=10,
        )
        code, out, err = proc.returncode, proc.stdout, proc.stderr
    else:
        code, out, err = run_cli(command, cwd=cwd)
    assert code == 1, out + err
    assert "refusing symlink" in err
    assert out == ""
    assert not (metadata / "agrein").exists()
    assert not (metadata / "agrein-project.json").exists()


@pytest.mark.parametrize("command", [["paths"], register_args()], ids=["paths", "register"])
@pytest.mark.parametrize("source", ["gitfile", "commondir", "commondir-file", "GIT_DIR", "GIT_COMMON_DIR"])
def test_linked_worktree_refuses_symlinked_git_indirections(
    tmp_path: Path, source: str, command: list[str],
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    worktree = tmp_path / "worktree"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(worktree)],
                   check=True, capture_output=True)
    common = repo / ".git"
    gitfile = worktree / ".git"
    gitdir = Path(gitfile.read_text().removeprefix("gitdir: ").rstrip("\n"))
    commondir = gitdir / "commondir"
    cwd = worktree / "subdir"
    cwd.mkdir()
    env = {**subprocess_env(), "PWD": str(cwd)}

    # Both Git and a lexical normalizer can erase this link from their output.
    link = common / "objects-link"
    link.symlink_to("objects", target_is_directory=True)
    via_link = Path(link.name) / ".."
    if source == "gitfile":
        target = Path(os.path.relpath(common, worktree)) / via_link / gitdir.relative_to(common)
        gitfile.write_text(f"gitdir: {target}\n")
    elif source == "commondir":
        commondir.write_text(f"{Path(os.path.relpath(common, gitdir)) / via_link}\n")
    elif source == "commondir-file":
        commondir.rename(gitdir / "common-target")
        commondir.symlink_to("common-target")
    elif source == "GIT_DIR":
        env[source] = str(Path(os.path.relpath(common, cwd)) / via_link / gitdir.relative_to(common))
    else:
        env[source] = str(common / via_link)

    discovered = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=cwd, env=env,
                                check=True, capture_output=True, text=True)
    assert (cwd / discovered.stdout.rstrip("\n")).samefile(common)
    result = subprocess.run([sys.executable, "-m", "agrein", *command], cwd=cwd, env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "refusing symlink" in result.stderr
    assert result.stdout == ""
    assert list(tmp_path.rglob("*.sqlite3*")) == []
    assert not (common / "agrein-project.json").exists()


@pytest.mark.parametrize("filename,content", [
    ("store.json", '{"format":"unrelated","project":"' + "a" * 32 + '"}'),
    ("agrein-project.json", '{"format":"unrelated","id":"' + "a" * 32 + '"}'),
])
def test_paths_validates_store_identity_formats(tmp_path: Path, filename: str, content: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    state = tmp_path / "state"
    state.mkdir()
    (state / filename).write_text(content)
    code, _, err = run_cli(["paths", "--state-dir", str(state)], cwd=repo)
    assert code == 1
    assert "invalid" in err


def test_wall_clock_preserves_microseconds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 15, 8, 0, 1, 123456, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(validation, "datetime", Clock)
    code, out, err = run_cli([*register_args(), "--json"], cwd=tmp_path)
    assert code == 0, err
    assert json.loads(out)["created_at"] == "2026-12-15T08:00:01.123456Z"


def test_explicit_config_and_independent_state_writes(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    custom = tmp_path / "custom"
    custom.mkdir()
    config = custom / "agrein.toml"
    config.write_text("[coord]\nquota_cmd = []\ncooldown_seconds = 60\n")
    code, out, err = run_cli(["config", "show", "--config", str(config), "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["config_path"] == str(config)
    assert json.loads(out)["coord"]["quota_cmd"] == []
    assert json.loads(out)["coord"]["cooldown_seconds"] == 60
    a, b = tmp_path / "state-a", tmp_path / "state-b"
    for state, sid in ((a, "A"), (b, "B")):
        code, _, err = run_cli(["session", "register", "--host", "agy", "--session-id", sid,
                                "--role", "workstream-coordinator", "--state-dir", str(state)], cwd=repo)
        assert code == 0, err
    before_b = {p.name: p.read_bytes() for p in b.iterdir() if p.is_file()}
    assert run_cli([*register_args("A2"), "--state-dir", str(a)], cwd=repo)[0] == 0
    assert {p.name: p.read_bytes() for p in b.iterdir() if p.is_file()} == before_b
    for state, sessions in ((a, ["A", "A2"]), (b, ["B"])):
        code, out, err = run_cli(["status", "--state-dir", str(state), "--json"], cwd=repo)
        assert code == 0, err
        data = json.loads(out)
        assert sorted(s["session_id"] for s in data["active_sessions"]) == sessions


def test_status_uses_one_cross_table_read_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = init_git_repo(tmp_path / "repo")
    store = TopologyStore(load_config(start_dir=repo, env={}).roots)
    store.register_session(host="agy", session_id="before", role="workstream-coordinator")
    original = store._connect_readonly
    changed = False

    class InterleavedConnection:
        def __init__(self, conn):
            self.conn = conn

        def __getattr__(self, name):
            return getattr(self.conn, name)

        def execute(self, sql, *args):
            nonlocal changed
            result = self.conn.execute(sql, *args)
            if sql.startswith("SELECT host, session_id") and not changed:
                rows = result.fetchall()
                changed = True
                # A separate WAL writer commits between the table reads.
                with sqlite3.connect(store.db_path) as writer:
                    writer.execute("UPDATE sessions SET status = 'released'")
                    writer.execute(
                        "INSERT INTO coordinator_baton (workstream, host, status, created_at, updated_at) "
                        "VALUES ('default', 'codex', 'active', 'now', 'now')"
                    )

                class Rows:
                    def fetchall(self):
                        return rows

                return Rows()
            return result

    @contextmanager
    def interleaved():
        with original() as conn:
            yield InterleavedConnection(conn)

    monkeypatch.setattr(store, "_connect_readonly", interleaved)
    result = store.status()
    assert changed
    assert len(result["active_sessions"]) == 1
    assert result["coordinator_batons"] == []
