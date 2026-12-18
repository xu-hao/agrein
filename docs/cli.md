# CLI and lifecycle hooks

In addition to the six shared Agent Skills, `agrein` ships a stdlib-only Python 3.11+
CLI package (`agrein`, zero third-party runtime dependencies) and native plugin hook
manifests (`hooks.json` and `hooks/hooks.json`). The CLI records each session's role in
state shared across worktrees, keeps the opt-in single-baton coordinator (`agrein coord`,
`attach`, `handoff`), and tells a starting session its role and baton state. It does not
admit, track, or restrict delegation: ticket ownership comes from the tracker's assignee,
and the skills carry the delegation rules. Commands and settings of the earlier
delegation-tracking layer are listed under [Removed delegation tracking](#removed-delegation-tracking).

## Durable topology state

By default, every linked `git worktree` of a repository shares one SQLite state store
at `<git-common-dir>/agrein/topology.sqlite3` (anchored by
`<git-common-dir>/agrein-project.json` and `<state_root>/store.json`). Outside a Git
repository, state defaults to `<cwd>/.agrein/topology.sqlite3`, with local identity
`<cwd>/.agrein/agrein-project.json`.

Override the state root with `--state-dir PATH`, `AGREIN_STATE_DIR`, or `state_dir` in
`agrein.toml` (precedence: CLI flag > environment variable > `agrein.toml` > default).
Symlinks, unrelated non-empty directories, unclaimed databases, and stores belonging to
another project are rejected fail-closed.
This includes symlinks in a linked worktree's `gitdir:` and `commondir` paths,
in `GIT_DIR` or `GIT_COMMON_DIR` overrides, and in ancestors of the state
directory. Unrelated generic `project.json` files are also rejected. First use and
store claiming serialize on `store.lock` before the project
identity lock, so concurrent initialization waits and foreign projects cannot share
an override. Read-only inspection does not create a missing store.

A `topology.sqlite3` written by an earlier release keeps working: tables and columns that
only the removed delegation layer used are never read, written, or dropped (see
[State written by earlier releases](#state-written-by-earlier-releases)).

## Optional `agrein.toml`

Place an optional `agrein.toml` at the repository root (or pass `--config PATH`):

```toml
# Optional override (relative paths resolve from agrein.toml's directory).
# state_dir = "/path/to/state"

[coord]
# Optional quota command (omit to auto-detect `agr usage show --json`; set `[]` to disable;
# relative paths resolve from agrein.toml's directory).
# quota_cmd = ["agr", "usage", "show", "--json"]
host_priority = ["agy", "claude", "codex"]
low_headroom_pct = 10.0
min_target_headroom_pct = 25.0
cooldown_seconds = 1800
```

Unknown top-level or section keys, invalid types, duplicate `[coord].host_priority`
entries, out-of-range percentages (`[0, 100]`), and negative cooldowns fail closed (the
removed `claude_launch_mode` key is now an unknown `[coord]` key). A file that still
sets `[policy]` or `[profiles]` is refused the same way, with a message naming the
tables to delete; see [Removed delegation tracking](#removed-delegation-tracking).

## Commands

All commands accept `--config PATH`, `--state-dir PATH`, `--now ISO_UTC`, and `--json`:

- `agrein paths [--json]` — print resolved capture root, state root, database path, and
  config path without creating files.
- `agrein config show [--json]` — show the resolved config path, roots, and `[coord]`
  launcher/handoff settings (`agrein-config-v2`).
- `agrein session register --host <codex|claude|agy> --session-id <id> --role <role> [--json]` — register a session or update its role (creating the store when needed).
  Roles are `workstream-coordinator`, `epic-coordinator`, `leaf-worker`, and `reviewer`,
  or their underscore aliases (`epic_coordinator`, etc.). Registration records only the
  host, session ID, role, and status; it enforces no ownership, so two sessions may hold
  the same ticket. Re-registering keeps `created_at`.
- `agrein session show --host <host> --session-id <id> [--json]` — inspect one session.
- `agrein session release --host <host> --session-id <id> [--status {released,completed}] [--json]` — release or complete a session.
- `agrein status [--json]` — emit `agrein-status-v2` with `active_sessions`,
  `historical_sessions`, and `coordinator_batons`. It writes nothing.
- `agrein hook <event> [--host {agy,claude,codex}]` — process host lifecycle hooks
  (`session-start`, `pre-invocation`, `stop`, `session-end`) reading host JSON from
  `stdin` (inferring `--host` when omitted: Antigravity keys -> `agy`; Codex signals such
  as `turn_id`/`workspace_roots`/`thread_id`, `/.codex/` or `null` `transcript_path`, OpenAI
  `model`, Codex session/plugin env, or an existing `codex` session row -> `codex`;
  otherwise `claude`) and failing open (`{}` on stdout, exit `0`) on malformed input or
  I/O errors. See [Lifecycle hooks](#lifecycle-hooks).
- `agrein coord [--host {agy,claude,codex}] [--workstream NAME] [--prompt TEXT] [--no-attach] [--force-new] [--json]` —
  start or re-attach a single-baton coordinator for `workstream` (default
  `default`) inside its isolated tmux session. Requires `tmux` on `PATH` (fails
  closed otherwise). Re-attaches when an active or pending baton exists (refusing
  a conflicting `--host` or `--prompt` unless `--force-new` is passed); otherwise
  selects the explicit `--host` or the healthiest host from `[coord].quota_cmd`,
  checks the host executable exists, and records a `coordinator_baton` row plus a
  `coordinator_handoffs` audit entry. It then starts the detached tmux session
  (killing any session left by a replaced or released baton) and attaches this
  terminal. `--no-attach` starts the session detached and prints the tmux attach
  command.
- `agrein attach [--workstream NAME] [--no-loop] [--print-command] [--json]` —
  attach to the workstream's tmux session, recreating it from the persisted
  active or pending baton when it is not running. `--no-loop` applies when the
  session is recreated: the pane exits after the current TUI instead of switching
  across handoffs. `--print-command` prints
  `tmux -L <socket> attach-session -t =<session>` (the `=` makes tmux match the
  session name exactly, never a longer name it is a prefix of); `--json` also
  includes the host command the pane runs. Neither launches anything.
- `agrein handoff (--check | --release | --to {agy,claude,codex} | --auto) [--workstream NAME] [--prompt TEXT | --prompt-file PATH] [--reason TEXT] [--expected-generation N] [--resume-session-id ID] [--pre-create] [--force] [--json]` —
  evaluate quota/cooldown/hysteresis (`--check`, read-only), release the active
  baton cleanly (`--release`), or atomically transfer the baton (`--to` manually
  with zero quota dependency, or `--auto` on low credit).

## Opt-in single-baton coordinator and automatic handoff

Running `claude`, `codex`, or `agy` directly continues to work normally with
manual multi-terminal sessions in `sessions`. When you opt into `agrein coord`,
`topology.sqlite3` tracks one active baton per workstream in `coordinator_baton`
alongside an append-only `coordinator_handoffs` audit log. All baton writes run
inside `BEGIN IMMEDIATE` with compare-and-swap on `expected_generation` (and
caller `(host, session_id)` validation) so concurrent handoffs fail closed
without split-brain.

### Isolated tmux session

`agrein coord` and `agrein attach` run every coordinator TUI inside a dedicated
tmux server, never your own:

- **Socket:** `tmux -L agrein-<hash>`, where `<hash>` is the first 12 hex digits
  of the SHA-256 of the resolved state root, so each repository gets its own
  server. Sessions are named `agrein-<workstream>`; characters other than
  letters, digits, `_`, and `-` become `_` plus a short hash suffix.
- **Config:** `<state-root>/tmux.conf`, rewritten atomically on each launch
  (symlinks are refused; `~/.tmux.conf` is never read or written). It sets
  `tmux-256color` with RGB, extended keys (CSI u where tmux supports it), passthrough,
  focus events, clipboard, mouse, a 10 ms escape time, and 50 000 lines of
  history.
- **Session starts:** `agrein coord` and `agrein attach` that need to start a
  session take an exclusive lock on `<state-root>/coord-start.lock` (mode `0600`,
  symlinks refused, never deleted), so only one caller per state root starts a
  session at a time. A caller that cannot get the lock within 20 seconds exits
  with an error naming the file; retry it once the other call has finished.
  Attaching to a session that is already running does not take the lock.
- **Keys:** the prefix is `Ctrl+]` (`Ctrl+] d` detaches, `Ctrl+] Ctrl+]` sends a
  literal `Ctrl+]`), so an outer personal tmux keeps `Ctrl+B`. `TMUX` and
  `TMUX_PANE` are removed before running tmux, so `agrein coord` and
  `agrein attach` also work from inside another tmux session.
- **Status bar:** a top bar shows
  `[agrein coord] <repo> · ws:<workstream> · gen:<N> · <host>` and
  `detach: Ctrl+] d`, updated each time the pane launches a host. `#` and `%`
  in repository or workstream names are escaped, so they render literally
  instead of expanding as tmux formats or dates.
- **Environment:** the pane receives the environment of the `agrein coord` or
  `agrein attach` call that starts its session (except `TMUX`, `TMUX_PANE`,
  `TERM*`, and host session IDs), even when the repository's tmux server is
  already running, so `claude`, `codex`, and `agy` resolve from the same `PATH`.
  It is handed over in a private (`0600`) file in the state root, which the pane
  deletes as it starts; values are never passed as tmux arguments, where other
  local users could read them.

The pane runs the internal `agrein _coord-run` loop. When a host exits, the loop
re-reads `coordinator_baton`: if `baton.generation > attached_generation` and
`status != 'released'`, it updates the status bar, transitions
`pending_launch -> active` (clearing `pending_prompt`), and launches the successor
host in the same pane, whether or not a terminal is attached. If the generation
did not change (`/exit` without a handoff) or the baton was released, the loop
exits `0` and the tmux session closes, returning an attached terminal to its
shell. A later `agrein attach` recreates the session from the persisted baton.
If the loop fails (for example, a host executable disappears), the pane shows
the error and waits for Enter before closing.

### Exported environment and host mechanics

Coordinator TUIs receive `AGREIN_COORD_MANAGED=1`, `AGREIN_BATON_WORKSTREAM`,
`AGREIN_BATON_GENERATION`, `AGREIN_ROLE=workstream-coordinator`,
`AGREIN_STATE_DIR`, and `AGREIN_HOST`. With these set, `agrein hook session-start`
appends `agrein coord: managed coordinator workstream=<ws> generation=<N>
host=<host>` to the session summary and, for Claude Code, also emits it as a
visible top-level `systemMessage`. Every baton launches with
`launch_mode = "tmux"`, except successors pre-created with `codex-queue` or
`agy-ls`; older `interactive` and `claude-bg` rows stay readable and relaunch in
the pane.

- **Claude Code (`claude`):** launches with
  `claude --session-id <uuid> -n "agrein coord (<workstream> · gen <N>)" [prompt]`
  and later resumes with `claude --resume <uuid> -n ...`, so the prompt box and
  the `/resume` picker show the managed coordinator. `--pre-create` is a no-op
  for Claude (`pre_created = false`) because the pane launches it directly.
- **Codex (`codex`):** launches via `codex [prompt]` or resumes an existing
  session via `codex resume <session_id> [prompt]`. With `--pre-create` and
  `--resume-session-id`, wakes the existing thread with
  `codex queue --thread <session_id> --message <prompt> --resume`.
- **Antigravity (`agy`):** launches interactively via `agy -i=<prompt>` (or
  `agy`) and re-attaches via `agy -r <session_id>` (appending `-i=<prompt>`
  when delivering a pending prompt). With `--pre-create` when
  `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are set in the
  environment, creates the conversation over local HTTP using stdlib
  `urllib.request` (`ConversationService.CreateConversation`).

### Optional `agroute` quota integration

`agrein` has zero hard dependency on `agroute`. Explicit `agrein coord --host`
and `agrein handoff --to` never invoke a quota command. When `--auto`, `--check`,
or implicit host selection runs, `agrein` invokes `[coord].quota_cmd` (or
auto-detected `agr usage show --json` when on `PATH`) and strictly validates
`agroute-usage-snapshot-v1`:

- The active host is low-credit when `eligible_as_host_native` is `false` or
  `effective_headroom_pct <= low_headroom_pct`, where `effective_headroom_pct`
  is `min(100 - used_pct)` across non-null `session_5h` and `weekly_7d` windows.
- Another host (`!= active_host`) is an eligible target when `enabled` is `true`,
  `rate_limited` is `false`, `cooldown_until` is `null`,
  `eligible_as_host_native` is `true`, and
  `effective_headroom_pct >= min_target_headroom_pct`, ranked by highest
  headroom then `host_priority`.
- `--auto` enforces `cooldown_seconds` against `last_handoff_at` (`--force`
  bypasses cooldown and hysteresis). When no target meets hysteresis, `--auto`
  returns a structured `no_eligible_target` result without releasing the active
  baton.

## Lifecycle hooks

The plugin bundles root `hooks.json` (`--host agy`) for Antigravity and
`hooks/hooks.json` (omitting `--host` so `agrein hook` infers `codex` vs `claude` from
the payload) for Claude Code and Codex. They register lifecycle events only; no manifest
registers a tool-call hook, so `agrein` never inspects, allows, or denies a tool call.
All `agrein hook` commands resolve project state from payload `cwd` or `workspacePaths`
(anchoring relative `CLAUDE_ENV_FILE` and `artifactDirectoryPath` paths to that start
directory) when `--config` and `--state-dir` are omitted, refuse symlinks fail-open, and
exit `0` with `{}` on empty or malformed stdin, an invalid `agrein.toml` (including one
that still sets `[policy]` or `[profiles]`), or unexpected I/O errors, so a broken payload or
configuration never blocks an interactive session.

- `session-start` (Antigravity, Claude Code, Codex) — looks up `(host, session_id)`
  (`conversationId` on Antigravity, `session_id`/`sessionId` on Claude Code and Codex, plus
  `thread_id`/`threadId` fallback). A known session keeps its role, and a finished
  `leaf-worker` or `reviewer` is never reactivated. An unknown session registers in a
  project (without initializing `.agrein` in unrelated non-project directories) with the
  role in `AGREIN_ROLE` (set by a launcher for a worker), else `workstream-coordinator`. On
  Claude Code and Codex, it exports `AGREIN_SESSION_ID` and `AGREIN_ROLE` to
  `$CLAUDE_ENV_FILE` when set and emits `hookSpecificOutput.additionalContext` (for example
  `agrein topology: role=workstream-coordinator`); on Antigravity, it emits strict
  `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`. Inside a managed
  `agrein coord` pane it adds the baton line described under
  [Exported environment and host mechanics](#exported-environment-and-host-mechanics).
- `pre-invocation` (Antigravity only) — at `invocationNum == 0`, injects strict
  `PreInvocationHookResult` protojson (`injectSteps` + `terminationBehavior: ""`) when the
  session's role or status changed or post-compaction `initialNumSteps` shrank, debouncing
  unchanged turns via `<artifactDirectoryPath>/scratch/.agrein_hook_state.json`.
- `stop` — returns `{}`.
- `session-end` (Claude Code, Codex) — releases that session only, retaining the role of a
  `leaf-worker` or `reviewer`.

## Removed delegation tracking

Releases after 0.8.0 no longer launch, track, or enforce delegation. These were removed,
and each removed command exits `1` with a message that names the removal (nothing on
`stdout`, no state created), except the two tool-call hooks below. `--help` on a removed
command prints the same message on `stdout` and exits `0`, not generic usage:

- `agrein pre-plan`. Delete `[hooks] pre_plan = ["agrein", "pre-plan"]` from the router's
  configuration; the router then admits routes on its own.
- `agrein hook pre-tool` and `agrein hook post-tool`, with the shell scanner, subagent role
  resolution (transcripts, route tokens, dispatch binding), and child locks. Updating the
  plugin removes both from the hook manifests. A manifest from an earlier release still
  calls them on every tool call, so they fail open until the plugin is updated: they read
  `stdin`, print `{}`, and exit `0`, never reading configuration or state and never
  allowing, denying, or changing a tool call.
- `agrein epic register` and `agrein epic list`, and `agrein dispatch release`. Epic
  structure and ownership live in the issue tracker.
- `agrein session register` options `--parent-session-id`, `--epic`, `--ticket`,
  `--route-id`, `--worker-name`, and `--handoff`, and the unique-ownership check behind
  them; they are rejected as unrecognized arguments. `AGREIN_EPIC`, `AGREIN_TICKET`,
  `AGREIN_ROUTE_ID`, `AGREIN_PARENT_SESSION_ID`, and `AGREIN_HANDOFF` are no longer read.
- The release cascade of `session-end` into subagents and dispatch claims, and reading a
  router's `routes.sqlite3`.
- `[policy]` and `[profiles]` in `agrein.toml`. A file that still sets either is refused,
  not ignored, so a policy that silently stopped applying cannot go unnoticed:

  ```text
  agrein: config: <path> still has removed settings ([policy] and [profiles]): agrein no
  longer tracks or enforces delegation, so they do nothing. Delete [policy] and [profiles]
  from the file.
  ```

  Hooks fail open on this error. Deleting the tables is the whole migration.
- In JSON output, `agrein-status-v1` became `agrein-status-v2` (no `admitted_dispatches`,
  `historical_dispatches`, or `epics`; sessions carry `host`, `session_id`, `role`,
  `status`, `created_at`, and `updated_at` only) and `agrein-config-v1` became
  `agrein-config-v2` (no `policy` or `profiles`). `agrein-paths-v1` and the coordinator
  formats are unchanged.

### State written by earlier releases

No migration step is needed. Earlier releases wrote `topology.sqlite3` with the tables
`planned_dispatches` and `epics` and extra `sessions` columns (`parent_session_id`,
`route_id`, `worker_name`, `epic`, `ticket`). A database that already has them keeps
working for `agrein coord`, `attach`, `handoff`, `status`, and the hooks: they are
never read, written, or dropped, and every query names its columns, so such a database also
stays usable by the earlier release. New databases do not create them. Delete the
database file only if you want the leftover rows gone.
