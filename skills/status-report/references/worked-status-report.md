# Worked status reports

These GitHub examples use this repository's issue and pull request conventions.
For another tracker, use its stable ticket references and configured review
gate.

## 1. Active multi-ticket report with critical-path ETA and owner wait

The owner opened the session with: "Ship the four packaging-hardening tickets
in epic #80 (`#81`, `#82`, `#83`, `#84`) through landing on `origin/main`."
Forty minutes into the session, the owner asks: "Where do we stand and how much
longer?"

```markdown
### What this session is about
Ship the four packaging-hardening tickets in epic #80 (`#81`, `#82`, `#83`,
`#84`) through landing on `origin/main`. 100% done means all four tickets are
merged on `origin/main`, closed in GitHub, and their worktrees cleaned up.

### Where we are — 45% (1.8 / 4 equal ticket units)
- `#81 — validate Antigravity payload strictly`: **1.0 / 1.0 (done)** — verified
  merged on `origin/main` as `a1b2c3d`, issue closed, worktree removed.
- `#82 — reject disagreeing manifest versions`: **0.6 / 1.0 (in review,
  partial credit capped)** — verified PR #91 open on `e4f5a6b`, `agc run` gate
  passed (`check-310a`), independent review currently running. Capped at 60%
  until review clears and `agc land` merges.
- `#83 — verify relative Markdown links across skills`: **0.2 / 1.0
  (in progress)** — verified leaf worker active on branch
  `issue-83-skill-links`; no PR opened yet.
- `#84 — drop remote Sphinx theme assets`: **0.0 / 1.0 (blocked on owner
  ruling)** — verified open and unassigned; waiting on the owner ruling posted
  on #84 at 14:10 UTC.
- **Verified vs. unverified:** GitHub issues/PRs, `origin/main` ancestry, and
  `agc` job history verified live. `#83` worker's local test progress is
  unverified until it opens a PR or reports back.
- **Drift / stalls noticed:**
  - `#84` is paused waiting on the owner ruling ("drop remote theme assets vs.
    raise build timeout").
  - `#81` is already closed; no orphaned open tickets or idle assignments.

### How long to complete — 35–60 min active execution + owner wait on #84
- **Active execution (35–60 min):**
  - Observed pace: `#81` took 18 min end-to-end; `scripts/check` gate runs
    averaged 4 min (`check-310a` and `#81` land).
  - Critical path: `#82` review + landing (10–15 min) overlaps `#83`
    implementation + review + landing (20–30 min). Once `#84` is unblocked, its
    implementation, gate, and landing add 15–25 min serially (or overlap `#83`
    if answered soon).
- **External / owner wait:** clock on `#84` is paused until the owner answers
  the ruling on `#84`.
- **Main risk:** `#82` independent review or `#83` link-parser edge cases
  requiring a rework cycle (+15–20 min).
```

## 2. Explicit owner pivot, denominator shift, and unbounded investigation

Later, the owner replies: "Pivot: drop `#84` from this session—let's defer it to
later—and instead investigate why the docs build intermittently hangs on CI
(`#88`)." Ten minutes later, `#83` lands, `#82` hits a review rework item, and
the owner asks: "Status and ETA?"

```markdown
### What this session is about
**Pivoted on owner request:** pivoted from shipping all four tickets in epic
#80 (`#81`–`#84`) to shipping `#81`, `#82`, `#83` through landing on
`origin/main` plus diagnosing and fixing the intermittent CI docs-build hang
(`#88`), deferring `#84`. 100% done means `#81`, `#82`, `#83`, and `#88` are
landed on `origin/main` and closed.

### Where we are — 58% (2.3 / 4 units; denominator adjusted after pivot)
- **Denominator shift:** `#84` was removed on owner pivot and replaced by `#88`
  (4 units total, keeping `#81`–`#83` intact). Completion moved from 45% to 58%
  as `#83` landed and `#82` moved into review rework.
- `#81 — validate Antigravity payload strictly`: **1.0 / 1.0 (done)** — verified
  on `origin/main` (`a1b2c3d`).
- `#83 — verify relative Markdown links across skills`: **1.0 / 1.0 (done)** —
  verified merged on `origin/main` (`7c8d9e0`), issue closed.
- `#82 — reject disagreeing manifest versions`: **0.3 / 1.0 (review rework,
  partial credit capped)** — verified PR #91 open; independent review requested
  a failure-path test before landing. Leaf worker is addressing the finding.
- `#88 — investigate intermittent CI docs-build hang`: **0.0 / 1.0
  (investigating)** — verified timing run `check-90c1` running (`agc status`);
  root cause not yet isolated.
- **Verified vs. unverified:** GitHub state, `origin/main`, and `agc` queue
  verified live. Root cause of `#88` is unverified until `check-90c1` finishes.
- **Drift / stalls noticed:** none; every open ticket in scope has an active
  worker or running job.

### How long to complete — next checkpoint 10–15 min; end-to-end 45–110 min (low confidence)
- **Next decision checkpoint (10–15 min):** `check-90c1` finishes (~5 min
  remaining) plus 5–10 min to isolate the hang cause and confirm whether a
  bounded fix or an owner ruling is needed.
- **Low-confidence end-to-end range (45–110 min active execution):**
  - `#82` rework, re-review, and `agc land`: 15–25 min (overlaps `#88`
    investigation).
  - `#88` fix, failing-first test, gate, and landing: 30–85 min after root
    cause is isolated (cold-start estimate; scope is unbounded until the
    checkpoint).
- **External / owner wait:** none currently, though `#88` could trigger an
  owner ruling if the fix requires changing external theme assets.
- **Main risk:** `#88` may not reproduce in a single timing run, adding an
  extra reproduction cycle (+20–30 min).
```

## 3. Handed-off continuation inheriting sticky goal and denominator

The prior session handed off in detach mode after `#82` merged and `#88`
isolated its root cause, recording the sticky goal (including the pivot) and
the 4-unit denominator on `#88`'s handoff comment. A successor session takes
over `#88`, reconciles live ground truth, and the owner immediately asks:
"Where are we now?"

```markdown
### What this session is about
*(Inherited from `#88` handoff comment)* Ship `#81`, `#82`, `#83` through
landing on `origin/main` plus diagnose and fix the intermittent CI docs-build
hang (`#88`), after pivoting to defer `#84`. 100% done means all four tickets
are landed on `origin/main` and closed.

### Where we are — 80% (3.2 / 4 units; inherited denominator)
- `#81`, `#82`, `#83`: **3.0 / 3.0 (done)** — verified all three merged on
  `origin/main` (`a1b2c3d`, `9f0e1d2`, `7c8d9e0`) and closed in GitHub.
- `#88 — investigate intermittent CI docs-build hang`: **0.2 / 1.0 (root cause
  isolated, fix not yet opened)** — verified `check-90c1` completed and pinpointed
  the stalled remote font load; branch `issue-88-docs-hang` has the diagnostic
  commit only, no fix PR yet.
- **Verified vs. unverified:** verified `origin/main` commits, closed issues
  `#81`–`#83`, and `agc log check-90c1`. Local worktree `/var/tmp/agrein-88-wt`
  (or `%TEMP%\agrein-88-wt` on Windows) exists and is clean.
- **Drift / stalls noticed:** `#88` is currently unassigned following the prior
  session's detach handoff; no active worker is editing it yet (this session
  will claim `#88` when starting work, not during this read-only report).

