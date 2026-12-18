"""Durable SQLite topology state store (``<state_root>/topology.sqlite3``)."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
import sqlite3

from .files import refuse_symlink
from .state import StateRoots, claim, identity_locked, read_locked, store_locked
from .validation import (
    BATON_LAUNCH_MODES,
    BATON_STATUSES,
    DEFAULT_WORKSTREAM,
    HANDOFF_TRIGGERS,
    SESSION_STATUSES,
    AgReinError,
    later_timestamp,
    normalize_generation,
    normalize_handoff_trigger,
    normalize_host,
    normalize_host_session_id,
    normalize_identifier,
    normalize_launch_mode,
    normalize_prompt,
    normalize_reason,
    normalize_role,
    normalize_workstream,
    utc_now,
)

# A database written by agrein 0.8.0 or earlier also holds the `planned_dispatches` and `epics`
# tables and the `sessions` columns `parent_session_id`, `route_id`, `worker_name`, `epic` and
# `ticket`. Nothing reads, writes or drops them: every statement below names its columns, and
# the extra columns are nullable.
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    host TEXT NOT NULL CHECK (host IN ('codex', 'claude', 'agy')),
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('workstream-coordinator', 'epic-coordinator', 'leaf-worker', 'reviewer')),
    status TEXT NOT NULL CHECK (status IN ('active', 'released', 'completed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (host, session_id)
);

CREATE TABLE IF NOT EXISTS coordinator_baton (
    workstream TEXT PRIMARY KEY DEFAULT 'default',
    generation INTEGER NOT NULL DEFAULT 1 CHECK (generation >= 1),
    host TEXT NOT NULL CHECK (host IN ('codex', 'claude', 'agy')),
    session_id TEXT,
    attach_id TEXT,
    launch_mode TEXT NOT NULL DEFAULT 'tmux' CHECK (launch_mode IN ('tmux', 'agy-ls', 'codex-queue', 'interactive', 'claude-bg')),
    status TEXT NOT NULL CHECK (status IN ('pending_launch', 'active', 'released')),
    pending_prompt TEXT,
    reason TEXT,
    previous_host TEXT CHECK (previous_host IS NULL OR previous_host IN ('codex', 'claude', 'agy')),
    previous_session_id TEXT,
    last_handoff_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS coordinator_handoffs (
    handoff_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workstream TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK (generation >= 1),
    from_host TEXT CHECK (from_host IS NULL OR from_host IN ('codex', 'claude', 'agy')),
    from_session_id TEXT,
    to_host TEXT NOT NULL CHECK (to_host IN ('codex', 'claude', 'agy')),
    to_session_id TEXT,
    trigger TEXT NOT NULL CHECK (trigger IN ('start', 'manual', 'low-credit', 'attach-override')),
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_coordinator_handoffs_workstream
    ON coordinator_handoffs (workstream, generation);
"""

_SESSION_COLUMNS = "host, session_id, role, status, created_at, updated_at"


@dataclass(frozen=True)
class TopologySnapshot:
    """In-memory snapshot of session and coordinator baton rows."""

    sessions: list[dict[str, object]]
    coordinator_batons: list[dict[str, object]] = field(default_factory=list)


