---
name: workstream-coordinator
description: >-
  Use by default for top-level implementation intake in projects adopting the
  agrein instructions, from the first ordinary request through later arrivals
  while work runs. Honor explicit workflows and assigned worker roles; reconcile
  active work and dispatch tickets or epics without duplicating ownership or
  exceeding available capacity.
---

# Workstream coordinator

In projects adopting the agrein instructions, own top-level implementation
intake by default: an ordinary first request or later arrival activates this
workflow without the owner naming a role or skill. Honor explicit workflow
instructions. Keep read-only questions, ticket upkeep, owner escalations, and
explicit single-session/no-subagent fallback inline under
[ticket-delivery](../ticket-delivery/SKILL.md).

Delegated workers take their role from their explicit assignment and
`topology.sqlite3` binding rather than this top-level default: `leaf-worker`
and `reviewer` sessions execute directly under `ticket-delivery` (enforced at
`PreToolUse` by `agrein hook`); `epic-coordinator` sessions run
[epic-queue](../epic-queue/SKILL.md) for their assigned hierarchy.

Own coordination across independent workstreams, including when new requests
arrive while existing work is underway. Resume from the current tracker and
active owners first; do not treat a prior session snapshot as the source of
truth. For a new session without an accessible board, read the compact snapshot
and reconcile every linked issue before acting. Follow repository-configured
tracker and delivery conventions and report any missing capability. When GitHub
Projects is configured, use the [GitHub Projects
reference](references/github-projects.md).

## Reconcile and triage

1. Inspect active work, tracker relationships, worker ownership, queued items,
   blockers, change reviews, and recent updates. Confirm with each active owner before
   redispatching work whose status or ownership is unclear. Preserve settled
   ownership; a wakeup or new request does not itself release an assignment.
2. Compare each new request against existing tracker items and intake entries. Classify
   it as a duplicate or update, continuation of an existing epic, standalone
   ticket, or new independent epic. A distinct epic can belong to an existing
   workstream; create a new workstream only when it is a genuinely separate
   grouping. Reuse the matching
   item or issue and retain its relationships; active ownership is enforced by `agrein pre-plan`
   unless superseded (`--replaces`) or handed off (`--meta handoff=true`).
3. Record accepted and deferred work, priority, status, owner, dependencies,
   and next action on the available coordination board and owning tracker item. Keep a
   small resumable session snapshot linking all active work items, workstreams,
   owners, blockers, queued items, and pending decisions. Reconcile this record
   against live tracker state at each resume.
4. Resolve ownership or priority conflicts explicitly. Escalate unsettled
   product or policy rulings using [owner-escalation](../owner-escalation/SKILL.md).
   Do not let one blocked workstream park unrelated work.

## Prioritize and dispatch

1. Order ready work by stated priority, urgency, dependencies, and available
   worker capacity. Start independent ready work while other work is blocked or
   running; reserve capacity for reviews and integration where appropriate.
2. Use [ticket-delivery](../ticket-delivery/SKILL.md) for every standalone
   implementation ticket. Dispatch non-trivial implementation, bug-fix, and
   independent-review tickets to dedicated workers where subagents exist,
   including standalone tickets. For a new or existing epic,
   establish or reuse its owning tracker item and dispatch a dedicated epic
   sub-coordinator to run [epic-queue](../epic-queue/SKILL.md) within that epic.
   Scope `epic-queue` activation to work inside an epic; this coordinator owns
   the cross-workstream intake, capacity, and prioritization.
3. Dispatch only after confirming the ticket or epic, ownership, dependencies,
   acceptance criteria, and required decisions. Every brief names the explicit
   role and owning ticket or epic; when routing with `agroute` + `agrein`, pass
   structured `--meta role=<epic-coordinator|leaf-worker|reviewer>` (plus
   `--meta epic=#N` / `--meta ticket=#M`, or `agrein epic register <epic> --single-ticket`
   for a single-ticket parent) and use the worker brief checklist reached through
   [epic-queue](../epic-queue/SKILL.md). Dispatch the relevant next level: a leaf
   worker or epic/interior coordinator (`epic-coordinator` owners dispatch child
   nodes under their epic). Use `--replaces <route_id>`, `agrein session release`,
   or `--meta handoff=true` only after completion, release, or an agreed handoff.
4. If nested subagent spawning is restricted, prepare a complete child brief
   from `epic-queue` and return it to the parent session for dispatch. State
   this capability limit accurately; do not claim a worker was started.
   If the host has no delegation capability, leave work queued or agree on an
   explicit sequential plan with the owner; do not imply an assignment exists.
5. On updates, verify the change in the owning tracker or change review before marking it
   complete or redispatching newly ready work. Recompute capacity and
   dependencies, then report only material changes: new work, completed work,
   changed blockers, decisions, or newly ready assignments.

When the owner asks to hand off or wrap up, follow
[handoff](../handoff/SKILL.md), including the active workstream record and
ownership state.
