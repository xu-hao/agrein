# agrein

`agrein` combines **ag** + **rein**, pronounced *“a grain”*: a small set of
contributor habits for agent-assisted projects. This public MIT repository ships
six focused Agent Skills for Codex, Claude Code, and Antigravity. It has no
Python runtime, PyPI package, hooks, MCP server, or automatic host configuration.

## Install

Use a current native client with plugin support. Choose your host:

```sh
# Codex
codex plugin marketplace add xu-hao/agrein
codex plugin add agrein@agrein
```

```sh
# Claude Code
claude plugin marketplace add xu-hao/agrein
claude plugin install agrein@agrein
```

```sh
# Antigravity
agy plugin install https://github.com/xu-hao/agrein
```

Reopen the agent if the new skills are not visible. Native clients manage plugin
installation and discovery; the plugin does not enforce workflow at a tool boundary.
See [Quickstart](docs/quickstart.md) for invocation and lifecycle commands.

## The six skills

| Skill | Workflow |
| --- | --- |
| [ticket-delivery](skills/ticket-delivery/SKILL.md) | Issues before changes, top-level worker delegation vs. direct leaf execution in isolated per-ticket worktrees, complete-log behavioral verification, independent review before landing design or large changes, configured change review gates and linked closure, squash-safe `git cherry` cleanup, and concise handoffs |
| [epic-queue](skills/epic-queue/SKILL.md) | Configured tracker parent/child relationships, explicit dependency DAG derivation, pre-dispatch bug-burst root-cause clustering, parallel upfront read-only probes, foreground rulings, ready-frontier dispatch to leaf workers and epic sub-coordinators, and delta-only updates |
| [bug-investigation](skills/bug-investigation/SKILL.md) | Bug-burst root-cause clustering before dispatch, evidence-first reproduction, general problem-class diagnosis, `origin/main` proof for pre-existing failures, producer fixes over consumer fallbacks, and failing behavioral tests first |
| [owner-escalation](skills/owner-escalation/SKILL.md) | Product/policy vs. engineering boundary, standalone jargon-free before/after single-select rulings, explicit per-operation live approval gates, and four-section decision handoffs |
| [handoff](skills/handoff/SKILL.md) | Hands a session's unfinished work to another agent: an inventory of in-flight work, an owner-chosen finish-or-stop mode, the full state on each owning ticket, a short successor prompt, and results reported as tracked work finishes |
| [workstream-coordinator](skills/workstream-coordinator/SKILL.md) | Reconciles active work, triages incoming requests, and prioritizes independent workstreams across capacity and dependencies; dispatches epic-internal work through epic-queue |

Invoke `$<skill-name>` in Codex, `/agrein:<skill-name>` in Claude Code, or
`/<skill-name>` in Antigravity.

## Recommended project instructions

After installing, add this trigger to your project's `AGENTS.md` (or the host's
native project instructions):

```text
Use workstream-coordinator for cross-workstream intake and prioritization; use
ticket-delivery before changes, epic-queue within an epic, bug-investigation for
defects, owner-escalation for unsettled rulings and live approvals, and handoff
when asked to wrap up. Where subagents exist, top-level sessions delegate
non-trivial implementation, bug-fix, and review tickets (single, cross-repo, or
epic) to dedicated workers; keep read-only questions, ticket upkeep, owner
escalations, and explicit single-session/no-subagent fallback inline. Leaf
workers execute directly; epic/interior subagents coordinate via epic-queue.
```

The same text ships as [AGENTS.snippet.md](AGENTS.snippet.md) for copying or
scripted bootstrapping. Installation makes the workflows discoverable; this
snippet requests their use.
It does not grant deployment/release authority or make unavailable subagent tools
available. The [skill guide](docs/skills.md) describes these boundaries.

## Contribute

Create a ticket, then work in its dedicated worktree. Keep development dependencies
in an external ticket-named Python 3.12 environment:

```sh
python3.12 -m venv /var/tmp/agrein-N-venv
. /var/tmp/agrein-N-venv/bin/activate
python -m pip install 'pytest>=8' -r docs/requirements.txt
./scripts/check
```

Replace `N` with the tracking issue number. Checks need `claude` and `agy` on `PATH`;
they validate local payloads without installing the plugin. `scripts/check` runs
behavioral packaging tests, native validation, and a warning-free Sphinx build.
Where `agc` is available, run it through the coordinated command in
[Contributing](docs/contributing.md). Read [AGENTS.md](AGENTS.md) and
[CHANGELOG.md](CHANGELOG.md). The [MIT license](LICENSE) covers the repository.
