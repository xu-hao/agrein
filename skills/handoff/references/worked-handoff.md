# Worked handoff

This GitHub example uses this repository’s issue and pull request conventions.
For another tracker, use its stable ticket references and configured review gate.
Worked paths and shell snippets below use POSIX `/var/tmp/...` and `sh` syntax;
on native Windows, use `%TEMP%\...` (`$env:TEMP\...` in PowerShell, `Scripts`
instead of `bin`, and `Remove-Item -Recurse -Force` instead of `rm -rf`).

A session in this repository is working on `#41 — check skill links in the
Antigravity payload` and `#57 — fix the intermittent documentation build
timeout`. The owner writes: "hand off." No mode is named, so the session uses
**detach**, the default, without asking. Sections 1 to 4 show that handoff;
sections 5 and 6 show what changes in **finish** and **stop** mode.

## 1. Inventory

| Item | Ticket | Identifier | Output | Expected finish |
| --- | --- | --- | --- | --- |
| Landing request for PR #63 (gate, then merge) | #41 | job `land-7f3a`, head `4e1b2c9` | `agc log land-7f3a` | about 10 min |
| Timing run of the documentation build | #57 | job `check-90c1` | `agc log check-90c1` | queued, about 5 min |
| Question to the owner: may the docs drop the theme's remote resources? | #57 | comment on #57, 14:05 UTC | replies on #57 | unknown |
| Worktree and environment | #41 | `/var/tmp/agrein-41-wt`, `/var/tmp/agrein-41-venv` | logs in `/var/tmp/agrein-41-scratch/` | kept for the successor |
| Worktree and environment | #57 | `/var/tmp/agrein-57-wt`, `/var/tmp/agrein-57-venv` | logs in `/var/tmp/agrein-57-scratch/` | kept for the successor |

Both jobs were submitted with `--detach`, so they belong to the `agc` queue and
survive the end of this session. The session also has two local `agc wait`
clients watching them; ending those does not cancel the jobs. If any in-session
workers were active on a provider-internal board, **detach** mode leaves the
internal board quiet (posting no handoff notices or wakeups) and records their
branch, PR, worktree, and external-job state on the owning tickets above
without citing internal board sequence IDs, subagent handles, or
provider-private scratch paths.

## 2. Ticket comments (detach mode, the default)

On #41:

````markdown
## Handoff — 2026-03-02 15:10 UTC

### State
- PR #63, branch `issue-41-payload-links`, head `4e1b2c9` (main + 2 commits).
  Worktree `/var/tmp/agrein-41-wt`, environment `/var/tmp/agrein-41-venv`,
  logs `/var/tmp/agrein-41-scratch/`.

### Sticky goal and denominator
- Sticky session goal: ship `#41 — check skill links in the Antigravity
  payload` and `#57 — fix the intermittent documentation build timeout` through
  landing on `origin/main` (no owner pivots).
- Completion denominator: 2 equal ticket units (`#41`, `#57`); 100% done means
  both are merged on `origin/main`, closed, and cleaned up.

### Findings
- Verified: the strict payload check now fails on a broken skill link; the new
  test fails on main and passes on `4e1b2c9` (job `check-51d2`).
- Inferred, not verified: the Codex manifest needs no change; no test covers it.

### In flight (detached: still running, no longer tracked by this session)
- Landing request `land-7f3a` for PR #63 on `4e1b2c9`, admitted 15:02 UTC,
  expected to finish about 15:12 UTC. It runs the gate and merges only if the
  gate passes. Follow up:

  ```sh
  agc wait land-7f3a   # blocks until it ends; exits with the job's result
  agc log land-7f3a    # complete output
  ```

### Next steps
1. Run the follow-up commands above. If `land-7f3a` merged PR #63, verify, then
   clean up from the primary checkout:

   ```sh
   git fetch origin
   gh pr view 63 --json state,mergeCommit         # MERGED
   gh issue view 41 --json state                  # CLOSED
   git -C /var/tmp/agrein-41-wt status --porcelain  # must print nothing
   git cherry origin/main issue-41-payload-links  # every line must start with -
   ```

   Stop if any check fails. Otherwise post the last lines of
   `agc log land-7f3a` on #41 as evidence, then remove only this ticket's
   resources:

   ```sh
   git worktree remove /var/tmp/agrein-41-wt
   git branch -D issue-41-payload-links
   rm -rf /var/tmp/agrein-41-venv /var/tmp/agrein-41-scratch
   ```
2. If its gate failed: read the log, reproduce on `4e1b2c9`, fix on the branch,
   and submit the landing again:

   ```sh
   cd /var/tmp/agrein-41-wt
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

### Sticky goal and denominator
- Sticky session goal: ship `#41 — check skill links in the Antigravity
  payload` and `#57 — fix the intermittent documentation build timeout` through
  landing on `origin/main` (no owner pivots).
