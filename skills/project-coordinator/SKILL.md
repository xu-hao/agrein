---
name: project-coordinator
description: >-
  Use to coordinate multiple concurrent epics or standalone tickets, backlog
  triage, or milestone release readiness—either in a standalone top-level
  session (including across repositories when the owner brings in another repo)
  or scoped to one project by an explicit parent coordinator brief. Reconcile
  live trackers, run multi-epic initiatives as nested epics under epic-queue,
  audit milestone release readiness, and dispatch epic-coordinator, leaf-worker,
  and reviewer roles.
---

# Project coordinator

## Work hierarchy and definitions

The hierarchy is defined by semantic scope, never by Git repository boundaries:

- **Project (semantic):** a cohesive work domain, initiative, or product scope
  with one `project-coordinator` at a time. A Project is **not** a Git
  repository. The Project <-> repository relationship is many-to-many:
  - one Project may span several repositories when a feature, improvement, or
    fix crosses them (for example, a `billing` Project whose change touches both
    `billing-api` and `sdk`);
  - several disjoint Projects may run concurrently inside one repository (for
    example, two unrelated Projects that each change `billing-api`). Keep them
    safe with disjoint charter scopes, isolated per-ticket worktrees, and
    tracker-assignee ownership.
- **Epic:** a bounded, closable multi-ticket feature, improvement, or bug-fix
  wave inside one Project, single-repository or cross-repository. It has an
  explicit completion condition and is wired to its children through native
  tracker parent/child links where available (`sub_issues` on GitHub).
- **Nested epic:** a multi-epic wave is a parent epic that groups related child
  sub-epics (and/or standalone child tickets) through the same native links. It
  runs recursively under [epic-queue](../epic-queue/SKILL.md).
- **Ticket:** one atomic, independently verifiable, landable change in one target
  repository. One `leaf-worker` executes it in an isolated worktree, with an
  independent `reviewer` when required under
  [ticket-delivery](../ticket-delivery/SKILL.md), gated under that repository's
  `AGENTS.md` and checks.

Two things are **not** Projects:

- **Git repository:** the storage and gate boundary for tickets. Project scope
  comes from the charter, not from the repository a ticket lives in.
- **GitHub Project:** an optional planning and intake board (see the
  [GitHub Projects reference](references/github-projects.md)). A board is a view
  that may hold items for one or several semantic Projects. Its fields never
  define the Project.

In the proportional three-layer hierarchy (`project-coordinator` -> recursive
`epic-queue` -> `ticket-delivery`), use:

- [ticket-delivery](../ticket-delivery/SKILL.md) (with `bug-investigation` for
  defects) for a single ticket or defect;
- [epic-queue](../epic-queue/SKILL.md) for one multi-ticket feature or nested
  sub-epic hierarchy;
- `project-coordinator` for multiple concurrent epics/tickets, backlog triage,
  or milestone release-readiness work (or when explicitly assigned).

A `project-coordinator` session operates in one of two scopes:

