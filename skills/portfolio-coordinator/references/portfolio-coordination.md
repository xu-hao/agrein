# Portfolio coordination reference

Use these templates and decision rules with
[portfolio-coordinator](../SKILL.md) when coordinating intake, dependencies,
status rollups, and host capability fallbacks across multiple projects.

## 1. Resumable portfolio snapshot template

Keep a compact portfolio registry in session state (and include it in ticket
handoff notes or the successor prompt under [handoff](../../handoff/SKILL.md))
so resumption always reconciles live tracker truth against an explicit cross-project
map:

```markdown
## Portfolio snapshot — <YYYY-MM-DD HH:MM UTC>

- **Sticky portfolio goal:** <opening cross-project objective + any recorded
  owner pivots; what 100% done means across projects>
- **Completion denominator:** <explicit project/epic/ticket units and weights,
  e.g., 5 ticket units across 2 active projects>
- **Host delegation mode:** <nested-subagents | peer-sessions | parent-relay |
  single-session-sequential>

### Active projects (at most one project-coordinator per project)
| Project | Repositories / Board | Active project-coordinator | Priority & capacity | Live status & active items |
| --- | --- | --- | --- | --- |
| Public API | `<org>/<api-repo>`, Project #4 | subagent `pc-public-api` | P1 (2 worker slots) | Epic #12 (`0.4.0` schema) active; PR #19 in independent review |
| Billing | `<org>/<billing-repo>`, Project #7 | subagent `pc-billing` | P2 (1 worker slot) | Bug ticket #31 active; epic #34 queued on Public API #12 |

### Cross-project dependencies
- `Public API` `#12 — publish invoice line-item v2 schema` (target: merged on
  `<org>/<api-repo>` `main`) -> blocks `Billing` `#34 — adopt line-item v2
  schema in invoice totals` (upfront read-only schema probe in `Billing`
  allowed immediately; code edits wait on `Public API` `#12` landing).

### Pending owner decisions & live approvals
- `Public API` release `0.4.0`: milestone audit clear once `#12` lands;
  per-operation release approval not yet requested (will escalate via
  `owner-escalation` after `#12` merges).
```

Always verify each linked issue, pull request, milestone, and assignee against
the live tracker on resume before acting on the snapshot.

## 2. Worked example: multi-project intake and cross-project dependency routing

Suppose the owner talks to `portfolio-coordinator` and sends three items in one
turn while `Public API` already has an active epic (`#12 — publish invoice
line-item v2 schema`):

1. "Add a schema compatibility check to `Public API` `#12`."
2. "Fix `Billing` invoice rounding to consume the new `Public API` v2 line-item
   schema, and also fix the standalone `Billing` CSV export crash."
3. "Cut `Public API` `0.4.0` once `#12` lands."

`portfolio-coordinator` handles the turn without asking the owner to switch
sessions:

1. **Accept and classify by project:**
   - Item 1 and item 3 belong to the `Public API` project (`<org>/<api-repo>`).
   - Both parts of item 2 belong to the `Billing` project
     (`<org>/<billing-repo>`).
2. **Route to at most one `project-coordinator` per project:**
   - Reuse the existing `Public API` `project-coordinator` (`pc-public-api`) and
     forward the `#12` compatibility-check addition plus the pre-release
     milestone readiness audit for `0.4.0`.
   - Spawn (or route to) a single `Billing` `project-coordinator` (`pc-billing`)
     with both `Billing` items and the explicit cross-project dependency rule.
3. **Coordinate the cross-project edge without blocking unrelated work:**
   - `pc-billing` tracks and dispatches the standalone CSV export crash fix
     immediately to a `leaf-worker` under
     [ticket-delivery](../../ticket-delivery/SKILL.md) (and runs any read-only
     feasibility check for the v2 schema against current docs), while holding
     code changes on the v2 invoice-rounding ticket until `Public API` `#12`
     lands on `main`.
4. **Gate live operations cleanly:**
   - `portfolio-coordinator` records that `Public API` `0.4.0` requires both a
     clean milestone release-readiness audit (`pc-public-api` checks open
     untriaged and `<= 0.4.0` issues) and explicit per-operation owner approval
     under [owner-escalation](../../owner-escalation/SKILL.md) once `#12` lands.
5. **Delta handbacks and on-demand rollups:**
   - When `Public API` `#12` merges, `portfolio-coordinator` notifies
     `pc-billing` that the upstream prerequisite is satisfied so `Billing`'s
     blocked ticket dispatches immediately, and surfaces the `Public API` `0.4.0`
     release-approval escalation to the owner.
   - If the owner asks "Where do we stand across everything and how much
     longer?", `portfolio-coordinator` runs
     [status-report](../../status-report/SKILL.md) inline across both projects,
     overlapping parallel `Public API` and `Billing` critical paths and
     separating active execution time from the `0.4.0` owner-approval gate.

## 3. Host-nesting capability and fallback guide

Use the highest-fidelity mode the current host supports, and state the active
mode honestly whenever nesting is restricted:

| Host capability | How `portfolio-coordinator` operates | Who spawns `epic-coordinator`, `leaf-worker`, and `reviewer` | Required disclosure |
| --- | --- | --- | --- |
| **Full nested subagents** | Spawns at most one subagent `project-coordinator` per active project | Each `project-coordinator` (and child `epic-coordinator` under [epic-queue](../../epic-queue/SKILL.md)) spawns its own next level | Normal delta updates naming active projects and assigned tickets |
| **Peer coordinator sessions** (e.g., separate persistent sessions or `portula coord` per project) | Routes cross-project intake and dependencies through each project's tracker/board without spawning a duplicate `project-coordinator` | Each peer `project-coordinator` session dispatches within its own project | Report which peer session / board queue owns each routed item |
| **Single-level subagents only (parent-relay)** | Subagent `project-coordinator` triages its project and returns prepared worker briefs; `portfolio-coordinator` relays the spawns (or runs [project-coordinator](../../project-coordinator/SKILL.md) directly when only one project is in scope) | `portfolio-coordinator` spawns the prepared `epic-coordinator` / `leaf-worker` / `reviewer` briefs at top level and assigns tickets on dispatch | State explicitly that nested subagent spawning is unavailable and top-level relay (or single-project direct mode) is active |
| **No subagents / explicit single-session request** | Maintains the portfolio registry, queues deferred projects, and agrees on a sequential execution order with the owner | No subagents spawned; approved tickets run sequentially inline under [ticket-delivery](../../ticket-delivery/SKILL.md) | Report the missing delegation capability plainly; never claim a coordinator or worker was started |