- Completion denominator: 2 equal ticket units (`#41`, `#57`); 100% done means
  both are merged on `origin/main`, closed, and cleaned up.

### Findings
- Verified: the documentation build timed out in 2 of 20 gate runs this week
  (jobs `check-4410` and `check-4467`), both while the theme loaded remote
  resources.
- Inferred, not verified: the remote load, not Sphinx itself, causes the
  timeout.

### In flight (detached: still queued, no longer tracked by this session)
- Timing run `check-90c1` on `9c3d1e0`, queued at 15:05 UTC, expected to take
  about 5 min once it starts. Follow up: `agc wait check-90c1`, then
  `agc log check-90c1`.

### Blocked
- Whether the docs may drop the theme's remote resources: asked the owner in
  the 14:05 UTC comment on this ticket, no reply yet. The fix depends on it.

### Next steps
1. Read `agc log check-90c1` and name the cause before changing anything.
2. Once the owner answers, write a check that fails with the timeout, then fix
   the cause on the branch in `/var/tmp/agrein-57-wt`.

### Context
- The owner has not yet ruled on the question under Blocked; no approval
  covers #57.
````

With both comments posted, the session clears its own assignment on #41 and #57
(`gh issue edit 41 --remove-assignee @me`, and the same for 57), so the successor
claims each ticket after reading its comment.

## 3. Successor prompt

```text
Take over xu-hao/agrein#41 (PR #63, handoff comment: https://github.com/xu-hao/agrein/issues/41#issuecomment-1000001) and xu-hao/agrein#57 (handoff comment: https://github.com/xu-hao/agrein/issues/57#issuecomment-1000002). Read the latest handoff comment on each first.
Sticky goal: ship #41 and #57 through landing on origin/main (denominator: 2 equal ticket units; no pivots).
Two jobs are still running and nobody is watching them.
#41: check landing request land-7f3a (`agc wait land-7f3a`), then verify the
merge and clean up from /var/tmp/agrein-41-wt, or fix and resubmit if its gate failed.
#57: read the timing run (`agc log check-90c1`), name the cause, then fix it in
/var/tmp/agrein-57-wt once the owner answers the question on #57.
Follow AGENTS.md; land only through `agc land`; ask the owner before any release.
```

## 4. Ending the session (detach mode)

The session ends its two local `agc wait` clients, leaves `land-7f3a`,
`check-90c1`, and any provider-internal board quiet (posting no internal board
summary or wrap-up note), and closes the handoff at once with plain
copy-pasteable URLs and paths (no `[label](target)` Markdown links or
non-pasteable URI schemes). Because `#57`'s owner question is still open, the
closing message uses all four sections from `ticket-delivery` and
`owner-escalation` (omitting §§3–4 when no owner ruling or live-operation
approval remains):

