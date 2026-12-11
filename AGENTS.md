# Contributing to xu-hao/agrein

- This repository is a pure six-skill, three-host plugin. Preserve shared `skills/`
  discovery across Codex, Claude Code, and Antigravity; do not add a Python runtime
  package or duplicate host-specific skill copies.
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
<!-- gardenia:end -->

<!-- agrein:begin -->
Use workstream-coordinator for cross-workstream intake and prioritization; use
ticket-delivery before changes, epic-queue within an epic, bug-investigation for
defects, owner-escalation for unsettled rulings and live approvals, and handoff
when asked to wrap up. Where subagents exist, top-level sessions delegate
non-trivial implementation, bug-fix, and review tickets (single, cross-repo, or
epic) to dedicated workers; keep read-only questions, ticket upkeep, owner
escalations, and explicit single-session/no-subagent fallback inline. Leaf
workers execute directly; epic/interior subagents coordinate via epic-queue.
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
