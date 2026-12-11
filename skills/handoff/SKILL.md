---
name: handoff
description: >-
  Use when the owner asks for a handoff: to hand off, wrap up, or pass a
  session's unfinished work to another agent. Inventory in-flight work, let it
  finish under tracking or stop it as the owner chooses, write the full state on
  each owning ticket, give a short successor prompt, and keep reporting results
  until the session ends. Not for a plain status question.
---

# Handoff

Apply when the owner asks to hand off, wrap up, or move the session's work to
another agent. A plain status question ("is the work done?") does not start a
handoff: answer it directly from what the session is tracking.

## Choose finish or stop

The owner says whether in-flight work runs to completion or stops now. If the
request does not say, ask once, as a single choice, before touching anything:
stopping cancels work.

- **finish:** leave every running and queued item alone, keep tracking it, and
  report each result.
- **stop:** stop everything this session owns at once: cancel its queued and
  running jobs and stop its background commands and waiters. Never stop another
  session's work. If stopping an operation midway is unsafe (a host upgrade or a
  data migration past its point of no return), say so and let the owner confirm
  before stopping it.

## Inventory in-flight work first

Before writing anything, list every item the session started and has not
closed:

- background commands and the waiters watching them;
- queued and running jobs (checks, gates, landings), with their IDs;
- open change reviews (PRs/MRs or equivalent) and their heads, and pushed but unmerged branches;
- worktrees, environments, scratch directories, and logs;
- live operations started or awaiting approval;
- requests sent to other sessions or people that await a reply.

For each item record its owning ticket, its identifier, where its output goes,
and when it should finish (in **stop** mode: how far it got).

## Write the full state on each owning ticket

Post one comment on each owning ticket (track untracked work first, as
[ticket-delivery](../ticket-delivery/SKILL.md) requires). A successor must be
able to continue from the comment alone:

1. **State:** branch, head, change review, environment, and log locations.
2. **Findings with evidence:** job IDs, timestamps, and commit SHAs, marking
   what is verified and what is inferred.
3. **In-flight items:** in **finish** mode, where each result will appear; in
   **stop** mode, what was stopped, how far it got, any partial effects it left
   (pushed commits, uploaded artifacts, half-applied live changes), and the
   exact command to resume or rerun it.
4. **Blocked items:** what blocks each one (a missing permission, an owner
   decision, an outage).
5. **Next steps:** in order, with exact commands.
6. **Context a successor cannot infer:** owner decisions and every approval with
   its exact scope; an approval covers only the operation it named
   ([owner-escalation](../owner-escalation/SKILL.md)).

When a later finding changes the picture, post a follow-up comment that says
what it corrects; never leave a wrong handoff standing. Never put secrets,
credentials, or tokens in a ticket comment.

## Give a short successor prompt

Give the owner a prompt of a few lines for the next agent: which tickets to take
over, a pointer to the handoff comments instead of a copy of them, the immediate
next step, and the rules that govern the work (repository instructions, the
landing path, approval boundaries).

## Keep tracking until the session ends

In **finish** mode, keep watching tracked items through the host's background
notifications or a bounded waiter, never an in-turn polling loop. When an item
finishes, append its result to the ticket and tell the owner in one line. If
the session must end first, tell the owner which items are still running and
where the successor reads their output.

After a handoff, answer a status question plainly: what is finished, what is
still running (IDs and expected finish), and what now belongs to the successor.

Close the exchange with the handoff sections in
[ticket-delivery](../ticket-delivery/SKILL.md), adding the decision sections
from [owner-escalation](../owner-escalation/SKILL.md) when rulings or approvals
remain open, and link the ticket comments. See the
[worked handoff](references/worked-handoff.md) for both modes.
