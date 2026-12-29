---
name: ticket-delivery
description: >-
  Use before changing code, documentation, configuration, infrastructure, or live
  state to track a ticket in the configured tracker, delegate non-trivial tickets from top-level
  sessions or execute directly as an assigned leaf worker in an isolated git
  worktree, verify observable behavior with complete logs, land the reviewed change,
  clean up merged or squash-merged artifacts safely, and deliver a concise handoff.
---

# Ticket delivery

Apply in the repository being changed; explicit owner instructions and
established project contracts take precedence. Read the contributor rules and
search open tickets before filing duplicates.

## Track before editing

1. Create or claim a ticket in the project’s configured tracker **before** changing code, documentation,
   configuration, infrastructure, or live state. Read-only analysis, ticket
   filing/maintenance, and local workstation repair need no change ticket.
2. A ticket belongs to its tracker assignee. Before starting, read the
   assignee. If it names someone else, do not start: tell whoever dispatched you
   (or the owner) and stop. If it names nobody, assign yourself, then start; if
   it already names you (a coordinator assigns the ticket when it dispatches a
   worker), just start. A reviewer starts regardless of who is assigned: it
   reads the assignee and leaves it unchanged. Agents usually share one tracker
   login, so the assignee shows the ticket is taken while the latest handoff or
   status comment names the session that owns it. When you hand the ticket off
   or park it, update the assignee so it never names an agent that has stopped
   working on it. Where the tracker has no assignee, report the gap and follow
   the project's own ownership convention.
3. Cite every ticket with a stable, unambiguous tracker reference or URL plus
   one sentence describing the actual work; never use a bare number or title.
   Follow the project’s configured tracker and change review workflow. For
   GitHub commands (including assignees, milestones, and release-readiness
   audits) and closure syntax, see the
   [GitHub workflow](references/github-workflow.md).
4. For multi-ticket work, cross-repo coordination, or repositories that require
   parent epics, attach and schedule with [epic-queue](../epic-queue/SKILL.md).
   For a defect, regression, or failing check, run
   [bug-investigation](../bug-investigation/SKILL.md) before changing production
   code.

## Delegate or execute by session role

