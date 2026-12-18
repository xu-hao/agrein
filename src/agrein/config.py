"""Optional ``agrein.toml`` configuration loading with strict schema validation."""

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
from pathlib import Path
import tomllib

from .files import refuse_symlink
from .state import StateRoots, find_project_roots, resolve_roots
from .validation import AgReinError, has_control_chars, normalize_host

CONFIG_FILENAME = "agrein.toml"
_TOP_LEVEL_KEYS = frozenset({"state_dir", "coord"})
# Tables of the removed launch-tracking and enforcement layer; a file that sets one is refused.
_REMOVED_TABLES: tuple[str, ...] = ("policy", "profiles")
_COORD_KEYS = frozenset(
    {
        "quota_cmd",
        "host_priority",
        "low_headroom_pct",
        "min_target_headroom_pct",
        "cooldown_seconds",
    }
)
DEFAULT_HOST_PRIORITY: tuple[str, ...] = ("agy", "claude", "codex")


@dataclass(frozen=True)
class CoordConfig:
    """Coordinator launcher and automatic low-credit handoff settings."""

    quota_cmd: tuple[str, ...] | None = None
    host_priority: tuple[str, ...] = DEFAULT_HOST_PRIORITY
    low_headroom_pct: float = 10.0
    min_target_headroom_pct: float = 25.0
    cooldown_seconds: int | float = 1800

    def to_dict(self) -> dict[str, object]:
        return {
            "quota_cmd": list(self.quota_cmd) if self.quota_cmd is not None else None,
            "host_priority": list(self.host_priority),
            "low_headroom_pct": self.low_headroom_pct,
            "min_target_headroom_pct": self.min_target_headroom_pct,
            "cooldown_seconds": self.cooldown_seconds,
        }


@dataclass(frozen=True)
class Config:
    """Resolved agrein configuration and filesystem roots."""

    roots: StateRoots
    config_path: Path | None = None
    state_dir: str | None = None
    coord: CoordConfig = field(default_factory=CoordConfig)

    def to_dict(self) -> dict[str, object]:
        return {
            "format": "agrein-config-v2",
            "config_path": str(self.config_path) if self.config_path is not None else None,
            "capture_root": str(self.roots.capture_root),
            "state_root": str(self.roots.state_root),
            "state_dir": self.state_dir,
            "coord": self.coord.to_dict(),
        }


def _parse_pct(value: object, *, key: str, path: Path) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise AgReinError(f"config: coord.{key} in {path} must be a number in [0, 100]")
    num = float(value)
    if num < 0.0 or num > 100.0:
        raise AgReinError(f"config: coord.{key} in {path} must be between 0 and 100 (got {value!r})")
    return num


def _parse_coord(raw: object, path: Path) -> CoordConfig:
    if not isinstance(raw, dict):
        raise AgReinError(f"config: [coord] in {path} must be a TOML table")
    unknown = sorted(set(raw) - _COORD_KEYS)
    if unknown:
        raise AgReinError(f"config: unknown [coord] key(s) in {path}: {', '.join(unknown)}")

    quota_cmd: tuple[str, ...] | None = None
    if "quota_cmd" in raw:
        val = raw["quota_cmd"]
        if not isinstance(val, list):
            raise AgReinError(f"config: coord.quota_cmd in {path} must be a list of strings")
        parsed_cmd: list[str] = []
        for idx, item in enumerate(val):
            if not isinstance(item, str) or not item.strip() or has_control_chars(item):
                raise AgReinError(
                    f"config: coord.quota_cmd[{idx}] in {path} must be a non-empty string without control characters"
                )
            parsed_cmd.append(item)
        quota_cmd = tuple(parsed_cmd)

    host_priority = DEFAULT_HOST_PRIORITY
    if "host_priority" in raw:
        val = raw["host_priority"]
        if not isinstance(val, list) or not val:
            raise AgReinError(
                f"config: coord.host_priority in {path} must be a non-empty list of valid host names"
            )
        seen: set[str] = set()
        hosts_list: list[str] = []
        for idx, item in enumerate(val):
            norm = normalize_host(item, field=f"config: coord.host_priority[{idx}] in {path}")
            if norm in seen:
                raise AgReinError(
                    f"config: duplicate host {norm!r} in coord.host_priority of {path}"
                )
            seen.add(norm)
            hosts_list.append(norm)
        host_priority = tuple(hosts_list)

    low_headroom_pct = (
        _parse_pct(raw["low_headroom_pct"], key="low_headroom_pct", path=path)
        if "low_headroom_pct" in raw
        else 10.0
    )
    min_target_headroom_pct = (
        _parse_pct(raw["min_target_headroom_pct"], key="min_target_headroom_pct", path=path)
        if "min_target_headroom_pct" in raw
        else 25.0
    )

    cooldown_seconds: int | float = 1800
    if "cooldown_seconds" in raw:
        val = raw["cooldown_seconds"]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0:
            raise AgReinError(
                f"config: coord.cooldown_seconds in {path} must be a non-negative number"
            )
        cooldown_seconds = val

    return CoordConfig(
        quota_cmd=quota_cmd,
        host_priority=host_priority,
        low_headroom_pct=low_headroom_pct,
        min_target_headroom_pct=min_target_headroom_pct,
        cooldown_seconds=cooldown_seconds,
    )


def _parse_config_file(path: Path) -> tuple[str | None, Path | None, CoordConfig]:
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

    removed = [name for name in _REMOVED_TABLES if name in data]
    if removed:
        tables = " and ".join(f"[{name}]" for name in removed)
        raise AgReinError(
            f"config: {path} still has removed settings ({tables}): agrein no longer tracks or "
            f"enforces delegation, so they do nothing. Delete {tables} from the file."
        )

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

    coord = _parse_coord(data["coord"], path) if "coord" in data else CoordConfig()
    return state_dir_raw, state_dir_path, coord


def load_config(
    start_dir: Path | str | None = None,
    *,
    config_path: Path | str | None = None,
    state_dir: Path | str | None = None,
    env: Mapping[str, str] | None = None,
) -> Config:
    """Load optional ``agrein.toml`` and resolve validated project state roots."""
    caller_cwd = Path(start_dir) if start_dir is not None else Path.cwd()
    capture_root, _ = find_project_roots(caller_cwd, env=env)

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
    coord = CoordConfig()
    if resolved_config_path is not None:
        state_dir_raw, config_state_dir, coord = _parse_config_file(resolved_config_path)

    roots = resolve_roots(
        start_dir=caller_cwd,
        state_dir=state_dir,
        config_state_dir=config_state_dir,
        env=env,
    )
    return Config(
        roots=roots,
        config_path=resolved_config_path,
        state_dir=state_dir_raw,
        coord=coord,
    )
