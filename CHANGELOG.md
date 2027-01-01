# Changelog

## Unreleased

- Preserve tracker ancestry while routing work through its live project
  coordinator. A parent's coordinator carries a sole active epic, gives epics
  with active siblings a dedicated coordinator, and dispatches all direct
  tickets with independent review. Ownership changes move in-flight sessions
  without restarting them. Document the rule in `docs/coordinator-work-tree.md`
  and check shipped skill references and diagrams at the packaging boundary
  (`#134`).
- Make `handoff` outputs portable across providers and terminal copy-paste
  (`#132`):
  - Forbid posting handoff summaries, wrap-up notes, or state updates to
    provider-internal message boards, swarm boards, team inboxes, or
    session-private subagent channels during manual or automatic cross-host
    coordinator handoffs.
  - Keep handoff state exclusively on shared provider-neutral surfaces (owning
    tracker ticket comments plus the short successor prompt or
    `portula handoff --prompt-file`), omit provider-internal board sequence IDs,
    internal subagent handles, and provider-private scratch directories as
    successor prerequisites, and treat in-session workers on internal boards as
    session-bound (leaving the board quiet in **detach** mode while recording
    their branch/PR/worktree/external-job state on the owning tickets; messaging
    or stopping them only in **stop** mode).
  - Require plain, directly copy-pasteable URLs and filesystem paths (bare
    `https://...`, `owner/repo#N`, `/var/tmp/...` or `%TEMP%\...`) in successor
    prompts, closing handoff messages, and ticket handoff pointers—never
    `[label](target)` Markdown links or non-pasteable schemes (`file://`,
    `conversation://`, `sidecar://`, or editor-only URIs)—and update
    `skills/handoff/references/worked-handoff.md`, `skills/ticket-delivery/SKILL.md`,
    `skills/owner-escalation/SKILL.md`, `skills/project-coordinator/SKILL.md`,
    and `docs/skills.md` to match.
- Document cross-platform native Windows (`/var/tmp` on POSIX, `%TEMP%` on
  Windows, PowerShell activation/cleanup, and `tmux` on POSIX vs. `zellij` on
  Windows for `portula`) across shared `skills/`, `README.md`,
  `docs/contributing.md`, and `docs/switch-guide.md`, and update
  `scripts/check-plugins.py` and `tests/test_plugin_package.py` to support
  Windows `.cmd` shims, CRLF checkouts, and plain-file `CLAUDE.md -> AGENTS.md`
  symlink materialization while keeping strict POSIX symlink checks (`#130`).
- Codify the **Coordinators Coordinate (No Long Work Inline)** rule (`#127`).
  Coordinators (`project-coordinator` and each `epic-coordinator` under
  `epic-queue`) exist to keep coordination and communication fast and unblocked.
  - Inline work is limited to short, 1-turn coordination: charter/scope intake,
    quick read-only checks, tracker/DAG upkeep, routing, Q&A relay, on-demand
    `status-report` status/ETA checks, and foreground `owner-escalation` rulings
    and approvals, plus the disclosed single-session/no-subagent fallback.
  - All long or multi-turn work—multi-file research, architecture/design
    specifications, technical reports, implementation, bug fixes, and
    independent reviews—must be delegated to a background child
    `epic-coordinator` or a dedicated `leaf-worker` or `reviewer` session where
    subagents exist.
  - `AGENTS.snippet.md` (and its copies in `AGENTS.md` and `README.md`) now
    states the rule; re-copy the snippet into project instructions to adopt it.
- Codify the **Proportional `epic-coordinator` Rule (No 1:1 Pass-Through
  Wrapper)** (`#127`).
  - Skip `epic-coordinator` when a semantic Project consists of a single flat epic
    or <= 5 standalone/leaf tickets, with no nested sub-epics:
    `project-coordinator` runs that flat DAG and dispatches `leaf-worker` and
    `reviewer` directly.
  - Spawn `epic-coordinator`s when a semantic Project spans >= 2 concurrent epics
    or sub-epics, or has a large multi-wave epic with > 5 tickets or nested
    sub-epics: each owns one epic's parent/child links, dependency DAG, and
    worker/review loop while `project-coordinator` coordinates across epics,
    cross-repo dependencies, and milestone readiness.
