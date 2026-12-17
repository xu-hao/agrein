# CLI and lifecycle hooks

In addition to the six shared Agent Skills, `agrein` ships a stdlib-only Python 3.11+
CLI package (`agrein`, zero third-party runtime dependencies) and native plugin hook
manifests (`hooks.json` and `hooks/hooks.json`) that track delegation session ownership
across worktrees, enforce Layer 1 pre-plan admission rules, and enforce Layer 2
cross-host lifecycle hooks.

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

GitHub issue references matching the repository's `origin` normalize to `#N`:
`43`, `#43`, and an origin-qualified reference identify the same issue. External
`owner/repo#N` references remain distinct, with lowercase repository slugs.

## Optional `agrein.toml`

Place an optional `agrein.toml` at the repository root (or pass `--config PATH`):

```toml
# Optional override (relative paths resolve from agrein.toml's directory).
# state_dir = "/path/to/state"

[policy]
multi_ticket_epics_require_coordinator = true
forbid_duplicate_ownership = true
require_routed_spawns = false

[profiles]
epic_coordinator = "coordinator"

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
entries, out-of-range percentages (`[0, 100]`), negative cooldowns, and unknown
role names fail closed (the removed `claude_launch_mode` key is now an unknown
`[coord]` key). Role names accept canonical hyphen form (`workstream-coordinator`,
`epic-coordinator`, `leaf-worker`, `reviewer`) or underscore aliases
(`epic_coordinator`, etc.).

## Commands

All commands accept `--config PATH`, `--state-dir PATH`, `--now ISO_UTC`, and `--json`:

- `agrein paths [--json]` — print resolved capture root, state root, database path, and
  config path without creating files.
- `agrein config show [--json]` — show resolved policy flags, `[profiles]` mappings,
  and `[coord]` launcher/handoff settings.
- `agrein session register --host <codex|claude|agy> --session-id <id> --role <role> [--parent-session-id <id>] [--epic <ref>] [--ticket <ref>] [--route-id <id>] [--worker-name <name>] [--handoff] [--json]` — register or update an active session while enforcing unique active ownership for `leaf-worker` tickets and `epic-coordinator` epics.
  Epic coordinators require `--epic`. Child registration binds an exact route first,
  then the oldest admission matching the parent, target host, role, epic, and ticket;
  a route conflicting with those fields is refused.
- `agrein session show --host <host> --session-id <id> [--json]` — inspect one session.
- `agrein session release --host <host> --session-id <id> [--status {released,completed}] [--json]` — release or complete a session and its bound dispatches.
- `agrein epic register '<epic_ref>' [--single-ticket | --multi-ticket] [--session-id <id>] [--host <host>] [--json]` and
  `agrein epic list [--json]` — register multi-ticket epics or single-ticket parent exceptions.
  A supplied session must exist and have a coordinator role, including historical
  registrations. Session identity falls back to `AGREIN_SESSION_ID` or the host's
  session variable; host falls back to `AGREIN_HOST`, `AGROUTE_HOST_AGENT`, the host
  session variable, then `codex`. Registrations record `host:session_id` or `operator`.
- `agrein dispatch release (--dispatch-id <id> | --decision-id <id> | --route-id <id>) [--json]` — explicitly release a claim when planning failed or an unseen route closed and no router event store is available.
- `agrein status [--json]` — emit `agrein-status-v1` with active and historical sessions,
  admitted and released dispatches, registered epics, and `coordinator_batons`.
- `agrein pre-plan` — enforce Layer 1 `agroute-pre-plan-v1` admission rules from `stdin`.
- `agrein hook <event> [--host {agy,claude,codex}]` — process Layer 2 host lifecycle
  hooks (`session-start`, `pre-tool`, `post-tool`, `pre-invocation`, `stop`,
  `session-end`) reading host JSON from `stdin` (inferring `--host` when omitted:
  Antigravity keys -> `agy`; Codex signals such as `turn_id`/`workspace_roots`/`thread_id`,
  `spawn_agent`/`close_agent`, `/.codex/` or `null` `transcript_path`, OpenAI `model`,
  Codex session/plugin env, or an existing `codex` session row -> `codex`; otherwise
  `claude`) and failing open (`{}` on stdout, exit `0`) on malformed or non-policy I/O
  errors.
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

## Layer 1 `agrein pre-plan` admission

Configure an optional companion router such as `agroute` to invoke `agrein pre-plan` as
its pre-commit admission hook:

```toml
[hooks]
pre_plan = ["agrein", "pre-plan"]
```

`agrein pre-plan` reads an `agroute-pre-plan-v1` JSON object on `stdin` and enforces
these rules fail-closed (exit `1` with actionable `stderr` naming the violated rule and
exact replacement command):

1. **No recursive delegation from leaf workers or reviewers:** registered `leaf-worker`
   and `reviewer` sessions retain their roles after release or completion and are refused
   before applying target topology rules.
2. **Structured target metadata:** `meta.role` must be `epic-coordinator`, `leaf-worker`,
   or `reviewer`; `epic-coordinator` requires `meta.epic` (and forbids `meta.ticket`);
   `leaf-worker` and `reviewer` require `meta.ticket`. An `epic-coordinator` owning epic
   `E1` cannot dispatch a `leaf-worker` or `reviewer` under a different epic `E2`.
3. **Multi-ticket epic coordinator hierarchy:** when
   `policy.multi_ticket_epics_require_coordinator` is enabled, a `workstream-coordinator`
   cannot dispatch a `leaf-worker` under a multi-ticket epic directly (whether or not an
   `epic-coordinator` is already active) unless that parent is registered `--single-ticket`
   using `agrein epic register '#58' --single-ticket`. Plan metadata, including
   `meta.single_ticket=true`, cannot classify a parent or override its registration.
   The hierarchy remedy is `agr plan ... --meta role=epic-coordinator --meta 'epic=#58'`.
4. **Unique active ownership:** when `policy.forbid_duplicate_ownership` is enabled,
   concurrent `leaf-worker` dispatches on the same ticket or `epic-coordinator` dispatches
   on the same epic are refused across active sessions, planned dispatches, and
   `active_routes` unless superseded by `--replaces <route_id>`, explicitly handed off
   with `--meta handoff=true`, or cleared after release. Concurrent `reviewer` dispatches
   are permitted alongside an active `leaf-worker` and from multiple parents.
5. **Configured role routing profiles:** if `[profiles]` maps the target role to a
   required profile, mismatched or omitted `profile` values are refused.

On admission, `agrein pre-plan` records the dispatch atomically in `planned_dispatches`
inside `BEGIN IMMEDIATE`, emits `agrein-pre-plan-result-v1` JSON on `stdout`, and exits `0`.
The v1 payload requires an `active_routes` list (including valid `[]`), an ISO timestamp,
valid host identifiers, a non-empty top-level `decision_id`, and a string-to-string
`meta` object. A switched route can omit its `decision_id` or set it to `null` while
holding ticket or epic ownership through its route ID and metadata. An
`owner_session` object must contain both a valid `host` and a non-empty printable
`session_id`; use `null` when no session is available. Prompt text never supplies roles.

New claims begin without a route ID. Subsequent hooks bind them by `decision_id` and
matching caller/target topology in `active_routes` or the router's read-only
`<payload.state_root>/routes.sqlite3` event log, which the hook reads inside the
topology write transaction. An open route in the log keeps its claim when omitted from
`active_routes`. Close and stale events release admitted claims without an active
session on the route, including routes that closed before any hook observed them.
Without a router record for the route, absence from `active_routes` can release
such a claim only when the payload's `evaluated_at` is strictly later than the
dispatch's `updated_at`. An equal-time snapshot may have been taken before the
binding. Dispatch timestamps retain microsecond precision and advance monotonically.
Reconciliation persists even when a new
admission is refused. Unevidenced unbound claims remain active until explicit release,
preserving ownership during concurrent hooks. A replacement affects its exact route
or decision; sparse snapshots can supersede at most one unambiguous unbound claim
from the same caller. Independent handoff claims remain active.

Workflow example with `agr plan` structured metadata:

```sh
# Dispatch an epic coordinator first for a multi-ticket epic:
agr plan --host agy --decision <decision-id> --meta role=epic-coordinator --meta 'epic=#58'

