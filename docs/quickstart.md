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

After adopting the project trigger below, make ordinary implementation requests,
such as “Add a packaging check.” The top-level session uses
`workstream-coordinator` by default for that first request and for later requests
while work runs; you do not need to name a role or skill. Explicit workflow
instructions still take precedence, and these native commands remain available:

| Host | Workstream coordinator | Ticket delivery | Epic queue | Bug investigation | Owner escalation | Handoff |
| --- | --- | --- | --- | --- | --- | --- |
| Codex | `$workstream-coordinator` | `$ticket-delivery` | `$epic-queue` | `$bug-investigation` | `$owner-escalation` | `$handoff` |
| Claude Code | `/agrein:workstream-coordinator` | `/agrein:ticket-delivery` | `/agrein:epic-queue` | `/agrein:bug-investigation` | `/agrein:owner-escalation` | `/agrein:handoff` |
| Antigravity | `/workstream-coordinator` | `/ticket-delivery` | `/epic-queue` | `/bug-investigation` | `/owner-escalation` | `/handoff` |

Requesting a workflow does not grant permission for a release or deployment.

Add this trigger, shipped as the repository's root `AGENTS.snippet.md`, to the
consuming project's `AGENTS.md`, or its native equivalent:

```{literalinclude} ../AGENTS.snippet.md
:language: text
```

## Run an opt-in coordinator session

With the `agrein` CLI and `tmux` installed, `agrein coord` runs the coordinator
TUI (`claude`, `codex`, or `agy`) inside its own isolated tmux server. It does
not use your personal tmux server or `~/.tmux.conf`:

```sh
agrein coord --host claude --prompt "Coordinate the open release tickets."
```

A top status bar shows `[agrein coord] <repo> · ws:<workstream> · gen:<N> · <host>`.
Press `Ctrl+] d` to detach and run `agrein attach` to return. A cross-host
handoff relaunches the successor host in the same pane, even while detached;
`/exit` without a handoff closes the session and returns you to your shell. See
[CLI and lifecycle hooks](cli.md) for details.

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

Use one installation route per host to avoid duplicate skill names. The plugin
ships native lifecycle hook manifests (`hooks.json` for Antigravity and
`hooks/hooks.json` for Claude Code and Codex) that invoke `agrein hook` when the
`agrein` CLI is installed (`python -m pip install .`); hooks fail open cleanly
if unconfigured and enforce delegation and routing boundaries at `PreToolUse`
alongside `agroute` `[hooks] pre_plan = ["agrein", "pre-plan"]`. The plugin
never copies files into other projects on its own.
