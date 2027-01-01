# How coordinators follow the work tree

A **work unit** is a ticket or an epic. The tracker preserves **ancestry**,
the parent and child links that locate each unit's scope, dependencies,
ownership records, and review history. **Runtime parentage** records which
coordinator registered a worker or reviewer. Short-circuiting removes one
redundant runtime hop while leaving every tracker link in place. In the
example below, tickets A1 and A2 stay under epic A when their sessions move
between coordinators.

The objective is to minimize the number of dedicated epic-coordinator
sessions subject to one owner per scope and a dedicated owner for each epic
with active siblings. When A is the project's only active child, this saves
one coordinator compared with assigning a coordinator to every epic. When
ticket B opens beside A, the extra coordinator gives A a dedicated owner and
adds one runtime hop for A's workers and reviewers. It takes one transfer
per in-flight session to add or remove that hop. The project coordinator
remains required throughout under an active portfolio.

## Legend

- Solid arrows (`-->`) mean **contains**. These are unlabelled tracker links in
  work-tree panels.
- Labelled dashed arrows (`-.->`) show runtime ownership, including management,
  dispatch, and transfers of existing registrations.
- A square box is a project, ticket, worker, or reviewer. A double-square box
  is a coordinator. A stadium box is an epic.
- An ID always names the same entity, and a recurring entity label keeps its ID.
  For example, `A1` is the arrow-keys ticket, `WA1` is its worker, and `RA1` is
  its independent reviewer.

## Work tree for Release 2.4

```mermaid
flowchart TB
  P["Project: Release 2.4"] --> A(["Epic A: Chart navigation"])
  P --> B["Ticket B: Fix the typo in the release help text"]
  A --> A1["Ticket A1: Arrow keys"]
  A --> A2["Ticket A2: Zoom levels"]
```

An **immediate child** is one tracker link below a parent. At `P`, there are up
to two active children in this panel, `A` and `B`. A1 and A2 are **descendants**
of P two links below it. They count at A. A **standalone ticket** has the project
as its parent, so B goes directly to the project coordinator, `PC`.

At each parent, start with the active immediate children. A closed
child stays in the tracker tree and drops out of the active count. With zero
children there is nothing to dispatch. With one child, an epic is carried by
the parent's coordinator and a ticket gets a worker and independent reviewer
from that coordinator. With two or more children, each epic gets one
dedicated coordinator and each ticket still goes directly to the parent's
coordinator. Recursing into every active branch applies the same decision to
a sole epic at any depth.

## Worked example 1 — A is the only active scope

```mermaid
flowchart TB
  PF[["Portfolio coordinator"]] -.->|"hands project work to"| PC[["Project coordinator: Release 2.4"]]
  PC -.->|"covers A directly"| A(["Epic A: Chart navigation"])
  PC -.->|"dispatches"| WA1["Worker: A1"]
  PC -.->|"dispatches"| WA2["Worker: A2"]
  PC -.->|"dispatches independent review"| RA1["Reviewer: A1"]
  PC -.->|"dispatches independent review"| RA2["Reviewer: A2"]
```

The project counts one active child, A, so PC carries A. At A, both active
children are tickets. PC registers their two workers and two independent
reviewers as those sessions become ready. The epic-coordinator count is zero.

## Worked example 2 — B opens beside A

```mermaid
flowchart TB
  PF[["Portfolio coordinator"]] -.->|"hands project work to"| PC[["Project coordinator: Release 2.4"]]
  PC -.->|"registers one coordinator for A"| EA[["Epic coordinator: A"]]
  EA -.->|"manages"| A(["Epic A: Chart navigation"])
  EA -.->|"takes over"| WA1["Worker: A1"]
  EA -.->|"takes over"| WA2["Worker: A2"]
  EA -.->|"takes over independent review"| RA1["Reviewer: A1"]
  EA -.->|"takes over independent review"| RA2["Reviewer: A2"]
  PC -.->|"dispatches B directly"| WB["Worker: B"]
  PC -.->|"dispatches independent review"| RB["Reviewer: B"]
```

B brings the project count to two active children, of which one is an epic.
PC registers one coordinator for A, `EA`, and owns B's direct dispatch. If all
four A sessions in the panel are registered, re-parenting moves four
registrations from PC to EA. The session IDs and reviews remain live. The
epic-coordinator count changes from zero to one.

## Worked example 3 — B finishes while A runs

```mermaid
flowchart TB
  PF[["Portfolio coordinator"]] -.->|"hands project work to"| PC[["Project coordinator: Release 2.4"]]
  PC -.->|"covers A directly again"| A(["Epic A: Chart navigation"])
  PC -.->|"takes over"| WA1["Worker: A1"]
  PC -.->|"takes over"| WA2["Worker: A2"]
  PC -.->|"takes over independent review"| RA1["Reviewer: A1"]
  PC -.->|"takes over independent review"| RA2["Reviewer: A2"]
```

