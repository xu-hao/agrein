"""Opt-in single-baton coordinator launcher, attach loop, and cross-host handoff."""

from collections.abc import Mapping
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from typing import TextIO
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .config import Config
from .quota import evaluate_handoff, fetch_usage_snapshot, select_initial_host
from .store import TopologyStore
from .validation import (
    DEFAULT_WORKSTREAM,
    AgReinError,
    has_control_chars,
    normalize_claude_launch_mode,
    normalize_generation,
    normalize_host,
    normalize_host_session_id,
    normalize_identifier,
    normalize_prompt,
    normalize_reason,
    normalize_role,
    normalize_workstream,
)

_HOST_SESSION_ENV_VARS: tuple[tuple[str, str], ...] = (
    ("CODEX_THREAD_ID", "codex"),
    ("CLAUDE_SESSION_ID", "claude"),
    ("AGY_CONVERSATION_ID", "agy"),
    ("ANTIGRAVITY_CONVERSATION_ID", "agy"),
)
_SESSION_ENV_KEYS_TO_STRIP: tuple[str, ...] = (
    "AGREIN_SESSION_ID",
    "CODEX_THREAD_ID",
    "CLAUDE_SESSION_ID",
    "AGY_CONVERSATION_ID",
    "ANTIGRAVITY_CONVERSATION_ID",
)
_ATTACH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{3,63}$")
_CLAUDE_ATTACH_CMD_RE = re.compile(
    r"\bclaude\s+attach\s+([A-Za-z0-9][A-Za-z0-9_-]{3,63})",
    re.IGNORECASE,
)
_LABELED_ID_RE = re.compile(
    r"\b(?:attach[_ ]?id|session[_ ]?id|background\s+session|id)\s*(?:[:=]|\s)\s*([A-Za-z0-9][A-Za-z0-9_-]{3,63})",
    re.IGNORECASE,
)


def detect_caller_identity(
    env: Mapping[str, str],
    *,
    workstream: str,
) -> tuple[str | None, str | None, int | None]:
    """Detect caller host, session ID, and managed baton generation from *env*."""
    raw_host = env.get("AGREIN_HOST")
    caller_host: str | None = (
        normalize_host(raw_host, field="AGREIN_HOST") if raw_host and raw_host.strip() else None
    )
    raw_sid = env.get("AGREIN_SESSION_ID")
    caller_sid: str | None = (
        normalize_identifier(raw_sid, field="AGREIN_SESSION_ID")
        if raw_sid and raw_sid.strip()
        else None
    )

    for var, inferred_host in _HOST_SESSION_ENV_VARS:
        val = env.get(var)
        if not val or not val.strip():
            continue
        if caller_host is None:
            caller_host = inferred_host
            if caller_sid is None:
                caller_sid = normalize_identifier(val, field=var)
            break
        if caller_host == inferred_host and caller_sid is None:
            caller_sid = normalize_identifier(val, field=var)
            break

    managed_gen: int | None = None
    if (
        env.get("AGREIN_COORD_MANAGED") == "1"
        and env.get("AGREIN_BATON_WORKSTREAM") == workstream
        and env.get("AGREIN_BATON_GENERATION")
    ):
        raw_gen = env["AGREIN_BATON_GENERATION"].strip()
        try:
            parsed_gen = int(raw_gen)
        except ValueError as exc:
            raise AgReinError(
                f"AGREIN_BATON_GENERATION: invalid integer {raw_gen!r}"
            ) from exc
        managed_gen = normalize_generation(parsed_gen, field="AGREIN_BATON_GENERATION")

    return caller_host, caller_sid, managed_gen


def build_baton_env_vars(
    baton: Mapping[str, object],
    *,
    state_root: Path,
) -> dict[str, str]:
    """Return the canonical ``AGREIN_*`` environment variables exported to coordinator TUIs."""
    exported = {
        "AGREIN_COORD_MANAGED": "1",
        "AGREIN_BATON_WORKSTREAM": str(baton["workstream"]),
        "AGREIN_BATON_GENERATION": str(baton["generation"]),
        "AGREIN_ROLE": "workstream-coordinator",
        "AGREIN_STATE_DIR": str(state_root),
        "AGREIN_HOST": str(baton["host"]),
    }
    if baton.get("session_id"):
        exported["AGREIN_SESSION_ID"] = str(baton["session_id"])
    return exported


def build_child_env(
    baton: Mapping[str, object],
    *,
    state_root: Path,
    base_env: Mapping[str, str],
) -> dict[str, str]:
    """Build a sanitized child environment for spawning a coordinator host process."""
    child = {k: v for k, v in base_env.items() if k not in _SESSION_ENV_KEYS_TO_STRIP}
    child.update(build_baton_env_vars(baton, state_root=state_root))
    return child