```markdown
### 1. What I did
Handed off `xu-hao/agrein#41 — check skill links in the Antigravity payload` (PR #63 on
`4e1b2c9`; handoff comment: https://github.com/xu-hao/agrein/issues/41#issuecomment-1000001)
and `xu-hao/agrein#57 — fix the intermittent documentation build timeout` (branch
`issue-57-docs-timeout` on `9c3d1e0`; handoff comment:
https://github.com/xu-hao/agrein/issues/57#issuecomment-1000002) in **detach** mode,
with the successor prompt above. Left `land-7f3a` (expected about 15:12 UTC) and
`check-90c1` (queued) running and stopped tracking them, dropping only this
session's local `agc wait` clients.

Verified: on `4e1b2c9`, the strict payload check fails on a broken skill link
(`check-51d2`), and two recent gate timeouts (`check-4410`, `check-4467`)
occurred during remote theme loads. Inferred, not verified: the Codex manifest
needs no change, and the remote load causes the timeout.

### 2. What is open
- `#41 — check skill links in the Antigravity payload`: landing request
  `land-7f3a` is still running and no longer tracked here; the successor checks
  it with `agc wait land-7f3a` and `agc log land-7f3a`, then verifies the merge
  and cleans up (or fixes and resubmits if the gate fails).
- `#57 — fix the intermittent documentation build timeout`: timing run
  `check-90c1` is queued and no longer tracked here (`agc wait check-90c1`,
  `agc log check-90c1`), and the fix waits on the ruling below.

### 3. Decisions needed
- On `#57 — fix the intermittent documentation build timeout`: may the
  documentation build drop the Sphinx theme's remote resources? (Asked in the
  14:05 UTC comment on #57; no reply yet.)

### 4. Options and recommendation
On `#57 — fix the intermittent documentation build timeout`, documentation
builds intermittently time out while the Sphinx theme loads remote assets, and
repository docs do not settle whether those remote loads must be kept.

- **A — Drop remote theme assets and build fully offline (recommended).**
  Removes network stalls from the documentation gate. Cost: minor visual
  differences if a remote font or stylesheet is omitted.
- **B — Keep remote theme assets and raise the build timeout.** Preserves the
  default theme styling. Cost: documentation gates remain sensitive to external
  network stalls.

Recommendation: choose **A** so documentation gates stay fast and reproducible
without external network dependencies.
```

It posts no later update; the successor reads the results.

If the timing run were instead a background command of this session, it could not
survive detached. Because rerunning a read-only docs build is safe, the session
would leave it running, note that to the owner, and record on #57:

````markdown
### In flight (session-bound: may end with this session)
- Documentation timing run on `9c3d1e0`, a background command of this session;
  output in `/var/tmp/agrein-57-scratch/docs-timing.log`. If that log has no
  final build-status line, the run was cut off. Rerun:

  ```sh
  cd /var/tmp/agrein-57-wt
  PATH="/var/tmp/agrein-57-venv/bin:$PATH" agc run --no-overflow \
    --label "agrein-57-docs-timing" --resource cpu=2 --resource memory=4294967296 \
    --resource tmpfs=2147483648 --resource tmpfs_inodes=131072 \
    -- python -m sphinx -W -b html docs /var/tmp/agrein-57-scratch/html
  ```
````

If a session-bound command would instead be unsafe to cut off midway (such as a
data migration or package upload), the session would warn the owner before
ending the session and offer **finish** mode rather than only noting it after
the fact.

## 5. Finish mode

The owner writes instead: "hand off, but keep tracking the running work and
report the results." Compared with the detach comments in section 2, each
ticket's **In flight** section states that this session still tracks the job and
where its result will appear (instead of detach's `Follow up` `agc wait`
instructions), and `#41`'s **Next steps** step 1 waits for the appended update
rather than instructing the successor to run `agc wait` first. The assignments
are cleared as in section 2: the successor takes both tickets while this session
keeps reporting.

On #41:

```markdown
### In flight (tracked by this session until it ends)
- Landing request `land-7f3a` for PR #63 on `4e1b2c9`, admitted 15:02 UTC,
  expected to finish about 15:12 UTC. It runs the gate and merges only if the
  gate passes. This session will append the result on this ticket (complete
  output in `agc log land-7f3a` if this session ends first).

### Next steps
1. Once `land-7f3a` finishes (reported below, or via `agc wait land-7f3a` if
   this session ends first), if it merged PR #63, verify, then clean up from the
   primary checkout:
```

On #57, **In flight** uses the same heading and states that this session will
append the result of `check-90c1` on #57 (complete output in
`agc log check-90c1` if this session ends first); the rest of both comments
stays the same.

The successor prompt drops the line saying that nobody is watching the jobs and
points the successor to the latest update on #41 and #57 instead of running
`agc wait` first. The session keeps its waiters. When `land-7f3a` finishes, the
session still running appends to #41:

```markdown
Update 15:14 UTC: `land-7f3a` passed its gate and merged PR #63 as `b81f0d2`;
#41 is closed. Next step 1 applies.
```

It tells the owner in one line, and reports that the timing run `check-90c1` is
still queued and where the successor will read its log.

## 6. Stop mode

The owner writes instead: "hand off and stop everything now." The session
cancels only its own jobs, records each one on its owning ticket, and clears its
assignment on both tickets as in section 2.

On #41:

````markdown
### Stopped
- Landing request `land-7f3a` for PR #63 on `4e1b2c9`: cancelled during its
  gate after 6 of about 10 minutes; nothing was merged. Resume:

  ```sh
  cd /var/tmp/agrein-41-wt
  PATH="/var/tmp/agrein-41-venv/bin:$PATH" agc land 63 --no-overflow \
    --label "agrein-41-land" --resource cpu=2 --resource memory=4294967296 \
    --resource tmpfs=2147483648 --resource tmpfs_inodes=131072 -- ./scripts/check
  ```
````

On #57:

````markdown
### Stopped
- Timing run `check-90c1`: cancelled while queued; it never started and left no
  partial effects. Rerun:

  ```sh
  cd /var/tmp/agrein-57-wt
  PATH="/var/tmp/agrein-57-venv/bin:$PATH" agc run --no-overflow \
    --label "agrein-57-docs-timing" --resource cpu=2 --resource memory=4294967296 \
    --resource tmpfs=2147483648 --resource tmpfs_inodes=131072 \
    -- python -m sphinx -W -b html docs /var/tmp/agrein-57-scratch/html
  ```
````

A release upload in progress would not be cancelled blindly: stopping it midway
could leave a version half published, so the session tells the owner and waits
for confirmation.
