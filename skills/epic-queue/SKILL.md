---
name: epic-queue
description: >-
  Use when decomposing multi-ticket or cross-repo work, managing an epic
  queue, wiring the configured tracker’s parent and child relationships, deriving an
  explicit dependency DAG, clustering bug bursts by root cause before dispatch,
  or coordinating leaf workers and epic sub-coordinators across ready frontier
  tickets.
---

# Epic queue

Use within an epic to coordinate its multi-ticket or cross-repo work, when a
repository requires every non-epic ticket to belong to a parent epic, or when a
subagent is assigned an epic or interior multi-ticket node to run as a
sub-coordinator. The explicit assignment determines a delegated worker's role.
Default top-level implementation intake, including first and later requests,
and cross-workstream prioritization belong to
[workstream-coordinator](../workstream-coordinator/SKILL.md). Single
non-trivial tickets also delegate from top-level sessions to a dedicated leaf
worker under [ticket-delivery](../ticket-delivery/SKILL.md).

## Establish and verify the owning hierarchy

1. Organize multi-ticket work under one owning epic in the configured tracker.
   Use and verify native parent/child links where available; a checklist or
   cross-link alone does not establish a native relationship.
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
   probe. Name its role and owning ticket or epic in the brief using the
   [worker brief checklist](references/coordination.md), and when routing with
   `agroute` + `agrein` pass `--meta role=<epic-coordinator|leaf-worker|reviewer>`
   (`--meta epic=#N`, `--meta ticket=#M`) so `agrein pre-plan` and `agrein hook`
   enforce hierarchy, active ownership, and child role binding mechanically.
   If the host lacks subagent delegation (or
   the owner explicitly requests single-session execution), report the capability
   boundary and settle
   a sequential plan instead of claiming delegation occurred.
2. **Assigned leaf-ticket worker:** executes its leaf ticket end-to-end directly
   via [ticket-delivery](../ticket-delivery/SKILL.md)—its own worktree, tests,
   tracker updates, change review, repository gates, landing, and cleanup.
   `agrein hook` blocks subagent/CLI worker delegation from `leaf-worker` and
   `reviewer` sessions at `PreToolUse`; when an independent review is required,
   the leaf worker hands back its ready change review for the coordinator to
   dispatch a separate reviewer, and lands after a clean verdict.
3. **Assigned epic or interior multi-ticket subagent (sub-coordinator):** when a
   subagent is assigned an epic or interior multi-ticket node rather than a leaf
   ticket, it acts as a **sub-coordinator** under `epic-queue`: owning its
   parent/child wiring, dependency DAG derivation, and delegation of ready frontier
   child subtickets to dedicated workers (or reporting child briefs back to its
   parent coordinator if the host restricts nested subagent spawning). It
   escalates unsettled product/policy rulings and live-operation approvals up to
   its parent coordinator/owner through
   [owner-escalation](../owner-escalation/SKILL.md).
4. **Coordinator boundary and delta-only handbacks:** a top-level coordinator or
   epic sub-coordinator owns its DAG, ready frontier, review dispatch, and
   escalations; it does not collect worker diffs into one worktree or become a
   change-landing bottleneck, and it pauses affected downstream nodes when a worker
   uncovers an unsettled product rule. After the initial status summary, wakeups
   and handbacks report **material deltas only**: landed work, newly unblocked
   frontier nodes, changed blockers, new findings, or newly surfaced decisions.
   Never repeat unchanged full reports or emit no-change heartbeats.
