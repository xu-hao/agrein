# Skills and native packaging

All seven workflows use Agent Skills Markdown with YAML `name` and `description`
frontmatter, keeping each skill scoped to one activation trigger while pushing
operational detail into progressive references. The shared workflows use the
project’s configured tracker and review conventions; GitHub is a supported
adapter, not a prerequisite:

- [ticket-delivery](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/SKILL.md)
  tracks tickets before editing and claims each through its tracker assignee (a
  worker does not start a ticket someone else holds, and handoff or parking
  updates the assignee), requires top-level sessions on subagent-capable
  hosts to delegate non-trivial implementation, bug-fix, and review tickets
  (including single tickets and cross-repo work) to dedicated workers while
  assigned leaf workers execute directly in an isolated `git worktree` and, like
  reviewers, do their task themselves (in-process helper subagents are fine;
  separate CLI agents are not), captures complete test logs without truncating
  pipes, gets an independent review before landing design, contract, or large
  changes, gates releases on three-state milestone readiness and owner-only
  deferral, lands through the configured review gate and closure convention,
  cleans up safely with `git cherry`, and closes with a concise handoff.
- [Worktrees and cleanup](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/references/worktrees-and-cleanup.md)
  covers ticket-scoped isolation paths, full-log capture, and squash-safe cleanup.
- [Independent review before landing](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/references/independent-review.md)
  defines when a review is required, who may give it, the reviewer's brief, the
  requirement-to-failing-test check, the change review comment that records the verdict, and
  when a change counts as approved for landing.
- [epic-queue](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/SKILL.md)
  wires and verifies the configured tracker’s parent/child relationships, derives an explicit
  dependency DAG upfront to batch owner questions, clusters bug bursts by root
  cause before dispatch, runs read-only feasibility probes and contract
  derivations in parallel against `main` while serializing owner rulings, and
  dispatches every ready DAG frontier node to dedicated leaf workers or
  epic/interior sub-coordinators, assigning each ticket in the tracker as it goes,
  with delta-only handbacks.
- [Native GitHub sub-issues adapter](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/references/github-sub-issues.md)
  preserves numeric `.id` attachment and exact native relationship verification.
- [Coordination details](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/references/coordination.md)
  covers forge-neutral DAG frontier buckets, ancestry checks, and worker briefs.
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
  answers on-demand requests for a session status report, percentage completion,
  or remaining time/ETA without modifying files, dispatching workers, starting
  waiters, or starting a handoff. It anchors a sticky session goal (updated only
  on explicit owner pivots and inherited across handoffs), computes a grounded
  completion percentage from an explicit denominator verified against live
  tracker, change review, `origin/main`, and job state (capping partial credit
  on unlanded work and surfacing drift or stalls), and gives a calibrated
  critical-path ETA separating active execution from external or owner waits.
- [Worked status reports](https://github.com/xu-hao/agrein/blob/main/skills/status-report/references/worked-status-report.md)
  provides worked examples for an active multi-ticket report with critical-path
  ETA and owner wait, an explicit owner pivot with denominator shift and
  unbounded investigation, and a handed-off continuation.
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
- [workstream-coordinator](https://github.com/xu-hao/agrein/blob/main/skills/workstream-coordinator/SKILL.md)
  is the default for top-level implementation intake when a project adopts the
  agrein instructions, including the first ordinary request and later arrivals
  while work runs. No role or skill name is needed. It reconciles ownership through ticket
  assignees, prioritizes work, and dispatches standalone leaf workers through ticket-delivery
  or epic/interior coordinators through epic-queue, honoring explicit workflows.
- [GitHub Projects coordination](https://github.com/xu-hao/agrein/blob/main/skills/workstream-coordinator/references/github-projects.md)
  covers Project intake, issue linkage, configured field reuse, partial-failure
  recovery, and a worked example of intake during active work.

## One payload, three wrappers

| Host | Metadata | Shared content |
| --- | --- | --- |
| Codex | `plugin.json` and `.agents/plugins/marketplace.json` | `skills/*/SKILL.md` |
| Claude Code | `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` | `skills/*/SKILL.md` |
| Antigravity | `.antigravity-plugin/plugin.json` | `skills/*/SKILL.md` |

The marketplace source `./` resolves to the repository root. Default skill discovery
loads the exact same seven folders for every host; no per-host skill path override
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

Every delegation brief names the explicit role and owning ticket or epic; that
assignment determines the worker's workflow rather than the top-level default.
Operational limits set in a worker's or reviewer's brief apply only to the
ticket, epic, or review named in that brief—never treat them as general project
rules or contracts, carry them into edited repository instructions or tests, or
apply them to other tickets or unrelated work.
Each coordinator dispatches the relevant next level, including child epic
coordinators when nested spawning is supported. If nested spawning is unavailable,
return complete child briefs to the parent for dispatch.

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
