"""Errors, canonical enums, and strict input normalization for agrein."""

from datetime import datetime, timezone
import re

ROLES: tuple[str, ...] = (
    "workstream-coordinator",
    "epic-coordinator",
    "leaf-worker",
    "reviewer",
)
DELEGATED_ROLES: tuple[str, ...] = (
    "epic-coordinator",
    "leaf-worker",
    "reviewer",
)
HOSTS: tuple[str, ...] = ("codex", "claude", "agy")
SESSION_STATUSES: tuple[str, ...] = ("active", "released", "completed")
DISPATCH_STATUSES: tuple[str, ...] = ("admitted", "bound", "released")
DEFAULT_WORKSTREAM = "default"
BATON_STATUSES: tuple[str, ...] = ("pending_launch", "active", "released")
BATON_LAUNCH_MODES: tuple[str, ...] = ("interactive", "claude-bg", "agy-ls", "codex-queue")
HANDOFF_TRIGGERS: tuple[str, ...] = ("start", "manual", "low-credit", "attach-override")
CLAUDE_LAUNCH_MODES: tuple[str, ...] = ("bg", "interactive")

_PROFILE_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_DIGITS_RE = re.compile(r"^[0-9]+$")


class AgReinError(Exception):
    """Raised when configuration, state, topology, or CLI input fails validation."""


def has_control_chars(text: str) -> bool:
    """Return True if *text* contains ASCII control characters."""
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def normalize_role(
    value: object,
    *,
    allow_workstream: bool = True,
    field: str = "role",
) -> str:
    """Normalize a role name (accepting underscore aliases) to canonical hyphen form."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a string role name")
    normalized = value.strip().lower().replace("_", "-")
    allowed = ROLES if allow_workstream else DELEGATED_ROLES
    if normalized not in allowed:
        choices = ", ".join(allowed)
        raise AgReinError(f"{field}: invalid role {value!r} (expected one of: {choices})")
    return normalized


def normalize_host(value: object, *, field: str = "host") -> str:
    """Validate and normalize a canonical host identifier."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a string host name")
    normalized = value.strip().lower()
    if normalized not in HOSTS:
        choices = ", ".join(HOSTS)
        raise AgReinError(f"{field}: invalid host {value!r} (expected one of: {choices})")
    return normalized


def normalize_ref(value: object, *, field: str = "reference", repo_slug: str | None = None) -> str:
    """Normalize an epic or ticket reference consistently across commands.

    Bare digits (e.g. ``"123"``) normalize to ``"#123"``. Qualified references
    such as ``"#123"``, ``"owner/repo#123"``, or ``"PROJ-42"`` are trimmed and
    preserved. Empty values, internal whitespace, control characters, and
    trailing empty hashes are rejected.
    """
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a non-empty reference string")
    text = value.strip()
    if not text or len(text) > 256:
        raise AgReinError(f"{field}: expected a non-empty reference string (<= 256 chars)")
    if has_control_chars(text) or any(ch.isspace() for ch in text):
        raise AgReinError(f"{field}: reference {value!r} must not contain whitespace or control characters")
    if text == "#" or text.endswith("#"):
        raise AgReinError(f"{field}: incomplete reference {value!r}")
    if _DIGITS_RE.fullmatch(text):
        return f"#{int(text)}"
    github_ref = re.fullmatch(r"(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#([0-9]+)", text)
    if github_ref:
        slug, number = github_ref.groups()
        prefix = slug.lower() if slug else ""
        if repo_slug is not None and prefix == repo_slug.lower():
            prefix = ""
        return f"{prefix}#{int(number)}"
    return text


def normalize_identifier(value: object, *, field: str, max_len: int = 512) -> str:
    """Validate a non-empty opaque identifier without control characters."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a non-empty string")
    text = value.strip()
    if not text or len(text) > max_len:
        raise AgReinError(f"{field}: expected a non-empty string (<= {max_len} chars)")
    if not text.isprintable() or has_control_chars(value):
        raise AgReinError(f"{field}: must not contain control characters")
    return text


def normalize_host_session_id(value: object, *, field: str, max_len: int = 512) -> str:
    """Validate a host session or attach ID passed to host CLIs (no leading ``-`` or whitespace)."""
    text = normalize_identifier(value, field=field, max_len=max_len)
    if text.startswith("-"):
        raise AgReinError(f"{field}: must not start with '-' (got {value!r})")
    if any(ch.isspace() for ch in text):
        raise AgReinError(f"{field}: must not contain whitespace (got {value!r})")
    return text


def normalize_profile_name(value: object, *, field: str = "profile") -> str:
    """Validate a routing profile name matching ``[A-Za-z0-9_-]+``."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a non-empty profile string")
    text = value.strip()
    if not text or not _PROFILE_RE.fullmatch(text):
        raise AgReinError(
            f"{field}: invalid profile name {value!r} (must match [A-Za-z0-9_-]+)"
        )
    return text


