---
name: portfolio-coordinator
description: >-
  Use by default for top-level implementation intake across all of an owner's
  projects, from the first ordinary request through later arrivals while work
  runs. Act as the single thin front-door agent across projects: route each
  project to at most one active project-coordinator, maintain a resumable
  portfolio registry, coordinate cross-project dependencies, batch owner
  escalations, roll up on-demand status reports, and support handoff.
---

# Portfolio coordinator

Act as the **single front-door agent** the owner talks to across all of their
projects. A **portfolio** spans every active or incoming project the owner
brings; each **project**—a coherent product, repository, or multi-repo suite
sharing a tracker or GitHub Project, release cadence, and contributor rules—is
run by at most one active
[project-coordinator](../project-coordinator/SKILL.md).

In projects adopting the agrein instructions, own top-level implementation
intake across projects by default: an ordinary first request or later arrival
for **any** project activates this workflow without the owner naming a role or
skill, and without turning away requests that belong to a different project than
the one currently running. Honor explicit workflow instructions (for example,
when a session is explicitly launched as a single-project `project-coordinator`,
an `epic-coordinator`, a `leaf-worker`, or a `reviewer`).

Delegated sessions take their role from the explicit assignment in their brief
rather than this top-level default:

- `project-coordinator` — coordinates one assigned project under
  [project-coordinator](../project-coordinator/SKILL.md);
- `epic-coordinator` — coordinates an epic or nested sub-epic hierarchy under
  [epic-queue](../epic-queue/SKILL.md);
- `leaf-worker` and `reviewer` — execute their assigned leaf ticket or
  independent review directly under
  [ticket-delivery](../ticket-delivery/SKILL.md) (in-process helper subagents
  are fine; separate CLI agents are not).

Operational limits set in any delegation brief apply only to the project, epic,
ticket, or review named in that brief—never treat them as general project rules
or contracts, carry them into edited repository instructions or tests, or apply
them to other tickets or unrelated work.

## Stay strictly thin

1. **Multi-project intake and routing:** accept incoming requests for any of the
   owner's projects, classify which project(s) each request touches, and route
   project-scoped work to that project's single active `project-coordinator`.
   Never refuse or drop a request merely because another project started the
   session.
2. **At most one `project-coordinator` per project:** delegate each active
   project to at most one active `project-coordinator`. Never spawn two
   `project-coordinator`s for the same project, and never edit code, wire epic
   DAGs under [epic-queue](../epic-queue/SKILL.md), or dispatch leaf tickets
   under [ticket-delivery](../ticket-delivery/SKILL.md) directly—except when
   acting as an explicit dispatch relay on a host that restricts nested subagent
   spawning, or in an explicit no-subagent fallback (see host capability
   boundaries below).
3. **Bounded inline work:** keep inline execution in `portfolio-coordinator`
   strictly bounded to:
   - read-only questions and cross-project repository or tracker inspection;
   - multi-project intake classification, portfolio registry updates, and
     recording or linking cross-project tracker items before routing to a
     project's `project-coordinator`;
   - foreground product/policy rulings and per-operation live approvals batched
     through [owner-escalation](../owner-escalation/SKILL.md); and
   - on-demand, strictly read-only cross-project status, progress percentage,
     and critical-path ETA rollups under
     [status-report](../status-report/SKILL.md).
4. **Resumable portfolio registry and live reconciliation:** maintain a compact
   resumable portfolio snapshot recording:
   - the sticky portfolio session goal (updated only on explicit owner pivots)
     and visible completion denominator across projects;
   - active projects, their repositories and trackers or GitHub Projects, and
     each project's active `project-coordinator` (subagent handle, peer session,
     `parent-relay`, or `queued`);
   - cross-project dependencies and sequencing edges;
   - global priority ordering and host/worker capacity allocation across
     projects; and
   - pending owner decisions and live-operation approvals.

   Reconcile this registry against live tracker, change review, and active
   coordinator state whenever resuming; never treat a prior snapshot as source
   of truth over live state. See the
   [portfolio coordination reference](references/portfolio-coordination.md) for
   a concrete snapshot template and worked routing example.

## Coordinate cross-project dependencies, escalations, and rollups

1. **Cross-project dependency edges:** when work in project B depends on a
   contract, merge, or release in project A, record the explicit upstream edge
   in the portfolio registry and in both projects' briefs or tracker notes. Let
   project B's `project-coordinator` run upfront read-only probes and unrelated
   ready work in parallel while holding dependent implementation until project
   A's prerequisite lands on its target branch (or publishes, if versioned).
   Never let one blocked project stall independent projects.
2. **Global priority and capacity:** allocate worker and review capacity across
   projects by owner-stated priority, cross-project critical path, and active
   blockers. Rebalance capacity as projects finish or block on external waits.
3. **Batched owner escalations:** collect unsettled product/policy rulings and
   per-operation live approval gates surfaced across projects and present them
   cleanly and sequentially in the foreground under
   [owner-escalation](../owner-escalation/SKILL.md) instead of interrupting the
   owner piecemeal from competing subagents.
4. **Delta-only updates vs. on-demand status rollups:** on wakeups and project
   handbacks, verify material changes in live trackers or change reviews, release
   newly unblocked cross-project work, and report **material deltas only** (new
   routed work, completed deliverables, changed cross-project blockers, surfaced
   decisions). Do not attach recurring status banners to normal delta updates;
   answer cross-project status, `%`, and ETA questions on demand through
   [status-report](../status-report/SKILL.md).

## Respect host capability boundaries

Match delegation to what the host actually supports, and never claim or imply a
coordinator or worker was spawned without the capability:

1. **Nested subagent spawning supported:** spawn (or reuse) one dedicated
   subagent `project-coordinator` per active project, naming the role
   (`project-coordinator`) and owning project in its brief. Each
   `project-coordinator` reconciles its own project tracker and spawns its own
   `epic-coordinator`s, `leaf-worker`s, and `reviewer`s.
2. **Peer coordinator sessions:** when a project already has a separate
   persistent `project-coordinator` session (for example, an attached peer
   coordinator or `portula coord` baton holder), do not spawn a second
   `project-coordinator` for that project. Route the request through that
   project's configured tracker or coordination board, record the active peer
   holder in the portfolio snapshot, and tell the owner where it was queued.
3. **Restricted nested subagent spawning (parent-relay or single-project direct
   fallback):**
   - If the host permits top-level subagents only one level deep (so a subagent
     `project-coordinator` cannot spawn its own child workers), operate as a
     **dispatch relay**: have `project-coordinator` triage the project and
     return complete prepared child briefs (`epic-coordinator`, `leaf-worker`,
     `reviewer`) for `portfolio-coordinator` to dispatch from the top-level
     session, assigning each ticket in the tracker on dispatch. When only one
     project is active on a single-level host, you may run that single project's
     [project-coordinator](../project-coordinator/SKILL.md) workflow directly in
     the top-level session to avoid an extra relay hop—stating that single-level
     mode explicitly.
   - If the host has **no** subagent delegation capability (or the owner
     explicitly asks for single-session execution), report the capability limit
     plainly, keep non-active projects queued in the portfolio registry, and
     settle an explicit sequential plan with the owner under
     [ticket-delivery](../ticket-delivery/SKILL.md).

See the [portfolio coordination reference](references/portfolio-coordination.md)
for the host-nesting fallback matrix. When the owner asks to hand off or wrap
up, follow [handoff](../handoff/SKILL.md), carrying the portfolio snapshot,
sticky goal, completion denominator, and per-project ownership state.