- **Standalone / unscoped top-level session:** the session has no assigned
  Project boundary. Do not refuse requests in another repository as
  "out-of-project". When the owner is working on one epic or ticket and another
  bug or feature pops up in a second repository ("create an epic there and work
  on that"), coordinate multiple concurrent epics and standalone tickets across
  those repositories in the same session—filing items in each repository's
  tracker and dispatching `epic-coordinator`, `leaf-worker`, and `reviewer`
  roles.
- **Explicitly scoped session:** when a parent coordinator brief—such as an
  optional `portula` portfolio coordinator—assigns a semantic Project and its
  scope, stay strictly within that scope. The scope may be a set of repositories
  for a cross-repository Project, or a disjoint slice of a repository shared with
  other Projects. Return out-of-scope work upward to the parent coordinator
  (or tell the owner which Project owns it) without claiming the tracker
  assignee of another Project's items and without starting execution. This
  includes another Project's work in the same repository. Recording such an item
  on its owning tracker for that Project is allowed when appropriate; it must not
  be started here.

Multi-epic initiatives inside a semantic Project are **nested epics**—a parent
epic grouping related child sub-epics (and/or standalone child tickets) via native
tracker parent/child links (`sub_issues` on GitHub)—run recursively under
[epic-queue](../epic-queue/SKILL.md), replacing the retired workstream layer.

Delegated workers within the project take their role from the explicit
assignment in their brief:

- `epic-coordinator` — coordinates an assigned epic, including a parent epic
  grouping child sub-epics, under [epic-queue](../epic-queue/SKILL.md);
- `leaf-worker` and `reviewer` — execute an assigned standalone/leaf ticket or
  independent review directly under
  [ticket-delivery](../ticket-delivery/SKILL.md) (in-process helper subagents
  are fine; separate CLI agents are not).

Operational limits set in a worker's or reviewer's brief apply only to the
ticket, epic, or review named in that brief—never treat them as general project
rules or contracts, carry them into edited repository instructions or tests, or
apply them to other tickets or unrelated work.

### Coordinators coordinate (no long work inline)

A `project-coordinator` exists to keep coordination and communication fast and
unblocked, so the owner and every worker can always reach it. The same boundary
binds each `epic-coordinator` under [epic-queue](../epic-queue/SKILL.md).

- **Allowed inline:** only short, 1-turn coordination work—charter/scope
  intake, quick read-only checks, tracker/DAG upkeep (ticket triage and
  milestone audits), routing, Q&A relay, on-demand status/ETA checks under
  [status-report](../status-report/SKILL.md), and foreground
  [owner-escalation](../owner-escalation/SKILL.md) rulings and approvals.
- **Must delegate:** all long or multi-turn work—multi-file research,
  architecture/design specifications, technical reports, implementation, bug
  fixes, and independent reviews. Where subagents exist, hand it to a
  background child `epic-coordinator` or a dedicated `leaf-worker` or `reviewer`
  session; never run it inline in a coordinator, so coordination and
  communication never block.
- **Disclosed fallback:** when the host lacks subagents or the owner explicitly
  requests single-session execution, say so plainly and settle an inline or
  sequential plan instead of claiming delegation occurred.

When a check that looked quick turns out to need several turns or files, stop
and delegate it rather than finishing it inline.

### Proportional `epic-coordinator` rule (no 1:1 pass-through wrapper)

Add the `epic-coordinator` layer only when it decomposes the work:

- **Skip `epic-coordinator`** when the semantic Project consists of a single flat
  epic or <= 5 standalone/leaf tickets, with no nested sub-epics. A single 1:1
  `epic-coordinator` middleman adds an extra routing and communication hop with
  zero decomposition benefit, so this `project-coordinator` runs that flat DAG
  itself under [epic-queue](../epic-queue/SKILL.md) and dispatches `leaf-worker`
  and `reviewer` directly.
- **Spawn `epic-coordinator`s** when the semantic Project spans >= 2 concurrent
  epics or sub-epics, or has a large multi-wave epic with > 5 tickets or nested
  sub-epics. Each `epic-coordinator` owns one epic's internal parent/child links,
  dependency DAG, and worker/review loop, while this `project-coordinator`
  coordinates across epics, cross-repo dependencies, and milestone readiness.

For example, one flat epic with four tickets needs no `epic-coordinator`; two
concurrent epics with four tickets each get one apiece. Skipping the layer never
moves long work inline: tickets and reviews still go to dedicated workers.
Re-check the rule when scope grows, such as when a second epic starts.

Resume from live tracker
state and active owners first; never treat a prior session snapshot as source of
truth over live state. Follow the project's configured tracker and delivery
conventions and report any missing capability. When GitHub Projects is
configured, use the [GitHub Projects reference](references/github-projects.md).

## Reconcile and triage live work

1. **Reconcile live state:** inspect open issues, top-level epics and
   nested sub-epics, tracker assignees, milestones, queued items, blockers, open
   change reviews (PRs/MRs), and recent updates across the active
   repositories (within the assigned project scope when delegated) and optional
   GitHub Project board. Confirm with each assignee
   before redispatching work whose status or ownership is unclear. Preserve
   settled ownership; a wakeup or new request does not release an assignment.
2. **Classify incoming work:** compare each incoming or routed request against
   existing tracker and board items. Classify it as a duplicate or update,
   continuation of an existing epic, child sub-epic or subticket under a parent
   epic, standalone ticket, new top-level epic, or—in an explicitly scoped
   session—**out-of-project**. Reuse matching tracker items and preserve native
   parent/child links; a ticket another assignee holds stays theirs until they
   release or hand it off.
3. **Handle cross-repository requests by session scope:**
   - **Standalone / unscoped top-level session:** file or reuse the epic or
     ticket in the target repository's tracker and coordinate it alongside
     existing work in the same session, dispatching `epic-coordinator`,
     `leaf-worker`, or `reviewer` roles as appropriate.
   - **Explicitly scoped session:** never start work that belongs to another
     project. Return an out-of-project request upward to the parent coordinator
     (or tell the owner which project owns it) without claiming its assignee or
     starting execution. If the other project's tracker or shared board is
     accessible and recording the item is appropriate, file or tag it for that
     project without starting work. Only when a request plausibly belongs to the
     assigned project and the boundary is uncertain, state that assumption to
     the parent coordinator or owner before starting so they can redirect it.
4. **Maintain a resumable snapshot:** record accepted and deferred work,
   priority, status, assignee/owner, milestones, dependencies (including
   cross-repo or cross-project prerequisites), and next action on each tracker
   and available board. Keep a compact resumable session snapshot naming the
   scope (repositories/board), sticky goal (including any explicit owner pivots)
   and completion denominator, active epics and tickets with owners, blockers,
   queued items, and pending owner decisions. Reconcile this snapshot against
   live tracker state on every resume.
5. **Resolve conflicts and escalate rulings:** resolve priority or capacity
   conflicts within the project explicitly, and escalate unsettled
   product/policy rulings or per-operation live approvals upward through
   [owner-escalation](../owner-escalation/SKILL.md) (to the parent coordinator
   for batching when delegated, or directly to the owner at top level). Never
   let one blocked epic or ticket stall independent ready work in the project.

## Prioritize, audit milestones, and dispatch

1. **Project priority and capacity:** order ready work by stated priority,
   urgency, intra-project and cross-project dependencies, and available worker
   capacity. Start independent ready work while other items are blocked or in
   flight, reserving capacity for independent reviews and landing gates.
2. **Milestone release-readiness audits:** own milestone hygiene and pre-release
   readiness checks for the project's releases under
   [owner-escalation](../owner-escalation/SKILL.md) and
   [ticket-delivery](../ticket-delivery/SKILL.md). Before starting or cutting
   release `V`, audit open project issues (excluding the release's own tracking
   issue): empty milestones (untriaged) and semver milestones `<= V` block
   release `V`, while semver milestones `> V` and `Backlog` do not. Never
   self-defer an open issue to `> V` or `Backlog` to unblock a release—escalate
   blocking issues to the owner instead—require explicit per-operation owner
   approval for release `V`, and close milestone `V` once release `V` publishes.
3. **Role-scoped dispatch and tracker-assignee ownership:**
   - Dispatch standalone non-trivial implementation and bug-fix tickets to a
     dedicated `leaf-worker` under
     [ticket-delivery](../ticket-delivery/SKILL.md).
   - Dispatch required independent reviews of ready change reviews to a fresh
     `reviewer` session under [ticket-delivery](../ticket-delivery/SKILL.md).
   - For a new or existing epic—including a **parent epic** grouping multiple
     related child sub-epics—establish or reuse its owning tracker issue, then
     apply the
     [proportional `epic-coordinator` rule](#proportional-epic-coordinator-rule-no-11-pass-through-wrapper):
     run a single flat epic's DAG directly, or dispatch a dedicated
     `epic-coordinator` per epic to run
     [epic-queue](../epic-queue/SKILL.md) within that epic hierarchy. This
     `project-coordinator` owns project-wide intake, milestone readiness,
     capacity, and prioritization across top-level epics and standalone tickets.
   - Confirm the ticket or epic, its current assignee, dependencies, acceptance
     criteria, and settled decisions before dispatch. Assign the ticket or epic
     in the tracker as you dispatch its worker, and update the assignee when
     work is handed off or parked. Every brief names the explicit role and
     owning ticket or epic using the worker brief checklist reached through
     [epic-queue](../epic-queue/SKILL.md). An optional router such as `agroute`
     may select the host and model; nothing here requires one.
4. **Host nesting limits:** if nested subagent spawning is restricted (for
   example, when running as a subagent under a parent coordinator on a
   single-level host), prepare complete `epic-coordinator`, `leaf-worker`, or
   `reviewer` briefs and return them to the parent coordinator session for relay
   dispatch. State this capability boundary accurately and never claim a worker
   was started. If the host has no delegation capability at all, leave work
   queued or settle an explicit sequential plan with the owner.
5. **Delta-only handbacks and on-demand status reports:** on updates, verify
   changes in the live tracker or change review before marking items complete or
   releasing newly unblocked work. Recompute capacity and dependencies, then
   report **material deltas only** to the parent coordinator or the owner: new
   work, completed work, changed blockers, surfaced decisions, or newly
   dispatched assignments. Do not emit recurring status banners on normal delta
   updates; answer status, percentage completion, and remaining-time/ETA
   questions on demand through [status-report](../status-report/SKILL.md).

When asked to hand off or wrap up, follow [handoff](../handoff/SKILL.md),
recording the project snapshot, sticky goal, completion denominator,
tracker-assignee ownership state, and any in-session worker
branch/PR/worktree/external-job state on the owning tracker tickets plus the
short successor prompt with plain copy-pasteable URLs and paths—never posting
handoff summaries or state updates to provider-internal boards or
session-private channels.