# Dispatch a leaf worker or reviewer under an epic or standalone ticket:
agr plan --host agy --decision <decision-id> --meta role=leaf-worker --meta 'epic=#58' --meta 'ticket=#60'
agr plan --host agy --decision <decision-id> --meta role=reviewer --meta 'ticket=#60'
```

## Layer 2 `agrein hook` lifecycle enforcement

The plugin bundles root `hooks.json` (`--host agy`) for Antigravity and
`hooks/hooks.json` (omitting `--host` so `agrein hook` infers `codex` vs `claude` from
the payload) for Claude Code and Codex, invoking `agrein hook <event>` on host lifecycle
events. All `agrein hook` commands resolve project state from payload `cwd` or
`workspacePaths` (anchoring relative `CLAUDE_ENV_FILE` and `artifactDirectoryPath` paths
to that start directory) when `--config` and `--state-dir` are omitted, refuse symlinks
fail-open, and exit `0` with `{}` on empty/malformed stdin or unexpected non-policy I/O
errors so broken payloads never block interactive sessions:

- `session-start` — looks up `(host, session_id)` (`conversationId` on Antigravity,
  `session_id`/`sessionId` on Claude Code and Codex, plus `thread_id`/`threadId`
  fallback), binds child
  sessions from `AGREIN_*` env variables or Antigravity runtime metadata matching
  `planned_dispatches`, or registers top-level project sessions as
  `workstream-coordinator` (without initializing `.agrein` in unrelated non-project
  directories, and never promoting terminal `leaf-worker`/`reviewer` roles). On Claude
  Code and Codex, exports `AGREIN_SESSION_ID` and `AGREIN_ROLE` to `$CLAUDE_ENV_FILE`
  when set and emits `hookSpecificOutput.additionalContext`; on Antigravity, emits strict
  `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`.
- `pre-invocation` — on Antigravity (`invocationNum == 0`), injects strict
  `PreInvocationHookResult` protojson (`injectSteps` + `terminationBehavior: ""`) when
  the session's state digest changes or post-compaction `initialNumSteps` shrinks,
  debouncing unchanged turns via `<artifactDirectoryPath>/scratch/.agrein_hook_state.json`.
- `pre-tool` — enforces hard delegation and routing boundaries (exit `0` with host-exact
  denial JSON: `{"decision": "deny", "reason": "..."}` on Antigravity;
  `hookSpecificOutput.permissionDecision = "deny"` on Claude Code and Codex):
  1. **Non-delegation for `leaf-worker` and `reviewer`:** resolves active subagent
     callers from top-level `agent_id`/`agentId` (see **Subagent role resolution**
     below) and, for callers known to be a `leaf-worker` or `reviewer`, denies native
     spawns (`swarm` `action="add"`, `invoke_subagent`, `Agent`, `spawn_agent`) and CLI
     worker/planning commands (`agr plan`, `agr exec`, `codex exec`, `claude -p`,
     `agy -p`), including `"$(...)"` substitutions, `(( ... << ... ))` arithmetic scripts,
     shell compound keywords, and `sh`/`bash` `-c` flag variants, while ignoring heredoc
     bodies and allowing inspection/validation commands (`agy plugin validate`,
     `claude plugin validate`, `agr list`, `agr show`, `pytest`, `git`, and non-spawn
     `swarm` actions).

     The shell scan is a single linear pass, however deeply `$(...)`, `${...}`, `$[...]`,
     and backticks nest. It follows bash: `$'...'` is a string, double quotes nest inside
     `${...}` and `$[...]` even within a string, and `<<` inside an expansion, an arithmetic
     expression, an array subscript (`a[1<<2]=5`), or `<<<` is not a heredoc. A `${x:-cmd}`
     in command position, or a variable or substitution that may expand to nothing in front of
     a command, still reports the command. An opener that never closes is read as plain
     text. `sh -c` is scanned as both bash and POSIX shell, since `sh` is often dash, which
     has no `$[...]` or `$'...'`; `dash -c` as POSIX shell only. A command too convoluted to
     scan within its fixed work budget is denied as an unroutable CLI worker.
  2. **Optional `[policy] require_routed_spawns = true`:** when enabled for
     coordinators, allows `agr plan`, coordinator stateless baselines
     (`agy --disable-slash-commands -p` or `AGREIN_STATELESS_BASELINE=1`), `agr exec` for
     admitted dispatches (reconciling `routes.sqlite3` when needed), and native spawns
     linked by an unbound (`admitted`) dispatch via `agroute-route: route-<12hex>` /
     swarm `name` or a unique unlinked admitted dispatch (already-`bound` route tokens
     cannot authorize a second spawn); unrouted native or raw CLI worker spawns are denied
     with `agr candidates` -> `howhard` -> `agr plan --meta role=...` guidance.

  **Subagent role resolution.** A subagent's role comes from its registered session row,
  from an explicit `AGREIN_ROLE` that applies to it (`AGREIN_SESSION_ID` unset or equal to
  its ID), or from binding it to an admitted dispatch. Binding is attempted on each matched
  hook call until the subagent has a session row, so a subagent that is unresolved at first
  can bind on a later call, for example once its dispatch is admitted:

  - On Claude Code and Codex, `agrein hook` reads the initial user prompt from the
    subagent's own transcript: `agent_transcript_path` (or `agentTranscriptPath`), else
    `<transcript_path without .jsonl>/subagents/agent-<agent_id>.jsonl` on Claude Code,
    and the rollout at `transcript_path` on Codex. Only a bounded head is read, developer
    messages and injected `AGENTS.md` / environment context are skipped. A transcript is
    untrusted, and binds nothing, if its path has `..` components, if the transcript file or
    its immediate directory is a symlink or the transcript is not a regular file, if it cannot
    be read, if it identifies another agent, or if it has content but no prompt within that
    head. Symlinked parent directories such as a symlinked `~/.claude` or `~/.codex` are
    host storage and are followed.
  - A prompt with exactly one `agroute-route: route-<12hex>` token binds the admitted
    dispatch with that route ID under the parent or one of its active coordinator
    descendants, including when several dispatches are admitted in parallel. A token
    matching no such dispatch, or several different tokens, binds nothing. If the matched
    dispatch cannot be registered (for example, the worker it replaces still actively owns
    the ticket), no session is created but the dispatch's role still applies to the subagent.
  - A readable prompt without a token binds only a unique candidate dispatch that has
    no route ID yet. When no transcript is named, or the named one is missing or empty,
    a unique candidate dispatch binds. Candidates are dispatches owned by the parent or
    by one of its active child coordinators. An admitted dispatch with no owner session is
    never a candidate: it binds only by its route token. A route-less
    ownerless admission therefore binds to nothing and is never retired by a session ending
    or a route closing: retire it with `agrein dispatch release --dispatch-id <id>`.

  A subagent that none of this resolves (ad-hoc, unrouted, stale, or ambiguous) is **not**
  assigned a guessed role: rule 1 does not apply to it, and only rule 2, when enabled,
  gates its worker spawns (`agr plan` stays allowed). Include the dispatch's
  `agroute-route: route-<id>` token in every routed native subagent prompt so that
  parallel workers bind unambiguously.
- `post-tool` — ignores errored tool calls, binds `decision_id -> route_id` on `agr plan`
  and `routes.sqlite3`, binds spawned child IDs (`swarm` `action="add"` including
  `members.json` fallback, `invoke_subagent` including `subagents/*.json` fallback,
  `Agent` auto-releasing synchronous `completed` calls, `spawn_agent`, and `agr exec`),
  and releases active child locks on `swarm` `action="kill"`, `manage_subagents`
  `kill`/`kill_all`, `TaskStop`, and `close_agent`. An `Agent` or `spawn_agent` call with no
  route token does not bind or release a dispatch that already has a route ID, unless
  `require_routed_spawns = true` admitted it as that dispatch's spawn.
- `stop` & `session-end` — `stop` returns `{}`; `session-end` releases the ended session
  and the in-process subagents it hosts: the `epic-coordinator`, `leaf-worker`, and
  `reviewer` sessions that its own hooks registered when it spawned them (`Agent`,
  `spawn_agent`, `swarm` `action="add"`, `invoke_subagent`), at any depth and including
  through sessions that already ended, while retaining their historical roles. It also
  releases `bound` dispatches those sessions own and same-host `admitted` dispatches
  without a route ID owned by the released subagents, unless another active session still
  backs the claim. A session that outlives its parent is **not** released: a worker
  registered with `agrein session register`, one started by `agr exec` or any other route
  (`AGREIN_ROUTE_ID`, `AGREIN_ROLE`), a detached epic coordinator and the workers under it,
  and any `workstream-coordinator` and its subtree. They end with their own `session-end`,
  their route closing, or `agrein session release`. Admissions for another target host or
  with a route ID may belong to such a worker and are left for the route to close or for
  `agrein dispatch release`. A payload that carries a subagent's `agent_id` ends only that
  subagent's subtree. Releasing a session releases only the claims its own parent (or
  nobody) owns, so another session's claim with the same worker name, ticket, or epic stays.

  On resume, `session-start` reactivates a released `workstream-coordinator` session
  unless a baton has left it and it no longer holds a pending or active baton, for example
  after it handed off or released the baton. Handing a baton on or releasing it marks the
  outgoing session row, so the check still holds after later coordinators have reused the
  workstream; rows from before the mark fall back to the baton and handoff history.
