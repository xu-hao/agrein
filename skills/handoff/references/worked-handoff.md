# Worked handoff

A session in this repository is working on `#41 — check skill links in the
Antigravity payload` and `#57 — fix the intermittent documentation build
timeout`. The owner writes: "hand off, let the running checks finish."

## 1. Inventory

| Item | Ticket | Identifier | Output | Expected finish |
| --- | --- | --- | --- | --- |
| Full gate on the PR head | #41 | job `check-7f3a` | `/var/tmp/agrein-41-scratch/check.log` | about 10 min |
| Timing run of the documentation build | #57 | job `check-90c1` | `/var/tmp/agrein-57-scratch/docs-timing.log` | queued, about 5 min |
| Pull request | #41 | PR #63, head `4e1b2c9` | — | waits for the gate |
| Question to the documentation theme's maintainers | #57 | issue comment, 14:05 UTC | that issue's thread | unknown |

The worktrees `/var/tmp/agrein-41-wt` and `/var/tmp/agrein-57-wt` stay; the
successor needs both.

## 2. Ticket comment (finish mode, on #41)

```markdown
## Handoff — 2026-03-02 15:10 UTC

### State
- PR #63, branch `issue-41-payload-links`, head `4e1b2c9` (main + 2 commits).
  Worktree `/var/tmp/agrein-41-wt`, environment `/var/tmp/agrein-41-venv`,
  logs `/var/tmp/agrein-41-scratch/`.

### Findings
- Packaging tests passed on `4e1b2c9` (job `check-51d2`).
- Verified: the strict payload check now fails on a broken skill link (the new
  test fails on main and passes on `4e1b2c9`).
- Inferred, not verified: the Codex manifest needs no change; no test covers it.

### In flight
- Full gate `check-7f3a` on `4e1b2c9`, running since 15:02 UTC; result in
  `/var/tmp/agrein-41-scratch/check.log`.

### Next steps
1. If `check-7f3a` passes: `agc land 63 --no-overflow --label "agrein-41-land"`
   with the claims in `docs/contributing.md`.
2. If it fails: read the log, reproduce on `4e1b2c9`, and fix on the branch.

### Context
- The owner approved landing #63 once the gate passes. That approval does not
  cover the release that ships it.
```

#57 gets its own comment in the same shape, naming the timing run and the open
question to the theme's maintainers.

## 3. Successor prompt

```text
Take over #41 (PR #63) and #57. Read the latest handoff comment on each first.
#41: land PR #63 when job check-7f3a passes. #57: read the timing run
(job check-90c1), name the cause, then fix it.
Follow AGENTS.md; land only through `agc land`; ask the owner before any release.
```

## 4. Result update (finish mode, later)

When `check-7f3a` passes, the session still running appends to #41:

```markdown
Update 15:14 UTC: full gate `check-7f3a` passed on `4e1b2c9`. Next step 1 applies.
```

It tells the owner in one line, and reports that the timing run `check-90c1` is
still queued and where the successor will read its log.

## 5. Stop mode

The owner writes instead: "hand off and stop everything now." The session
cancels only its own jobs and records each one on its owning ticket.

On #41:

```markdown
### Stopped
- Full gate `check-7f3a` on `4e1b2c9`: cancelled after 6 of about 10 minutes;
  nothing was published. Rerun: `agc run --no-overflow --label "agrein-41-check"
  -- ./scripts/check` with the claims in `docs/contributing.md`.
```

On #57:

```markdown
### Stopped
- Timing run `check-90c1`: cancelled while queued; it never started and left no
  partial effects. Rerun: `agc run --no-overflow --label "agrein-57-docs-timing"
  -- python -m sphinx -W -b html docs /var/tmp/agrein-57-scratch/html`.
```

A release upload in progress would not be cancelled blindly: stopping it midway
could leave a version half published, so the session tells the owner and waits
for confirmation.
