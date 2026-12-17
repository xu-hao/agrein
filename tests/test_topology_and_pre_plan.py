"""Behavioral tests for agrein worktree state, config, SQLite store, CLI, and pre-plan."""

import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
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

from agrein import pre_plan, state as state_module, validation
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


def make_pre_plan_payload(
    capture_root: Path,
    *,
    meta: dict[str, str] | None = None,
    host_agent: str = "agy",
    target_agent: str = "codex",
    profile: str | None = None,
    decision_id: str = "dec-1",
    replaces: str | None = None,
    owner_session: dict[str, str] | None = None,
    active_routes: list[dict[str, object]] | None = None,
    evaluated_at: str = "2026-12-15T08:00:00Z",
) -> dict[str, object]:
    """Build a valid ``agroute-pre-plan-v1`` payload."""
    return {
        "format": "agroute-pre-plan-v1",
        "evaluated_at": evaluated_at,
        "capture_root": str(capture_root),
        "state_root": str(capture_root / ".git" / "agroute"),
        "host_agent": host_agent,
        "target_agent": target_agent,
        "execution_mode": "cli",
        "profile": profile,
        "decision_id": decision_id,
        "howhard_cell": {"model": "codex/gpt-5.4", "effort": "high"},
        "resolved_target": {
            "agent": target_agent,
            "model": "gpt-5.4",
            "effort": "high",
            "surface": "cli",
        },
        "needs_review": False,
        "cap_met": True,
        "role": "Task Worker",
        "subagent_type": None,
        "workspace": "inherit",
        "replaces": replaces,
        "prompt": "Execute assigned ticket.",
        "meta": {} if meta is None else meta,
        "owner_session": owner_session,
        "owner_process": {"pid": os.getpid()},
        "active_routes": [] if active_routes is None else active_routes,
    }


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
    assert status["format"] == "agrein-status-v1"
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

    code, _, err = run_cli(
        [
            "epic",
            "register",
            "#58",
            "--state-dir",
            str(shared_state),
            "--json",
        ],
        cwd=repo_a,
    )
    assert code == 0, err

    # Another Git repo must be refused on both read and write.
    for argv in (
        ["status", "--state-dir", str(shared_state), "--json"],
        ["epic", "register", "#99", "--state-dir", str(shared_state)],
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
    code, _, err = run_cli(["epic", "register", "#10", "--state-dir", str(unrelated)], cwd=repo)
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
    code, _, err = run_cli(["epic", "register", "#1", "--state-dir", str(claimed)], cwd=repo)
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
# 2. Configuration loading and strict validation
# ---------------------------------------------------------------------------


def test_config_loading_and_strict_validation(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # Defaults when no agrein.toml exists.
    code, out, err = run_cli(["config", "show", "--json"], cwd=repo)
    assert code == 0, err
    defaults = json.loads(out)
    assert defaults["format"] == "agrein-config-v1"
    assert defaults["config_path"] is None
    assert defaults["policy"] == {
        "multi_ticket_epics_require_coordinator": True,
        "forbid_duplicate_ownership": True,
        "require_routed_spawns": False,
    }
    assert defaults["profiles"] == {}

    # Valid agrein.toml with relative state_dir, policy overrides, and role aliases.
    cfg_path = repo / "agrein.toml"
    cfg_path.write_text(
        'state_dir = "../custom-agrein-state"\n'
        "\n"
        "[policy]\n"
        "multi_ticket_epics_require_coordinator = true\n"
        "forbid_duplicate_ownership = false\n"
        "require_routed_spawns = true\n"
        "\n"
        "[profiles]\n"
        'epic_coordinator = "coordinator"\n'
        '"workstream-coordinator" = "coord_top"\n',
        encoding="utf-8",
    )
    code, out, err = run_cli(["config", "show", "--json"], cwd=repo)
    assert code == 0, err
    loaded = json.loads(out)
    assert Path(loaded["config_path"]) == cfg_path.resolve()
    assert Path(loaded["state_root"]) == (tmp_path / "custom-agrein-state").resolve()
    assert loaded["policy"]["forbid_duplicate_ownership"] is False
    assert loaded["policy"]["require_routed_spawns"] is True
    assert loaded["profiles"] == {
        "epic-coordinator": "coordinator",
        "workstream-coordinator": "coord_top",
    }

    # Text output works too.
    code, text_out, err = run_cli(["config", "show"], cwd=repo)
    assert code == 0, err
    assert "epic-coordinator = coordinator" in text_out

    # Invalid configs must fail closed.
    bad_configs = [
        ("unknown_top = 1\n", "unknown top-level"),
        ("[policy]\nunknown_flag = true\n", "unknown [policy]"),
        ("[policy]\nforbid_duplicate_ownership = 1\n", "boolean"),
        ('[profiles]\nunknown_role = "coordinator"\n', "invalid role"),
        ('[profiles]\nepic_coordinator = "a"\n"epic-coordinator" = "b"\n', "duplicate role"),
        ('[profiles]\nepic_coordinator = "bad profile!"\n', "invalid profile"),
        ("not valid toml = = =\n", "invalid TOML"),
    ]
    for content, expected_msg in bad_configs:
        bad_file = tmp_path / "bad.toml"
        bad_file.write_text(content, encoding="utf-8")
        with pytest.raises(AgReinError, match=expected_msg.replace("[", r"\[").replace("]", r"\]")):
            load_config(start_dir=repo, config_path=bad_file, env={})

    # Missing explicit --config fails closed.
    code, _, err = run_cli(["config", "show", "--config", str(tmp_path / "nope.toml")], cwd=repo)
    assert code == 1
    assert "file not found" in err


# ---------------------------------------------------------------------------
# 3. Session & epic CLI lifecycle
# ---------------------------------------------------------------------------


def test_session_and_epic_cli_lifecycle(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # Epic registration, normalization (bare digits -> #N, owner/repo#N preserved), and listing.
    code, out, err = run_cli(["epic", "register", "58", "--now", "2026-12-15T08:00:00Z", "--json"], cwd=repo)
    assert code == 0, err
    epic_58 = json.loads(out)
    assert epic_58["epic"] == "#58"
    assert epic_58["multi_ticket"] is True

    code, out, err = run_cli(
        ["epic", "register", "owner/repo#77", "--single-ticket", "--now", "2026-12-15T08:01:00Z", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    epic_77 = json.loads(out)
    assert epic_77["epic"] == "owner/repo#77"
    assert epic_77["multi_ticket"] is False

    code, out, err = run_cli(["epic", "list", "--json"], cwd=repo)
    assert code == 0, err
    listed = json.loads(out)
    assert listed["format"] == "agrein-epics-v1"
    assert [e["epic"] for e in listed["epics"]] == ["#58", "owner/repo#77"]

    # Register leaf-worker for ticket 59 (normalizes to #59).
    code, out, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "codex",
            "--session-id",
            "w1",
            "--role",
            "leaf_worker",
            "--epic",
            "58",
            "--ticket",
            "59",
            "--route-id",
            "route-1",
            "--worker-name",
            "worker-59",
            "--now",
            "2026-12-15T08:02:00Z",
            "--json",
        ],
        cwd=repo,
    )
    assert code == 0, err
    w1 = json.loads(out)
    assert w1["role"] == "leaf-worker"
    assert w1["epic"] == "#58"
    assert w1["ticket"] == "#59"
    assert w1["status"] == "active"

    # Same session updating itself succeeds and preserves created_at.
    code, out, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "codex",
            "--session-id",
            "w1",
            "--role",
            "leaf-worker",
            "--epic",
            "#58",
            "--ticket",
            "#59",
            "--route-id",
            "route-1",
            "--now",
            "2026-12-15T08:03:00Z",
            "--json",
        ],
        cwd=repo,
    )
    assert code == 0, err
    w1_updated = json.loads(out)
    assert w1_updated["created_at"] == "2026-12-15T08:02:00Z"
    assert w1_updated["updated_at"] == "2026-12-15T08:03:00Z"

    # Second leaf-worker on #59 fails closed without --handoff.
    code, _, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "claude",
            "--session-id",
            "w2",
            "--role",
            "leaf-worker",
            "--ticket",
            "#59",
        ],
        cwd=repo,
    )
    assert code == 1
    assert "codex:w1" in err
    assert "--handoff" in err

    # Reviewer alongside active leaf-worker on #59 is allowed.
    code, out, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "claude",
            "--session-id",
            "rev-1",
            "--role",
            "reviewer",
            "--ticket",
            "#59",
            "--json",
        ],
        cwd=repo,
    )
    assert code == 0, err
    assert json.loads(out)["role"] == "reviewer"

    # --handoff permits registering takeover owner.
    code, out, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "claude",
            "--session-id",
            "w2",
            "--role",
            "leaf-worker",
            "--ticket",
            "#59",
            "--handoff",
            "--json",
        ],
        cwd=repo,
    )
    assert code == 0, err
    assert json.loads(out)["session_id"] == "w2"

    # session show works and missing session fails.
    code, out, err = run_cli(["session", "show", "--host", "codex", "--session-id", "w1", "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["route_id"] == "route-1"

    code, _, err = run_cli(["session", "show", "--host", "codex", "--session-id", "missing"], cwd=repo)
    assert code == 1
    assert "session not found" in err

    # Release w1 as completed and w2 as released; then w3 can register cleanly without --handoff.
    code, out, err = run_cli(
        ["session", "release", "--host", "codex", "--session-id", "w1", "--status", "completed", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    assert json.loads(out)["status"] == "completed"

    code, out, err = run_cli(
        ["session", "release", "--host", "claude", "--session-id", "w2", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    assert json.loads(out)["status"] == "released"

    code, out, err = run_cli(
        ["session", "register", "--host", "agy", "--session-id", "w3", "--role", "leaf-worker", "--ticket", "#59", "--json"],
        cwd=repo,
    )
    assert code == 0, err
    assert json.loads(out)["session_id"] == "w3"

    # Duplicate epic-coordinator ownership is also blocked until released.
    code, _, err = run_cli(
        ["session", "register", "--host", "agy", "--session-id", "ec1", "--role", "epic-coordinator", "--epic", "#58"],
        cwd=repo,
    )
    assert code == 0, err
    code, _, err = run_cli(
        ["session", "register", "--host", "codex", "--session-id", "ec2", "--role", "epic-coordinator", "--epic", "#58"],
        cwd=repo,
    )
    assert code == 1
    assert "agy:ec1" in err

    # Status shows both active and historical sessions.
    code, out, err = run_cli(["status", "--json"], cwd=repo)
    assert code == 0, err
    status = json.loads(out)
    assert {s["session_id"] for s in status["active_sessions"]} == {"rev-1", "w3", "ec1"}
    assert {s["session_id"] for s in status["historical_sessions"]} == {"w1", "w2"}


# ---------------------------------------------------------------------------
# 4. Layer 1 agrein pre-plan admission enforcement
# ---------------------------------------------------------------------------


def test_pre_plan_admits_full_coordinator_chain_and_reviewer(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # 1. Top-level unregistered caller defaults to workstream-coordinator and dispatches epic-coordinator.
    payload_ec = make_pre_plan_payload(
        repo,
        decision_id="dec-ec",
        meta={"role": "epic-coordinator", "epic": "#58"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_ec))
    assert code == 0, err
    res_ec = json.loads(out)
    assert res_ec == {
        "format": "agrein-pre-plan-result-v1",
        "admitted": True,
        "dispatch_id": 1,
        "caller_role": "workstream-coordinator",
        "child_role": "epic-coordinator",
        "epic": "#58",
        "ticket": None,
    }
    assert "warnings" not in res_ec

    # Verify top-1 was auto-registered as workstream-coordinator and #58 auto-registered as multi-ticket epic.
    code, status_raw, err = run_cli(["status", "--json"], cwd=repo)
    assert code == 0, err
    status = json.loads(status_raw)
    assert [(s["session_id"], s["role"]) for s in status["active_sessions"]] == [
        ("top-1", "workstream-coordinator")
    ]
    assert [(e["epic"], e["multi_ticket"]) for e in status["epics"]] == [("#58", True)]

    # 2. Register the spawned epic-coordinator session (binds dispatch #1).
    code, _, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "agy",
            "--session-id",
            "ec-58",
            "--role",
            "epic-coordinator",
            "--epic",
            "#58",
            "--route-id",
            "route-ec-58",
        ],
        cwd=repo,
    )
    assert code == 0, err

    # 3. Epic-coordinator dispatches leaf-worker #59, inheriting epic=#58 when meta.epic is omitted!
    payload_leaf = make_pre_plan_payload(
        repo,
        decision_id="dec-59",
        meta={"role": "leaf-worker", "ticket": "59"},
        owner_session={"host": "agy", "session_id": "ec-58"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_leaf))
    assert code == 0, err
    res_leaf = json.loads(out)
    assert res_leaf["caller_role"] == "epic-coordinator"
    assert res_leaf["child_role"] == "leaf-worker"
    assert res_leaf["epic"] == "#58"
    assert res_leaf["ticket"] == "#59"

    # 4. Register leaf-worker for #59 and verify a reviewer on #59 is admitted alongside it.
    code, _, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "codex",
            "--session-id",
            "lw-59",
            "--role",
            "leaf-worker",
            "--epic",
            "#58",
            "--ticket",
            "#59",
            "--route-id",
            "route-lw-59",
        ],
        cwd=repo,
    )
    assert code == 0, err

    payload_rev = make_pre_plan_payload(
        repo,
        decision_id="dec-rev-59",
        meta={"role": "reviewer", "epic": "#58", "ticket": "#59"},
        owner_session={"host": "agy", "session_id": "ec-58"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_rev))
    assert code == 0, err
    res_rev = json.loads(out)
    assert res_rev["child_role"] == "reviewer"
    assert res_rev["ticket"] == "#59"

    # 5. Epic-coordinator can also dispatch a nested child epic-coordinator for sub-epic #70.
    payload_sub_ec = make_pre_plan_payload(
        repo,
        decision_id="dec-sub-ec",
        meta={"role": "epic-coordinator", "epic": "#70"},
        owner_session={"host": "agy", "session_id": "ec-58"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_sub_ec))
    assert code == 0, err
    assert json.loads(out)["epic"] == "#70"


def test_pre_plan_forbids_leaf_worker_and_reviewer_delegation(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    for role, sid, ticket in (
        ("leaf-worker", "worker-59", "#59"),
        ("reviewer", "reviewer-59", "#59"),
    ):
        code, _, err = run_cli(
            [
                "session",
                "register",
                "--host",
                "codex",
                "--session-id",
                sid,
                "--role",
                role,
                "--ticket",
                ticket,
            ],
            cwd=repo,
        )
        assert code == 0, err

        # Refused immediately even when meta is empty (caller permission checked first).
        payload = make_pre_plan_payload(
            repo,
            decision_id=f"dec-{sid}",
            host_agent="codex",
            meta={},
            owner_session={"host": "codex", "session_id": sid},
        )
        code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
        assert code == 1
        assert out == ""
        assert f"session '{sid}' has role '{role}' (ticket {ticket})" in err
        assert "cannot delegate subagents" in err

    # Unregistered session using AGREIN_ROLE=leaf-worker and AGREIN_SESSION_ID fallback is also refused.
    payload_env = make_pre_plan_payload(
        repo,
        decision_id="dec-env-leaf",
        meta={"role": "leaf-worker", "ticket": "#99"},
        owner_session=None,
    )
    code, _, err = run_cli(
        ["pre-plan"],
        cwd=repo,
        stdin_text=json.dumps(payload_env),
        env={"AGREIN_ROLE": "leaf-worker", "AGREIN_SESSION_ID": "env-w1", "AGREIN_TICKET": "#88"},
    )
    assert code == 1
    assert "session 'env-w1' has role 'leaf-worker' (ticket #88)" in err


def test_pre_plan_enforces_multi_ticket_epic_hierarchy_and_single_ticket_exceptions(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # 1. workstream-coordinator skipping epic-coordinator on multi-ticket epic #58 is refused
    #    and leaves zero state files behind on a clean repo.
    payload_skip = make_pre_plan_payload(
        repo,
        decision_id="dec-skip",
        meta={"role": "leaf-worker", "epic": "#58", "ticket": "#59"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_skip))
    assert code == 1
    assert out == ""
    assert "without an active epic-coordinator" in err
    assert "--meta role=epic-coordinator --meta 'epic=#58'" in err
    assert "agrein epic register '#58' --single-ticket" in err
    assert not (repo / ".git" / "agrein").exists()

    # 2. Even AFTER an active epic-coordinator owns #58, workstream-coordinator must NOT bypass it.
    code, _, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "agy",
            "--session-id",
            "ec-58",
            "--role",
            "epic-coordinator",
            "--epic",
            "#58",
        ],
        cwd=repo,
    )
    assert code == 0, err
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_skip))
    assert code == 1
    assert "cannot bypass active epic-coordinator" in err
    assert "agy:ec-58" in err

    # 3. epic-coordinator owning #58 cannot dispatch leaf-worker for a ticket under a different epic #99.
    payload_cross_epic = make_pre_plan_payload(
        repo,
        decision_id="dec-cross",
        meta={"role": "leaf-worker", "epic": "#99", "ticket": "#100"},
        owner_session={"host": "agy", "session_id": "ec-58"},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_cross_epic))
    assert code == 1
    assert "epic-coordinator owning epic #58 cannot dispatch leaf-worker" in err
    assert "#99" in err

    # 4. Standalone ticket (no meta.epic) IS allowed directly from workstream-coordinator.
    payload_standalone = make_pre_plan_payload(
        repo,
        decision_id="dec-standalone",
        meta={"role": "leaf-worker", "ticket": "#101"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_standalone))
    assert code == 0, err
    assert json.loads(out)["ticket"] == "#101"

    # 5. Epic registered --single-ticket allows direct leaf-worker from workstream-coordinator.
    code, _, err = run_cli(["epic", "register", "#200", "--single-ticket"], cwd=repo)
    assert code == 0, err
    payload_single = make_pre_plan_payload(
        repo,
        decision_id="dec-single",
        meta={"role": "leaf-worker", "epic": "#200", "ticket": "#201"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_single))
    assert code == 0, err
    assert json.loads(out)["epic"] == "#200"

    # 6. Plan metadata cannot authorize a single-ticket exception.
    payload_meta_single = make_pre_plan_payload(
        repo,
        decision_id="dec-meta-single",
        meta={"role": "leaf-worker", "epic": "#300", "ticket": "#301", "single_ticket": "true"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_meta_single))
    assert code == 1, out
    assert "agrein epic register '#300' --single-ticket" in err


