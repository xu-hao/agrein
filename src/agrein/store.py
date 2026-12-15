"""Durable SQLite topology state store (``<state_root>/topology.sqlite3``)."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3

from .files import refuse_symlink
from .state import StateRoots, check_identity, claim, identity_locked, validate_store_dir
from .validation import (
    DELEGATED_ROLES,
    SESSION_STATUSES,
    AgReinError,
    normalize_host,
    normalize_identifier,
    normalize_ref,
    normalize_role,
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

CREATE TABLE IF NOT EXISTS epics (
    epic TEXT PRIMARY KEY,
    multi_ticket INTEGER NOT NULL DEFAULT 1 CHECK (multi_ticket IN (0, 1)),
    registered_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class TopologySnapshot:
    """In-memory snapshot of topology rows used for read-only and transactional checks."""

    sessions: list[dict[str, object]]
    dispatches: list[dict[str, object]]
    epics: dict[str, dict[str, object]]

    def active_session(self, host: str, session_id: str) -> dict[str, object] | None:
        for row in self.sessions:
            if row["host"] == host and row["session_id"] == session_id and row["status"] == "active":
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


def read_snapshot_from_conn(conn: sqlite3.Connection | None) -> TopologySnapshot:
    """Load all sessions, planned dispatches, and epics from *conn* (or empty if ``None``)."""
    if conn is None:
        return TopologySnapshot(sessions=[], dispatches=[], epics={})
    sessions = [
        _session_dict(row)
        for row in conn.execute(
            "SELECT * FROM sessions ORDER BY created_at ASC, host ASC, session_id ASC"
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
    return TopologySnapshot(sessions=sessions, dispatches=dispatches, epics=epics)


class TopologyStore:
    """SQLite-backed session, epic, and planned-dispatch topology store."""

    def __init__(self, roots: StateRoots) -> None:
        self.roots = roots

    @property
    def db_path(self) -> Path:
        return self.roots.database_path

    @contextmanager
    def _connect_readonly(self) -> Iterator[sqlite3.Connection | None]:
        validate_store_dir(self.roots.state_root, self.roots.capture_root)
        check_identity(self.roots)
        _check_db_symlinks(self.db_path)
        if not self.db_path.exists():
            yield None
            return
        if not self.db_path.is_file():
            raise AgReinError(f"store: expected a regular database file at {self.db_path}")
        conn: sqlite3.Connection | None = None
        try:
            if os.access(self.roots.state_root, os.W_OK) and os.access(self.db_path, os.W_OK):
                conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
            else:
                conn = sqlite3.connect(
                    self.db_path.resolve().as_uri() + "?mode=ro",
                    uri=True,
                    timeout=30.0,
                    isolation_level=None,
                )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 30000")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA query_only = ON")
            yield conn
        except sqlite3.Error as exc:
            raise AgReinError(f"store: {self.db_path}: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Claim the store, open WAL SQLite, initialize schema, and wrap in ``BEGIN IMMEDIATE``."""
        with identity_locked(self.roots):
            claim(self.roots)
        _check_db_symlinks(self.db_path)
        if self.db_path.exists() and not self.db_path.is_file():
            raise AgReinError(f"store: expected a regular database file at {self.db_path}")
        conn: sqlite3.Connection | None = None
        in_tx = False
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 30000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")
            in_tx = True
            for statement in _SCHEMA_SQL.strip().split(";"):
                stmt = statement.strip()
                if stmt:
                    conn.execute(stmt)
            yield conn
            conn.commit()
            in_tx = False
        except sqlite3.Error as exc:
            if conn is not None and in_tx:
                conn.rollback()
            raise AgReinError(f"store: {self.db_path}: {exc}") from exc
        except BaseException:
            if conn is not None and in_tx:
                conn.rollback()
            raise
        finally:
            if conn is not None:
                conn.close()

    def snapshot(self) -> TopologySnapshot:
        """Read a consistent read-only snapshot without creating files on disk."""
        with self._connect_readonly() as conn:
            return read_snapshot_from_conn(conn)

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
        now: str | None = None,
    ) -> dict[str, object]:
        """Register or update a session row, enforcing active ownership uniqueness."""
        norm_host = normalize_host(host)
        norm_sid = normalize_identifier(session_id, field="session_id")
        norm_role = normalize_role(role)
        norm_parent = (
            normalize_identifier(parent_session_id, field="parent_session_id")
            if parent_session_id is not None
            else None
        )
        norm_route = (
            normalize_identifier(route_id, field="route_id") if route_id is not None else None
        )
        norm_worker = (
            normalize_identifier(worker_name, field="worker_name")
            if worker_name is not None
            else None
        )
        norm_epic = normalize_ref(epic, field="epic") if epic is not None else None
        norm_ticket = normalize_ref(ticket, field="ticket") if ticket is not None else None
        timestamp = utc_now(now)

        with self.write_transaction() as conn:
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
                    epic, ticket, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                ON CONFLICT(host, session_id) DO UPDATE SET
                    role = excluded.role,
                    parent_session_id = excluded.parent_session_id,
                    route_id = excluded.route_id,
                    worker_name = excluded.worker_name,
                    epic = excluded.epic,
                    ticket = excluded.ticket,
                    status = 'active',
                    updated_at = excluded.updated_at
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

            if norm_role in DELEGATED_ROLES:
                self._bind_matching_dispatch(
                    conn,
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
        role: str,
        epic: str | None,
        ticket: str | None,
        route_id: str | None,
        worker_name: str | None,
        timestamp: str,
    ) -> None:
        """Transition the newest matching ``admitted`` dispatch to ``bound``."""
        clauses = ["status = 'admitted'", "child_role = ?"]
        params: list[object] = [role]
        if role == "epic-coordinator":
            if epic is None:
                return
            clauses.append("epic = ?")
            params.append(epic)
        else:
            if ticket is None:
                return
            clauses.append("ticket = ?")
            params.append(ticket)
        if route_id is not None:
            clauses.append("(route_id = ? OR route_id IS NULL)")
            params.append(route_id)
        where = " AND ".join(clauses)
        match = conn.execute(
            f"SELECT dispatch_id FROM planned_dispatches WHERE {where} ORDER BY dispatch_id DESC LIMIT 1",
            params,
        ).fetchone()
        if match is not None:
            conn.execute(
                """
                UPDATE planned_dispatches
                SET status = 'bound',
                    route_id = COALESCE(route_id, ?),
                    worker_name = COALESCE(worker_name, ?),
                    updated_at = ?
                WHERE dispatch_id = ?
                """,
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
            existing = conn.execute(
                "SELECT * FROM sessions WHERE host = ? AND session_id = ?",
                (norm_host, norm_sid),
            ).fetchone()
            if existing is None:
                raise AgReinError(f"session not found: {norm_host}:{norm_sid}")

            conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE host = ? AND session_id = ?",
                (status, timestamp, norm_host, norm_sid),
            )

            if existing["route_id"]:
                conn.execute(
                    """
                    UPDATE planned_dispatches
                    SET status = 'released', updated_at = ?
                    WHERE route_id = ? AND status IN ('admitted', 'bound')
                    """,
                    (timestamp, existing["route_id"]),
                )
            if existing["worker_name"]:
                conn.execute(
                    """
                    UPDATE planned_dispatches
                    SET status = 'released', updated_at = ?
                    WHERE worker_name = ? AND status IN ('admitted', 'bound')
                    """,
                    (timestamp, existing["worker_name"]),
                )

            role = existing["role"]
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
                        SET status = 'released', updated_at = ?
                        WHERE child_role = ? AND ticket = ? AND status = 'bound'
                        """,
                        (timestamp, role, existing["ticket"]),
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
                        SET status = 'released', updated_at = ?
                        WHERE child_role = 'epic-coordinator' AND epic = ? AND status = 'bound'
                        """,
                        (timestamp, existing["epic"]),
                    )

            updated = conn.execute(
                "SELECT * FROM sessions WHERE host = ? AND session_id = ?",
                (norm_host, norm_sid),
            ).fetchone()
            assert updated is not None
            return _session_dict(updated)

    def register_epic(
        self,
        epic: str,
        *,
        multi_ticket: bool = True,
        registered_by: str | None = None,
        now: str | None = None,
    ) -> dict[str, object]:
        """Register or update an epic's single-ticket vs. multi-ticket classification."""
        norm_epic = normalize_ref(epic, field="epic")
        norm_by = (
            normalize_identifier(registered_by, field="registered_by")
            if registered_by is not None
            else None
        )
        timestamp = utc_now(now)
        flag = 1 if multi_ticket else 0

        with self.write_transaction() as conn:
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

    def list_epics(self) -> list[dict[str, object]]:
        """List all registered epics sorted by identifier."""
        snap = self.snapshot()
        return list(snap.epics.values())

    def status(self) -> dict[str, object]:
        """Return the ``agrein-status-v1`` summary across sessions, dispatches, and epics."""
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
        }


__all__ = [
    "SESSION_STATUSES",
    "TopologySnapshot",
    "TopologyStore",
    "read_snapshot_from_conn",
]
