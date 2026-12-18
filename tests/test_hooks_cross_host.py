"""Behavioral tests for cross-host ``agrein hook`` session lifecycle handlers."""

import io
import json
import os
from pathlib import Path
import shlex

import pytest

from agrein.cli import main as cli_main
from agrein.hooks import HOOK_EVENTS, infer_host, run_hook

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

def status_json(repo: Path) -> dict[str, object]:
    code, out, err = run_cli(["status", "--json"], cwd=repo)
    assert code == 0, err
    return json.loads(out)


# ---------------------------------------------------------------------------
# 1. Fail-open behavior, root discovery, and non-project isolation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw_stdin", ["", "   ", "not-json{", "[]", '"scalar"'])
@pytest.mark.parametrize("event", HOOK_EVENTS)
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
    (plain / "agrein.toml").write_text("[coord]\nlow_headroom_pct = 5\n", encoding="utf-8")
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

    # Antigravity inferred from conversationId, emitting strict protojson for a registered role.
    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "agy-ec-58", "--role", "epic-coordinator"],
        cwd=repo,
    )[0] == 0
    code, out, err = run_cli(
        ["hook", "session-start"],
        cwd=repo,
        stdin_text=json.dumps({"conversationId": "agy-ec-58", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out) == {
        "injectSteps": [{"systemMessage": {"systemMessage": "agrein topology: role=epic-coordinator"}}]
    }

    # Finished leaf-worker and reviewer sessions keep their role and status across session-start resumes.
    for role, sid in (("leaf-worker", "c-leaf-60"), ("reviewer", "c-rev-60")):
        assert run_cli(
            ["session", "register", "--host", "claude", "--session-id", sid, "--role", role], cwd=repo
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
        assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == f"agrein topology: role={role}"
        show_code, show_out, _ = run_cli(["session", "show", "--host", "claude", "--session-id", sid, "--json"], cwd=repo)
        assert show_code == 0
        show_data = json.loads(show_out)
        assert show_data["role"] == role
        assert show_data["status"] == "completed"

    # A released coordinator that resumes becomes active again with the same role.
    for role, sid in (("workstream-coordinator", "c-coord-2"), ("epic-coordinator", "c-epic-2")):
        assert run_cli(["session", "register", "--host", "claude", "--session-id", sid, "--role", role], cwd=repo)[0] == 0
        assert run_cli(["session", "release", "--host", "claude", "--session-id", sid], cwd=repo)[0] == 0
        code, out, err = run_cli(
            ["hook", "session-start", "--host", "claude"],
            cwd=repo,
            stdin_text=json.dumps({"session_id": sid, "cwd": str(repo)}),
        )
        assert code == 0, err
        assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == f"agrein topology: role={role}"
        assert json.loads(run_cli(["session", "show", "--host", "claude", "--session-id", sid, "--json"], cwd=repo)[1])["status"] == "active"


def test_session_start_takes_its_role_only_from_agrein_role(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")

    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "env-reviewer", "cwd": str(repo)}),
        env={"AGREIN_ROLE": "reviewer"},
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=reviewer"

    # Ownership, parent, and route variables of the removed enforcement layer are ignored.
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "env-ignored", "cwd": str(repo)}),
        env={
            "AGREIN_ROLE": "leaf-worker",
            "AGREIN_EPIC": "#58",
            "AGREIN_TICKET": "#60",
            "AGREIN_ROUTE_ID": "route-111111111111",
            "AGREIN_PARENT_SESSION_ID": "parent",
            "AGREIN_HANDOFF": "1",
        },
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=leaf-worker"
    assert json.loads(run_cli(["session", "show", "--host", "claude", "--session-id", "env-ignored", "--json"], cwd=repo)[1]).keys() == {
        "host", "session_id", "role", "status", "created_at", "updated_at",
    }

    # A route variable without a role no longer links the session to a dispatch.
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "env-route-only", "cwd": str(repo)}),
        env={"AGREIN_ROUTE_ID": "route-111111111111"},
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=workstream-coordinator"

    # An invalid role fails open and registers nothing.
    code, out, err = run_cli(
        ["hook", "session-start", "--host", "claude"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "env-bad-role", "cwd": str(repo)}),
        env={"AGREIN_ROLE": "supervisor"},
    )
    assert code == 0, err
    assert json.loads(out) == {}
    assert sorted(s["session_id"] for s in status_json(repo)["active_sessions"]) == [
        "env-ignored", "env-reviewer", "env-route-only",
    ]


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

