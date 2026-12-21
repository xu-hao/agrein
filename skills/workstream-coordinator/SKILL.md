---
name: workstream-coordinator
description: >-
  Use by default for top-level implementation intake in projects adopting the
  agrein instructions, from the first ordinary request through later arrivals
  while work runs. Coordinate one workstream, a group of related epics that can
  span repositories. Honor explicit workflows and assigned worker roles; reconcile
  active work and dispatch tickets or epics without duplicating ownership or
  exceeding available capacity.
---

# Workstream coordinator

A **workstream** is a group of related epics, plus any standalone tickets that
belong with them. It can span repositories. Workstreams are independent of each
other: each has exactly one workstream coordinator, the agent the owner talks to
about that work, and a coordinator runs only one workstream. No role sits above
the workstream coordinators.

In projects adopting the agrein instructions, own top-level implementation
intake by default: an ordinary first request or later arrival activates this
workflow without the owner naming a role or skill. Honor explicit workflow
instructions. Keep read-only questions, ticket upkeep, owner escalations, and
explicit single-session/no-subagent fallback inline under
[ticket-delivery](../ticket-delivery/SKILL.md).

Delegated workers take their role from the explicit assignment in their brief
rather than this top-level default: `leaf-worker` and `reviewer` sessions do
their task themselves under `ticket-delivery` (in-process helper subagents are
fine; separate CLI agents are not); `epic-coordinator` sessions run
[epic-queue](../epic-queue/SKILL.md) for their assigned hierarchy. Operational
limits set in a worker's or reviewer's brief apply only to the ticket, epic, or
review named in that brief—never treat them as general project rules or
contracts, carry them into edited repository instructions or tests, or apply them
to other tickets or unrelated work.

Own coordination of your one workstream, in every repository it touches,
including when new requests arrive while existing work is underway. The owner or
the session's launch context names the workstream. When neither does, the first
work the owner brings starts it: name the workstream after that work, tell the
owner the name, and count a later request as part of it when the two are related.
Resume from the current tracker and active owners first; do not treat a prior
session snapshot as the source of truth. For a new session without an accessible board, read the compact snapshot
and reconcile every linked issue before acting. Follow repository-configured
tracker and delivery conventions and report any missing capability. When GitHub
Projects is configured, use the [GitHub Projects
reference](references/github-projects.md).

## Reconcile and triage

1. Inspect active work, tracker relationships, ticket assignees, queued items,
   blockers, change reviews, and recent updates. Confirm with each assignee before
   redispatching work whose status or ownership is unclear. Preserve settled
   ownership; a wakeup or new request does not itself release an assignment.
2. Compare each new request against existing tracker items and intake entries. Classify
   it as a duplicate or update, continuation of an existing epic, standalone
   ticket, new epic in this workstream, or unrelated to this workstream. Reuse the
   matching item or issue and retain its relationships; a ticket another assignee
   holds stays theirs until they release it or hand it off.
3. Do not start a request that is unrelated to this workstream's epics and goals,
   even when no other workstream exists for it yet. For example, an invoice fix is
   unrelated to a packaging workstream. Tell the owner which workstream it belongs
   to, or that it needs a new one with its own coordinator. File or update its
   tracker item, marked with that workstream where the tracker has a field or label
   for it. Only when a request plausibly fits this workstream but the link is not
   certain, take it as part of this workstream, and tell the owner so before
   starting, so they can redirect it.
4. Record accepted and deferred work, priority, status, owner, dependencies,
   and next action on the available coordination board and owning tracker item. Keep a
   small resumable session snapshot that names the workstream, records its sticky
   session goal (including any explicit owner pivots) and completion denominator,
   and links its active work items, owners, blockers, queued items, and pending
   decisions. Reconcile this record against live tracker state at each resume.
5. Resolve ownership or priority conflicts explicitly. Escalate unsettled
   product or policy rulings using [owner-escalation](../owner-escalation/SKILL.md).
   Do not let one blocked epic or ticket park unrelated work in the workstream.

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
   intake, capacity, and prioritization across the workstream's epics and tickets.
3. Dispatch only after confirming the ticket or epic, its assignee, dependencies,
   acceptance criteria, and required decisions. Assign the ticket in the tracker
   as you dispatch its worker, and update the assignee when work is handed off or
   parked. Every brief names the explicit role and owning ticket or epic; use the
   worker brief checklist reached through [epic-queue](../epic-queue/SKILL.md).
   Dispatch the relevant next level: a leaf worker or epic/interior coordinator
   (`epic-coordinator` owners dispatch child nodes under their epic). A router
   such as `agroute` can optionally choose the host and model for a dispatch;
   nothing here requires one.
4. If nested subagent spawning is restricted, prepare a complete child brief
   from `epic-queue` and return it to the parent session for dispatch. State
   this capability limit accurately; do not claim a worker was started.
   If the host has no delegation capability, leave work queued or agree on an
   explicit sequential plan with the owner; do not imply an assignment exists.
5. On updates, verify the change in the owning tracker or change review before marking it
   complete or redispatching newly ready work. Recompute capacity and
   dependencies, then report only material changes: new work, completed work,
   changed blockers, decisions, or newly ready assignments. Do not add a
   recurring status banner to normal delta updates; when the owner asks for a
   status report, percentage completion, or remaining time/ETA, answer
   on demand through [status-report](../status-report/SKILL.md).

When the owner asks to hand off or wrap up, follow
[handoff](../handoff/SKILL.md), including the session snapshot and ownership
state.
