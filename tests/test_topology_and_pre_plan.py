"""Behavioral tests for agrein worktree state, config, SQLite store, CLI, and pre-plan."""

import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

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
    assert Path(paths["identity_path"]) == (proj / ".agrein" / "project.json").resolve()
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
    assert "--meta role=epic-coordinator --meta epic=#58" in err
    assert "agrein epic register #58 --single-ticket" in err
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

    # 6. meta.single_ticket="true" also allows direct dispatch.
    payload_meta_single = make_pre_plan_payload(
        repo,
        decision_id="dec-meta-single",
        meta={"role": "leaf-worker", "epic": "#300", "ticket": "#301", "single_ticket": "true"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    code, out, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload_meta_single))
    assert code == 0, err
    assert json.loads(out)["ticket"] == "#301"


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


def test_pre_plan_atomic_serialization_under_concurrent_subprocesses(tmp_path: Path) -> None:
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
            owner_session={"host": "agy", "session_id": f"top-{idx}"},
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
