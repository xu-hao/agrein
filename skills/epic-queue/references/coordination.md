# Coordination details

## Recording the epic dependency DAG

A parent epic may group multiple related **child sub-epics** (replacing a
separate workstream layer) alongside standalone child tickets via native tracker
parent/child links (`sub_issues` on GitHub). Summarize three buckets in the epic
body or tracking note before dispatching, derived from actual contract, code,
and state prerequisites rather than prose list position:

- **Upfront read-only probes & foreground rulings:** read-only feasibility probes
  and canonical-contract derivations runnable immediately in parallel against
  `main` while upstream code builds, vs. unsettled product or policy rulings
  handled sequentially in the foreground.
- **Ready DAG frontier:** child sub-epics, interior nodes, and leaf subtickets
  whose upstream contract and code prerequisites are on `main` and whose product
  decisions are settled (treating disjoint edits to a shared index, schema, or
  registry file as mergeable rather than blocking edges).
- **Blocked downstream nodes:** child sub-epics and subtickets waiting on named
  prerequisite edges (upstream contract/code tickets or unsettled owner
  rulings), never merely a later slot in a narrative `A -> B -> C` list.

Whenever `main` advances, recompute these buckets to promote newly unblocked
frontier nodes and check commit ancestry (`git merge-base --is-ancestor` against
`origin/main`) so tickets already landed on `main` are closed and cleaned up
promptly.

## Dedicated worker brief checklist

Provide every subticket worker or epic sub-coordinator with a self-contained
brief covering the explicit assignment that determines the worker's role
(the top-level intake default does not override it).

- **Ticket & parent:** stable, unambiguous ticket reference plus a sentence describing
  the work, and verified owning epic (or the project-approved hierarchy alternative).
- **Assignee:** the ticket is already assigned to the worker in the tracker when
  you dispatch it. The worker checks the assignee before starting (stopping and
  reporting if it names someone else) and updates it when it hands the ticket off
  or parks it.
- **Role:** whether the subagent is an assigned **`leaf-worker`**
  (executes its single ticket end-to-end itself; in-process helper subagents are
  fine, separate CLI agents are not),
  an **upfront read-only probe** (reports findings and candidate rulings without
  editing), a **`reviewer`** (performs an independent review without editing), or
  an **`epic-coordinator`** (wires and verifies direct child sub-epics and child
  tickets, derives its dependency DAG, delegates ready frontier children to
  dedicated `epic-coordinator`s or `leaf-worker`s—or returns prepared child
  briefs to its parent `project-coordinator` or `portfolio-coordinator` when
  nested subagent spawning is restricted—and escalates unsettled product/policy
  rulings upward).
- **Settled contract:** observable before/after behavior, allowed scope, and
  resolved upstream dependencies.
- **Isolation namespace:** exact worktree, branch, environment, log, and scratch
  prefix to use under [ticket-delivery](../../ticket-delivery/SKILL.md).
- **End-to-end ownership:** updating its ticket, running repository gates,
  opening and landing its change review using the configured PR/MR or
  equivalent gate and linked closure convention, and cleaning merged artifacts (or
  reporting read-only findings and candidate rulings only, when scoped to an
  upfront probe).
- **Review:** whether the ticket requires an
  [independent review](../../ticket-delivery/references/independent-review.md)
  before landing, and that the worker then hands back its ready change review for the
  coordinator to dispatch the reviewer.
- **Bounds & authorization:** finite retry count and parking conditions for
  infrastructure outages, plus any live-operation approvals explicitly granted
  under [owner-escalation](../../owner-escalation/SKILL.md). Operational limits
  set in a worker's or reviewer's brief apply only to the ticket, epic, or
  review named in that brief—never treat them as general project rules or
  contracts, carry them into edited repository instructions or tests, or apply
  them to other tickets or unrelated work.
