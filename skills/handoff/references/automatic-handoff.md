# Automatic low-credit coordinator handoff

When you want hands-free cross-host coordinator continuity without running
three live coordinators at once, start your coordinator terminal through
`agrein coord` (or re-attach later with `agrein attach`). `agrein coord` requires
`tmux`: it runs the coordinator TUI inside an isolated tmux server
(`tmux -L agrein-<hash>`) whose top status bar shows
`[agrein coord] <repo> · ws:<workstream> · gen:<N> · <host>`. Detach with
`Ctrl+] d`. Running `claude`, `codex`, or `agy` directly continues to work with
manual handoffs.

## Single-baton model and environment

`agrein` tracks one active coordinator baton per workstream (`default` unless
`--workstream NAME` is passed) in `<state_root>/topology.sqlite3`:

- `coordinator_baton`: holds `(workstream, generation, host, session_id, attach_id (legacy), launch_mode, status, pending_prompt, reason, previous_host, previous_session_id, last_handoff_at, created_at, updated_at)`.
- `coordinator_handoffs`: append-only audit log of every `start`, `manual`,
  `low-credit`, and `attach-override` transition.

Every baton mutation uses `BEGIN IMMEDIATE` and compare-and-swap on
`expected_generation` (plus caller host/session verification) so concurrent
handoffs fail closed without split-brain.

The tmux pane exports these variables into each coordinator TUI it launches:

- `AGREIN_COORD_MANAGED=1`
- `AGREIN_BATON_WORKSTREAM=<workstream>`
- `AGREIN_BATON_GENERATION=<generation>`
- `AGREIN_ROLE=workstream-coordinator`
- `AGREIN_STATE_DIR=<state_root>`
- `AGREIN_HOST=<host>`

At session start the `agrein hook session-start` summary names the managed
workstream, generation, and host (shown as a visible message in Claude Code).

## Turn-boundary check, hysteresis, and cooldown

At clean turn boundaries inside a managed coordinator (`AGREIN_COORD_MANAGED=1`),
run a read-only check:

```sh
agrein handoff --check --json
```

`agrein` invokes the configured `[coord].quota_cmd` (auto-detecting
`agr usage show --json` when on `PATH`; `quota_cmd = []` disables it) and parses
`agroute-usage-snapshot-v1`:

- **Low-credit trigger:** the active host is low-credit when
  `eligible_as_host_native` is `false` or its `effective_headroom_pct`
  (`min(100 - used_pct)` across non-null `session_5h` and `weekly_7d` windows)
  is `<= low_headroom_pct` (default `10.0`).
- **Target hysteresis:** another host (`!= active_host`) is eligible only when
  `enabled` is `true`, `rate_limited` is `false`, `cooldown_until` is `null`,
  `eligible_as_host_native` is `true`, and `effective_headroom_pct >= min_target_headroom_pct`
  (default `25.0`). Eligible targets rank by highest headroom, then
  `host_priority` (default `["agy", "claude", "codex"]`).
- **Cooldown:** automatic handoffs require at least `cooldown_seconds` (default
  `1800`s / 30 min) since `last_handoff_at` to avoid ping-ponging. Pass
  `--force` only on an explicit owner request to bypass cooldown and hysteresis.
- **No eligible target:** if no other host meets hysteresis, `agrein handoff --auto`
  returns `"status": "no_eligible_target"` and leaves the active baton untouched.
  Keep working if headroom remains, or notify the owner that all hosts are low.

Explicit `--host` on `agrein coord` and `--to <host>` on `agrein handoff` work
with zero dependency on `agroute`.

## Owner-gate and session-bound safety

Never run `agrein handoff --auto` while:

- an unsettled product/policy ruling or per-operation live approval is open
  (see `owner-escalation`); or
- a session-bound command unsafe to cut off midway (such as a release upload or
  irreversible migration) is still running.

Wait until the ruling, approval, or critical command resolves, and transfer
only at a clean turn boundary.

## Host launch, pre-create, and switch vs. exit

