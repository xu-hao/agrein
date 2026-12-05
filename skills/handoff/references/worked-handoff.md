# Worked handoff

A session in this repository is working on `#41 — check skill links in the
Antigravity payload` and `#57 — fix the intermittent documentation build
timeout`. The owner writes: "hand off, let the running work finish."

## 1. Inventory

| Item | Ticket | Identifier | Output | Expected finish |
| --- | --- | --- | --- | --- |
| Landing request for PR #63 (gate, then merge) | #41 | job `land-7f3a`, head `4e1b2c9` | `/var/tmp/agrein-41-scratch/land.log` | about 10 min |
| Timing run of the documentation build | #57 | job `check-90c1` | `/var/tmp/agrein-57-scratch/docs-timing.log` | queued, about 5 min |
| Question to the documentation theme's maintainers | #57 | comment on their issue tracker, 14:05 UTC | that thread | unknown |

The worktrees `/var/tmp/agrein-41-wt` and `/var/tmp/agrein-57-wt` stay; the
successor needs both.

## 2. Ticket comments (finish mode)

On #41:

````markdown
## Handoff — 2026-03-02 15:10 UTC

### State
- PR #63, branch `issue-41-payload-links`, head `4e1b2c9` (main + 2 commits).
  Worktree `/var/tmp/agrein-41-wt`, environment `/var/tmp/agrein-41-venv`,
  logs `/var/tmp/agrein-41-scratch/`.

### Findings
- Verified: the strict payload check now fails on a broken skill link; the new
  test fails on main and passes on `4e1b2c9` (job `check-51d2`).
- Inferred, not verified: the Codex manifest needs no change; no test covers it.

### In flight
- Landing request `land-7f3a` for PR #63 on `4e1b2c9`, admitted 15:02 UTC. It
  runs the gate and merges only if the gate passes; output in
  `/var/tmp/agrein-41-scratch/land.log`.

### Next steps
1. If `land-7f3a` merged: confirm the commit is on `origin/main` and #41 is
   closed, then remove the #41 worktree, branch, environment, and scratch.
2. If its gate failed: read the log, reproduce on `4e1b2c9`, fix on the branch,
   and submit the landing again:

   ```sh
   PATH="/var/tmp/agrein-41-venv/bin:$PATH" agc land 63 --no-overflow \
     --label "agrein-41-land" --resource cpu=2 --resource memory=4294967296 \
     --resource tmpfs=2147483648 --resource tmpfs_inodes=131072 -- ./scripts/check
   ```

### Context
- The owner ruled on #41 that skill links must resolve inside the payload, not
  against the repository. Publishing a release that ships #63 needs its own
  approval.
````

On #57:

````markdown
## Handoff — 2026-03-02 15:10 UTC

### State
- No PR yet. Branch `issue-57-docs-timeout`, head `9c3d1e0` (main + 1 commit
  that adds timing output, not a fix). Worktree `/var/tmp/agrein-57-wt`,
  environment `/var/tmp/agrein-57-venv`, logs `/var/tmp/agrein-57-scratch/`.

### Findings
- Verified: the documentation build timed out in 2 of 20 gate runs this week
  (jobs `check-4410` and `check-4467`), both while the theme loaded remote
  resources.
- Inferred, not verified: the remote load, not Sphinx itself, causes the
  timeout.

### In flight
- Timing run `check-90c1` on `9c3d1e0`, queued at 15:05 UTC; output in
  `/var/tmp/agrein-57-scratch/docs-timing.log`.

### Blocked
- Whether the theme can build without remote resources: asked on the theme's
  issue tracker at 14:05 UTC, no reply yet.

### Next steps
1. Read `docs-timing.log` and name the cause before changing anything.
2. Write a check that fails with the timeout, then fix the cause on the branch.

### Context
- No owner decisions or approvals affect #57.
````

## 3. Successor prompt

```text
Take over #41 (PR #63) and #57. Read the latest handoff comment on each first.
#41: when landing request land-7f3a finishes, verify the merge and clean up, or
fix and resubmit if its gate failed. #57: read the timing run (job check-90c1),
name the cause, then fix it.
Follow AGENTS.md; land only through `agc land`; ask the owner before any release.
```

## 4. Result update (finish mode, later)

When `land-7f3a` finishes, the session still running appends to #41:

```markdown
Update 15:14 UTC: `land-7f3a` passed its gate and merged PR #63 as `b81f0d2`;
#41 is closed. Next step 1 applies.
```

It tells the owner in one line, and reports that the timing run `check-90c1` is
still queued and where the successor will read its log.

## 5. Stop mode

The owner writes instead: "hand off and stop everything now." The session
cancels only its own jobs and records each one on its owning ticket.

On #41:

````markdown
### Stopped
- Landing request `land-7f3a` for PR #63 on `4e1b2c9`: cancelled during its
  gate after 6 of about 10 minutes; nothing was merged. Resume:

  ```sh
  PATH="/var/tmp/agrein-41-venv/bin:$PATH" agc land 63 --no-overflow \
    --label "agrein-41-land" --resource cpu=2 --resource memory=4294967296 \
    --resource tmpfs=2147483648 --resource tmpfs_inodes=131072 -- ./scripts/check
  ```
````

On #57:

````markdown
### Stopped
- Timing run `check-90c1`: cancelled while queued; it never started and left no
  partial effects. Rerun from `/var/tmp/agrein-57-wt`:

  ```sh
  PATH="/var/tmp/agrein-57-venv/bin:$PATH" agc run --no-overflow \
    --label "agrein-57-docs-timing" --resource cpu=2 --resource memory=4294967296 \
    --resource tmpfs=2147483648 --resource tmpfs_inodes=131072 \
    -- python -m sphinx -W -b html docs /var/tmp/agrein-57-scratch/html
  ```
````

A release upload in progress would not be cancelled blindly: stopping it midway
could leave a version half published, so the session tells the owner and waits
for confirmation.