def detect_caller_role(env: Mapping[str, str]) -> str | None:
    """Return normalized ``AGREIN_ROLE`` from *env*, or ``None`` if unset."""
    raw_role = env.get("AGREIN_ROLE")
    if raw_role and raw_role.strip():
        return normalize_role(raw_role, field="AGREIN_ROLE")
    return None


def _append_positional_prompt(argv: list[str], prompt: str | None) -> list[str]:
    """Append a positional prompt safely, inserting ``--`` if *prompt* starts with ``-``."""
    if not prompt:
        return argv
    if prompt.startswith("-"):
        return [*argv, "--", prompt]
    return [*argv, prompt]


def build_claude_bg_argv(
    *,
    prompt: str | None = None,
    resume_session_id: str | None = None,
) -> list[str]:
    """Build the ``claude --bg`` argv for starting or resuming a detached Claude session."""
    argv = ["claude", "--bg"]
    if resume_session_id:
        argv.extend(["--resume", resume_session_id])
    return _append_positional_prompt(argv, prompt)


def build_codex_queue_argv(*, thread_id: str, prompt: str) -> list[str]:
    """Build the ``codex queue`` argv for waking an existing Codex coordinator thread."""
    if prompt.startswith("-"):
        return ["codex", "queue", "--thread", thread_id, f"--message={prompt}", "--resume"]
    return ["codex", "queue", "--thread", thread_id, "--message", prompt, "--resume"]


def _build_agy_argv(*, session_id: str | None, prompt: str | None) -> list[str]:
    """Build the ``agy`` interactive launch/attach argv using ``-i=<prompt>`` quoting."""
    argv = ["agy"]
    if session_id:
        argv.extend(["-r", session_id])
    if prompt:
        argv.append(f"-i={prompt}")
    return argv


def build_attach_plan(
    baton: Mapping[str, object],
    *,
    state_root: Path,
) -> dict[str, object]:
    """Build the non-destructive command plan to launch/attach *baton*."""
    host = str(baton["host"])
    launch_mode = str(baton["launch_mode"])
    session_id = baton["session_id"]
    attach_id = baton["attach_id"]
    prompt = str(baton["pending_prompt"]) if baton["pending_prompt"] is not None else None

    pre_launch_argv: list[str] | None = None
    if host == "claude":
        if launch_mode == "claude-bg":
            if attach_id:
                argv = ["claude", "attach", str(attach_id)]
            else:
                pre_launch_argv = build_claude_bg_argv(
                    prompt=prompt,
                    resume_session_id=str(session_id) if session_id is not None else None,
                )
                argv = ["claude", "attach", "<attach_id>"]
        else:
            if session_id:
                argv = ["claude", "--resume", str(session_id)]
            else:
                argv = ["claude", "--session-id", "<session_uuid>"]
            argv = _append_positional_prompt(argv, prompt)
    elif host == "codex":
        if session_id:
            argv = ["codex", "resume", str(session_id)]
        else:
            argv = ["codex"]
        argv = _append_positional_prompt(argv, prompt)
    elif host == "agy":
        argv = _build_agy_argv(
            session_id=str(session_id) if session_id else None,
            prompt=prompt,
        )
    else:
        raise AgReinError(f"attach: unsupported host {host!r}")

    return {
        "argv": argv,
        "command": shlex.join(argv),
        "pre_launch_argv": pre_launch_argv,
        "pre_launch_command": shlex.join(pre_launch_argv) if pre_launch_argv is not None else None,
        "env": build_baton_env_vars(baton, state_root=state_root),
    }


def _resolve_executable(name: str, env: Mapping[str, str], *, action: str) -> str:
    resolved = shutil.which(name, path=env.get("PATH"))
    if resolved is None:
        raise AgReinError(f"{action}: host executable {name!r} was not found on PATH")
    return resolved


def parse_claude_bg_attach_id(output: str) -> str:
    """Extract the short attach ID printed by ``claude --bg``."""
    stripped = output.strip()
    if not stripped:
        raise AgReinError("claude --bg: command produced no output; could not determine attach_id")

    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            for key in ("attach_id", "attachId", "id", "short_id", "shortId", "session_id"):
                val = parsed.get(key)
                if isinstance(val, str) and _ATTACH_ID_RE.fullmatch(val.strip()):
                    return val.strip()

    if _ATTACH_ID_RE.fullmatch(stripped):
        return stripped

    for line in stripped.splitlines():
        match = _CLAUDE_ATTACH_CMD_RE.search(line)
        if match:
            return match.group(1)

    for line in stripped.splitlines():
        match = _LABELED_ID_RE.search(line)
        if match:
            return match.group(1)

    for line in stripped.splitlines():
        tokens = [tok.strip(".,:;()[]{}'\"") for tok in line.split()]
        for tok in reversed(tokens):
            if _ATTACH_ID_RE.fullmatch(tok) and any(ch.isdigit() for ch in tok):
                return tok

    raise AgReinError(
        f"claude --bg: could not parse attach_id from output: {stripped[:200]!r}"
    )


