"""Layer 2 cross-host lifecycle hook handlers (``agrein hook``)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
from typing import BinaryIO

from .config import Config, load_config
from .files import atomic_write, refuse_symlink
from .pre_plan import reconcile_dispatches_with_router
from .state import _check_non_symlink_path
from .store import TopologySnapshot, TopologyStore
from .validation import (
    ROLES,
    AgReinError,
    normalize_generation,
    normalize_host,
    normalize_identifier,
    normalize_ref,
    normalize_role,
    normalize_workstream,
)

HOOK_EVENTS: tuple[str, ...] = (
    "session-start",
    "pre-tool",
    "post-tool",
    "pre-invocation",
    "stop",
    "session-end",
)

_AGY_HOST_KEYS: tuple[str, ...] = (
    "conversationId",
    "toolCall",
    "invocationNum",
    "artifactDirectoryPath",
    "fullyIdle",
    "executionNum",
    "terminationReason",
)
_CODEX_HOST_KEYS: tuple[str, ...] = (
    "thread_id",
    "threadId",
    "turn_id",
    "turnId",
    "workspace_roots",
)
_CODEX_TOOL_NAMES: frozenset[str] = frozenset({"spawn_agent", "close_agent"})
_CLAUDE_TOOL_NAMES: frozenset[str] = frozenset({"Agent", "TaskStop"})
_CODEX_MODEL_PREFIXES: tuple[str, ...] = ("gpt-", "o1", "o3", "o4", "codex")
_CLAUDE_ENV_MARKERS: tuple[str, ...] = (
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_ENV_FILE",
    "CLAUDE_PLUGIN_ROOT",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
)
_SESSION_ID_KEYS: tuple[str, ...] = (
    "conversationId",
    "session_id",
    "sessionId",
    "thread_id",
    "threadId",
)
_AGENT_ID_KEYS: tuple[str, ...] = ("agent_id", "agentId")
_SAFE_ENV_SESSION_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,256}$")
_ROUTE_ID_EXACT_RE = re.compile(r"^route-[0-9a-f]{12}$")
_ROUTE_ID_ANY_RE = re.compile(r"(?<![0-9a-z])(route-[0-9a-f]{12})(?![0-9a-f])")
_ROUTE_TOKEN_RE = re.compile(r"agroute-route:\s*(route-[0-9a-f]{12})\b")
_CONVERSATION_ID_RE = re.compile(r'"conversation_?[iI]d"\s*:\s*"([^"\\]+)"')
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(.*)$")

_SHELL_PUNCT_CHARS = frozenset(";&|()")
_SHELL_PREFIX_CMDS = frozenset({"command", "exec", "builtin", "nohup", "time"})
_SHELL_COMPOUND_KEYWORDS = frozenset(
    {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!"}
)
_SHELL_WRAPPERS = frozenset({"sh", "bash", "zsh", "dash"})
_MAX_SUBST_DEPTH = 32
_AGR_VALUE_FLAGS = frozenset({"--config", "--state-dir", "--now", "--cwd", "--output-file", "--stderr-file"})
_CODEX_VALUE_FLAGS = frozenset(
    {
        "-c",
        "--config",
        "-C",
        "--cd",
        "-m",
        "--model",
        "-p",
        "--profile",
        "-s",
        "--sandbox",
        "-a",
        "--ask-for-approval",
        "-i",
        "--image",
        "--add-dir",
        "--enable",
        "--disable",
        "-o",
        "--output-last-message",
    }
)
_CLAUDE_VALUE_FLAGS = frozenset(
    {
        "--model",
        "-m",
        "--effort",
        "--output-format",
        "--input-format",
        "--permission-mode",
        "--settings",
        "--setting-sources",
        "--plugin-dir",
        "--add-dir",
        "--allowedTools",
        "--allowed-tools",
        "--disallowedTools",
        "--disallowed-tools",
        "--tools",
        "--mcp-config",
        "--system-prompt",
        "--append-system-prompt",
        "--fallback-model",
        "--max-turns",
        "--max-budget-usd",
        "--json-schema",
        "--resume",
        "-r",
        "--session-id",
        "--agent",
        "--betas",
        "--debug-file",
    }
)
_AGY_VALUE_FLAGS = frozenset(
    {
        "--model",
        "-m",
        "--effort",
        "--output-format",
        "--settings",
        "--workspace",
        "--resume",
        "-r",
        "--session-id",
        "--allowed-tools",
        "--disallowed-tools",
    }
)
_CLAUDE_NON_WORKER_SUBCOMMANDS = frozenset(
    {"auth", "plugin", "mcp", "doctor", "update", "setup-token", "install", "config"}
)
_AGY_NON_WORKER_SUBCOMMANDS = frozenset({"plugin", "models", "remote-control", "auth", "mcp"})

_TRANSCRIPT_HEAD_LINES = 16
_TRANSCRIPT_HEAD_BYTES = 1 << 20
_MAX_SCAN_DEPTH = 6
# Codex rollouts put session metadata and injected context ahead of the first real user prompt.
_SUBAGENT_HEAD_LINES = 128
_SUBAGENT_HEAD_BYTES = 4 << 20
_SAFE_AGENT_FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
_CODEX_INJECTED_USER_PREFIXES: tuple[str, ...] = (
    "# AGENTS.md instructions",
    "<user_instructions>",
    "<environment_context>",
)


@dataclass(frozen=True)
class ShellAction:
    """Classified delegation or routing action parsed from a shell command segment."""

    kind: str  # "agr_plan" | "agr_exec" | "cli_worker"
    agent: str | None = None
    route_id: str | None = None
    stateless_baseline: bool = False
    description: str = ""


def _path_has_dot_dir(raw_path: str, dirname: str) -> bool:
    norm = raw_path.replace("\\", "/")
    return f"/{dirname}/" in norm or norm.endswith(f"/{dirname}") or norm.startswith(f"{dirname}/")


def infer_host(
    host: str | None,
    payload: Mapping[str, object],
    *,
    env: Mapping[str, str] | None = None,
    store: TopologyStore | None = None,
) -> str:
    """Resolve explicit ``--host`` or infer the host client from payload, store, and env signals."""
    if host is not None:
        return normalize_host(host)
    if any(key in payload for key in _AGY_HOST_KEYS):
        return "agy"
    if any(key in payload for key in _CODEX_HOST_KEYS):
        return "codex"
    raw_tool = payload.get("tool_name")
    tool_name = raw_tool.strip() if isinstance(raw_tool, str) else ""
    if tool_name in _CODEX_TOOL_NAMES:
        return "codex"
    if tool_name in _CLAUDE_TOOL_NAMES:
        return "claude"

    has_transcript_key = "transcript_path" in payload
    raw_transcript = payload.get("transcript_path")
    if isinstance(raw_transcript, str) and raw_transcript.strip():
        if _path_has_dot_dir(raw_transcript.strip(), ".codex"):
            return "codex"
        if _path_has_dot_dir(raw_transcript.strip(), ".claude"):
            return "claude"

    raw_model = payload.get("model")
    model_lower = raw_model.strip().lower() if isinstance(raw_model, str) else ""
    if model_lower.startswith("claude"):
        return "claude"
    if model_lower.startswith(_CODEX_MODEL_PREFIXES):
        return "codex"
    if has_transcript_key and raw_transcript is None:
        return "codex"

    if store is not None and store.db_path.is_file():
        for cand_id in (extract_caller_agent_id(payload), extract_session_id(payload)):
            if cand_id is None:
                continue
            try:
                has_codex = store.get_session(host="codex", session_id=cand_id) is not None
                has_claude = store.get_session(host="claude", session_id=cand_id) is not None
            except AgReinError:
                break
            if has_codex and not has_claude:
                return "codex"
            if has_claude and not has_codex:
                return "claude"

    if env is not None:
        raw_env_host = (env.get("AGREIN_HOST") or "").strip()
        if raw_env_host:
            try:
                return normalize_host(raw_env_host)
            except AgReinError:
                pass
        sid = extract_session_id(payload)
        codex_tid = (env.get("CODEX_THREAD_ID") or "").strip()
        codex_sid = (env.get("CODEX_SESSION_ID") or "").strip()
        if sid is not None and sid in (codex_tid, codex_sid):
            return "codex"
        has_claude_env = any(bool((env.get(k) or "").strip()) for k in _CLAUDE_ENV_MARKERS)
        if not has_claude_env and (
            bool(codex_tid)
            or bool(codex_sid)
            or bool((env.get("PLUGIN_ROOT") or "").strip())
            or bool((env.get("PLUGIN_DATA") or "").strip())
        ):
            return "codex"

    return "claude"


def extract_session_id(payload: Mapping[str, object]) -> str | None:
    """Extract and validate a host session or conversation identifier from *payload*."""
    for key in _SESSION_ID_KEYS:
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            try:
                return normalize_identifier(raw, field=key, max_len=256)
            except AgReinError:
                continue
    return None


def extract_caller_agent_id(payload: Mapping[str, object]) -> str | None:
    """Extract and validate a top-level calling subagent identifier from *payload*."""
    for key in _AGENT_ID_KEYS:
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            try:
                return normalize_identifier(raw, field=key, max_len=256)
            except AgReinError:
                continue
    return None


def _extract_tool_actor(payload: Mapping[str, object]) -> tuple[str | None, str | None, bool]:
    """Return ``(active_sid, parent_sid, is_subagent)`` for ``PreToolUse`` / ``PostToolUse``."""
    base_sid = extract_session_id(payload)
    caller_agent_id = extract_caller_agent_id(payload)
    if caller_agent_id is not None and caller_agent_id != base_sid:
        return caller_agent_id, base_sid, True
    return base_sid, None, False


def choose_hook_start_dir(
    payload: Mapping[str, object],
    *,
    cwd: Path,
    config_path: Path | str | None = None,
    state_dir: Path | str | None = None,
) -> Path:
    """Choose the project directory from payload ``cwd`` / ``workspacePaths`` when unpinned."""
    if config_path is None and state_dir is None:
        candidates: list[str] = []
        raw_cwd = payload.get("cwd")
        if isinstance(raw_cwd, str) and raw_cwd.strip():
            candidates.append(raw_cwd.strip())
        for ws_key in ("workspacePaths", "workspace_roots"):
            ws = payload.get(ws_key)
            if isinstance(ws, list):
                for entry in ws:
                    if isinstance(entry, str) and entry.strip():
                        candidates.append(entry.strip())
        for raw in candidates:
            path = Path(raw)
            candidate = path if path.is_absolute() else (cwd / path)
            if candidate.is_symlink() or candidate.is_dir():
                return candidate
    return cwd


def format_topology_summary(session: Mapping[str, object]) -> str:
    """Render a concise one-line topology summary for context injection."""
    parts = [f"agrein topology: role={session['role']}"]
    if session.get("epic"):
        parts.append(f"epic={session['epic']}")
    if session.get("ticket"):
        parts.append(f"ticket={session['ticket']}")
    if session.get("route_id"):
        parts.append(f"route={session['route_id']}")
    return " ".join(parts)


def _safe_non_symlink_path(raw: str | Path) -> Path | None:
    try:
        return _check_non_symlink_path(Path(raw), label="hook")
    except AgReinError:
        return None


def _resolve_hook_path(raw: str | Path, *, base_dir: Path) -> Path | None:
    cand = Path(raw).expanduser()
    if not cand.is_absolute():
        cand = base_dir / cand
    return _safe_non_symlink_path(cand)


def _read_json_dict(path: Path) -> dict[str, object] | None:
    if _safe_non_symlink_path(path) is None:
        return None
    try:
        if not path.is_file():
            return None
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_json_dicts(value: object) -> list[dict[str, object]]:
    """Extract JSON dicts from direct dicts, lists, or strings embedding JSON objects."""
    found: list[dict[str, object]] = []
    if isinstance(value, dict):
        found.append(value)
        return found
    if isinstance(value, list):
        for item in value:
            found.extend(_extract_json_dicts(item))
        return found
    if not isinstance(value, str) or "{" not in value:
        return found
    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(value):
        brace = value.find("{", idx)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(value, brace)
        except ValueError:
            idx = brace + 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
        idx = end
    return found


def _first_nonempty_str(mapping: Mapping[str, object], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_tool_context(payload: Mapping[str, object]) -> tuple[str, dict[str, object], bool]:
    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_name = str(payload.get("tool_name") or tool_call.get("name") or "").strip()
    raw_args = tool_call.get("args") if "args" in tool_call else payload.get("tool_input")
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            tool_args: dict[str, object] = parsed if isinstance(parsed, dict) else {}
        except ValueError:
            tool_args = {}
    elif isinstance(raw_args, dict):
        tool_args = dict(raw_args)
    else:
        tool_args = {}

    has_error = bool(payload.get("error")) or bool(payload.get("isError")) or bool(payload.get("toolResultIsError"))
    resp = payload.get("tool_response")
    if isinstance(resp, dict) and (bool(resp.get("is_error")) or bool(resp.get("isError"))):
        has_error = True
    return tool_name, tool_args, has_error


def _scan_route_tokens(value: object, found: set[str], depth: int) -> None:
    if depth > _MAX_SCAN_DEPTH:
        return
    if isinstance(value, str):
        found.update(_ROUTE_TOKEN_RE.findall(value))
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if key in ("name", "worker_name") and isinstance(item, str):
                found.update(_ROUTE_ID_ANY_RE.findall(item))
            else:
                _scan_route_tokens(item, found, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _scan_route_tokens(item, found, depth + 1)


def _extract_route_tokens(value: object) -> set[str]:
    found: set[str] = set()
    _scan_route_tokens(value, found, 0)
    return found


def _resolve_router_state_root(config: Config, env: Mapping[str, str]) -> Path | None:
    raw_override = env.get("AGROUTE_STATE_DIR")
    if raw_override and raw_override.strip():
        cand = Path(raw_override.strip()).expanduser()
        cand = cand if cand.is_absolute() else (config.roots.capture_root / cand)
        return _safe_non_symlink_path(cand)
    if config.roots.git_common_dir is not None:
        return _safe_non_symlink_path(config.roots.git_common_dir / "agroute")
    return _safe_non_symlink_path(config.roots.capture_root / ".agroute")


def _resolve_agy_state_dir(
    payload: Mapping[str, object],
    env: Mapping[str, str],
    *,
    base_dir: Path,
) -> Path | None:
    """Resolve Antigravity state directory solely from explicit env or payload paths."""
    for var in ("AGREIN_AGY_STATE_DIR", "AGROUTE_AGY_STATE_DIR"):
        raw = env.get(var)
        if raw and raw.strip():
            safe = _resolve_hook_path(raw.strip(), base_dir=base_dir)
            if safe is not None and safe.is_dir():
                return safe
            return None
    for key in ("artifactDirectoryPath", "transcriptPath"):
        raw = payload.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        safe = _resolve_hook_path(raw.strip(), base_dir=base_dir)
        if safe is None:
            continue
        for ancestor in (safe, *safe.parents):
            if ancestor.name == "brain" and ancestor.parent != ancestor and ancestor.parent.is_dir():
                return ancestor.parent
    return None


def _read_transcript_route_id(path: Path) -> str | None:
    if _safe_non_symlink_path(path) is None or not path.is_file():
        return None
    found: set[str] = set()
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            consumed = 0
            for index, line in enumerate(handle):
                consumed += len(line)
                if index >= _TRANSCRIPT_HEAD_LINES or consumed > _TRANSCRIPT_HEAD_BYTES:
                    break
                try:
                    step = json.loads(line)
                except ValueError:
                    continue
                if isinstance(step, dict) and isinstance(step.get("content"), str):
                    found.update(_ROUTE_TOKEN_RE.findall(step["content"]))
    except OSError:
        return None
    return next(iter(found)) if len(found) == 1 else None


class _UntrustedTranscript(Exception):
    """A subagent transcript that exists or was named but must not bind a dispatch."""


def _message_texts(content: object) -> list[str]:
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [
        block["text"]
        for block in content
        if isinstance(block, Mapping) and isinstance(block.get("text"), str)
    ]


def _initial_prompt_texts(
    record: Mapping[str, object], *, host: str, subagent_sid: str
) -> tuple[list[str], bool]:
    """Return ``(user prompt texts, record shows the transcript is another agent's)``."""
    kind = record.get("type")
    if host == "claude":
        message = record.get("message")
        if kind != "user" or not isinstance(message, Mapping) or message.get("role") != "user":
            return [], False
        owner = record.get("agentId")
        if owner is not None and owner != subagent_sid:
            return [], True
        return _message_texts(message.get("content")), False

    body = record.get("payload")
    if not isinstance(body, Mapping):
        return [], False
    if kind == "session_meta":
        owner = body.get("id")
        return [], owner is not None and owner != subagent_sid
    if kind == "event_msg" and body.get("type") == "user_message":
        texts = _message_texts(body.get("message"))
    elif kind == "response_item" and body.get("type") == "message" and body.get("role") == "user":
        texts = _message_texts(body.get("content"))
    else:
        return [], False
    return [t for t in texts if not t.lstrip().startswith(_CODEX_INJECTED_USER_PREFIXES)], False


def _subagent_transcript_path(
    host: str,
    payload: Mapping[str, object],
    *,
    subagent_sid: str,
    base_dir: Path,
) -> Path | None:
    """Locate the subagent's own transcript; ``None`` when the payload names none.

    Raises ``_UntrustedTranscript`` for ``..`` components, unsafe names, and non-``.jsonl`` paths.
    Symlinks are judged when the file is opened, by ``_open_subagent_transcript``.
    """
    if host == "claude":
        raw = _first_nonempty_str(payload, ("agent_transcript_path", "agentTranscriptPath"))
        if raw is None:
            parent_raw = _first_nonempty_str(payload, ("transcript_path",))
            if parent_raw is None:
                return None
            if not _SAFE_AGENT_FILE_ID_RE.fullmatch(subagent_sid):
                raise _UntrustedTranscript
            parent = Path(parent_raw)
            if parent.suffix != ".jsonl":
                return None
            raw = str(parent.with_suffix("") / "subagents" / f"agent-{subagent_sid}.jsonl")
    elif host == "codex":
        raw = _first_nonempty_str(payload, ("transcript_path",))
    else:
        return None
    if raw is None:
        return None
    if "\0" in raw or ".." in Path(raw).parts:
        raise _UntrustedTranscript
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    if path.suffix != ".jsonl":
        raise _UntrustedTranscript
    return path


def _open_subagent_transcript(path: Path) -> BinaryIO | None:
    """Open a subagent transcript for reading; ``None`` when it does not exist yet.

    The transcript file and its immediate directory must not be symlinks: ``O_NOFOLLOW`` makes
    the kernel refuse either one. The file is opened relative to the directory descriptor from
    the first open, so it is read from the same directory that was checked. Symlinks above that
    directory (a symlinked ``~/.claude`` or ``~/.codex``, or macOS ``/var``) are host storage
    and are followed. A FIFO, socket, or directory named like a transcript is refused without
    blocking.
    """
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    finally:
        os.close(dir_fd)
    handle = os.fdopen(fd, "rb")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        handle.close()
        raise _UntrustedTranscript
    return handle


def _read_subagent_prompt_route_ids(
    host: str,
    payload: Mapping[str, object],
    *,
    subagent_sid: str,
    base_dir: Path,
) -> set[str] | None:
    """Route tokens in the subagent's initial user prompt.

    ``None`` means there is no transcript yet (none named, missing, or empty); an empty set
    means the prompt was read and carries no ``agroute-route:`` token. A transcript that is
    a symlink, not a regular file, unreadable, another agent's, or has no prompt within the
    head bound raises ``_UntrustedTranscript``.
    """
    try:
        path = _subagent_transcript_path(host, payload, subagent_sid=subagent_sid, base_dir=base_dir)
        if path is None:
            return None
        handle = _open_subagent_transcript(path)
        if handle is None:
            return None
        with handle:
            remaining = _SUBAGENT_HEAD_BYTES
            for index in range(_SUBAGENT_HEAD_LINES):
                line = handle.readline(remaining)
                if not line:
                    if index == 0:
                        return None
                    break
                remaining -= len(line)
                if remaining <= 0:
                    break
                try:
                    record = json.loads(line.decode("utf-8", errors="replace"))
                except (ValueError, RecursionError):
                    continue
                if not isinstance(record, Mapping):
                    continue
                texts, foreign = _initial_prompt_texts(record, host=host, subagent_sid=subagent_sid)
                if foreign:
                    raise _UntrustedTranscript
                if texts:
                    return set(_ROUTE_TOKEN_RE.findall("\n".join(texts)))
    except (OSError, RuntimeError, ValueError) as exc:
        # EACCES or ELOOP (a symlinked transcript) from open, an unresolvable ``~user``.
        raise _UntrustedTranscript from exc
    raise _UntrustedTranscript


def _read_agy_swarm_members(agy_state_dir: Path, parent_sid: str) -> dict[str, str]:
    """Map swarm worker roster names -> ``conversation_id`` from ``members.json``."""
    data = _read_json_dict(agy_state_dir / "brain" / parent_sid / ".system_generated" / "swarm" / "members.json")
    members = data.get("members") if isinstance(data, dict) else None
    if not isinstance(members, dict):
        return {}
    out: dict[str, str] = {}
    for name, member in members.items():
        if not isinstance(name, str) or not isinstance(member, dict):
            continue
        if member.get("role") == "coordinator":
            continue
        cid = member.get("conversation_id")
        if isinstance(cid, str) and cid.strip() and cid != parent_sid:
            out[name] = cid.strip()
    return out


def _find_agy_child_info(
    agy_state_dir: Path,
    child_cid: str,
    payload: Mapping[str, object],
    *,
    base_dir: Path,
) -> tuple[str | None, str | None, str | None, bool]:
    """Return ``(parent_sid, worker_name, route_id, is_child)`` from Antigravity runtime files."""
    route_id: str | None = None
    raw_transcript = payload.get("transcriptPath")
    if isinstance(raw_transcript, str) and raw_transcript.strip():
        raw_path = Path(raw_transcript.strip())
        transcript_path = raw_path if raw_path.is_absolute() else (base_dir / raw_path)
        route_id = _read_transcript_route_id(transcript_path)
    if route_id is None:
        route_id = _read_transcript_route_id(
            agy_state_dir / "brain" / child_cid / ".system_generated" / "logs" / "transcript.jsonl"
        )

    parent_sid: str | None = None
    worker_name: str | None = None
    is_child = route_id is not None

    brain_dir = agy_state_dir / "brain"
    if _safe_non_symlink_path(brain_dir) is not None and brain_dir.is_dir():
        try:
            entries = sorted(brain_dir.iterdir())
        except OSError:
            entries = []
        for parent_dir in entries:
            if parent_dir.name == child_cid or parent_dir.is_symlink() or not parent_dir.is_dir():
                continue
            members = _read_agy_swarm_members(agy_state_dir, parent_dir.name)
            for name, member_cid in members.items():
                if member_cid == child_cid:
                    parent_sid = parent_dir.name
                    worker_name = name
                    is_child = True
                    if route_id is None:
                        match = _ROUTE_ID_ANY_RE.search(name)
                        if match:
                            route_id = match.group(1)
                    break
            if parent_sid is not None:
                break
            sub_data = _read_json_dict(parent_dir / ".system_generated" / "subagents" / f"{child_cid}.json")
            if isinstance(sub_data, dict) and sub_data.get("conversationId") == child_cid:
                parent_sid = parent_dir.name
                is_child = True
                break

    return parent_sid, worker_name, route_id, is_child


def _find_agy_invoke_subagent_child(
    agy_state_dir: Path,
    parent_sid: str,
    route_id: str | None,
) -> str | None:
    """Resolve an ``invoke_subagent`` child conversation ID from runtime metadata."""
    sub_dir = agy_state_dir / "brain" / parent_sid / ".system_generated" / "subagents"
    if _safe_non_symlink_path(sub_dir) is None or not sub_dir.is_dir():
        return None
    try:
        files = sorted(sub_dir.glob("*.json"))
    except OSError:
        return None
    cids: list[str] = []
    for path in files:
        data = _read_json_dict(path)
        if data is None:
            continue
        cid = data.get("conversationId")
        if isinstance(cid, str) and cid.strip() and cid != parent_sid:
            cids.append(cid.strip())
    if not cids:
        return None
    if route_id is not None:
        matched = [
            cid
            for cid in cids
            if _read_transcript_route_id(
                agy_state_dir / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
            )
            == route_id
        ]
        if len(matched) == 1:
            return matched[0]
        return None
    return cids[0] if len(cids) == 1 else None


# ---------------------------------------------------------------------------
# Shell command parsing for pre-tool / post-tool
# ---------------------------------------------------------------------------


def _consume_backtick(command_str: str, start: int) -> tuple[str, int] | None:
    end = start + 1
    n = len(command_str)
    while end < n and command_str[end] != "`":
        if command_str[end] == "\\" and end + 1 < n:
            end += 2
        else:
            end += 1
    if end < n:
        return command_str[start + 1 : end], end + 1
    return None


def _parse_heredoc_delim(command_str: str, start: int) -> tuple[str, bool, int] | None:
    n = len(command_str)
    if command_str[start : start + 2] != "<<" or (start + 2 < n and command_str[start + 2] == "<"):
        return None
    pos = start + 2
    strip_tabs = False
    if pos < n and command_str[pos] == "-":
        strip_tabs = True
        pos += 1
    while pos < n and command_str[pos] in " \t":
        pos += 1
    if pos >= n or command_str[pos] in " \t\r\n;&|()<>":
        return None
    delim_chars: list[str] = []
    in_single = False
    in_double = False
    while pos < n:
        ch = command_str[pos]
        if in_single:
            if ch == "'":
                in_single = False
            else:
                delim_chars.append(ch)
            pos += 1
            continue
        if in_double:
            if ch == "\\" and pos + 1 < n:
                nxt = command_str[pos + 1]
                if nxt in '$`"\\\n':
                    if nxt != "\n":
                        delim_chars.append(nxt)
                    pos += 2
                    continue
            if ch == '"':
                in_double = False
            else:
                delim_chars.append(ch)
            pos += 1
            continue
        if ch in " \t\r\n;&|()<>":
            break
        if ch == "'":
            in_single = True
            pos += 1
        elif ch == '"':
            in_double = True
            pos += 1
        elif ch == "\\" and pos + 1 < n:
            if command_str[pos + 1] != "\n":
                delim_chars.append(command_str[pos + 1])
            pos += 2
        else:
            delim_chars.append(ch)
            pos += 1
    if in_single or in_double or not delim_chars:
        return None
    return "".join(delim_chars), strip_tabs, pos


def _consume_heredocs(command_str: str, pos: int, pending: list[tuple[str, bool]]) -> int:
    n = len(command_str)
    for delim, strip_tabs in pending:
        while pos < n:
            nl = command_str.find("\n", pos)
            if nl == -1:
                line = command_str[pos:]
                pos = n
            else:
                line = command_str[pos:nl]
                pos = nl + 1
            if line.endswith("\r"):
                line = line[:-1]
            cand = line.lstrip("\t") if strip_tabs else line
            if cand == delim:
                break
    pending.clear()
    return pos


_EXPANSION_UNSAFE_CHARS = str.maketrans(dict.fromkeys(";&|()<>#'\"\\` \t\r\n", "_"))


def _scan_expansion(
    command_str: str,
    start: int,
    *,
    in_double: bool,
    _depth: int,
) -> tuple[str, list[str], int] | None:
    """Scan the ``${...}`` or ``$[...]`` expansion that opens at *start*.

    Returns ``(word, subcommands, end)``: *word* is the expansion as one inert shell word, so
    neither ``<<`` nor operators inside it are read as shell syntax, and *subcommands* are the
    command substitutions it would run. ``None`` when *start* opens no terminated expansion
    (including a ``${ cmd; }`` command block), leaving the text to the caller.
    """
    if _depth > _MAX_SUBST_DEPTH:
        return None
    opener = command_str[start : start + 2]
    n = len(command_str)
    i = start + 2
    if opener == "${":
        closer = "}"
        if i >= n or command_str[i] in " \t\r\n|":
            return None
    elif opener == "$[":
        closer = "]"
    else:
        return None
    subcommands: list[str] = []
    brackets = 0
    quoted = False
    while i < n:
        ch = command_str[i]
        pair = command_str[i : i + 2]
        if ch == "\\":
            i += 2
        elif ch == "`":
            bt = _consume_backtick(command_str, i)
            if bt is None:
                return None
            subcommands.append(bt[0])
            i = bt[1]
        elif pair == "$(":
            is_arith = command_str[i : i + 3] == "$(("
            sub = _scan_shell_span(
                command_str,
                i + (3 if is_arith else 2),
                stop_on_rparen=True,
                _init_arith=is_arith,
                _depth=_depth + 1,
            )
            if sub is None:
                return None
            subcommands.append(sub[0])
            i = sub[2]
        elif pair in ("${", "$["):
            nested = _scan_expansion(command_str, i, in_double=in_double or quoted, _depth=_depth + 1)
            if nested is None:
                return None
            subcommands.extend(nested[1])
            i = nested[2]
        elif pair == "$$":
            i += 2
        elif pair == "$'" and not quoted and not in_double:
            # ANSI-C quoting: unlike a plain single-quoted string, ``\'`` does not close it.
            i += 2
            while i < n and command_str[i] != "'":
                i += 2 if command_str[i] == "\\" else 1
            if i >= n:
                return None
            i += 1
        elif ch == '"':
            # Bash allows nested double quotes in ``${...}``; in ``$[...]`` a quote that would
            # close the surrounding string means this was never an expansion.
            if closer == "]" and in_double:
                return None
            quoted = not quoted
            i += 1
        elif ch == "'" and not quoted and not in_double:
            end = command_str.find("'", i + 1)
            if end < 0:
                return None
            i = end + 1
        elif quoted:
            i += 1
        elif ch == "[" and closer == "]":
            brackets += 1
            i += 1
        elif ch == closer:
            if brackets == 0:
                word = command_str[start : i + 1].translate(_EXPANSION_UNSAFE_CHARS)
                return word, subcommands, i + 1
            brackets -= 1
            i += 1
        else:
            i += 1
    return None


def _scan_shell_span(
    command_str: str,
    start: int,
    *,
    stop_on_rparen: bool,
    _init_arith: bool = False,
    _depth: int = 0,
) -> tuple[str, list[str], int] | None:
    if _depth > _MAX_SUBST_DEPTH:
        return None
    out: list[str] = []
    subcommands: list[str] = []
    pending_heredocs: list[tuple[str, bool]] = []
    paren_depth = 2 if _init_arith else 1
    arith_parens = 2 if _init_arith else 0
    span_start = start - 2 if _init_arith else start
    in_single = False
    in_double = False
    in_comment = False
    i = start
    n = len(command_str)
    while i < n:
        ch = command_str[i]
        if in_comment:
            if ch == "\n":
                in_comment = False
                if not stop_on_rparen:
                    out.append(" ; ")
                i += 1
                if pending_heredocs:
                    i = _consume_heredocs(command_str, i, pending_heredocs)
            else:
                i += 1
            continue
        if in_single:
            if not stop_on_rparen:
                out.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue
        if ch == "\\":
            if i + 1 < n and command_str[i + 1] == "\n":
                i += 2
                continue
            if i + 1 < n:
                if not stop_on_rparen:
                    out.append(command_str[i : i + 2])
                i += 2
                continue
            if not stop_on_rparen:
                out.append(ch)
            i += 1
            continue
        if in_double:
            if ch == "`":
                bt = _consume_backtick(command_str, i)
                if bt is not None:
                    if not stop_on_rparen:
                        subcommands.append(bt[0])
                        out.append("_bt_")
                    i = bt[1]
                    continue
            elif command_str[i : i + 2] == "$(":
                is_arith = command_str[i : i + 3] == "$(("
                sub = _scan_shell_span(
                    command_str,
                    i + (3 if is_arith else 2),
                    stop_on_rparen=True,
                    _init_arith=is_arith,
                    _depth=_depth + 1,
                )
                if sub is not None:
                    if not stop_on_rparen:
                        subcommands.append(sub[0])
                        out.append("_sub_")
                    i = sub[2]
                    continue
            elif command_str[i : i + 2] in ("${", "$["):
                expansion = _scan_expansion(command_str, i, in_double=True, _depth=_depth + 1)
                if expansion is not None:
                    if not stop_on_rparen:
                        subcommands.extend(expansion[1])
                        out.append(expansion[0])
                    i = expansion[2]
                    continue
            elif command_str[i : i + 2] == "$$":
                if not stop_on_rparen:
                    out.append("$$")
                i += 2
                continue
            if not stop_on_rparen:
                out.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            if not stop_on_rparen:
                out.append(ch)
            i += 1
        elif ch == '"':
            in_double = True
            if not stop_on_rparen:
                out.append(ch)
            i += 1
        elif ch == "`":
            bt = _consume_backtick(command_str, i)
            if bt is not None:
                if not stop_on_rparen:
                    subcommands.append(bt[0])
                    out.append("_bt_")
                i = bt[1]
            else:
                if not stop_on_rparen:
                    out.append(ch)
                i += 1
        elif command_str[i : i + 2] == "$(":
            is_arith = command_str[i : i + 3] == "$(("
            sub = _scan_shell_span(
                command_str,
                i + (3 if is_arith else 2),
                stop_on_rparen=True,
                _init_arith=is_arith,
                _depth=_depth + 1,
            )
            if sub is not None:
                if not stop_on_rparen:
                    subcommands.append(sub[0])
                    out.append("_sub_")
                i = sub[2]
            else:
                if not stop_on_rparen:
                    out.append(ch)
                i += 1
        elif command_str[i : i + 2] == "$$":
            if not stop_on_rparen:
                out.append("$$")
            i += 2
        elif command_str[i : i + 2] in ("${", "$[") and (
            expansion := _scan_expansion(command_str, i, in_double=False, _depth=_depth + 1)
        ):
            if not stop_on_rparen:
                subcommands.extend(expansion[1])
                out.append(expansion[0])
            i = expansion[2]
        elif arith_parens < 2 and command_str[i : i + 2] == "<<" and (i + 2 >= n or command_str[i + 2] != "<"):
            parsed = _parse_heredoc_delim(command_str, i)
            if parsed is not None:
                delim, strip_tabs, next_pos = parsed
                pending_heredocs.append((delim, strip_tabs))
                if not stop_on_rparen:
                    out.append(" ")
                i = next_pos
            else:
                if not stop_on_rparen:
                    out.append("<<")
                i += 2
        elif ch == "#" and (i == start or command_str[i - 1] in " \t\r\n;|&("):
            in_comment = True
            i += 1
        elif ch == "\n":
            if not stop_on_rparen:
                out.append(" ; ")
            i += 1
            if pending_heredocs:
                i = _consume_heredocs(command_str, i, pending_heredocs)
        elif arith_parens == 0 and command_str[i : i + 2] == "((":
            arith_parens = 2
            if stop_on_rparen:
                paren_depth += 2
            else:
                out.append("((")
            i += 2
        elif ch == "(":
            if arith_parens > 0:
                arith_parens += 1
            if stop_on_rparen:
                paren_depth += 1
            else:
                out.append("(")
            i += 1
        elif ch == ")":
            if arith_parens > 0:
                arith_parens -= 1
                if arith_parens == 1 and (i + 1 >= n or command_str[i + 1] != ")"):
                    arith_parens = 0
            if stop_on_rparen:
                paren_depth -= 1
                if paren_depth == 0:
                    ret = command_str[span_start : i + 1] if _init_arith else command_str[start:i]
                    return ret, [], i + 1
            else:
                out.append(")")
            i += 1
        else:
            if not stop_on_rparen:
                out.append(ch)
            i += 1
    if stop_on_rparen:
        return None
    return "".join(out), subcommands, n


def _prepare_shell_script(command_str: str) -> tuple[str, list[str]]:
    """Strip heredocs, normalize newlines/continuations, and extract subcommands."""
    scanned = _scan_shell_span(command_str, 0, stop_on_rparen=False)
    assert scanned is not None
    return scanned[0], scanned[1]


def _tokenize_shell_segments(script: str) -> list[list[str]]:
    try:
        lexer = shlex.shlex(script, posix=True, punctuation_chars=";&|()")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        tokens = script.split()
    segments: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        if tok and all(ch in _SHELL_PUNCT_CHARS for ch in tok):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def _unwrap_env_and_prefixes(tokens: list[str], base_env: Mapping[str, str]) -> tuple[list[str], dict[str, str]]:
    """Strip shell prefixes, leading ``VAR=VAL`` assignments, and ``env`` wrappers."""
    inline_env = dict(base_env)
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in ("{", "}") or tok in _SHELL_COMPOUND_KEYWORDS or tok in _SHELL_PREFIX_CMDS:
            idx += 1
            continue
        if tok == "nice":
            idx += 1
            if idx < len(tokens) and tokens[idx] == "-n":
                idx += 2
            elif idx < len(tokens) and tokens[idx].startswith("-n") and tokens[idx][2:].isdigit():
                idx += 1
            continue
        assign = _ENV_ASSIGN_RE.match(tok)
        if assign:
            key, val = tok.split("=", 1)
            inline_env[key] = val
            idx += 1
            continue
        if Path(tok).name == "env":
            idx += 1
            stop_opts = False
            while idx < len(tokens):
                etok = tokens[idx]
                if not stop_opts and etok == "--":
                    stop_opts = True
                    idx += 1
                    continue
                if not stop_opts and etok in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string"):
                    idx += 2
                    continue
                if not stop_opts and etok.startswith(("-", "--")) and (
                    etok in ("-i", "--ignore-environment", "-0", "--null", "-v", "--debug")
                    or etok.startswith(("--unset=", "--chdir=", "--split-string="))
                ):
                    idx += 1
                    continue
                if _ENV_ASSIGN_RE.match(etok):
                    key, val = etok.split("=", 1)
                    inline_env[key] = val
                    idx += 1
                    continue
                break
            continue
        break
    return tokens[idx:], inline_env


def _first_positional(
    args: list[str],
    *,
    value_flags: frozenset[str],
) -> tuple[str | None, int]:
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "--":
            return (args[idx + 1], idx + 1) if idx + 1 < len(args) else (None, idx)
        if tok in value_flags:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok, idx
    return None, len(args)


def _scan_prompt_cli(
    args: list[str],
    *,
    value_flags: frozenset[str],
    prompt_flags: tuple[str, ...],
    non_worker_subcommands: frozenset[str],
) -> tuple[bool, bool]:
    """Return ``(is_prompt_invocation, has_disable_slash_commands)`` for ``claude``/``agy``."""
    has_prompt = False
    has_disable_slash = False
    positionals: list[str] = []
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "--":
            break
        if tok in value_flags:
            idx += 2
            continue
        if tok in prompt_flags or any(tok.startswith(f"{flag}=") for flag in prompt_flags if flag.startswith("--")):
            has_prompt = True
        elif tok == "--disable-slash-commands":
            has_disable_slash = True
        elif not tok.startswith("-"):
            positionals.append(tok)
        idx += 1
    if not has_prompt and positionals and positionals[0] in non_worker_subcommands:
        return False, False
    return has_prompt, has_disable_slash


def _classify_command(
    tokens: list[str],
    env: Mapping[str, str],
    *,
    depth: int = 0,
) -> list[ShellAction]:
    if not tokens or depth > 3:
        return []
    rest_tokens, eff_env = _unwrap_env_and_prefixes(tokens, env)
    if not rest_tokens:
        return []
    cmd_base = Path(rest_tokens[0]).name
    args = rest_tokens[1:]

    # Unwrap sh -c / bash -lc / bash -o errexit -c -- "..."
    if cmd_base in _SHELL_WRAPPERS:
        i = 0
        has_c = False
        while i < len(args):
            tok = args[i]
            if tok == "--":
                i += 1
                break
            if tok in ("--rcfile", "--init-file"):
                i += 2
                continue
            if tok.startswith("--"):
                i += 1
                continue
            if tok.startswith("-") and len(tok) > 1:
                if "c" in tok[1:]:
                    has_c = True
                i += 2 if tok[-1] in ("o", "O") else 1
                continue
            if tok.startswith("+") and len(tok) > 1:
                i += 2 if tok[-1] in ("o", "O") else 1
                continue
            break
        if has_c and i < len(args):
            return parse_shell_actions(args[i], env=eff_env, _depth=depth + 1)
        return []

    # Unwrap python -m agroute ...
    if cmd_base.startswith("python") and re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", cmd_base):
        i = 0
        while i < len(args) and args[i].startswith("-") and args[i] != "-m":
            i += 1
        if i + 1 < len(args) and args[i] == "-m" and args[i + 1] == "agroute":
            cmd_base = "agroute"
            args = args[i + 2 :]

    if cmd_base in ("agr", "agroute"):
        sub, sub_idx = _first_positional(args, value_flags=frozenset({"--config", "--state-dir", "--now"}))
        if sub == "plan":
            return [ShellAction(kind="agr_plan", description="agr plan")]
        if sub == "exec":
            route_id, _ = _first_positional(args[sub_idx + 1 :], value_flags=_AGR_VALUE_FLAGS)
            return [ShellAction(kind="agr_exec", route_id=route_id, description="agr exec")]
        return []

    if cmd_base == "codex":
        sub, _ = _first_positional(args, value_flags=_CODEX_VALUE_FLAGS)
        if sub == "exec":
            return [ShellAction(kind="cli_worker", agent="codex", description="codex exec")]
        return []

    if cmd_base in ("claude", "agy"):
        is_claude = cmd_base == "claude"
        has_prompt, has_disable_slash = _scan_prompt_cli(
            args,
            value_flags=_CLAUDE_VALUE_FLAGS if is_claude else _AGY_VALUE_FLAGS,
            prompt_flags=("-p", "--print") if is_claude else ("-p", "--print", "--prompt"),
            non_worker_subcommands=(
                _CLAUDE_NON_WORKER_SUBCOMMANDS if is_claude else _AGY_NON_WORKER_SUBCOMMANDS
            ),
        )
        if has_prompt:
            is_stateless = (
                (not is_claude and has_disable_slash)
                or "/usage" in args
                or eff_env.get("AGREIN_STATELESS_BASELINE") == "1"
            )
            return [
                ShellAction(
                    kind="cli_worker",
                    agent=cmd_base,
                    stateless_baseline=is_stateless,
                    description=f"{cmd_base} -p",
                )
            ]
        return []

    return []


def parse_shell_actions(
    command_str: str,
    *,
    env: Mapping[str, str] | None = None,
    _depth: int = 0,
) -> list[ShellAction]:
    """Parse shell command string into delegation/routing actions."""
    if not command_str or not command_str.strip() or _depth > 3:
        return []
    env_map = os.environ if env is None else env
    prepared, backticks = _prepare_shell_script(command_str)
    actions: list[ShellAction] = []
    for segment in _tokenize_shell_segments(prepared):
        actions.extend(_classify_command(segment, env_map, depth=_depth))
    for sub in backticks:
        actions.extend(parse_shell_actions(sub, env=env_map, _depth=_depth + 1))
    return actions


# ---------------------------------------------------------------------------
# Event handlers
# ---------------------------------------------------------------------------


def _append_claude_env(
    env_map: Mapping[str, str],
    session_id: str,
    role: str,
    *,
    base_dir: Path,
) -> None:
    env_file = env_map.get("CLAUDE_ENV_FILE")
    if not env_file or not env_file.strip() or role not in ROLES:
        return
    if not _SAFE_ENV_SESSION_RE.fullmatch(session_id):
        return
    target = _resolve_hook_path(env_file.strip(), base_dir=base_dir)
    if target is None:
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(f"export AGREIN_SESSION_ID={session_id}\nexport AGREIN_ROLE={role}\n")
    except OSError:
        return


def managed_coord_summary(env: Mapping[str, str]) -> str | None:
    """Describe the ``agrein coord`` baton a managed TUI holds, or ``None`` when unmanaged."""
    if env.get("AGREIN_COORD_MANAGED") != "1":
        return None
    try:
        workstream = normalize_workstream(env.get("AGREIN_BATON_WORKSTREAM"))
        generation = normalize_generation(int(str(env.get("AGREIN_BATON_GENERATION", "")).strip()))
        baton_host = normalize_host(env.get("AGREIN_HOST"))
    except (AgReinError, ValueError):
        return None
    return (
        f"agrein coord: managed coordinator workstream={workstream} "
        f"generation={generation} host={baton_host}"
    )


def _session_start_output(
    host: str, summary: str, *, managed: str | None = None
) -> dict[str, object]:
    if managed is not None:
        summary = f"{summary}; {managed}"
    if host == "agy":
        return {"injectSteps": [{"systemMessage": {"systemMessage": summary}}]}
    output: dict[str, object] = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": summary,
        }
    }
    if host == "claude" and managed is not None:
        output["systemMessage"] = managed
    return output


