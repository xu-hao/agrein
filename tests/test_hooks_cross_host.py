"""Behavioral tests for Layer 2 cross-host ``agrein hook`` lifecycle enforcement."""

import io
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from agrein.cli import main as cli_main
from agrein.config import load_config
from agrein.hooks import infer_host, run_hook
from agrein.store import TopologyStore

ROOT = Path(__file__).resolve().parents[1]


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
        k: v
        for k, v in os.environ.items()
        if not k.startswith("AGREIN_")
        and not k.startswith("AGROUTE_")
        and k
        not in (
            "CLAUDE_ENV_FILE",
            "CLAUDE_PROJECT_DIR",
            "CLAUDE_PLUGIN_ROOT",
            "CLAUDECODE",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_SESSION_ID",
            "CODEX_THREAD_ID",
            "CODEX_SESSION_ID",
            "PLUGIN_ROOT",
            "PLUGIN_DATA",
            "AGY_CONVERSATION_ID",
            "ANTIGRAVITY_CONVERSATION_ID",
        )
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
    import subprocess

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
    target_agent: str = "agy",
    execution_mode: str = "native",
    decision_id: str = "dec-1",
    owner_session: dict[str, str] | None = None,
    active_routes: list[dict[str, object]] | None = None,
    evaluated_at: str = "2026-12-15T09:00:00Z",
) -> dict[str, object]:
    return {
        "format": "agroute-pre-plan-v1",
        "evaluated_at": evaluated_at,
        "capture_root": str(capture_root),
        "state_root": str(capture_root / ".git" / "agroute"),
        "host_agent": host_agent,
        "target_agent": target_agent,
        "execution_mode": execution_mode,
        "profile": None,
        "decision_id": decision_id,
        "howhard_cell": {"model": "gemini-2.5-pro", "effort": "high"},
        "resolved_target": {"agent": target_agent, "model": "gemini-2.5-pro", "effort": "high", "surface": execution_mode},
        "needs_review": False,
        "cap_met": True,
        "role": "Task Worker",
        "subagent_type": None,
        "workspace": "inherit",
        "replaces": None,
        "prompt": "Execute ticket.",
        "meta": {} if meta is None else meta,
        "owner_session": owner_session,
        "owner_process": {"pid": os.getpid()},
        "active_routes": [] if active_routes is None else active_routes,
    }


def write_router_events(router_root: Path, events: list[dict[str, object]]) -> Path:
    router_root.mkdir(parents=True, exist_ok=True)
    db_path = router_root / "routes.sqlite3"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS route_events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL)"
        )
        for event in events:
            conn.execute("INSERT INTO route_events (payload) VALUES (?)", (json.dumps(event),))
    return db_path


def status_json(repo: Path) -> dict[str, object]:
    code, out, err = run_cli(["status", "--json"], cwd=repo)
    assert code == 0, err
    return json.loads(out)


# ---------------------------------------------------------------------------
# 1. Fail-open behavior, root discovery, and non-project isolation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw_stdin", ["", "   ", "not-json{", "[]", '"scalar"'])
@pytest.mark.parametrize("event", ["session-start", "pre-tool", "post-tool", "pre-invocation", "stop", "session-end"])
def test_hooks_fail_open_on_empty_or_malformed_stdin(tmp_path: Path, event: str, raw_stdin: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, out, err = run_cli(["hook", event], cwd=repo, stdin_text=raw_stdin)
    assert code == 0, err
    assert json.loads(out) == {}


def test_hook_workspace_discovery_uses_payload_cwd_or_workspace_paths_and_refuses_symlinks(tmp_path: Path) -> None:
    plugin_dir = init_git_repo(tmp_path / "plugin-root")
    project = init_git_repo(tmp_path / "target-project")
    other_project = init_git_repo(tmp_path / "other-project")

    # Antigravity invokes hooks with process cwd set to PLUGIN_ROOT, supplying workspacePaths.
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "agy"],
        cwd=plugin_dir,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-ws-1",
                "workspacePaths": [str(tmp_path / "nonexistent"), str(project)],
            }
        ),
    )
    assert code == 0, err
    assert "workstream-coordinator" in json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert not (plugin_dir / ".git" / "agrein").exists()
    assert [s["session_id"] for s in status_json(project)["active_sessions"]] == ["agy-ws-1"]

    # Explicit payload cwd takes precedence over workspacePaths.
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=plugin_dir,
        stdin_text=json.dumps(
            {
                "session_id": "claude-ws-2",
                "cwd": str(other_project),
                "workspacePaths": [str(project)],
            }
        ),
    )
    assert code == 0, err
    assert "workstream-coordinator" in json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert [s["session_id"] for s in status_json(other_project)["active_sessions"]] == ["claude-ws-2"]

    # Symlinked payload cwd fails open without creating state in target.
    sym_target = init_git_repo(tmp_path / "sym-target")
    sym_cwd = tmp_path / "sym-cwd"
    sym_cwd.symlink_to(sym_target)
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=plugin_dir,
        stdin_text=json.dumps({"session_id": "bad-sym", "cwd": str(sym_cwd)}),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert not (sym_target / ".git" / "agrein").exists()


def test_session_start_does_not_pollute_non_project_directory(tmp_path: Path) -> None:
    plain = tmp_path / "plain-dir"
    plain.mkdir()
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=plain,
        stdin_text=json.dumps({"session_id": "plain-1", "cwd": str(plain)}),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert not (plain / ".agrein").exists()

    # With agrein.toml present, non-git directories do initialize cleanly.
    (plain / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = false\n", encoding="utf-8")
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=plain,
        stdin_text=json.dumps({"session_id": "plain-1", "cwd": str(plain)}),
    )
    assert code == 0, err
    assert "workstream-coordinator" in json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert (plain / ".agrein" / "topology.sqlite3").is_file()


# ---------------------------------------------------------------------------
# 2. SessionStart across hosts, host inference, and role preservation
# ---------------------------------------------------------------------------


def test_session_start_outputs_host_contracts_env_file_and_preserves_roles(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    claude_env = tmp_path / "claude.env"

    # Claude inferred automatically from session_id.
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "c-top-1", "cwd": str(repo)}),
        env={"CLAUDE_ENV_FILE": str(claude_env)},
    )
    assert code == 0, err
    parsed = json.loads(out)
    assert parsed == {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "agrein topology: role=workstream-coordinator",
        }
    }
    env_text = claude_env.read_text(encoding="utf-8")
    assert "export AGREIN_SESSION_ID=c-top-1\n" in env_text
    assert "export AGREIN_ROLE=workstream-coordinator\n" in env_text

    # Codex inferred from thread_id.
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-top-1", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=workstream-coordinator"

    # Antigravity inferred from conversationId, emitting strict protojson.
    assert run_cli(
        [
            "session",
            "register",
            "--host",
            "agy",
            "--session-id",
            "agy-ec-58",
            "--role",
            "epic-coordinator",
            "--epic",
            "#58",
            "--route-id",
            "route-111111111111",
        ],
        cwd=repo,
    )[0] == 0
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"conversationId": "agy-ec-58", "cwd": str(repo)}),
    )
    assert code == 0, err
    agy_out = json.loads(out)
    assert agy_out == {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "agrein topology: role=epic-coordinator epic=#58 route=route-111111111111"
                }
            }
        ]
    }

    # Terminal leaf-worker and reviewer roles are preserved across session-start resumes (never promoted).
    for role, sid, ticket in (("leaf-worker", "c-leaf-60", "#60"), ("reviewer", "c-rev-60", "#60")):
        assert run_cli(
            ["session", "register", "--host", "claude", "--session-id", sid, "--role", role, "--ticket", ticket],
            cwd=repo,
        )[0] == 0
        assert run_cli(
            ["session", "release", "--host", "claude", "--session-id", sid, "--status", "completed"],
            cwd=repo,
        )[0] == 0
        code, out, err = run_cli(
            ["hook", "session-start", "--host", "claude"],
            cwd=repo,
            stdin_text=json.dumps({"session_id": sid, "cwd": str(repo)}),
        )
        assert code == 0, err
        assert f"role={role} ticket={ticket}" in json.loads(out)["hookSpecificOutput"]["additionalContext"]
        show_code, show_out, _ = run_cli(["session", "show", "--host", "claude", "--session-id", sid, "--json"], cwd=repo)
        assert show_code == 0
        show_data = json.loads(show_out)
        assert show_data["role"] == role
        assert show_data["status"] == "completed"


def test_session_start_surfaces_managed_coord_baton_metadata(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    managed = {
        "AGREIN_COORD_MANAGED": "1",
        "AGREIN_BATON_WORKSTREAM": "release#2",
        "AGREIN_BATON_GENERATION": "3",
        "AGREIN_ROLE": "workstream-coordinator",
    }
    expected = "agrein coord: managed coordinator workstream=release#2 generation=3"

    # Claude Code: metadata in additionalContext AND a visible top-level systemMessage.
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "c-managed-1", "cwd": str(repo)}),
        env={**managed, "AGREIN_HOST": "claude"},
    )
    assert code == 0, err
    parsed = json.loads(out)
    assert parsed["systemMessage"] == f"{expected} host=claude"
    assert parsed["hookSpecificOutput"]["additionalContext"] == (
        f"agrein topology: role=workstream-coordinator; {expected} host=claude"
    )

    # Codex: metadata in additionalContext only (no Claude-only systemMessage key).
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-managed-1", "cwd": str(repo)}),
        env={**managed, "AGREIN_HOST": "codex"},
    )
    assert code == 0, err
    parsed = json.loads(out)
    assert "systemMessage" not in parsed
    assert parsed["hookSpecificOutput"]["additionalContext"].endswith(f"{expected} host=codex")

    # Antigravity: metadata in the injected system step.
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"conversationId": "agy-managed-1", "cwd": str(repo)}),
        env={**managed, "AGREIN_HOST": "agy"},
    )
    assert code == 0, err
    step = json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert step.endswith(f"{expected} host=agy")

    # Malformed managed metadata is omitted instead of failing the hook.
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "c-managed-2", "cwd": str(repo)}),
        env={**managed, "AGREIN_HOST": "claude", "AGREIN_BATON_GENERATION": "zero"},
    )
    assert code == 0, err
    assert json.loads(out) == {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "agrein topology: role=workstream-coordinator",
        }
    }


def test_claude_env_file_rejects_unsafe_session_id_and_symlinks(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    env_file = tmp_path / "claude.env"
    code, _, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "bad;rm -rf /", "cwd": str(repo)}),
        env={"CLAUDE_ENV_FILE": str(env_file)},
    )
    assert code == 0, err
    assert not env_file.exists()

    real_target = tmp_path / "real.env"
    sym_env = tmp_path / "sym.env"
    sym_env.symlink_to(real_target)
    code, _, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "safe-sid-1", "cwd": str(repo)}),
        env={"CLAUDE_ENV_FILE": str(sym_env)},
    )
    assert code == 0, err
    assert not real_target.exists()


# ---------------------------------------------------------------------------
# 3. Antigravity PreInvocation debouncing & compaction re-injection
# ---------------------------------------------------------------------------


def test_pre_invocation_debouncing_state_change_and_compaction(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    art_dir = tmp_path / "agy-state" / "brain" / "agy-worker-1"
    art_dir.mkdir(parents=True)

    # Unregistered session returns {} without creating state file.
    code, out, err = run_cli(
        ["hook", "pre-invocation"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-worker-1",
                "invocationNum": 0,
                "initialNumSteps": 1,
                "artifactDirectoryPath": str(art_dir),
                "cwd": str(repo),
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert not (art_dir / "scratch" / ".agrein_hook_state.json").exists()

    # Register leaf-worker and verify first turn invocationNum == 0 injects strict protojson.
    assert run_cli(
        [
            "session",
            "register",
            "--host",
            "agy",
            "--session-id",
            "agy-worker-1",
            "--role",
            "leaf-worker",
            "--epic",
            "#58",
            "--ticket",
            "#60",
        ],
        cwd=repo,
    )[0] == 0

    code, out, err = run_cli(
        ["hook", "pre-invocation"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-worker-1",
                "invocationNum": 0,
                "initialNumSteps": 2,
                "artifactDirectoryPath": str(art_dir),
                "cwd": str(repo),
            }
        ),
    )
    assert code == 0, err
    res1 = json.loads(out)
    assert set(res1) == {"injectSteps", "terminationBehavior"}
    assert res1["terminationBehavior"] == ""
    assert "role=leaf-worker epic=#58 ticket=#60" in res1["injectSteps"][0]["systemMessage"]["systemMessage"]

    # Intermediate tool round (invocationNum > 0) is debounced.
    code, out, err = run_cli(
        ["hook", "pre-invocation"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-worker-1",
                "invocationNum": 1,
                "initialNumSteps": 2,
                "artifactDirectoryPath": str(art_dir),
                "cwd": str(repo),
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}

    # Subsequent turn with unchanged state and increasing initialNumSteps is debounced.
    code, out, err = run_cli(
        ["hook", "pre-invocation"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-worker-1",
                "invocationNum": 0,
                "initialNumSteps": 14,
                "artifactDirectoryPath": str(art_dir),
                "cwd": str(repo),
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}

    # Compaction drops initialNumSteps from 14 -> 2: must re-inject!
    code, out, err = run_cli(
        ["hook", "pre-invocation"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-worker-1",
                "invocationNum": 0,
                "initialNumSteps": 2,
                "artifactDirectoryPath": str(art_dir),
                "cwd": str(repo),
            }
        ),
    )
    assert code == 0, err
    res_compact = json.loads(out)
    assert "role=leaf-worker epic=#58 ticket=#60" in res_compact["injectSteps"][0]["systemMessage"]["systemMessage"]

    # Topology change in store (e.g. route_id attached) re-injects even without compaction!
    assert run_cli(
        [
            "session",
            "register",
            "--host",
            "agy",
            "--session-id",
            "agy-worker-1",
            "--role",
            "leaf-worker",
            "--epic",
            "#58",
            "--ticket",
            "#60",
            "--route-id",
            "route-abcdef123456",
        ],
        cwd=repo,
    )[0] == 0
    code, out, err = run_cli(
        ["hook", "pre-invocation"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-worker-1",
                "invocationNum": 0,
                "initialNumSteps": 6,
                "artifactDirectoryPath": str(art_dir),
                "cwd": str(repo),
            }
        ),
    )
    assert code == 0, err
    assert "route=route-abcdef123456" in json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"]


# ---------------------------------------------------------------------------
# 4. PreToolUse delegation enforcement & allow-listing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["leaf-worker", "reviewer"])
def test_pre_tool_blocks_leaf_worker_and_reviewer_delegation_across_hosts(tmp_path: Path, role: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "agy-w", "--role", role, "--ticket", "#60"],
        cwd=repo,
    )[0] == 0
    assert run_cli(
        ["session", "register", "--host", "claude", "--session-id", "claude-w", "--role", role, "--ticket", "#61"],
        cwd=repo,
    )[0] == 0

    # Antigravity denials use strict camelCase protojson {"decision": "deny", "reason": ...}.
    agy_blocked = [
        {"toolCall": {"name": "swarm", "args": {"action": "add", "name": "helper", "brief": "do it"}}},
        {"toolCall": {"name": "invoke_subagent", "args": {"Prompt": "delegate"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agr plan --decision d.json"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agr exec route-111111111111 -- echo hi"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "FOO=1 env /usr/bin/codex exec 'hi'"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo ok && claude -p 'hi'"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agy --disable-slash-commands -p 'baseline'"}}},
    ]
    for call in agy_blocked:
        code, out, err = run_cli(
            ["hook", "pre-tool", "--host", "agy"],
            cwd=repo,
            stdin_text=json.dumps({"conversationId": "agy-w", "cwd": str(repo), **call}),
        )
        assert code == 0, err
        res = json.loads(out)
        assert set(res) == {"decision", "reason"}
        assert res["decision"] == "deny"
        assert "agy-w" in res["reason"]
        assert role in res["reason"]
        assert "#60" in res["reason"]

    # Claude denials use hookSpecificOutput.permissionDecision = "deny".
    claude_blocked = [
        {"tool_name": "Agent", "tool_input": {"prompt": "do work"}},
        {"tool_name": "spawn_agent", "tool_input": {"prompt": "do work"}},
        {"tool_name": "Bash", "tool_input": {"command": "sh -c 'codex exec \"run\"'"}},
        {"tool_name": "Bash", "tool_input": {"command": "claude --print 'delegate'"}},
        {"tool_name": "Bash", "tool_input": {"command": "agy --prompt 'delegate'"}},
    ]
    for call in claude_blocked:
        code, out, err = run_cli(
            ["hook", "pre-tool", "--host", "claude"],
            cwd=repo,
            stdin_text=json.dumps({"session_id": "claude-w", "cwd": str(repo), **call}),
        )
        assert code == 0, err
        res = json.loads(out)
        assert res["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
        assert res["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "claude-w" in res["hookSpecificOutput"]["permissionDecisionReason"]
        assert role in res["hookSpecificOutput"]["permissionDecisionReason"]

    # Non-worker commands and non-spawn swarm actions MUST be allowed ({}).
    allowed_agy = [
        {"toolCall": {"name": "swarm", "args": {"action": "status"}}},
        {"toolCall": {"name": "swarm", "args": {"action": "models"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agy plugin validate /tmp/pkg --json"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "claude plugin validate /tmp/pkg --strict"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "codex plugin list"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agr list --json"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agr show route-111111111111"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'fix codex exec check'"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q -k 'agy -p'"}}},
    ]
    for call in allowed_agy:
        code, out, err = run_cli(
            ["hook", "pre-tool", "--host", "agy"],
            cwd=repo,
            stdin_text=json.dumps({"conversationId": "agy-w", "cwd": str(repo), **call}),
        )
        assert code == 0, err
        assert json.loads(out) == {}, f"Unexpected denial for {call}: {out}"

    # Terminal released/completed leaf-worker / reviewer and AGREIN_ROLE fallback remain blocked.
    assert run_cli(["session", "release", "--host", "agy", "--session-id", "agy-w"], cwd=repo)[0] == 0
    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-w",
                "cwd": str(repo),
                "toolCall": {"name": "invoke_subagent", "args": {"Prompt": "retry"}},
            }
        ),
    )
    assert code == 0 and json.loads(out)["decision"] == "deny"

    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "env-only",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "help"},
            }
        ),
        env={"AGREIN_ROLE": role, "AGREIN_TICKET": "#77"},
    )
    assert code == 0
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "#77" in json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]


