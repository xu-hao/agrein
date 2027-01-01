# Independent review before landing

## When a review is required

Require an independent review before landing when any of these holds:

- The ticket changes a design, public contract, data or file format, or algorithm.
- The production diff is large: as a rule of thumb, roughly 300 changed lines
  outside tests, or a new module.
- The ticket or the owner asks for a review.
- A routing or risk tool used for the delegation flags the result for review.

Docs-only changes, release-metadata bumps, and mechanical edits (renames,
formatting, dependency pins) need no review unless the ticket asks for one. Say
on the ticket when a review is required, so the worker and the reviewer apply the
same rule.

## Who may review

- A fresh agent session that neither wrote nor directed the change. The
  implementer does not count, and neither does a coordinator that briefed or
  steered it: both share the brief's assumptions. A self-check is not a review.
- The fresh context is what makes the review independent. A different model from
  the implementer is optional: use one when it is easy to route, and never hold a
  review back waiting for one.
- In coordinated work, the coordinator (or epic sub-coordinator) dispatches the
  reviewer when a leaf worker hands back a ready change review, so the reviewer
  starts from the ticket and the diff rather than the worker's context, and
  because some hosts do not let a worker start its own subagents. In an explicit
  single-session inline fallback on a host with subagents, the implementing
  session dispatches a fresh reviewer session.
- If no independent session is available, report the gap instead of landing the
  change as reviewed, and ask the owner whether to land without a review through
  [owner-escalation](../../owner-escalation/SKILL.md).

## Reviewer brief

Give the reviewer the ticket text with any linked design notes, the change review reference and
its exact head commit, read access to the repository at that commit, and an
instruction to review without editing. Do not give it the change review summary or the
implementer's account of the work: the reviewer judges the diff against the
ticket, not against a description of the diff. The reviewer does the review
itself: in-process helper subagents are fine, separate CLI agents are not.
Operational limits set in a reviewer's brief apply only to the review named in
that brief—never treat them as general project rules or contracts, carry them
into edited repository instructions or tests, or apply them to other tickets,
reviews, or unrelated work.

## What the reviewer checks

1. **Each requirement has a test that fails without the change.** Name the test
   for every requirement in the ticket. A requirement with no such test is a
   finding. So is a test that would pass without the behavior, for example one
   that checks state only after a later call that does the work itself, or one
   that asserts on a neighboring feature. The one exception is a requirement
   met only by instructions an agent reads (skill or reference prose, agent
   rules), with no behavior a test can exercise at a public boundary: no test
   can show that an agent follows them, and a test that matches their wording
   proves nothing. For each such requirement, name the passage that states it
   and check that it is correct, complete, and consistent with the rest; a
   missing or wrong passage is the finding. Anything around that prose that a
   test can exercise (discovery, links, counts, scripts) still needs its
   failing test.
2. **The change review description is true of the diff.** Every claim it makes matches the
   code.
3. **The changed code is correct.** Look for bugs, unhandled failure paths, and
   broken contracts.

Mark each finding **blocking** (the ticket's behavior is missing, wrong, or
unverified) or **non-blocking**.

## Record the verdict

Post one change review comment per review:

```markdown
Independent review of <head commit> by <model and effort>
Verdict: no blocking findings | blocking findings
- [blocking] <requirement or file:line> — <finding>
- [non-blocking] <file:line> — <finding>
Checked: <requirements mapped to their tests or passages>. Not checked: <limits>.
```

## Act on the verdict

- Fix blocking findings test-first, then have the changed part reviewed again.
- Fix non-blocking findings before landing or file them as follow-up tickets.
- A push after the review that changes behavior needs that change reviewed
  again; a rebase with no behavioral change does not.
- The change is approved for landing when repository gates pass and the latest review
  covering its current behavior has no open blocking findings.
