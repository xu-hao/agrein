# Worked handoff

A session is working on `#41 — move the job runner to the new queue client` and
`#57 — fix the intermittent export timeout`. The owner writes: "hand off, let the
running checks finish."

## 1. Inventory

| Item | Ticket | Identifier | Output | Expected finish |
| --- | --- | --- | --- | --- |
| Full check of the PR head | #41 | job `check-7f3a` | job log, `/var/tmp/proj-41-logs/check.log` | about 40 min |
| Timing probe of the slow case | #57 | job `check-90c1` | `/var/tmp/proj-57-logs/probe.log` | queued, about 20 min |
| Pull request | #41 | PR #63, head `4e1b2c9` | — | waits for the check |
| Reply from the team owning the export service | #57 | message sent 14:05 UTC | ticket thread | unknown |

Worktrees `/var/tmp/proj-41` and `/var/tmp/proj-57` stay; the successor needs both.

## 2. Ticket comment (finish mode, on #41)

```markdown
## Handoff — 2026-03-02 15:10 UTC

### State
- PR #63, branch `issue-41-queue-client`, head `4e1b2c9` (main + 2 commits).
  Worktree `/var/tmp/proj-41`, environment `/var/tmp/proj-41-venv`,
  logs `/var/tmp/proj-41-logs/`.

### Findings
- Unit and integration suites passed on `4e1b2c9` (jobs `check-51d2`, `check-51d3`).
- Verified: the old client is no longer imported (`check-51d3` log, import audit).
- Inferred, not verified: retry timing is unchanged; no test covers it yet.

### In flight
- Full check `check-7f3a` on `4e1b2c9`, running since 14:30 UTC; result in its job log.

### Next steps
1. If `check-7f3a` passes: `ci land 63 --label "land #41"`.
2. If it fails: read the job log, reproduce on `4e1b2c9`, fix on the branch.

### Context
- The owner approved landing #63 once checks pass. That approval does not cover
  the release that ships it.
```

## 3. Successor prompt

```text
Take over #41 (PR #63) and #57. Read the latest handoff comment on each first.
#41: land PR #63 when job check-7f3a passes. #57: read the timing probe
(job check-90c1), name the cause, then fix it.
Follow the repository's contributor instructions; land only through its landing
command; ask the owner before any release.
```

## 4. Result update (finish mode, later)

When `check-7f3a` passes, the session still running appends to #41:

```markdown
Update 15:48 UTC: full check `check-7f3a` passed on `4e1b2c9`. Next step 1 applies.
```

It tells the owner in one line, then reports that the probe `check-90c1` is
still queued and that its log is where the successor will read it.

## 5. Stop mode (on #57)

The owner writes instead: "hand off and stop everything now." The session
cancels its own jobs only and records each one:

```markdown
### Stopped
- Timing probe `check-90c1`: cancelled while queued; it never started, so it
  left no partial effects. Rerun:
  `ci run --label "57 timing probe" -- pytest -q tests/test_export.py::test_large_export --durations=0`
- Full check `check-7f3a` (#41): cancelled after 25 of 40 minutes; nothing was
  published. Rerun: `ci run --label "41 full check" -- ./scripts/check`
```

A database migration running at the time would not be cancelled blindly: past
its point of no return, stopping could leave the schema half applied, so the
session tells the owner and waits for confirmation.