def test_pre_tool_require_routed_spawns_policy(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")

    # Register top-level coordinator.
    assert run_cli(
        ["hook", "session-start", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps({"conversationId": "coord-1", "cwd": str(repo)}),
    )[0] == 0

    # Unrouted native & CLI worker launches are denied; agr plan and stateless baseline are allowed.
    for blocked in (
        {"toolCall": {"name": "swarm", "args": {"action": "add", "name": "w1", "brief": "do #60"}}},
        {"toolCall": {"name": "invoke_subagent", "args": {"Prompt": "do #60"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "codex exec 'do #60'"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "claude -p 'do #60'"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agy -p 'do #60'"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agr exec route-deadbeef0000 -- echo x"}}},
    ):
        code, out, err = run_cli(
            ["hook", "pre-tool", "--host", "agy"],
            cwd=repo,
            stdin_text=json.dumps({"conversationId": "coord-1", "cwd": str(repo), **blocked}),
        )
        assert code == 0, err
        res = json.loads(out)
        assert res["decision"] == "deny"
        assert "agr plan --meta role=" in res["reason"]

    for allowed in (
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agr plan --decision d.json --meta role=leaf-worker"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "agy --disable-slash-commands -p 'rate prompt'"}}},
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "AGREIN_STATELESS_BASELINE=1 claude -p 'rate prompt'"}}},
    ):
        code, out, err = run_cli(
            ["hook", "pre-tool", "--host", "agy"],
            cwd=repo,
            stdin_text=json.dumps({"conversationId": "coord-1", "cwd": str(repo), **allowed}),
        )
        assert code == 0, err
        assert json.loads(out) == {}

    # Admit one agy dispatch via pre-plan without route_id yet -> unique unlinked dispatch allows swarm add!
    p_native = make_pre_plan_payload(
        repo,
        decision_id="dec-native-1",
        host_agent="agy",
        target_agent="agy",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "agy", "session_id": "coord-1"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_native))[0] == 0
    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "coord-1",
                "cwd": str(repo),
                "toolCall": {"name": "swarm", "args": {"action": "add", "name": "worker-60", "brief": "go"}},
            }
        ),
    )
    assert code == 0 and json.loads(out) == {}

    # Admit a second agy dispatch -> ambiguity denies un-tokenized spawn until route token is provided.
    p_native_2 = make_pre_plan_payload(
        repo,
        decision_id="dec-native-2",
        host_agent="agy",
        target_agent="agy",
        meta={"role": "reviewer", "ticket": "#60"},
        owner_session={"host": "agy", "session_id": "coord-1"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_native_2))[0] == 0
    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "coord-1",
                "cwd": str(repo),
                "toolCall": {"name": "swarm", "args": {"action": "add", "name": "worker-60", "brief": "go"}},
            }
        ),
    )
    assert code == 0 and json.loads(out)["decision"] == "deny"

    # Reconcile dec-native-1 via routes.sqlite3 and verify explicit route token allows spawn + agr exec!
    p_cli = make_pre_plan_payload(
        repo,
        decision_id="dec-cli-1",
        host_agent="agy",
        target_agent="codex",
        execution_mode="cli",
        meta={"role": "leaf-worker", "ticket": "#61"},
        owner_session={"host": "agy", "session_id": "coord-1"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_cli))[0] == 0
    write_router_events(
        repo / ".git" / "agroute",
        [
            {
                "format": "agroute-route-v1",
                "route_id": "route-aaaaaaaaaaaa",
                "decision_id": "dec-native-1",
                "host_agent": "agy",
                "target_agent": "agy",
                "created_at": p_native["evaluated_at"],
                "owner_session": {"host": "agy", "session_id": "coord-1"},
                "meta": {"role": "leaf-worker", "ticket": "#60"},
            },
            {
                "format": "agroute-route-v1",
                "route_id": "route-bbbbbbbbbbbb",
                "decision_id": "dec-cli-1",
                "host_agent": "agy",
                "target_agent": "codex",
                "created_at": p_cli["evaluated_at"],
                "owner_session": {"host": "agy", "session_id": "coord-1"},
                "meta": {"role": "leaf-worker", "ticket": "#61"},
            },
        ],
    )
    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "coord-1",
                "cwd": str(repo),
                "toolCall": {
                    "name": "swarm",
                    "args": {"action": "add", "name": "route-aaaaaaaaaaaa", "brief": "go"},
                },
            }
        ),
    )
    assert code == 0 and json.loads(out) == {}

    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "coord-1",
                "cwd": str(repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "agr exec route-bbbbbbbbbbbb -- codex exec 'work #61'"},
                },
            }
        ),
    )
    assert code == 0 and json.loads(out) == {}


# ---------------------------------------------------------------------------
# 5. PostToolUse, child propagation, runtime state fallback, and lifecycle release
# ---------------------------------------------------------------------------


def test_e2e_agy_swarm_post_tool_and_members_json_fallback_propagates_leaf_role(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    agy_state = tmp_path / "agy-state"
    coord_art = agy_state / "brain" / "agy-top"
    coord_art.mkdir(parents=True)

    # 1. Top-level session start.
    assert run_cli(
        ["hook", "session-start", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps({"conversationId": "agy-top", "cwd": str(repo), "artifactDirectoryPath": str(coord_art)}),
    )[0] == 0

    # 2. Pre-plan admits leaf-worker for #60.
    plan_payload = make_pre_plan_payload(
        repo,
        decision_id="dec-swarm-60",
        host_agent="agy",
        target_agent="agy",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "agy", "session_id": "agy-top"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(plan_payload))[0] == 0

    # 3. PostToolUse on agr plan binds decision_id -> route_id from stdout JSON.
    code, out, err = run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-top",
                "cwd": str(repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agr plan --decision dec-swarm-60 --json"}},
                "toolResult": json.dumps({"decision_id": "dec-swarm-60", "route_id": "route-1234567890ab"}),
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert status_json(repo)["admitted_dispatches"][0]["route_id"] == "route-1234567890ab"

    # 4. PostToolUse on swarm add when toolResult is OMITTED resolves child CID from members.json!
    members_file = coord_art / ".system_generated" / "swarm" / "members.json"
    members_file.parent.mkdir(parents=True)
    members_file.write_text(
        json.dumps(
            {
                "members": {
                    "coordinator": {"conversation_id": "agy-top", "role": "coordinator"},
                    "route-1234567890ab": {"conversation_id": "agy-child-60", "role": "worker"},
                }
            }
        ),
        encoding="utf-8",
    )
    code, out, err = run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-top",
                "cwd": str(repo),
                "artifactDirectoryPath": str(coord_art),
                "toolCall": {
                    "name": "swarm",
                    "args": {
                        "action": "add",
                        "name": "route-1234567890ab",
                        "brief": "Implement #60\n\nagroute-route: route-1234567890ab",
                    },
                },
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}

    # Verify child registered as leaf-worker and its PreToolUse immediately blocks recursive delegation!
    child_show = json.loads(
        run_cli(["session", "show", "--host", "agy", "--session-id", "agy-child-60", "--json"], cwd=repo)[1]
    )
    assert child_show["role"] == "leaf-worker"
    assert child_show["ticket"] == "#60"
    assert child_show["parent_session_id"] == "agy-top"
    assert child_show["worker_name"] == "route-1234567890ab"

    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-child-60",
                "cwd": str(repo),
                "toolCall": {"name": "swarm", "args": {"action": "add", "name": "sub", "brief": "nested"}},
            }
        ),
    )
    assert code == 0
    assert json.loads(out)["decision"] == "deny"

    # 5. swarm kill releases the child session and bound dispatch, while keeping historical leaf-worker role!
    code, out, err = run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-top",
                "cwd": str(repo),
                "toolCall": {"name": "swarm", "args": {"action": "kill", "name": "route-1234567890ab"}},
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    st = status_json(repo)
    assert [s["session_id"] for s in st["active_sessions"]] == ["agy-top"]
    assert st["admitted_dispatches"] == []


def test_session_start_binds_agy_child_from_runtime_state_before_post_tool(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    agy_state = tmp_path / "agy-state"
    parent_art = agy_state / "brain" / "agy-parent"
    child_art = agy_state / "brain" / "agy-child-early"
    (parent_art / ".system_generated" / "swarm").mkdir(parents=True)
    (child_art / ".system_generated" / "logs").mkdir(parents=True)

    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "agy-parent", "--role", "workstream-coordinator"],
        cwd=repo,
    )[0] == 0
    plan_payload = make_pre_plan_payload(
        repo,
        decision_id="dec-early",
        host_agent="agy",
        target_agent="agy",
        meta={"role": "leaf-worker", "ticket": "#62"},
        owner_session={"host": "agy", "session_id": "agy-parent"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(plan_payload))[0] == 0
    write_router_events(
        repo / ".git" / "agroute",
        [
            {
                "format": "agroute-route-v1",
                "route_id": "route-222222222222",
                "decision_id": "dec-early",
                "host_agent": "agy",
                "target_agent": "agy",
                "created_at": plan_payload["evaluated_at"],
                "owner_session": {"host": "agy", "session_id": "agy-parent"},
                "meta": {"role": "leaf-worker", "ticket": "#62"},
            }
        ],
    )
    (parent_art / ".system_generated" / "swarm" / "members.json").write_text(
        json.dumps({"members": {"route-222222222222": {"conversation_id": "agy-child-early", "role": "worker"}}}),
        encoding="utf-8",
    )
    child_transcript = child_art / ".system_generated" / "logs" / "transcript.jsonl"
    child_transcript.write_text(
        json.dumps({"content": "Do #62\n\nagroute-route: route-222222222222"}) + "\n",
        encoding="utf-8",
    )

    code, out, err = run_cli(
        ["hook", "session-start", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-child-early",
                "cwd": str(repo),
                "artifactDirectoryPath": str(child_art),
                "transcriptPath": str(child_transcript),
            }
        ),
    )
    assert code == 0, err
    msg = json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "role=leaf-worker ticket=#62 route=route-222222222222" in msg


def test_epic_coordinator_child_via_invoke_subagent_can_delegate_tickets(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "top-1", "--role", "workstream-coordinator"],
        cwd=repo,
    )[0] == 0
    ec_plan = make_pre_plan_payload(
        repo,
        decision_id="dec-ec-58",
        host_agent="agy",
        target_agent="agy",
        meta={"role": "epic-coordinator", "epic": "#58"},
        owner_session={"host": "agy", "session_id": "top-1"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(ec_plan))[0] == 0
    assert run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "top-1",
                "cwd": str(repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agr plan --decision dec-ec-58"}},
                "toolResult": {"decision_id": "dec-ec-58", "route_id": "route-333333333333"},
            }
        ),
    )[0] == 0

    assert run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "top-1",
                "cwd": str(repo),
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"Prompt": "Run epic #58\n\nagroute-route: route-333333333333"},
                },
                "toolResult": {"conversationId": "agy-ec-58"},
            }
        ),
    )[0] == 0

    # epic-coordinator IS allowed to plan and spawn leaf-worker for #60 under #58.
    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-ec-58",
                "cwd": str(repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agr plan --decision dec-60"}},
            }
        ),
    )
    assert code == 0 and json.loads(out) == {}

    # manage_subagents kill releases agy-ec-58.
    assert run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "top-1",
                "cwd": str(repo),
                "toolCall": {"name": "manage_subagents", "args": {"Action": "kill", "ConversationIds": ["agy-ec-58"]}},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["top-1"]