| Host | Launch in the pane | Optional `--pre-create` | Clean exit from outgoing TUI |
| --- | --- | --- | --- |
| `claude` | `claude --session-id <uuid> -n "agrein coord (<ws> · gen <N>)" [prompt]` / `claude --resume <uuid> -n ...` | None needed (`pre_created = false`); the pane launches Claude directly | `/exit` or `Ctrl+D` |
| `codex` | `codex [prompt]` / `codex resume <session_id> [prompt]` | `codex queue --thread <id> --message <prompt> --resume` when `--resume-session-id` is given | `/exit` or `Ctrl+D` |
| `agy` | `agy -i=<prompt>` / `agy -r <session_id>` | `ConversationService.CreateConversation` when `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are set | `/exit` or `Ctrl+D` |

When the native TUI exits, the coordinator loop in the tmux pane re-reads
`coordinator_baton`:

- if `baton.generation > attached_generation` and `status != 'released'`, it
  updates the status bar, transitions `pending_launch -> active` (clearing
  `pending_prompt`), and launches the successor host in the same pane, whether
  or not a terminal is attached;
- if `baton.generation == attached_generation` (`/exit` without a handoff), it
  exits `0`, the tmux session closes, and the terminal returns to its shell;
  `agrein attach` later recreates the session and resumes the baton holder;
- if `status == 'released'` (after `agrein handoff --release`), it exits `0` and
  the session closes.

## Worked cross-host baton handoff (`agy` to `claude`)

An `agrein coord` session (`workstream=default`, `generation=1`) is running on
`agy` coordinating `#41 — check skill links in the Antigravity payload`, with
landing job `land-7f3a` running detached in `agc`.

### 1. Turn-boundary quota check

At a clean turn boundary, the coordinator runs `agrein handoff --check --json`:

```json
{
  "format": "agrein-handoff-check-v1",
  "workstream": "default",
  "generation": 1,
  "active_host": "agy",
  "active_low_credit": true,
  "decision": "handoff_recommended",
  "should_handoff": true,
  "recommended_target": "claude",
  "cooldown_remaining_seconds": 0.0
}
```

No owner ruling or live approval is pending, and `land-7f3a` survives detached.

### 2. Post full state on the owning ticket (detach mode)

The outgoing coordinator posts a complete detach-mode handoff comment on `#41`
recording branch, head SHA, PR number, detached job `land-7f3a` (`agc wait
land-7f3a` / `agc log land-7f3a`), worktree/venv/scratch paths, verified vs.
inferred findings, and ordered next steps (following the same format as
[worked handoff](worked-handoff.md)).

### 3. Write the short successor prompt and transfer the baton

Write only a short pointer prompt to `/var/tmp/agrein-41-scratch/handoff-prompt.txt`:

```text
Take over #41 (PR #63) as workstream-coordinator. Read the latest handoff comment
on #41 first. Landing job land-7f3a is still running detached (`agc wait land-7f3a`,
`agc log land-7f3a`); verify merge and clean up if it passed, or fix and resubmit.
Follow AGENTS.md; land only through `agc land`; ask the owner before any release.
```

Invoke `agrein handoff --auto`:

```sh
agrein handoff --auto \
  --prompt-file /var/tmp/agrein-41-scratch/handoff-prompt.txt \
  --reason "agy weekly headroom at 8%" \
  --json
```

`agrein` verifies generation `1` via CAS, advances `coordinator_baton` to generation
`2` (`host = "claude"`, `launch_mode = "tmux"`, `status = "pending_launch"`, with the
successor prompt as `pending_prompt`),
appends a `low-credit` row to `coordinator_handoffs`, and releases the outgoing
`agy` row in `sessions` (if registered) while leaving delegated workers and
detached `agc` jobs untouched.

### 4. Close the outgoing turn and switch

The outgoing `agy` coordinator finishes with a concise handoff message naming
the new baton holder (`claude`, generation `2`) and exits cleanly (`/exit` or
`Ctrl+D`). The tmux pane detects generation `2 > 1`, updates the status bar to
`gen:2 · claude`, transitions the baton to `active`, and launches
`claude --session-id <uuid> -n "agrein coord (default · gen 2)" "<successor prompt>"`
in the same pane.