def _pre_invocation(repo: Path, art_dir: Path, **fields: object) -> dict[str, object]:
    payload = {
        "conversationId": "agy-worker-1",
        "invocationNum": 0,
        "artifactDirectoryPath": str(art_dir),
        "cwd": str(repo),
        **fields,
    }
    code, out, err = run_cli(["hook", "pre-invocation"], cwd=repo, stdin_text=json.dumps(payload))
    assert code == 0, err
    return json.loads(out)


def test_pre_invocation_debouncing_state_change_and_compaction(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    art_dir = tmp_path / "agy-state" / "brain" / "agy-worker-1"
    art_dir.mkdir(parents=True)

    # Unregistered session returns {} without creating state file.
    assert _pre_invocation(repo, art_dir, initialNumSteps=1) == {}
    assert not (art_dir / "scratch" / ".agrein_hook_state.json").exists()

    # Register leaf-worker and verify first turn invocationNum == 0 injects strict protojson.
    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "agy-worker-1", "--role", "leaf-worker"],
        cwd=repo,
    )[0] == 0
    res1 = _pre_invocation(repo, art_dir, initialNumSteps=2)
    assert set(res1) == {"injectSteps", "terminationBehavior"}
    assert res1["terminationBehavior"] == ""
    assert res1["injectSteps"][0]["systemMessage"]["systemMessage"] == "agrein topology: role=leaf-worker"

    # Intermediate tool round (invocationNum > 0) is debounced.
    assert _pre_invocation(repo, art_dir, invocationNum=1, initialNumSteps=2) == {}

    # Subsequent turn with unchanged state and increasing initialNumSteps is debounced.
    assert _pre_invocation(repo, art_dir, initialNumSteps=14) == {}

    # Compaction drops initialNumSteps from 14 -> 2: must re-inject!
    res_compact = _pre_invocation(repo, art_dir, initialNumSteps=2)
    assert res_compact["injectSteps"][0]["systemMessage"]["systemMessage"] == "agrein topology: role=leaf-worker"

    # A role change in the store re-injects even without compaction.
    assert run_cli(
        ["session", "register", "--host", "agy", "--session-id", "agy-worker-1", "--role", "reviewer"],
        cwd=repo,
    )[0] == 0
    res_role = _pre_invocation(repo, art_dir, initialNumSteps=6)
    assert res_role["injectSteps"][0]["systemMessage"]["systemMessage"] == "agrein topology: role=reviewer"

    # The unchanged state is debounced again.
    assert _pre_invocation(repo, art_dir, initialNumSteps=8) == {}


