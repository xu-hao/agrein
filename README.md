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
| [project-coordinator](skills/project-coordinator/SKILL.md) | Coordinates multiple concurrent epics or standalone tickets, backlog triage, and milestone release readiness—either in a standalone top-level session (including across repositories when the owner brings in another repo) or strictly within an assigned project scope when delegated by a parent coordinator brief. Reconciles live tracker issues, assignees, milestones, and reviews, models multi-epic initiatives as nested epics under `epic-queue`, audits milestone release readiness, and dispatches `epic-coordinator`, `leaf-worker`, and `reviewer` roles |
| [epic-queue](skills/epic-queue/SKILL.md) | Recursive epic and nested sub-epic coordination (parent epics grouping child sub-epics and child tickets via verified native tracker parent/child links), explicit dependency DAG derivation, pre-dispatch bug-burst root-cause clustering, parallel upfront read-only probes, foreground rulings, ready-frontier dispatch to `leaf-worker`s and child `epic-coordinator`s, and delta-only updates |
| [ticket-delivery](skills/ticket-delivery/SKILL.md) | Issues before changes, tracker-assignee ownership, three-layer role delegation vs. direct `leaf-worker`/`reviewer` execution in isolated per-ticket worktrees (in-process helper subagents allowed, no CLI agents), complete-log behavioral verification, independent review before landing design or large changes, milestone-based release readiness and GitHub milestone workflow, configured change review gates and linked closure, squash-safe `git cherry` cleanup, and concise handoffs |
| [bug-investigation](skills/bug-investigation/SKILL.md) | Bug-burst root-cause clustering before dispatch, evidence-first reproduction, general problem-class diagnosis, `origin/main` proof for pre-existing failures, producer fixes over consumer fallbacks, and failing behavioral tests first |
| [owner-escalation](skills/owner-escalation/SKILL.md) | Product/policy vs. engineering boundary, standalone jargon-free before/after single-select rulings, explicit per-operation live approval gates, three-state milestone release readiness with owner-only deferral, and four-section decision handoffs |
| [status-report](skills/status-report/SKILL.md) | On-demand, strictly read-only project, multi-repo, epic, or single-ticket status reports with a sticky session goal (updated only on explicit owner pivots and inherited across handoffs), live-verified completion percentage with a visible denominator and capped partial credit, and a calibrated critical-path ETA separating active execution from external or owner waits |
| [handoff](skills/handoff/SKILL.md) | Hands a session's unfinished work to another agent (manually on request, or automatically on low credit through the optional portula companion): inventories in-flight work, writes full state (including project snapshot, sticky goal, and denominator) on each owning ticket and updates its assignee, and gives a short successor prompt, in detach (default), finish, or stop mode |

Invoke `$<skill-name>` in Codex, `/agrein:<skill-name>` in Claude Code, or
`/<skill-name>` in Antigravity.

## Recommended project instructions

After installing, add this trigger to your project's `AGENTS.md` (or the host's
native project instructions):

```text
Size intake proportionally: ticket-delivery for a single ticket (with
bug-investigation for defects), epic-queue for one epic or nested sub-epics,
project-coordinator for multiple epics, triage, or releases; honor explicit
workflows. Use owner-escalation for rulings/live approvals, status-report for
status/ETA, and handoff to wrap up. Coordinators coordinate: inline only short,
1-turn work (intake, quick read-only checks, tracker upkeep, routing, relay,
status, escalations, disclosed single-session fallback); delegate long or
multi-turn work (research, design specs, technical reports, implementation, bug
fixes, reviews) where subagents exist. Briefs name role and scope. Respect
assignees. Leaf workers and reviewers work directly (no CLI agents).
```

The same text ships as [AGENTS.snippet.md](AGENTS.snippet.md) for copying or
scripted bootstrapping. Installation makes the workflows discoverable; this
snippet requests their use.
It does not grant deployment/release authority or make unavailable subagent tools
available. The [skill guide](docs/skills.md) describes these boundaries.

## Contribute

Create a ticket, then work in its dedicated worktree (under `/var/tmp` on POSIX
or `%TEMP%` on Windows). Keep development dependencies in an external
ticket-named Python 3.11+ environment:

```sh
python3 -m venv /var/tmp/agrein-N-venv
. /var/tmp/agrein-N-venv/bin/activate
python -m pip install -r requirements-check.txt
./scripts/check
```

On Windows (PowerShell), create `$env:TEMP\agrein-N-venv`, activate with
`$env:TEMP\agrein-N-venv\Scripts\Activate.ps1`, and run the three checks
(`python -m pytest -q`, `python scripts/check-plugins.py`, and
`python -m sphinx -W --keep-going -b html docs docs/_build/html`) or
`bash scripts/check` if `bash` is available.

Replace `N` with the tracking issue number. Checks need `claude` and `agy` on `PATH`;
they validate local payloads without installing the plugin. `scripts/check` runs the
packaging and behavioral tests, native plugin validation, and a warning-free Sphinx build.
Where `agc` is available, run it through the coordinated command in
[Contributing](docs/contributing.md). Read [AGENTS.md](AGENTS.md) and
[CHANGELOG.md](CHANGELOG.md). The [MIT license](LICENSE) covers the repository.