def test_pre_plan_duplicate_ownership_replaces_handoff_release_and_stale_reconcile(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    # 1. Back-to-back pre-plan calls for the same standalone ticket: second is refused atomically.
    p1 = make_pre_plan_payload(
        repo,
        decision_id="dec-t1-a",
        meta={"role": "leaf-worker", "ticket": "#10"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p1))
    assert code == 0, err
    assert json.loads(out)["dispatch_id"] == 1

    p2 = make_pre_plan_payload(
        repo,
        decision_id="dec-t1-b",
        meta={"role": "leaf-worker", "ticket": "#10"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p2))
    assert code == 1
    assert "ticket #10 is already actively owned" in err
    assert "--meta handoff=true" in err

    # 2. --replaces supersedes an active route (and its unbound planned_dispatch) cleanly!
    p2_replaces = make_pre_plan_payload(
        repo,
        decision_id="dec-t1-replace",
        meta={"role": "leaf-worker", "ticket": "#10"},
        owner_session={"host": "agy", "session_id": "top-1"},
        replaces="route-t1-old",
        active_routes=[
            {
                "route_id": "route-t1-old",
                "route_status": "open",
                "meta": {"role": "leaf-worker", "ticket": "#10"},
            }
        ],
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p2_replaces))
    assert code == 0, err
    assert json.loads(out)["dispatch_id"] == 2

    # 3. Binding via session register and releasing frees #10 for a fresh pre-plan!
    code, _, err = run_cli(
        [
            "session",
            "register",
            "--host",
            "codex",
            "--session-id",
            "lw-10",
            "--role",
            "leaf-worker",
            "--ticket",
            "#10",
            "--route-id",
            "route-t1-new",
        ],
        cwd=repo,
    )
    assert code == 0, err
    code, _, err = run_cli(
        ["session", "release", "--host", "codex", "--session-id", "lw-10", "--status", "completed"],
        cwd=repo,
    )
    assert code == 0, err

    p3 = make_pre_plan_payload(
        repo,
        decision_id="dec-t1-after-release",
        meta={"role": "leaf-worker", "ticket": "#10"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p3))
    assert code == 0, err
    assert json.loads(out)["dispatch_id"] == 3

    # 4. Active route in payload alone blocks duplicate, unless --replaces or --meta handoff=true.
    p_route_block = make_pre_plan_payload(
        repo,
        decision_id="dec-t2-block",
        meta={"role": "leaf-worker", "ticket": "#20"},
        owner_session={"host": "agy", "session_id": "top-1"},
        active_routes=[
            {
                "route_id": "route-20",
                "route_status": "open",
                "meta": {"role": "leaf-worker", "ticket": "#20"},
            }
        ],
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_route_block))
    assert code == 1
    assert "route-20" in err
    assert "--replaces route-20" in err

    p_handoff = {**p_route_block, "decision_id": "dec-t2-handoff", "meta": {"role": "leaf-worker", "ticket": "#20", "handoff": "true"}}
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_handoff))
    assert code == 0, err
    assert json.loads(out)["ticket"] == "#20"

    # 5. Duplicate epic-coordinator is blocked via active_routes / planned_dispatches.
    p_ec1 = make_pre_plan_payload(
        repo,
        decision_id="dec-ec-42-a",
        meta={"role": "epic-coordinator", "epic": "#42"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_ec1))
    assert code == 0, err
    p_ec2 = make_pre_plan_payload(
        repo,
        decision_id="dec-ec-42-b",
        meta={"role": "epic-coordinator", "epic": "#42"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_ec2))
    assert code == 1
    assert "epic #42 is already actively owned" in err

    # 6. Stale admitted dispatch whose route_id is absent from active_routes does not falsely block.
    config = load_config(start_dir=repo, env={})
    store = TopologyStore(config.roots)
    with store.write_transaction() as conn:
        conn.execute(
            """
            INSERT INTO planned_dispatches (
                decision_id, host_agent, target_agent, owner_session_id, route_id, worker_name,
                child_role, epic, ticket, profile, replaces_route_id, handoff, status,
                created_at, updated_at
            ) VALUES (
                'dec-stale', 'agy', 'codex', 'top-1', 'route-stale-30', NULL,
                'leaf-worker', NULL, '#30', NULL, NULL, 0, 'admitted',
                '2026-12-15T07:00:00Z', '2026-12-15T07:00:00Z'
            )
            """
        )

    p_stale_reconcile = make_pre_plan_payload(
        repo,
        decision_id="dec-fresh-30",
        meta={"role": "leaf-worker", "ticket": "#30"},
        owner_session={"host": "agy", "session_id": "top-1"},
        active_routes=[],  # route-stale-30 is no longer active
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_stale_reconcile))
    assert code == 0, err
    assert json.loads(out)["ticket"] == "#30"

    status = store.status()
    released_ids = [d["route_id"] for d in status["historical_dispatches"]]
    assert "route-stale-30" in released_ids


