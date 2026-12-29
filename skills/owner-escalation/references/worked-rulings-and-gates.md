# Worked rulings, approval gates, and handoffs

This GitHub example uses this repository’s issue and pull request conventions.
For another tracker, use its stable ticket references and configured review gate.

## Worked standalone owner question

Suppose a project's reporting docs do not define how missing measurements render,
and `#43 — define how unavailable measurements appear in reports` must settle
that rule before consumer changes run.

**General rule:** should an unavailable measurement remain `null` and render as
an explicit unknown, or coerce to numeric zero? Current report docs do not specify
missing-measurement behavior.

**Worked application:** for stored input `{"duration_seconds": null}`, current
output renders `Duration: 0 s`. Under Option A, stored data stays `null` and
output renders `Duration: unknown`. Under Option B, both storage and output use
`0` (`Duration: 0 s`).

**Common practice:** keep unavailable measurements `null` and render an explicit
unknown so readers never confuse missing data with a measured zero. Coercing to
zero simplifies downstream sums at the cost of hiding missing data.

**Single-select question:** which rule should reports use for unavailable
measurements?

- **A — Preserve `null` and display `unknown` (recommended).** Keeps missing
  measurements distinguishable from a measured zero. Cost: summary totals must
  skip or flag `null` entries explicitly.
- **B — Store and display `0`.** Simplifies numeric aggregation. Cost: readers
  cannot tell whether `0 s` was measured or missing.

An implementation detail—such as which module formats the string—stays inside the
working session and is never escalated.

## Live-operation approval matrix

| Operation | Required before execution |
| --- | --- |
| Land an approved PR | Repository check gates pass, plus an independent review with no open blocking findings when [ticket-delivery](../../ticket-delivery/SKILL.md) requires one |
| Deploy a specific build | Explicit owner approval for that deployment |
| Create or move a tag/release | Release-readiness milestone audit clear (no open untriaged or `<= V` issues other than the release's own issue) plus explicit owner approval for that release |
| Upload to a package index | Explicit owner approval for that upload |
| Install into a live host/service | Explicit owner approval for that installation |
| Reset or rewrite live state | Explicit owner approval for that operation |

For example, authorization to publish `agrein v0.1.0` covers that named release
once gates pass; it does not cover `v0.1.1`, a package-index upload, or local
host installation. Preserve authorization already granted in the current session
without asking again.

## Release-readiness milestone audit

Each open issue carries at most one milestone, yielding three mutually exclusive
states when auditing release `V` (excluding the release's own tracking issue):

| Milestone state | Meaning | Effect on cutting release `V` |
| --- | --- | --- |
| Empty (none) | Untriaged newly filed bug or request | **Blocks** until closed or triaged by the owner |
| Semver (`X.Y.Z`) | Planned for release `X.Y.Z` | **Blocks** if `X.Y.Z <= V`; does **not** block if `X.Y.Z > V` |
| `Backlog` | Triaged by the owner as unscheduled | **Never** blocks |

**Worked audit for release `0.18.0`** (with release issue `#50 — publish 0.18.0`):

- `#51 — fix crash on empty config` (no milestone): **blocks** `0.18.0` because
  it is untriaged.
- `#48 — tighten manifest schema check` (milestone `0.18.0`): **blocks** `0.18.0`
  because `0.18.0 <= 0.18.0`.
- `#45 — preserve exit code in wrapper` (milestone `0.17.1`): **blocks** `0.18.0`
  because `0.17.1 <= 0.18.0`.
- `#49 — add export format option` (milestone `0.19.0`): does **not** block
  `0.18.0` because `0.19.0 > 0.18.0` (and becomes the planned queue for `0.19.0`).
- `#40 — explore optional telemetry adapter` (milestone `Backlog`): does **not**
  block `0.18.0`.

**Owner-only deferral:** the worker or coordinator stops before cutting `0.18.0`
and escalates `#51`, `#48`, and `#45` to the owner. It must **not** move any of
them to `0.19.0` or `Backlog` on its own to unblock the release. Once the owner
closes or defers those blockers and explicitly approves `0.18.0`, cut and
publish `0.18.0`, then close milestone `0.18.0`. For runnable GitHub commands,
see the [GitHub workflow adapter](../../ticket-delivery/references/github-workflow.md).

## Handoff shapes

When all work in scope is complete and no owner decision remains, omit empty
decision sections:

```markdown
### 1. What I did
`#42 — isolate ticket scratch directories by issue number` now writes check logs
and temporary state under `/var/tmp/agrein-42-scratch/` (or
`%TEMP%\agrein-42-scratch\` on Windows). Merged in PR #44
(`a1b2c3d`) after `./scripts/check` passed.

### 2. What is open
None.
```

When a live-operation gate or product ruling remains open, include all four
sections so the owner can act directly on §§3–4 without reconstructing context
from §1.
