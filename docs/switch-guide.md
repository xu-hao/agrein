# Switching from the agrein CLI

agrein 0.8.0 is the last release that shipped the `agrein` CLI, and the last one on PyPI.
From 0.9.0 on, agrein is a plugin only: there is no `agrein` command, no Python package,
and no lifecycle hooks. The six skills keep their names and invocations, and ticket
ownership still comes from the tracker's assignee. Coordinator continuity across hosts
moved to the optional [portula](https://github.com/xu-hao/portula) companion
(`portula coord`, `portula handoff`). Nothing migrates from agrein's state, so start
portula fresh.

Take these steps in each repository where you used the CLI.

1. **Release an active baton.** While agrein 0.8.0 is still installed, release the
   coordinator baton of any `agrein coord` session:

   ```sh
   agrein handoff --release
   ```

   Skip this step if no `agrein coord` session is running.

2. **Start again with portula.** Install portula (the `portula` package on PyPI) and start
   the coordinator with `portula coord`.

3. **Update the plugin.** Update agrein in each host before you uninstall the CLI. The 0.8.0
   plugin manifests run `agrein hook` at session start and stop. Updating the plugin removes
   those hooks, so no session runs a missing command:

   ```sh
   claude plugin update agrein@agrein
   codex plugin marketplace upgrade
   ```

   For Antigravity, see `agy plugin help` for its update command.

4. **Uninstall the CLI.** Remove it with the tool that installed it:

   ```sh
   uv tool uninstall agrein        # installed with uv tool install
   pipx uninstall agrein           # installed with pipx install
   python -m pip uninstall agrein  # installed with pip install
   ```

   **Gardenia users:** upgrading through gardenia does this step for you. gardenia stops
   installing the agrein CLI and removes a leftover one. Still complete step 1 before you
   upgrade.

5. **Delete leftover state (optional).** Nothing reads these any more, so delete them if you
   like: the shared store `.git/agrein/` (in a linked worktree, the `agrein/` folder in the
   shared Git directory), the `.agrein/` folder of a project outside a Git repository, and
   `agrein.toml` at the repository root.

## What is gone

- The `agrein` command: `coord`, `attach`, `handoff`, `status`, `paths`, `config`, `session`,
  and `hook`, with their options and output formats.
- The lifecycle hooks (`hooks.json` and `hooks/hooks.json`). The plugin no longer runs any hook.
- `agrein.toml`, including its `[coord]`, `[policy]`, and `[profiles]` settings.
- The `topology.sqlite3` state store.

The handoff skill's automatic low-credit section now points at portula. Its manual handoff
procedure is unchanged. See the [quickstart](quickstart.md) for install commands.