def _match_dispatch_for_child(
    dispatches: list[dict[str, object]],
    *,
    target_host: str,
    route_id: str | None = None,
    worker_name: str | None = None,
    parent_sid: str | None = None,
) -> dict[str, object] | None:
    if route_id is not None:
        matches = [
            d
            for d in dispatches
            if d["status"] in ("admitted", "bound")
            and d["route_id"] == route_id
            and d["target_agent"] == target_host
            and (parent_sid is None or d["owner_session_id"] in (parent_sid, None))
        ]
        if len(matches) == 1:
            return matches[0]
    if worker_name is not None and parent_sid is not None:
        matches = [
            d
            for d in dispatches
            if d["status"] in ("admitted", "bound")
            and d["worker_name"] == worker_name
            and d["target_agent"] == target_host
            and d["owner_session_id"] == parent_sid
        ]
        if len(matches) == 1:
            return matches[0]
    if parent_sid is not None and route_id is None:
        matches = [
            d
            for d in dispatches
            if d["status"] == "admitted"
            and d["target_agent"] == target_host
            and d["owner_session_id"] == parent_sid
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def _register_child_from_dispatch(
    store: TopologyStore,
    config: Config,
    *,
    target_host: str,
    child_session_id: str,
    dispatch: Mapping[str, object],
    parent_session_id: str | None = None,
    route_id: str | None = None,
    worker_name: str | None = None,
    now: str | None = None,
) -> dict[str, object]:
    """Register a spawned child session inheriting role and ownership from *dispatch*."""
    eff_parent = parent_session_id or (
        str(dispatch["owner_session_id"]) if dispatch["owner_session_id"] else None
    )
    eff_route = route_id or (str(dispatch["route_id"]) if dispatch["route_id"] else None)
    eff_worker = worker_name or (str(dispatch["worker_name"]) if dispatch["worker_name"] else None)
    return store.register_session(
        host=target_host,
        session_id=child_session_id,
        role=str(dispatch["child_role"]),
        parent_session_id=eff_parent,
        route_id=eff_route,
        worker_name=eff_worker,
        epic=str(dispatch["epic"]) if dispatch["epic"] else None,
        ticket=str(dispatch["ticket"]) if dispatch["ticket"] else None,
        handoff=bool(dispatch["handoff"]),
        forbid_duplicate_ownership=config.policy.forbid_duplicate_ownership,
        now=now,
    )


def _handle_session_start(
    config: Config,
    store: TopologyStore,
    host: str,
    payload: Mapping[str, object],
    *,
    explicit_state_dir: bool,
    base_dir: Path,
    env: Mapping[str, str],
    now: str | None,
) -> dict[str, object]:
    sid = extract_session_id(payload)
    if sid is None:
        return {}

    existing = store.get_session(host=host, session_id=sid) if store.db_path.exists() else None
    session: dict[str, object] | None = None

    if existing is not None:
        if existing["status"] == "active":
            session = existing
        elif existing["role"] in ("leaf-worker", "reviewer"):
            # Terminal leaf/reviewer roles must never be promoted or re-locked on resume.
            session = existing
        elif existing["role"] == "workstream-coordinator":
            # A coordinator that handed off or released its baton stays released on resume.
            session = store.register_session(
                host=host,
                session_id=sid,
                role="workstream-coordinator",
                unless_baton_superseded=True,
                now=now,
            )
        else:
            try:
                session = store.register_session(
                    host=host,
                    session_id=sid,
                    role=str(existing["role"]),
                    parent_session_id=existing["parent_session_id"] if isinstance(existing["parent_session_id"], str) else None,
                    route_id=existing["route_id"] if isinstance(existing["route_id"], str) else None,
                    worker_name=existing["worker_name"] if isinstance(existing["worker_name"], str) else None,
                    epic=existing["epic"] if isinstance(existing["epic"], str) else None,
                    ticket=existing["ticket"] if isinstance(existing["ticket"], str) else None,
                    forbid_duplicate_ownership=config.policy.forbid_duplicate_ownership,
                    now=now,
                )
            except AgReinError:
                session = existing
    else:
        should_init = (
            config.roots.git_common_dir is not None
            or config.config_path is not None
            or config.roots.database_path.exists()
            or explicit_state_dir
        )
        if not should_init:
            return {}

        router_root = _resolve_router_state_root(config, env)
        snap = reconcile_dispatches_with_router(store, router_root, now=now) if store.db_path.exists() else None

        env_role = env.get("AGREIN_ROLE")
        env_route = env.get("AGREIN_ROUTE_ID")
        if env_role and env_role.strip():
            role = normalize_role(env_role, field="AGREIN_ROLE")
            epic = (
                normalize_ref(env["AGREIN_EPIC"], field="AGREIN_EPIC", repo_slug=store.roots.repo_slug)
                if env.get("AGREIN_EPIC")
                else None
            )
            ticket = (
                normalize_ref(env["AGREIN_TICKET"], field="AGREIN_TICKET", repo_slug=store.roots.repo_slug)
                if env.get("AGREIN_TICKET")
                else None
            )
            parent_sid = (
                normalize_identifier(env["AGREIN_PARENT_SESSION_ID"], field="AGREIN_PARENT_SESSION_ID")
                if env.get("AGREIN_PARENT_SESSION_ID")
                else None
            )
            route_id = (
                normalize_identifier(env_route, field="AGREIN_ROUTE_ID")
                if env_route and env_route.strip()
                else None
            )
            handoff = str(env.get("AGREIN_HANDOFF") or "").strip().lower() in ("1", "true")
            session = store.register_session(
                host=host,
                session_id=sid,
                role=role,
                parent_session_id=parent_sid,
                route_id=route_id,
                epic=epic,
                ticket=ticket,
                handoff=handoff,
                forbid_duplicate_ownership=config.policy.forbid_duplicate_ownership,
                now=now,
            )
        elif env_route and env_route.strip() and snap is not None:
            route_id = normalize_identifier(env_route, field="AGREIN_ROUTE_ID")
            dispatch = _match_dispatch_for_child(snap.dispatches, target_host=host, route_id=route_id)
            if dispatch is not None:
                session = _register_child_from_dispatch(
                    store,
                    config,
                    target_host=host,
                    child_session_id=sid,
                    dispatch=dispatch,
                    route_id=route_id,
                    now=now,
                )

        if session is None and host == "agy":
            agy_state = _resolve_agy_state_dir(payload, env, base_dir=base_dir)
            if agy_state is not None:
                parent_sid, worker_name, found_route, is_child = _find_agy_child_info(
                    agy_state, sid, payload, base_dir=base_dir
                )
                dispatch = (
                    _match_dispatch_for_child(
                        snap.dispatches,
                        target_host="agy",
                        route_id=found_route,
                        worker_name=worker_name,
                        parent_sid=parent_sid,
                    )
                    if snap is not None
                    else None
                )
                if dispatch is not None:
                    session = _register_child_from_dispatch(
                        store,
                        config,
                        target_host="agy",
                        child_session_id=sid,
                        dispatch=dispatch,
                        parent_session_id=parent_sid,
                        route_id=found_route,
                        worker_name=worker_name,
                        now=now,
                    )
                elif is_child:
                    return {}

        if session is None:
            session = store.register_session(
                host=host,
                session_id=sid,
                role="workstream-coordinator",
                now=now,
            )

    assert session is not None
    if host in ("claude", "codex"):
        _append_claude_env(env, sid, str(session["role"]), base_dir=base_dir)
    return _session_start_output(
        host, format_topology_summary(session), managed=managed_coord_summary(env)
    )


def _handle_pre_invocation(
    store: TopologyStore,
    host: str,
    payload: Mapping[str, object],
    *,
    base_dir: Path,
) -> dict[str, object]:
    if host != "agy":
        return {}
    inv_num = payload.get("invocationNum", 0)
    if type(inv_num) is not int or inv_num != 0:
        return {}
    sid = extract_session_id(payload)
    if sid is None or not store.db_path.exists():
        return {}
    session = store.get_session(host="agy", session_id=sid)
    if session is None:
        return {}

    digest_input = json.dumps(
        [
            sid,
            session["role"],
            session["status"],
            session["epic"],
            session["ticket"],
            session["route_id"],
        ],
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(digest_input).hexdigest()

    raw_steps = payload.get("initialNumSteps")
    initial_steps = raw_steps if type(raw_steps) is int and raw_steps >= 0 else None

    raw_art = payload.get("artifactDirectoryPath")
    if isinstance(raw_art, str) and raw_art.strip():
        art_dir = _resolve_hook_path(raw_art.strip(), base_dir=base_dir)
        if art_dir is None:
            return {}
        state_path = art_dir / "scratch" / ".agrein_hook_state.json"
        if _safe_non_symlink_path(state_path) is None:
            return {}
        prior = _read_json_dict(state_path)
        last_steps = (
            prior.get("last_initial_num_steps")
            if isinstance(prior, dict) and type(prior.get("last_initial_num_steps")) is int
            else None
        )
        should_inject = (
            prior is None
            or prior.get("session_id") != sid
            or prior.get("digest") != digest
            or (
                initial_steps is not None
                and last_steps is not None
                and ((initial_steps <= 2 and last_steps > 2) or initial_steps < last_steps)
            )
        )
        persisted_steps = initial_steps if initial_steps is not None else last_steps
        new_state = {
            "session_id": sid,
            "digest": digest,
            "last_initial_num_steps": persisted_steps,
        }
        if prior != new_state:
            try:
                atomic_write(state_path, json.dumps(new_state, indent=2, sort_keys=True) + "\n", label="hook")
            except (AgReinError, OSError):
                return {}
        if not should_inject:
            return {}

    return {
        "injectSteps": [{"systemMessage": {"systemMessage": format_topology_summary(session)}}],
        "terminationBehavior": "",
    }


def _deny_pre_tool(host: str, reason: str) -> dict[str, object]:
    if host == "agy":
        return {"decision": "deny", "reason": reason}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _native_target_host(tool_name: str, tool_args: Mapping[str, object]) -> str | None:
    if tool_name == "swarm":
        if str(tool_args.get("action") or "").strip().lower() == "add":
            return "agy"
        return None
    if tool_name == "invoke_subagent":
        return "agy"
    if tool_name == "Agent":
        return "claude"
    if tool_name == "spawn_agent":
        return "codex"
    return None


def _match_exec_route(dispatches: list[dict[str, object]], route_arg: str | None) -> dict[str, object] | None:
    if not route_arg:
        return None
    open_dispatches = [d for d in dispatches if d["status"] in ("admitted", "bound") and d["route_id"]]
    exact = [d for d in open_dispatches if d["route_id"] == route_arg]
    if exact:
        return exact[0]
    if len(route_arg) >= 6:
        prefixed = [d for d in open_dispatches if str(d["route_id"]).startswith(route_arg)]
        if len(prefixed) == 1:
            return prefixed[0]
    return None


def _candidate_dispatches_for_subagent(
    snap: TopologySnapshot,
    *,
    host: str,
    parent_sid: str | None,
) -> list[dict[str, object]]:
    """Admissions a tokenless subagent may bind: owned by its parent or a child coordinator.

    An ownerless admission is never a candidate; only its route token links it to a subagent.
    """
    admitted = [
        d for d in snap.dispatches if d["status"] == "admitted" and d["target_agent"] == host
    ]
    if not admitted:
        return []
    if parent_sid is not None:
        exact_parent = [d for d in admitted if d["owner_session_id"] == parent_sid]
        if exact_parent:
            return exact_parent
        child_coords = {
            str(s["session_id"])
            for s in snap.active_sessions()
            if s["host"] == host
            and s["parent_session_id"] == parent_sid
            and s["role"] not in ("leaf-worker", "reviewer")
        }
        if child_coords:
            via_child_coord = [d for d in admitted if d["owner_session_id"] in child_coords]
            if via_child_coord:
                return via_child_coord
    return []


def _dispatch_for_subagent_route(
    snap: TopologySnapshot,
    *,
    host: str,
    parent_sid: str | None,
    route_id: str,
) -> dict[str, object] | None:
    """Match *route_id* among admissions owned by the parent or its active coordinator subtree."""
    owners: set[str] = set() if parent_sid is None else {parent_sid}
    while True:
        children = {
            str(s["session_id"])
            for s in snap.active_sessions()
            if s["host"] == host
            and s["parent_session_id"] in owners
            and s["role"] not in ("leaf-worker", "reviewer")
        }
        if children <= owners:
            break
        owners |= children
    pool = [
        d
        for d in snap.dispatches
        if d["status"] == "admitted"
        and (d["owner_session_id"] in owners or (d["owner_session_id"] is None and d["host_agent"] == host))
    ]
    return _match_dispatch_for_child(pool, target_host=host, route_id=route_id)


def _resolve_subagent_session(
    config: Config,
    store: TopologyStore,
    *,
    host: str,
    subagent_sid: str,
    parent_sid: str | None,
    payload: Mapping[str, object],
    base_dir: Path,
    env: Mapping[str, str],
    now: str | None,
) -> tuple[dict[str, object] | None, TopologySnapshot | None, dict[str, object] | None]:
    """Look up an active subagent session, or pre-bind it to the admitted dispatch it belongs to.

    A route token in the subagent's own initial prompt selects the dispatch exactly. Without
    a transcript, only a unique candidate binds; a readable prompt without a token binds only
    a unique candidate that has no route id yet. An untrusted transcript binds nothing.
    Anything else stays unresolved.

    Returns ``(session, snapshot, identified)``. *identified* is the dispatch a token matched
    exactly when the session could not be registered for it (e.g. its ticket is still owned
    by the worker it replaces): the caller's role is known even though it owns nothing.
    """
    if not store.db_path.exists():
        return None, None, None
    existing = store.get_session(host=host, session_id=subagent_sid)
    if existing is not None:
        return existing, None, None
    router_root = _resolve_router_state_root(config, env)
    snap = reconcile_dispatches_with_router(store, router_root, now=now)
    if not any(d["status"] == "admitted" and d["target_agent"] == host for d in snap.dispatches):
        return None, snap, None

    try:
        route_ids = _read_subagent_prompt_route_ids(
            host, payload, subagent_sid=subagent_sid, base_dir=base_dir
        )
    except _UntrustedTranscript:
        return None, snap, None
    dispatch: dict[str, object] | None = None
    if route_ids:
        if len(route_ids) == 1:
            dispatch = _dispatch_for_subagent_route(
                snap, host=host, parent_sid=parent_sid, route_id=next(iter(route_ids))
            )
    else:
        candidates = _candidate_dispatches_for_subagent(snap, host=host, parent_sid=parent_sid)
        if len(candidates) == 1 and (route_ids is None or not candidates[0]["route_id"]):
            dispatch = candidates[0]
    if dispatch is None:
        return None, snap, None

    eff_parent = str(dispatch["owner_session_id"]) if dispatch["owner_session_id"] else parent_sid
    try:
        if dispatch["owner_session_id"] is None and eff_parent is not None:
            store.bind_dispatch(int(dispatch["dispatch_id"]), owner_session_id=eff_parent, now=now)
        registered = _register_child_from_dispatch(
            store,
            config,
            target_host=host,
            child_session_id=subagent_sid,
            dispatch=dispatch,
            parent_session_id=eff_parent,
            now=now,
        )
    except AgReinError:
        return None, snap, dispatch if route_ids else None
    return registered, None, None


def _handle_pre_tool(
    config: Config,
    store: TopologyStore,
    host: str,
    payload: Mapping[str, object],
    *,
    base_dir: Path,
    env: Mapping[str, str],
    now: str | None,
) -> dict[str, object]:
    tool_name, tool_args, _ = _extract_tool_context(payload)
    native_target = _native_target_host(tool_name, tool_args)
    shell_actions: list[ShellAction] = []
    if native_target is None and tool_name in ("run_command", "Bash"):
        raw_cmd = tool_args.get("CommandLine") if "CommandLine" in tool_args else tool_args.get("command")
        if isinstance(raw_cmd, str) and raw_cmd.strip():
            shell_actions = parse_shell_actions(raw_cmd, env=env)

    sid, parent_sid, is_subagent = _extract_tool_actor(payload)
    snap: TopologySnapshot | None = None
    session: dict[str, object] | None = None
    identified: dict[str, object] | None = None
    if is_subagent and sid is not None:
        session, snap, identified = _resolve_subagent_session(
            config,
            store,
            host=host,
            subagent_sid=sid,
            parent_sid=parent_sid,
            payload=payload,
            base_dir=base_dir,
            env=env,
            now=now,
        )

    if native_target is None and not shell_actions:
        return {}

    if not is_subagent:
        session = store.get_session(host=host, session_id=sid) if (sid and store.db_path.exists()) else None

    caller_role: str | None
    if session is not None:
        caller_role = str(session["role"])
        caller_ticket = str(session["ticket"]) if session["ticket"] else None
    elif identified is not None:
        caller_role = str(identified["child_role"])
        caller_ticket = str(identified["ticket"]) if identified["ticket"] else None
    elif is_subagent:
        raw_role = env.get("AGREIN_ROLE")
        raw_env_sid = (env.get("AGREIN_SESSION_ID") or "").strip()
        env_sub_role: str | None = None
        if raw_role and raw_role.strip() and (not raw_env_sid or raw_env_sid == sid):
            cand_role = normalize_role(raw_role, field="AGREIN_ROLE")
            if cand_role != "workstream-coordinator":
                env_sub_role = cand_role
        # An unresolved subagent has no role: never guess one, so only Rule B can gate it.
        caller_role = env_sub_role
        raw_ticket = env.get("AGREIN_TICKET")
        caller_ticket = (
            normalize_ref(raw_ticket, field="AGREIN_TICKET", repo_slug=store.roots.repo_slug)
            if env_sub_role is not None and raw_ticket and raw_ticket.strip()
            else None
        )
    else:
        raw_role = env.get("AGREIN_ROLE")
        caller_role = normalize_role(raw_role, field="AGREIN_ROLE") if raw_role and raw_role.strip() else "workstream-coordinator"
        raw_ticket = env.get("AGREIN_TICKET")
        caller_ticket = (
            normalize_ref(raw_ticket, field="AGREIN_TICKET", repo_slug=store.roots.repo_slug)
            if raw_ticket and raw_ticket.strip()
            else None
        )

    # Rule A: leaf-worker and reviewer sessions never delegate.
    if caller_role in ("leaf-worker", "reviewer"):
        sid_disp = sid or "<unknown>"
        ticket_note = f" (ticket {caller_ticket})" if caller_ticket else ""
        action_desc = tool_name if native_target is not None else shell_actions[0].description
        return _deny_pre_tool(
            host,
            f"agrein pre-tool: session '{sid_disp}' has role '{caller_role}'{ticket_note} "
            f"and cannot delegate workers or run '{action_desc}'; execute your assigned task "
            "directly under ticket-delivery without recursive delegation or hand back to your coordinator.",
        )

    # Rule B: optional [policy] require_routed_spawns for coordinators.
    if not config.policy.require_routed_spawns:
        return {}

    router_root = _resolve_router_state_root(config, env)

    def get_snapshot() -> TopologySnapshot:
        nonlocal snap
        if snap is None:
            snap = reconcile_dispatches_with_router(store, router_root, now=now)
        return snap

    if native_target is not None:
        current = get_snapshot()
        tokens = _extract_route_tokens(tool_args)
        if len(tokens) > 1:
            return _deny_pre_tool(
                host,
                "agrein pre-tool: [policy] require_routed_spawns = true found multiple conflicting "
                "route tokens; include a single `agroute-route: route-<id>` token from "
                "`agr plan --meta role=<epic-coordinator|leaf-worker|reviewer> ...`.",
            )
        if len(tokens) == 1:
            rid = next(iter(tokens))
            matched = [
                d
                for d in current.dispatches
                if d["status"] == "admitted"
                and d["route_id"] == rid
                and d["target_agent"] == native_target
                and (sid is None or d["owner_session_id"] in (sid, None))
            ]
            if not matched:
                return _deny_pre_tool(
                    host,
                    f"agrein pre-tool: [policy] require_routed_spawns = true refused {tool_name} "
                    f"because route {rid} has no admitted dispatch for target '{native_target}'; "
                    "route first via `agr plan --meta role=<epic-coordinator|leaf-worker|reviewer> ...`.",
                )
            return {}

        unlinked = [
            d
            for d in current.dispatches
            if d["status"] == "admitted"
            and d["host_agent"] == host
            and d["target_agent"] == native_target
            and (d["owner_session_id"] == sid if sid is not None else d["owner_session_id"] is None)
        ]
        if len(unlinked) == 1:
            return {}
        if len(unlinked) > 1:
            return _deny_pre_tool(
                host,
                f"agrein pre-tool: [policy] require_routed_spawns = true found {len(unlinked)} "
                f"admitted dispatches for target '{native_target}'; disambiguate with an explicit "
                "`agroute-route: route-<id>` token (or `name=\"route-<id>\"` for swarm).",
            )
        return _deny_pre_tool(
            host,
            f"agrein pre-tool: [policy] require_routed_spawns = true blocks unrouted {tool_name}; "
            "route first via `agr candidates` -> `howhard` -> "
            "`agr plan --meta role=<epic-coordinator|leaf-worker|reviewer> ...`.",
        )

    for action in shell_actions:
        if action.kind == "agr_plan":
            continue
        if action.kind == "cli_worker":
            if action.stateless_baseline:
                continue
            return _deny_pre_tool(
                host,
                f"agrein pre-tool: [policy] require_routed_spawns = true blocks unrouted CLI "
                f"worker `{action.description}`; route via `agr candidates` -> `howhard` -> "
                "`agr plan --meta role=<epic-coordinator|leaf-worker|reviewer> ...` and run via "
                "`agr exec <route_id> -- ...`.",
            )
        if action.kind == "agr_exec":
            current = get_snapshot()
            if _match_exec_route(current.dispatches, action.route_id) is None:
                rid_disp = action.route_id or "<missing>"
                return _deny_pre_tool(
                    host,
                    f"agrein pre-tool: [policy] require_routed_spawns = true refused `agr exec "
                    f"{rid_disp}` without an admitted dispatch in topology state; run "
                    "`agr candidates` -> `howhard` -> "
                    "`agr plan --meta role=<epic-coordinator|leaf-worker|reviewer> ...` first.",
                )
    return {}


def _release_matching_sessions(
    store: TopologyStore,
    snap: TopologySnapshot,
    *,
    host: str,
    session_ids: set[str] | None = None,
    worker_name: str | None = None,
    parent_sid: str | None = None,
    route_id: str | None = None,
    now: str | None = None,
) -> bool:
    released_any = False
    for sess in snap.active_sessions():
        if sess["host"] != host:
            continue
        if parent_sid is not None and sess["parent_session_id"] not in (parent_sid, None):
            continue
        if session_ids is not None and sess["session_id"] not in session_ids:
            continue
        if worker_name is not None and sess["worker_name"] != worker_name:
            continue
        if route_id is not None and sess["route_id"] != route_id:
            continue
        store.release_session(host=host, session_id=str(sess["session_id"]), status="released", now=now)
        released_any = True
    return released_any


def _handle_post_tool(
    config: Config,
    store: TopologyStore,
    host: str,
    payload: Mapping[str, object],
    *,
    base_dir: Path,
    env: Mapping[str, str],
    now: str | None,
) -> dict[str, object]:
    tool_name, tool_args, has_error = _extract_tool_context(payload)
    if has_error or not store.db_path.exists():
        return {}

    sid, parent_sid, is_subagent = _extract_tool_actor(payload)
    if is_subagent and sid is not None:
        _resolve_subagent_session(
            config,
            store,
            host=host,
            subagent_sid=sid,
            parent_sid=parent_sid,
            payload=payload,
            base_dir=base_dir,
            env=env,
            now=now,
        )
    raw_result = payload.get("toolResult") if payload.get("toolResult") is not None else payload.get("tool_response")
    result_dicts = _extract_json_dicts(raw_result)
    result_dict = result_dicts[0] if result_dicts else {}

    # 4c. Child termination / kill releases active child sessions and dispatches.
    if tool_name == "swarm":
        action = str(tool_args.get("action") or "").strip().lower()
        if action == "kill":
            worker_name = str(tool_args.get("name") or "").strip()
            if worker_name:
                snap = store.snapshot()
                _release_matching_sessions(
                    store, snap, host="agy", worker_name=worker_name, parent_sid=sid, now=now
                )
                store.release_worker_dispatches(worker_name=worker_name, parent_session_id=sid, now=now)
            return {}
    elif tool_name == "manage_subagents":
        action = str(tool_args.get("Action") or tool_args.get("action") or "").strip().lower()
        if action in ("kill", "kill_all"):
            snap = store.snapshot()
            if action == "kill":
                raw_ids = tool_args.get("ConversationIds") or tool_args.get("conversationIds") or []
                ids = {v.strip() for v in raw_ids if isinstance(v, str) and v.strip()} if isinstance(raw_ids, list) else set()
                if ids:
                    _release_matching_sessions(store, snap, host="agy", session_ids=ids, parent_sid=sid, now=now)
            elif sid is not None:
                for sess in snap.active_sessions():
                    if sess["host"] == "agy" and sess["parent_session_id"] == sid:
                        store.release_session(host="agy", session_id=str(sess["session_id"]), status="released", now=now)
            return {}
    elif tool_name == "TaskStop":
        task_id = _first_nonempty_str(tool_args, ("task_id", "taskId")) or _first_nonempty_str(
            result_dict, ("task_id", "taskId")
        )
        if task_id:
            snap = store.snapshot()
            _release_matching_sessions(store, snap, host="claude", session_ids={task_id}, parent_sid=sid, now=now)
        return {}
    elif tool_name == "close_agent":
        closed_id = _first_nonempty_str(tool_args, ("id", "agent_id", "agentId", "target", "subagent_id")) or _first_nonempty_str(
            result_dict, ("agent_id", "agentId", "id", "target")
        )
        tokens = _extract_route_tokens(tool_args)
        token_rid = next(iter(tokens)) if len(tokens) == 1 else None
        snap = store.snapshot()
        if closed_id:
            _release_matching_sessions(store, snap, host="codex", session_ids={closed_id}, parent_sid=sid, now=now)
        elif token_rid:
            _release_matching_sessions(store, snap, host="codex", route_id=token_rid, parent_sid=sid, now=now)
            store.release_worker_dispatches(route_id=token_rid, parent_session_id=sid, now=now)
        return {}

    router_root = _resolve_router_state_root(config, env)
    snap = reconcile_dispatches_with_router(store, router_root, now=now)

    # 4a & 4b-cli: shell command (`run_command` / `Bash`)
    if tool_name in ("run_command", "Bash"):
        raw_cmd = tool_args.get("CommandLine") if "CommandLine" in tool_args else tool_args.get("command")
        cmd_str = raw_cmd if isinstance(raw_cmd, str) else ""
        if not cmd_str.strip():
            return {}
        actions = parse_shell_actions(cmd_str, env=env)
        for action in actions:
            if action.kind == "agr_plan":
                bound = False
                for obj in result_dicts:
                    rid = obj.get("route_id")
                    dec_id = obj.get("decision_id")
                    if isinstance(rid, str) and _ROUTE_ID_EXACT_RE.fullmatch(rid.strip()):
                        rid_clean = rid.strip()
                        if isinstance(dec_id, str) and dec_id.strip():
                            matches = [
                                d
                                for d in snap.dispatches
                                if d["status"] == "admitted"
                                and d["decision_id"] == dec_id.strip()
                                and d["host_agent"] == host
                                and (sid is None or d["owner_session_id"] in (sid, None))
                            ]
                            if len(matches) == 1:
                                store.bind_dispatch(
                                    int(matches[0]["dispatch_id"]),
                                    route_id=rid_clean,
                                    owner_session_id=sid,
                                    now=now,
                                )
                                bound = True
                if not bound:
                    input_ids = set(_ROUTE_ID_ANY_RE.findall(cmd_str))
                    haystack = json.dumps(raw_result, default=str) if raw_result is not None else ""
                    created = set(_ROUTE_ID_ANY_RE.findall(haystack)) - input_ids
                    if len(created) == 1:
                        rid_clean = next(iter(created))
                        unbound = [
                            d
                            for d in snap.dispatches
                            if d["status"] == "admitted"
                            and d["route_id"] is None
                            and d["host_agent"] == host
                            and (d["owner_session_id"] == sid if sid is not None else d["owner_session_id"] is None)
                        ]
                        if len(unbound) == 1:
                            store.bind_dispatch(
                                int(unbound[0]["dispatch_id"]),
                                route_id=rid_clean,
                                owner_session_id=sid,
                                now=now,
                            )
                snap = store.snapshot()
            elif action.kind == "agr_exec" and action.route_id:
                if _ROUTE_ID_EXACT_RE.fullmatch(action.route_id):
                    existing = [d for d in snap.dispatches if d["route_id"] == action.route_id]
                    if not existing and sid is not None:
                        unbound = [
                            d
                            for d in snap.dispatches
                            if d["status"] == "admitted"
                            and d["route_id"] is None
                            and d["host_agent"] == host
                            and d["owner_session_id"] == sid
                        ]
                        if len(unbound) == 1:
                            # Keep status='admitted' so router close/stale events retire CLI claims cleanly.
                            store.bind_dispatch(int(unbound[0]["dispatch_id"]), route_id=action.route_id, now=now)
        return {}

    # 4b-native: swarm add, invoke_subagent, Agent, spawn_agent
    target_host = _native_target_host(tool_name, tool_args)
    if target_host is None:
        return {}

    tokens = _extract_route_tokens(tool_args)
    if len(tokens) > 1:
        return {}
    token_rid = next(iter(tokens)) if len(tokens) == 1 else None
    dispatch = _match_dispatch_for_child(
        snap.dispatches,
        target_host=target_host,
        route_id=token_rid,
        parent_sid=sid,
    )
    if (
        tool_name in ("Agent", "spawn_agent")
        and token_rid is None
        and dispatch is not None
        and dispatch["route_id"]
        and not config.policy.require_routed_spawns
    ):
        # A tokenless spawn is ad-hoc and must not take or release a routed dispatch. Under
        # require_routed_spawns, pre-tool already admitted it as the lone dispatch's spawn.
        dispatch = None

    if tool_name == "Agent":
        agent_id = _first_nonempty_str(result_dict, ("agentId", "agent_id"))
        if agent_id is not None and agent_id != sid:
            if dispatch is not None:
                eff_route = str(dispatch["route_id"]) if dispatch["route_id"] else token_rid
                if dispatch["owner_session_id"] is None and sid is not None:
                    store.bind_dispatch(int(dispatch["dispatch_id"]), owner_session_id=sid, now=now)
                _register_child_from_dispatch(
                    store,
                    config,
                    target_host="claude",
                    child_session_id=agent_id,
                    dispatch=dispatch,
                    parent_session_id=sid,
                    route_id=eff_route,
                    now=now,
                )
                if result_dict.get("status") == "completed":
                    store.release_session(host="claude", session_id=agent_id, status="completed", now=now)
            elif result_dict.get("status") == "completed":
                existing_child = snap.session("claude", agent_id)
                if existing_child is not None and existing_child["status"] == "active":
                    store.release_session(host="claude", session_id=agent_id, status="completed", now=now)
        return {}

    if tool_name == "spawn_agent":
        child_id = _first_nonempty_str(result_dict, ("agent_id", "agentId", "id", "task_name"))
        if child_id is not None and child_id != sid:
            task_name = _first_nonempty_str(result_dict, ("task_name",))
            wname = task_name if task_name and task_name != child_id else None
            if dispatch is not None:
                eff_route = str(dispatch["route_id"]) if dispatch["route_id"] else token_rid
                if dispatch["owner_session_id"] is None and sid is not None:
                    store.bind_dispatch(int(dispatch["dispatch_id"]), owner_session_id=sid, now=now)
                _register_child_from_dispatch(
                    store,
                    config,
                    target_host="codex",
                    child_session_id=child_id,
                    dispatch=dispatch,
                    parent_session_id=sid,
                    route_id=eff_route,
                    worker_name=wname,
                    now=now,
                )
            elif wname is not None:
                existing_child = snap.session("codex", child_id)
                if existing_child is not None and existing_child["status"] == "active" and not existing_child["worker_name"]:
                    store.register_session(
                        host="codex",
                        session_id=child_id,
                        role=str(existing_child["role"]),
                        parent_session_id=str(existing_child["parent_session_id"]) if existing_child["parent_session_id"] else sid,
                        route_id=str(existing_child["route_id"]) if existing_child["route_id"] else None,
                        worker_name=wname,
                        epic=str(existing_child["epic"]) if existing_child["epic"] else None,
                        ticket=str(existing_child["ticket"]) if existing_child["ticket"] else None,
                        forbid_duplicate_ownership=config.policy.forbid_duplicate_ownership,
                        now=now,
                    )
        return {}

    if dispatch is None:
        return {}

    if dispatch["owner_session_id"] is None and sid is not None:
        store.bind_dispatch(int(dispatch["dispatch_id"]), owner_session_id=sid, now=now)
    eff_route = str(dispatch["route_id"]) if dispatch["route_id"] else token_rid

    if tool_name == "swarm":
        raw_name = tool_args.get("name")
        worker_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
        child_cid = _first_nonempty_str(result_dict, ("conversation_id", "conversationId"))
        if child_cid is None and sid is not None and worker_name is not None:
            agy_state = _resolve_agy_state_dir(payload, env, base_dir=base_dir)
            if agy_state is not None:
                child_cid = _read_agy_swarm_members(agy_state, sid).get(worker_name)
        if child_cid is not None and child_cid != sid:
            _register_child_from_dispatch(
                store,
                config,
                target_host="agy",
                child_session_id=child_cid,
                dispatch=dispatch,
                parent_session_id=sid,
                route_id=eff_route,
                worker_name=worker_name,
                now=now,
            )
        elif worker_name is not None:
            store.bind_dispatch(
                int(dispatch["dispatch_id"]),
                route_id=eff_route,
                worker_name=worker_name,
                status="bound",
                now=now,
            )
        return {}

    if tool_name == "invoke_subagent":
        child_cid = _first_nonempty_str(result_dict, ("conversationId", "conversation_id"))
        if child_cid is None and raw_result is not None:
            haystack = json.dumps(raw_result, default=str) if not isinstance(raw_result, str) else raw_result
            match = _CONVERSATION_ID_RE.search(haystack)
            if match:
                child_cid = match.group(1).strip()
        if child_cid is None and sid is not None:
            agy_state = _resolve_agy_state_dir(payload, env, base_dir=base_dir)
            if agy_state is not None:
                child_cid = _find_agy_invoke_subagent_child(agy_state, sid, eff_route)
        if child_cid is not None and child_cid != sid:
            _register_child_from_dispatch(
                store,
                config,
                target_host="agy",
                child_session_id=child_cid,
                dispatch=dispatch,
                parent_session_id=sid,
                route_id=eff_route,
                now=now,
            )
        return {}

    return {}


def _handle_session_end(
    store: TopologyStore,
    host: str,
    payload: Mapping[str, object],
    *,
    now: str | None,
) -> dict[str, object]:
    # A payload scoped to a subagent ends that subagent's subtree, not the root's.
    sid, _, _ = _extract_tool_actor(payload)
    if sid is None or not store.db_path.exists():
        return {}
    store.end_session(host=host, session_id=sid, now=now)
    return {}


def run_hook(
    event: str,
    raw_stdin: str,
    *,
    host: str | None = None,
    config_path: Path | str | None = None,
    state_dir: Path | str | None = None,
    now: str | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Process one host lifecycle hook event; fail open (``{}``) on non-policy errors."""
    if event not in HOOK_EVENTS:
        return {}
    env_map = os.environ if env is None else env
    caller_cwd = cwd if cwd is not None else Path.cwd()
    try:
        if raw_stdin and raw_stdin.strip():
            payload = json.loads(raw_stdin)
            if not isinstance(payload, dict):
                return {}
        else:
            payload = {}

        start_dir = choose_hook_start_dir(
            payload, cwd=caller_cwd, config_path=config_path, state_dir=state_dir
        )
        config = load_config(
            start_dir=start_dir,
            config_path=config_path,
            state_dir=state_dir,
            env=env_map,
        )
        store = TopologyStore(config.roots)
        eff_host = infer_host(host, payload, env=env_map, store=store)
        explicit_state_dir = state_dir is not None or bool((env_map.get("AGREIN_STATE_DIR") or "").strip())

        if event == "session-start":
            return _handle_session_start(
                config,
                store,
                eff_host,
                payload,
                explicit_state_dir=explicit_state_dir,
                base_dir=start_dir,
                env=env_map,
                now=now,
            )
        if event == "pre-invocation":
            return _handle_pre_invocation(store, eff_host, payload, base_dir=start_dir)
        if event == "pre-tool":
            return _handle_pre_tool(
                config, store, eff_host, payload, base_dir=start_dir, env=env_map, now=now
            )
        if event == "post-tool":
            return _handle_post_tool(
                config, store, eff_host, payload, base_dir=start_dir, env=env_map, now=now
            )
        if event == "stop":
            return {}
        if event == "session-end":
            return _handle_session_end(store, eff_host, payload, now=now)
        return {}
    except Exception:
        return {}


__all__ = [
    "HOOK_EVENTS",
    "ShellAction",
    "choose_hook_start_dir",
    "extract_caller_agent_id",
    "extract_session_id",
    "format_topology_summary",
    "infer_host",
    "parse_shell_actions",
    "run_hook",
]
