"""Optional ``agrein.toml`` configuration loading with strict schema validation."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
import tomllib

from .files import refuse_symlink
from .state import StateRoots, find_project_roots, resolve_roots
from .validation import (
    AgReinError,
    has_control_chars,
    normalize_profile_name,
    normalize_role,
)

CONFIG_FILENAME = "agrein.toml"
_TOP_LEVEL_KEYS = frozenset({"state_dir", "policy", "profiles"})
_POLICY_KEYS = frozenset(
    {
        "multi_ticket_epics_require_coordinator",
        "forbid_duplicate_ownership",
        "require_routed_spawns",
    }
)


@dataclass(frozen=True)
class PolicyConfig:
    """Delegation and ownership policy toggles."""

    multi_ticket_epics_require_coordinator: bool = True
    forbid_duplicate_ownership: bool = True
    require_routed_spawns: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {
            "multi_ticket_epics_require_coordinator": self.multi_ticket_epics_require_coordinator,
            "forbid_duplicate_ownership": self.forbid_duplicate_ownership,
            "require_routed_spawns": self.require_routed_spawns,
        }


@dataclass(frozen=True)
class Config:
    """Resolved agrein configuration and filesystem roots."""

    roots: StateRoots
    config_path: Path | None = None
    state_dir: str | None = None
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    profiles: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "format": "agrein-config-v1",
            "config_path": str(self.config_path) if self.config_path is not None else None,
            "capture_root": str(self.roots.capture_root),
            "state_root": str(self.roots.state_root),
            "state_dir": self.state_dir,
            "policy": self.policy.to_dict(),
            "profiles": dict(sorted(self.profiles.items())),
        }


def _parse_policy(raw: object, path: Path) -> PolicyConfig:
    if not isinstance(raw, dict):
        raise AgReinError(f"config: [policy] in {path} must be a TOML table")
    unknown = sorted(set(raw) - _POLICY_KEYS)
    if unknown:
        raise AgReinError(f"config: unknown [policy] key(s) in {path}: {', '.join(unknown)}")
    parsed: dict[str, bool] = {}
    for key in _POLICY_KEYS:
        if key in raw:
            value = raw[key]
            if type(value) is not bool:
                raise AgReinError(f"config: policy.{key} in {path} must be a boolean")
            parsed[key] = value
    return PolicyConfig(**parsed)


def _parse_profiles(raw: object, path: Path) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise AgReinError(f"config: [profiles] in {path} must be a TOML table")
    profiles: dict[str, str] = {}
    for raw_role, raw_profile in raw.items():
        role = normalize_role(raw_role, field=f"config: profiles.{raw_role} in {path}")
        if role in profiles:
            raise AgReinError(
                f"config: duplicate role mapping for {role!r} in [profiles] of {path}"
            )
        profile = normalize_profile_name(
            raw_profile, field=f"config: profiles.{raw_role} in {path}"
        )
        profiles[role] = profile
    return profiles


def _parse_config_file(path: Path) -> tuple[str | None, Path | None, PolicyConfig, dict[str, str]]:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise AgReinError(f"config: cannot read {path}: {exc}") from exc
    try:
        data = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise AgReinError(f"config: invalid TOML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise AgReinError(f"config: expected a TOML document table in {path}")

    unknown_top = sorted(set(data) - _TOP_LEVEL_KEYS)
    if unknown_top:
        raise AgReinError(
            f"config: unknown top-level key(s) in {path}: {', '.join(unknown_top)}"
        )

    state_dir_raw: str | None = None
    state_dir_path: Path | None = None
    if "state_dir" in data:
        value = data["state_dir"]
        if not isinstance(value, str) or not value.strip() or has_control_chars(value):
            raise AgReinError(f"config: state_dir in {path} must be a non-empty string")
        state_dir_raw = value.strip()
        candidate = Path(state_dir_raw).expanduser()
        state_dir_path = candidate if candidate.is_absolute() else (path.parent / candidate)

    policy = _parse_policy(data["policy"], path) if "policy" in data else PolicyConfig()
    profiles = _parse_profiles(data["profiles"], path) if "profiles" in data else {}
    return state_dir_raw, state_dir_path, policy, profiles


def load_config(
    start_dir: Path | str | None = None,
    *,
    config_path: Path | str | None = None,
    state_dir: Path | str | None = None,
    env: Mapping[str, str] | None = None,
) -> Config:
    """Load optional ``agrein.toml`` and resolve validated project state roots."""
    caller_cwd = Path(start_dir).resolve() if start_dir is not None else Path.cwd().resolve()
    capture_root, _ = find_project_roots(caller_cwd)

    resolved_config_path: Path | None = None
    if config_path is not None:
        raw_cfg = str(config_path).strip()
        if not raw_cfg:
            raise AgReinError("config: --config must be a non-empty path")
        candidate = Path(raw_cfg).expanduser()
        if not candidate.is_absolute():
            candidate = caller_cwd / candidate
        refuse_symlink(candidate, label="config")
        if not candidate.exists():
            raise AgReinError(f"config: file not found: {candidate}")
        if not candidate.is_file():
            raise AgReinError(f"config: expected a regular file: {candidate}")
        resolved_config_path = candidate.resolve()
    else:
        default_path = capture_root / CONFIG_FILENAME
        if default_path.exists() or default_path.is_symlink():
            refuse_symlink(default_path, label="config")
            if not default_path.is_file():
                raise AgReinError(f"config: expected a regular file: {default_path}")
            resolved_config_path = default_path.resolve()

    state_dir_raw: str | None = None
    config_state_dir: Path | None = None
    policy = PolicyConfig()
    profiles: dict[str, str] = {}
    if resolved_config_path is not None:
        state_dir_raw, config_state_dir, policy, profiles = _parse_config_file(resolved_config_path)

    roots = resolve_roots(
        start_dir=capture_root,
        state_dir=state_dir,
        config_state_dir=config_state_dir,
        caller_cwd=caller_cwd,
        env=env,
    )
    return Config(
        roots=roots,
        config_path=resolved_config_path,
        state_dir=state_dir_raw,
        policy=policy,
        profiles=profiles,
    )
