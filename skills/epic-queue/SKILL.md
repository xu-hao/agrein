---
name: epic-queue
description: >-
  Use when decomposing multi-ticket, nested-epic, or cross-repo work, managing
  an epic queue, wiring the configured tracker’s parent and child relationships
  (including parent epics grouping child sub-epics), deriving an explicit
  dependency DAG, clustering bug bursts by root cause before dispatch, or
  coordinating leaf workers and epic sub-coordinators across ready frontier
  nodes.
---

# Epic queue

Use within an epic—recursively across nested epics as well as single-level
epics—to coordinate its multi-ticket or cross-repo work, when a repository
requires every non-epic ticket to belong to a parent epic, or when a subagent is
assigned an epic or interior multi-ticket node to run as an `epic-coordinator`.

Definitions, independent of repository boundaries:

- **Epic:** a bounded, closable multi-ticket feature, improvement, or bug-fix
  wave inside one semantic Project. It may be single-repository or cross-repository,
  and it is wired to its child tickets through native tracker parent/child links
  (`sub_issues` on GitHub).
- **Nested epic:** a multi-epic wave inside a Project is modeled as a **parent
  epic** that groups multiple related **child sub-epics** (and/or standalone
  child tickets) using the same native links, replacing the retired workstream
  layer. Each sub-epic is itself an epic and may nest further.
- **Ticket:** one atomic, independently verifiable, landable change in one target
  repository, executed by a `leaf-worker` in an isolated worktree and gated under
  that repository's `AGENTS.md` and checks. Leaf tickets are the only nodes that
  carry a single change; epics coordinate them.

