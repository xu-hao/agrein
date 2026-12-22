---
name: status-report
description: >-
  Use on demand when the owner asks for a status report, where the session
  stands, percentage completion, or remaining time/ETA, or invokes
  status-report explicitly. Strictly read-only: anchors a sticky session goal,
  verifies live ground truth for a transparent completion percentage, and gives
  a calibrated critical-path ETA separating active execution from external or
  owner waits. Not for normal coordinator delta updates, narrow single-item
  checks, or handoffs.
---

# Status report

Use this workflow **on demand only**—when the owner asks for a status report,
where the session stands, percentage completion, or how long remains (ETA), or
invokes `status-report` explicitly.

Do **not** emit a recurring status header or banner on normal coordinator delta
updates (those stay delta-only under
[portfolio-coordinator](../portfolio-coordinator/SKILL.md) and
[project-coordinator](../project-coordinator/SKILL.md)). Keep narrow
single-item checks (such as "did PR #63 merge?" or "is check-90c1 done?")
concise and direct unless the owner asks for session status, progress
percentage, or remaining time.

## Strictly read-only

Answering a status request is **strictly read-only**:

- Never edit files, commit, or push.
- Never dispatch workers, reassign or close tickets, or post tracker mutations.
- Never start polling loops, background waiters, or timers.
- Never start a [handoff](../handoff/SKILL.md).

Inspect live state once, synthesize the report, and return directly.

## 1. What this session is about (sticky session goal)

Anchor the session's goal once and keep it sticky across every status report:

1. **Initial anchor:** capture the goal from the owner's opening request,
   including the linked portfolio projects, project, parent epic, epic, or
   tickets and what **100% done** means for the session.
2. **Handoff inheritance:** when continuing handed-off work, inherit the sticky
   session goal (including any recorded owner pivots) and completion
   denominator from the [handoff](../handoff/SKILL.md) comments or resumable
   session snapshot rather than inventing a new goal or resetting progress.
3. **No silent drift:** repeat the sticky goal verbatim or near-verbatim in
   every status report. Never silently rewrite it to describe only the latest
   sub-task, bug detour, or review fix.
4. **Explicit owner pivots only:** change the sticky goal **only** when the
   owner explicitly pivots scope or objective, and record the pivot in the
   report (for example, `Pivoted from <previous goal> to <new goal> on owner
   request`).
5. **Mid-session cold start:** if asked for status mid-session with no pinned
   goal yet, derive the goal from the opening request and linked tracker items
   rather than the most recent sub-task. State it clearly and invite correction
   only if the scope is genuinely ambiguous.

## 2. Where we are (grounded completion percentage)

Compute completion from an explicit, visible denominator tied to the sticky
goal and verified against live ground truth—never from chat memory alone:

1. **Visible denominator:**
   - For portfolio, project, parent-epic, or multi-ticket epic sessions, count
     project, epic, ticket, or deliverable units tied to the sticky goal (weight
     units explicitly when effort is clearly uneven, and show the weights). In a
     portfolio-level rollup across multiple projects, group units by project and
     surface any cross-project dependency edges alongside intra-project progress.
   - For single-ticket work under
     [ticket-delivery](../ticket-delivery/SKILL.md), break the ticket into
     explicit lifecycle phases (for example: `scope`, `implement`, `verify`,
     `review`, `land`).
2. **Verify live ground truth:** inspect the configured tracker items and
   assignees, open change reviews (PRs/MRs) with CI and review status,
   `origin/main` commit ancestry, running or queued jobs and subagents, and
   active blockers.
3. **Separate verified from unverified:** explicitly distinguish facts verified
   from live tools from anything unverified or inaccessible (for example, an
   unreachable CI service or an external worker whose log is unavailable).
4. **Cap partial credit on unlanded work:** do not let unverified or unlanded
   in-flight work push a unit to 95%–100%. Cap partial credit until checks,
   required independent reviews, and landing actually complete so progress does
   not stall at 95% while gates or reviews remain.
5. **Transparent scope shifts:** when newly discovered scope (a bug detour,
   review rework, or an added requirement) changes total work, update the
   denominator openly and explain why the percentage shifted (for example,
   `50% -> 40% after adding bug-fix ticket #118`).
6. **Surface drift and silent stalls:** explicitly call out mismatches or
   stalls found during verification, including:
   - an assigned ticket with no active worker and no open change review;
   - an open ticket whose commits have already landed on `origin/main`;
   - a change review stuck on failing CI or waiting on review;
   - a pending owner ruling or live-operation approval under
     [owner-escalation](../owner-escalation/SKILL.md).

## 3. How long to complete this session (calibrated ETA)

Always provide a concrete remaining-time **range** with its basis and main
uncertainty or risk. Never report false single-minute precision and never
refuse to estimate.

1. **Observed pace and critical path:**
   - Ground estimates in observed wall-clock pace from actual commit, change
     review, job, or session timestamps whenever completed units or gate runs
     exist.
   - Follow the **critical path**: overlap work running in parallel instead of
     summing it, and sum serial dependencies, required independent reviews, and
     landing gates.
   - On a cold start with no completed unit or gate run yet, state explicit
     per-step estimates and mark the range as cold-start.
2. **Separate execution time from waits:** report **active execution time**
   separately from **external or owner waits** (pending owner rulings,
   live-operation approvals, CI or service outages) so the owner can see both
   how much work remains and what is paused on a decision or external dependency.
3. **Unbounded investigations:** when root cause or full scope is not yet
   known, give an ETA to the **next decision checkpoint** (for example, when
   reproduction or root-cause analysis finishes) alongside a clearly labeled
   **low-confidence end-to-end range**.

## Report format and continuity

Keep the report compact and scannable with three sections:

- **What this session is about** — sticky goal, what 100% done means, and any
  recorded owner pivot.
- **Where we are — `X%`** — explicit denominator and per-unit/phase breakdown,
  verified live state vs. unverified sources, active work, and any drift or
  stalls.
- **How long to complete — `<range>`** — active execution time vs. external or
  owner waits, critical-path basis, and main risk (plus next decision
  checkpoint for unbounded investigations).

When a session later wraps up or hands off, [handoff](../handoff/SKILL.md)
carries the sticky session goal (including any pivots) and completion
denominator into each owning ticket's handoff comment and the short successor
prompt so the successor continues without drifting or resetting `%`.

See [worked status reports](references/worked-status-report.md) for concrete
examples covering an active multi-ticket report with critical-path ETA and
owner wait, an explicit owner pivot with denominator shift and unbounded
investigation, a handed-off continuation, and a portfolio-level cross-project
rollup.
