# Skills and native packaging

All eight workflows use Agent Skills Markdown with YAML `name` and `description`
frontmatter, keeping each skill scoped to one activation trigger while pushing
operational detail into progressive references. The shared workflows use the
project’s configured tracker and review conventions; GitHub is a supported
adapter, not a prerequisite:

- [portfolio-coordinator](https://github.com/xu-hao/agrein/blob/main/skills/portfolio-coordinator/SKILL.md)
  is the single thin front-door agent across all of an owner's projects when a
  project adopts the agrein instructions, handling the first ordinary request
  and later arrivals for any project without turning away work belonging to a
  different project. It delegates each active project to at most one
  `project-coordinator` (using nested subagents, peer coordinator sessions, or
  top-level dispatch relay when nesting is restricted), maintains a resumable
  portfolio registry, coordinates cross-project dependencies, batches foreground
  owner escalations, rolls up on-demand cross-project status reports, and
  supports handoff.
- [Portfolio coordination reference](https://github.com/xu-hao/agrein/blob/main/skills/portfolio-coordinator/references/portfolio-coordination.md)
  provides a resumable portfolio snapshot template, a worked multi-project
  intake and cross-project dependency routing example, and the host-nesting
  capability fallback matrix.
- [project-coordinator](https://github.com/xu-hao/agrein/blob/main/skills/project-coordinator/SKILL.md)
  coordinates a single project—a coherent product, repository, or multi-repo
  suite sharing a tracker or GitHub Project, release cadence, and contributor
  rules—either delegated under `portfolio-coordinator` or directly in a
  single-project session. It reconciles live tracker issues, assignees,
  milestones, and open change reviews, returns out-of-project requests without
  starting them, organizes multi-epic initiatives as nested epics under
  `epic-queue`, audits milestone release readiness, and dispatches
  `epic-coordinator`, `leaf-worker`, and `reviewer` roles.
- [GitHub Projects coordination](https://github.com/xu-hao/agrein/blob/main/skills/project-coordinator/references/github-projects.md)
  covers project-scoped GitHub Project intake, issue and nested sub-epic
  linkage, configured field reuse, routing out-of-project items back to
  `portfolio-coordinator` or the owner, partial-failure recovery, and a worked
  example of intake during active project work.
- [ticket-delivery](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/SKILL.md)
  tracks tickets before editing and claims each through its tracker assignee (a
  worker does not start a ticket someone else holds, and handoff or parking
  updates the assignee), requires top-level coordinator sessions on
  subagent-capable hosts to delegate non-trivial implementation, bug-fix, and
  review work across the four-level hierarchy (`project-coordinator`,
  `epic-coordinator`, `leaf-worker`, `reviewer`) while assigned `leaf-worker`s
  execute directly in an isolated `git worktree` and, like `reviewer`s, do their
  task themselves (in-process helper subagents are fine; separate CLI agents are
  not), captures complete test logs without truncating pipes, gets an
  independent review before landing design, contract, or large changes, gates
  releases on three-state milestone readiness and owner-only deferral, lands
  through the configured review gate and closure convention, cleans up safely
  with `git cherry`, and closes with a concise handoff.
- [Worktrees and cleanup](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/references/worktrees-and-cleanup.md)
  covers ticket-scoped isolation paths, full-log capture, and squash-safe cleanup.
- [Independent review before landing](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/references/independent-review.md)
  defines when a review is required, who may give it, the reviewer's brief, the
  requirement-to-failing-test check, the change review comment that records the verdict, and
  when a change counts as approved for landing.
- [epic-queue](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/SKILL.md)
  runs recursively across epics and nested sub-epics (a parent epic grouping
  related child sub-epics and child tickets via verified native tracker
  parent/child links), derives an explicit dependency DAG upfront to batch owner
  questions, clusters bug bursts by root cause before dispatch, runs read-only
  feasibility probes and contract derivations in parallel against `main` while
  serializing owner rulings, and dispatches every ready DAG frontier node to
  dedicated `leaf-worker`s or child `epic-coordinator`s, assigning each ticket
  or epic in the tracker as it goes, with delta-only handbacks.
- [Native GitHub sub-issues adapter](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/references/github-sub-issues.md)
  preserves numeric `.id` attachment and exact native relationship verification.
- [Coordination details](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/references/coordination.md)
  covers forge-neutral DAG frontier buckets (including child sub-epics),
  ancestry checks, and role-scoped worker briefs.
- [GitHub workflow adapter](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/references/github-workflow.md)
  covers GitHub issue, assignee, milestone, and PR commands, numeric semver
  release-readiness audits, milestone closure, `Closes #N`, and closure
  verification.
- [bug-investigation](https://github.com/xu-hao/agrein/blob/main/skills/bug-investigation/SKILL.md)
  clusters simultaneous bug tickets by failure signature and code path before
  dispatching fixes, measures and reproduces defects before editing, steps back
  to the general problem class, proves pre-existing failure claims against
  `origin/main`, fixes invalid internal producers rather than consumer
  fallbacks, and locks in a failing behavioral test first.
- [owner-escalation](https://github.com/xu-hao/agrein/blob/main/skills/owner-escalation/SKILL.md)
  reserves owner prompts for unsettled product/policy rules, presents standalone
  jargon-free choices with exact before/after states and option costs, enforces
  per-operation live approval gates and three-state milestone release readiness
  (with owner-only deferral and post-release milestone closure), and structures
  four-section decision handoffs.
- [Worked rulings, approval gates, and handoffs](https://github.com/xu-hao/agrein/blob/main/skills/owner-escalation/references/worked-rulings-and-gates.md)
  provides a complete worked question, the live-operation approval table, a
  worked release-readiness milestone audit, and handoff examples.
- [status-report](https://github.com/xu-hao/agrein/blob/main/skills/status-report/SKILL.md)
  answers on-demand requests for a portfolio, project, epic, or single-ticket
  status report, percentage completion, or remaining time/ETA without modifying
  files, dispatching workers, starting waiters, or starting a handoff. It
  anchors a sticky session goal (updated only on explicit owner pivots and
  inherited across handoffs), computes a grounded completion percentage from an
  explicit denominator verified against live tracker, change review,
  `origin/main`, and job state (capping partial credit on unlanded work and
  surfacing drift or stalls), and gives a calibrated critical-path ETA
  separating active execution from external or owner waits.
- [Worked status reports](https://github.com/xu-hao/agrein/blob/main/skills/status-report/references/worked-status-report.md)
  provides worked examples for an active multi-ticket report with critical-path
  ETA and owner wait, an explicit owner pivot with denominator shift and
  unbounded investigation, a handed-off continuation, and a portfolio-level
  cross-project rollup.
- [handoff](https://github.com/xu-hao/agrein/blob/main/skills/handoff/SKILL.md)
  hands a session's unfinished work to another agent when the owner asks to hand
  off or wrap up; with the optional portula companion it also covers automatic
  low-credit coordinator handoff: it inventories in-flight
  work, writes the full state (including the sticky session goal, any owner
  pivots, and the completion denominator) on each owning ticket and updates its
  assignee, and gives a short successor prompt. It has three modes: **detach**,
  the default when the owner names none, leaves external work running,
  stops tracking it, and ends the handoff at once; **finish** keeps tracking that
  work and reports each result until the session ends; **stop** cancels this
  session's own work and records how to resume it. It asks first only when the
  wording is unclear about cancelling work or when stopping or cutting off work
  midway is unsafe, and never auto-hands off across open owner rulings or live
  approvals. A plain status, progress, or ETA question does not start a handoff
  and routes to `status-report`.
- [Worked handoff](https://github.com/xu-hao/agrein/blob/main/skills/handoff/references/worked-handoff.md)
  shows a default detach handoff (inventory, ticket comments, successor prompt,
  and closing message), a finish-mode result update, and a stop-mode record.
- Automatic low-credit coordinator handoff is not part of this plugin. The optional
  [portula](https://github.com/xu-hao/portula) companion provides it (`portula coord`,
  `portula handoff`); the handoff skill's automatic section points there and keeps the
  manual procedure.

## One payload, three wrappers

| Host | Metadata | Shared content |
| --- | --- | --- |
| Codex | `plugin.json` and `.agents/plugins/marketplace.json` | `skills/*/SKILL.md` |
| Claude Code | `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` | `skills/*/SKILL.md` |
| Antigravity | `.antigravity-plugin/plugin.json` | `skills/*/SKILL.md` |

The marketplace source `./` resolves to the repository root. Default skill discovery
loads the exact same eight folders for every host; no per-host skill path override
is needed. The plugin ships no lifecycle hooks and no runtime, and the skills do not
depend on any companion tool.
`CLAUDE.md` is a contributor-instruction symlink to `AGENTS.md`, not another
skill or plugin payload. Manifests share the plugin name and release version.

The formats and native install paths follow the official
[Codex plugin guide](https://developers.openai.com/plugins/build/plugins),
[Claude Code manifest reference](https://code.claude.com/docs/en/plugins-reference),
and [Antigravity plugin guide](https://antigravity.google/docs/build-plugins).

## Capability and authorization boundaries

Native clients own discovery and activation. Installation alone does not guarantee
that an agent invokes a skill; use the project trigger in [Quickstart](quickstart.md).
The skills are written guidance that works with nothing else installed: no
companion tool, lifecycle hook, or router is required. The instructions do not
create a scheduler, add a forge integration, or grant new permissions. A router
such as `agroute` is an optional companion for choosing which agent runs a
dispatch; the workflows do not need one.

Tracker and review operations need access to the configured service. Native epic
relationships depend on its capabilities and project requirements. Dedicated workers need a host with
subagent support. When the host supports subagent delegation, a top-level
session delegates non-trivial implementation, bug-fix, and independent-review
tickets—including single tickets and cross-repo tasks, not only multi-ticket
epics—to dedicated workers instead of executing them inline. Inline top-level
execution stays bounded to read-only questions, on-demand status, progress, or
ETA checks (`status-report`), ticket filing and maintenance,
foreground owner escalations and live-operation approvals, and explicit
single-session requests or no-subagent fallback. If subagent delegation or
native parenting is unavailable, report the gap. Use a project-approved
alternative hierarchy only when permitted; mandatory native parenting blocks
dispatch until satisfied or explicitly excepted. Settle an inline or sequential
plan for missing delegation; never claim either capability was used without it.

Ticket ownership comes from the tracker's assignee. Before starting a ticket, a
worker checks its assignee: if someone else is assigned, it does not start;
otherwise it assigns itself. A coordinator assigns the ticket when it dispatches
a worker, and handoff or parking updates the assignee. Agents usually share one
tracker login, so the assignee shows the ticket is taken while the latest handoff
or status comment names the session that owns it. Where the tracker has no
assignee, the project's own ownership convention applies.

Every delegation brief names the explicit role (`project-coordinator`,
`epic-coordinator`, `leaf-worker`, or `reviewer`) and owning project, epic, or
ticket; that assignment determines the worker's workflow rather than the
top-level default. Operational limits set in a worker's or reviewer's brief
apply only to the project, epic, ticket, or review named in that brief—never
treat them as general project rules or contracts, carry them into edited
repository instructions or tests, or apply them to other tickets or unrelated
work. Across the four-level hierarchy (`portfolio-coordinator` ->
`project-coordinator` -> recursive `epic-queue` -> `ticket-delivery`),
`portfolio-coordinator` delegates at most one active `project-coordinator` per
project (or routes through peer coordinator sessions) and each coordinator
dispatches its immediate next level when nested spawning is supported. When
nested subagent spawning is restricted to one level, child coordinators return
complete prepared briefs to the top-level coordinator to relay dispatch (or
run single-project coordination directly when only one project is active),
stating the capability boundary plainly.

Delegated execution splits cleanly by node type: an assigned **leaf-ticket
worker** or **reviewer** does its task itself. It may use in-process helper
subagents (Claude Code `Agent`, Codex `spawn_agent`) however it likes but launches
no separate CLI agents (`claude -p`, `codex exec`, `agy -p`), and a leaf worker
hands back its ready change review when an independent review is required. A
subagent assigned an **epic or interior multi-ticket node** acts as a
**sub-coordinator** under `epic-queue`—owning its parent/child wiring, dependency
DAG derivation, and delegation of ready frontier child subtickets to dedicated
workers, while escalating unsettled product/policy rulings and live-operation
approvals up to its parent coordinator/owner. Ready DAG frontier nodes and
upfront read-only probes can run concurrently; unsettled owner rulings run
sequentially in the foreground.

Explicit owner instructions and canonical project contracts govern execution.
Read-only work, ticket maintenance, and workstation setup need no change ticket.
Changed-state exchanges end with a handoff; read-only answers finish directly.
