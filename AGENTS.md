# Contributing to xu-hao/agrein

- This repository is a plugin only: the shared seven-skill, three-host plugin (`skills/`)
  and its native manifests. It has no Python package and no CLI; the coordinator runtime
  moved to the optional portula companion. Preserve shared `skills/` discovery across Codex,
  Claude Code, and Antigravity without duplicate host-specific skill copies.
- Keep all skill files, docs, examples, issues, and PRs self-contained to `xu-hao/agrein`
  unless explicitly documenting optional companion tools. Verify observable packaging and
  failure behavior in `tests/test_plugin_package.py` and `scripts/check-plugins.py`, not
  prose phrase matches.

<!-- gardenia:begin -->
- File an issue (`#N — one sentence describing the work`) for each code, test, docs, or packaging
  change; work in an issue-named `/var/tmp` worktree from `origin/main`, keep the primary checkout
  read-only, and keep check logs complete (never truncated).
- Verify behavior at public boundaries with focused tests (bug fixes start with a failing one) and
  add canonical docs plus a `CHANGELOG.md` entry for user-facing changes. Tests stop and remove all
  they create and never touch `~/.codex`, `~/.claude`, `~/.gemini`, `~/.config`, or `~/.local`.
- Docs-only changes (every path `README.md`, `CHANGELOG.md`, `AGENTS.md`, Markdown in `docs/`, or
  a `docs/assets/` `.png`/`.svg` with provenance in `docs/assets/README.md`) skip tests and the
  gate; verify the PR file list and diff, then merge via the forge.
- Gate and land only through `agc run` / `agc land <pr>`.
- Never put private project names, machine-local paths, or other repositories' issue links in
  tracked files, commits, or pull requests.
- PyPI uploads and live host or production changes need explicit owner approval per operation.
- Start a release only when every open issue except the release's own carries the `later` label.
<!-- gardenia:end -->

<!-- agrein:begin -->
Default top-level implementation intake, first and later requests, to
workstream-coordinator; honor explicit workflows. Use ticket-delivery before
changes, epic-queue within epics, bug-investigation for defects, owner-escalation
for rulings/live approvals, status-report for status/ETA, and handoff to wrap up.
Delegate non-trivial implementation, bug-fix, and review tickets where subagents
exist; keep read-only checks, ticket upkeep, owner escalations, and single-session
fallback inline. Briefs name role and ticket or epic. A ticket belongs to its
tracker assignee: don't start one held by someone else, assign yourself first,
and update it on handoff or parking. Leaf workers and reviewers work directly
(in-process helpers fine, no CLI agents); epic/interior coordinators dispatch.
<!-- agrein:end -->

<!-- agroute:begin -->
Before delegating an authorized task to a worker, invoke the installed `agroute` and `howhard` skills to inspect live
quota, select an eligible route, and honor `needs_review` and the native or cross-agent execution plan; report
unavailable routing or exhausted quota instead of bypassing them. Afterward, record the truthful outcome and measured
usage in `howhard` memory. Assigned leaf workers execute their task directly, without recursive delegation.
<!-- agroute:end -->

<!-- agcoord:begin -->
When running checks or landing pull requests, follow the installed `agcoord` skill: pass a
short plain-English `--label` and integer byte resource claims with `agc run`, and keep
heavy checks portable for overflow unless they are host-bound. Where `agc repo-config` reports
repository defaults (`agcoord.toml` or `[tool.agcoord]`), let them supply claims and the
`full` or `land` gate command, and pass only what you need to change. Use one `agc land` request
for gate and publication. Never run `agc` recursively inside an admitted job or merge a
pull request directly.
<!-- agcoord:end -->