def test_claude_agent_async_sync_completed_taskstop_and_session_end(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-top", "cwd": str(repo)}),
    )[0] == 0

    # Synchronous completed Agent call registers child and immediately releases its ticket lock!
    p1 = make_pre_plan_payload(
        repo,
        decision_id="dec-c1",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "claude", "session_id": "claude-top"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p1))[0] == 0
    assert run_cli(
        ["hook", "post-tool", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-top",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Implement #60"},
                "tool_response": {"agentId": "agent-sync-1", "status": "completed"},
            }
        ),
    )[0] == 0
    st = status_json(repo)
    assert [s["session_id"] for s in st["active_sessions"]] == ["claude-top"]
    assert st["admitted_dispatches"] == []
    # Completed agentId retains terminal leaf-worker role if pre-tool runs.
    code, out, _ = run_cli(
        ["hook", "pre-tool", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "agent-sync-1",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "sub"},
            }
        ),
    )
    assert code == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Asynchronous Agent call stays active until TaskStop releases it.
    p2 = make_pre_plan_payload(
        repo,
        decision_id="dec-c2",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "claude", "session_id": "claude-top"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p2))[0] == 0
    assert run_cli(
        ["hook", "post-tool", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-top",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Implement #60"},
                "tool_response": {"agentId": "agent-async-2", "status": "async_launched"},
            }
        ),
    )[0] == 0
    assert {s["session_id"] for s in status_json(repo)["active_sessions"]} == {"claude-top", "agent-async-2"}

    # Errored TaskStop is ignored.
    assert run_cli(
        ["hook", "post-tool", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-top",
                "cwd": str(repo),
                "tool_name": "TaskStop",
                "tool_input": {"task_id": "agent-async-2"},
                "tool_response": {"is_error": True},
            }
        ),
    )[0] == 0
    assert {s["session_id"] for s in status_json(repo)["active_sessions"]} == {"claude-top", "agent-async-2"}

    # Successful TaskStop releases agent-async-2; SessionEnd releases claude-top.
    assert run_cli(
        ["hook", "post-tool", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-top",
                "cwd": str(repo),
                "tool_name": "TaskStop",
                "tool_input": {"task_id": "agent-async-2"},
                "tool_response": {"status": "stopped"},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["claude-top"]

    assert run_cli(
        ["hook", "session-end", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-top", "cwd": str(repo)}),
    )[0] == 0
    assert status_json(repo)["active_sessions"] == []

    # Stop is a clean no-op ({}).
    code, out, err = run_cli(
        ["hook", "stop", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-top", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out) == {}


def test_codex_spawn_agent_close_agent_and_agr_exec_lifecycle(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-top", "cwd": str(repo)}),
    )[0] == 0

    # spawn_agent binds child and close_agent releases it.
    p_codex = make_pre_plan_payload(
        repo,
        decision_id="dec-codex-spawn",
        host_agent="codex",
        target_agent="codex",
        meta={"role": "leaf-worker", "ticket": "#63"},
        owner_session={"host": "codex", "session_id": "codex-top"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_codex))[0] == 0
    assert run_cli(
        ["hook", "post-tool"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "spawn_agent",
                "tool_input": {"prompt": "Fix #63"},
                "tool_response": {"agent_id": "codex-child-63", "task_name": "worker-63"},
            }
        ),
    )[0] == 0
    code, out, _ = run_cli(
        ["hook", "pre-tool"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-child-63",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "codex exec 'nested'"},
            }
        ),
    )
    assert code == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"

    assert run_cli(
        ["hook", "post-tool"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "close_agent",
                "tool_input": {"agent_id": "codex-child-63"},
                "tool_response": {"closed": True},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["codex-top"]

    # agr exec <route_id> keeps dispatch status='admitted' (never orphaned 'bound'),
    # so router close events retire it cleanly on the next plan.
    p_cli = make_pre_plan_payload(
        repo,
        decision_id="dec-cli-exec",
        host_agent="codex",
        target_agent="agy",
        execution_mode="cli",
        meta={"role": "leaf-worker", "ticket": "#64"},
        owner_session={"host": "codex", "session_id": "codex-top"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_cli))[0] == 0
    assert run_cli(
        ["hook", "post-tool"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "agr exec route-444444444444 -- agy -p 'work #64'"},
                "tool_response": {"exit_code": 0},
            }
        ),
    )[0] == 0
    exec_dispatch, = [d for d in status_json(repo)["admitted_dispatches"] if d["decision_id"] == "dec-cli-exec"]
    assert exec_dispatch["status"] == "admitted"
    assert exec_dispatch["route_id"] == "route-444444444444"

    # Closing the route in routes.sqlite3 automatically retires the admitted claim.
    write_router_events(
        repo / ".git" / "agroute",
        [
            {
                "format": "agroute-route-v1",
                "route_id": "route-444444444444",
                "decision_id": "dec-cli-exec",
                "host_agent": "codex",
                "target_agent": "agy",
                "created_at": p_cli["evaluated_at"],
                "owner_session": {"host": "codex", "session_id": "codex-top"},
                "meta": {"role": "leaf-worker", "ticket": "#64"},
            },
            {
                "format": "agroute-route-close-v1",
                "route_id": "route-444444444444",
                "close_status": "done",
            },
        ],
    )
    p_next = make_pre_plan_payload(
        repo,
        decision_id="dec-cli-next",
        host_agent="codex",
        target_agent="agy",
        execution_mode="cli",
        meta={"role": "leaf-worker", "ticket": "#64"},
        owner_session={"host": "codex", "session_id": "codex-top"},
        evaluated_at="2026-12-15T09:05:00Z",
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_next))
    assert code == 0, err


def test_pre_invocation_ignores_non_agy_and_refuses_symlinked_artifact_dir(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "agy-sym", "--role", "leaf-worker", "--ticket", "#65"],
        cwd=repo,
    )[0] == 0
    assert run_cli(
        ["session", "register", "--host", "claude", "--session-id", "claude-1", "--role", "leaf-worker", "--ticket", "#66"],
        cwd=repo,
    )[0] == 0

    code, out, _ = run_cli(
        ["hook", "pre-invocation", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-1", "invocationNum": 0, "cwd": str(repo)}),
    )
    assert code == 0 and json.loads(out) == {}

    real_art = tmp_path / "real-art"
    real_art.mkdir()
    sym_art = tmp_path / "sym-art"
    sym_art.symlink_to(real_art)
    code, out, _ = run_cli(
        ["hook", "pre-invocation", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "agy-sym",
                "invocationNum": 0,
                "artifactDirectoryPath": str(sym_art),
                "cwd": str(repo),
            }
        ),
    )
    assert code == 0 and json.loads(out) == {}
    assert not (real_art / "scratch").exists()


def test_invoke_subagent_runtime_fallback_kill_all_and_agr_plan_owner_backfill(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    agy_state = tmp_path / "agy-state"
    parent_sub_dir = agy_state / "brain" / "top-p" / ".system_generated" / "subagents"
    parent_sub_dir.mkdir(parents=True)
    child1_logs = agy_state / "brain" / "sub-c1" / ".system_generated" / "logs"
    child1_logs.mkdir(parents=True)

    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "top-p", "--role", "workstream-coordinator"],
        cwd=repo,
    )[0] == 0

    # pre-plan with owner_session=None -> post-tool on agr plan backfills owner_session_id and route_id.
    p1 = make_pre_plan_payload(
        repo,
        decision_id="dec-backfill",
        host_agent="agy",
        target_agent="agy",
        meta={"role": "reviewer", "ticket": "#67"},
        owner_session=None,
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p1))[0] == 0
    assert run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "top-p",
                "cwd": str(repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agr plan --decision dec-backfill"}},
                "toolResult": "Planned:\n" + json.dumps({"decision_id": "dec-backfill", "route_id": "route-555555555555"}),
            }
        ),
    )[0] == 0
    disp, = status_json(repo)["admitted_dispatches"]
    assert disp["owner_session_id"] == "top-p"
    assert disp["route_id"] == "route-555555555555"

    # invoke_subagent with omitted toolResult resolves child via subagents/*.json + transcript head.
    (parent_sub_dir / "sub-c1.json").write_text(
        json.dumps({"conversationId": "sub-c1", "state": "SUBAGENT_STATE_ALIVE"}), encoding="utf-8"
    )
    (child1_logs / "transcript.jsonl").write_text(
        json.dumps({"content": "Review #67\n\nagroute-route: route-555555555555"}) + "\n", encoding="utf-8"
    )
    assert run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "top-p",
                "cwd": str(repo),
                "toolCall": {"name": "invoke_subagent", "args": {"Prompt": "Review #67\n\nagroute-route: route-555555555555"}},
            }
        ),
        env={"AGREIN_AGY_STATE_DIR": str(agy_state)},
    )[0] == 0
    assert {s["session_id"] for s in status_json(repo)["active_sessions"]} == {"top-p", "sub-c1"}

    # manage_subagents kill_all releases all active agy children of top-p.
    assert run_cli(
        ["hook", "post-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "top-p",
                "cwd": str(repo),
                "toolCall": {"name": "manage_subagents", "args": {"Action": "kill_all"}},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["top-p"]


def test_pre_tool_agr_exec_reconciles_unbound_dispatch_from_router_store(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")
    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "coord-r", "--role", "workstream-coordinator"],
        cwd=repo,
    )[0] == 0

    plan_payload = make_pre_plan_payload(
        repo,
        decision_id="dec-exec-reconcile",
        host_agent="agy",
        target_agent="codex",
        execution_mode="cli",
        meta={"role": "leaf-worker", "ticket": "#68"},
        owner_session={"host": "agy", "session_id": "coord-r"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(plan_payload))[0] == 0
    assert status_json(repo)["admitted_dispatches"][0]["route_id"] is None

    write_router_events(
        repo / ".git" / "agroute",
        [
            {
                "format": "agroute-route-v1",
                "route_id": "route-666666666666",
                "decision_id": "dec-exec-reconcile",
                "host_agent": "agy",
                "target_agent": "codex",
                "created_at": plan_payload["evaluated_at"],
                "owner_session": {"host": "agy", "session_id": "coord-r"},
                "meta": {"role": "leaf-worker", "ticket": "#68"},
            }
        ],
    )

    code, out, err = run_cli(
        ["hook", "pre-tool", "--host", "agy"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "conversationId": "coord-r",
                "cwd": str(repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "agr exec route-666666666666 -- codex exec 'work #68'"},
                },
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert status_json(repo)["admitted_dispatches"][0]["route_id"] == "route-666666666666"


# ---------------------------------------------------------------------------
# 6. Shared manifest E2E, shell hardening, bound-route reuse, & start_dir paths
# ---------------------------------------------------------------------------


def test_shared_hooks_manifest_executes_for_claude_and_codex(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")

    manifest = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    hooks_cfg = manifest["hooks"]

    def cmd_argv(event: str, tool_name: str | None = None) -> list[str]:
        entry = hooks_cfg[event][0]
        if tool_name is not None:
            assert re.fullmatch(entry["matcher"], tool_name), f"{event} matcher skipped {tool_name}"
        tokens = shlex.split(entry["hooks"][0]["command"])
        assert tokens[:2] == ["agrein", "hook"]
        return tokens[1:]

    # Host inference covers Codex threadId and tool_name fallbacks as well as Claude defaults.
    assert infer_host(None, {"thread_id": "cx-1"}) == "codex"
    assert infer_host(None, {"threadId": "cx-2"}) == "codex"
    assert infer_host(None, {"tool_name": "spawn_agent"}) == "codex"
    assert infer_host(None, {"tool_name": "close_agent"}) == "codex"
    assert infer_host(None, {"session_id": "cl-1", "tool_name": "Bash"}) == "claude"
    assert infer_host(None, {"conversationId": "agy-1"}) == "agy"

    # --- Codex E2E through exact hooks/hooks.json commands ---
    code, out, err = run_cli(
        cmd_argv("SessionStart"),
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-top", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=workstream-coordinator"
    top_show = json.loads(
        run_cli(["session", "show", "--host", "codex", "--session-id", "codex-top", "--json"], cwd=repo)[1]
    )
    assert top_show["role"] == "workstream-coordinator"

    # Unrouted spawn_agent is denied; agr plan is allowed.
    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "spawn_agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "spawn_agent",
                "tool_input": {"prompt": "work #60"},
            }
        ),
    )
    assert code == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"

    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "Bash"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "agr plan --host codex --decision dec-cx-60 --meta role=leaf-worker --meta ticket=#60"},
            }
        ),
    )
    assert code == 0 and json.loads(out) == {}

    p_codex = make_pre_plan_payload(
        repo,
        decision_id="dec-cx-60",
        host_agent="codex",
        target_agent="codex",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "codex", "session_id": "codex-top"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_codex))[0] == 0

    # PostToolUse on agr plan correlates host_agent == "codex" and binds route_id.
    code, out, err = run_cli(
        cmd_argv("PostToolUse", "Bash"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "agr plan --decision dec-cx-60"},
                "tool_response": {"decision_id": "dec-cx-60", "route_id": "route-c0de00000001"},
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert status_json(repo)["admitted_dispatches"][0]["route_id"] == "route-c0de00000001"

    # PreToolUse on spawn_agent matches host_agent == "codex" dispatch without token ambiguity.
    code, out, err = run_cli(
        cmd_argv("PreToolUse", "spawn_agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "spawn_agent",
                "tool_input": {"prompt": "Implement #60"},
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}

    # PostToolUse on spawn_agent registers ("codex", "codex-child-60") as leaf-worker.
    code, out, err = run_cli(
        cmd_argv("PostToolUse", "spawn_agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-top",
                "cwd": str(repo),
                "tool_name": "spawn_agent",
                "tool_input": {"prompt": "Implement #60"},
                "tool_response": {"agent_id": "codex-child-60", "task_name": "leaf-60"},
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}

    # Child SessionStart preserves ("codex", "codex-child-60") leaf-worker role (never registers claude).
    code, out, err = run_cli(
        cmd_argv("SessionStart"),
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-child-60", "cwd": str(repo)}),
    )
    assert code == 0, err
    ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "role=leaf-worker ticket=#60 route=route-c0de00000001" in ctx
    assert all(s["host"] == "codex" for s in status_json(repo)["active_sessions"])

    # Child PreToolUse blocks delegation across Bash and spawn_agent.
    for tool_name, tool_input in (
        ("Bash", {"command": "codex exec 'nested'"}),
        ("spawn_agent", {"prompt": "nested"}),
    ):
        code, out, err = run_cli(
            cmd_argv("PreToolUse", tool_name),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "thread_id": "codex-child-60",
                    "cwd": str(repo),
                    "tool_name": tool_name,
                    "tool_input": tool_input,
                }
            ),
        )
        assert code == 0, err
        res = json.loads(out)["hookSpecificOutput"]
        assert res["permissionDecision"] == "deny"
        assert "leaf-worker" in res["permissionDecisionReason"]

    # Child SessionEnd releases ("codex", "codex-child-60") lock and retains leaf-worker role.
    code, out, err = run_cli(
        cmd_argv("SessionEnd"),
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-child-60", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    child_show = json.loads(
        run_cli(["session", "show", "--host", "codex", "--session-id", "codex-child-60", "--json"], cwd=repo)[1]
    )
    assert child_show["status"] == "released"
    assert child_show["role"] == "leaf-worker"
    assert status_json(repo)["admitted_dispatches"] == []

    # Post-release child still cannot delegate.
    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "spawn_agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "codex-child-60",
                "cwd": str(repo),
                "tool_name": "spawn_agent",
                "tool_input": {"prompt": "nested"},
            }
        ),
    )
    assert code == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Stop is a no-op and SessionEnd releases codex-top.
    assert json.loads(
        run_cli(
            cmd_argv("Stop"),
            cwd=repo,
            stdin_text=json.dumps({"thread_id": "codex-top", "cwd": str(repo)}),
        )[1]
    ) == {}
    assert run_cli(
        cmd_argv("SessionEnd"),
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-top", "cwd": str(repo)}),
    )[0] == 0
    assert status_json(repo)["active_sessions"] == []

    # --- Claude Code E2E through exact hooks/hooks.json commands ---
    code, out, err = run_cli(
        cmd_argv("SessionStart"),
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-top", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=workstream-coordinator"

    p_claude = make_pre_plan_payload(
        repo,
        decision_id="dec-cl-60",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "reviewer", "ticket": "#60"},
        owner_session={"host": "claude", "session_id": "claude-top"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_claude))[0] == 0

    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-top",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Review #60"},
            }
        ),
    )
    assert code == 0 and json.loads(out) == {}

    assert run_cli(
        cmd_argv("PostToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-top",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Review #60"},
                "tool_response": {"agentId": "claude-rev-60", "status": "async_launched"},
            }
        ),
    )[0] == 0

    code, out, _ = run_cli(
        cmd_argv("SessionStart"),
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-rev-60", "cwd": str(repo)}),
    )
    assert code == 0 and "role=reviewer ticket=#60" in json.loads(out)["hookSpecificOutput"]["additionalContext"]

    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-rev-60",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "delegate"},
            }
        ),
    )
    assert code == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"

    assert run_cli(
        cmd_argv("PostToolUse", "TaskStop"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-top",
                "cwd": str(repo),
                "tool_name": "TaskStop",
                "tool_input": {"task_id": "claude-rev-60"},
                "tool_response": {"status": "stopped"},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["claude-top"]

    assert run_cli(
        cmd_argv("SessionEnd"),
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-top", "cwd": str(repo)}),
    )[0] == 0
    assert status_json(repo)["active_sessions"] == []


def test_pre_tool_shell_heredocs_substitutions_compounds_and_flags(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")

    assert run_cli(
        ["session", "register", "--host", "claude", "--session-id", "leaf-1", "--role", "leaf-worker", "--ticket", "#60"],
        cwd=repo,
    )[0] == 0
    assert run_cli(
        ["session", "register", "--host", "claude", "--session-id", "coord-1", "--role", "workstream-coordinator"],
        cwd=repo,
    )[0] == 0

    allowed_commands = [
        "cat <<'EOF'\ncodex exec 'quoted heredoc'\nclaude -p 'quoted'\nEOF",
        "cat <<EOF\nagr plan --decision d.json\nagy -p 'unquoted heredoc'\nEOF",
        "cat <<-EOF\n\tcodex exec 'indented heredoc'\n\tEOF",
        'cat <<"EOF"\nagr exec route-111111111111 -- echo hi\nEOF',
        "gh pr comment 62 --body \"$(cat <<'EOF'\nLooks good :)\nit's covering codex exec and claude -p\nEOF\n)\"",
        "cat <<'EOF'\n$(codex exec 'inside heredoc')\nEOF",
        "cat <<< 'codex exec literal'",
        "(( y = 1 << 3 ))\necho ok",
        "((echo ok); cat <<'EOF'\ncodex exec 'safe'\nEOF\n)",
        "claude plugin validate /tmp/pkg --strict",
        "agy plugin validate /tmp/pkg --json",
    ]
    for sid in ("leaf-1", "coord-1"):
        for cmd in allowed_commands:
            code, out, err = run_cli(
                ["hook", "pre-tool"],
                cwd=repo,
                stdin_text=json.dumps(
                    {
                        "session_id": sid,
                        "cwd": str(repo),
                        "tool_name": "Bash",
                        "tool_input": {"command": cmd},
                    }
                ),
            )
            assert code == 0, err
            assert json.loads(out) == {}, f"Unexpected block for {sid} on {cmd!r}: {out}"

    blocked_commands = [
        "cat <<'EOF'\nsafe\nEOF\ncodex exec 'after heredoc'",
        'out="$(codex exec \'hi\')"',
        'OUT=$(echo ok) codex exec \'hi\'',
        'echo "$(claude -p \'hi\')"',
        "if true; then codex exec 'hi'; fi",
        "if codex exec 'hi'; then echo ok; fi",
        "while true; do claude -p 'hi'; done",
        "until agy -p 'hi'; do sleep 1; done",
        "if ! codex exec 'hi'; then echo fail; fi",
        'bash -c -- "codex exec \'hi\'"',
        'bash -o errexit -c "codex exec \'hi\'"',
        'bash -eu -o pipefail -lc -- "claude -p \'hi\'"',
        "claude -p config",
        "claude --print plugin",
        "agy -p plugin",
        "agy --prompt models",
        "agy --print config",
        "x=$((1 << 2))\n(( y = 1 << 3 ))\ncodex exec 'sneaky'",
        "(( (1 << 2) + (3 << 4) ))\nclaude -p 'sneaky'",
        "x=$(( 1 << 2\n + 3 ))\nagy -p 'sneaky'",
        "for (( i = 1; i < (1 << 4); i <<= 1 )); do codex exec 'sneaky'; done",
        "(( x = $(codex exec 'sneaky') << 2 ))",
    ]
    for sid in ("leaf-1", "coord-1"):
        for cmd in blocked_commands:
            code, out, err = run_cli(
                ["hook", "pre-tool"],
                cwd=repo,
                stdin_text=json.dumps(
                    {
                        "session_id": sid,
                        "cwd": str(repo),
                        "tool_name": "Bash",
                        "tool_input": {"command": cmd},
                    }
                ),
            )
            assert code == 0, err
            res = json.loads(out)
            assert res.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", (
                f"Expected denial for {sid} on {cmd!r}, got {out!r}"
            )


def test_pre_tool_denies_reuse_of_already_bound_route_token(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")

    assert run_cli(
        ["session", "register", "--host", "codex", "--session-id", "coord-b", "--role", "workstream-coordinator"],
        cwd=repo,
    )[0] == 0

    plan_payload = make_pre_plan_payload(
        repo,
        decision_id="dec-reuse",
        host_agent="codex",
        target_agent="codex",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "codex", "session_id": "coord-b"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(plan_payload))[0] == 0
    assert run_cli(
        ["hook", "post-tool"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "thread_id": "coord-b",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "agr plan --decision dec-reuse"},
                "tool_response": {"decision_id": "dec-reuse", "route_id": "route-aaaaaaaaaaaa"},
            }
        ),
    )[0] == 0

    # First spawn with explicit route token is allowed while dispatch is status='admitted'.
    spawn_payload = {
        "thread_id": "coord-b",
        "cwd": str(repo),
        "tool_name": "spawn_agent",
        "tool_input": {"prompt": "Work #60\n\nagroute-route: route-aaaaaaaaaaaa"},
    }
    code, out, err = run_cli(["hook", "pre-tool"], cwd=repo, stdin_text=json.dumps(spawn_payload))
    assert code == 0, err
    assert json.loads(out) == {}

    # PostToolUse registers child and transitions dispatch to status='bound'.
    assert run_cli(
        ["hook", "post-tool"],
        cwd=repo,
        stdin_text=json.dumps(
            {
                **spawn_payload,
                "tool_response": {"agent_id": "codex-bound-child"},
            }
        ),
    )[0] == 0
    disp, = status_json(repo)["admitted_dispatches"]
    assert disp["status"] == "bound"

    # Second native spawn reusing the already-bound route token MUST be denied!
    code, out, err = run_cli(["hook", "pre-tool"], cwd=repo, stdin_text=json.dumps(spawn_payload))
    assert code == 0, err
    res = json.loads(out)["hookSpecificOutput"]
    assert res["permissionDecision"] == "deny"
    assert "route-aaaaaaaaaaaa" in res["permissionDecisionReason"]


def test_run_hook_anchors_relative_env_and_artifact_paths_to_start_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    res_start = run_hook(
        "session-start",
        json.dumps({"session_id": "c-rel-1", "cwd": str(repo)}),
        cwd=elsewhere,
        env={"CLAUDE_ENV_FILE": "rel/claude.env"},
    )
    assert res_start["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert (repo / "rel" / "claude.env").is_file()
    assert not (elsewhere / "rel").exists()

    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "agy-rel-1", "--role", "leaf-worker", "--ticket", "#60"],
        cwd=repo,
    )[0] == 0
    (repo / "agy-state" / "brain" / "agy-rel-1").mkdir(parents=True)

    res_inv = run_hook(
        "pre-invocation",
        json.dumps(
            {
                "conversationId": "agy-rel-1",
                "invocationNum": 0,
                "initialNumSteps": 1,
                "artifactDirectoryPath": "agy-state/brain/agy-rel-1",
                "cwd": str(repo),
            }
        ),
        cwd=elsewhere,
        env={},
    )
    assert "injectSteps" in res_inv
    assert (repo / "agy-state" / "brain" / "agy-rel-1" / "scratch" / ".agrein_hook_state.json").is_file()
    assert not (elsewhere / "agy-state").exists()