- Define the work hierarchy by semantic scope instead of repository boundaries
  (`#125`). A **Project** is a cohesive semantic work domain with one
  `project-coordinator`; it is not a Git repository (many-to-many: one Project may
  span repositories, and disjoint Projects may share one repository) and not a
  GitHub Project board. An **epic** is a bounded, closable multi-ticket wave,
  single-repository or cross-repository, and a **nested epic** groups child
  sub-epics under `epic-queue`. A **ticket** is one atomic, landable change in one
  target repository.
  - An explicitly scoped `project-coordinator` stays strictly within its assigned
    Project scope, including a disjoint slice of a shared repository, and returns
    out-of-scope work upward without claiming its assignee or starting it.
    Standalone top-level sessions keep coordinating across repositories.

## 0.12.0 (2026-12-27)

- **Breaking:** remove `portfolio-coordinator` (`SKILL_COUNT = 7`) and scope
  `agrein` to proportional three-layer autonomy (`project-coordinator` ->
  recursive `epic-queue` -> `ticket-delivery`) alongside `bug-investigation`,
  `owner-escalation`, `status-report`, and `handoff` (`#121`).
  - Size top-level intake proportionally: `ticket-delivery` (with
    `bug-investigation` for defects) for a single ticket, `epic-queue` for one
    multi-ticket feature or nested sub-epic hierarchy, and `project-coordinator`
    for multiple concurrent epics/tickets, backlog triage, or milestone release
    readiness.
  - Clarify standalone vs. brief-scoped `project-coordinator` behavior: in an
    unscoped top-level session, coordinate concurrent epics and tickets across
    repositories without refusing cross-repo requests; when a parent coordinator
    brief (such as an optional `portula` portfolio coordinator) assigns an
    explicit project scope, stay strictly inside that scope and return
    out-of-scope requests upward.
  - Remove `skills/portfolio-coordinator/`, update `AGENTS.snippet.md`,
    `AGENTS.md`, manifests, `scripts/check-plugins.py`,
    `tests/test_plugin_package.py`, `README.md`, remaining skill references,
    and canonical docs.

## 0.11.0 (2026-12-22)

- Run `agc` gates and `agc run` jobs in the repository's self-contained
  `.agcoord/Dockerfile` toolchain image (`local_image = true` in `agcoord.toml`,
  with `python:3.12-slim`, `requirements-check.txt`, `claude`, and `agy` on
  `/usr/local/bin`), so lands from different worktrees batch without a local
  virtualenv (`#110`, `#107`).
- **Breaking:** replace `workstream-coordinator` and the separate workstream layer
  with a four-level coordination hierarchy (`portfolio-coordinator` ->
  `project-coordinator` -> recursive `epic-queue` -> `ticket-delivery`), shipping
  eight shared skills across Codex, Claude Code, and Antigravity (`#116`).
  `portfolio-coordinator` (`skills/portfolio-coordinator/SKILL.md` and
  `references/portfolio-coordination.md`) is now the single thin front-door agent
  across all of an owner's projects: it accepts requests for any project,
  delegates each project to at most one active `project-coordinator` (supporting
  nested subagents, peer coordinator sessions, and parent-relay or single-project
  fallback without claiming unavailable delegation), maintains a resumable
  portfolio registry, coordinates cross-project dependencies, batches
  `owner-escalation` gates, rolls up on-demand cross-project `status-report`s,
  and supports `handoff`. `project-coordinator`
  (`skills/project-coordinator/SKILL.md` and `references/github-projects.md`)
  coordinates one project (a coherent product, repository, or multi-repo suite
  sharing a tracker or GitHub Project, release cadence, and contributor rules),
  returns out-of-project requests without starting them, audits milestone release
  readiness, and dispatches `epic-coordinator`, `leaf-worker`, and `reviewer`
  roles. Multi-epic initiatives inside a project are modeled as nested epics
  (parent epic -> child sub-epics via native `sub_issues`) under `epic-queue`.
  Updated `AGENTS.snippet.md`, `README.md`, `AGENTS.md`, manifests,
  `scripts/check-plugins.py` (`SKILL_COUNT = 8`), `tests/test_plugin_package.py`,
  and canonical docs.