def normalize_workstream(value: object, *, field: str = "workstream") -> str:
    """Validate a coordinator workstream name (non-empty, no whitespace or control chars)."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a non-empty workstream string")
    text = value.strip()
    if not text or len(text) > 128:
        raise AgReinError(f"{field}: expected a non-empty workstream string (<= 128 chars)")
    if not text.isprintable() or has_control_chars(value) or any(ch.isspace() for ch in text):
        raise AgReinError(
            f"{field}: workstream {value!r} must not contain whitespace or control characters"
        )
    return text


def normalize_launch_mode(value: object, *, field: str = "launch_mode") -> str:
    """Validate a coordinator baton launch mode."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a string launch mode")
    normalized = value.strip().lower()
    if normalized not in BATON_LAUNCH_MODES:
        choices = ", ".join(BATON_LAUNCH_MODES)
        raise AgReinError(f"{field}: invalid launch mode {value!r} (expected one of: {choices})")
    return normalized


def normalize_handoff_trigger(value: object, *, field: str = "trigger") -> str:
    """Validate a coordinator handoff audit trigger."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a string handoff trigger")
    normalized = value.strip().lower()
    if normalized not in HANDOFF_TRIGGERS:
        choices = ", ".join(HANDOFF_TRIGGERS)
        raise AgReinError(f"{field}: invalid trigger {value!r} (expected one of: {choices})")
    return normalized


def normalize_claude_launch_mode(value: object, *, field: str = "claude_launch_mode") -> str:
    """Validate the configured Claude Code launch mode (``bg`` or ``interactive``)."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a string ('bg' or 'interactive')")
    normalized = value.strip().lower()
    if normalized not in CLAUDE_LAUNCH_MODES:
        choices = ", ".join(CLAUDE_LAUNCH_MODES)
        raise AgReinError(f"{field}: invalid value {value!r} (expected one of: {choices})")
    return normalized


def normalize_prompt(value: object, *, field: str = "prompt", max_len: int = 65536) -> str:
    """Validate a non-empty prompt allowing newlines/tabs while rejecting other control chars."""
    if not isinstance(value, str):
        raise AgReinError(f"{field}: expected a non-empty prompt string")
    if any((ord(ch) < 0x20 and ch not in ("\n", "\r", "\t")) or ord(ch) == 0x7F for ch in value):
        raise AgReinError(f"{field}: must not contain non-whitespace control characters")
    text = value.strip()
    if not text or len(text) > max_len:
        raise AgReinError(f"{field}: expected a non-empty prompt string (<= {max_len} chars)")
    return text


def normalize_reason(value: object, *, field: str = "reason", max_len: int = 1024) -> str:
    """Validate an optional human-readable handoff or baton reason."""
    return normalize_identifier(value, field=field, max_len=max_len)


def normalize_generation(value: object, *, field: str = "expected_generation") -> int:
    """Validate a strictly positive baton generation integer."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise AgReinError(f"{field}: expected an integer >= 1")
    return value


def format_timestamp(value: datetime) -> str:
    """Format a UTC instant, retaining microseconds when present."""
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def later_timestamp(first: str, second: str) -> str:
    """Compare instants, including whole-second timestamps from existing stores."""
    return max(first, second, key=datetime.fromisoformat)


def parse_iso_datetime(value: object, *, field: str = "timestamp") -> datetime:
    """Parse an ISO-8601 timestamp with timezone into an aware UTC ``datetime``."""
    if not isinstance(value, str) or not value.strip():
        raise AgReinError(f"{field}: expected an ISO-8601 UTC timestamp string")
    text = value.strip()
    if has_control_chars(text):
        raise AgReinError(f"{field}: must not contain control characters")
    iso_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(iso_text)
    except ValueError as exc:
        raise AgReinError(f"{field}: invalid ISO-8601 timestamp {value!r}") from exc
    if parsed.tzinfo is None:
        raise AgReinError(f"{field}: timestamp {value!r} must include a timezone offset or 'Z'")
    return parsed.astimezone(timezone.utc)


def parse_iso_utc(value: object, *, field: str = "timestamp") -> str:
    """Parse an ISO-8601 timestamp with timezone and normalize to UTC ``...Z``."""
    return format_timestamp(parse_iso_datetime(value, field=field))


def utc_now(now_override: str | None = None) -> str:
    """Return the current UTC ISO-8601 timestamp, or validate *now_override*."""
    if now_override is not None:
        return parse_iso_utc(now_override, field="--now")
    return format_timestamp(datetime.now(timezone.utc))