def test_claude_subagent_agent_id_foreground_prebind_epic_and_ambiguous_fail_open(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")

    manifest = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    hooks_cfg = manifest["hooks"]

    def cmd_argv(event: str, tool_name: str | None = None) -> list[str]:
        entry = hooks_cfg[event][0]
        if tool_name is not None:
            assert re.fullmatch(entry["matcher"], tool_name), f"{event} matcher skipped {tool_name}"
        tokens = shlex.split(entry["hooks"][0]["command"])
        return tokens[1:]

    # Root coordinator starts (no SessionStart is ever fired for subagents).
    assert run_cli(
        cmd_argv("SessionStart"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "transcript_path": "/tmp/fake/.claude/projects/repo/claude-root.jsonl",
                "model": "claude-opus-4-6",
                "cwd": str(repo),
            }
        ),
    )[0] == 0

    # 1. Foreground synchronous leaf-worker Agent: child PreToolUse fires BEFORE outer Agent PostToolUse.
    p_leaf = make_pre_plan_payload(
        repo,
        decision_id="dec-fg-leaf",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "claude", "session_id": "claude-root"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_leaf))[0] == 0
    assert json.loads(
        run_cli(
            cmd_argv("PreToolUse", "Agent"),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": "claude-root",
                    "cwd": str(repo),
                    "tool_name": "Agent",
                    "tool_input": {"prompt": "Implement #60"},
                }
            ),
        )[1]
    ) == {}

    # Inside foreground child: session_id is parent ("claude-root"), agent_id is child ("agent-fg-60").
    for sub_tool, sub_input in (
        ("Agent", {"prompt": "nested subagent"}),
        ("Bash", {"command": "codex exec 'nested cli'"}),
    ):
        code, out, err = run_cli(
            cmd_argv("PreToolUse", sub_tool),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": "claude-root",
                    "agent_id": "agent-fg-60",
                    "agent_type": "general-purpose",
                    "cwd": str(repo),
                    "tool_name": sub_tool,
                    "tool_input": sub_input,
                }
            ),
            # Simulate parent CLAUDE_ENV_FILE exports leaking into environment.
            env={"AGREIN_SESSION_ID": "claude-root", "AGREIN_ROLE": "workstream-coordinator"},
        )
        assert code == 0, err
        denied = json.loads(out)["hookSpecificOutput"]
        assert denied["permissionDecision"] == "deny"
        assert "agent-fg-60" in denied["permissionDecisionReason"]
        assert "leaf-worker" in denied["permissionDecisionReason"]
        assert "#60" in denied["permissionDecisionReason"]

    # Foreground child is now pre-bound in topology.sqlite3 while running; ordinary Bash commands succeed.
    st_mid = status_json(repo)
    assert {s["session_id"] for s in st_mid["active_sessions"]} == {"claude-root", "agent-fg-60"}
    assert st_mid["admitted_dispatches"][0]["status"] == "bound"
    assert json.loads(
        run_cli(
            cmd_argv("PreToolUse", "Bash"),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": "claude-root",
                    "agent_id": "agent-fg-60",
                    "agent_type": "general-purpose",
                    "cwd": str(repo),
                    "tool_name": "Bash",
                    "tool_input": {"command": "pytest -q"},
                }
            ),
        )[1]
    ) == {}

    # Outer Agent PostToolUse with status="completed" (without route token) still releases child & dispatch!
    code, out, err = run_cli(
        cmd_argv("PostToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Implement #60"},
                "tool_response": {"agentId": "agent-fg-60", "status": "completed"},
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    st_after = status_json(repo)
    assert [s["session_id"] for s in st_after["active_sessions"]] == ["claude-root"]
    assert st_after["admitted_dispatches"] == []
    fg_show = json.loads(
        run_cli(["session", "show", "--host", "claude", "--session-id", "agent-fg-60", "--json"], cwd=repo)[1]
    )
    assert fg_show["status"] == "completed"
    assert fg_show["role"] == "leaf-worker"

    # 2. Background Agent (PostToolUse async_launched before child PreToolUse with session_id=parent, agent_id=child).
    p_bg = make_pre_plan_payload(
        repo,
        decision_id="dec-bg-rev",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "reviewer", "ticket": "#60"},
        owner_session={"host": "claude", "session_id": "claude-root"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_bg))[0] == 0
    assert run_cli(
        cmd_argv("PostToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Review #60", "run_in_background": True},
                "tool_response": {"agentId": "agent-bg-rev", "status": "async_launched"},
            }
        ),
    )[0] == 0
    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "agent_id": "agent-bg-rev",
                "agent_type": "general-purpose",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "delegate from bg reviewer"},
            }
        ),
    )
    assert code == 0
    denied_bg = json.loads(out)["hookSpecificOutput"]
    assert denied_bg["permissionDecision"] == "deny"
    assert "reviewer" in denied_bg["permissionDecisionReason"]
    assert run_cli(
        cmd_argv("PostToolUse", "TaskStop"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "cwd": str(repo),
                "tool_name": "TaskStop",
                "tool_input": {"task_id": "agent-bg-rev"},
                "tool_response": {"status": "stopped"},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["claude-root"]

    # 3. Foreground epic-coordinator Agent: pre-binds on inner PreToolUse, can plan & delegate under owned epic,
    #    blocks grandchild leaf-worker delegation, and releases cleanly on completion.
    p_epic = make_pre_plan_payload(
        repo,
        decision_id="dec-fg-epic",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "epic-coordinator", "epic": "#58"},
        owner_session={"host": "claude", "session_id": "claude-root"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_epic))[0] == 0

    # Epic subagent runs Bash `agr plan` BEFORE outer Agent PostToolUse has fired!
    code, out, err = run_cli(
        cmd_argv("PreToolUse", "Bash"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "agent_id": "agent-fg-epic-58",
                "agent_type": "general-purpose",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "agr plan --decision dec-grand-61 --meta role=leaf-worker --meta ticket=#61"},
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    epic_show = json.loads(
        run_cli(["session", "show", "--host", "claude", "--session-id", "agent-fg-epic-58", "--json"], cwd=repo)[1]
    )
    assert epic_show["role"] == "epic-coordinator"
    assert epic_show["epic"] == "#58"
    assert epic_show["status"] == "active"

    p_grand = make_pre_plan_payload(
        repo,
        decision_id="dec-grand-61",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "leaf-worker", "ticket": "#61"},
        owner_session={"host": "claude", "session_id": "agent-fg-epic-58"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_grand))[0] == 0
    assert run_cli(
        cmd_argv("PostToolUse", "Bash"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "agent_id": "agent-fg-epic-58",
                "agent_type": "general-purpose",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "agr plan --decision dec-grand-61"},
                "tool_response": {"decision_id": "dec-grand-61", "route_id": "route-586100000001"},
            }
        ),
    )[0] == 0

    # Epic subagent is allowed to spawn grandchild Agent for #61.
    assert json.loads(
        run_cli(
            cmd_argv("PreToolUse", "Agent"),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": "claude-root",
                    "agent_id": "agent-fg-epic-58",
                    "agent_type": "general-purpose",
                    "cwd": str(repo),
                    "tool_name": "Agent",
                    "tool_input": {"prompt": "Implement #61\n\nagroute-route: route-586100000001"},
                }
            ),
        )[1]
    ) == {}

    # Grandchild foreground PreToolUse (with root session_id="claude-root", agent_id="agent-grand-61") is denied!
    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "agent_id": "agent-grand-61",
                "agent_type": "general-purpose",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "unauthorized great-grandchild"},
            }
        ),
    )
    assert code == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Grandchild completes, then epic-coordinator completes -> only claude-root remains active.
    assert run_cli(
        cmd_argv("PostToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "agent_id": "agent-fg-epic-58",
                "agent_type": "general-purpose",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Implement #61\n\nagroute-route: route-586100000001"},
                "tool_response": {"agentId": "agent-grand-61", "status": "completed"},
            }
        ),
    )[0] == 0
    assert run_cli(
        cmd_argv("PostToolUse", "Agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "cwd": str(repo),
                "tool_name": "Agent",
                "tool_input": {"prompt": "Coordinate epic #58"},
                "tool_response": {"agentId": "agent-fg-epic-58", "status": "completed"},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["claude-root"]
    assert status_json(repo)["admitted_dispatches"] == []

    # 4. Ambiguous multiple admitted dispatches leave the subagent unresolved: no guessed role and no
    #    promotion; only the opt-in routing policy gates its unrouted worker spawn.
    for did, role, ticket in (("dec-m1", "leaf-worker", "#71"), ("dec-m2", "reviewer", "#71")):
        pm = make_pre_plan_payload(
            repo,
            decision_id=did,
            host_agent="claude",
            target_agent="claude",
            meta={"role": role, "ticket": ticket},
            owner_session={"host": "claude", "session_id": "claude-root"},
        )
        assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(pm))[0] == 0

    code, out, _ = run_cli(
        cmd_argv("PreToolUse", "Bash"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "claude-root",
                "agentId": "agent-ambig-1",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": "claude -p 'delegate'"},
            }
        ),
        env={"AGREIN_SESSION_ID": "claude-root", "AGREIN_ROLE": "workstream-coordinator"},
    )
    assert code == 0
    ambig = json.loads(out)["hookSpecificOutput"]
    assert ambig["permissionDecision"] == "deny"
    assert "require_routed_spawns" in ambig["permissionDecisionReason"]
    assert "leaf-worker' " not in ambig["permissionDecisionReason"]
    assert "cannot delegate" not in ambig["permissionDecisionReason"]
    assert all(d["status"] == "admitted" for d in status_json(repo)["admitted_dispatches"])
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["claude-root"]


def test_real_codex_command_hooks_session_id_turn_id_and_subagent_agent_id_e2e(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")

    manifest = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    hooks_cfg = manifest["hooks"]

    def cmd_argv(event: str, tool_name: str | None = None) -> list[str]:
        entry = hooks_cfg[event][0]
        if tool_name is not None:
            assert re.fullmatch(entry["matcher"], tool_name), f"{event} matcher skipped {tool_name}"
        tokens = shlex.split(entry["hooks"][0]["command"])
        return tokens[1:]

    # Direct infer_host matrix for real OpenAI Codex vs Claude Code signals.
    assert infer_host(None, {"session_id": "cx-1", "turn_id": "t-1", "tool_name": "Bash"}) == "codex"
    assert infer_host(None, {"session_id": "cx-1", "workspace_roots": [str(repo)]}) == "codex"
    assert infer_host(
        None,
        {"session_id": "cx-1", "transcript_path": "/home/u/.codex/sessions/2026/rollout.jsonl"},
    ) == "codex"
    assert infer_host(
        None,
        {"session_id": "cx-1", "transcript_path": r"C:\Users\u\.codex\sessions\rollout.jsonl"},
    ) == "codex"
    assert infer_host(None, {"session_id": "cx-ephem", "transcript_path": None, "model": "gpt-5.4"}) == "codex"
    assert infer_host(None, {"session_id": "cx-local", "transcript_path": None, "model": "qwen3-coder"}) == "codex"
    assert infer_host(None, {"session_id": "cx-o3", "model": "o3"}) == "codex"
    assert infer_host(None, {"session_id": "cx-env"}, env={"PLUGIN_ROOT": "/opt/plugin"}) == "codex"
    assert infer_host(None, {"session_id": "cx-env"}, env={"CODEX_THREAD_ID": "cx-env", "CLAUDECODE": "1"}) == "codex"
    assert infer_host(
        None,
        {"session_id": "cl-1", "transcript_path": "/home/u/.claude/projects/repo/cl-1.jsonl"},
        env={"CODEX_THREAD_ID": "parent-cx"},
    ) == "claude"
    assert infer_host(
        None,
        {"session_id": "cl-1", "model": "claude-sonnet-4-6"},
        env={"PLUGIN_ROOT": "/opt/plugin", "CLAUDE_PROJECT_DIR": str(repo)},
    ) == "claude"
    assert infer_host(
        None,
        {"session_id": "cl-1"},
        env={"PLUGIN_ROOT": "/opt/plugin", "CLAUDE_PROJECT_DIR": str(repo)},
    ) == "claude"

    # 1. Real Codex SessionStart payload (uses session_id, never thread_id!).
    codex_root_sid = "019b0000-7777-7000-8000-000000000001"
    codex_child_sid = "019b0000-7777-7000-8000-000000000002"
    code, out, err = run_cli(
        cmd_argv("SessionStart"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": codex_root_sid,
                "transcript_path": None,
                "cwd": str(repo),
                "hook_event_name": "SessionStart",
                "model": "gpt-5.4",
                "permission_mode": "default",
                "source": "startup",
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=workstream-coordinator"
    root_show = json.loads(
        run_cli(["session", "show", "--host", "codex", "--session-id", codex_root_sid, "--json"], cwd=repo)[1]
    )
    assert root_show["host"] == "codex"
    assert root_show["role"] == "workstream-coordinator"

    # 2. Real Codex PreToolUse + PostToolUse on Bash `agr plan` (with session_id + turn_id).
    assert json.loads(
        run_cli(
            cmd_argv("PreToolUse", "Bash"),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": codex_root_sid,
                    "turn_id": "turn-001",
                    "transcript_path": None,
                    "cwd": str(repo),
                    "hook_event_name": "PreToolUse",
                    "model": "gpt-5.4",
                    "permission_mode": "default",
                    "tool_name": "Bash",
                    "tool_input": {"command": "agr plan --host codex --decision dec-real-cx --meta role=leaf-worker --meta ticket=#60"},
                    "tool_use_id": "call-1",
                }
            ),
        )[1]
    ) == {}

    p_cx = make_pre_plan_payload(
        repo,
        decision_id="dec-real-cx",
        host_agent="codex",
        target_agent="codex",
        meta={"role": "leaf-worker", "ticket": "#60"},
        owner_session={"host": "codex", "session_id": codex_root_sid},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(p_cx))[0] == 0

    code, out, err = run_cli(
        cmd_argv("PostToolUse", "Bash"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": codex_root_sid,
                "turn_id": "turn-001",
                "transcript_path": None,
                "cwd": str(repo),
                "hook_event_name": "PostToolUse",
                "model": "gpt-5.4",
                "permission_mode": "default",
                "tool_name": "Bash",
                "tool_input": {"command": "agr plan --decision dec-real-cx"},
                "tool_response": {"decision_id": "dec-real-cx", "route_id": "route-c0de00000099"},
                "tool_use_id": "call-1",
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert status_json(repo)["admitted_dispatches"][0]["route_id"] == "route-c0de00000099"

    # 3. spawn_agent PreToolUse & PostToolUse (with session_id + turn_id).
    assert json.loads(
        run_cli(
            cmd_argv("PreToolUse", "spawn_agent"),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": codex_root_sid,
                    "turn_id": "turn-002",
                    "cwd": str(repo),
                    "hook_event_name": "PreToolUse",
                    "tool_name": "spawn_agent",
                    "tool_input": {"message": "Fix #60"},
                }
            ),
        )[1]
    ) == {}
    assert run_cli(
        cmd_argv("PostToolUse", "spawn_agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": codex_root_sid,
                "turn_id": "turn-002",
                "cwd": str(repo),
                "hook_event_name": "PostToolUse",
                "tool_name": "spawn_agent",
                "tool_input": {"message": "Fix #60"},
                "tool_response": {"agent_id": codex_child_sid, "task_name": "leaf-60"},
            }
        ),
    )[0] == 0

    # 4. Codex subagent PreToolUse (NO SessionStart for subagent; session_id=parent, agent_id=child, turn_id=...).
    for sub_tool, sub_input in (
        ("Bash", {"command": "codex exec 'nested'"}),
        ("spawn_agent", {"message": "nested"}),
    ):
        code, out, err = run_cli(
            cmd_argv("PreToolUse", sub_tool),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": codex_root_sid,
                    "agent_id": codex_child_sid,
                    "agent_type": "default",
                    "turn_id": "turn-child-1",
                    "cwd": str(repo),
                    "hook_event_name": "PreToolUse",
                    "tool_name": sub_tool,
                    "tool_input": sub_input,
                }
            ),
        )
        assert code == 0, err
        denied = json.loads(out)["hookSpecificOutput"]
        assert denied["permissionDecision"] == "deny"
        assert codex_child_sid in denied["permissionDecisionReason"]
        assert "leaf-worker" in denied["permissionDecisionReason"]

    # Non-delegating Bash inside Codex subagent is allowed.
    assert json.loads(
        run_cli(
            cmd_argv("PreToolUse", "Bash"),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": codex_root_sid,
                    "agent_id": codex_child_sid,
                    "agent_type": "default",
                    "turn_id": "turn-child-2",
                    "cwd": str(repo),
                    "hook_event_name": "PreToolUse",
                    "tool_name": "Bash",
                    "tool_input": {"command": "pytest -q"},
                }
            ),
        )[1]
    ) == {}

    # 5. close_agent releases child; Stop returns {}; minimal SessionEnd (session_id + cwd only) infers codex via store!
    assert run_cli(
        cmd_argv("PostToolUse", "close_agent"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": codex_root_sid,
                "turn_id": "turn-003",
                "cwd": str(repo),
                "hook_event_name": "PostToolUse",
                "tool_name": "close_agent",
                "tool_input": {"id": codex_child_sid},
                "tool_response": {"closed": True},
            }
        ),
    )[0] == 0
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == [codex_root_sid]

    assert json.loads(
        run_cli(
            cmd_argv("Stop"),
            cwd=repo,
            stdin_text=json.dumps(
                {
                    "session_id": codex_root_sid,
                    "turn_id": "turn-003",
                    "cwd": str(repo),
                    "hook_event_name": "Stop",
                    "stop_hook_active": False,
                }
            ),
        )[1]
    ) == {}

    code, out, err = run_cli(
        cmd_argv("SessionEnd"),
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": codex_root_sid,
                "cwd": str(repo),
                "hook_event_name": "SessionEnd",
                "reason": "other",
            }
        ),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert status_json(repo)["active_sessions"] == []
    end_show = json.loads(
        run_cli(["session", "show", "--host", "codex", "--session-id", codex_root_sid, "--json"], cwd=repo)[1]
    )
    assert end_show["status"] == "released"


# ---------------------------------------------------------------------------
# Unresolved subagents fail open; parallel subagents bind by their own route token
# ---------------------------------------------------------------------------

_DELEGATIONS = (
    ("Bash", {"command": "agr plan --decision d.json"}),
    ("Bash", {"command": "agr exec route-999999999999 -- echo hi"}),
    ("Bash", {"command": "codex exec 'nested'"}),
)


def _subagent_pre_tool(
    repo: Path,
    host: str,
    agent_id: str,
    tool_name: str,
    tool_input: dict[str, object],
    *,
    env: dict[str, str] | None = None,
    **extra: object,
) -> dict[str, object]:
    code, out, err = run_cli(
        ["hook", "pre-tool", "--host", host],
        cwd=repo,
        env=env,
        stdin_text=json.dumps(
            {
                "session_id": "root",
                "agent_id": agent_id,
                "cwd": str(repo),
                "tool_name": tool_name,
                "tool_input": tool_input,
                **extra,
            }
        ),
    )
    assert code == 0, err
    return json.loads(out)