1. **Top-level session:** size intake proportionally across the three-layer
   hierarchy (`project-coordinator` -> recursive `epic-queue` ->
   `ticket-delivery`), unless explicitly instructed otherwise:
   - a single ticket or defect -> `ticket-delivery` (with `bug-investigation`
     for defects), delegating non-trivial implementation and independent review
     where subagents exist;
   - a single multi-ticket feature or nested sub-epic hierarchy ->
     [epic-queue](../epic-queue/SKILL.md);
   - multiple concurrent epics/tickets, backlog triage, or milestone
     release-readiness work (or an explicit `project-coordinator` assignment) ->
     [project-coordinator](../project-coordinator/SKILL.md).

   Delegated sessions take their role from their explicit assignment using four
   delegated roles:
   - `project-coordinator` — coordinates multiple concurrent epics/tickets,
     backlog triage, and milestone release readiness (open across repositories
     in a standalone top-level session, or strictly within an assigned project
     scope when delegated by a parent coordinator brief) under
     [project-coordinator](../project-coordinator/SKILL.md);
   - `epic-coordinator` — coordinates an epic (including a parent epic grouping
     child sub-epics, or a child sub-epic) under
     [epic-queue](../epic-queue/SKILL.md);
   - `leaf-worker` — executes one assigned leaf ticket end-to-end directly; and
   - `reviewer` — reviews a ready change review independently without editing.

   Name the explicit role and owning project, epic, or ticket in each delegation
   brief, and assign the ticket or epic in the tracker when you dispatch its
   worker. **Coordinators coordinate (no long work inline):** a coordinator
   session exists to keep coordination and communication fast and unblocked.
   When the host supports subagent delegation, delegate all long or multi-turn
   work—multi-file research, architecture/design specifications, technical
   reports, implementation, bug fixes, and independent
   reviews—including single tickets and cross-repo tasks, not only multi-ticket
   epics—to a background child `epic-coordinator` or a dedicated `leaf-worker`
   or `reviewer` session instead of executing it inline. Keep inline execution
   in a coordinator session (top-level or delegated `project-coordinator` or
   `epic-coordinator`) strictly bounded to short, 1-turn coordination work:
   - charter/scope intake, quick read-only questions and repository checks, Q&A
     relay, and on-demand session status, progress, or ETA checks under
     [status-report](../status-report/SKILL.md);
   - filing, triaging, parenting, routing, or maintaining tickets, milestones,
     and the dependency DAG;
   - foreground product/policy rulings and live-operation approvals under
     [owner-escalation](../owner-escalation/SKILL.md); and
   - explicit single-session requests from the owner, or hosts without subagent
     delegation (report the missing capability and settle an inline or sequential
     plan instead of claiming delegation occurred).

   **Proportional `epic-coordinator` rule (no 1:1 pass-through wrapper):** skip
   `epic-coordinator` when a semantic Project consists of a single flat epic or
   <= 5 standalone/leaf tickets, with no nested sub-epics; the
   `project-coordinator` runs that flat DAG and dispatches `leaf-worker` and
   `reviewer` directly. Spawn one `epic-coordinator` per epic when the Project
   spans >= 2 concurrent epics or sub-epics, or has a large multi-wave epic
   with > 5 tickets or nested sub-epics. See
   [project-coordinator](../project-coordinator/SKILL.md#proportional-epic-coordinator-rule-no-11-pass-through-wrapper).
2. **Assigned `leaf-worker` or `reviewer`:** do the task yourself. A
   `leaf-worker` executes its ticket end-to-end directly—worktree setup,
   behavioral verification, tracker updates, change review, repository gates,
   landing, and cleanup. Use in-process helper subagents (Claude Code `Agent`,
   Codex `spawn_agent`, or your host's equivalent) however they help, but do not
   launch separate CLI agents (`claude -p`, `codex exec`, `agy -p`).
   Operational limits set in a worker's or reviewer's brief apply only to the
   project, epic, ticket, or review named in that brief—never treat them as
   general project rules or contracts, carry them into edited repository
   instructions or tests, or apply them to other tickets or unrelated work. When
   the ticket requires an
   [independent review](references/independent-review.md) under a coordinator,
   hand back the ready change review (stable reference, head commit SHA, and
   check log summary) so the coordinator dispatches a separate `reviewer` before
   landing.
3. **Assigned `project-coordinator` or `epic-coordinator`:** a
   `project-coordinator` reconciles its assigned project scope (or multiple
   repositories in a standalone top-level session) and dispatches
   top-level epics (or runs a single flat epic's DAG directly), standalone `leaf-worker`s, and `reviewer`s under
   [project-coordinator](../project-coordinator/SKILL.md); an `epic-coordinator`
   runs [epic-queue](../epic-queue/SKILL.md) for its assigned parent epic or
   child sub-epic—owning direct parent/child wiring, dependency DAG derivation,
   and delegation of ready frontier children (or returning prepared child briefs
   to its parent coordinator when the host restricts nested subagent spawning),
   while escalating unsettled product/policy rulings and live-operation approvals
   upward.

## Isolate in a ticket worktree

Develop, test, and commit only in a dedicated per-ticket `git worktree` branched
from `origin/main` (under `/var/tmp` on POSIX or `%TEMP%` on Windows); keep the
primary checkout read-only during development. Name external environments,
temp/scratch paths (`TMPDIR` on POSIX, `TEMP` on Windows), and logs after the
ticket so concurrent tasks never overwrite one another's state or test verdicts.
See [worktrees and cleanup](references/worktrees-and-cleanup.md) for setup and
safe removal.

## Verify behavior and retain complete logs

1. Test observable behavior and relevant failure paths. Do not grep source or
   documentation prose for required phrases to claim runtime correctness.
2. Capture each test runner's **complete output once** in a ticket-scoped log and
   preserve its direct exit status (`set -o pipefail` when piping on POSIX, or
   check `$LASTEXITCODE` in PowerShell). Never pipe runners into truncating
   filters (`head`, `tail`) or rerun slow suites just to recover discarded
   output.
3. On an external service or CI outage, retry a bounded number of times, keep logs
   and resumable state under the ticket namespace, and park the ticket honestly
   (say on it what resumes the work and update its assignee) instead of spinning
   indefinitely or claiming unverified behavior passed.

## Land, clean up, and hand off

1. Review your own final diff, keep generated build artifacts untracked, and use
   the configured PR/MR or equivalent review gate and linked ticket closure
   convention in the review body or accepted commit message.
2. Get an [independent review](references/independent-review.md) before landing
   when the ticket changes a design, contract, data format, or algorithm, the
   production diff is large, or the ticket, owner, or a routing tool asks for one.
   The reviewer is a fresh session that neither wrote nor directed the change; a
   different model is optional. It receives the ticket and diff, not the change review
   summary, and names for each requirement a test that fails without the change
   (or, for a requirement met only by instructions an agent reads, the passage
   that states it).
3. Land approved changes without asking for extra merge confirmation. A change is
   approved when repository gates pass and any required independent review of
   its current behavior has no open blocking findings. Deployments,
   tags/releases, package-index uploads, live host/service installations, and
   state resets require separate per-operation approval under
   [owner-escalation](../owner-escalation/SKILL.md). Before starting release `V`,
   also audit open tracker issues (excluding the release's own issue) by their
   single milestone: untriaged issues with no milestone and issues in a semver
   milestone `<= V` block release `V`, while semver milestones `> V` and
   `Backlog` do not. Only the owner may defer an open issue to a future version
   milestone or `Backlog`—workers and coordinators never self-defer an issue to
   unblock a release—and milestone `V` is closed once release `V` publishes.
4. After landing, verify the commit on `origin/main` and ticket closure, confirm
   the worktree has no uncommitted changes, check patch equivalence with
   `git cherry origin/main` so squash-merged branches are handled accurately, and
   delete only that ticket's worktree, branch, environment, and scratch files.
5. End any exchange that changed code, docs, tickets, infrastructure, or live
   state with a concise handoff:
   - `### 1. What I did` — resulting behavior, stable ticket reference plus summary, review/commit, and
     verified vs. unverified claims.
   - `### 2. What is open` — unfinished work, parked outages, or `None.`

   Add `### 3. Decisions needed` and `### 4. Options and recommendation` through
   [owner-escalation](../owner-escalation/SKILL.md) only when unsettled
   product/policy rulings or missing live-operation approvals remain. In handoff
   outputs (closing handoff summaries, ticket handoff pointers, and successor
   prompts), write every URL and filesystem path as a literal, directly
   copy-pasteable string (bare `https://...`, `owner/repo#N`, or `/var/tmp/...`
   / `%TEMP%\...`)—never wrap them in `[label](target)` Markdown links or
   non-pasteable URI schemes (`file://`, `conversation://`, `sidecar://`, or
   editor-only URIs). Finish read-only exchanges directly without handoff
   headers. When the owner asks to hand off, wrap up, or pass unfinished work
   to another agent, follow [handoff](../handoff/SKILL.md), which records all
   handoff state on owning tracker tickets plus the successor prompt and forbids
   posting handoff state to provider-internal boards.