def test_pre_plan_enforces_configured_role_profile(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text(
        "[profiles]\n"
        'epic_coordinator = "coordinator"\n',
        encoding="utf-8",
    )

    # Missing profile is refused.
    p_none = make_pre_plan_payload(
        repo,
        decision_id="dec-p1",
        profile=None,
        meta={"role": "epic-coordinator", "epic": "#58"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_none))
    assert code == 1
    assert "requires routing profile 'coordinator'" in err
    assert "agr candidates --profile coordinator" in err
    assert "agr plan --profile coordinator" in err

    # Mismatched profile is refused.
    p_wrong = {**p_none, "decision_id": "dec-p2", "profile": "worker"}
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_wrong))
    assert code == 1
    assert "got 'worker'" in err

    # Matching profile is admitted.
    p_ok = {**p_none, "decision_id": "dec-p3", "profile": "coordinator"}
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_ok))
    assert code == 0, err
    assert json.loads(out)["admitted"] is True


def test_pre_plan_rejects_malformed_json_format_and_missing_meta_fields(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    bad_inputs = [
        ("", "empty stdin"),
        ("{not json", "invalid JSON"),
        ("[]", "JSON object"),
        (json.dumps({"format": "wrong-v1"}), "unsupported payload format"),
        (
            json.dumps(
                make_pre_plan_payload(repo, meta={}, owner_session={"host": "agy", "session_id": "s1"})
            ),
            "--meta role=<epic-coordinator|leaf-worker|reviewer>",
        ),
        (
            json.dumps(
                make_pre_plan_payload(
                    repo,
                    meta={"role": "workstream-coordinator"},
                    owner_session={"host": "agy", "session_id": "s1"},
                )
            ),
            "invalid role",
        ),
        (
            json.dumps(
                make_pre_plan_payload(
                    repo,
                    meta={"role": "epic-coordinator"},
                    owner_session={"host": "agy", "session_id": "s1"},
                )
            ),
            "requires meta.epic",
        ),
        (
            json.dumps(
                make_pre_plan_payload(
                    repo,
                    meta={"role": "epic-coordinator", "epic": "#58", "ticket": "#59"},
                    owner_session={"host": "agy", "session_id": "s1"},
                )
            ),
            "must not set meta.ticket",
        ),
        (
            json.dumps(
                make_pre_plan_payload(
                    repo,
                    meta={"role": "leaf-worker", "epic": "#58"},
                    owner_session={"host": "agy", "session_id": "s1"},
                )
            ),
            "requires meta.ticket",
        ),
        (
            json.dumps(
                make_pre_plan_payload(
                    repo,
                    meta={"role": "reviewer"},
                    owner_session={"host": "agy", "session_id": "s1"},
                )
            ),
            "requires meta.ticket",
        ),
    ]

    for raw_in, expected in bad_inputs:
        code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=raw_in)
        assert code == 1, f"Expected exit 1 for {raw_in!r}"
        assert out == ""
        assert expected in err, f"Expected {expected!r} in {err!r}"

    # None of the refused pre-plan invocations should have created a database.
    assert not (repo / ".git" / "agrein").exists()


