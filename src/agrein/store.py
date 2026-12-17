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
    DELEGATED_ROLES,
    DISPATCH_STATUSES,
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
    normalize_ref,
    normalize_role,
    normalize_workstream,
    utc_now,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    host TEXT NOT NULL CHECK (host IN ('codex', 'claude', 'agy')),
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('workstream-coordinator', 'epic-coordinator', 'leaf-worker', 'reviewer')),
    parent_session_id TEXT,
    route_id TEXT,
    worker_name TEXT,
    epic TEXT,
    ticket TEXT,
    status TEXT NOT NULL CHECK (status IN ('active', 'released', 'completed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    hosted_by TEXT,
    baton_released_at TEXT,
    PRIMARY KEY (host, session_id)
);

CREATE INDEX IF NOT EXISTS idx_sessions_active_ticket
    ON sessions (status, role, ticket);

CREATE INDEX IF NOT EXISTS idx_sessions_active_epic
    ON sessions (status, role, epic);

CREATE TABLE IF NOT EXISTS planned_dispatches (
    dispatch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id TEXT NOT NULL,
    host_agent TEXT NOT NULL CHECK (host_agent IN ('codex', 'claude', 'agy')),
    target_agent TEXT NOT NULL,
    owner_session_id TEXT,
    route_id TEXT,
    worker_name TEXT,
    child_role TEXT NOT NULL CHECK (child_role IN ('epic-coordinator', 'leaf-worker', 'reviewer')),
    epic TEXT,
    ticket TEXT,
    profile TEXT,
    replaces_route_id TEXT,
    handoff INTEGER NOT NULL DEFAULT 0 CHECK (handoff IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('admitted', 'bound', 'released')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dispatches_active_ticket
    ON planned_dispatches (status, child_role, ticket);

CREATE INDEX IF NOT EXISTS idx_dispatches_active_epic
    ON planned_dispatches (status, child_role, epic);

CREATE UNIQUE INDEX IF NOT EXISTS idx_dispatches_lookup_key
    ON planned_dispatches (decision_id, host_agent, owner_session_id, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS idx_dispatches_lookup_key_without_session
    ON planned_dispatches (decision_id, host_agent, created_at) WHERE owner_session_id IS NULL;

CREATE TABLE IF NOT EXISTS epics (
    epic TEXT PRIMARY KEY,
    multi_ticket INTEGER NOT NULL DEFAULT 1 CHECK (multi_ticket IN (0, 1)),
    registered_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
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


@dataclass(frozen=True)
class TopologySnapshot:
    """In-memory snapshot of topology rows used for read-only and transactional checks."""

    sessions: list[dict[str, object]]
    dispatches: list[dict[str, object]]
    epics: dict[str, dict[str, object]]
    coordinator_batons: list[dict[str, object]] = field(default_factory=list)

    def session(self, host: str, session_id: str) -> dict[str, object] | None:
        for row in self.sessions:
            if row["host"] == host and row["session_id"] == session_id:
                return row
        return None

    def active_sessions(self) -> list[dict[str, object]]:
        return [row for row in self.sessions if row["status"] == "active"]

    def active_dispatches(self) -> list[dict[str, object]]:
        return [row for row in self.dispatches if row["status"] in ("admitted", "bound")]


def _check_db_symlinks(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        refuse_symlink(db_path.parent / f"{db_path.name}{suffix}", label="store")


def _session_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "host": row["host"],
        "session_id": row["session_id"],
        "role": row["role"],
        "parent_session_id": row["parent_session_id"],
        "route_id": row["route_id"],
        "worker_name": row["worker_name"],
        "epic": row["epic"],
        "ticket": row["ticket"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _dispatch_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "dispatch_id": int(row["dispatch_id"]),
        "decision_id": row["decision_id"],
        "host_agent": row["host_agent"],
        "target_agent": row["target_agent"],
        "owner_session_id": row["owner_session_id"],
        "route_id": row["route_id"],
        "worker_name": row["worker_name"],
        "child_role": row["child_role"],
        "epic": row["epic"],
        "ticket": row["ticket"],
        "profile": row["profile"],
        "replaces_route_id": row["replaces_route_id"],
        "handoff": bool(row["handoff"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _epic_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "epic": row["epic"],
        "multi_ticket": bool(row["multi_ticket"]),
        "registered_by": row["registered_by"],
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


_SESSION_COLUMNS_ADDED_LATER = (("hosted_by", "TEXT"), ("baton_released_at", "TEXT"))


def _migrate_session_columns(conn: sqlite3.Connection) -> None:
    """Add the internal ``sessions`` columns that databases written by older releases lack."""
    present = {str(row["name"]) for row in conn.execute("PRAGMA table_info(sessions)")}
    for name, declaration in _SESSION_COLUMNS_ADDED_LATER:
        if name not in present:
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {name} {declaration}")


def _release_session_row_in_tx(
    conn: sqlite3.Connection,
    *,
    host: str,
    session_id: str,
    status: str,
    timestamp: str,
) -> sqlite3.Row | None:
    """Transition an existing session row and release its bound dispatches inside a transaction."""
    existing = conn.execute(
        "SELECT * FROM sessions WHERE host = ? AND session_id = ?",
        (host, session_id),
    ).fetchone()
    if existing is None:
        return None

    conn.execute(
        "UPDATE sessions SET status = ?, updated_at = later_timestamp(updated_at, ?) "
        "WHERE host = ? AND session_id = ?",
        (status, timestamp, host, session_id),
    )

    if existing["route_id"]:
        conn.execute(
            """
            UPDATE planned_dispatches
            SET status = 'released', updated_at = later_timestamp(updated_at, ?)
            WHERE route_id = ? AND status IN ('admitted', 'bound')
            """,
            (timestamp, existing["route_id"]),
        )
    role = existing["role"]
    # Another root's claim may carry the same worker name, ticket, or epic: only the claims this
    # session's own parent (or nobody) owns are its to release.
    parent = existing["parent_session_id"]
    if existing["worker_name"]:
        conn.execute(
            """
            UPDATE planned_dispatches
            SET status = 'released', updated_at = later_timestamp(updated_at, ?)
            WHERE worker_name = ? AND status IN ('admitted', 'bound')
              AND target_agent = ? AND child_role = ? AND epic IS ? AND ticket IS ?
              AND (? IS NULL OR owner_session_id IS NULL OR owner_session_id = ?)
            """,
            (
                timestamp,
                existing["worker_name"],
                host,
                role,
                existing["epic"],
                existing["ticket"],
                parent,
                parent,
            ),
        )

    if role in ("leaf-worker", "reviewer") and existing["ticket"]:
        other = conn.execute(
            """
            SELECT 1 FROM sessions
            WHERE role = ? AND ticket = ? AND status = 'active'
            LIMIT 1
            """,
            (role, existing["ticket"]),
        ).fetchone()
        if other is None:
            conn.execute(
                """
                UPDATE planned_dispatches
                SET status = 'released', updated_at = later_timestamp(updated_at, ?)
                WHERE child_role = ? AND ticket = ? AND status = 'bound'
                  AND (? IS NULL OR owner_session_id IS NULL OR owner_session_id = ?)
                """,
                (timestamp, role, existing["ticket"], parent, parent),
            )
    elif role == "epic-coordinator" and existing["epic"]:
        other = conn.execute(
            """
            SELECT 1 FROM sessions
            WHERE role = 'epic-coordinator' AND epic = ? AND status = 'active'
            LIMIT 1
            """,
            (existing["epic"],),
        ).fetchone()
        if other is None:
            conn.execute(
                """
                UPDATE planned_dispatches
                SET status = 'released', updated_at = later_timestamp(updated_at, ?)
                WHERE child_role = 'epic-coordinator' AND epic = ? AND status = 'bound'
                  AND (? IS NULL OR owner_session_id IS NULL OR owner_session_id = ?)
                """,
                (timestamp, existing["epic"], parent, parent),
            )

    updated = conn.execute(
        "SELECT * FROM sessions WHERE host = ? AND session_id = ?",
        (host, session_id),
    ).fetchone()
    return updated


def _coordinator_superseded_in_tx(conn: sqlite3.Connection, *, host: str, session_id: str) -> bool:
    """Whether a baton has left this coordinator session and no open baton is held by it.

    A baton leaving a coordinator row marks the row (``baton_released_at``), so later holders of
    the workstream cannot erase the fact. Rows written before the mark existed fall back to what
    the baton row and handoff log still say about the session.
    """
    holder = conn.execute(
        """
        SELECT 1 FROM coordinator_baton
        WHERE status != 'released' AND host = ? AND session_id = ?
        LIMIT 1
        """,
        (host, session_id),
    ).fetchone()
    if holder is not None:
        return False
    marked = conn.execute(
        "SELECT 1 FROM sessions WHERE host = ? AND session_id = ? AND baton_released_at IS NOT NULL",
        (host, session_id),
    ).fetchone()
    if marked is not None:
        return True
    named = conn.execute(
        """
        SELECT 1 FROM coordinator_baton
        WHERE (host = :host AND session_id = :sid)
           OR (previous_host = :host AND previous_session_id = :sid)
        UNION ALL
        SELECT 1 FROM coordinator_handoffs
        WHERE (from_host = :host AND from_session_id = :sid)
           OR (to_host = :host AND to_session_id = :sid)
        LIMIT 1
        """,
        {"host": host, "sid": session_id},
    ).fetchone()
    return named is not None


def _release_owned_dispatches_in_tx(
    conn: sqlite3.Connection,
    *,
    host: str,
    session_id: str,
    include_native_admissions: bool,
    timestamp: str,
) -> None:
    """Release open claims of an ended owner that no remaining active session backs.

    A native admission is one the owner would have spawned in-process; it can never be spawned
    once the owner is dead. An admission for another target host, or one carrying a route, may
    belong to a detached CLI worker that is still starting; route close or
    ``agrein dispatch release`` retires those.
    """
    status_clause = "status = 'bound'"
    if include_native_admissions:
        status_clause = (
            "(status = 'bound' OR "
            "(status = 'admitted' AND target_agent = host_agent AND route_id IS NULL))"
        )
    conn.execute(
        f"""
        UPDATE planned_dispatches
        SET status = 'released', updated_at = later_timestamp(updated_at, ?)
        WHERE host_agent = ? AND owner_session_id = ? AND {status_clause}
          AND NOT EXISTS (
              SELECT 1 FROM sessions s
              WHERE s.status = 'active'
                AND (
                    s.route_id = planned_dispatches.route_id
                    OR (s.role = planned_dispatches.child_role
                        AND s.epic IS planned_dispatches.epic
                        AND s.ticket IS planned_dispatches.ticket)
                )
          )
        """,
        (timestamp, host, session_id),
    )


def read_snapshot_from_conn(conn: sqlite3.Connection | None, repo_slug: str | None = None) -> TopologySnapshot:
    """Load all sessions, planned dispatches, epics, and coordinator batons from *conn*."""
    if conn is None:
        return TopologySnapshot(sessions=[], dispatches=[], epics={}, coordinator_batons=[])
    # A whole second sorts before its fractional part once the common UTC suffix is removed.
    sessions = [
        _session_dict(row)
        for row in conn.execute(
            "SELECT * FROM sessions ORDER BY rtrim(created_at, 'Z'), host, session_id"
        ).fetchall()
    ]
    dispatches = [
        _dispatch_dict(row)
        for row in conn.execute(
            "SELECT * FROM planned_dispatches ORDER BY dispatch_id ASC"
        ).fetchall()
    ]
    epics = {
        row["epic"]: _epic_dict(row)
        for row in conn.execute("SELECT * FROM epics ORDER BY epic ASC").fetchall()
    }
    batons: list[dict[str, object]] = []
    if _table_exists(conn, "coordinator_baton"):
        batons = [
            _baton_dict(row)
            for row in conn.execute(
                "SELECT * FROM coordinator_baton ORDER BY workstream ASC"
            ).fetchall()
        ]
    for row in [*sessions, *dispatches, *epics.values()]:
        for field in ("epic", "ticket"):
            if row.get(field) is not None:
                row[field] = normalize_ref(row[field], field=field, repo_slug=repo_slug)
    return TopologySnapshot(
        sessions=sessions,
        dispatches=dispatches,
        epics={str(row["epic"]): row for row in epics.values()},
        coordinator_batons=batons,
    )


class TopologyStore:
    """SQLite-backed session, epic, and planned-dispatch topology store."""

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
                _migrate_session_columns(conn)
                self._canonicalize_stored_refs(conn)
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

    def _canonicalize_stored_refs(self, conn: sqlite3.Connection) -> None:
        """Keep prior registrations comparable after origin-qualified normalization."""
        for table in ("sessions", "planned_dispatches"):
            for field in ("epic", "ticket"):
                for row in conn.execute(f"SELECT DISTINCT {field} FROM {table} WHERE {field} IS NOT NULL").fetchall():
                    ref = normalize_ref(row[0], repo_slug=self.roots.repo_slug)
                    if ref != row[0]:
                        conn.execute(f"UPDATE {table} SET {field} = ? WHERE {field} = ?", (ref, row[0]))
        for row in conn.execute("SELECT * FROM epics").fetchall():
            ref = normalize_ref(row["epic"], repo_slug=self.roots.repo_slug)
            if ref == row["epic"]:
                continue
            conn.execute(
                """INSERT INTO epics VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(epic) DO UPDATE SET multi_ticket = MAX(multi_ticket, excluded.multi_ticket)""",
                (ref, row["multi_ticket"], row["registered_by"], row["created_at"], row["updated_at"]),
            )
            conn.execute("DELETE FROM epics WHERE epic = ?", (row["epic"],))

    def snapshot(self) -> TopologySnapshot:
        """Read all topology tables in one explicit, consistent SQLite transaction."""
        with self._connect_readonly() as conn:
            if conn is None:
                return read_snapshot_from_conn(None)
            conn.execute("BEGIN")
            try:
                result = read_snapshot_from_conn(conn, self.roots.repo_slug)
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
        parent_session_id: str | None = None,
        route_id: str | None = None,
        worker_name: str | None = None,
        epic: str | None = None,
        ticket: str | None = None,
        handoff: bool = False,
        forbid_duplicate_ownership: bool = True,
        unless_baton_superseded: bool = False,
        hosted_by: str | None = None,
        now: str | None = None,
    ) -> dict[str, object]:
        """Register or update a session row, enforcing active ownership uniqueness.

        *hosted_by* names the session whose process hosts this one in-process (a native subagent);
        its end releases the row. A detached worker has no host and outlives its parent. Once set,
        the value is kept across re-registrations that pass none.

        With *unless_baton_superseded*, an existing row that a coordinator baton or its handoff
        log names, but that holds no open baton, is returned unchanged. The check shares the
        write transaction, so a concurrent handoff cannot slip between it and the update.
        """
        norm_host = normalize_host(host)
        norm_sid = normalize_identifier(session_id, field="session_id")
        norm_role = normalize_role(role)
        norm_parent = (
            normalize_identifier(parent_session_id, field="parent_session_id")
            if parent_session_id is not None
            else None
        )
        norm_hosted_by = (
            normalize_identifier(hosted_by, field="hosted_by") if hosted_by is not None else None
        )
        norm_route = (
            normalize_identifier(route_id, field="route_id") if route_id is not None else None
        )
        norm_worker = (
            normalize_identifier(worker_name, field="worker_name")
            if worker_name is not None
            else None
        )
        norm_epic = normalize_ref(epic, field="epic", repo_slug=self.roots.repo_slug) if epic is not None else None
        norm_ticket = normalize_ref(ticket, field="ticket", repo_slug=self.roots.repo_slug) if ticket is not None else None
        if norm_role == "epic-coordinator" and norm_epic is None:
            raise AgReinError("session register: epic-coordinator requires an owned epic (--epic)")
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            if unless_baton_superseded:
                current = conn.execute(
                    "SELECT * FROM sessions WHERE host = ? AND session_id = ?",
                    (norm_host, norm_sid),
                ).fetchone()
                if current is not None and _coordinator_superseded_in_tx(
                    conn, host=norm_host, session_id=norm_sid
                ):
                    return _session_dict(current)

            if forbid_duplicate_ownership and not handoff:
                if norm_role == "leaf-worker" and norm_ticket is not None:
                    conflict = conn.execute(
                        """
                        SELECT host, session_id, route_id FROM sessions
                        WHERE role = 'leaf-worker' AND ticket = ? AND status = 'active'
                          AND NOT (host = ? AND session_id = ?)
                        LIMIT 1
                        """,
                        (norm_ticket, norm_host, norm_sid),
                    ).fetchone()
                    if conflict is not None:
                        raise AgReinError(
                            f"session register: ticket {norm_ticket} is already actively owned by "
                            f"leaf-worker session {conflict['host']}:{conflict['session_id']}; "
                            f"release it with `agrein session release --host {conflict['host']} "
                            f"--session-id {conflict['session_id']}` or pass `--handoff`."
                        )
                elif norm_role == "epic-coordinator" and norm_epic is not None:
                    conflict = conn.execute(
                        """
                        SELECT host, session_id, route_id FROM sessions
                        WHERE role = 'epic-coordinator' AND epic = ? AND status = 'active'
                          AND NOT (host = ? AND session_id = ?)
                        LIMIT 1
                        """,
                        (norm_epic, norm_host, norm_sid),
                    ).fetchone()
                    if conflict is not None:
                        raise AgReinError(
                            f"session register: epic {norm_epic} is already actively owned by "
                            f"epic-coordinator session {conflict['host']}:{conflict['session_id']}; "
                            f"release it with `agrein session release --host {conflict['host']} "
                            f"--session-id {conflict['session_id']}` or pass `--handoff`."
                        )

            existing = conn.execute(
                "SELECT created_at FROM sessions WHERE host = ? AND session_id = ?",
                (norm_host, norm_sid),
            ).fetchone()
            created_at = existing["created_at"] if existing is not None else timestamp

            conn.execute(
                """
                INSERT INTO sessions (
                    host, session_id, role, parent_session_id, route_id, worker_name,
                    epic, ticket, status, created_at, updated_at, hosted_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                ON CONFLICT(host, session_id) DO UPDATE SET
                    role = excluded.role,
                    parent_session_id = excluded.parent_session_id,
                    route_id = excluded.route_id,
                    worker_name = excluded.worker_name,
                    epic = excluded.epic,
                    ticket = excluded.ticket,
                    status = 'active',
                    updated_at = excluded.updated_at,
                    hosted_by = COALESCE(excluded.hosted_by, sessions.hosted_by)
                """,
                (
                    norm_host,
                    norm_sid,
                    norm_role,
                    norm_parent,
                    norm_route,
                    norm_worker,
                    norm_epic,
                    norm_ticket,
                    created_at,
                    timestamp,
                    norm_hosted_by,
                ),
            )

            if norm_role == "epic-coordinator" and norm_epic is not None:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO epics (epic, multi_ticket, registered_by, created_at, updated_at)
                    VALUES (?, 1, ?, ?, ?)
                    """,
                    (norm_epic, f"{norm_host}:{norm_sid}", timestamp, timestamp),
                )

            if norm_role in DELEGATED_ROLES or norm_route is not None:
                self._bind_matching_dispatch(
                    conn,
                    host=norm_host,
                    parent_session_id=norm_parent,
                    role=norm_role,
                    epic=norm_epic,
                    ticket=norm_ticket,
                    route_id=norm_route,
                    worker_name=norm_worker,
                    timestamp=timestamp,
                )

            row = conn.execute(
                "SELECT * FROM sessions WHERE host = ? AND session_id = ?",
                (norm_host, norm_sid),
            ).fetchone()
            assert row is not None
            return _session_dict(row)

    @staticmethod
    def _bind_matching_dispatch(
        conn: sqlite3.Connection,
        *,
        host: str,
        parent_session_id: str | None,
        role: str,
        epic: str | None,
        ticket: str | None,
        route_id: str | None,
        worker_name: str | None,
        timestamp: str,
    ) -> None:
        """Bind an exact route or the oldest matching admission from this parent."""
        match = None
        if route_id is not None:
            exact = conn.execute(
                "SELECT * FROM planned_dispatches WHERE route_id = ? AND status IN ('admitted', 'bound')",
                (route_id,),
            ).fetchall()
            for row in exact:
                if (row["target_agent"] != host or row["child_role"] != role
                    or row["epic"] != epic or row["ticket"] != ticket
                    or (parent_session_id is not None and row["owner_session_id"] != parent_session_id)):
                    raise AgReinError("session register: route conflicts with parent, target host, role, or references")
            if exact:
                match = exact[0]
        if match is None:
            clauses = ["status = 'admitted'", "child_role = ?", "target_agent = ?", "epic IS ?", "ticket IS ?"]
            params: list[object] = [role, host, epic, ticket]
            if parent_session_id is not None:
                clauses.append("owner_session_id = ?")
                params.append(parent_session_id)
            if route_id is not None:
                clauses.append("route_id IS NULL")
            rows = conn.execute(
                f"SELECT * FROM planned_dispatches WHERE {' AND '.join(clauses)} "
                "ORDER BY rtrim(created_at, 'Z'), dispatch_id",
                params,
            ).fetchall()
            if parent_session_id is None and len(rows) > 1:
                raise AgReinError("session register: ambiguous dispatch; pass --parent-session-id or an exact --route-id")
            if rows:
                match = rows[0]
        if match is None and worker_name is not None:
            clauses = ["status = 'bound'", "worker_name = ?", "child_role = ?", "target_agent = ?", "epic IS ?", "ticket IS ?"]
            params = [worker_name, role, host, epic, ticket]
            if parent_session_id is not None:
                clauses.append("owner_session_id = ?")
                params.append(parent_session_id)
            if route_id is not None:
                clauses.append("route_id IS NULL")
            rows = conn.execute(
                f"SELECT * FROM planned_dispatches WHERE {' AND '.join(clauses)} "
                "ORDER BY rtrim(created_at, 'Z'), dispatch_id",
                params,
            ).fetchall()
            if parent_session_id is None and len(rows) > 1:
                raise AgReinError("session register: ambiguous dispatch; pass --parent-session-id or an exact --route-id")
            if rows:
                match = rows[0]
        if match is not None:
            conn.execute(
                """UPDATE planned_dispatches SET status = 'bound',
                route_id = COALESCE(route_id, ?), worker_name = COALESCE(worker_name, ?),
                updated_at = later_timestamp(updated_at, ?)
                WHERE dispatch_id = ?""",
                (route_id, worker_name, timestamp, match["dispatch_id"]),
            )

    def get_session(self, *, host: str, session_id: str) -> dict[str, object] | None:
        """Fetch one session row by ``(host, session_id)``, or ``None`` if absent."""
        norm_host = normalize_host(host)
        norm_sid = normalize_identifier(session_id, field="session_id")
        with self._connect_readonly() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT * FROM sessions WHERE host = ? AND session_id = ?",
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
        """Mark an existing session ``released`` or ``completed`` and release bound dispatches."""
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

    def end_session(
        self,
        *,
        host: str,
        session_id: str,
        now: str | None = None,
    ) -> None:
        """Release an ended session and the in-process subagents it hosts, atomically.

        Only a row recorded as hosted by the ending session (``hosted_by``) dies with it, at any
        depth and through rows already released or completed. A detached worker outlives the
        session that launched it: a CLI-registered or route-launched worker, a detached
        coordinator and the workers under it. It is retired by its own end, its route closing, or
        ``agrein dispatch release``. A ``workstream-coordinator`` row and its subtree are never
        treated as owned by another session.
        """
        norm_host = normalize_host(host)
        norm_sid = normalize_identifier(session_id, field="session_id")
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
            rows = conn.execute(
                "SELECT host, session_id, role, parent_session_id, hosted_by FROM sessions"
            ).fetchall()
            hosts_with_id = {row["host"] for row in rows if row["session_id"] == norm_sid}
            if hosts_with_id and norm_host not in hosts_with_id:
                # The same ID belongs to another host's session, and so do its children.
                return

            ended = next(
                (r for r in rows if r["host"] == norm_host and r["session_id"] == norm_sid), None
            )
            # A subagent-scoped end names a subagent; the host process it runs in registers the
            # subagents it spawns, so those carry the host's ID rather than the subagent's.
            scope = ended["hosted_by"] if ended is not None else None
            by_host: dict[str, list[sqlite3.Row]] = {}
            by_parent: dict[str, list[sqlite3.Row]] = {}
            for row in rows:
                if (
                    row["host"] != norm_host
                    or row["hosted_by"] is None
                    or row["role"] == "workstream-coordinator"
                ):
                    continue
                by_host.setdefault(row["hosted_by"], []).append(row)
                if scope is not None and row["hosted_by"] == scope and row["parent_session_id"] is not None:
                    by_parent.setdefault(row["parent_session_id"], []).append(row)
            descendants: list[str] = []
            seen = {norm_sid}
            frontier = [norm_sid]
            while frontier:
                current = frontier.pop()
                for row in (*by_host.get(current, ()), *by_parent.get(current, ())):
                    if row["session_id"] in seen:
                        continue
                    seen.add(row["session_id"])
                    descendants.append(row["session_id"])
                    frontier.append(row["session_id"])

            for row_sid in (norm_sid, *descendants):
                active = conn.execute(
                    "SELECT 1 FROM sessions WHERE host = ? AND session_id = ? AND status = 'active'",
                    (norm_host, row_sid),
                ).fetchone()
                if active is not None:
                    _release_session_row_in_tx(
                        conn, host=norm_host, session_id=row_sid, status="released", timestamp=timestamp
                    )
            for row_sid in (norm_sid, *descendants):
                _release_owned_dispatches_in_tx(
                    conn,
                    host=norm_host,
                    session_id=row_sid,
                    include_native_admissions=row_sid != norm_sid,
                    timestamp=timestamp,
                )

    def register_epic(
        self,
        epic: str,
        *,
        multi_ticket: bool = True,
        registered_by: str | None = None,
        host: str | None = None,
        session_id: str | None = None,
        now: str | None = None,
    ) -> dict[str, object]:
        """Register or update an epic's single-ticket vs. multi-ticket classification."""
        norm_epic = normalize_ref(epic, field="epic", repo_slug=self.roots.repo_slug)
        if registered_by and ":" in registered_by and session_id is None:
            host, session_id = registered_by.split(":", 1)
        norm_host = normalize_host(host or "codex")
        norm_sid = normalize_identifier(session_id, field="session_id") if session_id is not None else None
        norm_by = (
            normalize_identifier(registered_by, field="registered_by")
            if registered_by is not None
            else None
        )
        timestamp = utc_now(now)
        flag = 1 if multi_ticket else 0

        with self.write_transaction() as conn:
            if norm_sid is not None:
                actor = conn.execute("SELECT role FROM sessions WHERE host = ? AND session_id = ?", (norm_host, norm_sid)).fetchone()
                if actor is None:
                    raise AgReinError(f"session not found: {norm_host}:{norm_sid}")
                if actor["role"] in ("leaf-worker", "reviewer"):
                    raise AgReinError(f"session {norm_host}:{norm_sid} has role '{actor['role']}' and cannot register epics")
                norm_by = f"{norm_host}:{norm_sid}"
            else:
                norm_by = norm_by or "operator"
            existing = conn.execute(
                "SELECT created_at, registered_by FROM epics WHERE epic = ?",
                (norm_epic,),
            ).fetchone()
            created_at = existing["created_at"] if existing is not None else timestamp
            final_by = norm_by if norm_by is not None else (
                existing["registered_by"] if existing is not None else None
            )
            conn.execute(
                """
                INSERT INTO epics (epic, multi_ticket, registered_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(epic) DO UPDATE SET
                    multi_ticket = excluded.multi_ticket,
                    registered_by = excluded.registered_by,
                    updated_at = excluded.updated_at
                """,
                (norm_epic, flag, final_by, created_at, timestamp),
            )
            row = conn.execute("SELECT * FROM epics WHERE epic = ?", (norm_epic,)).fetchone()
            assert row is not None
            return _epic_dict(row)

    def bind_dispatch(
        self,
        dispatch_id: int,
        *,
        route_id: str | None = None,
        worker_name: str | None = None,
        owner_session_id: str | None = None,
        status: str | None = None,
        now: str | None = None,
    ) -> dict[str, object] | None:
        """Bind a route ID, worker name, owner session, or status onto an open planned dispatch."""
        if not isinstance(dispatch_id, int) or isinstance(dispatch_id, bool) or dispatch_id <= 0:
            raise AgReinError("dispatch_id: expected a positive integer")
        norm_route = normalize_identifier(route_id, field="route_id") if route_id is not None else None
        norm_worker = normalize_identifier(worker_name, field="worker_name") if worker_name is not None else None
        norm_owner = (
            normalize_identifier(owner_session_id, field="owner_session_id")
            if owner_session_id is not None
            else None
        )
        if status is not None and status not in DISPATCH_STATUSES:
            raise AgReinError(f"status: invalid dispatch status {status!r}")
        timestamp = utc_now(now)
        with self.write_transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM planned_dispatches WHERE dispatch_id = ?",
                (dispatch_id,),
            ).fetchone()
            if existing is None or existing["status"] == "released":
                return None
            if norm_route is not None and existing["route_id"] is not None and existing["route_id"] != norm_route:
                raise AgReinError(
                    f"dispatch #{dispatch_id} already bound to route {existing['route_id']} (cannot rebind to {norm_route})"
                )
            conn.execute(
                """UPDATE planned_dispatches
                   SET route_id = COALESCE(route_id, ?),
                       worker_name = COALESCE(worker_name, ?),
                       owner_session_id = COALESCE(owner_session_id, ?),
                       status = COALESCE(?, status),
                       updated_at = later_timestamp(updated_at, ?)
                   WHERE dispatch_id = ?""",
                (norm_route, norm_worker, norm_owner, status, timestamp, dispatch_id),
            )
            updated = conn.execute(
                "SELECT * FROM planned_dispatches WHERE dispatch_id = ?",
                (dispatch_id,),
            ).fetchone()
            assert updated is not None
            return _dispatch_dict(updated)

    def release_worker_dispatches(
        self,
        *,
        worker_name: str | None = None,
        route_id: str | None = None,
        parent_session_id: str | None = None,
        now: str | None = None,
    ) -> list[int]:
        """Release open dispatches matching *worker_name* or *route_id* (optionally scoped by parent)."""
        norm_worker = normalize_identifier(worker_name, field="worker_name") if worker_name is not None else None
        norm_route = normalize_identifier(route_id, field="route_id") if route_id is not None else None
        norm_parent = (
            normalize_identifier(parent_session_id, field="parent_session_id")
            if parent_session_id is not None
            else None
        )
        if norm_worker is None and norm_route is None:
            return []
        timestamp = utc_now(now)
        with self.write_transaction() as conn:
            clauses = ["status IN ('admitted', 'bound')"]
            params: list[object] = []
            if norm_worker is not None:
                clauses.append("worker_name = ?")
                params.append(norm_worker)
            if norm_route is not None:
                clauses.append("route_id = ?")
                params.append(norm_route)
            if norm_parent is not None:
                clauses.append("(owner_session_id = ? OR owner_session_id IS NULL)")
                params.append(norm_parent)
            where = " AND ".join(clauses)
            rows = conn.execute(f"SELECT dispatch_id FROM planned_dispatches WHERE {where}", params).fetchall()
            if not rows:
                return []
            conn.execute(
                f"UPDATE planned_dispatches SET status = 'released', updated_at = later_timestamp(updated_at, ?) "
                f"WHERE {where}",
                [timestamp, *params],
            )
            return [int(row["dispatch_id"]) for row in rows]

    def release_dispatches(
        self, *, dispatch_id: int | None = None, decision_id: str | None = None,
        route_id: str | None = None, now: str | None = None,
    ) -> dict[str, object]:
        """Release explicit dispatch claims when a plan never acquired a visible route."""
        selectors = [("dispatch_id", dispatch_id), ("decision_id", decision_id), ("route_id", route_id)]
        selected = [(field, value) for field, value in selectors if value is not None]
        if len(selected) != 1:
            raise AgReinError("dispatch release: select exactly one dispatch, decision, or route ID")
        field, value = selected[0]
        if field == "dispatch_id":
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise AgReinError("dispatch_id: expected a positive integer")
        else:
            value = normalize_identifier(value, field=field)
        with self.write_transaction() as conn:
            rows = conn.execute(f"SELECT dispatch_id FROM planned_dispatches WHERE {field} = ?", (value,)).fetchall()
            if not rows:
                raise AgReinError(f"dispatch not found: {value}")
            conn.execute(
                f"""UPDATE planned_dispatches SET status = 'released', updated_at = later_timestamp(updated_at, ?)
                    WHERE {field} = ?""",
                (utc_now(now), value),
            )
            return {"format": "agrein-dispatch-release-v1", "released_dispatch_ids": [row[0] for row in rows]}

    def list_epics(self) -> list[dict[str, object]]:
        """List all registered epics sorted by identifier."""
        snap = self.snapshot()
        return list(snap.epics.values())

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
            if existing is None or existing["role"] != "workstream-coordinator":
                continue
            conn.execute(
                "UPDATE sessions SET baton_released_at = ? WHERE host = ? AND session_id = ?",
                (timestamp, host, sid),
            )
            if existing["status"] == "active":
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
        """Return the ``agrein-status-v1`` summary across sessions, dispatches, epics, and batons."""
        snap = self.snapshot()
        active_sessions = [s for s in snap.sessions if s["status"] == "active"]
        historical_sessions = [s for s in snap.sessions if s["status"] != "active"]
        admitted_dispatches = [d for d in snap.dispatches if d["status"] in ("admitted", "bound")]
        historical_dispatches = [d for d in snap.dispatches if d["status"] == "released"]
        return {
            "format": "agrein-status-v1",
            "capture_root": str(self.roots.capture_root),
            "state_root": str(self.roots.state_root),
            "active_sessions": active_sessions,
            "historical_sessions": historical_sessions,
            "admitted_dispatches": admitted_dispatches,
            "historical_dispatches": historical_dispatches,
            "epics": list(snap.epics.values()),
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
