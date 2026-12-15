"""Layer 1 ``agrein pre-plan`` admission enforcement for ``agroute-pre-plan-v1``."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import shlex

from .config import Config
from .files import refuse_symlink
from .store import TopologySnapshot, TopologyStore, read_snapshot_from_conn
from .validation import (
    AgReinError,
    later_timestamp,
    normalize_host,
    normalize_identifier,
    normalize_profile_name,
    normalize_ref,
    normalize_role,
    parse_iso_utc,
    utc_now,
)

PRE_PLAN_INPUT_FORMAT = "agroute-pre-plan-v1"
PRE_PLAN_RESULT_FORMAT = "agrein-pre-plan-result-v1"

_SESSION_ENV_VARS: tuple[str, ...] = (
    "AGREIN_SESSION_ID",
    "CLAUDE_SESSION_ID",
    "CODEX_THREAD_ID",
    "AGY_CONVERSATION_ID",
    "ANTIGRAVITY_CONVERSATION_ID",
)
_CLOSED_ROUTE_STATUSES = frozenset({"closed", "replaced", "cancelled", "completed", "settled", "done", "switched", "stale"})


class PrePlanError(AgReinError):
    """Fail-closed admission refusal emitted as ``agrein pre-plan: <message>``."""


@dataclass(frozen=True)
class ParsedPrePlan:
    """Validated ``agroute-pre-plan-v1`` fields."""

    decision_id: str
    host_agent: str
    target_agent: str
    evaluated_at: str
    timestamp: str
    profile: str | None
    replaces: str | None
    meta: dict[str, str]
    owner_host: str
    owner_session_id: str | None
    active_routes: list[dict[str, object]]
    capture_root: str | None
    router_state_root: Path | None
    repo_slug: str | None


@dataclass(frozen=True)
class CallerContext:
    """Resolved caller session identity and delegation role."""

    host: str
    session_id: str | None
    role: str
    epic: str | None
    ticket: str | None
    auto_register: bool


@dataclass(frozen=True)
class TargetContext:
    """Validated child target role, epic/ticket ownership, and flags."""

    child_role: str
    epic: str | None
    ticket: str | None
    handoff: bool


@dataclass(frozen=True)
class EvaluationPlan:
    """Validated admission decision ready to commit."""

    caller: CallerContext
    target: TargetContext


def _parse_bool_meta(meta: Mapping[str, str], key: str) -> bool:
    raw = meta.get(key)
    if raw is None:
        return False
    lowered = raw.strip().lower()
    if lowered in ("true", "1"):
        return True
    if lowered in ("false", "0"):
        return False
    raise PrePlanError(
        f"invalid meta.{key} ({raw!r}); expected 'true', 'false', '1', or '0'"
    )


def parse_pre_plan_json(raw_text: str) -> dict[str, object]:
    """Parse raw stdin JSON into a dict, failing closed on any syntax or type error."""
    if not raw_text or not raw_text.strip():
        raise PrePlanError("empty stdin; expected an agroute-pre-plan-v1 JSON object")
    try:
        data = json.loads(raw_text)
    except ValueError as exc:
        raise PrePlanError(f"invalid JSON payload on stdin: {exc}") from exc
    if not isinstance(data, dict):
        raise PrePlanError("stdin payload must be a JSON object")
    return data


def _validate_owner(value: object, *, field: str) -> tuple[str, str]:
    if not isinstance(value, dict):
        raise PrePlanError(f"payload field '{field}' must be a JSON object or null")
    try:
        return (normalize_host(value.get("host"), field=f"{field}.host"),
                normalize_identifier(value.get("session_id"), field=f"{field}.session_id"))
    except AgReinError as exc:
        raise PrePlanError(str(exc)) from exc


def _validate_meta(value: object, *, field: str, repo_slug: str | None) -> dict[str, str]:
    if not isinstance(value, dict):
        raise PrePlanError(f"payload field '{field}' must be a JSON object mapping strings to strings")
    meta = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise PrePlanError(f"payload field '{field}' must map string keys to string values")
        try:
            meta[key] = normalize_ref(item, field=f"{field}.{key}", repo_slug=repo_slug) if key in ("epic", "ticket") else item
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc
    return meta


def validate_pre_plan_payload(
    payload: Mapping[str, object],
    *,
    env: Mapping[str, str] | None = None,
    now: str | None = None,
    repo_slug: str | None = None,
) -> ParsedPrePlan:
    """Validate ``agroute-pre-plan-v1`` payload schema and types."""
    env_map = os.environ if env is None else env
    fmt = payload.get("format")
    if fmt != PRE_PLAN_INPUT_FORMAT:
        raise PrePlanError(
            f"unsupported payload format {fmt!r} (expected {PRE_PLAN_INPUT_FORMAT!r})"
        )

    try:
        host_agent = normalize_host(payload.get("host_agent"), field="host_agent")
        target_agent = normalize_host(payload.get("target_agent"), field="target_agent")
        decision_id = normalize_identifier(payload.get("decision_id"), field="decision_id")
    except AgReinError as exc:
        raise PrePlanError(str(exc)) from exc

    try:
        evaluated_at = parse_iso_utc(payload.get("evaluated_at"), field="evaluated_at")
        timestamp = utc_now(now) if now is not None else evaluated_at
    except AgReinError as exc:
        raise PrePlanError(str(exc)) from exc

    raw_profile = payload.get("profile")
    profile: str | None = None
    if raw_profile is not None:
        try:
            profile = normalize_profile_name(raw_profile, field="profile")
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc

    raw_replaces = payload.get("replaces")
    replaces: str | None = None
    if raw_replaces is not None:
        try:
            replaces = normalize_identifier(raw_replaces, field="replaces")
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc

    meta = _validate_meta(payload.get("meta"), field="meta", repo_slug=repo_slug)
    raw_owner = payload.get("owner_session")
    owner_host = host_agent
    owner_sid: str | None = None
    if raw_owner is not None:
        owner_host, owner_sid = _validate_owner(raw_owner, field="owner_session")

    if owner_sid is None:
        for var in _SESSION_ENV_VARS:
            candidate = env_map.get(var)
            if candidate and candidate.strip():
                try:
                    owner_sid = normalize_identifier(candidate, field=var)
                except AgReinError as exc:
                    raise PrePlanError(str(exc)) from exc
                break

    raw_routes = payload.get("active_routes")
    if not isinstance(raw_routes, list) or not all(isinstance(item, dict) for item in raw_routes):
        raise PrePlanError("payload field 'active_routes' must be a list of JSON objects")
    active_routes = []
    for index, entry in enumerate(raw_routes):
        route = dict(entry)
        prefix = f"active_routes[{index}]"
        try:
            if "route_id" in route:
                route["route_id"] = normalize_identifier(route["route_id"], field=f"{prefix}.route_id")
            if route.get("decision_id") is not None:
                route["decision_id"] = normalize_identifier(route["decision_id"], field=f"{prefix}.decision_id")
            for key in ("host_agent", "target_agent"):
                if key in route:
                    route[key] = normalize_host(route[key], field=f"{prefix}.{key}")
            if "created_at" in route:
                route["created_at"] = parse_iso_utc(route["created_at"], field=f"{prefix}.created_at")
            if "meta" in route:
                route["meta"] = _validate_meta(route["meta"], field=f"{prefix}.meta", repo_slug=repo_slug)
            if route.get("owner_session") is not None:
                host, sid = _validate_owner(route["owner_session"], field=f"{prefix}.owner_session")
                route["owner_session"] = {"host": host, "session_id": sid}
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc
        active_routes.append(route)

    raw_capture = payload.get("capture_root")
    capture_root: str | None = None
    if raw_capture is not None:
        if not isinstance(raw_capture, str) or not raw_capture.strip():
            raise PrePlanError("payload field 'capture_root' must be a non-empty string or null")
        capture_root = raw_capture.strip()

    return ParsedPrePlan(
        decision_id=decision_id,
        host_agent=host_agent,
        target_agent=target_agent,
        evaluated_at=evaluated_at,
        timestamp=timestamp,
        profile=profile,
        replaces=replaces,
        meta=meta,
        owner_host=owner_host,
        owner_session_id=owner_sid,
        active_routes=active_routes,
        capture_root=capture_root,
        router_state_root=Path(payload["state_root"]) if isinstance(payload.get("state_root"), str) and payload["state_root"].strip() else None,
        repo_slug=repo_slug,
    )


def choose_pre_plan_start_dir(capture_root_hint: str | None, cwd: Path | None = None) -> Path:
    """Choose the project path for config and root discovery without resolving symlinks."""
    current = cwd if cwd is not None else Path.cwd()
    if capture_root_hint:
        candidate = Path(capture_root_hint)
        if candidate.is_dir() and (
            (candidate / ".git").exists()
            or (candidate / "agrein.toml").is_file()
            or not (current / ".git").exists()
        ):
            return candidate
    return current


def _resolve_caller(
    parsed: ParsedPrePlan,
    snapshot: TopologySnapshot,
    env: Mapping[str, str],
) -> CallerContext:
    if parsed.owner_session_id is not None:
        active = snapshot.session(parsed.owner_host, parsed.owner_session_id)
        if active is not None:
            return CallerContext(
                host=parsed.owner_host,
                session_id=parsed.owner_session_id,
                role=str(active["role"]),
                epic=str(active["epic"]) if active["epic"] is not None else None,
                ticket=str(active["ticket"]) if active["ticket"] is not None else None,
                auto_register=False,
            )

    env_role = env.get("AGREIN_ROLE")
    if env_role is not None and env_role.strip():
        try:
            role = normalize_role(env_role, field="AGREIN_ROLE")
            epic = normalize_ref(env["AGREIN_EPIC"], field="AGREIN_EPIC", repo_slug=parsed.repo_slug) if env.get("AGREIN_EPIC") else None
            ticket = (
                normalize_ref(env["AGREIN_TICKET"], field="AGREIN_TICKET", repo_slug=parsed.repo_slug)
                if env.get("AGREIN_TICKET")
                else None
            )
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc
        return CallerContext(
            host=parsed.owner_host,
            session_id=parsed.owner_session_id,
            role=role,
            epic=epic,
            ticket=ticket,
            auto_register=parsed.owner_session_id is not None,
        )

    return CallerContext(
        host=parsed.owner_host,
        session_id=parsed.owner_session_id,
        role="workstream-coordinator",
        epic=None,
        ticket=None,
        auto_register=parsed.owner_session_id is not None,
    )


def _validate_target_meta(parsed: ParsedPrePlan, caller: CallerContext) -> TargetContext:
    raw_role = parsed.meta.get("role")
    if raw_role is None or not raw_role.strip():
        raise PrePlanError(
            "missing meta.role; pass --meta role=<epic-coordinator|leaf-worker|reviewer> "
            "(plus --meta epic=#N and/or --meta ticket=#M) to agr plan."
        )
    try:
        child_role = normalize_role(raw_role, allow_workstream=False, field="meta.role")
    except AgReinError as exc:
        raise PrePlanError(
            f"{exc}; pass --meta role=<epic-coordinator|leaf-worker|reviewer> "
            "(plus --meta epic=#N and/or --meta ticket=#M) to agr plan."
        ) from exc

    meta_epic: str | None = None
    if "epic" in parsed.meta:
        try:
            meta_epic = normalize_ref(parsed.meta["epic"], field="meta.epic", repo_slug=parsed.repo_slug)
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc

    meta_ticket: str | None = None
    if "ticket" in parsed.meta:
        try:
            meta_ticket = normalize_ref(parsed.meta["ticket"], field="meta.ticket", repo_slug=parsed.repo_slug)
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc

    handoff = _parse_bool_meta(parsed.meta, "handoff")

    if child_role == "epic-coordinator":
        if meta_epic is None:
            raise PrePlanError(
                "role 'epic-coordinator' requires meta.epic; "
                "re-run agr plan with --meta role=epic-coordinator --meta epic=#N."
            )
        if meta_ticket is not None:
            raise PrePlanError(
                f"role 'epic-coordinator' owns an epic and must not set meta.ticket ({meta_ticket}); "
                "omit --meta ticket or dispatch --meta role=leaf-worker."
            )
        return TargetContext(
            child_role=child_role,
            epic=meta_epic,
            ticket=None,
            handoff=handoff,
        )

    # leaf-worker or reviewer
    if meta_ticket is None:
        raise PrePlanError(
            f"role '{child_role}' requires meta.ticket; re-run agr plan with "
            f"--meta role={child_role} --meta ticket=#M (and --meta epic=#N if under an epic)."
        )

    effective_epic = meta_epic
    if caller.role == "epic-coordinator":
        if effective_epic is None:
            effective_epic = caller.epic
        elif caller.epic is not None and effective_epic != caller.epic:
            raise PrePlanError(
                f"epic-coordinator owning epic {caller.epic} cannot dispatch {child_role} "
                f"for ticket {meta_ticket} under different epic {effective_epic}; "
                f"dispatch a child epic-coordinator with --meta role=epic-coordinator "
                f"--meta {shlex.quote('epic=' + effective_epic)} or delegate from the coordinator owning {effective_epic}."
            )

    return TargetContext(
        child_role=child_role,
        epic=effective_epic,
        ticket=meta_ticket,
        handoff=handoff,
    )


def _extract_route_ownership(
    entry: Mapping[str, object],
) -> tuple[str | None, str | None, str | None, str | None]:
    """Safely parse ``(route_id, role, epic, ticket)`` from an ``active_routes`` entry."""
    raw_status = entry.get("route_status")
    if isinstance(raw_status, str) and raw_status.strip().lower() in _CLOSED_ROUTE_STATUSES:
        return None, None, None, None
    raw_id = entry.get("route_id")
    route_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else None
    raw_meta = entry.get("meta")
    if not isinstance(raw_meta, dict):
        return route_id, None, None, None
    role: str | None = None
    epic: str | None = None
    ticket: str | None = None
    if isinstance(raw_meta.get("role"), str):
        try:
            role = normalize_role(raw_meta["role"], allow_workstream=False)
        except AgReinError:
            role = None
    if isinstance(raw_meta.get("epic"), str):
        try:
            epic = normalize_ref(raw_meta["epic"])
        except AgReinError:
            epic = None
    if isinstance(raw_meta.get("ticket"), str):
        try:
            ticket = normalize_ref(raw_meta["ticket"])
        except AgReinError:
            ticket = None
    return route_id, role, epic, ticket


def read_router_records_at(
    router_state_root: Path | None,
    *,
    repo_slug: str | None = None,
    fail_open: bool = False,
) -> tuple[list[dict[str, object]], set[str]]:
    """Read the companion ``routes.sqlite3`` event log safely with symlink refusal."""
    if router_state_root is None:
        return [], set()
    database = router_state_root / "routes.sqlite3"
    try:
        for component in (database, *database.parents):
            refuse_symlink(component, label="router state")
        for suffix in ("-wal", "-shm", "-journal"):
            refuse_symlink(database.with_name(database.name + suffix), label="router state")
    except AgReinError:
        if fail_open:
            return [], set()
        raise
    if not database.is_file():
        return [], set()
    records: dict[str, dict[str, object]] = {}
    closed: set[str] = set()
    stale: set[str] = set()
    try:
        conn = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=30, isolation_level=None)
        try:
            conn.execute("PRAGMA query_only = ON")
            for (raw,) in conn.execute("SELECT payload FROM route_events ORDER BY sequence"):
                record = json.loads(raw)
                if not isinstance(record, dict) or not isinstance(record.get("route_id"), str):
                    raise PrePlanError("router state: invalid route event")
                route_id = record["route_id"]
                fmt = record.get("format")
                if fmt == "agroute-route-v1":
                    if "meta" in record:
                        record["meta"] = _validate_meta(record["meta"], field="router.meta", repo_slug=repo_slug)
                    records[route_id] = record
                elif fmt == "agroute-route-close-v1":
                    closed.add(route_id)
                elif fmt == "agroute-route-stale-v1":
                    stale.add(route_id)
                elif fmt == "agroute-route-attach-v1":
                    # The router revives a stale route on an explicit attachment.
                    stale.discard(route_id)
        finally:
            conn.close()
    except (sqlite3.Error, ValueError, UnicodeError, OSError, PrePlanError) as exc:
        if fail_open:
            return [], set()
        if isinstance(exc, PrePlanError):
            raise
        raise PrePlanError(f"router state: cannot read route events: {exc}") from exc
    return list(records.values()), closed | stale


def _read_router_records(parsed: ParsedPrePlan) -> tuple[list[dict[str, object]], set[str]]:
    """Read the companion event log under the topology write transaction."""
    return read_router_records_at(parsed.router_state_root, repo_slug=parsed.repo_slug, fail_open=False)


def _route_matches_dispatch(entry: Mapping[str, object], dispatch: Mapping[str, object]) -> bool:
    """Correlate decisions with every topology key supplied by the router."""
    decision_id = entry.get("decision_id")
    if decision_id is None or decision_id != dispatch["decision_id"]:
        return False
    for key in ("host_agent", "target_agent", "created_at"):
        if key in entry and entry[key] != dispatch[key]:
            return False
    owner = entry.get("owner_session")
    if isinstance(owner, dict):
        if owner.get("session_id") != dispatch["owner_session_id"]:
            return False
        if owner.get("host") != dispatch["host_agent"]:
            return False
    elif "owner_session" in entry and dispatch["owner_session_id"] is not None:
        return False
    if "meta" in entry:
        _, role, epic, ticket = _extract_route_ownership(entry)
        if role != dispatch["child_role"] or ticket != dispatch["ticket"]:
            return False
        # Leaf/reviewer metadata may omit an epic inherited from the caller.
        if (role == "epic-coordinator" or epic is not None) and epic != dispatch["epic"]:
            return False
    return True


def _ownership(row: Mapping[str, object], *, dispatch: bool = False) -> tuple[str, str] | None:
    role = row.get("child_role" if dispatch else "role")
    field = "ticket" if role == "leaf-worker" else "epic"
    if role in ("leaf-worker", "epic-coordinator") and isinstance(row.get(field), str):
        return str(role), str(row[field])
    return None


def _reconcile_dispatches(
    parsed: ParsedPrePlan,
    snapshot: TopologySnapshot,
    router_records: list[dict[str, object]],
    terminal_route_ids: set[str],
) -> tuple[TopologySnapshot, dict[int, str], set[int]]:
    """Bind by decision, retire evidenced routes, and preserve unevidenced claims.

    Absence from active_routes never expires an unbound claim: another hook may be
    committing its route concurrently. Explicit release handles a failed plan when
    the router's event store is unavailable.
    """
    active_routes = [entry for entry in parsed.active_routes if _extract_route_ownership(entry)[0]]
    observed_routes = [*active_routes, *router_records]
    # An open router record can be newer than the stdin snapshot.
    observed_route_ids = {str(entry["route_id"]) for entry in observed_routes}
    session_routes = {row["route_id"] for row in snapshot.active_sessions() if row["route_id"]}
    dispatches = [dict(row) for row in snapshot.dispatches]
    bindings: dict[int, str] = {}
    released: set[int] = set()
    snapshot_time = datetime.fromisoformat(parsed.evaluated_at)
    for row in dispatches:
        if row["status"] not in ("admitted", "bound"):
            continue
        did = int(row["dispatch_id"])
        if row["status"] == "admitted" and row["route_id"] is None:
            matches = {str(entry["route_id"]) for entry in observed_routes
                       if entry.get("route_id") and _route_matches_dispatch(entry, row)}
            if len(matches) > 1:
                raise PrePlanError(f"ambiguous router records for decision {row['decision_id']}")
            if matches:
                row["route_id"] = next(iter(matches))
                bindings[did] = str(row["route_id"])
        route_id = row["route_id"]
        if not route_id:
            continue
        # A snapshot at the binding time may have been captured before the bind.
        missing_from_newer_snapshot = (
            route_id not in observed_route_ids
            and snapshot_time > datetime.fromisoformat(row["updated_at"])
        )
        if route_id == parsed.replaces or (
            row["status"] == "admitted" and route_id not in session_routes
            and (route_id in terminal_route_ids or missing_from_newer_snapshot)
        ):
            row["status"] = "released"
            released.add(did)

    # Compatibility for sparse snapshots without decision IDs: at most one claim
    # from this caller can be superseded, and only with evidence of the replaced owner.
    if parsed.replaces:
        replaced_keys = set()
        for entry in active_routes:
            rid, role, epic, ticket = _extract_route_ownership(entry)
            if rid == parsed.replaces:
                key = _ownership({"role": role, "epic": epic, "ticket": ticket})
                if key:
                    replaced_keys.add(key)
        for row in snapshot.active_sessions():
            if row["route_id"] == parsed.replaces:
                key = _ownership(row)
                if key:
                    replaced_keys.add(key)
        for key in replaced_keys:
            matching = [row for row in dispatches if row["status"] in ("admitted", "bound")
                        and _ownership(row, dispatch=True) == key]
            other_routes = [entry for entry in active_routes
                            if entry["route_id"] != parsed.replaces
                            and _ownership({"role": _extract_route_ownership(entry)[1],
                                           "epic": _extract_route_ownership(entry)[2],
                                           "ticket": _extract_route_ownership(entry)[3]}) == key]
            other_sessions = [row for row in snapshot.active_sessions()
                              if row["route_id"] != parsed.replaces and _ownership(row) == key]
            if len(matching) == 1 and not other_routes and not other_sessions:
                row = matching[0]
                if (row["status"] == "admitted" and row["route_id"] is None
                    and not row["handoff"]
                    and row["owner_session_id"] == parsed.owner_session_id
                    and row["host_agent"] == parsed.host_agent):
                    # Do not consume a separate handoff after an exact replacement.
                    already_replaced = any(old["route_id"] == parsed.replaces
                                           and _ownership(old, dispatch=True) == key for old in dispatches)
                    if not already_replaced:
                        row["status"] = "released"
                        released.add(int(row["dispatch_id"]))
    return TopologySnapshot(snapshot.sessions, dispatches, snapshot.epics), bindings, released


def _commit_reconciliation(conn: sqlite3.Connection, bindings: dict[int, str], released: set[int], timestamp: str) -> None:
    for dispatch_id, route_id in bindings.items():
        conn.execute(
            """UPDATE planned_dispatches SET route_id = ?, updated_at = later_timestamp(updated_at, ?)
               WHERE dispatch_id = ?""",
            (route_id, timestamp, dispatch_id),
        )
    for dispatch_id in released:
        conn.execute(
            """UPDATE planned_dispatches SET status = 'released', updated_at = later_timestamp(updated_at, ?)
               WHERE dispatch_id = ?""",
            (timestamp, dispatch_id),
        )


def _find_active_owner(
    *,
    role: str,
    ref_value: str,
    parsed: ParsedPrePlan,
    snapshot: TopologySnapshot,
    live_dispatches: list[dict[str, object]],
) -> tuple[str, str | None, str | None] | None:
    """Return ``(description, route_id, session_spec)`` for an existing active owner, or ``None``."""
    field = "ticket" if role == "leaf-worker" else "epic"

    for sess in snapshot.active_sessions():
        if sess["role"] != role or sess[field] != ref_value:
            continue
        if parsed.replaces and sess["route_id"] == parsed.replaces:
            continue
        spec = f"{sess['host']}:{sess['session_id']}"
        route_id = str(sess["route_id"]) if sess["route_id"] else None
        desc = f"session {spec}" + (f" (route {route_id})" if route_id else "")
        return desc, route_id, spec

    if parsed.active_routes is not None:
        for entry in parsed.active_routes:
            route_id, r_role, r_epic, r_ticket = _extract_route_ownership(entry)
            if parsed.replaces and route_id == parsed.replaces:
                continue
            target_ref = r_ticket if role == "leaf-worker" else r_epic
            if r_role == role and target_ref == ref_value:
                desc = f"active route {route_id}" if route_id else "an active route"
                return desc, route_id, None

    for dispatch in live_dispatches:
        if dispatch["child_role"] != role or dispatch[field] != ref_value:
            continue
        route_id = str(dispatch["route_id"]) if dispatch["route_id"] else None
        desc = (
            f"planned dispatch #{dispatch['dispatch_id']} (route {route_id})"
            if route_id
            else f"planned dispatch #{dispatch['dispatch_id']} (decision {dispatch['decision_id']})"
        )
        return desc, route_id, None

    return None


def _check_rules(
    parsed: ParsedPrePlan,
    config: Config,
    snapshot: TopologySnapshot,
    env: Mapping[str, str],
) -> EvaluationPlan:
    caller = _resolve_caller(parsed, snapshot, env)

    # Rule 1: Leaf workers and reviewers can never delegate subagents (checked before meta).
    if caller.role in ("leaf-worker", "reviewer"):
        sid_display = caller.session_id or "<unknown>"
        ticket_note = f" (ticket {caller.ticket})" if caller.ticket else ""
        raise PrePlanError(
            f"session '{sid_display}' has role '{caller.role}'{ticket_note} and cannot delegate "
            "subagents; execute your assigned task directly under ticket-delivery or hand back "
            "to your coordinator."
        )

    if caller.role == "epic-coordinator" and caller.epic is None:
        raise PrePlanError("epic-coordinator requires an owned epic; register the session with --epic before dispatching")

    # Rule 2: Validate structured meta.
    target = _validate_target_meta(parsed, caller)

    live_dispatches = snapshot.active_dispatches()

    # Rule 3: Multi-ticket epic coordinator hierarchy.
    if (
        config.policy.multi_ticket_epics_require_coordinator
        and caller.role == "workstream-coordinator"
        and target.child_role == "leaf-worker"
        and target.epic is not None
    ):
        epic_row = snapshot.epics.get(target.epic)
        is_single_ticket = (
            epic_row is not None and not bool(epic_row["multi_ticket"])
        )
        if not is_single_ticket:
            active_coord = _find_active_owner(
                role="epic-coordinator",
                ref_value=target.epic,
                parsed=parsed,
                snapshot=snapshot,
                live_dispatches=live_dispatches,
            )
            if active_coord is not None:
                owner_desc = active_coord[0]
                raise PrePlanError(
                    f"workstream-coordinator cannot bypass active epic-coordinator ({owner_desc}) "
                    f"to dispatch leaf-worker for ticket {target.ticket} under multi-ticket epic "
                    f"{target.epic}; let the active epic-coordinator owning {target.epic} "
                    f"dispatch {target.ticket}."
                )
            raise PrePlanError(
                f"workstream-coordinator cannot dispatch leaf-worker for ticket {target.ticket} "
                f"under multi-ticket epic {target.epic} without an active epic-coordinator; "
                f"dispatch an epic-coordinator first with: agr plan ... "
                f"--meta role=epic-coordinator --meta {shlex.quote('epic=' + target.epic)} "
                f"(or register a single-ticket parent with: "
                f"agrein epic register {shlex.quote(target.epic)} --single-ticket)."
            )

    # Rule 4: Forbid duplicate active ownership for leaf-worker and epic-coordinator.
    if config.policy.forbid_duplicate_ownership and not target.handoff:
        if target.child_role == "leaf-worker" and target.ticket is not None:
            owner = _find_active_owner(
                role="leaf-worker",
                ref_value=target.ticket,
                parsed=parsed,
                snapshot=snapshot,
                live_dispatches=live_dispatches,
            )
            if owner is not None:
                desc, route_id, session_spec = owner
                remedies: list[str] = []
                if route_id:
                    remedies.append(f"re-run with `--replaces {route_id}`")
                if session_spec:
                    h, s = session_spec.split(":", 1)
                    remedies.append(f"release it via `agrein session release --host {h} --session-id {s}`")
                remedies.append("pass `--meta handoff=true` after an agreed handoff")
                raise PrePlanError(
                    f"ticket {target.ticket} is already actively owned by leaf-worker {desc}; "
                    + " or ".join(remedies)
                    + "."
                )
        elif target.child_role == "epic-coordinator" and target.epic is not None:
            owner = _find_active_owner(
                role="epic-coordinator",
                ref_value=target.epic,
                parsed=parsed,
                snapshot=snapshot,
                live_dispatches=live_dispatches,
            )
            if owner is not None:
                desc, route_id, session_spec = owner
                remedies = []
                if route_id:
                    remedies.append(f"re-run with `--replaces {route_id}`")
                if session_spec:
                    h, s = session_spec.split(":", 1)
                    remedies.append(f"release it via `agrein session release --host {h} --session-id {s}`")
                remedies.append("pass `--meta handoff=true` after an agreed handoff")
                raise PrePlanError(
                    f"epic {target.epic} is already actively owned by epic-coordinator {desc}; "
                    + " or ".join(remedies)
                    + "."
                )

    # Rule 5: Configured required routing profile for child_role.
    if target.child_role in config.profiles:
        expected_profile = config.profiles[target.child_role]
        if parsed.profile != expected_profile:
            actual_display = repr(parsed.profile) if parsed.profile is not None else "none"
            raise PrePlanError(
                f"role '{target.child_role}' requires routing profile '{expected_profile}' "
                f"(got {actual_display}); re-run agr candidates --profile {expected_profile} "
                f"and agr plan --profile {expected_profile}."
            )

    return EvaluationPlan(
        caller=caller,
        target=target,
    )


def _commit_admission(
    conn: sqlite3.Connection,
    parsed: ParsedPrePlan,
    plan: EvaluationPlan,
) -> int:
    timestamp = parsed.timestamp

    if plan.caller.auto_register and plan.caller.session_id is not None:
        existing = conn.execute(
            "SELECT created_at FROM sessions WHERE host = ? AND session_id = ?",
            (plan.caller.host, plan.caller.session_id),
        ).fetchone()
        created_at = existing["created_at"] if existing is not None else timestamp
        conn.execute(
            """
            INSERT INTO sessions (
                host, session_id, role, parent_session_id, route_id, worker_name,
                epic, ticket, status, created_at, updated_at
            ) VALUES (?, ?, ?, NULL, NULL, NULL, ?, ?, 'active', ?, ?)
            ON CONFLICT(host, session_id) DO UPDATE SET
                role = excluded.role,
                epic = excluded.epic,
                ticket = excluded.ticket,
                status = 'active',
                updated_at = excluded.updated_at
            """,
            (
                plan.caller.host,
                plan.caller.session_id,
                plan.caller.role,
                plan.caller.epic,
                plan.caller.ticket,
                created_at,
                timestamp,
            ),
        )

    if plan.target.child_role == "epic-coordinator" and plan.target.epic is not None:
        registered_by = (
            f"{plan.caller.host}:{plan.caller.session_id}"
            if plan.caller.session_id
            else plan.caller.host
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO epics (epic, multi_ticket, registered_by, created_at, updated_at)
            VALUES (?, 1, ?, ?, ?)
            """,
            (plan.target.epic, registered_by, timestamp, timestamp),
        )

    cursor = conn.execute(
        """
        INSERT INTO planned_dispatches (
            decision_id, host_agent, target_agent, owner_session_id, route_id, worker_name,
            child_role, epic, ticket, profile, replaces_route_id, handoff, status,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, 'admitted', ?, ?)
        """,
        (
            parsed.decision_id,
            parsed.host_agent,
            parsed.target_agent,
            plan.caller.session_id,
            plan.target.child_role,
            plan.target.epic,
            plan.target.ticket,
            parsed.profile,
            parsed.replaces,
            1 if plan.target.handoff else 0,
            timestamp,
            timestamp,
        ),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def _compute_router_reconciliation(
    snapshot: TopologySnapshot,
    records: list[dict[str, object]],
    terminal: set[str],
) -> tuple[dict[int, str], set[int]]:
    session_routes = {row["route_id"] for row in snapshot.active_sessions() if row["route_id"]}
    bindings: dict[int, str] = {}
    released: set[int] = set()
    for row in snapshot.dispatches:
        if row["status"] not in ("admitted", "bound"):
            continue
        did = int(row["dispatch_id"])
        route_id = row["route_id"]
        if route_id is None:
            matches = {
                str(entry["route_id"])
                for entry in records
                if entry.get("route_id") and _route_matches_dispatch(entry, row)
            }
            if len(matches) == 1:
                route_id = next(iter(matches))
                bindings[did] = route_id
        if (
            row["status"] == "admitted"
            and isinstance(route_id, str)
            and route_id
            and route_id not in session_routes
            and route_id in terminal
        ):
            released.add(did)
    return bindings, released


def reconcile_dispatches_with_router(
    store: TopologyStore,
    router_state_root: Path | None,
    *,
    now: str | None = None,
) -> TopologySnapshot:
    """Reconcile open dispatches against ``routes.sqlite3`` (fail-open for hooks)."""
    snap = store.snapshot()
    if not store.db_path.exists() or router_state_root is None:
        return snap
    if not any(d["status"] in ("admitted", "bound") for d in snap.dispatches):
        return snap
    records, terminal = read_router_records_at(
        router_state_root, repo_slug=store.roots.repo_slug, fail_open=True
    )
    if not records and not terminal:
        return snap
    bindings, released = _compute_router_reconciliation(snap, records, terminal)
    if not bindings and not released:
        return snap
    timestamp = utc_now(now)
    with store.write_transaction() as conn:
        auth_snap = read_snapshot_from_conn(conn, store.roots.repo_slug)
        records, terminal = read_router_records_at(
            router_state_root, repo_slug=store.roots.repo_slug, fail_open=True
        )
        bindings, released = _compute_router_reconciliation(auth_snap, records, terminal)
        _commit_reconciliation(conn, bindings, released, timestamp)
        return read_snapshot_from_conn(conn, store.roots.repo_slug)


def evaluate_pre_plan(
    payload: Mapping[str, object],
    config: Config,
    store: TopologyStore,
    *,
    env: Mapping[str, str] | None = None,
    now: str | None = None,
) -> dict[str, object]:
    """Validate, enforce topology rules, and atomically commit an admitted pre-plan dispatch."""
    env_map = os.environ if env is None else env
    parsed = validate_pre_plan_payload(payload, env=env_map, now=now, repo_slug=store.roots.repo_slug)
    if not store.db_path.exists():
        # A refused first plan with no claims to reconcile leaves the store uninitialized.
        initial_snapshot = store.snapshot()
        if not initial_snapshot.active_dispatches():
            _check_rules(parsed, config, initial_snapshot, env_map)

    refusal: PrePlanError | None = None
    with store.write_transaction() as conn:
        authoritative_snapshot = read_snapshot_from_conn(conn, store.roots.repo_slug)
        records, terminal = _read_router_records(parsed)
        snapshot, bindings, released = _reconcile_dispatches(parsed, authoritative_snapshot, records, terminal)
        _commit_reconciliation(conn, bindings, released, later_timestamp(parsed.evaluated_at, parsed.timestamp))
        if terminal:
            parsed = replace(parsed, active_routes=[
                entry for entry in parsed.active_routes if entry.get("route_id") not in terminal
            ])
        try:
            plan = _check_rules(parsed, config, snapshot, env_map)
        except PrePlanError as exc:
            # Keep independently verified lifecycle evidence even when admission fails.
            refusal = exc
        else:
            dispatch_id = _commit_admission(conn, parsed, plan)
    if refusal is not None:
        raise refusal

    return {
        "format": PRE_PLAN_RESULT_FORMAT,
        "admitted": True,
        "dispatch_id": dispatch_id,
        "caller_role": plan.caller.role,
        "child_role": plan.target.child_role,
        "epic": plan.target.epic,
        "ticket": plan.target.ticket,
    }