- Skills: own three-state milestone-based release readiness (empty = untriaged/blocks,
  semver `X.Y.Z` blocks `<= V` and skips `> V`, `Backlog` never blocks; owner-only
  deferral; close milestone `V` after publication) in `owner-escalation`
  (`SKILL.md` and `references/worked-rulings-and-gates.md`) and `ticket-delivery`,
  and document the GitHub milestone CLI adapter (list, create, assign/edit/clear,
  numeric semver release-readiness audit, and close) in
  `skills/ticket-delivery/references/github-workflow.md` (`#114`).
- Skills: add the on-demand, read-only `status-report` skill (`skills/status-report/SKILL.md`
  and `skills/status-report/references/worked-status-report.md`) across Codex, Claude Code,
  and Antigravity, providing a sticky session goal (updated only on explicit owner pivots and
  inherited across handoffs), a live-verified completion percentage with a visible denominator
  and capped partial credit, and a calibrated critical-path ETA separating active execution
  from external or owner waits (`#112`). `handoff`, `workstream-coordinator`, and
  `ticket-delivery` now link `status-report` and carry the sticky goal and denominator across
  handoffs and session snapshots.
- Skills: state explicitly in `ticket-delivery`, `epic-queue` (`coordination.md`),
  `independent-review.md`, `workstream-coordinator`, and `docs/skills.md` that
  operational limits set in a worker's or reviewer's delegation brief apply only to
  the ticket, epic, or review named in that brief—never to other tickets, general
  project rules or contracts, edited repository instructions or tests, or unrelated
  work (`#108`).

## 0.10.0 (2026-12-20)

- The skills now define a workstream: a group of related epics, plus any standalone
  tickets that belong with them, in one or more repositories. Each workstream has exactly
  one workstream coordinator, and a coordinator runs only one workstream. The
  `workstream-coordinator` skill previously told one agent to coordinate across
  independent workstreams. It now reports a request that is unrelated to its
  workstream to the owner and files it on the tracker, without starting it (`#101`).

## 0.9.0 (2026-12-18)

- **Breaking:** agrein is now a plugin only (`#93`). It ships the six skills and the native
  manifests for Codex, Claude Code, and Antigravity, with no Python package, so there is no
  `agrein` command from 0.9.0 on. 0.8.0 is the last `agrein` release on PyPI. Removed: the
  `agrein` CLI and its `coord`, `attach`, `handoff`, `status`, `paths`, `config`, `session`, and
  `hook` commands; the lifecycle hook manifests `hooks.json` and `hooks/hooks.json` (the plugin
  ships no hooks); `agrein.toml`, which is no longer read; and the `topology.sqlite3` state store.
  Coordinator continuity across hosts moved to the optional portula companion (`portula coord`,
  `portula handoff`); agrein's state is not migrated. The handoff skill's automatic low-credit
  section points at portula and keeps the manual procedure. Switch with the guide in
  `docs/switch-guide.md`: release the batons in every repository with agrein 0.8.0, update the
  plugin on each client, then uninstall the CLI. Hosts managed by gardenia are upgraded through
  gardenia, which refreshes the plugin before it removes the CLI.
- Maintenance: `scripts/check` no longer builds or verifies a wheel or sdist. Its dependencies
  are declared in `requirements-check.txt`, which Read the Docs also uses, and `agcoord.toml`
  no longer claims tmpfs. The plugin version is checked to agree across the three manifests,
  and the Sphinx build reads its release from the manifest.