def test_pre_plan_policy_toggles_can_relax_rules(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text(
        "[policy]\n"
        "multi_ticket_epics_require_coordinator = false\n"
        "forbid_duplicate_ownership = false\n",
        encoding="utf-8",
    )

    p1 = make_pre_plan_payload(
        repo,
        decision_id="dec-relax-1",
        meta={"role": "leaf-worker", "epic": "#58", "ticket": "#59"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code1, out1, err1 = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p1))
    assert code1 == 0, err1
    assert json.loads(out1)["ticket"] == "#59"

    # Duplicate dispatch for #59 is admitted when forbid_duplicate_ownership = false.
    p2 = {**p1, "decision_id": "dec-relax-2"}
    code2, out2, err2 = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p2))
    assert code2 == 0, err2
    assert json.loads(out2)["dispatch_id"] == 2


@pytest.mark.parametrize("shared_parent", [False, True])
def test_pre_plan_atomic_serialization_under_concurrent_subprocesses(tmp_path: Path, shared_parent: bool) -> None:
    repo = init_git_repo(tmp_path / "repo")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("AGREIN_")
        and k not in ("CLAUDE_SESSION_ID", "CODEX_THREAD_ID", "AGY_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID")
    }
    procs = []
    for idx in range(4):
        payload = make_pre_plan_payload(
            repo,
            decision_id=f"dec-race-{idx}",
            meta={"role": "leaf-worker", "ticket": "#777"},
            owner_session={"host": "agy", "session_id": "shared" if shared_parent else f"top-{idx}"},
        )
        proc = subprocess.Popen(
            [sys.executable, "-m", "agrein", "pre-plan"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=repo,
            env=env,
            text=True,
        )
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(payload))
        proc.stdin.close()
        procs.append(proc)

    results = []
    for proc in procs:
        assert proc.stdout is not None and proc.stderr is not None
        stdout_text = proc.stdout.read()
        stderr_text = proc.stderr.read()
        rc = proc.wait(timeout=30)
        results.append((stdout_text, stderr_text, rc))
    admitted = [r for r in results if r[2] == 0]
    refused = [r for r in results if r[2] == 1]
    assert len(admitted) == 1, f"Expected exactly 1 winner under race, got {results}"
    assert len(refused) == 3, f"Expected 3 refusals under race, got {results}"
    for _, stderr_text, _ in refused:
        assert "already actively owned" in stderr_text


