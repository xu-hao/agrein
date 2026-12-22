# agrein

`agrein` combines **ag** + **rein**, pronounced *“a grain”*: a small set of
contributor habits for agent-assisted projects. This public MIT repository ships seven
focused Agent Skills for Codex, Claude Code, and Antigravity as a plugin. It has no
Python package and no `agrein` command. From 0.9.0 on, the coordinator runtime that
earlier releases shipped is gone; the optional [portula](https://github.com/xu-hao/portula)
companion provides coordinator continuity instead. If you used the CLI, read the
[switch guide](docs/switch-guide.md).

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
installation and discovery; see [Quickstart](docs/quickstart.md) for invocation
and lifecycle commands.

## The seven skills

| Skill | Workflow |
| --- | --- |
| [ticket-delivery](skills/ticket-delivery/SKILL.md) | Issues before changes, tracker-assignee ownership, top-level worker delegation vs. direct leaf execution in isolated per-ticket worktrees (in-process helper subagents allowed, no CLI agents), complete-log behavioral verification, independent review before landing design or large changes, milestone-based release readiness and GitHub milestone workflow, configured change review gates and linked closure, squash-safe `git cherry` cleanup, and concise handoffs |
| [epic-queue](skills/epic-queue/SKILL.md) | Configured tracker parent/child relationships, explicit dependency DAG derivation, pre-dispatch bug-burst root-cause clustering, parallel upfront read-only probes, foreground rulings, ready-frontier dispatch to leaf workers and epic sub-coordinators, and delta-only updates |
| [bug-investigation](skills/bug-investigation/SKILL.md) | Bug-burst root-cause clustering before dispatch, evidence-first reproduction, general problem-class diagnosis, `origin/main` proof for pre-existing failures, producer fixes over consumer fallbacks, and failing behavioral tests first |
| [owner-escalation](skills/owner-escalation/SKILL.md) | Product/policy vs. engineering boundary, standalone jargon-free before/after single-select rulings, explicit per-operation live approval gates, three-state milestone release readiness with owner-only deferral, and four-section decision handoffs |
| [status-report](skills/status-report/SKILL.md) | On-demand, strictly read-only session status reports with a sticky session goal (updated only on explicit owner pivots and inherited across handoffs), live-verified completion percentage with a visible denominator and capped partial credit, and a calibrated critical-path ETA separating active execution from external or owner waits |
| [handoff](skills/handoff/SKILL.md) | Hands a session's unfinished work to another agent (manually on request, or automatically on low credit through the optional portula companion): inventories in-flight work, writes full state (including sticky goal and denominator) on each owning ticket and updates its assignee, and gives a short successor prompt, in detach (default), finish, or stop mode |
| [workstream-coordinator](skills/workstream-coordinator/SKILL.md) | Defaults top-level implementation intake to coordination, from the first request through later arrivals; runs one workstream (a group of related epics that can span repositories), reconciles tracker-assignee ownership, and dispatches leaf workers or epic coordinators |

Invoke `$<skill-name>` in Codex, `/agrein:<skill-name>` in Claude Code, or
`/<skill-name>` in Antigravity.

## Recommended project instructions

After installing, add this trigger to your project's `AGENTS.md` (or the host's
native project instructions):

```text
Default top-level implementation intake, first and later requests, to
workstream-coordinator; honor explicit workflows. Use ticket-delivery before
changes, epic-queue within epics, bug-investigation for defects, owner-escalation
for rulings/live approvals, status-report for status/ETA, and handoff to wrap up.
Delegate non-trivial implementation, bug-fix, and review tickets where subagents
exist; keep read-only checks, ticket upkeep, owner escalations, and single-session
fallback inline. Briefs name role and ticket or epic. A ticket belongs to its
tracker assignee: don't start one held by someone else, assign yourself first,
and update it on handoff or parking. Leaf workers and reviewers work directly
(in-process helpers fine, no CLI agents); epic/interior coordinators dispatch.
```

The same text ships as [AGENTS.snippet.md](AGENTS.snippet.md) for copying or
scripted bootstrapping. Installation makes the workflows discoverable; this
snippet requests their use.
It does not grant deployment/release authority or make unavailable subagent tools
available. The [skill guide](docs/skills.md) describes these boundaries.

## Contribute

Create a ticket, then work in its dedicated worktree. Keep development dependencies
in an external ticket-named Python 3.11+ environment:

```sh
python3 -m venv /var/tmp/agrein-N-venv
. /var/tmp/agrein-N-venv/bin/activate
python -m pip install -r requirements-check.txt
./scripts/check
```

Replace `N` with the tracking issue number. Checks need `claude` and `agy` on `PATH`;
they validate local payloads without installing the plugin. `scripts/check` runs the
packaging and behavioral tests, native plugin validation, and a warning-free Sphinx build.
Where `agc` is available, run it through the coordinated command in
[Contributing](docs/contributing.md). Read [AGENTS.md](AGENTS.md) and
[CHANGELOG.md](CHANGELOG.md). The [MIT license](LICENSE) covers the repository.
