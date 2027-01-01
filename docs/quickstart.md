# Quickstart

Use a current Codex, Claude Code, or Antigravity native client with plugin support.
No Python install is needed to consume the skills. Install only into a host the
owner has authorized you to configure.

## Install in your host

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

For a source checkout, replace `xu-hao/agrein` with the checkout path in marketplace
registration; Antigravity accepts that directory directly. Choose the intended
user/project scope with the host's supported options. Reopen the agent if needed.

## Request a workflow

After adopting the project trigger below, make ordinary implementation requests
such as “Add a packaging check.” Work for a live project goes through its
project coordinator, including standalone tickets. An active portfolio routes
each project to its own project coordinator. Without a portfolio or live
project owner, use `ticket-delivery` (with `bug-investigation` for defects) for a
ticket, `epic-queue` for one epic, and `project-coordinator` for wider
coordination, triage, or release readiness. See the
[work-tree guide](coordinator-work-tree.md) for how epic coordination is
assigned. Explicit workflows still take precedence. The skills can also be
invoked with these native commands.

| Host | Project coordinator | Epic queue | Ticket delivery | Bug investigation | Owner escalation | Status report | Handoff |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Codex | `$project-coordinator` | `$epic-queue` | `$ticket-delivery` | `$bug-investigation` | `$owner-escalation` | `$status-report` | `$handoff` |
| Claude Code | `/agrein:project-coordinator` | `/agrein:epic-queue` | `/agrein:ticket-delivery` | `/agrein:bug-investigation` | `/agrein:owner-escalation` | `/agrein:status-report` | `/agrein:handoff` |
| Antigravity | `/project-coordinator` | `/epic-queue` | `/ticket-delivery` | `/bug-investigation` | `/owner-escalation` | `/status-report` | `/handoff` |

Requesting a workflow does not grant permission for a release or deployment.

Add this trigger, shipped as the repository's root `AGENTS.snippet.md`, to the
consuming project's `AGENTS.md`, or its native equivalent:

```{literalinclude} ../AGENTS.snippet.md
:language: text
```

## Coordinator continuity (optional companion)

This plugin does not run coordinator sessions. Cross-host coordinator continuity, where one
coordinator baton moves between Codex, Claude Code, and Antigravity when credit runs low, is
provided by the optional [portula](https://github.com/xu-hao/portula) companion (`portula coord`,
`portula handoff`). Nothing migrates from agrein's state. The manual handoff workflow in
[skills](skills.md) works without it.

## Inspect and remove

```sh
codex plugin list
claude plugin list
agy plugin list
```

Native clients own updates, caches, and enable/disable state. Codex exposes
`codex plugin marketplace upgrade`; Claude Code uses
`claude plugin update agrein@agrein`. Consult `agy plugin help` for Antigravity's
current lifecycle commands. Removal commands are:

```sh
codex plugin remove agrein@agrein
claude plugin uninstall agrein@agrein
agy plugin uninstall agrein
```

Use one installation route per host to avoid duplicate skill names. The plugin ships no
lifecycle hooks and never copies files into other projects on its own.