A Project is a semantic work scope, not a repository, and a GitHub Project is a
planning board, not a Project; see the
[project-coordinator work hierarchy](../project-coordinator/SKILL.md#work-hierarchy-and-definitions).

The explicit assignment determines a delegated worker's role. Multiple
concurrent epics or standalone tickets, backlog triage, and milestone
release-readiness work belong to
[project-coordinator](../project-coordinator/SKILL.md). Single non-trivial
standalone tickets delegate to a dedicated `leaf-worker` under
[ticket-delivery](../ticket-delivery/SKILL.md).

## Establish and verify the owning hierarchy

1. Organize multi-ticket or multi-epic initiative work under one owning epic in
   the configured tracker, attaching child sub-epics and leaf child tickets via
   verified native parent/child links where available; a checklist or cross-link
   alone does not establish a native relationship.
2. Find or create the owning epic first, then attach each child before execution.
   Cite stable, unambiguous ticket references plus a sentence describing the work.
   For GitHub’s numeric attachment and exact verification commands, see the
   [GitHub sub-issues adapter](references/github-sub-issues.md).
3. If native relationships are unavailable, report the capability gap and follow
   the project’s required alternative. Record explicit parent and child links
   when permitted; if native parenting is mandatory, park dispatch until the
   requirement is satisfied or the owner settles an exception. Never claim a
   native link exists without verification.
4. Never self-parent an epic or silently move a ticket from another owning epic.
   Repair or park broken parenting before implementation starts. Record the DAG
   and prepare briefs using [coordination details](references/coordination.md).

## Derive the dependency DAG upfront

1. Read the whole epic—current behavior, contracts, prerequisites, and acceptance
   criteria—before autonomous child execution starts.
2. Build explicit DAG edges from actual contract, code, and state prerequisites;
   narrative `A -> B -> C` lists and checkpoint order are not sequential blockers.
3. Separate **hard dependencies** (unsettled upstream contracts or overlapping
   behavioral rewrites of one seam) from **soft shared-file overlaps** (shared
   index, schema, or registry files whose disjoint sections Git or an ordinary
   target merge reconciles). Separate files do not make tickets
   decision-independent, and one shared registry file alone does not create a
   blocking edge.
4. Batch predictable product or policy questions for the owner upfront through
   [owner-escalation](../owner-escalation/SKILL.md) instead of discovering them
   one child ticket at a time.

## Cluster bug bursts before dispatch

When several bug or regression tickets arrive together, run the bounded signature
and code-path cause check in [bug-investigation](../bug-investigation/SKILL.md)
before fanning out workers. Group shared-cause symptoms under one root-cause
ticket whose fix closes them, link recurrences to the original fix, and dispatch
only distinct causes in parallel—never parallel symptom patches that collide on
the merge queue.

## Schedule the ready DAG frontier and upfront probes

1. Decouple read-only probes from upstream merges: run a downstream ticket's
   read-only feasibility probe or canonical-contract derivation that depends only
   on `main` and existing docs or SDKs upfront, in parallel with upstream code
   branches, so owner rulings surface early.
2. Serialize **only** owner escalations (unsettled product or policy rulings, run
   sequentially in the foreground) and dependent code builds whose upstream
   contract or code prerequisites have not landed on `main`.
3. Dispatch **every ready frontier node** in parallel—interior branch root or
   leaf—whose upstream contract and code prerequisites are on `main`, whose
   decisions are settled, and whose worktree and scratch paths are isolated.
4. Recompute the frontier on every `main` advance: release newly unblocked
   downstream nodes, and close and clean up any open ticket whose commits are
   already ancestors of `main` (`git merge-base --is-ancestor`).

## Delegate leaf workers and epic sub-coordinators

1. Spawn one dedicated subagent per ready frontier node or upfront read-only
   probe. Assign its ticket in the tracker as you dispatch it, so the assignee
   shows the ticket is taken (never dispatch a ticket someone else holds), and
   name its role and owning ticket or epic in the brief using the
   [worker brief checklist](references/coordination.md). If the host lacks
   subagent delegation (or the owner explicitly requests single-session
   execution), report the capability boundary and settle
   a sequential plan instead of claiming delegation occurred.
2. **Assigned leaf-ticket worker:** executes its leaf ticket end-to-end directly
   via [ticket-delivery](../ticket-delivery/SKILL.md)—its own worktree, tests,
   tracker updates, change review, repository gates, landing, and cleanup. It
   does the work itself: in-process helper subagents are fine, separate CLI
   agents (`claude -p`, `codex exec`, `agy -p`) are not. When an independent
   review is required, the leaf worker hands back its ready change review for the
   coordinator to dispatch a separate reviewer, and lands after a clean verdict.
3. **Assigned epic or interior multi-ticket subagent (`epic-coordinator`):**
   when a subagent is assigned a parent epic, child sub-epic, or interior
   multi-ticket node rather than a leaf ticket, it checks the epic's assignee
   like any worker before starting, then acts as an `epic-coordinator`
   (sub-coordinator) under `epic-queue`: owning its direct parent/child wiring,
   dependency DAG derivation across child sub-epics and child tickets, and
   delegation of ready frontier children to dedicated `epic-coordinator`s or
   `leaf-worker`s (or returning prepared child briefs to its parent
   `project-coordinator` if the host restricts nested subagent spawning). It escalates unsettled product/policy rulings and
   live-operation approvals up to its parent coordinator/owner through
   [owner-escalation](../owner-escalation/SKILL.md).
4. **Coordinators coordinate (no long work inline):** a `project-coordinator`
   or `epic-coordinator` exists to keep coordination and communication fast and
   unblocked. Inline, it does only short, 1-turn coordination work: charter/scope
   intake, quick read-only checks, tracker/DAG upkeep, routing, Q&A relay,
   on-demand status/ETA checks (`status-report`), and foreground
   [owner-escalation](../owner-escalation/SKILL.md) rulings and approvals. All
   long or multi-turn work—multi-file research, architecture/design
   specifications, technical reports, implementation, bug fixes, and independent
   reviews—MUST be delegated, where subagents exist, to a background child
   `epic-coordinator` or a dedicated `leaf-worker` or `reviewer` session, never
   run inline in the coordinator, so coordination and communication never block.
   The only exception is the disclosed single-session/no-subagent fallback in
   step 1. Upfront read-only probes that span several files or turns are
   delegated like any other frontier node.
5. **Proportional `epic-coordinator` rule (no 1:1 pass-through wrapper):**
   - **Skip `epic-coordinator`** when a semantic Project consists of a single
     flat epic or <= 5 standalone/leaf tickets, with no nested sub-epics. A
     single 1:1 middleman adds an extra routing and communication hop with zero
     decomposition benefit, so the `project-coordinator` runs that flat DAG under
     this skill and dispatches `leaf-worker` and `reviewer` directly.
   - **Spawn `epic-coordinator`s** when a semantic Project spans >= 2 concurrent
     epics or sub-epics, or has a large multi-wave epic with > 5 tickets or nested
     sub-epics. Each `epic-coordinator` owns one epic's internal parent/child
     links, dependency DAG, and worker/review loop, while the
     `project-coordinator` coordinates across epics, cross-repo dependencies, and
     milestone readiness.
6. **Coordinator boundary and delta-only handbacks:** a `project-coordinator` or
   `epic-coordinator` owns its DAG, ready frontier, review dispatch, and
   escalations; it does not collect worker diffs into one worktree or become a
   change-landing bottleneck, and it pauses affected downstream nodes when a worker
   uncovers an unsettled product rule. After the initial status summary, wakeups
   and handbacks report **material deltas only**: landed work, newly unblocked
   frontier nodes, changed blockers, new findings, or newly surfaced decisions.
   Never repeat unchanged full reports or emit no-change heartbeats.