def test_empty_state_dir_and_relative_state_dir_handling(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, _, err = run_cli(["paths", "--state-dir", "   "], cwd=repo)
    assert code == 1
    assert "non-empty" in err

    code, out, err = run_cli(["paths", "--state-dir", "../rel-state", "--json"], cwd=repo)
    assert code == 0, err
    assert Path(json.loads(out)["state_root"]) == (tmp_path / "rel-state").resolve()


def test_pre_plan_subprocess_cli_entrypoint(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    payload = make_pre_plan_payload(
        repo,
        decision_id="dec-subproc",
        meta={"role": "leaf-worker", "ticket": "#123"},
        owner_session={"host": "claude", "session_id": "subproc-top"},
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("AGREIN_")
        and k not in ("CLAUDE_SESSION_ID", "CODEX_THREAD_ID", "AGY_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID")
    }
    proc = subprocess.run(
        [sys.executable, "-m", "agrein", "pre-plan"],
        input=json.dumps(payload),
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(proc.stdout)
    assert result["format"] == "agrein-pre-plan-result-v1"
    assert result["admitted"] is True
    assert result["ticket"] == "#123"


# Review regressions exercise only disposable projects and public CLI boundaries.
def plan(repo: Path, **kwargs: object) -> tuple[int, str, str]:
    return run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(make_pre_plan_payload(repo, **kwargs)))


def status_rows(repo: Path) -> dict[str, object]:
    code, out, err = run_cli(["status", "--json"], cwd=repo)
    assert code == 0, err
    return json.loads(out)


def route_for(payload: dict[str, object], route_id: str) -> dict[str, object]:
    return {"route_id": route_id, "route_status": "routed", **{
        key: payload[key] for key in (
            "decision_id", "host_agent", "target_agent", "owner_session", "meta"
        )
    }, "created_at": payload["evaluated_at"]}


def subprocess_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("AGREIN_")
            and key not in ("CLAUDE_SESSION_ID", "CODEX_THREAD_ID", "AGY_CONVERSATION_ID",
                            "ANTIGRAVITY_CONVERSATION_ID")}


def concurrent_plans(jobs: list[tuple[Path, Path, dict[str, object]]]) -> list[tuple[int, str, str]]:
    """Start every interpreter before sending stdin, then release the barrier together."""
    processes = []
    try:
        for repo, state, payload in jobs:
            proc = subprocess.Popen(
                [sys.executable, "-m", "agrein", "pre-plan", "--state-dir", str(state)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=repo, env=subprocess_env(), text=True,
            )
            processes.append(proc)
        for proc, (_, _, payload) in zip(processes, jobs):
            proc.stdin.write(json.dumps(payload))
            proc.stdin.close()
            proc.stdin = None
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


@pytest.mark.parametrize("git_project", [True, False])
def test_concurrent_first_init_subprocesses(tmp_path: Path, git_project: bool) -> None:
    repo = tmp_path / "repo"
    if git_project:
        init_git_repo(repo)
    else:
        repo.mkdir()
    assert not any(path.is_symlink() for path in (tmp_path, *tmp_path.parents))
    state = tmp_path / "new-state"
    jobs = [(repo, state, make_pre_plan_payload(
        repo, decision_id=f"init-{idx}", meta={"role": "leaf-worker", "ticket": f"#{idx + 1}"},
        owner_session={"host": "agy", "session_id": f"parent-{idx}"},
    )) for idx in range(8)]
    results = concurrent_plans(jobs)
    assert all(rc == 0 for rc, _, _ in results), results
    code, out, err = run_cli(["status", "--state-dir", str(state), "--json"], cwd=repo)
    assert code == 0, err
    assert len(json.loads(out)["admitted_dispatches"]) == 8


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
    results = concurrent_plans([(repo, state, make_pre_plan_payload(
        repo, decision_id=f"claim-{idx}", meta={"role": "leaf-worker", "ticket": f"#{idx + 1}"},
        owner_session={"host": "agy", "session_id": f"parent-{idx}"},
    )) for idx, repo in enumerate(repos)])
    assert sorted(rc for rc, _, _ in results) == [0, 1], results
    assert "another project" in next(err for rc, _, err in results if rc == 1)
    with sqlite3.connect(state / "topology.sqlite3") as conn:
        assert conn.execute("SELECT count(*) FROM planned_dispatches").fetchone()[0] == 1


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
    for command in (["paths"], ["epic", "register", "#1"]):
        code, _, err = run_cli([*command, "--state-dir", str(unrelated)], cwd=repo)
        assert code == 1
        assert "unrelated" in err
    assert not (unrelated / "store.json").exists()


@pytest.mark.parametrize("command", [["paths"], ["epic", "register", "#42"]], ids=["paths", "register"])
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


@pytest.mark.parametrize("command", [["paths"], ["epic", "register", "#42"]], ids=["paths", "register"])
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


@pytest.mark.parametrize("role", ["leaf-worker", "reviewer"])
@pytest.mark.parametrize("status", ["released", "completed"])
def test_terminal_session_cannot_escalate_via_pre_plan(tmp_path: Path, role: str, status: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, _, err = run_cli(["session", "register", "--host", "codex", "--session-id", "child",
                            "--role", role, "--ticket", "#43"], cwd=repo)
    assert code == 0, err
    code, _, err = run_cli(["session", "release", "--host", "codex", "--session-id", "child",
                            "--status", status], cwd=repo)
    assert code == 0, err
    code, out, err = plan(repo, meta={"role": "reviewer", "ticket": "#44"},
                          owner_session={"host": "codex", "session_id": "child"})
    assert code == 1, out
    assert f"role '{role}'" in err and "cannot delegate" in err
    row = status_rows(repo)["historical_sessions"][0]
    assert (row["role"], row["status"]) == (role, status)


def test_multi_ticket_metadata_cannot_override_registration(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(["epic", "register", "#42"], cwd=repo)[0] == 0
    code, _, err = plan(repo, meta={"role": "leaf-worker", "epic": "#42", "ticket": "#43",
                                   "single_ticket": "true"})
    assert code == 1
    assert "agrein epic register '#42' --single-ticket" in err


def test_epic_coordinator_requires_owned_epic_in_registration_and_admission(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, _, err = run_cli(["session", "register", "--host", "agy", "--session-id", "ec",
                            "--role", "epic-coordinator"], cwd=repo)
    assert code == 1
    assert "epic" in err
    # Even legacy rows bypassing registration must fail closed.
    store = TopologyStore(load_config(start_dir=repo, env={}).roots)
    store.register_session(host="agy", session_id="ec", role="workstream-coordinator")
    with store.write_transaction() as conn:
        conn.execute("UPDATE sessions SET role = 'epic-coordinator' WHERE session_id = 'ec'")
    code, _, err = plan(repo, meta={"role": "leaf-worker", "epic": "#42", "ticket": "#43"},
                        owner_session={"host": "agy", "session_id": "ec"})
    assert code == 1
    assert "owned epic" in err


@pytest.mark.parametrize("origin", ["https://github.com/Xu-Hao/Example.git", "git@github.com:Xu-Hao/Example.git",
                                    "ssh://git@github.com/Xu-Hao/Example.git"])
def test_origin_issue_spellings_share_all_ownership_keys(tmp_path: Path, origin: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", origin], check=True)
    assert run_cli(["session", "register", "--host", "codex", "--session-id", "w1", "--role",
                    "leaf-worker", "--ticket", "43"], cwd=repo)[0] == 0
    code, _, err = run_cli(["session", "register", "--host", "codex", "--session-id", "w2", "--role",
                            "leaf-worker", "--ticket", "XU-HAO/EXAMPLE#43"], cwd=repo)
    assert code == 1
    assert "ticket #43" in err
    code, _, err = plan(repo, meta={"role": "leaf-worker", "ticket": "xu-hao/example#43"})
    assert code == 1
    assert "ticket #43" in err
    code, out, err = plan(repo, decision_id="external", meta={"role": "leaf-worker", "ticket": "Other-Org/Other-Repo#43"})
    assert code == 0, err
    assert json.loads(out)["ticket"] == "other-org/other-repo#43"
    assert run_cli(["epic", "register", "xu-hao/example#42", "--single-ticket"], cwd=repo)[0] == 0
    code, out, err = plan(repo, decision_id="single", meta={"role": "leaf-worker", "epic": "#42", "ticket": "#44"})
    assert code == 0, err
    assert json.loads(out)["epic"] == "#42"
    code, _, err = plan(repo, decision_id="snapshot", meta={"role": "epic-coordinator", "epic": "#50"},
                        active_routes=[{"route_id": "r50", "meta": {"role": "epic-coordinator", "epic": "Xu-Hao/Example#50"}}])
    assert code == 1
    assert "epic #50" in err
    assert run_cli(["session", "register", "--host", "agy", "--session-id", "ec", "--role",
                    "epic-coordinator", "--epic", "xu-hao/example#60"], cwd=repo)[0] == 0
    code, out, err = plan(repo, decision_id="scope", meta={"role": "leaf-worker", "epic": "#60", "ticket": "#61"},
                          owner_session={"host": "agy", "session_id": "ec"})
    assert code == 0, err
    assert json.loads(out)["epic"] == "#60"


def test_dispatch_binds_to_seen_route_then_releases_when_route_closes(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"},
                                  owner_session={"host": "agy", "session_id": "P1"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    route = route_for(first, "route-111")
    # Reconciliation persists even if this new duplicate dispatch is refused.
    bound_at = "2026-12-15T08:00:01Z"
    closed_at = "2026-12-15T08:00:01.000001Z"
    code, _, err = plan(repo, decision_id="duplicate", evaluated_at=bound_at, meta=first["meta"], active_routes=[route])
    assert code == 1
    assert "already actively owned" in err
    assert status_rows(repo)["admitted_dispatches"][0]["route_id"] == "route-111"
    code, _, err = plan(repo, decision_id="fresh", evaluated_at=closed_at, meta=first["meta"], active_routes=[])
    assert code == 0, err
    released, = status_rows(repo)["historical_dispatches"]
    assert (released["decision_id"], released["updated_at"]) == ("dec-1", closed_at)


def test_wall_clock_preserves_microseconds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 15, 8, 0, 1, 123456, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(validation, "datetime", Clock)
    code, out, err = run_cli(["epic", "register", "#42", "--json"], cwd=tmp_path)
    assert code == 0, err
    assert json.loads(out)["created_at"] == "2026-12-15T08:00:01.123456Z"


def write_router_events(root: Path, events: list[dict[str, object]]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    database = root / "routes.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS route_events (sequence INTEGER PRIMARY KEY, payload BLOB NOT NULL)")
        conn.executemany("INSERT INTO route_events(payload) VALUES (?)", [(json.dumps(event).encode(),) for event in events])
    return database


@pytest.mark.parametrize("router_database", [False, True], ids=["stdin", "router-db"])
@pytest.mark.parametrize(("older_time", "newer_time"), [
    ("2026-12-15T08:00:01Z", "2026-12-15T08:00:02Z"),
    ("2026-12-15T08:00:01.100000Z", "2026-12-15T08:00:01.900000Z"),
    ("2026-12-15T08:00:01Z", "2026-12-15T08:00:01Z"),
    ("2026-12-15T08:00:01Z", "2026-12-15T08:00:01.000001Z"),
], ids=["whole-seconds", "subsecond", "equal", "one-microsecond"])
def test_older_hook_cannot_release_concurrent_route_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, router_database: bool, older_time: str, newer_time: str,
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    meta = {"role": "leaf-worker", "ticket": "#43"}
    first = make_pre_plan_payload(repo, meta=meta)
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))
    assert code == 0, err
    route = route_for(first, "route-1")
    router_root = Path(first["state_root"])
    if router_database:
        write_router_events(router_root, [])

    before_write = Event()
    resume = Event()
    write_transaction = TopologyStore.write_transaction

    @contextmanager
    def pause_first_writer(store: TopologyStore):
        if not before_write.is_set():
            before_write.set()
            assert resume.wait(timeout=10), "older hook was never resumed"
        with write_transaction(store) as conn:
            yield conn

    monkeypatch.setattr(TopologyStore, "write_transaction", pause_first_writer)
    with ThreadPoolExecutor(max_workers=1) as executor:
        older = executor.submit(
            plan, repo, decision_id="older-hook", evaluated_at=older_time,
            meta={"role": "leaf-worker", "ticket": "#44"}, active_routes=[],
        )
        try:
            assert before_write.wait(timeout=10), "older hook never reached the write boundary"
            assert status_rows(repo)["admitted_dispatches"][0]["route_id"] is None
            if router_database:
                write_router_events(router_root, [{**route, "format": "agroute-route-v1"}])
            newer = make_pre_plan_payload(repo, decision_id="newer-hook", evaluated_at=newer_time,
                                          meta=meta, active_routes=[route])
            code, _, err = run_cli(["pre-plan", "--now", older_time], cwd=repo, stdin_text=json.dumps(newer))
            assert code == 1 and "already actively owned" in err
            newer_binding, = status_rows(repo)["admitted_dispatches"]
            assert (newer_binding["route_id"], newer_binding["updated_at"]) == ("route-1", newer_time)
        finally:
            resume.set()
        code, _, err = older.result(timeout=10)
    assert code == 0, err

    rows = status_rows(repo)
    claims = [row for row in rows["admitted_dispatches"] + rows["historical_dispatches"] if row["ticket"] == "#43"]
    assert claims == [newer_binding]
    duplicate = make_pre_plan_payload(repo, decision_id="duplicate", evaluated_at=older_time, meta=meta)
    code, out, err = run_cli(
        ["pre-plan", "--now", "2026-12-15T08:00:03Z"], cwd=repo, stdin_text=json.dumps(duplicate),
    )
    assert code == 1, out
    assert "already actively owned" in err
    assert "route-1" in err


def test_router_snapshot_is_read_inside_topology_write_transaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"})
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))
    assert code == 0, err
    write_router_events(Path(first["state_root"]), [{**route_for(first, "route-1"), "format": "agroute-route-v1"}])
    db_path = repo / ".git" / "agrein" / "topology.sqlite3"
    read_router_records = pre_plan._read_router_records

    def read_while_locked(parsed: pre_plan.ParsedPrePlan):
        with closing(sqlite3.connect(db_path, timeout=0)) as other_writer:
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                other_writer.execute("BEGIN IMMEDIATE")
        return read_router_records(parsed)

    monkeypatch.setattr(pre_plan, "_read_router_records", read_while_locked)
    code, _, err = plan(repo, decision_id="observe", meta={"role": "reviewer", "ticket": "#44"})
    assert code == 0, err
    bound, = [row for row in status_rows(repo)["admitted_dispatches"] if row["ticket"] == "#43"]
    assert bound["route_id"] == "route-1"


@pytest.mark.parametrize("close_time", ["2026-12-15T08:00:01Z", "2026-12-15T08:00:02Z"], ids=["older", "equal"])
def test_router_lifecycle_overrides_stdin_and_keeps_dispatch_timestamp_monotonic(
    tmp_path: Path, close_time: str,
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    meta = {"role": "leaf-worker", "ticket": "#43"}
    first = make_pre_plan_payload(repo, meta=meta)
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))
    assert code == 0, err
    route = route_for(first, "route-1")
    router_root = Path(first["state_root"])
    write_router_events(router_root, [{**route, "format": "agroute-route-v1"}])
    bound_at = "2026-12-15T08:00:02Z"
    code, _, err = plan(repo, decision_id="observe", evaluated_at=bound_at, meta=meta, active_routes=[route])
    assert code == 1 and "already actively owned" in err

    code, out, err = plan(repo, decision_id="missing-route", evaluated_at="2026-12-15T08:00:03Z", meta=meta)
    assert code == 1, out
    assert "already actively owned" in err and "route-1" in err
    bound, = status_rows(repo)["admitted_dispatches"]
    assert bound["updated_at"] == bound_at

    write_router_events(router_root, [{
        "format": "agroute-route-close-v1", "route_id": "route-1", "close_status": "done",
    }])
    code, _, err = plan(repo, decision_id="after-close", evaluated_at=close_time, meta=meta, active_routes=[route])
    assert code == 0, err
    released, = status_rows(repo)["historical_dispatches"]
    assert (released["route_id"], released["updated_at"]) == ("route-1", bound_at)


@pytest.mark.parametrize("terminal", ["agroute-route-close-v1", "agroute-route-stale-v1"])
def test_closed_unseen_router_route_releases_exact_decision(tmp_path: Path, terminal: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"},
                                  owner_session={"host": "agy", "session_id": "P1"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    record = {**route_for(first, "route-111"), "format": "agroute-route-v1"}
    database = write_router_events(Path(first["state_root"]), [record, {
        "format": terminal, "route_id": "route-111", "close_status": "cancelled",
    }])
    before = database.read_bytes()
    code, _, err = plan(repo, decision_id="fresh", meta=first["meta"], active_routes=[])
    assert code == 0, err
    assert database.read_bytes() == before
    assert status_rows(repo)["historical_dispatches"][0]["route_id"] == "route-111"


def test_route_correlation_does_not_bind_different_parent_or_role(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"},
                                  owner_session={"host": "agy", "session_id": "P1"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    bad = {**route_for(first, "unrelated"), "owner_session": {"host": "agy", "session_id": "P2"}}
    code, _, err = plan(repo, decision_id="probe", meta={"role": "reviewer", "ticket": "#43"}, active_routes=[bad])
    assert code == 0, err
    assert status_rows(repo)["admitted_dispatches"][0]["route_id"] is None
    bad = {**route_for(first, "wrong-role"), "meta": {"role": "reviewer", "ticket": "#43"}}
    assert plan(repo, decision_id="probe2", meta={"role": "reviewer", "ticket": "#44"}, active_routes=[bad])[0] == 0
    assert status_rows(repo)["admitted_dispatches"][0]["route_id"] is None


def test_replacement_keeps_separate_unbound_handoff_claim(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"},
                                  owner_session={"host": "agy", "session_id": "P1"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    route = route_for(first, "route-1")
    code, _, err = plan(repo, decision_id="dec-2", meta={**first["meta"], "handoff": "true"},
                        owner_session={"host": "agy", "session_id": "P2"}, active_routes=[route])
    assert code == 0, err
    code, _, err = plan(repo, decision_id="replacement", replaces="route-1", meta=first["meta"],
                        owner_session=first["owner_session"], active_routes=[route])
    assert code == 1
    assert "dec-2" in err
    rows = status_rows(repo)
    assert [d["decision_id"] for d in rows["admitted_dispatches"]] == ["dec-2"]
    assert [d["decision_id"] for d in rows["historical_dispatches"]] == ["dec-1"]
    code, _, err = plan(repo, decision_id="agreed", replaces="route-1", meta={**first["meta"], "handoff": "true"},
                        owner_session=first["owner_session"], active_routes=[route])
    assert code == 0, err
    assert {d["decision_id"] for d in status_rows(repo)["admitted_dispatches"]} == {"dec-2", "agreed"}


def test_unbound_claim_is_retained_until_explicit_dispatch_release(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert plan(repo, meta={"role": "leaf-worker", "ticket": "#43"})[0] == 0
    code, _, err = plan(repo, decision_id="next", evaluated_at="2030-01-01T00:00:00Z",
                        meta={"role": "leaf-worker", "ticket": "#43"}, replaces="unrelated", active_routes=[])
    assert code == 1
    assert "already actively owned" in err
    code, out, err = run_cli(["dispatch", "release", "--decision-id", "dec-1", "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["released_dispatch_ids"] == [1]
    assert plan(repo, decision_id="fresh", meta={"role": "leaf-worker", "ticket": "#43"})[0] == 0


@pytest.mark.parametrize("selector,value", [("--dispatch-id", "1"), ("--route-id", "route-1")])
def test_dispatch_release_selectors(tmp_path: Path, selector: str, value: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "reviewer", "ticket": "#43"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    assert plan(repo, decision_id="bind", meta={"role": "reviewer", "ticket": "#44"}, active_routes=[route_for(first, "route-1")])[0] == 0
    code, out, err = run_cli(["dispatch", "release", selector, value, "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["released_dispatch_ids"] == [1]
    assert [d["decision_id"] for d in status_rows(repo)["admitted_dispatches"]] == ["bind"]


@pytest.mark.parametrize("release", ["session", "dispatch"])
@pytest.mark.parametrize(("admitted_at", "earlier"), [
    ("2026-12-15T08:00:02Z", "2026-12-15T09:00:01+01:00"),
    ("2026-12-15T08:00:02.000001Z", "2026-12-15T09:00:02+01:00"),
], ids=["seconds", "one-microsecond"])
def test_dispatch_updates_cannot_move_its_timestamp_backward(
    tmp_path: Path, release: str, admitted_at: str, earlier: str,
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, _, err = plan(repo, evaluated_at=admitted_at, meta={"role": "leaf-worker", "ticket": "#43"})
    assert code == 0, err
    code, _, err = run_cli([
        "session", "register", "--host", "codex", "--session-id", "worker",
        "--role", "leaf-worker", "--ticket", "#43", "--route-id", "route-1", "--now", earlier,
    ], cwd=repo)
    assert code == 0, err
    bound, = status_rows(repo)["admitted_dispatches"]
    assert (bound["status"], bound["updated_at"]) == ("bound", admitted_at)

    command = (
        ["session", "release", "--host", "codex", "--session-id", "worker"]
        if release == "session"
        else ["dispatch", "release", "--route-id", "route-1"]
    )
    code, _, err = run_cli([*command, "--now", earlier], cwd=repo)
    assert code == 0, err
    released, = status_rows(repo)["historical_dispatches"]
    assert released["updated_at"] == admitted_at


@pytest.mark.parametrize("role, reference", [("leaf-worker", "ticket"), ("epic-coordinator", "epic")])
@pytest.mark.parametrize("decision_fields", [{}, {"decision_id": None}], ids=["omitted", "null"])
def test_switched_route_owns_its_target_without_correlating_a_decision(
    tmp_path: Path, role: str, reference: str, decision_fields: dict[str, object],
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    meta = {"role": role, reference: "#43"}
    code, _, err = plan(repo, decision_id="pending", meta=meta)
    assert code == 0, err
    route = {
        "route_id": "continued-route", "route_status": "routed", "switched_from": "previous-route",
        "meta": meta, **decision_fields,
    }
    code, _, err = plan(repo, decision_id="unrelated", meta={"role": role, reference: "#44"}, active_routes=[route])
    assert code == 0, err
    pending, = [row for row in status_rows(repo)["admitted_dispatches"] if row["decision_id"] == "pending"]
    assert pending["route_id"] is None

    code, out, err = plan(repo, decision_id="duplicate", meta=meta, active_routes=[route])
    assert code == 1, out
    assert f"{reference} #43 is already actively owned by {role} active route continued-route" in err
    assert "--replaces continued-route" in err


@pytest.mark.parametrize("field,value", [
    ("active_routes", None), ("active_routes", {}), ("active_routes", [None]),
    ("active_routes", [{"route_id": "continued", "decision_id": ""}]),
    ("active_routes", [{"route_id": "continued", "decision_id": 123}]),
    ("active_routes", [{"route_id": "continued", "decision_id": True}]),
    ("active_routes", [{"route_id": None, "decision_id": None}]),
    ("owner_session", {"host": "agy"}), ("owner_session", {"session_id": "s1"}),
    ("owner_session", {"host": "agy", "session_id": ""}),
    ("owner_session", {"host": "unknown", "session_id": "s1"}),
    ("owner_session", {"host": "agy", "session_id": "bad\nvalue"}),
    ("owner_session", []), ("evaluated_at", None), ("evaluated_at", "bad"),
    ("host_agent", "unknown"), ("target_agent", 7), ("target_agent", "unknown"),
    ("decision_id", ""), ("decision_id", None), ("decision_id", 123), ("decision_id", True),
    ("meta", None), ("meta", []), ("meta", {"role": 7}),
    ("profile", 7), ("replaces", 7),
])
def test_pre_plan_strict_payload_types(tmp_path: Path, field: str, value: object) -> None:
    repo = init_git_repo(tmp_path / "repo")
    payload = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"})
    payload[field] = value
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 1, out
    assert field in err
    assert not (repo / ".git" / "agrein").exists()


def test_pre_plan_requires_active_routes_but_accepts_valid_empty_list(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    payload = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"})
    del payload["active_routes"]
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 1
    assert "active_routes" in err
    payload["active_routes"] = []
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))[0] == 0


def test_missing_role_does_not_scrape_explicit_prompt(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    payload = make_pre_plan_payload(repo, meta={"epic": "#42", "ticket": "#43"})
    payload["prompt"] = "You are the assigned leaf-worker for epic #42 ticket #43"
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 1
    assert "missing meta.role" in err
    assert not (repo / ".git" / "agrein").exists()


def test_dispatch_lookup_key_is_indexed_and_unique(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "reviewer", "ticket": "#43"},
                                  owner_session={"host": "agy", "session_id": "P1"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    store = TopologyStore(load_config(start_dir=repo, env={}).roots)
    with store.write_transaction() as conn:
        indexes = conn.execute("PRAGMA index_list(planned_dispatches)").fetchall()
        keys = [([row["name"] for row in conn.execute(f"PRAGMA index_info({index['name']})")], index["unique"]) for index in indexes]
        assert (["decision_id", "host_agent", "owner_session_id", "created_at"], 1) in keys
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("""INSERT INTO planned_dispatches (
                decision_id, host_agent, target_agent, owner_session_id, child_role, ticket, status, created_at, updated_at
                ) SELECT decision_id, host_agent, target_agent, owner_session_id, child_role, ticket, status, created_at, updated_at
                FROM planned_dispatches LIMIT 1""")
    row = status_rows(repo)["admitted_dispatches"][0]
    assert {key: row[key] for key in ("decision_id", "host_agent", "owner_session_id", "created_at")} == {
        "decision_id": "dec-1", "host_agent": "agy", "owner_session_id": "P1", "created_at": first["evaluated_at"]}


def test_two_parent_reviewers_bind_only_their_own_dispatch(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    jobs = [(repo, repo / ".git" / "agrein", make_pre_plan_payload(
        repo, decision_id=f"dec-{parent}", meta={"role": "reviewer", "ticket": "#43"},
        owner_session={"host": "agy", "session_id": parent},
    )) for parent in ("P1", "P2")]
    for code, _, err in concurrent_plans(jobs):
        assert code == 0, err
    code, _, err = run_cli(["session", "register", "--host", "codex", "--session-id", "child1", "--role", "reviewer",
                            "--ticket", "#43", "--parent-session-id", "P1", "--route-id", "route-P1", "--worker-name", "review-one"], cwd=repo)
    assert code == 0, err
    rows = {d["decision_id"]: d for d in status_rows(repo)["admitted_dispatches"]}
    assert rows["dec-P1"]["status"] == "bound"
    assert rows["dec-P1"]["route_id"] == "route-P1"
    assert rows["dec-P2"]["status"] == "admitted"
    assert rows["dec-P2"]["route_id"] is None
    code, out, err = run_cli(["session", "show", "--host", "codex", "--session-id", "child1", "--json"], cwd=repo)
    assert code == 0, err
    row = json.loads(out)
    expected = {"parent_session_id": "P1", "route_id": "route-P1", "worker_name": "review-one"}
    assert {key: row[key] for key in expected} == expected
    row = next(s for s in status_rows(repo)["active_sessions"] if s["session_id"] == "child1")
    assert {key: row[key] for key in expected} == expected


def test_session_binds_oldest_admission_within_a_second(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    whole = "2026-12-15T08:00:01Z"
    for decision, timestamp in [("later", "2026-12-15T08:00:01.000001Z"), ("earlier", whole)]:
        code, _, err = plan(repo, decision_id=decision, evaluated_at=timestamp, meta={"role": "reviewer", "ticket": "#43"},
                            owner_session={"host": "agy", "session_id": "P1"})
        assert code == 0, err
    code, _, err = run_cli(["session", "register", "--host", "codex", "--session-id", "child", "--role", "reviewer",
                            "--ticket", "#43", "--parent-session-id", "P1", "--route-id", "route-1", "--now", whole],
                           cwd=repo)
    assert code == 0, err
    rows = status_rows(repo)
    bound, = [row for row in rows["admitted_dispatches"] if row["route_id"] == "route-1"]
    assert bound["decision_id"] == "earlier"
    assert [row["session_id"] for row in rows["active_sessions"]] == ["child", "P1"]


@pytest.mark.parametrize("extra", [["--parent-session-id", "P2"], ["--role", "leaf-worker"],
                                   ["--role", "workstream-coordinator"], ["--host", "claude"]])
def test_session_route_binding_rejects_conflicting_parent_role_or_target(tmp_path: Path, extra: list[str]) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "reviewer", "ticket": "#43"},
                                  owner_session={"host": "agy", "session_id": "P1"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    assert plan(repo, decision_id="bind", meta={"role": "reviewer", "ticket": "#44"}, active_routes=[route_for(first, "route-P1")])[0] == 0
    code, _, err = run_cli(["session", "register", "--host", "codex", "--session-id", "wrong", "--role", "reviewer",
                            "--ticket", "#43", "--parent-session-id", "P1", "--route-id", "route-P1", *extra], cwd=repo)
    assert code == 1
    assert "conflict" in err
    assert all(s["session_id"] != "wrong" for s in status_rows(repo)["active_sessions"])


@pytest.mark.parametrize("role", ["leaf-worker", "reviewer"])
@pytest.mark.parametrize("use_env", [False, True])
def test_epic_registration_verifies_session_role(tmp_path: Path, role: str, use_env: bool) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(["epic", "register", "#42"], cwd=repo)[0] == 0
    assert run_cli(["session", "register", "--host", "codex", "--session-id", "child", "--role", role, "--ticket", "#43"], cwd=repo)[0] == 0
    assert run_cli(["session", "release", "--host", "codex", "--session-id", "child"], cwd=repo)[0] == 0
    args = [] if use_env else ["--host", "codex", "--session-id", "child"]
    env = {"AGREIN_SESSION_ID": "child", "AGREIN_HOST": "codex"} if use_env else {}
    code, _, err = run_cli(["epic", "register", "#42", "--single-ticket", *args], cwd=repo, env=env)
    assert code == 1
    assert "cannot register" in err
    assert status_rows(repo)["epics"][0]["multi_ticket"] is True


def test_epic_registration_records_verified_coordinator_or_operator(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(["session", "register", "--host", "agy", "--session-id", "P1", "--role", "workstream-coordinator"], cwd=repo)[0] == 0
    code, out, err = run_cli(["epic", "register", "#42", "--single-ticket", "--session-id", "P1", "--host", "agy", "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["registered_by"] == "agy:P1"
    code, out, err = run_cli(["epic", "register", "#50", "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["registered_by"] == "operator"
    code, _, err = run_cli(["epic", "register", "#51", "--session-id", "missing", "--host", "agy"], cwd=repo)
    assert code == 1
    assert "session not found" in err


def test_explicit_config_and_independent_state_writes(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    custom = tmp_path / "custom"
    custom.mkdir()
    config = custom / "agrein.toml"
    config.write_text('[policy]\nrequire_routed_spawns = true\n[profiles]\nreviewer = "review"\n')
    code, out, err = run_cli(["config", "show", "--config", str(config), "--json"], cwd=repo)
    assert code == 0, err
    assert json.loads(out)["config_path"] == str(config)
    assert json.loads(out)["profiles"] == {"reviewer": "review"}
    assert json.loads(out)["policy"]["require_routed_spawns"] is True
    a, b = tmp_path / "state-a", tmp_path / "state-b"
    for state, sid in ((a, "A"), (b, "B")):
        code, _, err = run_cli(["session", "register", "--host", "agy", "--session-id", sid,
                                "--role", "workstream-coordinator", "--state-dir", str(state)], cwd=repo)
        assert code == 0, err
    before_b = {p.name: p.read_bytes() for p in b.iterdir() if p.is_file()}
    assert run_cli(["epic", "register", "#42", "--state-dir", str(a)], cwd=repo)[0] == 0
    assert {p.name: p.read_bytes() for p in b.iterdir() if p.is_file()} == before_b
    for state, sid, epics in ((a, "A", ["#42"]), (b, "B", [])):
        code, out, err = run_cli(["status", "--state-dir", str(state), "--json"], cwd=repo)
        assert code == 0, err
        data = json.loads(out)
        assert [s["session_id"] for s in data["active_sessions"]] == [sid]
        assert [e["epic"] for e in data["epics"]] == epics


@pytest.mark.parametrize("exception,allowed", [(None, False), ("wrong-replacement", False), ("replace", True), ("handoff", True), ("false-handoff", False)])
def test_epic_snapshot_ownership_and_exceptions(tmp_path: Path, exception: str | None, allowed: bool) -> None:
    repo = init_git_repo(tmp_path / "repo")
    meta = {"role": "epic-coordinator", "epic": "#42"}
    if exception in ("handoff", "false-handoff"):
        meta["handoff"] = "true" if exception == "handoff" else "false"
    replaces = {"replace": "route-42", "wrong-replacement": "other"}.get(exception)
    code, _, err = plan(repo, meta=meta, replaces=replaces, active_routes=[{
        "route_id": "route-42", "meta": {"role": "epic-coordinator", "epic": "#42"}}])
    assert code == (0 if allowed else 1), err
    if not allowed:
        assert "epic #42 is already actively owned" in err
        assert "--replaces route-42" in err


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
            if sql.startswith("SELECT * FROM sessions") and not changed:
                rows = result.fetchall()
                changed = True
                # A separate WAL writer commits between the table reads.
                with sqlite3.connect(store.db_path) as writer:
                    writer.execute("UPDATE sessions SET status = 'released'")
                    writer.execute("INSERT INTO epics VALUES ('#42', 1, 'operator', 'now', 'now')")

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
    assert result["epics"] == []


def test_sparse_replacement_does_not_consume_remaining_handoff(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    owner = {"host": "agy", "session_id": "P1"}
    meta = {"role": "leaf-worker", "ticket": "#43"}
    assert plan(repo, decision_id="old", meta=meta, owner_session=owner)[0] == 0
    assert plan(repo, decision_id="handoff", meta={**meta, "handoff": "true"}, owner_session=owner)[0] == 0
    assert run_cli(["dispatch", "release", "--decision-id", "old"], cwd=repo)[0] == 0
    code, _, err = plan(repo, decision_id="replacement", meta=meta, owner_session=owner,
                        replaces="old-route", active_routes=[{"route_id": "old-route", "meta": meta}])
    assert code == 1
    assert "handoff" in err
    assert [d["decision_id"] for d in status_rows(repo)["admitted_dispatches"]] == ["handoff"]


def test_inherited_epic_dispatch_correlates_with_router_meta(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(["session", "register", "--host", "agy", "--session-id", "ec", "--role", "epic-coordinator", "--epic", "#42"], cwd=repo)[0] == 0
    first = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"},
                                  owner_session={"host": "agy", "session_id": "ec"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    assert plan(repo, decision_id="observe", evaluated_at="2026-12-15T08:00:01Z",
                meta={"role": "reviewer", "ticket": "#44"}, active_routes=[route_for(first, "route-43")])[0] == 0
    row = next(d for d in status_rows(repo)["admitted_dispatches"] if d["decision_id"] == "dec-1")
    assert (row["epic"], row["route_id"]) == ("#42", "route-43")
    code, _, err = plan(repo, decision_id="after-close", evaluated_at="2026-12-15T08:00:02Z",
                        meta=first["meta"], owner_session=first["owner_session"])
    assert code == 0, err


def test_admitted_route_with_active_session_is_not_released(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    first = make_pre_plan_payload(repo, meta={"role": "leaf-worker", "ticket": "#43"})
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(first))[0] == 0
    assert run_cli(["session", "register", "--host", "codex", "--session-id", "attached", "--role", "workstream-coordinator", "--route-id", "route-43"], cwd=repo)[0] == 0
    assert plan(repo, decision_id="observe", meta={"role": "reviewer", "ticket": "#44"}, active_routes=[route_for(first, "route-43")])[0] == 0
    code, _, err = plan(repo, decision_id="duplicate", evaluated_at="2026-12-15T08:00:02Z",
                        meta=first["meta"], active_routes=[])
    assert code == 1
    assert "already actively owned" in err
    assert status_rows(repo)["historical_dispatches"] == []
