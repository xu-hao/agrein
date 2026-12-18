# agrein

`agrein` combines **ag** + **rein**, pronounced *“a grain”*: a small set of
contributor habits for agent-assisted projects. This public MIT repository ships six
focused Agent Skills for Codex, Claude Code, and Antigravity alongside a stdlib-only
Python 3.11+ `agrein` CLI (`src/agrein/`, zero third-party runtime dependencies) that
records session roles in worktree-shared state (`topology.sqlite3`), runs the opt-in
single-baton coordinator, and reports a starting session's role through lifecycle hooks
(`hooks.json`, `hooks/hooks.json`).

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

To use the optional stdlib-only `agrein` CLI and native lifecycle hook handlers
for session roles in worktree-shared state and opt-in single-baton `agrein coord` /
`agrein attach` / `agrein handoff` cross-host coordinator continuity (inside an
isolated `tmux` session with a status bar; requires `tmux`), install the Python
package from source (`python -m pip install .`) and see
[CLI and lifecycle hooks](docs/cli.md). The CLI does not admit, track, or restrict
delegation: ticket ownership comes from the tracker's assignee, and no router is
required.

## The six skills

| Skill | Workflow |
| --- | --- |
| [ticket-delivery](skills/ticket-delivery/SKILL.md) | Issues before changes, tracker-assignee ownership, top-level worker delegation vs. direct leaf execution in isolated per-ticket worktrees (in-process helper subagents allowed, no CLI agents), complete-log behavioral verification, independent review before landing design or large changes, configured change review gates and linked closure, squash-safe `git cherry` cleanup, and concise handoffs |
| [epic-queue](skills/epic-queue/SKILL.md) | Configured tracker parent/child relationships, explicit dependency DAG derivation, pre-dispatch bug-burst root-cause clustering, parallel upfront read-only probes, foreground rulings, ready-frontier dispatch to leaf workers and epic sub-coordinators, and delta-only updates |
| [bug-investigation](skills/bug-investigation/SKILL.md) | Bug-burst root-cause clustering before dispatch, evidence-first reproduction, general problem-class diagnosis, `origin/main` proof for pre-existing failures, producer fixes over consumer fallbacks, and failing behavioral tests first |
| [owner-escalation](skills/owner-escalation/SKILL.md) | Product/policy vs. engineering boundary, standalone jargon-free before/after single-select rulings, explicit per-operation live approval gates, and four-section decision handoffs |
| [handoff](skills/handoff/SKILL.md) | Hands a session's unfinished work to another agent (manually on request, or automatically on low credit inside opt-in `agrein coord` sessions): inventories in-flight work, writes full state on each owning ticket and updates its assignee, and gives a short successor prompt, in detach (default), finish, or stop mode |
| [workstream-coordinator](skills/workstream-coordinator/SKILL.md) | Defaults top-level implementation intake to coordination, from the first request through later arrivals; reconciles tracker-assignee ownership and dispatches leaf workers or epic coordinators |

Invoke `$<skill-name>` in Codex, `/agrein:<skill-name>` in Claude Code, or
`/<skill-name>` in Antigravity.

## Recommended project instructions

After installing, add this trigger to your project's `AGENTS.md` (or the host's
native project instructions):

```text
Default top-level implementation intake, first and later requests, to
workstream-coordinator; honor explicit workflows. Use ticket-delivery before
changes, epic-queue within epics, bug-investigation for defects, owner-escalation
for rulings/live approvals, and handoff to wrap up. Delegate non-trivial
implementation, bug-fix, and review tickets where subagents exist; keep read-only
questions, ticket upkeep, owner escalations, and single-session fallback inline.
Briefs name role and ticket or epic. A ticket belongs to its tracker assignee:
don't start one that is someone else's, assign yourself first, and update it on
handoff or parking. Leaf workers and reviewers do the task themselves (in-process
helper subagents fine, no CLI agents); epic/interior coordinators dispatch.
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
python -m pip install -e '.[test,docs]'
./scripts/check
```

Replace `N` with the tracking issue number. Checks need `claude` and `agy` on `PATH`;
they validate local payloads without installing the plugin. `scripts/check` runs
behavioral and packaging tests, wheel/sdist build and clean-venv verification,
native plugin validation, and a warning-free Sphinx build.
Where `agc` is available, run it through the coordinated command in
[Contributing](docs/contributing.md). Read [AGENTS.md](AGENTS.md) and
[CHANGELOG.md](CHANGELOG.md). The [MIT license](LICENSE) covers the repository.