def test_pre_invocation_ignores_non_agy_and_refuses_symlinked_artifact_dir(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    for host, sid in (("agy", "agy-sym"), ("claude", "claude-1")):
        assert run_cli(
            ["session", "register", "--host", host, "--session-id", sid, "--role", "leaf-worker"], cwd=repo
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
        ["session", "register", "--host", "agy", "--session-id", "agy-rel-1", "--role", "leaf-worker"],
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


# ---------------------------------------------------------------------------
# 4. Plugin manifests run exactly the lifecycle hooks, and no tool-call hook
# ---------------------------------------------------------------------------


def _manifest_commands(manifest: dict[str, object]) -> dict[str, list[str]]:
    """Map each registered event to the argv of its ``agrein hook`` command."""
    commands: dict[str, list[str]] = {}
    for event, entries in manifest.items():
        assert isinstance(entries, list)
        for entry in entries:
            for hook in entry.get("hooks", [entry]):
                tokens = shlex.split(hook["command"])
                assert tokens[:2] == ["agrein", "hook"]
                commands[event] = tokens[1:]
    return commands


def test_shared_hooks_manifest_executes_for_claude_and_codex(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    manifest = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    commands = _manifest_commands(manifest["hooks"])
    assert set(commands) == {"SessionStart", "Stop", "SessionEnd"}

    # Host inference covers Codex threadId and Claude defaults.
    assert infer_host(None, {"thread_id": "cx-1"}) == "codex"
    assert infer_host(None, {"threadId": "cx-2"}) == "codex"
    assert infer_host(None, {"session_id": "cl-1", "tool_name": "Bash"}) == "claude"
    assert infer_host(None, {"conversationId": "agy-1"}) == "agy"

    # --- Codex through the exact hooks/hooks.json commands ---
    code, out, err = run_cli(
        commands["SessionStart"],
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-top", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=workstream-coordinator"
    show = run_cli(["session", "show", "--host", "codex", "--session-id", "codex-top", "--json"], cwd=repo)
    assert json.loads(show[1])["role"] == "workstream-coordinator"

    # A worker whose launcher exported AGREIN_ROLE keeps that role; it is not promoted.
    code, out, err = run_cli(
        commands["SessionStart"],
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-child-60", "cwd": str(repo)}),
        env={"AGREIN_ROLE": "leaf-worker"},
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=leaf-worker"
    assert all(s["host"] == "codex" for s in status_json(repo)["active_sessions"])

    # SessionEnd of the worker releases only that session and retains its role; Stop is a no-op.
    code, out, err = run_cli(
        commands["SessionEnd"],
        cwd=repo,
        stdin_text=json.dumps({"thread_id": "codex-child-60", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out) == {}
    child = json.loads(
        run_cli(["session", "show", "--host", "codex", "--session-id", "codex-child-60", "--json"], cwd=repo)[1]
    )
    assert (child["status"], child["role"]) == ("released", "leaf-worker")
    assert [s["session_id"] for s in status_json(repo)["active_sessions"]] == ["codex-top"]
    assert json.loads(run_cli(
        commands["Stop"], cwd=repo, stdin_text=json.dumps({"thread_id": "codex-top", "cwd": str(repo)})
    )[1]) == {}
    assert run_cli(
        commands["SessionEnd"], cwd=repo, stdin_text=json.dumps({"thread_id": "codex-top", "cwd": str(repo)})
    )[0] == 0
    assert status_json(repo)["active_sessions"] == []

    # --- Claude Code through the same commands ---
    code, out, err = run_cli(
        commands["SessionStart"],
        cwd=repo,
        stdin_text=json.dumps({"session_id": "claude-top", "cwd": str(repo)}),
    )
    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] == "agrein topology: role=workstream-coordinator"
    assert [(s["host"], s["session_id"]) for s in status_json(repo)["active_sessions"]] == [("claude", "claude-top")]
    assert run_cli(
        commands["SessionEnd"], cwd=repo, stdin_text=json.dumps({"session_id": "claude-top", "cwd": str(repo)})
    )[0] == 0
    assert status_json(repo)["active_sessions"] == []

    # Ending a session that was never registered, or ending twice, changes nothing.
    for sid in ("claude-never", "claude-top"):
        assert run_cli(
            commands["SessionEnd"], cwd=repo, stdin_text=json.dumps({"session_id": sid, "cwd": str(repo)})
        )[0] == 0
    assert {s["session_id"] for s in status_json(repo)["historical_sessions"]} == {"codex-top", "codex-child-60", "claude-top"}


@pytest.mark.parametrize("event", ["pre-tool", "post-tool"])
@pytest.mark.parametrize("host_args", [[], ["--host", "agy"], ["--host", "claude"], ["--host", "codex"]])
def test_stale_tool_call_hooks_fail_open_without_touching_state(
    tmp_path: Path, event: str, host_args: list[str]
) -> None:
    """A plugin manifest installed before the removal still calls these on every tool call."""
    repo = init_git_repo(tmp_path / "repo")
    payloads = [
        json.dumps({"session_id": "stale-1", "cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": "agr plan"}}),
        json.dumps({"conversationId": "stale-agy", "cwd": str(repo), "toolCall": {"name": "swarm"}}),
        "",
        "not-json{",
    ]
    for payload in payloads:
        code, out, err = run_cli(["hook", event, *host_args], cwd=repo, stdin_text=payload)
        assert code == 0, err
        assert err == ""
        assert json.loads(out) == {}
    assert not (repo / ".git" / "agrein").exists()

    # It reads neither configuration nor state, so a stale config cannot turn it into an error.
    (repo / "agrein.toml").write_text("[policy]\nrequire_routed_spawns = true\n", encoding="utf-8")
    code, out, err = run_cli(["hook", event, *host_args], cwd=repo, stdin_text=payloads[0])
    assert code == 0, err
    assert err == ""
    assert json.loads(out) == {}
    assert not (repo / ".git" / "agrein").exists()


def test_manifests_register_no_tool_call_hooks(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    antigravity = json.loads((ROOT / "hooks.json").read_text(encoding="utf-8"))["agrein-topology"]
    shared = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    assert set(antigravity) == {"SessionStart", "PreInvocation", "Stop"}
    assert set(shared) == {"SessionStart", "Stop", "SessionEnd"}

    # No event of either manifest is a tool-call event, and none carries a tool matcher.
    for events in (antigravity, shared):
        assert not [event for event in events if "Tool" in event]
        assert not [entry for entries in events.values() for entry in entries if "matcher" in entry]

    # Every registered command is a live `agrein hook` event that exits 0 and fails open.
    for events in (antigravity, shared):
        for argv in _manifest_commands(events).values():
            assert argv[1] in HOOK_EVENTS, argv
            code, out, err = run_cli(argv, cwd=repo, stdin_text="")
            assert code == 0, (argv, err)
            assert json.loads(out) == {}