When B's pull request merges, B drops from the active count, which returns
to one. PC takes over A and re-parents the running sessions before EA
retires. The epic-coordinator count goes from one to zero. The tree still
records B and its review history.

## Nested example

In this variant, A has child epic S and later ticket A3, as the work tree at
step N2 shows. A3 is the pan-with-the-mouse ticket. A2 names the zoom ticket in
the flat example.

```mermaid
flowchart TB
  P["Project: Release 2.4"] --> A(["Epic A: Chart navigation"])
  P --> B["Ticket B: Fix the typo in the release help text"]
  A --> S(["Epic S: Zoom levels"])
  S --> S1["Ticket S1: Zoom in and out keys"]
  S1 --> S1a["Ticket S1a: Key repeat"]
  S --> S2["Ticket S2: Zoom reset"]
  S --> S3["Ticket S3: Zoom limits"]
  A --> A3["Ticket A3: Pan with the mouse"]
```

At N0, PC carries A and S. Both parents have just one active immediate
child epic. S has four descendant tickets in the tree, and S counts once at
A. At N1, B opens, PC registers EA, and EA carries S directly. EA takes over
the three S worker registrations shown. Registered reviewers move with the
workers as in the flat example.

```mermaid
flowchart TB
  PF[["Portfolio coordinator"]] -.->|"hands project work to"| PC[["Project coordinator: Release 2.4"]]
  PC -.->|"registers one coordinator for A"| EA[["Epic coordinator: A"]]
  EA -.->|"covers S directly"| S(["Epic S: Zoom levels"])
  PC -.->|"dispatches B directly"| WB["Worker: B"]
  EA -.->|"takes over"| WS1["Worker: S1"]
  EA -.->|"takes over"| WS2["Worker: S2"]
  EA -.->|"takes over"| WS3["Worker: S3"]
```

**Worked example 4 — nested expansion.** When A3 opens, A has two children
in scope, S and A3. Reevaluate at A. EA registers `ES` for S and dispatches
A3 directly. S's workers and reviewers are re-parented to ES. A's owner EA
and B's owner PC stay in place, so the total rises from one to two.

```mermaid
flowchart TB
  PF[["Portfolio coordinator"]] -.->|"hands project work to"| PC[["Project coordinator: Release 2.4"]]
  PC -.->|"registers one coordinator for A"| EA[["Epic coordinator: A"]]
  EA -.->|"registers one coordinator for S"| ES[["Epic coordinator: S"]]
  ES -.->|"takes over"| WS1["Worker: S1"]
  ES -.->|"takes over"| WS2["Worker: S2"]
  ES -.->|"takes over"| WS3["Worker: S3"]
  EA -.->|"dispatches A3 directly"| WA3["Worker: A3"]
  PC -.->|"dispatches B directly"| WB["Worker: B"]
```

**Worked example 5 — resume.** Reconcile the tracker and live org rows, the
runtime records with scope, owner, and session identity. At N3 the same two
parents still have active epic children with siblings. The count stays at
two, and the existing worker and reviewer registrations are reused.

**Worked example 6 — completion.** When S completes at N4, A3 goes on under
EA and the count goes from two to one. When B merges at N5, PC carries A and
takes over A3's registration and any in-flight review. The count returns to
zero.

## Coordinator counts

Add one for each active epic whose parent has at least two active immediate
children. At N2, the project contributes one (A), A contributes one (S), and
S contributes zero (only tickets). The table assumes each transition has
capacity to settle. The project coordinator is outside the count.

| Step | Event | Epic coordinators | Change |
| --- | --- | --- | --- |
| 0 | Release 2.4 has epic A only | 0 | 0 |
| 1 | Ticket B opens | 1 (EA) | +1 |
| 2 | A1 and A2 keep their workers and reviews | 1 (EA) | 0 |
| 3 | B merges while A is active | 0 | −1 |
| N0 | Release has A, A has only epic S | 0 | 0 |
| N1 | B opens and EA carries S | 1 (EA) | +1 |
| N2 | Ticket A3 opens under A | 2 (EA, ES) | +1 |
| N3 | The session resumes | 2 (EA, ES) | 0 |
| N4 | S completes | 1 (EA) | −1 |
| N5 | B merges and A3's sessions return to PC | 0 | −1 |

## Controls

| Control | Input | Expected result |
| --- | --- | --- |
| C1 | A alone | PC carries A, with zero epic coordinators. |
| C2 | A and independent ticket B | One epic coordinator for A. PC owns B's worker and review. |
| C3 | B completes while A runs | Zero epic coordinators. A's running sessions move to PC. |
| C4 | B grows into a second real epic | Two epic coordinators, one per epic. |
| C5 | Only standalone tickets are active | Zero epic coordinators at any ticket count. |
| C6 | Resume, replay, or wait with the same live inputs | Same owners and session IDs. Zero duplicate dispatches. |
| C7 | Quota blocks a move | The current owner stays recorded and the pending move stays visible on the org row. Zero second dispatches. |
| C8 | A distinct project arrives in the same repository | The portfolio forwards it to that project's own project coordinator. The current project's owners stay in place. |
| N1–N5 | B opens, A3 opens, resume, S completes, B merges | The epic-coordinator count follows 1, 2, 2, 1, 0. |

