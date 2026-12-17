# Coordination details

## Recording the epic dependency DAG

Summarize three buckets in the epic body or tracking note before dispatching,
derived from actual contract, code, and state prerequisites rather than prose
list position:

- **Upfront read-only probes & foreground rulings:** read-only feasibility probes
  and canonical-contract derivations runnable immediately in parallel against
  `main` while upstream code builds, vs. unsettled product or policy rulings
  handled sequentially in the foreground.
- **Ready DAG frontier:** interior and leaf subtickets whose upstream contract
  and code prerequisites are on `main` and whose product decisions are settled
  (treating disjoint edits to a shared index, schema, or registry file as
  mergeable rather than blocking edges).
- **Blocked downstream nodes:** subtickets waiting on named prerequisite edges
  (upstream contract/code tickets or unsettled owner rulings), never merely a
  later slot in a narrative `A -> B -> C` list.

Whenever `main` advances, recompute these buckets to promote newly unblocked
frontier nodes and check commit ancestry (`git merge-base --is-ancestor` against
`origin/main`) so tickets already landed on `main` are closed and cleaned up
promptly.

## Dedicated worker brief checklist

Provide every subticket worker or epic sub-coordinator with a self-contained
brief covering the explicit assignment that determines the worker's role
(the top-level intake default does not override it). When routing with `agroute` +
`agrein`, pass matching `--meta role=<epic-coordinator|leaf-worker|reviewer>`
(`--meta epic=#N`, `--meta ticket=#M`, plus `--replaces <route_id>` or
`--meta handoff=true` for handoffs) so `agrein pre-plan` and `agrein hook` bind
the spawned child session automatically. For a routed native subagent, also put
that dispatch's own `agroute-route: route-<id>` token (and no other) in its prompt:
parallel subagents bind by this token, and `agrein hook` enforces no role on a
subagent it cannot bind.

- **Ticket & parent:** stable, unambiguous ticket reference plus a sentence describing
  the work, and verified owning epic (or the project-approved hierarchy alternative).
- **Role:** whether the subagent is an assigned **leaf-ticket worker**
  (executes its single ticket end-to-end directly; `agrein hook` blocks delegation),
  an **upfront read-only probe** (reports findings and candidate rulings without
  editing), or an **epic / interior sub-coordinator** (wires child relationships,
  derives its dependency DAG, delegates ready frontier subtickets to dedicated
  workers, and escalates unsettled product/policy rulings up to its parent
  coordinator/owner).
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
  under [owner-escalation](../../owner-escalation/SKILL.md).
