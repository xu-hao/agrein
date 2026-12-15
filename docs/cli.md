# CLI and pre-plan enforcement

In addition to the six shared Agent Skills, `agrein` ships a stdlib-only Python 3.11+
CLI package (`agrein`, zero third-party runtime dependencies) that tracks delegation
session ownership across worktrees and enforces Layer 1 pre-plan admission rules.

## Durable topology state

By default, every linked `git worktree` of a repository shares one SQLite state store
at `<git-common-dir>/agrein/topology.sqlite3` (anchored by
`<git-common-dir>/agrein-project.json` and `<state_root>/store.json`). Outside a Git
repository, state defaults to `<cwd>/.agrein/topology.sqlite3`.

Override the state root with `--state-dir PATH`, `AGREIN_STATE_DIR`, or `state_dir` in
`agrein.toml` (precedence: CLI flag > environment variable > `agrein.toml` > default).
Symlinks, unrelated non-empty directories, unclaimed databases, and stores belonging to
another project are rejected fail-closed.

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
```

Unknown top-level or section keys, invalid types, and unknown role names fail closed.
Role names accept canonical hyphen form (`workstream-coordinator`, `epic-coordinator`,
`leaf-worker`, `reviewer`) or underscore aliases (`epic_coordinator`, etc.).

## Commands

All commands accept `--config PATH`, `--state-dir PATH`, `--now ISO_UTC`, and `--json`:

- `agrein paths [--json]` — print resolved capture root, state root, database path, and
  config path without creating files.
- `agrein config show [--json]` — show resolved policy flags and `[profiles]` mappings.
- `agrein session register --host <codex|claude|agy> --session-id <id> --role <role> [--parent-session-id <id>] [--epic <ref>] [--ticket <ref>] [--route-id <id>] [--worker-name <name>] [--handoff] [--json]` — register or update an active session while enforcing unique active ownership for `leaf-worker` tickets and `epic-coordinator` epics.
- `agrein session show --host <host> --session-id <id> [--json]` — inspect one session.
- `agrein session release --host <host> --session-id <id> [--status {released,completed}] [--json]` — release or complete a session and its bound dispatches.
- `agrein epic register <epic_ref> [--single-ticket | --multi-ticket] [--json]` and
  `agrein epic list [--json]` — register multi-ticket epics or single-ticket parent exceptions.
- `agrein status [--json]` — emit `agrein-status-v1` with active and historical sessions,
  admitted and released dispatches, and registered epics.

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

1. **No recursive delegation from leaf workers or reviewers:** active `leaf-worker` and
   `reviewer` sessions are refused immediately before inspecting `meta`.
2. **Structured target metadata:** `meta.role` must be `epic-coordinator`, `leaf-worker`,
   or `reviewer`; `epic-coordinator` requires `meta.epic` (and forbids `meta.ticket`);
   `leaf-worker` and `reviewer` require `meta.ticket`. An `epic-coordinator` owning epic
   `E1` cannot dispatch a `leaf-worker` or `reviewer` under a different epic `E2`.
3. **Multi-ticket epic coordinator hierarchy:** when
   `policy.multi_ticket_epics_require_coordinator` is enabled, a `workstream-coordinator`
   cannot dispatch a `leaf-worker` under a multi-ticket epic directly (whether or not an
   `epic-coordinator` is already active) unless that parent is registered `--single-ticket`
   or tagged `meta.single_ticket=true`.
4. **Unique active ownership:** when `policy.forbid_duplicate_ownership` is enabled,
   concurrent `leaf-worker` dispatches on the same ticket or `epic-coordinator` dispatches
   on the same epic are refused across active sessions, planned dispatches, and
   `active_routes` unless superseded by `--replaces <route_id>`, explicitly handed off
   with `--meta handoff=true`, or cleared after release. Concurrent `reviewer` dispatches
   are permitted alongside an active `leaf-worker`.
5. **Configured role routing profiles:** if `[profiles]` maps the target role to a
   required profile, mismatched or omitted `profile` values are refused.

On admission, `agrein pre-plan` records the dispatch atomically in `planned_dispatches`
inside `BEGIN IMMEDIATE`, emits `agrein-pre-plan-result-v1` JSON on `stdout`, and exits `0`.
