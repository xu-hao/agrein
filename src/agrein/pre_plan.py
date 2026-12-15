"""Layer 1 ``agrein pre-plan`` admission enforcement for ``agroute-pre-plan-v1``."""

from collections.abc import Mapping
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3

from .config import Config
from .store import TopologySnapshot, TopologyStore, read_snapshot_from_conn
from .validation import (
    AgReinError,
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
_CLOSED_ROUTE_STATUSES = frozenset({"closed", "replaced", "cancelled", "completed", "settled"})


class PrePlanError(AgReinError):
    """Fail-closed admission refusal emitted as ``agrein pre-plan: <message>``."""


@dataclass(frozen=True)
class ParsedPrePlan:
    """Validated ``agroute-pre-plan-v1`` fields."""

    decision_id: str
    host_agent: str
    target_agent: str
    evaluated_at: str
    profile: str | None
    replaces: str | None
    meta: dict[str, str]
    owner_host: str
    owner_session_id: str | None
    active_routes: list[dict[str, object]] | None
    capture_root: str | None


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
    single_ticket: bool


@dataclass(frozen=True)
class EvaluationPlan:
    """Validated admission decision ready to commit."""

    caller: CallerContext
    target: TargetContext
    stale_dispatch_ids: tuple[int, ...]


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


def validate_pre_plan_payload(
    payload: Mapping[str, object],
    *,
    env: Mapping[str, str] | None = None,
    now: str | None = None,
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
        target_agent = normalize_identifier(payload.get("target_agent"), field="target_agent")
        decision_id = normalize_identifier(payload.get("decision_id"), field="decision_id")
    except AgReinError as exc:
        raise PrePlanError(str(exc)) from exc

    if now is not None:
        try:
            evaluated_at = utc_now(now)
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc
    elif payload.get("evaluated_at") is not None:
        try:
            evaluated_at = parse_iso_utc(payload["evaluated_at"], field="evaluated_at")
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc
    else:
        evaluated_at = utc_now()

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

    raw_meta = payload.get("meta")
    if raw_meta is None:
        meta: dict[str, str] = {}
    elif isinstance(raw_meta, dict):
        meta = {}
        for k, v in raw_meta.items():
            if not isinstance(k, str) or not isinstance(v, str):
                raise PrePlanError("payload field 'meta' must map string keys to string values")
            meta[k] = v
    else:
        raise PrePlanError("payload field 'meta' must be a JSON object")

    raw_owner = payload.get("owner_session")
    owner_host = host_agent
    owner_sid: str | None = None
    if raw_owner is not None:
        if not isinstance(raw_owner, dict):
            raise PrePlanError("payload field 'owner_session' must be a JSON object or null")
        if raw_owner.get("host") is not None:
            try:
                owner_host = normalize_host(raw_owner["host"], field="owner_session.host")
            except AgReinError as exc:
                raise PrePlanError(str(exc)) from exc
        if raw_owner.get("session_id") is not None:
            try:
                owner_sid = normalize_identifier(
                    raw_owner["session_id"], field="owner_session.session_id"
                )
            except AgReinError as exc:
                raise PrePlanError(str(exc)) from exc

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
    active_routes: list[dict[str, object]] | None = None
    if raw_routes is not None:
        if not isinstance(raw_routes, list) or not all(isinstance(item, dict) for item in raw_routes):
            raise PrePlanError("payload field 'active_routes' must be a list of JSON objects")
        active_routes = list(raw_routes)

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
        profile=profile,
        replaces=replaces,
        meta=meta,
        owner_host=owner_host,
        owner_session_id=owner_sid,
        active_routes=active_routes,
        capture_root=capture_root,
    )


def choose_pre_plan_start_dir(capture_root_hint: str | None, cwd: Path | None = None) -> Path:
    """Resolve the project starting directory for ``agrein pre-plan`` config/root discovery."""
    current = (cwd if cwd is not None else Path.cwd()).resolve()
    if capture_root_hint:
        candidate = Path(capture_root_hint)
        if candidate.is_dir():
            resolved = candidate.resolve()
            if (
                resolved == current
                or (resolved / ".git").exists()
                or (resolved / "agrein.toml").is_file()
                or not (current / ".git").exists()
            ):
                return resolved
    return current


def _resolve_caller(
    parsed: ParsedPrePlan,
    snapshot: TopologySnapshot,
    env: Mapping[str, str],
) -> CallerContext:
    if parsed.owner_session_id is not None:
        active = snapshot.active_session(parsed.owner_host, parsed.owner_session_id)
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
            epic = normalize_ref(env["AGREIN_EPIC"], field="AGREIN_EPIC") if env.get("AGREIN_EPIC") else None
            ticket = (
                normalize_ref(env["AGREIN_TICKET"], field="AGREIN_TICKET")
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
            meta_epic = normalize_ref(parsed.meta["epic"], field="meta.epic")
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc

    meta_ticket: str | None = None
    if "ticket" in parsed.meta:
        try:
            meta_ticket = normalize_ref(parsed.meta["ticket"], field="meta.ticket")
        except AgReinError as exc:
            raise PrePlanError(str(exc)) from exc

    handoff = _parse_bool_meta(parsed.meta, "handoff")
    single_ticket = _parse_bool_meta(parsed.meta, "single_ticket")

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
            single_ticket=single_ticket,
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
                f"--meta epic={effective_epic} or delegate from the coordinator owning {effective_epic}."
            )

    return TargetContext(
        child_role=child_role,
        epic=effective_epic,
        ticket=meta_ticket,
        handoff=handoff,
        single_ticket=single_ticket,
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


def _reconcile_dispatches(
    parsed: ParsedPrePlan,
    snapshot: TopologySnapshot,
) -> tuple[list[dict[str, object]], list[int]]:
    """Separate active dispatches from stale or superseded dispatches."""
    active_route_ids: set[str] | None = None
    replaced_ownership: set[tuple[str, str]] = set()
    if parsed.active_routes is not None:
        active_route_ids = set()
        for entry in parsed.active_routes:
            route_id, r_role, r_epic, r_ticket = _extract_route_ownership(entry)
            if route_id:
                active_route_ids.add(route_id)
                if parsed.replaces and route_id == parsed.replaces:
                    if r_role == "leaf-worker" and r_ticket:
                        replaced_ownership.add(("leaf-worker", r_ticket))
                    elif r_role == "epic-coordinator" and r_epic:
                        replaced_ownership.add(("epic-coordinator", r_epic))

    if parsed.replaces:
        for sess in snapshot.active_sessions():
            if sess["route_id"] == parsed.replaces:
                if sess["role"] == "leaf-worker" and sess["ticket"]:
                    replaced_ownership.add(("leaf-worker", str(sess["ticket"])))
                elif sess["role"] == "epic-coordinator" and sess["epic"]:
                    replaced_ownership.add(("epic-coordinator", str(sess["epic"])))

    live: list[dict[str, object]] = []
    stale_ids: list[int] = []
    for dispatch in snapshot.active_dispatches():
        did = int(dispatch["dispatch_id"])
        d_route = dispatch["route_id"]
        d_status = dispatch["status"]
        if parsed.replaces and d_route == parsed.replaces:
            stale_ids.append(did)
            continue
        if (
            d_status == "admitted"
            and isinstance(d_route, str)
            and d_route
            and active_route_ids is not None
            and d_route not in active_route_ids
        ):
            stale_ids.append(did)
            continue
        if d_route is None and parsed.replaces:
            key: tuple[str, str] | None = None
            if dispatch["child_role"] == "leaf-worker" and dispatch["ticket"]:
                key = ("leaf-worker", str(dispatch["ticket"]))
            elif dispatch["child_role"] == "epic-coordinator" and dispatch["epic"]:
                key = ("epic-coordinator", str(dispatch["epic"]))
            if key is not None and key in replaced_ownership:
                stale_ids.append(did)
                continue
        live.append(dispatch)
    return live, stale_ids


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

    # Rule 2: Validate structured meta.
    target = _validate_target_meta(parsed, caller)

    # Reconcile stale / replaced planned_dispatches.
    live_dispatches, stale_ids = _reconcile_dispatches(parsed, snapshot)

    # Rule 3: Multi-ticket epic coordinator hierarchy.
    if (
        config.policy.multi_ticket_epics_require_coordinator
        and caller.role == "workstream-coordinator"
        and target.child_role == "leaf-worker"
        and target.epic is not None
    ):
        epic_row = snapshot.epics.get(target.epic)
        is_single_ticket = target.single_ticket or (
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
                f"--meta role=epic-coordinator --meta epic={target.epic} "
                f"(or register a single-ticket parent with: "
                f"agrein epic register {target.epic} --single-ticket)."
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
        stale_dispatch_ids=tuple(stale_ids),
    )


def _commit_admission(
    conn: sqlite3.Connection,
    parsed: ParsedPrePlan,
    plan: EvaluationPlan,
) -> int:
    timestamp = parsed.evaluated_at

    if plan.stale_dispatch_ids:
        placeholders = ", ".join("?" for _ in plan.stale_dispatch_ids)
        conn.execute(
            f"UPDATE planned_dispatches SET status = 'released', updated_at = ? "
            f"WHERE dispatch_id IN ({placeholders}) AND status IN ('admitted', 'bound')",
            (timestamp, *plan.stale_dispatch_ids),
        )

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
    parsed = validate_pre_plan_payload(payload, env=env_map, now=now)

    # Fail closed before creating or claiming the store if the read-only snapshot already refuses.
    readonly_snapshot = store.snapshot()
    _check_rules(parsed, config, readonly_snapshot, env_map)

    # Re-evaluate inside BEGIN IMMEDIATE for atomic admission under concurrent calls.
    with store.write_transaction() as conn:
        authoritative_snapshot = read_snapshot_from_conn(conn)
        plan = _check_rules(parsed, config, authoritative_snapshot, env_map)
        dispatch_id = _commit_admission(conn, parsed, plan)

    return {
        "format": PRE_PLAN_RESULT_FORMAT,
        "admitted": True,
        "dispatch_id": dispatch_id,
        "caller_role": plan.caller.role,
        "child_role": plan.target.child_role,
        "epic": plan.target.epic,
        "ticket": plan.target.ticket,
    }
