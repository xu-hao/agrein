"""Worktree-aware project capture roots and durable state store identity."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess

from .files import atomic_write, refuse_symlink
from .validation import AgReinError

PROJECT_FORMAT = "agrein-project-v1"
STORE_FORMAT = "agrein-store-v1"
DATABASE_NAME = "topology.sqlite3"
_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")

KNOWN_STORE_ENTRIES: frozenset[str] = frozenset(
    {
        DATABASE_NAME,
        f"{DATABASE_NAME}-wal",
        f"{DATABASE_NAME}-shm",
        f"{DATABASE_NAME}-journal",
        "store.json",
        "project.json",
        "project.lock",
    }
)


@dataclass
class StateRoots:
    """Resolved project capture root, state root, and project identity files."""

    capture_root: Path
    state_root: Path
    identity_path: Path
    project_identity: str
    git_common_dir: Path | None

    @property
    def database_path(self) -> Path:
        return self.state_root / DATABASE_NAME


def git_path(root: Path, option: str) -> Path | None:
    """Resolve a path returned by ``git rev-parse <option>`` or return ``None``."""
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), "rev-parse", option],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    output = result.stdout.strip()
    if not output:
        return None
    return (root / output).resolve()


def find_project_roots(start_dir: Path | str | None = None) -> tuple[Path, Path | None]:
    """Return ``(capture_root, git_common_dir)`` for *start_dir* (default cwd)."""
    base = Path(start_dir).resolve() if start_dir is not None else Path.cwd().resolve()
    common = git_path(base, "--git-common-dir")
    if common is not None:
        toplevel = git_path(base, "--show-toplevel")
        capture_root = toplevel if toplevel is not None else base
        return capture_root, common
    return base, None


def _check_non_symlink_path(raw_path: Path, *, label: str = "state") -> Path:
    """Reject a symlink at *raw_path* before resolving it."""
    abs_path = Path(os.path.abspath(raw_path))
    refuse_symlink(abs_path, label=label)
    return abs_path.resolve()


def validate_store_dir(raw_store: Path, capture_root: Path) -> Path:
    """Validate *raw_store* as a safe agrein state directory and return its resolved path."""
    store = _check_non_symlink_path(raw_store, label="state")
    resolved_capture = capture_root.resolve()
    if resolved_capture.is_relative_to(store):
        raise AgReinError("state: directory must not equal or contain the project capture root")
    if not store.exists():
        return store
    if not store.is_dir():
        raise AgReinError(f"state: expected a directory at {store}")
    names = {entry.name for entry in store.iterdir()}
    if names and not (names & KNOWN_STORE_ENTRIES):
        raise AgReinError(f"state: refusing unrelated existing directory {store}")
    if DATABASE_NAME in names and "store.json" not in names:
        raise AgReinError(f"state: refusing unclaimed store at {store} (missing store.json)")
    for entry_name in sorted(names & KNOWN_STORE_ENTRIES):
        refuse_symlink(store / entry_name, label="state")
    return store


def read_identity(identity_path: Path) -> str:
    """Read the 32-hex project identity from *identity_path*, or return ``""`` if absent."""
    refuse_symlink(identity_path, label="state")
    if not identity_path.exists():
        return ""
    try:
        value = json.loads(identity_path.read_bytes())
    except (OSError, ValueError, UnicodeError) as exc:
        raise AgReinError(f"state: invalid project identity at {identity_path}") from exc
    if (
        not isinstance(value, dict)
        or set(value) != {"format", "id"}
        or value["format"] != PROJECT_FORMAT
        or not isinstance(value["id"], str)
        or not _HEX32_RE.fullmatch(value["id"])
    ):
        raise AgReinError(f"state: invalid project identity at {identity_path}")
    return value["id"]


def read_store_project(state_root: Path) -> str | None:
    """Read the claiming project ID from ``<state_root>/store.json`` if present."""
    store_json = state_root / "store.json"
    refuse_symlink(store_json, label="state")
    if not store_json.exists():
        return None
    try:
        value = json.loads(store_json.read_bytes())
    except (OSError, ValueError, UnicodeError) as exc:
        raise AgReinError(f"state: invalid store identity at {store_json}") from exc
    if (
        not isinstance(value, dict)
        or set(value) != {"format", "project"}
        or value["format"] != STORE_FORMAT
        or not isinstance(value["project"], str)
        or not _HEX32_RE.fullmatch(value["project"])
    ):
        raise AgReinError(f"state: invalid store identity at {store_json}")
    return value["project"]


def check_identity(roots: StateRoots) -> None:
    """Verify that *roots.state_root* belongs to *roots.capture_root* (or is unclaimed)."""
    identity = read_identity(roots.identity_path)
    if roots.project_identity and roots.project_identity != identity:
        raise AgReinError("state: this project's identity changed or is missing")
    roots.project_identity = identity
    store_project = read_store_project(roots.state_root)
    if store_project is not None:
        if not identity or store_project != identity:
            raise AgReinError(
                "state: store belongs to another project or lacks this project's "
                f"identity: {roots.state_root}"
            )


def resolve_roots(
    start_dir: Path | str | None = None,
    *,
    state_dir: Path | str | None = None,
    config_state_dir: Path | None = None,
    caller_cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> StateRoots:
    """Resolve and validate ``StateRoots`` without creating files on disk."""
    env_map = os.environ if env is None else env
    base_cwd = (
        caller_cwd.resolve()
        if caller_cwd is not None
        else (Path(start_dir).resolve() if start_dir is not None else Path.cwd().resolve())
    )
    capture_root, common = find_project_roots(start_dir)
    if common is not None:
        identity_path = common / "agrein-project.json"
        default_store = common / "agrein"
    else:
        default_store = capture_root / ".agrein"
        identity_path = default_store / "project.json"

    env_state = env_map.get("AGREIN_STATE_DIR")
    if state_dir is not None:
        text = str(state_dir).strip()
        if not text:
            raise AgReinError("state: --state-dir must be a non-empty path")
        candidate = Path(text).expanduser()
        raw_store = candidate if candidate.is_absolute() else (base_cwd / candidate)
    elif env_state is not None and env_state != "":
        text = env_state.strip()
        if not text:
            raise AgReinError("state: AGREIN_STATE_DIR must be a non-empty path")
        candidate = Path(text).expanduser()
        raw_store = candidate if candidate.is_absolute() else (base_cwd / candidate)
    elif config_state_dir is not None:
        raw_store = config_state_dir
    else:
        raw_store = default_store

    if common is None:
        refuse_symlink(capture_root / ".agrein", label="state")

    store_path = validate_store_dir(raw_store, capture_root)
    project_identity = read_identity(identity_path)
    roots = StateRoots(
        capture_root=capture_root,
        state_root=store_path,
        identity_path=identity_path,
        project_identity=project_identity,
        git_common_dir=common,
    )
    check_identity(roots)
    return roots


@contextmanager
def identity_locked(roots: StateRoots) -> Iterator[None]:
    """Acquire an exclusive ``flock`` on the project identity lock file."""
    check_identity(roots)
    lock_path = roots.identity_path.with_suffix(".lock")
    refuse_symlink(lock_path, label="state")
    if roots.git_common_dir is None:
        refuse_symlink(roots.identity_path.parent, label="state")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            check_identity(roots)
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def claim(roots: StateRoots) -> None:
    """Claim *roots.state_root* for *roots.capture_root* under ``identity_locked``."""
    validate_store_dir(roots.state_root, roots.capture_root)
    check_identity(roots)
    if not roots.project_identity:
        roots.project_identity = secrets.token_hex(16)
        atomic_write(
            roots.identity_path,
            json.dumps({"format": PROJECT_FORMAT, "id": roots.project_identity}, sort_keys=True)
            + "\n",
            label="state",
        )
    refuse_symlink(roots.state_root, label="state")
    roots.state_root.mkdir(parents=True, exist_ok=True)
    store_json = roots.state_root / "store.json"
    if not store_json.exists():
        atomic_write(
            store_json,
            json.dumps({"format": STORE_FORMAT, "project": roots.project_identity}, sort_keys=True)
            + "\n",
            label="state",
        )
