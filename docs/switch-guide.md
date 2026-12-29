# Switching from the agrein CLI

agrein 0.8.0 is the last release that shipped the `agrein` CLI, and the last one on PyPI. From
0.9.0 on, agrein is a plugin only: there is no `agrein` command, no Python package, and no
lifecycle hooks. Ticket ownership still comes from the tracker's assignee. (0.11.0 later
expanded the plugin to eight shared skills, replacing `workstream-coordinator` with
`portfolio-coordinator` and `project-coordinator` and adding `status-report`;
0.12.0 subsequently removed `portfolio-coordinator`
in favor of proportional three-layer intake, leaving portfolio coordination to
the optional `portula` companion.)

Coordinator continuity across hosts moved to the optional [portula](https://github.com/xu-hao/portula)
companion. Portula keeps its own state, and nothing migrates from agrein's state, so start
portula fresh. Portula also has its own optional plugin, which ships the coordinator-handoff
skill that the handoff skill's automatic section relies on. Install it per host from portula's
documentation if you want that.

The steps have a fixed order. Part 1 is per repository and must finish in every repository
before part 2. Part 2 is once per machine. Do not uninstall the CLI while any repository still
has an active baton: after the CLI is gone, `agrein handoff --release` no longer exists.

## 1. In each repository, while agrein 0.8.0 is still installed

Do this in every repository where you ran `agrein coord` or `agrein attach`.

a. Release the coordinator baton of each workstream you used:

   ```sh
   agrein handoff --release                      # the default workstream
   agrein handoff --release --workstream NAME    # a named workstream
   ```

b. If you want a coordinator there, start it again with portula. Portula needs `tmux` on `PATH`
   on POSIX (or native `zellij` on Windows), and you should pass the host explicitly:

   ```sh
   portula coord --host claude     # or --host codex, or --host agy
   ```

   Bare `portula coord` fails unless agroute's `agr` command is on `PATH` or `[coord].quota_cmd`
   is set in portula's configuration. agroute is an optional companion, so pass `--host` as shown.

## 2. On each machine, once

Do this only after part 1 is complete in every repository. Removing the CLI while any client
still has the 0.8.0 plugin would leave its hooks calling a missing command.

### 2a. Update the agrein plugin on every client where it is installed

Each client's list command shows whether agrein is installed there. For every client that lists
it, run that client's commands below.

**Claude Code.** Restart running Claude Code sessions after the update, because it applies only
after a restart. Use the scope the plugin was installed with; `claude plugin list` shows it.

   ```sh
   claude plugin marketplace update agrein
   claude plugin update agrein@agrein --scope user
   ```

**Codex.** `codex plugin marketplace upgrade` refreshes only the marketplace snapshot, so install
the plugin again from it:

   ```sh
   codex plugin marketplace upgrade agrein
   codex plugin add agrein@agrein
   ```

**Antigravity.** It has no update command, so reinstall the plugin:

   ```sh
   agy plugin uninstall agrein
   agy plugin install https://github.com/xu-hao/agrein
   ```

Confirm the update before you go on. Each client's list must show agrein at 0.9.0 or later:
`claude plugin list` prints `Version:` under agrein, `codex plugin list` has a VERSION column, and
`agy plugin list` prints a line such as `agrein (enabled, 0.9.0)`. Antigravity's entry must also no
longer list a hook component (0.8.0 lists "1 hook"). If any list still shows 0.8.0, do not
uninstall the CLI yet.

### 2b. Uninstall the CLI

Only when every client shows 0.9.0 or later, remove the CLI with the tool that installed it:

   ```sh
   uv tool uninstall agrein        # installed with uv tool install
   pipx uninstall agrein           # installed with pipx install
   python -m pip uninstall agrein  # installed with pip install
   ```

**Gardenia users:** gardenia's upgrade does 2a and 2b for you. It refreshes the agrein plugin on
each client it targets before it removes the CLI. Run it for every client where agrein is
installed, without narrowing the client list, and only after part 1 is complete in every
repository. Because the plugin update comes before the CLI removal, do not uninstall the CLI by
hand on a gardenia-managed host.

## 3. Optional cleanup in each repository

Nothing reads these after the CLI is gone, so delete them if you like:

- `.git/agrein/`, the shared state store. In a linked worktree, it is the `agrein/` folder in the
  shared Git directory.
- `.agrein/`, the state folder of a project outside a Git repository.
- `agrein.toml` at the repository root.

## What is gone

Everything in this list shipped in 0.8.0 and is removed from 0.9.0 on.

- The `agrein` commands: `coord`, `attach`, `handoff`, `status`, `paths`, `config`, `session`, `hook`,
  `epic`, `dispatch`, `pre-plan`, and the internal `_coord-run` loop.
- The lifecycle hooks. The 0.8.0 plugin registered these `agrein hook` commands:
  - Antigravity (root `hooks.json`): SessionStart, PreInvocation, and Stop. It also registered
    PreToolUse and PostToolUse on `swarm`, `invoke_subagent`, and `run_command` (PostToolUse also on
    `manage_subagents`).
  - Claude Code and Codex (`hooks/hooks.json`): SessionStart, Stop, and SessionEnd. They also
    registered PreToolUse and PostToolUse on `Agent`, `Bash`, and `spawn_agent` (PostToolUse also on
    `TaskStop` and `close_agent`).

  The 0.9.0 plugin registers none of them.
- `agrein.toml`, including its `[coord]`, `[policy]`, and `[profiles]` settings. Nothing reads it.
- The `topology.sqlite3` state store.

The handoff skill's automatic low-credit section now points at portula. Its manual handoff
procedure is unchanged. See the [quickstart](quickstart.md) for install commands.