### How long to complete — 25–45 min active execution (no external waits)
- **Active execution (25–45 min):**
  - Observed pace: previous tickets averaged 4 min per `scripts/check` gate and
    10–15 min for review + landing.
  - Remaining serial steps on `#88`: failing-first test + fix (10–20 min),
    `agc run` gate (4–6 min), independent review if needed + `agc land` +
    cleanup (10–20 min).
- **External / owner wait:** none (root cause is local configuration; no owner
  ruling needed).
- **Main risk:** Sphinx theme behavior under offline build requiring an extra
  test iteration (+10–15 min).
```

## 4. Multi-epic, multi-repo `project-coordinator` rollup

A standalone `project-coordinator` session is coordinating two repositories
(`Public API` in `<org>/<api-repo>` and `Billing` in `<org>/<billing-repo>`).
The owner asks: "Give me a status report across all active work."

```markdown
### What this session is about
Ship the `Public API` line-item v2 schema epic (`#12`) and `0.4.0` release
readiness alongside the `Billing` CSV export crash fix (`#31`) and v2
invoice-rounding adoption (`#34`). 100% done means all three work items are
merged on their project default branches and `Public API` `0.4.0` is audited and
ready for owner release approval.

### Where we are — 53% (1.6 / 3 equal deliverable units across 2 repositories)
- **Repository `Public API` (`<org>/<api-repo>`):**
  - Epic `#12 — publish invoice line-item v2 schema`: **0.6 / 1.0 (in review,
    partial credit capped)** — verified PR #19 open with passing gate;
    independent review running.
- **Repository `Billing` (`<org>/<billing-repo>`):**
  - `#31 — fix CSV export crash on empty tax row`: **1.0 / 1.0 (done)** —
    verified merged on `main` and issue closed.
  - `#34 — adopt line-item v2 schema in invoice totals`: **0.0 / 1.0 (blocked on
    cross-repo prerequisite)** — read-only v2 schema probe finished; code
    implementation waits on `Public API` `#12` landing.
- **Verified vs. unverified:** both repository trackers, PR #19 gate status, and
  `Billing` `main` commits verified live.
- **Drift / stalls noticed:** none; `Billing` `#34` is intentionally held on the
  recorded cross-repo edge from `Public API` `#12`, and `Public API` `0.4.0`
  has 0 untriaged or `<= 0.4.0` open blockers outside `#12`.

### How long to complete — 30–50 min active execution + owner approval wait for 0.4.0
- **Active execution (30–50 min):**
  - Critical path runs sequentially through `Public API` `#12` review + landing
    (10–15 min) followed by `Billing` `#34` implementation, gate, and landing
    (20–35 min). `Public API` `0.4.0` milestone audit verification overlaps
    `Billing` `#34`.
- **External / owner wait:** cutting `Public API` `0.4.0` after `#12` merges
  waits on explicit per-operation owner approval (`owner-escalation`).
- **Main risk:** `Public API` `#12` review requesting a schema field adjustment
  that changes `Billing` `#34`'s adapter (+15–25 min).
```