- **Breaking:** remove the launch-tracking and enforcement layer, so agrein works
  standalone with no router (`#90`). Ticket ownership comes from the tracker's assignee,
  and agrein no longer admits, tracks, or restricts delegation. Removed: `agrein pre-plan`
  (delete `[hooks] pre_plan = ["agrein", "pre-plan"]` from the router's configuration);
  `agrein hook pre-tool` and `post-tool`, their entries in `hooks.json` and
  `hooks/hooks.json`, the shell scanner, and subagent role resolution; `agrein epic` and
  `agrein dispatch`; the `session register` options `--parent-session-id`, `--epic`,
  `--ticket`, `--route-id`, `--worker-name`, and `--handoff` with their unique-ownership
  check; the `session-end` release cascade into subagents and dispatch claims; dispatch
  and route state, including reading a router's `routes.sqlite3`; and the `[policy]` and
  `[profiles]` settings. `agrein pre-plan`, `epic`, and `dispatch` exit `1` with a message
  naming the removal, and their `--help` prints that message instead of generic usage;
  an `agrein.toml` that still sets `[policy]` or `[profiles]` is refused (hooks fail
  open) until those tables are deleted. A plugin manifest from an earlier release that
  still calls `agrein hook pre-tool` and `post-tool` on every tool call keeps working:
  both exit `0` with `{}` and touch no configuration or state until the plugin is
  updated.
  `agrein status --json` is now `agrein-status-v2` (no `admitted_dispatches`,
  `historical_dispatches`, or `epics`; sessions carry only host, session ID, role,
  status, and timestamps) and `agrein config show --json` is `agrein-config-v2` (no
  `policy` or `profiles`). Kept: `agrein coord`, `attach`, `handoff`, the baton, and
  `status`; the `session-start` hook (role and baton state) and the Antigravity
  `pre-invocation` injection; and `session-end`, which now releases only that session.
  An existing `topology.sqlite3` needs no migration: the dispatch tables and ownership
  columns are left in place, unread and unwritten. The 0.8.0 `docs/cli.md` describes the
  removed delegation tracking.
- Skills: ticket ownership now comes from the tracker's assignee. A worker reads the
  ticket's assignee before starting and does not start when someone else holds it,
  otherwise it assigns itself; a coordinator assigns the ticket when it dispatches
  a worker, and handoff or parking updates the assignee. Leaf workers and
  reviewers do their task themselves and may use in-process helper subagents
  (Claude Code `Agent`, Codex `spawn_agent`) but not separate CLI agents
  (`claude -p`, `codex exec`, `agy -p`); epic and interior coordinators still
  dispatch the next level. The `ticket-delivery`, `epic-queue`,
  `workstream-coordinator` and `handoff` skills, `docs/skills.md`, the README's
  recommended instruction block, and `AGENTS.snippet.md` say so, no longer claim
  that `agrein hook` or `agrein pre-plan` enforces roles, ownership, delegation,
  or routing, and no longer ask for router metadata (`--meta role=...`, the
  `agroute-route:` prompt token). A router such as `agroute` is mentioned only as
  an optional companion (`#92`).

## 0.8.0 (2026-12-17)

- `agrein hook pre-tool` no longer guesses `leaf-worker` or `reviewer` for a subagent
  it cannot resolve (no bound session, no applicable `AGREIN_ROLE`, no dispatch to bind
  now or on a later call): ad-hoc, unrouted, stale, and ambiguous subagents may delegate
  unless `[policy] require_routed_spawns = true` blocks the spawn. Parallel Claude Code
  and Codex subagents bind to their exact admitted dispatch by the
  `agroute-route: route-<id>` token in their own initial prompt, so coordinators should
  include that token in every routed native subagent prompt; the matched role still
  applies when the session cannot be registered. A transcript whose file or immediate
  directory is a symlink, that is not a regular file, that is unreadable, or that is foreign
  binds nothing, while symlinked parent directories such as `~/.claude` or `~/.codex` are
  followed. A tokenless `Agent` / `spawn_agent` call no longer takes
  or releases a routed dispatch outside `require_routed_spawns` (`#69`).
- Fix a race when several processes initialize the same state directory at once:
  a read that started before the lock files existed could fail with `store belongs
  to another project` or `refusing unrelated existing directory`, or query a
  database whose schema was not committed yet. Such a read now reruns under the
  shared lock; read-only commands still create no directories or lock files (`#80`).
- Run `agrein coord` / `agrein attach` inside a required, isolated tmux server
  (`tmux -L agrein-<hash>` with an atomically written `<state-root>/tmux.conf`;
  never your own tmux server or `~/.tmux.conf`) and fail closed when `tmux` is
  not on `PATH`. The internal `agrein _coord-run` loop launches every host
  directly in one pane, relaunches the successor there after a handoff (attached
  or detached), and exits `0` on `/exit` or `--release` so the terminal returns
  to the shell instead of Claude Code's background-agent picker. Each session
  gets its caller's environment through a private `0600` file, so values such as
  API keys are never passed as tmux arguments, and runs its loop with
  `python -P`, so modules in the repository are not imported (`#77`).
- Show a live top status bar (`[agrein coord] <repo> · ws:<workstream> ·
  gen:<N> · <host>`, `detach: Ctrl+] d`) with the non-colliding `Ctrl+]` prefix;
  name Claude sessions `agrein coord (<workstream> · gen <N>)` via `-n`; and add
  managed baton metadata to `agrein hook session-start`, emitted as a visible
  `systemMessage` for Claude Code (`#77`).
- **Breaking:** remove `claude --bg` / `claude attach` launching: the
  `--claude-bg` / `--claude-interactive` flags and the `[coord]
  claude_launch_mode` key are gone (the key is now rejected as unknown).
  `--pre-create` no longer pre-starts Claude (`pre_created = false`). New batons
  record `launch_mode = "tmux"`, and existing `topology.sqlite3` baton tables are
  migrated in place on the next write. `agrein attach --json` now reports the tmux
  attach command as `argv` / `command` and the host command as `host_argv` /
  `host_command`. `agrein attach --print-command` now prints the
  `tmux -L ... attach-session -t =...` command instead of the bare host command,
  and `agrein coord --no-attach` now starts the host TUI, detached in tmux.
  Targets tmux 3.4+ (tested on 3.4 only); `extended-keys-format csi-u` exists only in tmux 3.5+
  and is set with `-q`, so 3.4 skips it (`#77`).
- Serialize coordinator session starts on a private `0600`
  `<state-root>/coord-start.lock` (symlinks are refused) and wait at most 20
  seconds for it before failing with an error that names the lock. Attaching to
  a session that is already running does not take the lock (`#79`).

## 0.7.0 (2026-12-15)

- Add Layer 2 cross-host runtime lifecycle hooks (`agrein hook {session-start,
  pre-tool,post-tool,pre-invocation,stop,session-end} [--host {agy,claude,codex}]`
  in `src/agrein/hooks.py` and `src/agrein/cli.py`) with fail-open I/O handling,
  compaction-surviving `SessionStart` / `PreInvocation` context injection, hard
  `PreToolUse` non-delegation and optional `[policy] require_routed_spawns`
  blocking, `PostToolUse` child session binding and termination release, and
  `SessionEnd` lock release (`#60`).
- Ship native plugin hook manifests (`hooks.json` for Antigravity and
  `hooks/hooks.json` for Claude Code and Codex) validated by
  `scripts/check-plugins.py`, `scripts/verify-wheel.py`, and
  `tests/test_plugin_package.py` (`#60`).
- Update documentation (`README.md`, `docs/index.md`, `docs/cli.md`,
  `docs/quickstart.md`, `docs/skills.md`, `docs/contributing.md`) and
  structured `--meta role=...` skill guidance (`workstream-coordinator`,
  `epic-queue`, `ticket-delivery`), replacing repetitive warning prose
  superseded by mechanical enforcement (`#60`).
- Harden `ANTIGRAVITY_LS_ADDRESS` validation in `_validate_ls_address` so
  unmatched IPv6 brackets fail closed with `AgReinError` instead of an uncaught
  `ValueError`, and pass `agy` interactive prompts via `-i=<prompt>` so exact
  `-h` / `--help` prompts cannot trigger `agy` help output (`#73`).
- Add opt-in single-baton coordinator launcher (`agrein coord`), attach/switch
  loop (`agrein attach`), and atomic cross-host handoff CLI (`agrein handoff`
  with `--check`, `--to`, `--auto`, `--release`, `--pre-create`, and
  `--expected-generation` CAS), backed by `coordinator_baton` and append-only
  `coordinator_handoffs` tables in `topology.sqlite3` (exposed additively as
  `coordinator_batons` in `agrein status [--json]`), strictly validated
  `[coord]` settings in `agrein.toml`, optional zero-hard-dependency `agroute`
  quota evaluation (`agroute-usage-snapshot-v1`) with hysteresis and cooldown,
  and an automatic low-credit coordinator handoff section plus progressive
  reference (`skills/handoff/references/automatic-handoff.md`) under the
  existing `handoff` skill (`#66`).
- Clarify `handoff` mode wording (detach field list, owner wording mapping,
  explicit ask-once options, and unsafe-midway session-bound warning offering
  **finish** mode) and align the worked-handoff closing message, `agc run`
  rerun example, and finish-mode ticket comments (`#70`).
- Add a **detach** mode to the `handoff` skill and make it the default when the
  owner names no mode: external jobs keep running, the session stops tracking
  them, each owning ticket records how to follow up, and the handoff ends at once.
  **finish** (track and report) and **stop** (cancel this session's work) remain
  available on request; the skill now asks first only when the wording is unclear
  about cancelling work or when stopping midway is unsafe (`#63`).
- Make the wheel and sdist verifier use canonical temporary paths, so
  `scripts/check` passes when `TMPDIR` traverses a symlink (such as a tmpfs link
  or macOS `/var/folders`) without weakening `agrein`'s symlink refusal (`#65`).
- Serialize pre-plan router reads with topology writes. Preserve microseconds
  and retain claims when an older or equal-time snapshot omits a live route.
  Reject symlinks in Git roots, linked-worktree metadata paths, and Git directory
  overrides. Accept nullable decision IDs on switched routes (`#59`).
- Serialize first-use state claiming and reject symlinked ancestors or unrelated
  identity files. Preserve terminal leaf/reviewer roles, canonicalize origin issue
  references, require registered single-ticket exceptions and owned coordinator
  epics, and validate topology-bearing hook inputs (`#59`).
- Reconcile admitted dispatches with router decisions and terminal events, preserve
  independent handoffs during replacement, add explicit `agrein dispatch release`,
  correlate child binding with its parent, verify epic registration actors, and read
  status in one SQLite snapshot (`#59`).
- Include contributor instructions in source distributions and verify all tracked
  package files, wheel metadata, and the full suite from the unpacked archive (`#59`).
- Ship the stdlib-only `agrein` Python 3.11+ CLI package (`src/agrein/`, console
  script `agrein`) alongside the shared six-skill plugin, lifting the
  no-runtime-package guardrail while keeping zero duplicate host skill copies
  (`#59`).
- Add worktree-shared durable SQLite topology state (`<git-common-dir>/agrein/topology.sqlite3`
  with project identity verification and `--state-dir` / `AGREIN_STATE_DIR`
  overrides), optional strictly validated `agrein.toml` configuration, and
  management commands (`agrein paths`, `agrein config show`, `agrein session`,
  `agrein epic`, `agrein status`) (`#59`).
- Add Layer 1 `agrein pre-plan` admission enforcement consuming
  `agroute-pre-plan-v1` JSON on stdin to fail closed on recursive leaf/reviewer
  delegation, multi-ticket epic-coordinator skips/bypasses, duplicate active
  ticket/epic ownership, and role profile mismatches, plus wheel/sdist
  clean-venv verification (`scripts/verify-wheel.py`) in `scripts/check` (`#59`).

## 0.6.0 (2026-12-11)

- Default top-level implementation intake to `workstream-coordinator` through the
  project instructions, from the first ordinary request through later arrivals.
  Preserve explicit workflows and inline exceptions; require delegation briefs
  to name each worker’s role and owning ticket or epic, with leaf execution and
  nested epic coordination following the assignment (`#54`).

## 0.5.0 (2026-12-11)

- Make shared skill workflows forge-neutral through configured tracker hierarchy,
  review gates, and closure conventions. Retain GitHub command adapters and
  expose generic DAG records and worker briefs to every forge (`#49`).

- Add the shared `workstream-coordinator` skill for reconciling active work,
  triaging new requests, balancing capacity and dependencies, and dispatching
  standalone tickets or epic sub-coordinators. GitHub Projects guidance covers
  issue-linked intake and recovery, while the core lifecycle follows the
  repository's tracker conventions (`#47`).
- Expand shared skill discovery to six skills across Codex, Claude Code, and
  Antigravity; scope `epic-queue` to work within an epic and document the new
  cross-workstream trigger and invocation.

## 0.4.0 (2026-12-07)

- Require top-level sessions on subagent-capable hosts to delegate non-trivial
  implementation, bug-fix, and independent-review tickets—including single
  tickets and cross-repo work, not only multi-ticket epics—to dedicated workers
  while keeping read-only questions, ticket maintenance, owner escalations, and
  explicit single-session/no-subagent fallback bounded (`#42`).
- Distinguish assigned leaf-ticket workers (direct end-to-end execution without
  recursive delegation, handing back ready PRs for required independent review)
  from subagents assigned an epic or interior multi-ticket node (acting as
  `epic-queue` sub-coordinators that wire sub-issues, derive the child DAG,
  delegate ready frontier subtickets, and escalate unsettled rulings upward),
  and enforce byte-for-byte alignment between `AGENTS.md`'s managed
  `<!-- agrein:begin -->` block and `AGENTS.snippet.md` (`#42`).

## 0.3.0 (2026-12-05)

- Add the `handoff` skill: when the owner asks to hand off, wrap up, or pass
  unfinished work to another agent, inventory in-flight work, let it finish
  under tracking or stop it as the owner chooses, write the full state on each
  owning ticket, give a short successor prompt, and keep reporting results until
  the session ends. agrein now ships five skills (`#38`).
- An independent review checks a requirement met only by instructions an agent
  reads (skill and reference prose), with no behavior a test can exercise,
  against the passage that states it instead of asking for a test; anything a
  test can exercise still needs a failing test (`#38`).

## 0.2.2 (2026-12-03)

- An independent review needs a fresh session that neither wrote nor directed the
  change; a different model is now optional instead of expected where available
  (`#34`).

## 0.2.1 (2026-12-02)

- Define the independent review `ticket-delivery` requires before landing: when
  it is required (design, contract, data-format, or algorithm changes, large
  production diffs, or an explicit request), who may give it (a fresh session that
  neither wrote nor directed the change, on a different model where available),
  what the reviewer receives and checks (each requirement maps to a test that
  fails without the change), how the verdict is recorded on the PR, and what
  "approved" means for landing. `epic-queue` worker briefs and `owner-escalation`'s
  approval matrix now follow it; the matrix no longer cites an undefined review
  gate (`#30`).

## 0.2.0 (2026-12-01)

- Declare Gardenia companion tools with the unified `tools` list and refresh
  the managed contributor instructions (`#26`).

- Add `agcoord.toml` repository defaults, migrate `gardenia.toml` to
  `[params.gardenia]`, and refresh the managed `AGENTS.md` blocks (`#24`).
- Ship the concise trigger-only `AGENTS.md` instruction as a canonical root
  `AGENTS.snippet.md`; the quickstart includes it directly, tests keep it
  byte-identical to the `README.md` snippet, and the strict Antigravity payload
  check validates it alongside the skills (`#20`).
- Add pre-dispatch bug-burst root-cause clustering to `bug-investigation` and
  `epic-queue`: when several bug or regression tickets arrive together, run a
  bounded failure-signature and code-path cause check before fanning out workers,
  grouping shared-cause symptoms under one root-cause fix and linking recurrences
  instead of dispatching parallel symptom patches (`#19`).
- Compact the `ticket-delivery`, `epic-queue`, `bug-investigation`, and
  `owner-escalation` workflow prose while preserving every rule and link, and
  test the cross-skill hand-off link graph and reference reachability (`#19`).

## 0.1.1 (2026-11-22)

- Update `epic-queue` and its GitHub sub-issue reference to derive explicit
  dependency DAGs from contract, code, and state prerequisites (separating hard
  contract dependencies from mergeable shared-file overlaps), run downstream
  read-only feasibility probes and contract derivations upfront in parallel
  against `main`, dispatch every ready interior or leaf frontier node, and
  recompute the frontier with `git merge-base --is-ancestor` checks whenever
  `main` advances (`#7`).
- Onboard `gardenia` managed `AGENTS.md` workflow block and `gardenia.toml`
  repository profile while preserving `agrein`-specific plugin contracts
  outside the managed markers (`#5`).

## 0.1.0 (2026-11-16)

- Initial MIT release of agrein (ag + rein, *“a grain”*) for Codex, Claude Code,
  and Antigravity using shared Agent Skills discovery.
- Add `ticket-delivery` for single-ticket issue tracking, isolated worktrees,
  complete-log behavioral verification, squash-safe `git cherry` cleanup, and
  concise completion handoffs.
- Add `epic-queue` for native GitHub sub-issues, upfront queue triage, sequential
  foreground rulings vs. parallel isolated subagent workers, and delta-only
  handbacks.
- Add `bug-investigation` for evidence-first reproduction, general problem-class
  diagnosis, `origin/main` verification of pre-existing failures, producer fixes,
  and failing behavioral regression tests.
- Add `owner-escalation` for standalone concrete before/after rulings, explicit
  per-operation live approval gates, and four-section decision handoffs.
- Add contributor packaging tests, read-only native validation, and Sphinx docs.