def _denial_reason(result: dict[str, object]) -> str:
    output = result["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    return str(output["permissionDecisionReason"])


def _admit_parallel(repo: Path, host: str, routes: dict[str, dict[str, str]]) -> None:
    """Admit one native dispatch per route id and bind the route ids from router events."""
    events: list[dict[str, object]] = []
    for route_id, meta in routes.items():
        payload = make_pre_plan_payload(
            repo,
            decision_id=f"dec-{route_id}",
            host_agent=host,
            target_agent=host,
            meta=meta,
            owner_session={"host": host, "session_id": "root"},
        )
        code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
        assert code == 0, err
        events.append(
            {
                "format": "agroute-route-v1",
                "route_id": route_id,
                "decision_id": f"dec-{route_id}",
                "host_agent": host,
                "target_agent": host,
                "created_at": payload["evaluated_at"],
                "owner_session": {"host": host, "session_id": "root"},
                "meta": meta,
            }
        )
    write_router_events(repo / ".git" / "agroute", events)


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


def _claude_child_transcript(path: Path, agent_id: str, content: object) -> Path:
    return _write_jsonl(
        path,
        [
            {"type": "user", "agentId": agent_id, "message": {"role": "user", "content": content}},
            {
                "type": "user",
                "agentId": agent_id,
                "message": {"role": "user", "content": "later agroute-route: route-eeeeeeeeeeee"},
            },
        ],
    )


def _bound_sessions(repo: Path) -> dict[str, str]:
    sessions = status_json(repo)["active_sessions"]
    return {s["session_id"]: s["role"] for s in sessions if s["session_id"] != "root"}


@pytest.mark.parametrize("project", ["plain-directory", "tracked-repo"])
@pytest.mark.parametrize("host", ["claude", "codex"])
def test_ad_hoc_subagent_without_dispatches_is_allowed_to_delegate(tmp_path: Path, project: str, host: str) -> None:
    if project == "tracked-repo":
        repo = init_git_repo(tmp_path / "repo")
        assert run_cli(
            ["session", "register", "--host", host, "--session-id", "root", "--role", "workstream-coordinator"],
            cwd=repo,
        )[0] == 0
    else:
        repo = tmp_path / "plain"
        repo.mkdir()
    spawn = "Agent" if host == "claude" else "spawn_agent"
    for tool, tool_input in (*_DELEGATIONS, (spawn, {"prompt": "help"})):
        assert _subagent_pre_tool(repo, host, "adhoc-1", tool, tool_input) == {}


def test_unresolved_subagent_is_still_gated_by_require_routed_spawns(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")
    for tool, tool_input in (
        ("Agent", {"prompt": "help"}),
        ("Bash", {"command": "codex exec 'nested'"}),
        ("Bash", {"command": "agr exec route-999999999999 -- echo hi"}),
    ):
        reason = _denial_reason(_subagent_pre_tool(repo, "claude", "adhoc-1", tool, tool_input))
        assert "require_routed_spawns" in reason
        assert "cannot delegate" not in reason
    assert _subagent_pre_tool(repo, "claude", "adhoc-1", "Bash", {"command": "agr plan --decision d.json"}) == {}


@pytest.mark.parametrize("roles", [("reviewer", "reviewer"), ("leaf-worker", "reviewer")])
def test_unresolved_subagent_with_ambiguous_dispatches_fails_open(tmp_path: Path, roles: tuple[str, str]) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(
        repo,
        "claude",
        {
            "route-aaaaaaaaaaaa": {"role": roles[0], "ticket": "#71"},
            "route-bbbbbbbbbbbb": {"role": roles[1], "ticket": "#72"},
        },
    )
    for tool, tool_input in (*_DELEGATIONS, ("Agent", {"prompt": "help"})):
        assert _subagent_pre_tool(repo, "claude", "unknown-1", tool, tool_input) == {}
    assert "unknown-1" not in _bound_sessions(repo)


@pytest.mark.parametrize("role", ["leaf-worker", "reviewer"])
def test_explicit_env_role_still_denies_unbound_subagent(tmp_path: Path, role: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    env = {"AGREIN_ROLE": role, "AGREIN_SESSION_ID": "env-child"}
    assert role in _denial_reason(
        _subagent_pre_tool(repo, "claude", "env-child", "Agent", {"prompt": "help"}, env=env)
    )
    # The same export does not apply to a different subagent.
    assert _subagent_pre_tool(repo, "claude", "other-child", "Agent", {"prompt": "help"}, env=env) == {}


@pytest.mark.parametrize("location", ["derived", "agent_transcript_path", "agentTranscriptPath"])
@pytest.mark.parametrize(
    "first_meta", [{"role": "epic-coordinator", "epic": "#58"}, {"role": "reviewer", "ticket": "#60"}]
)
def test_parallel_claude_subagents_bind_by_their_own_route_token(
    tmp_path: Path, location: str, first_meta: dict[str, str]
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(
        repo,
        "claude",
        {"route-aaaaaaaaaaaa": first_meta, "route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}},
    )
    parent = tmp_path / "projects" / "root.jsonl"
    children = {
        "child-a": "Work\n\nagroute-route: route-aaaaaaaaaaaa",
        "child-b": [{"type": "text", "text": "Implement #61"}, {"type": "text", "text": "agroute-route: route-bbbbbbbbbbbb"}],
    }

    def call(agent_id: str, tool: str, tool_input: dict[str, object]) -> dict[str, object]:
        extra: dict[str, object] = {"transcript_path": str(parent)}
        if location != "derived":
            extra[location] = str(tmp_path / "explicit" / f"{agent_id}.jsonl")
        return _subagent_pre_tool(repo, "claude", agent_id, tool, tool_input, **extra)

    for agent_id, content in children.items():
        path = (
            tmp_path / "projects" / "root" / "subagents" / f"agent-{agent_id}.jsonl"
            if location == "derived"
            else tmp_path / "explicit" / f"{agent_id}.jsonl"
        )
        _claude_child_transcript(path, agent_id, content)

    # The later-dispatched child calls first: resolution must not depend on arrival order.
    reason = _denial_reason(call("child-b", "Agent", {"prompt": "nested"}))
    assert "leaf-worker" in reason and "#61" in reason
    plan = call("child-a", "Bash", {"command": "agr plan --decision d.json"})
    if first_meta["role"] == "reviewer":
        assert "'reviewer'" in _denial_reason(plan)
    else:
        assert plan == {}
    assert _bound_sessions(repo) == {"child-a": first_meta["role"], "child-b": "leaf-worker"}


@pytest.mark.parametrize(
    "attack",
    [
        "symlinked-file",
        "symlinked-directory",
        "dotdot-explicit-path",
        "traversing-agent-id",
        "foreign-agentId",
        "conflicting-tokens",
        "token-only-in-later-message",
        "no-token",
    ],
)
def test_claude_subagent_transcripts_that_prove_nothing_do_not_bind(tmp_path: Path, attack: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(
        repo,
        "claude",
        {
            "route-aaaaaaaaaaaa": {"role": "reviewer", "ticket": "#60"},
            "route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"},
        },
    )
    agent_id = "../escape" if attack == "traversing-agent-id" else "child-x"
    parent = tmp_path / "projects" / "root.jsonl"
    subagents = tmp_path / "projects" / "root" / "subagents"
    subagents.mkdir(parents=True)
    target = subagents / f"agent-{agent_id}.jsonl"
    prompt = "agroute-route: route-bbbbbbbbbbbb"
    extra: dict[str, object] = {"transcript_path": str(parent)}
    if attack == "symlinked-file":
        target.symlink_to(_claude_child_transcript(tmp_path / "real.jsonl", agent_id, prompt))
    elif attack == "symlinked-directory":
        real = tmp_path / "real-dir"
        _claude_child_transcript(real / "t.jsonl", agent_id, prompt)
        (tmp_path / "linked").symlink_to(real, target_is_directory=True)
        extra["agent_transcript_path"] = str(tmp_path / "linked" / "t.jsonl")
    elif attack == "dotdot-explicit-path":
        _claude_child_transcript(tmp_path / "outside.jsonl", agent_id, prompt)
        extra["agent_transcript_path"] = f"{subagents}/../../../outside.jsonl"
    elif attack == "traversing-agent-id":
        (subagents / "agent-..").mkdir()
        _claude_child_transcript(subagents / "agent-.." / "escape.jsonl", agent_id, prompt)
        assert target.is_file()
    elif attack == "foreign-agentId":
        _claude_child_transcript(target, "somebody-else", prompt)
    elif attack == "conflicting-tokens":
        _claude_child_transcript(target, agent_id, prompt + "\nagroute-route: route-aaaaaaaaaaaa")
    elif attack == "token-only-in-later-message":
        _write_jsonl(
            target,
            [
                {"type": "user", "message": {"role": "user", "content": "no token here"}},
                {"type": "user", "message": {"role": "user", "content": prompt}},
            ],
        )
    else:
        _claude_child_transcript(target, agent_id, "just explore the repository")

    assert _subagent_pre_tool(repo, "claude", agent_id, "Agent", {"prompt": "nested"}, **extra) == {}
    assert _bound_sessions(repo) == {}
    assert [d["status"] for d in status_json(repo)["admitted_dispatches"]] == ["admitted", "admitted"]


@pytest.mark.parametrize(
    "prompt", ["Review\nagroute-route: route-dddddddddddd", "just explore the repository"], ids=["stale-token", "no-token"]
)
def test_claude_subagent_does_not_take_an_unrelated_single_routed_dispatch(tmp_path: Path, prompt: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    path = _claude_child_transcript(tmp_path / "child.jsonl", "adhoc-2", prompt)
    assert _subagent_pre_tool(
        repo, "claude", "adhoc-2", "Agent", {"prompt": "nested"}, agent_transcript_path=str(path)
    ) == {}
    assert _bound_sessions(repo) == {}
    assert [d["status"] for d in status_json(repo)["admitted_dispatches"]] == ["admitted"]


def test_single_dispatch_prebind_without_a_readable_child_transcript(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    reason = _denial_reason(
        _subagent_pre_tool(
            repo, "claude", "child-b", "Agent", {"prompt": "nested"},
            transcript_path=str(tmp_path / "projects" / "root.jsonl"),
        )
    )
    assert "leaf-worker" in reason and "#61" in reason


def test_single_unrouted_dispatch_prebinds_a_tokenless_child(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    payload = make_pre_plan_payload(
        repo,
        host_agent="claude",
        target_agent="claude",
        meta={"role": "leaf-worker", "ticket": "#61"},
        owner_session={"host": "claude", "session_id": "root"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))[0] == 0
    path = _claude_child_transcript(tmp_path / "child.jsonl", "child-b", "Implement #61")
    assert "leaf-worker" in _denial_reason(
        _subagent_pre_tool(repo, "claude", "child-b", "Agent", {"prompt": "nested"}, agent_transcript_path=str(path))
    )


def _codex_rollout(path: Path, thread_id: str, prompt: str, *, event_msg: bool = False) -> Path:
    example = "agroute-route: route-aaaaaaaaaaaa"

    def message(role: str, text: str) -> dict[str, object]:
        return {
            "type": "response_item",
            "payload": {"type": "message", "role": role, "content": [{"type": "input_text", "text": text}]},
        }

    user = (
        {"type": "event_msg", "payload": {"type": "user_message", "message": prompt}}
        if event_msg
        else message("user", prompt)
    )
    return _write_jsonl(
        path,
        [
            {"type": "session_meta", "payload": {"id": thread_id, "base_instructions": {"text": "x" * 40000}}},
            {"type": "event_msg", "payload": {"type": "task_started"}},
            *[message("developer", f"example {i}: {example}") for i in range(3)],
            {"type": "response_item", "payload": {"type": "message", "role": "system", "content": example}},
            message("user", f"# AGENTS.md instructions for /work\n\n<INSTRUCTIONS>\n{example}\n</INSTRUCTIONS>"),
            message("user", f"<environment_context>\n  {example}\n</environment_context>"),
            {"type": "turn_context", "payload": {}},
            user,
            message("user", "later agroute-route: route-eeeeeeeeeeee"),
        ],
    )


@pytest.mark.parametrize("event_msg", [False, True], ids=["response_item", "event_msg"])
def test_parallel_codex_subagents_bind_by_their_own_rollout_prompt(tmp_path: Path, event_msg: bool) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(
        repo,
        "codex",
        {
            "route-aaaaaaaaaaaa": {"role": "epic-coordinator", "epic": "#58"},
            "route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"},
            "route-cccccccccccc": {"role": "reviewer", "ticket": "#60"},
        },
    )
    rollouts = {
        child: _codex_rollout(
            tmp_path / "sessions" / f"rollout-{child}.jsonl",
            child,
            f"Do the work.\n\nagroute-route: route-{letter * 12}",
            event_msg=event_msg,
        )
        for child, letter in (("cx-epic", "a"), ("cx-leaf", "b"), ("cx-review", "c"))
    }

    def call(child: str, tool: str, tool_input: dict[str, object]) -> dict[str, object]:
        return _subagent_pre_tool(
            repo, "codex", child, tool, tool_input, turn_id="t-1", transcript_path=str(rollouts[child])
        )

    assert "'reviewer'" in _denial_reason(call("cx-review", "spawn_agent", {"message": "nested"}))
    assert "'leaf-worker'" in _denial_reason(call("cx-leaf", "Bash", {"command": "codex exec 'nested'"}))
    assert call("cx-epic", "Bash", {"command": "agr plan --decision d.json"}) == {}
    assert _bound_sessions(repo) == {
        "cx-epic": "epic-coordinator",
        "cx-leaf": "leaf-worker",
        "cx-review": "reviewer",
    }


@pytest.mark.parametrize("case", ["foreign-thread", "symlink"])
def test_codex_rollout_that_is_not_the_subagents_own_does_not_bind(tmp_path: Path, case: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(
        repo,
        "codex",
        {
            "route-aaaaaaaaaaaa": {"role": "reviewer", "ticket": "#60"},
            "route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"},
        },
    )
    path = _codex_rollout(
        tmp_path / "rollout.jsonl",
        "root" if case == "foreign-thread" else "cx-child",
        "agroute-route: route-bbbbbbbbbbbb",
    )
    if case == "symlink":
        link = tmp_path / "rollout-link.jsonl"
        link.symlink_to(path)
        path = link
    assert _subagent_pre_tool(
        repo, "codex", "cx-child", "spawn_agent", {"message": "nested"}, turn_id="t-1", transcript_path=str(path)
    ) == {}
    assert _bound_sessions(repo) == {}


def test_nested_claude_subagent_binds_by_token_to_its_coordinators_dispatch(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(
        repo,
        "claude",
        {
            "route-aaaaaaaaaaaa": {"role": "epic-coordinator", "epic": "#58"},
            "route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"},
        },
    )
    epic = _claude_child_transcript(tmp_path / "epic.jsonl", "child-epic", "agroute-route: route-aaaaaaaaaaaa")
    assert _subagent_pre_tool(
        repo, "claude", "child-epic", "Bash", {"command": "agr plan --decision d.json"},
        agent_transcript_path=str(epic),
    ) == {}
    payload = make_pre_plan_payload(
        repo,
        decision_id="dec-grand",
        host_agent="claude",
        target_agent="claude",
        meta={"role": "reviewer", "ticket": "#62"},
        owner_session={"host": "claude", "session_id": "child-epic"},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 0, err
    write_router_events(
        repo / ".git" / "agroute",
        [
            {
                "format": "agroute-route-v1",
                "route_id": "route-cccccccccccc",
                "decision_id": "dec-grand",
                "host_agent": "claude",
                "target_agent": "claude",
                "created_at": payload["evaluated_at"],
                "owner_session": {"host": "claude", "session_id": "child-epic"},
                "meta": {"role": "reviewer", "ticket": "#62"},
            }
        ],
    )
    # Claude reports the root session id for grandchildren, and root still owns the leaf dispatch.
    grand = _claude_child_transcript(tmp_path / "grand.jsonl", "grand-1", "agroute-route: route-cccccccccccc")
    reason = _denial_reason(
        _subagent_pre_tool(repo, "claude", "grand-1", "Agent", {"prompt": "x"}, agent_transcript_path=str(grand))
    )
    assert "'reviewer'" in reason and "#62" in reason


def _admit_replacement(
    repo: Path, route_id: str, replaces: str, meta: dict[str, str], host: str = "claude"
) -> None:
    payload = make_pre_plan_payload(
        repo,
        decision_id=f"dec-{route_id}",
        host_agent=host,
        target_agent=host,
        meta=meta,
        owner_session={"host": host, "session_id": "root"},
    )
    payload["replaces"] = replaces
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 0, err
    write_router_events(
        repo / ".git" / "agroute",
        [
            {
                "format": "agroute-route-v1",
                "route_id": route_id,
                "decision_id": f"dec-{route_id}",
                "host_agent": host,
                "target_agent": host,
                "created_at": payload["evaluated_at"],
                "owner_session": {"host": host, "session_id": "root"},
                "meta": meta,
            }
        ],
    )


def _claude_call(
    repo: Path,
    agent_id: str,
    prompt: str,
    tool: str = "Agent",
    tool_input: dict[str, object] | None = None,
) -> dict[str, object]:
    path = _claude_child_transcript(repo.parent / "own" / f"{agent_id}.jsonl", agent_id, prompt)
    return _subagent_pre_tool(
        repo, "claude", agent_id, tool, tool_input or {"prompt": "nested"}, agent_transcript_path=str(path)
    )


def test_token_identified_leaf_is_denied_when_its_registration_conflicts(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    meta = {"role": "leaf-worker", "ticket": "#61"}
    _admit_parallel(repo, "claude", {"route-aaaaaaaaaaaa": meta})
    assert "leaf-worker" in _denial_reason(_claude_call(repo, "child-a", "agroute-route: route-aaaaaaaaaaaa"))
    _admit_replacement(repo, "route-bbbbbbbbbbbb", "route-aaaaaaaaaaaa", meta)

    for tool, tool_input in (
        ("Agent", {"prompt": "nested"}),
        ("Bash", {"command": "codex exec 'nested'"}),
        ("Bash", {"command": "agr plan --decision d.json"}),
    ):
        reason = _denial_reason(_claude_call(repo, "child-b", "agroute-route: route-bbbbbbbbbbbb", tool, tool_input))
        assert "'leaf-worker'" in reason and "#61" in reason and "cannot delegate" in reason
    # Enforcing the role does not take ownership from the still-active first worker.
    assert _bound_sessions(repo) == {"child-a": "leaf-worker"}


def test_token_identified_reviewer_is_denied_when_its_registration_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agrein import hooks
    from agrein.validation import AgReinError

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AgReinError("session register: refused")

    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "reviewer", "ticket": "#61"}})
    monkeypatch.setattr(hooks, "_register_child_from_dispatch", refuse)
    reason = _denial_reason(_claude_call(repo, "child-b", "agroute-route: route-bbbbbbbbbbbb"))
    assert "'reviewer'" in reason and "#61" in reason


def test_token_identified_epic_coordinator_keeps_coordinator_rules_when_registration_conflicts(
    tmp_path: Path,
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    meta = {"role": "epic-coordinator", "epic": "#58"}
    _admit_parallel(repo, "claude", {"route-aaaaaaaaaaaa": meta})
    plan = {"command": "agr plan --decision d.json"}
    assert _claude_call(repo, "epic-a", "agroute-route: route-aaaaaaaaaaaa", "Bash", plan) == {}
    _admit_replacement(repo, "route-bbbbbbbbbbbb", "route-aaaaaaaaaaaa", meta)

    # Rule A never applies to a coordinator; Rule B still does when enabled.
    assert _claude_call(repo, "epic-b", "agroute-route: route-bbbbbbbbbbbb", "Bash", plan) == {}
    assert _claude_call(repo, "epic-b", "agroute-route: route-bbbbbbbbbbbb") == {}
    assert _bound_sessions(repo) == {"epic-a": "epic-coordinator"}
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")
    reason = _denial_reason(_claude_call(repo, "epic-b", "agroute-route: route-bbbbbbbbbbbb"))
    assert "require_routed_spawns" in reason and "cannot delegate" not in reason


@pytest.mark.parametrize("gate", ["require_routed_spawns", "env-role"])
@pytest.mark.parametrize(
    "case", ["unsearchable-directory", "unsearchable-derived-directory", "unreadable-file", "unknown-home"]
)
def test_unreadable_transcript_does_not_bypass_policy_or_env_role(tmp_path: Path, case: str, gate: str) -> None:
    if case != "unknown-home" and os.geteuid() == 0:
        pytest.skip("permission bits do not restrict root")
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    env: dict[str, str] | None = None
    if gate == "env-role":
        env = {"AGREIN_ROLE": "reviewer", "AGREIN_SESSION_ID": "child-x"}
    else:
        (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")

    extra: dict[str, object]
    locked: Path | None = None
    if case == "unknown-home":
        extra = {"agent_transcript_path": "~agrein-no-such-user/t.jsonl"}
    elif case == "unsearchable-derived-directory":
        parent = tmp_path / "projects" / "root.jsonl"
        _claude_child_transcript(
            parent.with_suffix("") / "subagents" / "agent-child-x.jsonl", "child-x", "no token"
        )
        locked = parent.with_suffix("") / "subagents"
        extra = {"transcript_path": str(parent)}
    else:
        path = _claude_child_transcript(tmp_path / "locked" / "t.jsonl", "child-x", "no token")
        locked = path if case == "unreadable-file" else path.parent
        extra = {"agent_transcript_path": str(path)}

    mode = locked.stat().st_mode if locked is not None else 0
    try:
        if locked is not None:
            locked.chmod(0)
        result = _subagent_pre_tool(repo, "claude", "child-x", "Agent", {"prompt": "nested"}, env=env, **extra)
    finally:
        if locked is not None:
            locked.chmod(mode)

    reason = _denial_reason(result)
    assert ("'reviewer'" if gate == "env-role" else "require_routed_spawns = true blocks") in reason
    assert _bound_sessions(repo) == {}


@pytest.mark.parametrize(
    "case",
    [
        "foreign-agentId",
        "symlinked-file-stale-token",
        "symlinked-file-conflicting-tokens",
        "symlinked-file-matching-token",
        "symlinked-directory-no-token",
        "symlinked-directory-missing-file",
        "dotdot-explicit-path",
        "traversing-agent-id",
        "own-file-conflicting-tokens",
        "own-file-stale-token",
    ],
)
def test_untrusted_claude_transcript_does_not_take_the_single_routed_dispatch(tmp_path: Path, case: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    match = "agroute-route: route-bbbbbbbbbbbb"
    stale = "agroute-route: route-dddddddddddd"
    agent_id = "../escape" if case == "traversing-agent-id" else "adhoc-3"
    owner = "somebody-else" if case == "foreign-agentId" else agent_id
    prompt = {
        "symlinked-file-conflicting-tokens": f"{match}\n{stale}",
        "own-file-conflicting-tokens": f"{match}\n{stale}",
        "symlinked-file-matching-token": match,
        "symlinked-directory-no-token": "just explore",
    }.get(case, stale)
    path = _claude_child_transcript(tmp_path / "real" / "t.jsonl", owner, prompt)
    extra: dict[str, object] = {"agent_transcript_path": str(path)}
    if case.startswith("symlinked-file"):
        link = tmp_path / "link.jsonl"
        link.symlink_to(path)
        extra = {"agent_transcript_path": str(link)}
    elif case.startswith("symlinked-directory"):
        link = tmp_path / "linked"
        link.symlink_to(path.parent, target_is_directory=True)
        name = "absent.jsonl" if case.endswith("missing-file") else "t.jsonl"
        extra = {"agent_transcript_path": str(link / name)}
    elif case == "dotdot-explicit-path":
        extra = {"agent_transcript_path": f"{path.parent}/../real/t.jsonl"}
    elif case == "traversing-agent-id":
        extra = {"transcript_path": str(tmp_path / "projects" / "root.jsonl")}

    assert _subagent_pre_tool(repo, "claude", agent_id, "Agent", {"prompt": "nested"}, **extra) == {}
    assert _bound_sessions(repo) == {}
    assert [d["status"] for d in status_json(repo)["admitted_dispatches"]] == ["admitted"]
    # The dispatch is still there for the worker it was admitted for.
    reason = _denial_reason(_claude_call(repo, "real-leaf", match))
    assert "'leaf-worker'" in reason and "#61" in reason


@pytest.mark.parametrize("case", ["foreign-thread", "symlink"])
def test_untrusted_codex_rollout_does_not_take_the_single_routed_dispatch(tmp_path: Path, case: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "codex", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    path = _codex_rollout(
        tmp_path / "rollout.jsonl",
        "root" if case == "foreign-thread" else "cx-adhoc",
        "agroute-route: route-dddddddddddd",
    )
    if case == "symlink":
        link = tmp_path / "rollout-link.jsonl"
        link.symlink_to(path)
        path = link
    call = {"message": "nested"}
    assert _subagent_pre_tool(
        repo, "codex", "cx-adhoc", "spawn_agent", call, turn_id="t-1", transcript_path=str(path)
    ) == {}
    assert _bound_sessions(repo) == {}
    own = _codex_rollout(tmp_path / "own.jsonl", "cx-leaf", "agroute-route: route-bbbbbbbbbbbb")
    assert "'leaf-worker'" in _denial_reason(
        _subagent_pre_tool(repo, "codex", "cx-leaf", "spawn_agent", call, turn_id="t-2", transcript_path=str(own))
    )


def _symlinked_host_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host_dir: str) -> Path:
    """Make ``<tmp>/home/<host_dir>`` a symlink into separate storage and point ``HOME`` at ``home``.

    Everything lives under *tmp_path*: the real ``~/.claude`` and ``~/.codex`` are never touched.
    """
    home = tmp_path / "home"
    storage = tmp_path / "storage" / host_dir.lstrip(".")
    storage.mkdir(parents=True)
    home.mkdir()
    (home / host_dir).symlink_to(storage, target_is_directory=True)
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.mark.parametrize("location", ["derived", "agent_transcript_path", "agentTranscriptPath"])
@pytest.mark.parametrize("parallel", [False, True], ids=["single", "parallel"])
def test_claude_subagent_under_symlinked_claude_home_binds_and_is_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, location: str, parallel: bool
) -> None:
    """A symlinked ``~/.claude`` is host storage, not a symlinked transcript: the routed leaf binds."""
    repo = init_git_repo(tmp_path / "repo")
    routes = {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}}
    if parallel:
        routes = {"route-aaaaaaaaaaaa": {"role": "reviewer", "ticket": "#60"}, **routes}
    _admit_parallel(repo, "claude", routes)
    home = _symlinked_host_home(tmp_path, monkeypatch, ".claude")
    parent = home / ".claude" / "projects" / "repo" / "root.jsonl"
    child = parent.with_suffix("") / "subagents" / "agent-child-b.jsonl"
    _claude_child_transcript(child, "child-b", "Implement #61\n\nagroute-route: route-bbbbbbbbbbbb")
    extra: dict[str, object] = {"transcript_path": str(parent)} if location == "derived" else {location: str(child)}

    reason = _denial_reason(_subagent_pre_tool(repo, "claude", "child-b", "Agent", {"prompt": "nested"}, **extra))
    assert "'leaf-worker'" in reason and "#61" in reason and "cannot delegate" in reason
    assert _bound_sessions(repo) == {"child-b": "leaf-worker"}


@pytest.mark.parametrize("parallel", [False, True], ids=["single", "parallel"])
def test_codex_subagent_under_symlinked_codex_home_binds_and_is_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parallel: bool
) -> None:
    """A symlinked ``~/.codex`` is host storage, not a symlinked rollout: the routed leaf binds."""
    repo = init_git_repo(tmp_path / "repo")
    routes = {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}}
    if parallel:
        routes = {"route-aaaaaaaaaaaa": {"role": "reviewer", "ticket": "#60"}, **routes}
    _admit_parallel(repo, "codex", routes)
    home = _symlinked_host_home(tmp_path, monkeypatch, ".codex")
    rollout = _codex_rollout(
        home / ".codex" / "sessions" / "2026" / "12" / "17" / "rollout-cx-leaf.jsonl",
        "cx-leaf",
        "Do the work.\n\nagroute-route: route-bbbbbbbbbbbb",
    )

    reason = _denial_reason(
        _subagent_pre_tool(
            repo, "codex", "cx-leaf", "spawn_agent", {"message": "nested"}, turn_id="t-1", transcript_path=str(rollout)
        )
    )
    assert "'leaf-worker'" in reason and "#61" in reason and "cannot delegate" in reason
    assert _bound_sessions(repo) == {"cx-leaf": "leaf-worker"}


@pytest.mark.parametrize("case", ["symlinked-leaf", "symlinked-subagents-directory"])
def test_symlinked_claude_transcript_under_symlinked_home_still_binds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    home = _symlinked_host_home(tmp_path, monkeypatch, ".claude")
    parent = home / ".claude" / "projects" / "repo" / "root.jsonl"
    subagents = parent.with_suffix("") / "subagents"
    prompt = "Implement #61\n\nagroute-route: route-bbbbbbbbbbbb"
    real_dir = tmp_path / "elsewhere" / "subagents"
    if case == "symlinked-leaf":
        subagents.mkdir(parents=True)
        real = _claude_child_transcript(real_dir / "agent-child-b.jsonl", "child-b", prompt)
        (subagents / real.name).symlink_to(real)
    else:
        _claude_child_transcript(real_dir / "agent-child-b.jsonl", "child-b", prompt)
        parent.with_suffix("").mkdir(parents=True)
        subagents.symlink_to(real_dir, target_is_directory=True)

    assert _subagent_pre_tool(
        repo, "claude", "child-b", "Agent", {"prompt": "nested"}, transcript_path=str(parent)
    ) == {}
    assert _bound_sessions(repo) == {}
    assert [d["status"] for d in status_json(repo)["admitted_dispatches"]] == ["admitted"]


@pytest.mark.parametrize("case", ["symlinked-leaf", "symlinked-day-directory"])
def test_symlinked_codex_rollout_under_symlinked_home_still_binds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "codex", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    home = _symlinked_host_home(tmp_path, monkeypatch, ".codex")
    day = home / ".codex" / "sessions" / "2026" / "12" / "17"
    real_dir = tmp_path / "elsewhere"
    rollout = _codex_rollout(real_dir / "rollout-cx-leaf.jsonl", "cx-leaf", "agroute-route: route-bbbbbbbbbbbb")
    if case == "symlinked-leaf":
        day.mkdir(parents=True)
        (day / rollout.name).symlink_to(rollout)
    else:
        day.parent.mkdir(parents=True)
        day.symlink_to(real_dir, target_is_directory=True)

    assert _subagent_pre_tool(
        repo,
        "codex",
        "cx-leaf",
        "spawn_agent",
        {"message": "nested"},
        turn_id="t-1",
        transcript_path=str(day / rollout.name),
    ) == {}
    assert _bound_sessions(repo) == {}
    assert [d["status"] for d in status_json(repo)["admitted_dispatches"]] == ["admitted"]


@pytest.mark.parametrize("kind", ["fifo", "directory"])
def test_non_regular_claude_transcript_binds_nothing_and_never_blocks(tmp_path: Path, kind: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    parent = tmp_path / "projects" / "root.jsonl"
    subagents = parent.with_suffix("") / "subagents"
    subagents.mkdir(parents=True)
    target = subagents / "agent-child-x.jsonl"
    if kind == "fifo":
        os.mkfifo(target)
    else:
        target.mkdir()

    outcome: list[dict[str, object]] = []
    # Opening a FIFO without O_NONBLOCK waits for a writer forever: run the call off the main thread
    # so a regression fails this test instead of hanging the whole suite.
    caller = threading.Thread(
        target=lambda: outcome.append(
            _subagent_pre_tool(repo, "claude", "child-x", "Agent", {"prompt": "nested"}, transcript_path=str(parent))
        ),
        daemon=True,
    )
    caller.start()
    caller.join(timeout=30)
    assert not caller.is_alive(), "the hook blocked on a non-regular transcript"
    assert outcome == [{}]
    assert _bound_sessions(repo) == {}
    assert [d["status"] for d in status_json(repo)["admitted_dispatches"]] == ["admitted"]


def _root_spawn_post_tool(repo: Path, host: str, child: str, prompt: str, status: str | None) -> None:
    response = {"agentId": child, "status": status} if host == "claude" else {"agent_id": child}
    code, _, err = run_cli(
        ["hook", "post-tool", "--host", host],
        cwd=repo,
        stdin_text=json.dumps(
            {
                "session_id": "root",
                "cwd": str(repo),
                "tool_name": "Agent" if host == "claude" else "spawn_agent",
                "tool_input": {"prompt": prompt},
                "tool_response": response,
            }
        ),
    )
    assert code == 0, err


@pytest.mark.parametrize(
    ("host", "status"),
    [("claude", "async_launched"), ("claude", "completed"), ("codex", None)],
    ids=["claude-background", "claude-foreground", "codex"],
)
def test_tokenless_spawn_post_tool_does_not_take_a_routed_dispatch(
    tmp_path: Path, host: str, status: str | None
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, host, {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    _root_spawn_post_tool(repo, host, "explore-1", "Explore the repository", status)

    assert _bound_sessions(repo) == {}
    assert run_cli(["session", "show", "--host", host, "--session-id", "explore-1", "--json"], cwd=repo)[0] != 0
    dispatch, = status_json(repo)["admitted_dispatches"]
    assert dispatch["status"] == "admitted"

    match = "agroute-route: route-bbbbbbbbbbbb"
    if host == "claude":
        assert _claude_call(repo, "explore-1", "Explore the repository") == {}
        result = _claude_call(repo, "real-leaf", match)
    else:
        own = _codex_rollout(tmp_path / "own.jsonl", "real-leaf", match)
        result = _subagent_pre_tool(
            repo, "codex", "real-leaf", "spawn_agent", {"message": "nested"}, turn_id="t-2", transcript_path=str(own)
        )
    reason = _denial_reason(result)
    assert "'leaf-worker'" in reason and "#61" in reason


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_tokened_spawn_post_tool_binds_its_routed_dispatch(tmp_path: Path, host: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, host, {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    _root_spawn_post_tool(repo, host, "leaf-1", "Implement\n\nagroute-route: route-bbbbbbbbbbbb", "async_launched")
    assert _bound_sessions(repo) == {"leaf-1": "leaf-worker"}


@pytest.mark.parametrize("bound", ["lines", "bytes"])
@pytest.mark.parametrize("past", [False, True], ids=["just-within", "just-past"])
def test_subagent_prompt_is_read_only_within_the_head_bound(tmp_path: Path, bound: str, past: bool) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_parallel(repo, "claude", {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})
    prompt = {
        "type": "user",
        "agentId": "child-b",
        "message": {"role": "user", "content": "agroute-route: route-bbbbbbbbbbbb"},
    }
    if bound == "lines":
        preamble: list[dict[str, object]] = [{"type": "summary"}] * (128 if past else 127)
    else:
        prompt_bytes = len(json.dumps(prompt)) + 1
        empty_bytes = len(json.dumps({"type": "summary", "pad": ""})) + 1
        # The prompt line ends one byte inside the 4 MiB budget, or one byte beyond it.
        total = (4 << 20) + (1 if past else -1)
        preamble = [{"type": "summary", "pad": "x" * (total - prompt_bytes - empty_bytes)}]
    path = _write_jsonl(tmp_path / "child.jsonl", [*preamble, prompt])
    result = _subagent_pre_tool(
        repo, "claude", "child-b", "Agent", {"prompt": "nested"}, agent_transcript_path=str(path)
    )
    if past:
        assert result == {}
        assert _bound_sessions(repo) == {}
    else:
        assert "'leaf-worker'" in _denial_reason(result)
        assert _bound_sessions(repo) == {"child-b": "leaf-worker"}


# ---------------------------------------------------------------------------
# Root SessionEnd releases the in-process subagents it hosts, and nothing else
# ---------------------------------------------------------------------------


def _hook(
    repo: Path,
    event: str,
    payload: dict[str, object],
    *,
    host: str = "claude",
    env: dict[str, str] | None = None,
) -> dict[str, object]:
    code, out, err = run_cli(
        ["hook", event, "--host", host],
        cwd=repo,
        env=env,
        stdin_text=json.dumps({"cwd": str(repo), **payload}),
    )
    assert code == 0, err
    return json.loads(out)


def _show_session(repo: Path, host: str, session_id: str) -> dict[str, object]:
    code, out, err = run_cli(["session", "show", "--host", host, "--session-id", session_id, "--json"], cwd=repo)
    assert code == 0, err
    return json.loads(out)


def _register(repo: Path, session_id: str, *args: str, host: str = "claude") -> None:
    code, _, err = run_cli(["session", "register", "--host", host, "--session-id", session_id, *args], cwd=repo)
    assert code == 0, err


def _replan(repo: Path, ticket: str, *, host: str = "claude") -> tuple[int, str]:
    payload = make_pre_plan_payload(
        repo,
        decision_id="dec-replan",
        host_agent=host,
        target_agent=host,
        meta={"role": "leaf-worker", "ticket": ticket},
        owner_session={"host": host, "session_id": "root-next"},
        evaluated_at="2026-12-15T11:00:00Z",
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    return code, err


def _spawn_native_child(
    repo: Path,
    host: str,
    *,
    owner: str,
    root: str,
    child: str,
    meta: dict[str, str],
    task_name: str | None = None,
) -> None:
    """Register an in-process subagent the way the host's spawn ``PostToolUse`` does.

    ``owner`` is the calling session: the root itself, or a subagent running inside ``root``.
    """
    payload = make_pre_plan_payload(
        repo,
        decision_id=f"dec-{child}",
        host_agent=host,
        target_agent=host,
        meta=meta,
        owner_session={"host": host, "session_id": owner},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 0, err
    tool, response = ("Agent", {"agentId": child}) if host == "claude" else ("spawn_agent", {"agent_id": child})
    if task_name is not None:
        response["task_name"] = task_name
    call: dict[str, object] = {
        "session_id": root,
        "tool_name": tool,
        "tool_input": {"prompt": "Go"},
        "tool_response": response,
    }
    if owner != root:
        call["agent_id"] = owner
    _hook(repo, "post-tool", call, host=host)
    assert _show_session(repo, host, child)["parent_session_id"] == owner


def _admit_routed(
    repo: Path, *, host: str, target: str, owner: str, route_id: str, meta: dict[str, str]
) -> None:
    """Admit a CLI-executed dispatch owned by ``owner`` and bind ``route_id`` to it from a router event."""
    payload = make_pre_plan_payload(
        repo,
        decision_id=f"dec-{route_id}",
        host_agent=host,
        target_agent=target,
        execution_mode="cli",
        meta=meta,
        owner_session={"host": host, "session_id": owner},
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 0, err
    write_router_events(
        repo / ".git" / "agroute",
        [
            {
                "format": "agroute-route-v1",
                "route_id": route_id,
                "decision_id": f"dec-{route_id}",
                "host_agent": host,
                "target_agent": target,
                "created_at": payload["evaluated_at"],
                "owner_session": {"host": host, "session_id": owner},
                "meta": meta,
            }
        ],
    )


def _start_detached_worker(repo: Path, host: str, session_id: str, route_id: str) -> dict[str, object]:
    """Start a CLI worker the way ``agr exec`` does: its own ``SessionStart`` with the route ID in its env."""
    _hook(repo, "session-start", {"session_id": session_id}, host=host, env={"AGREIN_ROUTE_ID": route_id})
    return _show_session(repo, host, session_id)


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_root_session_end_releases_foreground_child_whose_outer_post_tool_never_fired(
    tmp_path: Path, host: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"}, host=host)
    _admit_parallel(repo, host, {"route-bbbbbbbbbbbb": {"role": "leaf-worker", "ticket": "#61"}})

    # The child's first hook registers it; the host dies before PostToolUse(Agent/spawn_agent).
    _hook(
        repo,
        "pre-tool",
        {"session_id": "root", "agent_id": "child-61", "tool_name": "Bash", "tool_input": {"command": "pytest -q"}},
        host=host,
    )
    assert _bound_sessions(repo) == {"child-61": "leaf-worker"}
    code, err = _replan(repo, "#61", host=host)
    assert code != 0 and "already actively owned" in err

    assert _hook(repo, "session-end", {"session_id": "root"}, host=host) == {}

    st = status_json(repo)
    assert st["active_sessions"] == []
    assert st["admitted_dispatches"] == []
    child = _show_session(repo, host, "child-61")
    assert (child["status"], child["role"], child["parent_session_id"]) == ("released", "leaf-worker", "root")
    code, err = _replan(repo, "#61", host=host)
    assert code == 0, err


@pytest.mark.parametrize("coordinator", ["still-active", "already-completed"])
@pytest.mark.parametrize("host", ["claude", "codex"])
def test_root_session_end_releases_grandchildren_of_an_epic_coordinator(
    tmp_path: Path, host: str, coordinator: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"}, host=host)
    spawn = {"host": host, "root": "root"}
    _spawn_native_child(repo, owner="root", child="epic-58", meta={"role": "epic-coordinator", "epic": "#58"}, **spawn)
    _spawn_native_child(
        repo, owner="epic-58", child="leaf-61", meta={"role": "leaf-worker", "epic": "#58", "ticket": "#61"}, **spawn
    )
    _spawn_native_child(repo, owner="epic-58", child="deep-epic", meta={"role": "epic-coordinator", "epic": "#59"}, **spawn)
    _spawn_native_child(
        repo, owner="deep-epic", child="leaf-62", meta={"role": "leaf-worker", "epic": "#59", "ticket": "#62"}, **spawn
    )
    if coordinator == "already-completed":
        code, _, err = run_cli(
            ["session", "release", "--host", host, "--session-id", "epic-58", "--status", "completed"], cwd=repo
        )
        assert code == 0, err

    _hook(repo, "session-end", {"session_id": "root"}, host=host)

    assert status_json(repo)["active_sessions"] == []
    expected = "completed" if coordinator == "already-completed" else "released"
    assert _show_session(repo, host, "epic-58")["status"] == expected
    for sid in ("leaf-61", "deep-epic", "leaf-62"):
        assert _show_session(repo, host, sid)["status"] == "released"
    code, err = _replan(repo, "#61", host=host)
    assert code == 0, err


def test_root_session_end_releases_children_after_the_root_row_was_already_released(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    _spawn_native_child(
        repo, "claude", owner="root", root="root", child="leaf-61", meta={"role": "leaf-worker", "ticket": "#61"}
    )
    assert run_cli(["session", "release", "--host", "claude", "--session-id", "root"], cwd=repo)[0] == 0

    _hook(repo, "session-end", {"session_id": "root"})

    assert status_json(repo)["active_sessions"] == []


def test_root_session_end_releases_native_claims_owned_by_its_dead_children(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    _spawn_native_child(
        repo, "claude", owner="root", root="root", child="epic-58", meta={"role": "epic-coordinator", "epic": "#58"}
    )
    for decision, target, ticket in (("dec-native", "claude", "#61"), ("dec-cli", "codex", "#63")):
        payload = make_pre_plan_payload(
            repo,
            decision_id=decision,
            host_agent="claude",
            target_agent=target,
            meta={"role": "leaf-worker", "ticket": ticket},
            owner_session={"host": "claude", "session_id": "epic-58"},
        )
        code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
        assert code == 0, err

    _hook(repo, "session-end", {"session_id": "root"})

    # A dead subagent can never spawn its native claim. A cross-host claim may belong to a
    # detached CLI worker, so it is left for route close or `agrein dispatch release`.
    assert [d["decision_id"] for d in status_json(repo)["admitted_dispatches"]] == ["dec-cli"]
    code, err = _replan(repo, "#61")
    assert code == 0, err


def test_root_session_end_releases_a_bound_dispatch_that_never_got_a_child_row(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"conversationId": "root"}, host="agy")
    payload = make_pre_plan_payload(
        repo,
        meta={"role": "leaf-worker", "ticket": "#61"},
        owner_session={"host": "agy", "session_id": "root"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))[0] == 0
    _hook(
        repo,
        "post-tool",
        {"conversationId": "root", "toolCall": {"name": "swarm", "args": {"action": "add", "name": "w-61"}}},
        host="agy",
    )
    disp, = status_json(repo)["admitted_dispatches"]
    assert (disp["status"], disp["worker_name"]) == ("bound", "w-61")

    _hook(repo, "session-end", {"conversationId": "root"}, host="agy")

    assert status_json(repo)["admitted_dispatches"] == []
    code, err = _replan(repo, "#61", host="agy")
    assert code == 0, err


def test_session_end_leaves_other_roots_children_and_coordinator_sessions_alone(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    _hook(repo, "session-start", {"session_id": "other"})
    _spawn_native_child(
        repo, "claude", owner="root", root="root", child="mine", meta={"role": "leaf-worker", "ticket": "#61"}
    )
    _spawn_native_child(
        repo, "claude", owner="other", root="other", child="theirs", meta={"role": "leaf-worker", "ticket": "#62"}
    )
    _register(repo, "successor", "--role", "workstream-coordinator", "--parent-session-id", "root")
    _register(repo, "successor-child", "--role", "leaf-worker", "--ticket", "#63", "--parent-session-id", "successor")

    _hook(repo, "session-end", {"session_id": "root"})

    active = {s["session_id"] for s in status_json(repo)["active_sessions"]}
    assert active == {"other", "theirs", "successor", "successor-child"}


def test_session_end_scoped_to_a_subagent_releases_only_that_subagents_subtree(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    spawn = {"host": "claude", "root": "root"}
    _spawn_native_child(repo, owner="root", child="epic-58", meta={"role": "epic-coordinator", "epic": "#58"}, **spawn)
    _spawn_native_child(
        repo, owner="epic-58", child="leaf-61", meta={"role": "leaf-worker", "epic": "#58", "ticket": "#61"}, **spawn
    )
    _spawn_native_child(repo, owner="root", child="sibling", meta={"role": "leaf-worker", "ticket": "#62"}, **spawn)

    _hook(repo, "session-end", {"session_id": "root", "agent_id": "epic-58"})

    assert {s["session_id"] for s in status_json(repo)["active_sessions"]} == {"root", "sibling"}


# A worker the root launched but does not host outlives it: it is retired by its route closing or
# by its own SessionEnd. Releasing it would admit a second worker on the same ticket.


@pytest.mark.parametrize("worker_host", ["claude", "codex"])
def test_root_session_end_keeps_a_registered_detached_worker_and_its_ticket_claim(
    tmp_path: Path, worker_host: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    _register(repo, "w1", "--role", "leaf-worker", "--ticket", "#63", "--parent-session-id", "root", host=worker_host)

    _hook(repo, "session-end", {"session_id": "root"})

    assert _show_session(repo, "claude", "root")["status"] == "released"
    assert _show_session(repo, worker_host, "w1")["status"] == "active"
    code, _, err = run_cli(
        ["session", "register", "--host", worker_host, "--session-id", "w2", "--role", "leaf-worker", "--ticket", "#63"],
        cwd=repo,
    )
    assert code != 0 and "already actively owned" in err


@pytest.mark.parametrize("worker_host", ["codex", "claude"], ids=["cross-host", "same-host"])
def test_root_session_end_keeps_a_route_launched_worker_that_is_still_running(
    tmp_path: Path, worker_host: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    _admit_routed(
        repo,
        host="claude",
        target=worker_host,
        owner="root",
        route_id="route-aaaaaaaaaaaa",
        meta={"role": "leaf-worker", "ticket": "#63"},
    )
    worker = _start_detached_worker(repo, worker_host, "worker-63", "route-aaaaaaaaaaaa")
    assert (worker["role"], worker["parent_session_id"], worker["status"]) == ("leaf-worker", "root", "active")

    _hook(repo, "session-end", {"session_id": "root"})

    assert _show_session(repo, worker_host, "worker-63")["status"] == "active"
    disp, = status_json(repo)["admitted_dispatches"]
    assert disp["route_id"] == "route-aaaaaaaaaaaa"
    code, err = _replan(repo, "#63")
    assert code != 0 and "already actively owned" in err


def test_coordinator_handoff_then_exit_keeps_a_worker_that_is_still_running(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[coord]\nquota_cmd = []\n", encoding="utf-8")
    _start_baton_on(repo, "root")
    _spawn_native_child(
        repo, "claude", owner="root", root="root", child="sub-61", meta={"role": "leaf-worker", "ticket": "#61"}
    )
    _admit_routed(
        repo,
        host="claude",
        target="codex",
        owner="root",
        route_id="route-aaaaaaaaaaaa",
        meta={"role": "leaf-worker", "ticket": "#63"},
    )
    _start_detached_worker(repo, "codex", "worker-63", "route-aaaaaaaaaaaa")

    code, _, err = run_cli(
        ["handoff", "--to", "codex", "--json"],
        cwd=repo,
        env={"AGREIN_HOST": "claude", "AGREIN_SESSION_ID": "root"},
    )
    assert code == 0, err
    assert _show_session(repo, "claude", "root")["status"] == "released"

    _hook(repo, "session-end", {"session_id": "root"})  # the outgoing TUI exits

    assert _show_session(repo, "claude", "sub-61")["status"] == "released"
    assert _show_session(repo, "codex", "worker-63")["status"] == "active"
    code, err = _replan(repo, "#63")
    assert code != 0 and "already actively owned" in err


def test_root_session_end_keeps_a_detached_epic_coordinator_and_its_live_leaf_worker(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    _admit_routed(
        repo,
        host="claude",
        target="codex",
        owner="root",
        route_id="route-eeeeeeeeeeee",
        meta={"role": "epic-coordinator", "epic": "#58"},
    )
    _start_detached_worker(repo, "codex", "epic-cx", "route-eeeeeeeeeeee")
    _admit_routed(
        repo,
        host="codex",
        target="codex",
        owner="epic-cx",
        route_id="route-111111111111",
        meta={"role": "leaf-worker", "epic": "#58", "ticket": "#61"},
    )
    leaf = _start_detached_worker(repo, "codex", "leaf-cx", "route-111111111111")
    assert (leaf["role"], leaf["parent_session_id"]) == ("leaf-worker", "epic-cx")

    _hook(repo, "session-end", {"session_id": "root"})

    assert _show_session(repo, "codex", "epic-cx")["status"] == "active"
    assert _show_session(repo, "codex", "leaf-cx")["status"] == "active"
    assert {d["route_id"] for d in status_json(repo)["admitted_dispatches"]} == {
        "route-eeeeeeeeeeee",
        "route-111111111111",
    }


def test_root_session_end_keeps_a_detached_worker_launched_by_its_released_subagent(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"})
    _spawn_native_child(
        repo, "claude", owner="root", root="root", child="epic-58", meta={"role": "epic-coordinator", "epic": "#58"}
    )
    _admit_routed(
        repo,
        host="claude",
        target="codex",
        owner="epic-58",
        route_id="route-aaaaaaaaaaaa",
        meta={"role": "leaf-worker", "epic": "#58", "ticket": "#61"},
    )
    _start_detached_worker(repo, "codex", "worker-61", "route-aaaaaaaaaaaa")

    _hook(repo, "session-end", {"session_id": "root"})

    assert _show_session(repo, "claude", "epic-58")["status"] == "released"
    assert _show_session(repo, "codex", "worker-61")["status"] == "active"


# ---------------------------------------------------------------------------
# Releasing a session never releases another owner's claim by worker name
# ---------------------------------------------------------------------------


def test_session_end_keeps_another_roots_swarm_claim_under_the_same_worker_name(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root-a"}, host="codex")
    _spawn_native_child(
        repo,
        "codex",
        owner="root-a",
        root="root-a",
        child="child-a",
        meta={"role": "leaf-worker", "ticket": "#79"},
        task_name="impl",
    )
    assert _show_session(repo, "codex", "child-a")["worker_name"] == "impl"
    _hook(repo, "session-start", {"conversationId": "root-b"}, host="agy")
    payload = make_pre_plan_payload(
        repo,
        decision_id="dec-b",
        meta={"role": "leaf-worker", "ticket": "#80"},
        owner_session={"host": "agy", "session_id": "root-b"},
    )
    assert run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))[0] == 0
    _hook(
        repo,
        "post-tool",
        {"conversationId": "root-b", "toolCall": {"name": "swarm", "args": {"action": "add", "name": "impl"}}},
        host="agy",
    )
    claims = {d["ticket"]: (d["status"], d["worker_name"]) for d in status_json(repo)["admitted_dispatches"]}
    assert claims == {"#79": ("bound", "impl"), "#80": ("bound", "impl")}
    code, err = _replan(repo, "#80", host="agy")
    assert code != 0

    _hook(repo, "session-end", {"session_id": "root-a"}, host="codex")

    assert _show_session(repo, "codex", "child-a")["status"] == "released"
    claims = {d["ticket"]: d["status"] for d in status_json(repo)["admitted_dispatches"]}
    assert claims == {"#80": "bound"}
    code, err = _replan(repo, "#80", host="agy")
    assert code != 0
    code, err = _replan(repo, "#79", host="codex")
    assert code == 0, err


@pytest.mark.parametrize("ending", ["root-session-end", "child-release"])
def test_ending_a_worker_keeps_the_same_named_worker_of_another_root_bound(tmp_path: Path, ending: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    for root, child, ticket in (("root-a", "child-a", "#79"), ("root-b", "child-b", "#80")):
        _hook(repo, "session-start", {"session_id": root}, host="codex")
        _spawn_native_child(
            repo,
            "codex",
            owner=root,
            root=root,
            child=child,
            meta={"role": "leaf-worker", "ticket": ticket},
            task_name="impl",
        )

    if ending == "root-session-end":
        _hook(repo, "session-end", {"session_id": "root-a"}, host="codex")
    else:
        code, _, err = run_cli(["session", "release", "--host", "codex", "--session-id", "child-a"], cwd=repo)
        assert code == 0, err

    assert _show_session(repo, "codex", "child-a")["status"] == "released"
    assert _show_session(repo, "codex", "child-b")["status"] == "active"
    claims = {d["ticket"]: d["status"] for d in status_json(repo)["admitted_dispatches"]}
    assert claims == {"#80": "bound"}


# ---------------------------------------------------------------------------
# Ownerless admitted dispatches bind only by route token
# ---------------------------------------------------------------------------


def _admit_ownerless(repo: Path, host: str, route_id: str | None) -> None:
    payload = make_pre_plan_payload(
        repo,
        decision_id="dec-ownerless",
        host_agent=host,
        target_agent=host,
        meta={"role": "leaf-worker", "ticket": "#61"},
        owner_session=None,
    )
    code, _, err = run_cli(["pre-plan"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 0, err
    if route_id is not None:
        write_router_events(
            repo / ".git" / "agroute",
            [
                {
                    "format": "agroute-route-v1",
                    "route_id": route_id,
                    "decision_id": "dec-ownerless",
                    "host_agent": host,
                    "target_agent": host,
                    "created_at": payload["evaluated_at"],
                    "owner_session": None,
                    "meta": {"role": "leaf-worker", "ticket": "#61"},
                }
            ],
        )


@pytest.mark.parametrize("event", ["pre-tool", "post-tool"])
@pytest.mark.parametrize(
    "routed,transcript",
    [(True, "absent"), (False, "absent"), (False, "tokenless")],
    ids=["routed-no-transcript", "unrouted-no-transcript", "unrouted-tokenless-prompt"],
)
@pytest.mark.parametrize("host", ["claude", "codex"])
def test_unrelated_subagents_first_hook_does_not_claim_an_ownerless_dispatch(
    tmp_path: Path, host: str, event: str, routed: bool, transcript: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    for root in ("session-a", "session-b"):
        _register(repo, root, "--role", "workstream-coordinator", host=host)
    _admit_ownerless(repo, host, "route-aaaaaaaaaaaa" if routed else None)

    payload: dict[str, object] = {
        "session_id": "session-b",
        "agent_id": "b-child",
        "tool_name": "Bash",
        "tool_input": {"command": "pytest -q"},
    }
    if transcript == "tokenless":
        path = tmp_path / "b-child.jsonl"
        if host == "claude":
            payload["agent_transcript_path"] = str(_claude_child_transcript(path, "b-child", "explore"))
        else:
            payload["transcript_path"] = str(_codex_rollout(path, "b-child", "explore"))
    assert _hook(repo, event, payload, host=host) == {}

    active = {s["session_id"] for s in status_json(repo)["active_sessions"]}
    assert active == {"session-a", "session-b"}
    disp, = status_json(repo)["admitted_dispatches"]
    assert (disp["status"], disp["owner_session_id"]) == ("admitted", None)


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_owning_sessions_routed_spawn_binds_after_an_unrelated_subagent_ran_first(
    tmp_path: Path, host: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")
    for root in ("session-a", "session-b"):
        _register(repo, root, "--role", "workstream-coordinator", host=host)
    _admit_ownerless(repo, host, "route-aaaaaaaaaaaa")

    _hook(
        repo,
        "pre-tool",
        {"session_id": "session-b", "agent_id": "b-child", "tool_name": "Bash", "tool_input": {"command": "ls"}},
        host=host,
    )

    prompt = "Implement #61\n\nagroute-route: route-aaaaaaaaaaaa"
    spawn = "Agent" if host == "claude" else "spawn_agent"
    assert _hook(
        repo, "pre-tool", {"session_id": "session-a", "tool_name": spawn, "tool_input": {"prompt": prompt}}, host=host
    ) == {}

    child: dict[str, object] = {
        "session_id": "session-a",
        "agent_id": "a-child",
        "tool_name": "Bash",
        "tool_input": {"command": "codex exec 'nested'"},
    }
    if host == "claude":
        child["agent_transcript_path"] = str(_claude_child_transcript(tmp_path / "a.jsonl", "a-child", prompt))
    else:
        child["transcript_path"] = str(_codex_rollout(tmp_path / "a.jsonl", "a-child", prompt))
    reason = _denial_reason(_hook(repo, "pre-tool", child, host=host))
    assert "'leaf-worker'" in reason and "#61" in reason

    bound = _show_session(repo, host, "a-child")
    assert (bound["parent_session_id"], bound["route_id"], bound["ticket"]) == ("session-a", "route-aaaaaaaaaaaa", "#61")
    disp, = status_json(repo)["admitted_dispatches"]
    assert (disp["status"], disp["owner_session_id"]) == ("bound", "session-a")


# ---------------------------------------------------------------------------
# `$[ ... ]` and `${ ... }` are expansions, never heredoc openers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "echo ${v:a<<b}\ncodex exec 'sneaky'",
        "echo ${x:-a<<b}\ncodex exec 'sneaky'",
        "echo ${x:-<<EOF}\ncodex exec 'sneaky'",
        "echo ${x:-${y:-a<<b}}\ncodex exec 'sneaky'",
        "echo ${x:-${y:-z} a<<b}\ncodex exec 'sneaky'",
        "echo ${x:-'}' a<<b}\ncodex exec 'sneaky'",
        'echo ${x:-"}" a<<b}\ncodex exec \'sneaky\'',
        "echo ${x:-\\} a<<b}\ncodex exec 'sneaky'",
        'echo "${x:-"a<<b"}"\ncodex exec \'sneaky\'',
        "out=$(echo ${x:-) a<<b})\ncodex exec 'sneaky'",
        "echo ${x:-$'\\''}; codex exec 'after ansi-c quote'; echo '}'",
        "echo ${x:-$(echo ok) a<<b}\ncodex exec 'sneaky'",
        "echo ${v#prefix}; codex exec 'after a pattern'",
        "echo ${x:-$(codex exec 'inside default')}",
        "echo ${x:-`codex exec 'inside backticks'`}",
        "x=$[ 1 << n ]\ncodex exec 'sneaky'",
        "x=$[1<<n]\ncodex exec 'sneaky'",
        "x=$[ a[1] << n ]\ncodex exec 'sneaky'",
        "x=$[ a[b[0]] + (n << m) ]\ncodex exec 'sneaky'",
        "x=$[ (1 << 2) + ((3) << n) ]\ncodex exec 'sneaky'",
        "x=$[ 1 +\n (n << m) ]\ncodex exec 'sneaky'",
        "x=$[ $[ 1 << n ] << m ]\ncodex exec 'sneaky'",
        "x=$[ ${n:-1} << m ]\ncodex exec 'sneaky'",
        "out=$(echo $[ n << m ])\ncodex exec 'sneaky'",
        "echo $[ $(codex exec 'inside arithmetic') << 2 ]",
        "(( x = ${n:-1} << m ))\ncodex exec 'sneaky'",
        "x=$(( ${n:-1} << m ))\ncodex exec 'sneaky'",
        "cat <<EOF\n${x:-a<<b}\nEOF\ncodex exec 'after heredoc'",
        "echo \\${x; codex exec 'escaped dollar'; echo }",
        "echo '${x'; codex exec 'single-quoted brace'; echo }",
        "echo ok # ${x\ncodex exec 'commented brace'\necho }",
        "echo $${x; codex exec 'pid then brace'; echo }",
        "echo ${x; codex exec 'unterminated'",
        # Process substitution inside an expansion still runs its command.
        "cat ${x:-<(codex exec hi)}",
        "echo ${x:->(codex exec hi)}",
        # `$'...'` is a string: a quote or brace inside it opens nothing.
        "echo $'\\'${' \\'; codex exec hi; echo }",
        "echo $'\\'$[' \\'; codex exec hi; echo ]",
        "echo $'\\''; codex exec 'hi'; echo \"'\"",
        "echo ${x:-$'\\'}'}; codex exec hi",
        "bash -c $'echo hi\\ncodex exec hi'",
        # `$[` is literal text in dash, which `sh` usually is.
        "sh -c 'echo $[ ; codex exec hi ; echo ]'",
        "dash -c 'echo $[ ; codex exec hi ; echo ]'",
        "sh -c 'x=$[ 1 << n ]\ncodex exec hi'",
        # Bash nests double quotes inside `$[ ... ]` and `${ ... }` within a string.
        'echo "$[ "1 << n" ]"\ncodex exec hi',
        'echo "${x:-$[ "1 << n" ]}"\ncodex exec hi',
        'echo "${x:-"a<<b"}"; echo "$[ "1" ]"\ncodex exec hi',
        # Single quotes and `$'...'` are special in a pattern or default inside a string.
        "echo \"${x#'}\"<<n #'}\"\ncodex exec hi",
        "echo \"${x:-$'a}\"<<n #'}\"\ncodex exec hi",
        # A line continuation can split `$` from its opener.
        "echo $\\\n{x:-a<<b}\ncodex exec hi",
        "echo $\\\n[ 1 << n ]\ncodex exec hi",
        # An array subscript is arithmetic.
        "a[1<<2]=5\ncodex exec hi",
        "a[$((1 << 2))]+=5\ncodex exec hi",
        # An expansion in command position runs what it expands to.
        "echo 11; ${x:-\ncodex exec z  #}",
        "echo 11; ${x:-codex exec z}",
        "${x:-codex} exec z",
        # An unset variable or empty substitution in command position leaves the next word the command.
        "${x:+ } codex exec hi",
        "${x:+ )   } codex exec hi <<EOF codex exec hi \n",
        "$(true) codex exec hi",
        # ``<<<`` is a here-string, not a heredoc.
        "cat <<<foo\ncodex exec hi",
        # Substitutions nest to any depth.
        "echo $(echo $(echo $(echo $(echo $(echo $(codex exec hi))))))",
    ],
)
def test_pre_tool_expansions_containing_shift_do_not_hide_later_commands(tmp_path: Path, command: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _register(repo, "leaf-1", "--role", "leaf-worker", "--ticket", "#68")
    result = _hook(repo, "pre-tool", {"session_id": "leaf-1", "tool_name": "Bash", "tool_input": {"command": command}})
    assert "cannot delegate" in _denial_reason(result)


@pytest.mark.parametrize(
    "command",
    [
        "echo ${v:a<<b}",
        "echo $[ (1 << 2) + a[1] ]",
        "echo ${x:-a;codex exec literal}",
        'echo "${x:-"a; codex exec literal"}"',
        "echo ${x:-a}; cat <<EOF\ncodex exec 'body'\nEOF",
        "echo $[ 1 << 2 ]; cat <<-EOF\n\tcodex exec 'body'\n\tEOF",
        "cat <<'EOF' > ${out:-/dev/null}\ncodex exec 'body'\nEOF",
        'cat <<"EOF" > ${out:-"a<<b"}\ncodex exec \'body\'\nEOF',
        "x=$(cat <<EOF ${y:-)}\ncodex exec 'body'\nEOF\n)",
        "cat <<EOF\n${x:-unterminated\ncodex exec 'body'\nEOF",
        "(( y = ${n:-1} << 3 ))\ncat <<EOF\ncodex exec 'body'\nEOF",
        "x=$(( $[ 1 << 2 ] << 3 ))\ncat <<EOF\ncodex exec 'body'\nEOF",
        "echo $'codex exec hi'",
        # The quoted brace closes the expansion, so ``<<n`` is a heredoc and swallows the next line.
        "echo \"${x%'}'}\"<<n\ncodex exec hi",
        "echo $'it\\'s'; echo \"codex exec hi\"",
        "bash -c $'echo hi'",
        "bash -c 'echo $[ ; codex exec hi ; echo ]'",
        "echo ${x} codex exec hi",
        'echo "${x:-" ; codex exec hi; echo "}"',
        "echo ${x:-codex exec z} literal",
        "echo \"${x:-codex exec z}\"",
        "echo \"${x:-<(codex exec hi)}\"",
        "cat <<EOF\n${x:-<(codex exec hi)}\nEOF",
    ],
)
def test_pre_tool_expansions_keep_literal_text_and_real_heredocs_inert(tmp_path: Path, command: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _register(repo, "leaf-1", "--role", "leaf-worker", "--ticket", "#68")
    assert _hook(
        repo, "pre-tool", {"session_id": "leaf-1", "tool_name": "Bash", "tool_input": {"command": command}}
    ) == {}


# ---------------------------------------------------------------------------
# Input paths: AGREIN_HOST, workspace_roots, and spawn_agent with only a worker name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "env,expected",
    [
        ({"AGREIN_HOST": "agy"}, "agy"),
        ({"AGREIN_HOST": "codex"}, "codex"),
        ({"AGREIN_HOST": "claude", "PLUGIN_ROOT": "/opt/plugin"}, "claude"),
        ({"AGREIN_HOST": "agy", "CODEX_THREAD_ID": "env-1"}, "agy"),
        ({"AGREIN_HOST": "codex", "CLAUDECODE": "1"}, "codex"),
        ({"AGREIN_HOST": "not-a-host", "PLUGIN_ROOT": "/opt/plugin"}, "codex"),
        ({"AGREIN_HOST": "not-a-host"}, "claude"),
    ],
)
def test_agrein_host_env_selects_the_hook_host(tmp_path: Path, env: dict[str, str], expected: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    code, _, err = run_cli(
        ["hook", "session-start"], cwd=repo, env=env, stdin_text=json.dumps({"session_id": "env-1", "cwd": str(repo)})
    )
    assert code == 0, err
    assert [(s["host"], s["session_id"]) for s in status_json(repo)["active_sessions"]] == [(expected, "env-1")]


def test_explicit_host_flag_takes_precedence_over_agrein_host_env(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "env-1"}, host="codex", env={"AGREIN_HOST": "agy"})
    assert [s["host"] for s in status_json(repo)["active_sessions"]] == ["codex"]


def test_hook_workspace_discovery_uses_workspace_roots(tmp_path: Path) -> None:
    plugin_dir = init_git_repo(tmp_path / "plugin-root")
    project = init_git_repo(tmp_path / "target-project")
    code, _, err = run_cli(
        ["hook", "session-start"],
        cwd=plugin_dir,
        stdin_text=json.dumps(
            {"session_id": "roots-1", "workspace_roots": [str(tmp_path / "nonexistent"), str(project)]}
        ),
    )
    assert code == 0, err
    assert [(s["host"], s["session_id"]) for s in status_json(project)["active_sessions"]] == [("codex", "roots-1")]
    assert not (plugin_dir / ".git" / "agrein").exists()


def test_spawn_agent_post_tool_with_only_a_worker_name_names_the_existing_child(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "root"}, host="codex")
    _register(
        repo, "cx-61", "--role", "leaf-worker", "--ticket", "#61", "--parent-session-id", "root", host="codex"
    )
    before = _show_session(repo, "codex", "cx-61")
    assert before["worker_name"] is None

    def spawned(task_name: str) -> None:
        _hook(
            repo,
            "post-tool",
            {
                "session_id": "root",
                "tool_name": "spawn_agent",
                "tool_input": {"message": "Fix #61"},
                "tool_response": {"agent_id": "cx-61", "task_name": task_name},
            },
            host="codex",
        )

    # task_name equal to the child ID is not a worker name.
    spawned("cx-61")
    assert _show_session(repo, "codex", "cx-61")["worker_name"] is None

    spawned("worker-61")
    after = _show_session(repo, "codex", "cx-61")
    assert after["worker_name"] == "worker-61"
    for field in ("role", "status", "ticket", "epic", "route_id", "parent_session_id", "created_at"):
        assert after[field] == before[field], field

    # An existing worker name is kept, and a released child is not revived.
    spawned("worker-other")
    assert _show_session(repo, "codex", "cx-61")["worker_name"] == "worker-61"
    _register(repo, "cx-62", "--role", "leaf-worker", "--ticket", "#62", "--parent-session-id", "root", host="codex")
    assert run_cli(["session", "release", "--host", "codex", "--session-id", "cx-62"], cwd=repo)[0] == 0
    _hook(
        repo,
        "post-tool",
        {
            "session_id": "root",
            "tool_name": "spawn_agent",
            "tool_input": {"message": "Fix #62"},
            "tool_response": {"agent_id": "cx-62", "task_name": "worker-62"},
        },
        host="codex",
    )
    released = _show_session(repo, "codex", "cx-62")
    assert (released["status"], released["worker_name"]) == ("released", None)


# ---------------------------------------------------------------------------
# SessionStart does not revive a coordinator row against its baton
# ---------------------------------------------------------------------------


def _baton_store(repo: Path) -> TopologyStore:
    return TopologyStore(load_config(start_dir=repo, env={}).roots)


def _start_baton_on(repo: Path, session_id: str) -> TopologyStore:
    """Seed the baton the way ``agrein coord`` does: claim it first, name the session on attach."""
    store = _baton_store(repo)
    baton, _ = store.start_baton(host="claude", session_id=None, status="pending_launch")
    store.activate_baton(expected_generation=int(baton["generation"]), session_id=session_id)
    _hook(repo, "session-start", {"session_id": session_id})
    return store


def test_session_start_after_handoff_keeps_the_outgoing_coordinator_released(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[coord]\nquota_cmd = []\n", encoding="utf-8")
    _start_baton_on(repo, "coord-a")
    code, _, err = run_cli(
        ["handoff", "--to", "codex", "--json"],
        cwd=repo,
        env={"AGREIN_HOST": "claude", "AGREIN_SESSION_ID": "coord-a"},
    )
    assert code == 0, err
    row = _show_session(repo, "claude", "coord-a")
    assert row["status"] == "released"
    baton = status_json(repo)["coordinator_batons"]
    assert (baton[0]["host"], baton[0]["previous_session_id"]) == ("codex", "coord-a")

    out = _hook(repo, "session-start", {"session_id": "coord-a", "source": "resume"})
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"

    assert _show_session(repo, "claude", "coord-a") == row
    st = status_json(repo)
    assert st["active_sessions"] == []
    assert st["coordinator_batons"] == baton


@pytest.mark.parametrize("change", ["two-handoffs-later", "baton-released", "force-new", "same-host-successor"])
def test_session_start_keeps_a_superseded_coordinator_released(tmp_path: Path, change: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    store = _start_baton_on(repo, "coord-a")
    if change == "two-handoffs-later":
        store.handoff_baton(to_host="codex", to_session_id="coord-b")
        store.handoff_baton(to_host="agy", to_session_id="coord-c")
        # The baton row no longer mentions coord-a; only the handoff log does.
        assert store.get_baton()["previous_session_id"] == "coord-b"
    elif change == "baton-released":
        store.release_baton()
    elif change == "force-new":
        store.start_baton(host="codex", force_new=True)
    else:
        store.handoff_baton(to_host="claude", to_session_id="coord-b")
    row = _show_session(repo, "claude", "coord-a")
    assert row["status"] == "released"
    batons = store.list_batons()

    _hook(repo, "session-start", {"session_id": "coord-a", "source": "resume"})

    assert _show_session(repo, "claude", "coord-a") == row
    assert store.list_batons() == batons


@pytest.mark.parametrize("status", ["pending_launch", "active"])
def test_session_start_reactivates_a_coordinator_that_was_handed_the_baton_back(
    tmp_path: Path, status: str
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    store = _start_baton_on(repo, "coord-a")
    store.handoff_baton(to_host="codex", to_session_id="coord-b")
    back, _, _ = store.handoff_baton(to_host="claude", to_session_id="coord-a")
    if status == "active":
        store.activate_baton(expected_generation=int(back["generation"]))
    assert _show_session(repo, "claude", "coord-a")["status"] == "released"

    _hook(repo, "session-start", {"session_id": "coord-a", "source": "resume"})

    assert _show_session(repo, "claude", "coord-a")["status"] == "active"


@pytest.mark.parametrize("baton", ["none", "still-holds", "unrelated-workstream", "same-id-on-another-host"])
def test_session_start_resumes_a_coordinator_with_no_conflicting_baton(tmp_path: Path, baton: str) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _hook(repo, "session-start", {"session_id": "coord-a"})
    store = _baton_store(repo)
    if baton == "still-holds":
        store.start_baton(host="claude", session_id="coord-a", status="active")
    elif baton == "unrelated-workstream":
        store.start_baton(workstream="ops", host="claude", session_id="someone-else", status="active")
    elif baton == "same-id-on-another-host":
        store.start_baton(host="codex", session_id="coord-a", status="active")
        store.handoff_baton(to_host="agy")
    _hook(repo, "session-end", {"session_id": "coord-a"})
    assert _show_session(repo, "claude", "coord-a")["status"] == "released"

    _hook(repo, "session-start", {"session_id": "coord-a", "source": "resume"})

    assert _show_session(repo, "claude", "coord-a")["status"] == "active"


# ---------------------------------------------------------------------------
# A coordinator stays released after later holders have used the workstream
# ---------------------------------------------------------------------------


def _coord_env(session_id: str) -> dict[str, str]:
    return {"AGREIN_HOST": "claude", "AGREIN_SESSION_ID": session_id}


def _coord_handoff(repo: Path, session_id: str, *args: str) -> None:
    code, _, err = run_cli(["handoff", *args, "--json"], cwd=repo, env=_coord_env(session_id))
    assert code == 0, err


def _active_session_ids(repo: Path) -> set[str]:
    return {str(s["session_id"]) for s in status_json(repo)["active_sessions"]}


def test_session_start_keeps_a_released_coordinator_released_after_the_workstream_is_handed_on(
    tmp_path: Path,
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[coord]\nquota_cmd = []\n", encoding="utf-8")
    _start_baton_on(repo, "coord-a")
    _coord_handoff(repo, "coord-a", "--release")
    assert _show_session(repo, "claude", "coord-a")["status"] == "released"

    # Another coordinator reuses the workstream and hands it to a different host.
    store = _start_baton_on(repo, "coord-b")
    _coord_handoff(repo, "coord-b", "--to", "codex")
    assert store.get_baton()["host"] == "codex"
    assert _active_session_ids(repo) == set()
    row = _show_session(repo, "claude", "coord-a")

    _hook(repo, "session-start", {"session_id": "coord-a", "source": "resume"})

    assert _show_session(repo, "claude", "coord-a") == row
    assert _active_session_ids(repo) == set()


def test_session_start_keeps_a_released_coordinator_released_while_the_next_one_holds_the_baton(
    tmp_path: Path,
) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[coord]\nquota_cmd = []\n", encoding="utf-8")
    _start_baton_on(repo, "coord-a")
    _coord_handoff(repo, "coord-a", "--release")
    _start_baton_on(repo, "coord-b")
    _coord_handoff(repo, "coord-b", "--release")
    _start_baton_on(repo, "coord-c")
    assert _active_session_ids(repo) == {"coord-c"}

    for resumed in ("coord-a", "coord-b"):
        _hook(repo, "session-start", {"session_id": resumed, "source": "resume"})

    assert _active_session_ids(repo) == {"coord-c"}
    assert _show_session(repo, "claude", "coord-a")["status"] == "released"
    assert _show_session(repo, "claude", "coord-b")["status"] == "released"


def test_session_start_reactivates_a_released_coordinator_that_took_the_baton_back(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    (repo / "agrein.toml").write_text("[coord]\nquota_cmd = []\n", encoding="utf-8")
    _start_baton_on(repo, "coord-a")
    _coord_handoff(repo, "coord-a", "--release")
    store = _baton_store(repo)
    baton, _ = store.start_baton(host="claude", session_id=None, status="pending_launch")
    store.activate_baton(expected_generation=int(baton["generation"]), session_id="coord-a")

    _hook(repo, "session-start", {"session_id": "coord-a", "source": "resume"})

    assert _show_session(repo, "claude", "coord-a")["status"] == "active"


# ---------------------------------------------------------------------------
# An ownerless admission with no route binds to nothing; the owner retires it
# ---------------------------------------------------------------------------


def test_a_routeless_ownerless_admission_is_retired_by_dispatch_release(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _admit_ownerless(repo, "claude", None)
    _hook(repo, "session-start", {"session_id": "root"})
    _hook(
        repo,
        "post-tool",
        {"session_id": "root", "tool_name": "Agent", "tool_input": {"prompt": "Implement #61"}},
    )
    disp, = status_json(repo)["admitted_dispatches"]
    assert (disp["status"], disp["owner_session_id"], disp["route_id"]) == ("admitted", None, None)
    code, err = _replan(repo, "#61")
    assert code != 0 and "#61" in err

    code, out, err = run_cli(
        ["dispatch", "release", "--dispatch-id", str(disp["dispatch_id"]), "--json"], cwd=repo
    )
    assert code == 0, err
    assert json.loads(out)["released_dispatch_ids"] == [disp["dispatch_id"]]
    assert status_json(repo)["admitted_dispatches"] == []
    code, err = _replan(repo, "#61")
    assert code == 0, err


# ---------------------------------------------------------------------------
# Scanning a command takes time linear in its size, however its expansions nest
# ---------------------------------------------------------------------------


def _nested_failed_expansions(depth: int) -> str:
    """A command whose every nested expansion fails to close, after a real ``codex exec``."""
    inner = "true " + "x" * 400
    for _ in range(depth):
        inner = "${a ${a $(" + inner + ")"
    return "codex exec hi\necho " + inner


_TIMED_SCAN = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
from agrein.hooks import parse_shell_actions
command = sys.stdin.read()
start = time.perf_counter()
actions = parse_shell_actions(command)
print(json.dumps({"elapsed": time.perf_counter() - start, "agents": [a.agent for a in actions]}))
"""


def _timed_scan(command: str) -> dict[str, object]:
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _TIMED_SCAN, str(ROOT / "src")],
            input=command,
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"scanning a {len(command)}-byte command did not finish within 8s")
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_scanning_nested_failed_expansions_is_linear_and_still_finds_the_command() -> None:
    command = _nested_failed_expansions(10)
    assert len(command) == 534
    result = _timed_scan(command)
    assert result["agents"] == ["codex"]
    assert result["elapsed"] < 1.0


_RUN_HOOK = """
import sys
sys.path.insert(0, sys.argv[1])
from agrein.cli import main
sys.exit(main(["hook", sys.argv[2], "--host", "claude"]))
"""


def test_pre_tool_denies_nested_failed_expansions_within_the_hook_timeout(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    _register(repo, "leaf-1", "--role", "leaf-worker", "--ticket", "#68")
    manifest = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    timeouts = {
        h["timeout"]
        for groups in manifest["hooks"].values()
        for group in groups
        for h in group["hooks"]
        if "timeout" in h
    }
    assert timeouts and max(timeouts) <= 10
    payload = {
        "cwd": str(repo),
        "session_id": "leaf-1",
        "tool_name": "Bash",
        "tool_input": {"command": _nested_failed_expansions(10)},
    }
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _RUN_HOOK, str(ROOT / "src"), "pre-tool"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            cwd=repo,
            env={k: v for k, v in os.environ.items() if not k.startswith(("AGREIN_", "AGROUTE_"))},
            timeout=max(timeouts),
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"the pre-tool hook did not answer within {max(timeouts)}s")
    assert time.perf_counter() - started < max(timeouts)
    assert proc.returncode == 0, proc.stderr
    assert "cannot delegate" in _denial_reason(json.loads(proc.stdout))


@pytest.mark.parametrize(
    "unit",
    [
        "$(",
        "${",
        "$[",
        "$((",
        "${a ${a $(",
        "$(${a ",
        "$(<<a ",
        "${a: # '\n",
        "$'",
        "`",
        "\"${x:-$[ \"",
        "$(( (",
        "((",
        "<(",
    ],
)
def test_scanning_unterminated_openers_is_fast_and_still_finds_the_command(unit: str) -> None:
    command = "codex exec hi\necho " + unit * (20000 // len(unit))
    result = _timed_scan(command)
    assert result["agents"][:1] == ["codex"]
    assert result["elapsed"] < 2.0


def test_scanning_deeply_nested_substitutions_finds_the_command_without_recursing() -> None:
    depth = 3000
    result = _timed_scan("$(" * depth + "codex exec hi" + ")" * depth)
    assert result["agents"] == ["codex"]
    assert result["elapsed"] < 2.0


def test_a_command_too_convoluted_to_scan_is_denied_not_waved_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agrein import shellscan

    monkeypatch.setattr(shellscan, "_FUEL_PER_BYTE", 0)
    monkeypatch.setattr(shellscan, "_FUEL_BASE", 3)
    repo = init_git_repo(tmp_path / "repo")
    _register(repo, "leaf-1", "--role", "leaf-worker", "--ticket", "#68")
    command = "echo $(a) $(b) $(c) $(d) $(e) $(f)"
    result = _hook(repo, "pre-tool", {"session_id": "leaf-1", "tool_name": "Bash", "tool_input": {"command": command}})
    assert "cannot delegate" in _denial_reason(result)
