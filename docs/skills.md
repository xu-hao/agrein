# Skills and native packaging

All six workflows use Agent Skills Markdown with YAML `name` and `description`
frontmatter, keeping each skill scoped to one activation trigger while pushing
operational detail into progressive references:

- [ticket-delivery](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/SKILL.md)
  tracks tickets before editing, requires top-level sessions on subagent-capable
  hosts to delegate non-trivial implementation, bug-fix, and review tickets
  (including single tickets and cross-repo work) to dedicated workers while
  assigned leaf workers execute directly in an isolated `git worktree`, captures
  complete test logs without truncating pipes, gets an independent review before
  landing design, contract, or large changes, lands with `Closes #N`, cleans up
  safely with `git cherry`, and closes with a concise handoff.
- [Worktrees and cleanup](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/references/worktrees-and-cleanup.md)
  covers ticket-scoped isolation paths, full-log capture, and squash-safe cleanup.
- [Independent review before landing](https://github.com/xu-hao/agrein/blob/main/skills/ticket-delivery/references/independent-review.md)
  defines when a review is required, who may give it, the reviewer's brief, the
  requirement-to-failing-test check, the PR comment that records the verdict, and
  when a PR counts as approved for landing.
- [epic-queue](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/SKILL.md)
  wires native GitHub parent/sub-issue relationships, derives an explicit
  dependency DAG upfront to batch owner questions, clusters bug bursts by root
  cause before dispatch, runs read-only feasibility probes and contract
  derivations in parallel against `main` while serializing owner rulings, and
  dispatches every ready DAG frontier node to dedicated leaf workers or
  epic/interior sub-coordinators with delta-only handbacks.
- [Native GitHub sub-issues and worker briefs](https://github.com/xu-hao/agrein/blob/main/skills/epic-queue/references/github-sub-issues.md)
  shows numeric `.id` attachment, dependency DAG frontier buckets, `main`-advance
  ancestry checks, and worker brief fields.
- [bug-investigation](https://github.com/xu-hao/agrein/blob/main/skills/bug-investigation/SKILL.md)
  clusters simultaneous bug tickets by failure signature and code path before
  dispatching fixes, measures and reproduces defects before editing, steps back
  to the general problem class, proves pre-existing failure claims against
  `origin/main`, fixes invalid internal producers rather than consumer
  fallbacks, and locks in a failing behavioral test first.
- [owner-escalation](https://github.com/xu-hao/agrein/blob/main/skills/owner-escalation/SKILL.md)
  reserves owner prompts for unsettled product/policy rules, presents standalone
  jargon-free choices with exact before/after states and option costs, enforces
  per-operation live approval gates, and structures four-section decision handoffs.
- [Worked rulings, approval gates, and handoffs](https://github.com/xu-hao/agrein/blob/main/skills/owner-escalation/references/worked-rulings-and-gates.md)
  provides a complete worked question, the live-operation approval table, and
  handoff examples.
- [handoff](https://github.com/xu-hao/agrein/blob/main/skills/handoff/SKILL.md)
  hands a session's unfinished work to another agent when the owner asks to hand
  off or wrap up: it inventories in-flight work, lets it finish under tracking or
  stops it as the owner chooses (recording how to resume each stopped item),
  writes the full state on each owning ticket, gives a short successor prompt,
  and reports results as tracked work finishes. A plain status question does not
  start a handoff.
- [Worked handoff](https://github.com/xu-hao/agrein/blob/main/skills/handoff/references/worked-handoff.md)
  shows an inventory, a ticket comment, a successor prompt, a later result
  update, and a stop-mode record.
- [workstream-coordinator](https://github.com/xu-hao/agrein/blob/main/skills/workstream-coordinator/SKILL.md)
  reconciles active work, triages new requests, and prioritizes independent
  workstreams without duplicating ownership; dispatches standalone work through
  ticket-delivery and epic-internal work through epic-queue.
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
loads the exact same six folders for every host; no per-host skill path override
is needed. `CLAUDE.md` is a contributor-instruction symlink to `AGENTS.md`, not another
skill or plugin payload. Manifests share the plugin name and release version.

The formats and native install paths follow the official
[Codex plugin guide](https://developers.openai.com/plugins/build/plugins),
[Claude Code manifest reference](https://code.claude.com/docs/en/plugins-reference),
and [Antigravity plugin guide](https://antigravity.google/docs/build-plugins).

## Capability and authorization boundaries

Native clients own discovery and activation. Installation alone does not guarantee
that an agent invokes a skill; use the project trigger in [Quickstart](quickstart.md).
These instructions do not enforce actions at the host's tool boundary, create a
scheduler, add a GitHub integration, or grant new permissions.

Native epic relationships need GitHub access. Dedicated workers need a host with
subagent support. When the host supports subagent delegation, a top-level
session delegates non-trivial implementation, bug-fix, and independent-review
tickets—including single tickets and cross-repo tasks, not only multi-ticket
epics—to dedicated workers instead of executing them inline. Inline top-level
execution stays bounded to read-only questions, ticket filing and maintenance,
foreground owner escalations and live-operation approvals, and explicit
single-session requests or no-subagent fallback. If subagent delegation or
native parenting is unavailable, report the gap and settle an inline or
sequential plan; never claim delegation or native parenting happened without it.

Delegated execution splits cleanly by node type: an assigned **leaf-ticket
worker** executes its ticket end-to-end directly without recursively delegating
it (handing back its ready PR when an independent review is required), whereas a
subagent assigned an **epic or interior multi-ticket node** acts as a
**sub-coordinator** under `epic-queue`—owning its sub-issue wiring, dependency
DAG derivation, and delegation of ready frontier child subtickets to dedicated
workers, while escalating unsettled product/policy rulings and live-operation
approvals up to its parent coordinator/owner. Ready DAG frontier nodes and
upfront read-only probes can run concurrently; unsettled owner rulings run
sequentially in the foreground.

Explicit owner instructions and canonical project contracts govern execution.
Read-only work, ticket maintenance, and workstation setup need no change ticket.
Changed-state exchanges end with a handoff; read-only answers finish directly.