An amendment about zoom inside an existing epic goes to that epic's owner
and adds zero work units. An independent ticket added at a parent contributes
one active child there. The current rule counts ticket children inside an
epic. Whether those tickets should be treated differently is an open owner
question.

## Counterexamples

| Counterexample | Forbidden outcome | Rule that prevents it |
| --- | --- | --- |
| X1 | A standalone ticket gets an epic coordinator | Ticket children always use direct worker and review dispatch. |
| X2 | The project inserts a relay coordinator for its single flat epic | The project coordinator carries the sole epic. |
| X3 | A2 is moved out of A to avoid a coordinator | Tracker ancestry is preserved across runtime changes. |
| X4 | A1 or A2 restarts when EA arrives or closes | Transfer the current worker and reviewer registrations. |
| X5 | Two coordinators own the same epic | Assign one owner per scope. A quota-blocked transfer leaves the current owner in place. |
| X6 | A counts S's four descendant tickets toward its threshold | S contributes one immediate child at A. |
| X7 | The portfolio dispatches a worker or reviewer | The portfolio hands project work to its project coordinator. |
| X8 | A completed project is reused based on a similar name | Reconcile scope and live org rows before forwarding. |

## Project boundary under a portfolio

A project is a goal. Two goals in one repository can be separate projects, and
one goal can span several repositories. Under an active portfolio, exactly one
project coordinator is required for each project. The portfolio routes to
that coordinator, which reuses the live owner of each affected scope. This
boundary applies even to a project with one ticket or one epic. A session
without a portfolio keeps direct leaf routing when the work has no live
project coordinator.

The rule assumes clean tracker ancestry, a known active set, and current
runtime org rows. It governs ownership, independent of worker duration or
the number of dependencies. The tracker and the runtime can be stale at
different times. Inspect both before dispatch and keep the pending move
visible when capacity blocks it. Routing unavailable or quota exhausted
stops the affected dispatch and surfaces the error to the owner. Use a
transport relay only when the coordinator explicitly asks for one and the
host forbids nested delegation. A relay carries the brief while the owning
coordinator retains the scope.

## Structural verification

The counts are consequences of the workflow rule. This plugin ships
instructions, and the optional coordinator runtime has its own behavioral
checks. The diagram checker aims to reject malformed panels before publication,
trading support for the whole Mermaid language for a small, deterministic subset.
It assumes one declaration or edge per line and the arrow convention in the legend.
From the repository root, check the diagrams' structure and stable IDs
with `python3 scripts/check-mermaid-diagrams.py skills/project-coordinator/references/coordinator-work-tree.md`.

A **subgraph** groups diagram elements without changing their IDs or edges. Its declaration
starts with `subgraph`, an identifier beginning with an ASCII letter and continuing with
letters, digits, or underscores, and an optional label. The label may be double-quoted,
bracketed, or double-quoted inside brackets. Every delimiter must close, and no trailing
text is accepted. Each identifier may be declared only once within a panel; separate panels
may reuse it. A **stack** records the still-open subgraphs in nesting order: opening a
parent then a child takes the stack size from zero to one to two, and two `end` lines
return it to zero. An `end` with an empty stack fails immediately; an opening left on the
stack at the panel boundary also fails. A final depth of zero alone cannot prove valid
declarations or unique identifiers.

The package tests wrap the first panel of this shipped report in disposable copies and
run the checker. These examples each keep the original seven panels and 25 node IDs:

| Added opening / closing lines | Expected checker exit | Reason |
| --- | --- | --- |
| `subgraph Root ["Root label"]`, `subgraph Child [Child label]` / two `end` lines | 0 | Valid nested groups must not trigger rejection. |
| `subgraph Root ["unclosed"` / `end` | 1 | Balanced quotes cannot substitute for a missing bracket. |
| `subgraph Root "unclosed` / `end` | 1 | The label's quote never closes. |
| `subgraph Root` / two `end` lines | 1 | The extra close has no opening. |
| `subgraph Root` / no close | 1 | One opening remains at the panel boundary. |
| Two `subgraph Root` declarations / two `end` lines | 1 | Balanced nesting cannot substitute for distinct identifiers. |

Run `python -m pytest -q -s tests/test_plugin_package.py -k subgraphs` to recompute
these exits. Empty input, missing panels, and unsupported diagram statements are errors.
This structural subset does not validate layout, all styling syntax, or runtime ownership.
The Sphinx build displays Mermaid source as code.
Browser rendering of the diagrams was outside verification.