def _check_db_symlinks(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        refuse_symlink(db_path.parent / f"{db_path.name}{suffix}", label="store")


def _session_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "host": row["host"],
        "session_id": row["session_id"],
        "role": row["role"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }

def _baton_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "workstream": row["workstream"],
        "generation": int(row["generation"]),
        "host": row["host"],
        "session_id": row["session_id"],
        "attach_id": row["attach_id"],
        "launch_mode": row["launch_mode"],
        "status": row["status"],
        "pending_prompt": row["pending_prompt"],
        "reason": row["reason"],
        "previous_host": row["previous_host"],
        "previous_session_id": row["previous_session_id"],
        "last_handoff_at": row["last_handoff_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _handoff_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "handoff_id": int(row["handoff_id"]),
        "workstream": row["workstream"],
        "generation": int(row["generation"]),
        "from_host": row["from_host"],
        "from_session_id": row["from_session_id"],
        "to_host": row["to_host"],
        "to_session_id": row["to_session_id"],
        "trigger": row["trigger"],
        "reason": row["reason"],
        "created_at": row["created_at"],
    }


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


_BATON_COLUMNS = (
    "workstream, generation, host, session_id, attach_id, launch_mode, status, pending_prompt, "
    "reason, previous_host, previous_session_id, last_handoff_at, created_at, updated_at"
)


def _migrate_baton_launch_modes(conn: sqlite3.Connection) -> None:
    """Rebuild a pre-tmux ``coordinator_baton`` table so its CHECK accepts ``launch_mode = 'tmux'``."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'coordinator_baton'"
    ).fetchone()
    if row is None or "'tmux'" in str(row[0]):
        return
    start = _SCHEMA_SQL.index("CREATE TABLE IF NOT EXISTS coordinator_baton")
    create_sql = _SCHEMA_SQL[start : _SCHEMA_SQL.index(";", start)].replace(
        "CREATE TABLE IF NOT EXISTS coordinator_baton", "CREATE TABLE coordinator_baton_migrated", 1
    )
    conn.execute(create_sql)
    conn.execute(
        f"INSERT INTO coordinator_baton_migrated ({_BATON_COLUMNS}) "
        f"SELECT {_BATON_COLUMNS} FROM coordinator_baton"
    )
    conn.execute("DROP TABLE coordinator_baton")
    conn.execute("ALTER TABLE coordinator_baton_migrated RENAME TO coordinator_baton")


def _release_session_row_in_tx(
    conn: sqlite3.Connection,
    *,
    host: str,
    session_id: str,
    status: str,
    timestamp: str,
) -> sqlite3.Row | None:
    """Transition an existing session row inside a transaction and return it."""
    cursor = conn.execute(
        "UPDATE sessions SET status = ?, updated_at = later_timestamp(updated_at, ?) "
        "WHERE host = ? AND session_id = ?",
        (status, timestamp, host, session_id),
    )
    if cursor.rowcount == 0:
        return None
    return conn.execute(
        f"SELECT {_SESSION_COLUMNS} FROM sessions WHERE host = ? AND session_id = ?",
        (host, session_id),
    ).fetchone()


def read_snapshot_from_conn(conn: sqlite3.Connection | None) -> TopologySnapshot:
    """Load all sessions and coordinator batons from *conn*."""
    if conn is None:
        return TopologySnapshot(sessions=[], coordinator_batons=[])
    # A whole second sorts before its fractional part once the common UTC suffix is removed.
    sessions = [
        _session_dict(row)
        for row in conn.execute(
            f"SELECT {_SESSION_COLUMNS} FROM sessions ORDER BY rtrim(created_at, 'Z'), host, session_id"
        ).fetchall()
    ]
    batons: list[dict[str, object]] = []
    if _table_exists(conn, "coordinator_baton"):
        batons = [
            _baton_dict(row)
            for row in conn.execute(
                "SELECT * FROM coordinator_baton ORDER BY workstream ASC"
            ).fetchall()
        ]
    return TopologySnapshot(sessions=sessions, coordinator_batons=batons)


class TopologyStore:
    """SQLite-backed session and coordinator baton store."""

    def __init__(self, roots: StateRoots) -> None:
        self.roots = roots

    @property
    def db_path(self) -> Path:
        return self.roots.database_path

    @contextmanager
    def _connect_readonly(self) -> Iterator[sqlite3.Connection | None]:
        def has_database() -> bool:
            _check_db_symlinks(self.db_path)
            if not self.db_path.exists():
                return False
            if not self.db_path.is_file():
                raise AgReinError(f"store: expected a regular database file at {self.db_path}")
            return True

        with read_locked(self.roots, has_database) as database_exists:
            if not database_exists:
                yield None
                return
            conn: sqlite3.Connection | None = None
            try:
                conn = sqlite3.connect(
                    self.db_path.as_uri() + "?mode=ro", uri=True, timeout=30.0, isolation_level=None,
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout = 30000")
                conn.execute("PRAGMA query_only = ON")
                yield conn
            except sqlite3.Error as exc:
                raise AgReinError(f"store: {self.db_path}: {exc}") from exc
            finally:
                if conn is not None:
                    conn.close()

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize store claiming and schema creation before a WAL write transaction."""
        with store_locked(self.roots.state_root, self.roots.capture_root, write=True):
            with identity_locked(self.roots):
                claim(self.roots)
            _check_db_symlinks(self.db_path)
            if self.db_path.exists() and not self.db_path.is_file():
                raise AgReinError(f"store: expected a regular database file at {self.db_path}")
            conn: sqlite3.Connection | None = None
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
                conn.row_factory = sqlite3.Row
                conn.create_function("later_timestamp", 2, later_timestamp, deterministic=True)
                conn.execute("PRAGMA busy_timeout = 30000")
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("BEGIN IMMEDIATE")
                for statement in _SCHEMA_SQL.strip().split(";"):
                    if statement.strip():
                        conn.execute(statement)
                _migrate_baton_launch_modes(conn)
                yield conn
                conn.commit()
            except sqlite3.Error as exc:
                if conn is not None:
                    conn.rollback()
                raise AgReinError(f"store: {self.db_path}: {exc}") from exc
            except BaseException:
                if conn is not None:
                    conn.rollback()
                raise
            finally:
                if conn is not None:
                    conn.close()

    def snapshot(self) -> TopologySnapshot:
        """Read all topology tables in one explicit, consistent SQLite transaction."""
        with self._connect_readonly() as conn:
            if conn is None:
                return read_snapshot_from_conn(None)
            conn.execute("BEGIN")
            try:
                result = read_snapshot_from_conn(conn)
                conn.commit()
                return result
            except BaseException:
                conn.rollback()
                raise

    def register_session(
        self,
        *,
        host: str,
        session_id: str,
        role: str,
        now: str | None = None,
    ) -> dict[str, object]:
        """Register a session as ``active`` with *role*, or update the role of an existing one."""
        norm_host = normalize_host(host)
        norm_sid = normalize_identifier(session_id, field="session_id")
        norm_role = normalize_role(role)
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            existing = conn.execute(
                "SELECT created_at FROM sessions WHERE host = ? AND session_id = ?",
                (norm_host, norm_sid),
            ).fetchone()
            created_at = existing["created_at"] if existing is not None else timestamp

            conn.execute(
                """
                INSERT INTO sessions (host, session_id, role, status, created_at, updated_at)
                VALUES (?, ?, ?, 'active', ?, ?)
                ON CONFLICT(host, session_id) DO UPDATE SET
                    role = excluded.role,
                    status = 'active',
                    updated_at = excluded.updated_at
                """,
                (norm_host, norm_sid, norm_role, created_at, timestamp),
            )
            row = conn.execute(
                f"SELECT {_SESSION_COLUMNS} FROM sessions WHERE host = ? AND session_id = ?",
                (norm_host, norm_sid),
            ).fetchone()
            assert row is not None
            return _session_dict(row)

    def get_session(self, *, host: str, session_id: str) -> dict[str, object] | None:
        """Fetch one session row by ``(host, session_id)``, or ``None`` if absent."""
        norm_host = normalize_host(host)
        norm_sid = normalize_identifier(session_id, field="session_id")
        with self._connect_readonly() as conn:
            if conn is None:
                return None
            row = conn.execute(
                f"SELECT {_SESSION_COLUMNS} FROM sessions WHERE host = ? AND session_id = ?",
                (norm_host, norm_sid),
            ).fetchone()
            return _session_dict(row) if row is not None else None

    def release_session(
        self,
        *,
        host: str,
        session_id: str,
        status: str = "released",
        now: str | None = None,
    ) -> dict[str, object]:
        """Mark an existing session ``released`` or ``completed``."""
        norm_host = normalize_host(host)
        norm_sid = normalize_identifier(session_id, field="session_id")
        if status not in ("released", "completed"):
            raise AgReinError(
                f"status: invalid release status {status!r} (expected 'released' or 'completed')"
            )
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            updated = _release_session_row_in_tx(
                conn,
                host=norm_host,
                session_id=norm_sid,
                status=status,
                timestamp=timestamp,
            )
            if updated is None:
                raise AgReinError(f"session not found: {norm_host}:{norm_sid}")
            return _session_dict(updated)

    def get_baton(self, workstream: str = DEFAULT_WORKSTREAM) -> dict[str, object] | None:
        """Fetch the single coordinator baton for *workstream*, or ``None`` if absent."""
        norm_ws = normalize_workstream(workstream)
        with self._connect_readonly() as conn:
            if conn is None or not _table_exists(conn, "coordinator_baton"):
                return None
            row = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            return _baton_dict(row) if row is not None else None

    def list_batons(self) -> list[dict[str, object]]:
        """List all coordinator batons sorted by workstream."""
        snap = self.snapshot()
        return list(snap.coordinator_batons)

    def list_handoffs(self, workstream: str | None = None) -> list[dict[str, object]]:
        """Read the append-only coordinator handoff audit log."""
        norm_ws = normalize_workstream(workstream) if workstream is not None else None
        with self._connect_readonly() as conn:
            if conn is None or not _table_exists(conn, "coordinator_handoffs"):
                return []
            if norm_ws is not None:
                rows = conn.execute(
                    "SELECT * FROM coordinator_handoffs WHERE workstream = ? ORDER BY handoff_id ASC",
                    (norm_ws,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM coordinator_handoffs ORDER BY handoff_id ASC"
                ).fetchall()
            return [_handoff_dict(row) for row in rows]

    @staticmethod
    def _validate_baton_caller(
        conn: sqlite3.Connection,
        existing: sqlite3.Row,
        *,
        workstream: str,
        action: str,
        expected_generation: int | None,
        caller_host: str | None,
        caller_session_id: str | None,
        caller_role: str | None = None,
    ) -> None:
        if expected_generation is not None and int(existing["generation"]) != expected_generation:
            raise AgReinError(
                f"{action}: generation conflict for workstream {workstream!r}: "
                f"expected {expected_generation}, found {existing['generation']} "
                f"(held by {existing['host']})"
            )
        if caller_role is not None and caller_role != "workstream-coordinator":
            raise AgReinError(
                f"{action}: caller role {caller_role!r} cannot transfer or release "
                f"coordinator baton for workstream {workstream!r}"
            )
        if caller_host is not None and caller_host != existing["host"]:
            raise AgReinError(
                f"{action}: caller host {caller_host!r} does not hold the baton for "
                f"workstream {workstream!r} (held by {existing['host']!r})"
            )
        if (
            existing["session_id"] is not None
            and caller_session_id is not None
            and caller_session_id != existing["session_id"]
        ):
            caller_label = (
                f"{caller_host}:{caller_session_id}"
                if caller_host is not None
                else repr(caller_session_id)
            )
            raise AgReinError(
                f"{action}: caller session {caller_label} does not hold "
                f"the baton for workstream {workstream!r} "
                f"(held by {existing['host']}:{existing['session_id']})"
            )
        if caller_session_id is not None:
            same_host_row = conn.execute(
                "SELECT role FROM sessions WHERE host = ? AND session_id = ?",
                (existing["host"], caller_session_id),
            ).fetchone()
            if same_host_row is not None and same_host_row["role"] != "workstream-coordinator":
                raise AgReinError(
                    f"{action}: caller session {existing['host']}:{caller_session_id} has "
                    f"delegated role {same_host_row['role']!r} and cannot transfer or release "
                    f"coordinator baton for workstream {workstream!r}"
                )
            if same_host_row is None and caller_host is None:
                other_host_row = conn.execute(
                    "SELECT host, role FROM sessions WHERE session_id = ? LIMIT 1",
                    (caller_session_id,),
                ).fetchone()
                if other_host_row is not None:
                    raise AgReinError(
                        f"{action}: caller session {other_host_row['host']}:{caller_session_id} "
                        f"does not hold the baton for workstream {workstream!r} "
                        f"(held by {existing['host']!r})"
                    )

    @staticmethod
    def _release_outgoing_sessions_in_tx(
        conn: sqlite3.Connection,
        *,
        host: str,
        session_ids: tuple[str | None, ...],
        timestamp: str,
    ) -> list[str]:
        released: list[str] = []
        seen: set[str] = set()
        for sid in session_ids:
            if sid is None or sid in seen:
                continue
            seen.add(sid)
            existing = conn.execute(
                "SELECT role, status FROM sessions WHERE host = ? AND session_id = ?",
                (host, sid),
            ).fetchone()
            if (
                existing is not None
                and existing["status"] == "active"
                and existing["role"] == "workstream-coordinator"
            ):
                _release_session_row_in_tx(
                    conn,
                    host=host,
                    session_id=sid,
                    status="released",
                    timestamp=timestamp,
                )
                released.append(f"{host}:{sid}")
        return released

    def start_baton(
        self,
        *,
        workstream: str = DEFAULT_WORKSTREAM,
        host: str,
        session_id: str | None = None,
        attach_id: str | None = None,
        launch_mode: str = "tmux",
        status: str = "pending_launch",
        pending_prompt: str | None = None,
        reason: str | None = None,
        force_new: bool = False,
        now: str | None = None,
        before_commit: Callable[[], object] | None = None,
    ) -> tuple[dict[str, object], dict[str, object]]:
        """Create or override a single-baton coordinator record and append an audit row.

        *before_commit* runs once the write is validated and before it becomes visible to
        other processes; if it raises, the write is rolled back.
        """
        norm_ws = normalize_workstream(workstream)
        norm_host = normalize_host(host)
        norm_sid = (
            normalize_host_session_id(session_id, field="session_id")
            if session_id is not None
            else None
        )
        norm_attach = (
            normalize_host_session_id(attach_id, field="attach_id")
            if attach_id is not None
            else None
        )
        norm_mode = normalize_launch_mode(launch_mode)
        if status not in ("pending_launch", "active"):
            raise AgReinError(
                f"status: invalid initial baton status {status!r} (expected 'pending_launch' or 'active')"
            )
        norm_prompt = normalize_prompt(pending_prompt, field="pending_prompt") if pending_prompt is not None else None
        norm_reason = normalize_reason(reason) if reason is not None else None
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            if existing is not None and existing["status"] != "released" and not force_new:
                raise AgReinError(
                    f"coord: workstream {norm_ws!r} already has an active/pending baton on "
                    f"{existing['host']} (generation {existing['generation']}); "
                    "re-attach with `agrein attach` or pass `--force-new` to override"
                )

            if existing is None:
                new_gen = 1
                prev_host: str | None = None
                prev_sid: str | None = None
                last_handoff_at: str | None = None
                trigger = "start"
                conn.execute(
                    """
                    INSERT INTO coordinator_baton (
                        workstream, generation, host, session_id, attach_id, launch_mode,
                        status, pending_prompt, reason, previous_host, previous_session_id,
                        last_handoff_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        norm_ws,
                        new_gen,
                        norm_host,
                        norm_sid,
                        norm_attach,
                        norm_mode,
                        status,
                        norm_prompt,
                        norm_reason,
                        prev_host,
                        prev_sid,
                        last_handoff_at,
                        timestamp,
                        timestamp,
                    ),
                )
            else:
                old_gen = int(existing["generation"])
                new_gen = old_gen + 1
                prev_host = str(existing["host"])
                prev_sid = existing["session_id"]
                was_active = existing["status"] != "released"
                trigger = "attach-override" if was_active else "start"
                last_handoff_at = timestamp if was_active else None
                cur = conn.execute(
                    """
                    UPDATE coordinator_baton
                    SET generation = ?, host = ?, session_id = ?, attach_id = ?,
                        launch_mode = ?, status = ?, pending_prompt = ?, reason = ?,
                        previous_host = ?, previous_session_id = ?, last_handoff_at = ?,
                        updated_at = ?
                    WHERE workstream = ? AND generation = ?
                    """,
                    (
                        new_gen,
                        norm_host,
                        norm_sid,
                        norm_attach,
                        norm_mode,
                        status,
                        norm_prompt,
                        norm_reason,
                        prev_host,
                        prev_sid,
                        last_handoff_at,
                        timestamp,
                        norm_ws,
                        old_gen,
                    ),
                )
                if cur.rowcount != 1:
                    raise AgReinError(
                        f"coord: concurrent baton modification detected for workstream {norm_ws!r}"
                    )
                if was_active:
                    self._release_outgoing_sessions_in_tx(
                        conn,
                        host=prev_host,
                        session_ids=(prev_sid,),
                        timestamp=timestamp,
                    )

            audit_cur = conn.execute(
                """
                INSERT INTO coordinator_handoffs (
                    workstream, generation, from_host, from_session_id,
                    to_host, to_session_id, trigger, reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm_ws,
                    new_gen,
                    prev_host if trigger == "attach-override" else None,
                    prev_sid if trigger == "attach-override" else None,
                    norm_host,
                    norm_sid,
                    trigger,
                    norm_reason,
                    timestamp,
                ),
            )
            baton_row = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            audit_row = conn.execute(
                "SELECT * FROM coordinator_handoffs WHERE handoff_id = ?",
                (audit_cur.lastrowid,),
            ).fetchone()
            assert baton_row is not None and audit_row is not None
            if before_commit is not None:
                before_commit()
            return _baton_dict(baton_row), _handoff_dict(audit_row)

    def activate_baton(
        self,
        *,
        workstream: str = DEFAULT_WORKSTREAM,
        expected_generation: int,
        session_id: str | None = None,
        attach_id: str | None = None,
        launch_mode: str | None = None,
        clear_pending_prompt: bool = True,
        now: str | None = None,
    ) -> dict[str, object]:
        """Atomically transition a baton to ``active`` (CAS on *expected_generation*)."""
        norm_ws = normalize_workstream(workstream)
        norm_gen = normalize_generation(expected_generation)
        norm_sid = (
            normalize_host_session_id(session_id, field="session_id")
            if session_id is not None
            else None
        )
        norm_attach = (
            normalize_host_session_id(attach_id, field="attach_id")
            if attach_id is not None
            else None
        )
        norm_mode = normalize_launch_mode(launch_mode) if launch_mode is not None else None
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            if existing is None or existing["status"] == "released":
                raise AgReinError(f"attach: no active or pending baton for workstream {norm_ws!r}")
            if int(existing["generation"]) != norm_gen:
                raise AgReinError(
                    f"attach: generation conflict for workstream {norm_ws!r}: "
                    f"expected {norm_gen}, found {existing['generation']} (held by {existing['host']})"
                )

            next_sid = norm_sid if norm_sid is not None else existing["session_id"]
            next_attach = norm_attach if norm_attach is not None else existing["attach_id"]
            next_mode = norm_mode if norm_mode is not None else existing["launch_mode"]
            next_prompt = None if clear_pending_prompt else existing["pending_prompt"]

            cur = conn.execute(
                """
                UPDATE coordinator_baton
                SET status = 'active',
                    session_id = ?,
                    attach_id = ?,
                    launch_mode = ?,
                    pending_prompt = ?,
                    updated_at = ?
                WHERE workstream = ? AND generation = ? AND status != 'released'
                """,
                (next_sid, next_attach, next_mode, next_prompt, timestamp, norm_ws, norm_gen),
            )
            if cur.rowcount != 1:
                raise AgReinError(
                    f"attach: generation conflict for workstream {norm_ws!r} (expected {norm_gen})"
                )
            row = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            assert row is not None
            return _baton_dict(row)

    def handoff_baton(
        self,
        *,
        workstream: str = DEFAULT_WORKSTREAM,
        to_host: str,
        to_session_id: str | None = None,
        to_attach_id: str | None = None,
        launch_mode: str = "tmux",
        pending_prompt: str | None = None,
        trigger: str = "manual",
        reason: str | None = None,
        expected_generation: int | None = None,
        caller_host: str | None = None,
        caller_session_id: str | None = None,
        caller_role: str | None = None,
        now: str | None = None,
    ) -> tuple[dict[str, object], dict[str, object], list[str]]:
        """Atomically transfer a coordinator baton using CAS and append an audit record."""
        norm_ws = normalize_workstream(workstream)
        norm_to_host = normalize_host(to_host, field="to_host")
        norm_to_sid = (
            normalize_host_session_id(to_session_id, field="to_session_id")
            if to_session_id is not None
            else None
        )
        norm_to_attach = (
            normalize_host_session_id(to_attach_id, field="to_attach_id")
            if to_attach_id is not None
            else None
        )
        norm_mode = normalize_launch_mode(launch_mode)
        norm_prompt = (
            normalize_prompt(pending_prompt, field="pending_prompt")
            if pending_prompt is not None
            else None
        )
        norm_trigger = normalize_handoff_trigger(trigger)
        if norm_trigger not in ("manual", "low-credit"):
            raise AgReinError(
                f"trigger: handoff requires 'manual' or 'low-credit', got {trigger!r}"
            )
        norm_reason = normalize_reason(reason) if reason is not None else None
        norm_expected_gen = (
            normalize_generation(expected_generation) if expected_generation is not None else None
        )
        norm_caller_host = (
            normalize_host(caller_host, field="caller_host") if caller_host is not None else None
        )
        norm_caller_sid = (
            normalize_identifier(caller_session_id, field="caller_session_id")
            if caller_session_id is not None
            else None
        )
        norm_caller_role = (
            normalize_role(caller_role, field="caller_role") if caller_role is not None else None
        )
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            if existing is None or existing["status"] == "released":
                raise AgReinError(f"handoff: no active coordinator baton for workstream {norm_ws!r}")

            self._validate_baton_caller(
                conn,
                existing,
                workstream=norm_ws,
                action="handoff",
                expected_generation=norm_expected_gen,
                caller_host=norm_caller_host,
                caller_session_id=norm_caller_sid,
                caller_role=norm_caller_role,
            )

            old_gen = int(existing["generation"])
            new_gen = old_gen + 1
            from_host = str(existing["host"])
            from_sid = existing["session_id"] or (
                norm_caller_sid if norm_caller_host in (None, from_host) else None
            )

            cur = conn.execute(
                """
                UPDATE coordinator_baton
                SET generation = ?,
                    host = ?,
                    session_id = ?,
                    attach_id = ?,
                    launch_mode = ?,
                    status = 'pending_launch',
                    pending_prompt = ?,
                    reason = ?,
                    previous_host = ?,
                    previous_session_id = ?,
                    last_handoff_at = ?,
                    updated_at = ?
                WHERE workstream = ? AND generation = ? AND status != 'released'
                """,
                (
                    new_gen,
                    norm_to_host,
                    norm_to_sid,
                    norm_to_attach,
                    norm_mode,
                    norm_prompt,
                    norm_reason,
                    from_host,
                    from_sid,
                    timestamp,
                    timestamp,
                    norm_ws,
                    old_gen,
                ),
            )
            if cur.rowcount != 1:
                raise AgReinError(
                    f"handoff: generation conflict for workstream {norm_ws!r} (expected {old_gen})"
                )

            audit_cur = conn.execute(
                """
                INSERT INTO coordinator_handoffs (
                    workstream, generation, from_host, from_session_id,
                    to_host, to_session_id, trigger, reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm_ws,
                    new_gen,
                    from_host,
                    from_sid,
                    norm_to_host,
                    norm_to_sid,
                    norm_trigger,
                    norm_reason,
                    timestamp,
                ),
            )

            released_sessions = self._release_outgoing_sessions_in_tx(
                conn,
                host=from_host,
                session_ids=(existing["session_id"], norm_caller_sid),
                timestamp=timestamp,
            )

            baton_row = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            audit_row = conn.execute(
                "SELECT * FROM coordinator_handoffs WHERE handoff_id = ?",
                (audit_cur.lastrowid,),
            ).fetchone()
            assert baton_row is not None and audit_row is not None
            return _baton_dict(baton_row), _handoff_dict(audit_row), released_sessions

    def release_baton(
        self,
        *,
        workstream: str = DEFAULT_WORKSTREAM,
        expected_generation: int | None = None,
        caller_host: str | None = None,
        caller_session_id: str | None = None,
        caller_role: str | None = None,
        reason: str | None = None,
        now: str | None = None,
    ) -> tuple[dict[str, object], list[str]]:
        """Release an active or pending coordinator baton and any matching coordinator session."""
        norm_ws = normalize_workstream(workstream)
        norm_expected_gen = (
            normalize_generation(expected_generation) if expected_generation is not None else None
        )
        norm_caller_host = (
            normalize_host(caller_host, field="caller_host") if caller_host is not None else None
        )
        norm_caller_sid = (
            normalize_identifier(caller_session_id, field="caller_session_id")
            if caller_session_id is not None
            else None
        )
        norm_caller_role = (
            normalize_role(caller_role, field="caller_role") if caller_role is not None else None
        )
        norm_reason = normalize_reason(reason) if reason is not None else None
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            if existing is None or existing["status"] == "released":
                raise AgReinError(f"handoff: no active coordinator baton for workstream {norm_ws!r}")

            self._validate_baton_caller(
                conn,
                existing,
                workstream=norm_ws,
                action="handoff",
                expected_generation=norm_expected_gen,
                caller_host=norm_caller_host,
                caller_session_id=norm_caller_sid,
                caller_role=norm_caller_role,
            )

            old_gen = int(existing["generation"])
            cur = conn.execute(
                """
                UPDATE coordinator_baton
                SET status = 'released',
                    pending_prompt = NULL,
                    reason = COALESCE(?, reason),
                    updated_at = ?
                WHERE workstream = ? AND generation = ? AND status != 'released'
                """,
                (norm_reason, timestamp, norm_ws, old_gen),
            )
            if cur.rowcount != 1:
                raise AgReinError(
                    f"handoff: generation conflict for workstream {norm_ws!r} (expected {old_gen})"
                )

            released_sessions = self._release_outgoing_sessions_in_tx(
                conn,
                host=str(existing["host"]),
                session_ids=(existing["session_id"], norm_caller_sid),
                timestamp=timestamp,
            )

            baton_row = conn.execute(
                "SELECT * FROM coordinator_baton WHERE workstream = ?",
                (norm_ws,),
            ).fetchone()
            assert baton_row is not None
            return _baton_dict(baton_row), released_sessions

    def status(self) -> dict[str, object]:
        """Return the ``agrein-status-v2`` summary across sessions and coordinator batons."""
        snap = self.snapshot()
        return {
            "format": "agrein-status-v2",
            "capture_root": str(self.roots.capture_root),
            "state_root": str(self.roots.state_root),
            "active_sessions": [s for s in snap.sessions if s["status"] == "active"],
            "historical_sessions": [s for s in snap.sessions if s["status"] != "active"],
            "coordinator_batons": list(snap.coordinator_batons),
        }


__all__ = [
    "BATON_LAUNCH_MODES",
    "BATON_STATUSES",
    "DEFAULT_WORKSTREAM",
    "HANDOFF_TRIGGERS",
    "SESSION_STATUSES",
    "TopologySnapshot",
    "TopologyStore",
    "read_snapshot_from_conn",
]