def resolve_claude_session_id(
    attach_id: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float = 15.0,
) -> str | None:
    """Best-effort resolution of a full Claude session UUID via ``claude agents --json``."""
    exe = shutil.which("claude", path=env.get("PATH"))
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, "agents", "--json"],
            cwd=cwd,
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None

    entries: list[object]
    if isinstance(payload, list):
        entries = payload
    elif isinstance(payload, dict):
        raw_list = payload.get("agents") or payload.get("sessions") or payload.get("items")
        entries = raw_list if isinstance(raw_list, list) else []
    else:
        return None

    for item in entries:
        if not isinstance(item, dict):
            continue
        short_candidates = [
            str(item[k]).strip()
            for k in ("id", "attach_id", "attachId", "short_id", "shortId")
            if isinstance(item.get(k), str) and item[k].strip()
        ]
        full_sid: str | None = None
        for k in ("session_id", "sessionId", "uuid"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                full_sid = val.strip()
                break
        if attach_id in short_candidates or (full_sid is not None and full_sid.startswith(attach_id)):
            if full_sid is not None:
                try:
                    return normalize_host_session_id(full_sid, field="session_id")
                except AgReinError:
                    return None
    return None


def launch_claude_bg(
    *,
    prompt: str | None,
    resume_session_id: str | None,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float = 30.0,
) -> tuple[str, str | None]:
    """Start a detached Claude Code background session and resolve its attach and session IDs."""
    exe = _resolve_executable("claude", env, action="claude --bg")
    argv = [exe, *build_claude_bg_argv(prompt=prompt, resume_session_id=resume_session_id)[1:]]
    try:
        proc = subprocess.run(
            argv,
            cwd=cwd,
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AgReinError(f"claude --bg timed out after {timeout:g}s") from exc
    except OSError as exc:
        raise AgReinError(f"claude --bg failed to execute: {exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
        raise AgReinError(f"claude --bg failed (exit {proc.returncode}): {detail}")

    combined = proc.stdout if proc.stdout.strip() else proc.stderr
    attach_id = parse_claude_bg_attach_id(combined)
    resolved_sid = resolve_claude_session_id(attach_id, cwd=cwd, env=env)
    return attach_id, resolved_sid or resume_session_id


def precreate_codex_queue(
    *,
    thread_id: str,
    prompt: str,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float = 30.0,
) -> None:
    """Queue a handoff prompt onto an existing Codex thread and request daemon resume."""
    exe = _resolve_executable("codex", env, action="codex queue")
    argv = [exe, *build_codex_queue_argv(thread_id=thread_id, prompt=prompt)[1:]]
    try:
        proc = subprocess.run(
            argv,
            cwd=cwd,
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AgReinError(f"codex queue timed out after {timeout:g}s") from exc
    except OSError as exc:
        raise AgReinError(f"codex queue failed to execute: {exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
        raise AgReinError(f"codex queue failed (exit {proc.returncode}): {detail}")


def _validate_ls_address(ls_address: str) -> str:
    addr = ls_address.strip()
    if (
        not addr
        or has_control_chars(addr)
        or any(ch.isspace() or ch in "/?#@\\" for ch in addr)
        or ":" not in addr
    ):
        raise AgReinError(
            f"agy pre-create: invalid ANTIGRAVITY_LS_ADDRESS {ls_address!r} (expected host:port)"
        )
    try:
        parsed = urllib.parse.urlsplit(f"http://{addr}")
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise AgReinError(
            f"agy pre-create: invalid ANTIGRAVITY_LS_ADDRESS {ls_address!r} (expected host:port)"
        ) from exc
    if (
        parsed.username is not None
        or parsed.password is not None
        or not hostname
        or port is None
        or not (1 <= port <= 65535)
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise AgReinError(
            f"agy pre-create: invalid ANTIGRAVITY_LS_ADDRESS {ls_address!r} (expected host:port)"
        )
    return addr


def precreate_agy_conversation(
    *,
    ls_address: str,
    csrf_token: str,
    workstream: str,
    prompt: str | None,
    project_id: str | None = None,
    timeout: float = 15.0,
) -> str:
    """Create an Antigravity conversation via local ``ConversationService.CreateConversation``."""
    addr = _validate_ls_address(ls_address)
    token = csrf_token.strip()
    if not token or has_control_chars(token):
        raise AgReinError("agy pre-create: invalid ANTIGRAVITY_CSRF_TOKEN")

    body: dict[str, object] = {
        "title": f"agrein coord ({workstream})",
        "tags": ["agrein", "workstream-coordinator"],
    }
    if project_id and project_id.strip():
        body["projectId"] = project_id.strip()
    if prompt:
        body["prompt"] = [{"text": prompt}]

    url = f"http://{addr}/product.v1.ConversationService/CreateConversation"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise AgReinError(
            f"agy pre-create: CreateConversation HTTP {exc.code}: {detail or exc.reason}"
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AgReinError(f"agy pre-create: CreateConversation request failed: {exc}") from exc

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AgReinError(f"agy pre-create: invalid JSON from CreateConversation: {exc}") from exc

    conv = payload.get("conversation") if isinstance(payload, dict) else None
    conv_id = conv.get("id") if isinstance(conv, dict) else None
    if not isinstance(conv_id, str) or not conv_id.strip():
        raise AgReinError(
            "agy pre-create: CreateConversation response missing conversation.id"
        )
    return normalize_host_session_id(conv_id, field="conversation.id")


def _attach_hint(workstream: str) -> str:
    if workstream == DEFAULT_WORKSTREAM:
        return "agrein attach"
    return f"agrein attach --workstream {shlex.quote(workstream)}"


def _transition_instructions(
    *,
    workstream: str,
    from_host: str,
    baton: Mapping[str, object],
    managed: bool,
) -> str:
    hint = _attach_hint(workstream)
    target = str(baton["host"])
    gen = baton["generation"]
    if managed:
        if from_host == "claude":
            exit_hint = "Exit this Claude TUI cleanly (/exit, Ctrl+D, or Ctrl+Z on claude attach; never call claude stop on your own session)"
        else:
            exit_hint = f"Exit this {from_host} TUI cleanly (/exit or Ctrl+D)"
        return (
            f"Baton transferred to {target} (workstream={workstream}, generation={gen}). "
            f"{exit_hint} so `agrein coord` switches directly to {target} "
            f"(or re-attach later with `{hint}`)."
        )
    return (
        f"Baton transferred to {target} (workstream={workstream}, generation={gen}). "
        f"Attach in your terminal with `{hint}`."
    )


def run_attach_loop(
    *,
    store: TopologyStore,
    config: Config,
    workstream: str,
    cwd: Path,
    env: Mapping[str, str],
    loop: bool = True,
    now: str | None = None,
    status_stream: TextIO | None = None,
    max_switches: int = 100,
) -> dict[str, object]:
    """Attach the current terminal to the active baton holder, switching on handoffs."""
    norm_ws = normalize_workstream(workstream)
    attachments: list[dict[str, object]] = []
    exited_reason = "detached"

    for _ in range(max_switches + 1):
        baton = store.get_baton(norm_ws)
        if baton is None or baton["status"] == "released":
            if not attachments:
                raise AgReinError(
                    f"attach: no active or pending coordinator baton for workstream {norm_ws!r}; "
                    "start one with `agrein coord`"
                )
            exited_reason = "released"
            break

        attached_gen = int(baton["generation"])
        host = str(baton["host"])
        launch_mode = str(baton["launch_mode"])
        prompt_to_send = str(baton["pending_prompt"]) if baton["pending_prompt"] is not None else None
        child_env = build_child_env(baton, state_root=config.roots.state_root, base_env=env)

        if host not in ("claude", "codex", "agy"):
            raise AgReinError(f"attach: unsupported host {host!r}")
        # Resolve executable BEFORE mutating baton status, clearing pending_prompt, or minting a UUID.
        exe = _resolve_executable(host, child_env, action="attach")

        try:
            if host == "claude" and launch_mode == "claude-bg":
                if baton["attach_id"] is None:
                    attach_id, resolved_sid = launch_claude_bg(
                        prompt=prompt_to_send,
                        resume_session_id=(
                            str(baton["session_id"]) if baton["session_id"] is not None else None
                        ),
                        cwd=cwd,
                        env=child_env,
                    )
                    baton = store.activate_baton(
                        workstream=norm_ws,
                        expected_generation=attached_gen,
                        session_id=resolved_sid,
                        attach_id=attach_id,
                        clear_pending_prompt=True,
                        now=now,
                    )
                    child_env = build_child_env(
                        baton, state_root=config.roots.state_root, base_env=env
                    )
                elif baton["status"] == "pending_launch" or baton["pending_prompt"] is not None:
                    baton = store.activate_baton(
                        workstream=norm_ws,
                        expected_generation=attached_gen,
                        clear_pending_prompt=True,
                        now=now,
                    )
                attach_argv = ["claude", "attach", str(baton["attach_id"])]

            elif host == "claude":
                if baton["session_id"] is None:
                    new_sid = str(uuid.uuid4())
                    baton = store.activate_baton(
                        workstream=norm_ws,
                        expected_generation=attached_gen,
                        session_id=new_sid,
                        clear_pending_prompt=True,
                        now=now,
                    )
                    child_env = build_child_env(
                        baton, state_root=config.roots.state_root, base_env=env
                    )
                    attach_argv = _append_positional_prompt(
                        ["claude", "--session-id", new_sid], prompt_to_send
                    )
                else:
                    if baton["status"] == "pending_launch" or baton["pending_prompt"] is not None:
                        baton = store.activate_baton(
                            workstream=norm_ws,
                            expected_generation=attached_gen,
                            clear_pending_prompt=True,
                            now=now,
                        )
                    attach_argv = _append_positional_prompt(
                        ["claude", "--resume", str(baton["session_id"])], prompt_to_send
                    )

            elif host == "codex":
                if baton["status"] == "pending_launch" or baton["pending_prompt"] is not None:
                    baton = store.activate_baton(
                        workstream=norm_ws,
                        expected_generation=attached_gen,
                        clear_pending_prompt=True,
                        now=now,
                    )
                base_argv = (
                    ["codex", "resume", str(baton["session_id"])]
                    if baton["session_id"] is not None
                    else ["codex"]
                )
                attach_argv = _append_positional_prompt(base_argv, prompt_to_send)

            else:
                if baton["status"] == "pending_launch" or baton["pending_prompt"] is not None:
                    baton = store.activate_baton(
                        workstream=norm_ws,
                        expected_generation=attached_gen,
                        clear_pending_prompt=True,
                        now=now,
                    )
                attach_argv = _build_agy_argv(
                    session_id=(
                        str(baton["session_id"]) if baton["session_id"] is not None else None
                    ),
                    prompt=prompt_to_send,
                )
        except AgReinError as exc:
            if loop and "generation conflict" in str(exc):
                latest = store.get_baton(norm_ws)
                if (
                    latest is not None
                    and int(latest["generation"]) > attached_gen
                    and latest["status"] != "released"
                ):
                    continue
            raise

        run_argv = [exe, *attach_argv[1:]]
        try:
            proc = subprocess.run(run_argv, cwd=cwd, env=child_env, check=False)
        except OSError as exc:
            raise AgReinError(f"attach: failed to execute {attach_argv[0]!r}: {exc}") from exc

        attachments.append(
            {
                "generation": attached_gen,
                "host": host,
                "session_id": baton["session_id"],
                "attach_id": baton["attach_id"],
                "launch_mode": launch_mode,
                "argv": attach_argv,
                "returncode": proc.returncode,
            }
        )

        latest = store.get_baton(norm_ws)
        if latest is None or latest["status"] == "released":
            exited_reason = "released"
            break
        if int(latest["generation"]) > attached_gen:
            if not loop:
                exited_reason = "handoff_pending_no_loop"
                break
            if status_stream is not None:
                status_stream.write(
                    f"agrein: switching workstream {norm_ws!r} "
                    f"(gen {attached_gen} -> {latest['generation']}): "
                    f"{host} -> {latest['host']}\n"
                )
            continue

        exited_reason = "detached"
        break
    else:
        raise AgReinError(
            f"attach: exceeded maximum consecutive handoff switches ({max_switches}) "
            f"for workstream {norm_ws!r}"
        )

    final_baton = store.get_baton(norm_ws)
    attach_hint = (
        _attach_hint(norm_ws)
        if final_baton is not None and final_baton["status"] != "released"
        else None
    )
    return {
        "workstream": norm_ws,
        "attachments": attachments,
        "exited_reason": exited_reason,
        "baton": final_baton,
        "attach_hint": attach_hint,
    }


def coord_start(
    *,
    store: TopologyStore,
    config: Config,
    workstream: str = DEFAULT_WORKSTREAM,
    host: str | None = None,
    prompt: str | None = None,
    claude_launch_mode: str | None = None,
    no_attach: bool = False,
    force_new: bool = False,
    cwd: Path,
    env: Mapping[str, str],
    now: str | None = None,
    status_stream: TextIO | None = None,
) -> dict[str, object]:
    """Start or re-attach a single-baton coordinator session for *workstream*."""
    norm_ws = normalize_workstream(workstream)
    norm_host = normalize_host(host, field="--host") if host is not None else None
    norm_prompt = normalize_prompt(prompt, field="--prompt") if prompt is not None else None
    eff_claude_mode = (
        normalize_claude_launch_mode(claude_launch_mode)
        if claude_launch_mode is not None
        else config.coord.claude_launch_mode
    )

    existing = store.get_baton(norm_ws)
    quota_selection: dict[str, object] | None = None

    if existing is not None and existing["status"] != "released" and not force_new:
        if norm_host is not None and norm_host != existing["host"]:
            raise AgReinError(
                f"coord: workstream {norm_ws!r} already has an active/pending baton on "
                f"{existing['host']} (generation {existing['generation']}); "
                f"omit --host to re-attach, pass --force-new to override, or run "
                f"`agrein handoff --to {norm_host}`"
            )
        if norm_prompt is not None:
            raise AgReinError(
                f"coord: workstream {norm_ws!r} already has an active/pending baton on "
                f"{existing['host']} (generation {existing['generation']}); "
                "omit --prompt to re-attach or pass --force-new to start a new baton"
            )
        if claude_launch_mode is not None and existing["host"] == "claude":
            requested_mode = "claude-bg" if eff_claude_mode == "bg" else "interactive"
            if requested_mode != existing["launch_mode"]:
                raise AgReinError(
                    f"coord: workstream {norm_ws!r} already has an active/pending claude baton "
                    f"using launch_mode={existing['launch_mode']!r}; omit --claude-bg / "
                    "--claude-interactive to re-attach or pass --force-new to override"
                )
        baton = existing
        action = "reattach"
    else:
        if norm_host is not None:
            selected_host = norm_host
        else:
            config_dir = config.config_path.parent if config.config_path is not None else None
            snapshot = fetch_usage_snapshot(
                config.coord, config_dir=config_dir, cwd=cwd, env=env
            )
            selected_host, quota_selection = select_initial_host(snapshot, coord=config.coord)

        launch_mode = (
            ("claude-bg" if eff_claude_mode == "bg" else "interactive")
            if selected_host == "claude"
            else "interactive"
        )
        baton, audit = store.start_baton(
            workstream=norm_ws,
            host=selected_host,
            launch_mode=launch_mode,
            status="pending_launch",
            pending_prompt=norm_prompt,
            force_new=force_new,
            now=now,
        )
        action = "override" if audit["trigger"] == "attach-override" else "created"

    if no_attach:
        plan = build_attach_plan(baton, state_root=config.roots.state_root)
        return {
            "format": "agrein-coord-v1",
            "action": action,
            "attached": False,
            "workstream": norm_ws,
            "baton": baton,
            "attach_plan": plan,
            "attach_hint": _attach_hint(norm_ws),
            "quota_selection": quota_selection,
        }

    loop_result = run_attach_loop(
        store=store,
        config=config,
        workstream=norm_ws,
        cwd=cwd,
        env=env,
        loop=True,
        now=now,
        status_stream=status_stream,
    )
    return {
        "format": "agrein-coord-v1",
        "action": action,
        "attached": True,
        "quota_selection": quota_selection,
        **loop_result,
    }


def handoff_check(
    *,
    store: TopologyStore,
    config: Config,
    workstream: str = DEFAULT_WORKSTREAM,
    expected_generation: int | None = None,
    force: bool = False,
    cwd: Path,
    env: Mapping[str, str],
    now: str | None = None,
) -> dict[str, object]:
    """Run a read-only quota, hysteresis, and cooldown evaluation for *workstream*."""
    norm_ws = normalize_workstream(workstream)
    norm_gen = (
        normalize_generation(expected_generation) if expected_generation is not None else None
    )
    baton = store.get_baton(norm_ws)
    if baton is None or baton["status"] == "released":
        raise AgReinError(
            f"handoff --check: no active coordinator baton for workstream {norm_ws!r}"
        )
    _, _, managed_gen = detect_caller_identity(env, workstream=norm_ws)
    effective_gen = norm_gen if norm_gen is not None else managed_gen
    if effective_gen is not None and int(baton["generation"]) != effective_gen:
        raise AgReinError(
            f"handoff --check: generation conflict for workstream {norm_ws!r}: "
            f"expected {effective_gen}, found {baton['generation']} (held by {baton['host']})"
        )

    config_dir = config.config_path.parent if config.config_path is not None else None
    snapshot = fetch_usage_snapshot(config.coord, config_dir=config_dir, cwd=cwd, env=env)
    evaluation = evaluate_handoff(
        snapshot,
        active_host=str(baton["host"]),
        coord=config.coord,
        last_handoff_at=(
            str(baton["last_handoff_at"]) if baton["last_handoff_at"] is not None else None
        ),
        now=now,
        force=force,
    )
    return {
        "format": "agrein-handoff-check-v1",
        "workstream": norm_ws,
        "generation": baton["generation"],
        "baton_status": baton["status"],
        **evaluation,
    }


def handoff_execute(
    *,
    store: TopologyStore,
    config: Config,
    workstream: str = DEFAULT_WORKSTREAM,
    to_host: str | None = None,
    auto: bool = False,
    prompt: str | None = None,
    reason: str | None = None,
    expected_generation: int | None = None,
    resume_session_id: str | None = None,
    pre_create: bool = False,
    force: bool = False,
    cwd: Path,
    env: Mapping[str, str],
    now: str | None = None,
) -> dict[str, object]:
    """Transfer an active coordinator baton explicitly (``--to``) or automatically (``--auto``)."""
    norm_ws = normalize_workstream(workstream)
    if bool(to_host is not None) == bool(auto):
        raise AgReinError("handoff: specify exactly one of --to or --auto")
    norm_prompt = normalize_prompt(prompt, field="--prompt") if prompt is not None else None
    norm_reason = normalize_reason(reason, field="--reason") if reason is not None else None
    norm_resume = (
        normalize_host_session_id(resume_session_id, field="--resume-session-id")
        if resume_session_id is not None
        else None
    )
    norm_expected = (
        normalize_generation(expected_generation) if expected_generation is not None else None
    )

    baton = store.get_baton(norm_ws)
    if baton is None or baton["status"] == "released":
        raise AgReinError(f"handoff: no active coordinator baton for workstream {norm_ws!r}")

    caller_host, caller_sid, managed_gen = detect_caller_identity(env, workstream=norm_ws)
    caller_role = detect_caller_role(env)
    cas_generation = (
        norm_expected
        if norm_expected is not None
        else (managed_gen if managed_gen is not None else int(baton["generation"]))
    )

    if int(baton["generation"]) != cas_generation:
        raise AgReinError(
            f"handoff: generation conflict for workstream {norm_ws!r}: "
            f"expected {cas_generation}, found {baton['generation']} (held by {baton['host']})"
        )
    if caller_role is not None and caller_role != "workstream-coordinator":
        raise AgReinError(
            f"handoff: caller role {caller_role!r} cannot transfer or release "
            f"coordinator baton for workstream {norm_ws!r}"
        )
    if caller_host is not None and caller_host != baton["host"]:
        raise AgReinError(
            f"handoff: caller host {caller_host!r} does not hold the baton for "
            f"workstream {norm_ws!r} (held by {baton['host']!r})"
        )
    if (
        baton["session_id"] is not None
        and caller_sid is not None
        and caller_sid != baton["session_id"]
    ):
        caller_label = f"{caller_host}:{caller_sid}" if caller_host is not None else repr(caller_sid)
        raise AgReinError(
            f"handoff: caller session {caller_label} does not hold "
            f"the baton for workstream {norm_ws!r} (held by {baton['host']}:{baton['session_id']})"
        )
    if caller_sid is not None:
        same_host_session = store.get_session(host=str(baton["host"]), session_id=caller_sid)
        if same_host_session is not None and same_host_session["role"] != "workstream-coordinator":
            raise AgReinError(
                f"handoff: caller session {baton['host']}:{caller_sid} has delegated role "
                f"{same_host_session['role']!r} and cannot transfer or release coordinator baton "
                f"for workstream {norm_ws!r}"
            )
        if same_host_session is None and caller_host is None:
            snap = store.snapshot()
            for row in snap.sessions:
                if row["session_id"] == caller_sid and row["host"] != baton["host"]:
                    raise AgReinError(
                        f"handoff: caller session {row['host']}:{caller_sid} does not hold "
                        f"the baton for workstream {norm_ws!r} (held by {baton['host']!r})"
                    )

    check_result: dict[str, object] | None = None
    if auto:
        config_dir = config.config_path.parent if config.config_path is not None else None
        snapshot = fetch_usage_snapshot(config.coord, config_dir=config_dir, cwd=cwd, env=env)
        check_result = evaluate_handoff(
            snapshot,
            active_host=str(baton["host"]),
            coord=config.coord,
            last_handoff_at=(
                str(baton["last_handoff_at"]) if baton["last_handoff_at"] is not None else None
            ),
            now=now,
            force=force,
        )
        if not check_result["should_handoff"]:
            return {
                "format": "agrein-handoff-v1",
                "handed_off": False,
                "status": check_result["decision"],
                "workstream": norm_ws,
                "baton": baton,
                "check": check_result,
            }
        target_host = str(check_result["recommended_target"])
        trigger = "low-credit"
        if norm_reason is None:
            norm_reason = "; ".join(str(r) for r in check_result["active_reasons"])
    else:
        assert to_host is not None
        target_host = normalize_host(to_host, field="--to")
        trigger = "manual"

    from_host = str(baton["host"])
    next_gen = cas_generation + 1
    pre_baton_preview: dict[str, object] = {
        "workstream": norm_ws,
        "generation": next_gen,
        "host": target_host,
        "session_id": norm_resume,
    }
    pre_env = build_child_env(
        pre_baton_preview, state_root=config.roots.state_root, base_env=env
    )

    to_session_id: str | None = norm_resume
    to_attach_id: str | None = None
    pending_prompt: str | None = norm_prompt
    pre_created = False
    pre_create_skipped_reason: str | None = None

    if target_host == "claude":
        if config.coord.claude_launch_mode == "bg":
            launch_mode = "claude-bg"
            if pre_create:
                to_attach_id, to_session_id = launch_claude_bg(
                    prompt=norm_prompt,
                    resume_session_id=norm_resume,
                    cwd=cwd,
                    env=pre_env,
                )
                pending_prompt = None
                pre_created = True
        else:
            launch_mode = "interactive"
            if pre_create:
                pre_create_skipped_reason = (
                    "claude_launch_mode is 'interactive'; successor launches on attach"
                )
    elif target_host == "codex":
        if pre_create:
            if norm_resume is not None and norm_prompt is not None:
                precreate_codex_queue(
                    thread_id=norm_resume,
                    prompt=norm_prompt,
                    cwd=cwd,
                    env=pre_env,
                )
                launch_mode = "codex-queue"
                to_session_id = norm_resume
                pending_prompt = None
                pre_created = True
            else:
                launch_mode = "interactive"
                pre_create_skipped_reason = (
                    "codex pre-create requires both --resume-session-id and a prompt"
                )
        else:
            launch_mode = "interactive"
    elif target_host == "agy":
        if pre_create:
            if norm_resume is not None:
                launch_mode = "interactive"
                pre_create_skipped_reason = (
                    "--resume-session-id was specified; preserving existing conversation for "
                    "`agy -r` instead of creating a new conversation"
                )
            else:
                ls_addr = env.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
                csrf = env.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
                if ls_addr and csrf:
                    to_session_id = precreate_agy_conversation(
                        ls_address=ls_addr,
                        csrf_token=csrf,
                        workstream=norm_ws,
                        prompt=norm_prompt,
                        project_id=env.get("ANTIGRAVITY_PROJECT_ID"),
                    )
                    launch_mode = "agy-ls"
                    pending_prompt = None
                    pre_created = True
                else:
                    launch_mode = "interactive"
                    pre_create_skipped_reason = (
                        "ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN are not set; "
                        "successor launches via agy -i on attach"
                    )
        else:
            launch_mode = "interactive"
    else:
        raise AgReinError(f"handoff: unsupported target host {target_host!r}")

    new_baton, audit_row, released_sessions = store.handoff_baton(
        workstream=norm_ws,
        to_host=target_host,
        to_session_id=to_session_id,
        to_attach_id=to_attach_id,
        launch_mode=launch_mode,
        pending_prompt=pending_prompt,
        trigger=trigger,
        reason=norm_reason,
        expected_generation=cas_generation,
        caller_host=caller_host,
        caller_session_id=caller_sid,
        caller_role=caller_role,
        now=now,
    )

    plan = build_attach_plan(new_baton, state_root=config.roots.state_root)
    managed = (
        env.get("AGREIN_COORD_MANAGED") == "1"
        and env.get("AGREIN_BATON_WORKSTREAM") == norm_ws
    )
    instructions = _transition_instructions(
        workstream=norm_ws,
        from_host=from_host,
        baton=new_baton,
        managed=managed,
    )

    return {
        "format": "agrein-handoff-v1",
        "handed_off": True,
        "status": "handed_off",
        "workstream": norm_ws,
        "trigger": trigger,
        "pre_created": pre_created,
        "pre_create_skipped_reason": pre_create_skipped_reason,
        "baton": new_baton,
        "handoff": audit_row,
        "released_sessions": released_sessions,
        "attach_plan": plan,
        "attach_hint": _attach_hint(norm_ws),
        "instructions": instructions,
        "check": check_result,
    }


def handoff_release(
    *,
    store: TopologyStore,
    workstream: str = DEFAULT_WORKSTREAM,
    expected_generation: int | None = None,
    reason: str | None = None,
    env: Mapping[str, str],
    now: str | None = None,
) -> dict[str, object]:
    """Release an active coordinator baton cleanly when finishing a workstream."""
    norm_ws = normalize_workstream(workstream)
    caller_host, caller_sid, managed_gen = detect_caller_identity(env, workstream=norm_ws)
    caller_role = detect_caller_role(env)
    cas_generation = expected_generation if expected_generation is not None else managed_gen
    baton, released_sessions = store.release_baton(
        workstream=norm_ws,
        expected_generation=cas_generation,
        caller_host=caller_host,
        caller_session_id=caller_sid,
        caller_role=caller_role,
        reason=reason,
        now=now,
    )
    return {
        "format": "agrein-handoff-release-v1",
        "released": True,
        "workstream": norm_ws,
        "baton": baton,
        "released_sessions": released_sessions,
    }


__all__ = [
    "build_attach_plan",
    "build_baton_env_vars",
    "build_child_env",
    "build_claude_bg_argv",
    "build_codex_queue_argv",
    "coord_start",
    "detect_caller_identity",
    "detect_caller_role",
    "handoff_check",
    "handoff_execute",
    "handoff_release",
    "launch_claude_bg",
    "parse_claude_bg_attach_id",
    "precreate_agy_conversation",
    "precreate_codex_queue",
    "resolve_claude_session_id",
    "run_attach_loop",
]
