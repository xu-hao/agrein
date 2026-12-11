---
name: workstream-coordinator
description: >-
  Use to coordinate several independent workstreams, reconcile active work,
  triage incoming requests while work runs, and create or dispatch independent
  epics without duplicating tickets or exceeding available capacity.
---

# Workstream coordinator

Own coordination across independent workstreams, including when new requests
arrive while existing work is underway. Resume from the current tracker and
active owners first; do not treat a prior session snapshot as the source of
truth. For a new session without an accessible board, read the compact snapshot
and reconcile every linked issue before acting. Use the [GitHub Projects
reference](references/github-projects.md) for that integration; on another forge,
follow its repository-provided tracker and delivery conventions and report any
missing equivalent.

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
   item or issue and retain its relationships; do not start a second worker for
   work already owned or in progress.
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
2. For a standalone implementation ticket, use
   [ticket-delivery](../ticket-delivery/SKILL.md). For a new or existing epic,
   establish or reuse its owning tracker item and dispatch a dedicated epic
   sub-coordinator to run [epic-queue](../epic-queue/SKILL.md) within that epic.
   Scope `epic-queue` activation to work inside an epic; this coordinator owns
   the cross-workstream intake, capacity, and prioritization.
3. Dispatch only after confirming the ticket or epic, ownership, dependencies,
   acceptance criteria, and required decisions. Track who owns each assignment
   and when to check for a delta. Do not reassign an active owner unless they
   report completion, release ownership, or the coordinator and owner agree on
   a handoff.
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
