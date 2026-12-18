---
name: handoff
description: >-
  Use when the owner asks for a handoff—to hand off, wrap up, or pass a
  session's unfinished work to another agent—or at clean turn boundaries inside
  an opt-in `agrein coord` session for automatic low-credit coordinator handoff.
  Inventory in-flight work, write the full state on each owning ticket, and give
  a short successor prompt. By default detach: leave external work running and
  stop tracking it. When the owner asks, finish (keep tracking and reporting
  results) or stop (cancel this session's work) instead. Not for a plain status
  question.
---

# Handoff

Apply when the owner asks to hand off, wrap up, or move the session's work to
another agent. A plain status question ("is the work done?") does not start a
handoff: answer it directly from what the session is tracking.

## Choose detach, finish, or stop

Use **detach** when the owner asks for a handoff without naming a mode
(including plain wording such as "hand off", "wrap up", or "let the running work
finish"). Requests to keep watching or report updates ("keep tracking", "report
results", "wait for them") select **finish**; explicit requests to cancel
running work ("stop", "cancel", "abort") select **stop**. Do not ask for
confirmation to detach unless an exception below applies: detaching cancels no
external work.

- **detach (default):** keep external processes and jobs running (queued and
  running checks, gates, landings, and detached external workers) and stop
  tracking them in this session. Drop only this session's local waiters, timers,
  and polling monitors; never cancel the external work itself or touch another
  session's work. Record each running or queued item on its owning ticket (ID,
  output or log path, expected finish, and follow-up command, matching the
  ticket-comment checklist below), give the successor prompt, and finish the
  handoff immediately, without staying awake to report later updates.
- **finish (track):** leave every running and queued item alone, keep tracking
  it, append each result to its ticket, and report it in one line until the
  session ends.
- **stop:** stop everything this session owns at once: cancel its queued and
  running jobs and stop its background commands and waiters. Never stop another
  session's work. Record partial effects and the exact command to resume or
  rerun each item.

Ask once, as a single choice, before acting only when:

- the owner's wording leaves unclear whether to cancel work (such as "shut this
  down and hand off"): offer **detach** (leave external work running and stop
  tracking), **finish** (keep tracking and report results), or **stop** (cancel
  this session's work);
- in **stop** mode, stopping an operation midway is unsafe (such as a host
  upgrade, package upload, or data migration past its point of no return): warn
  the owner and ask to confirm stopping it, or switch to **finish** (or
  **detach** if the job survives the session); or
- in **detach** mode, a session-bound command (one that ends with this session)
  would be unsafe to cut off midway (such as a data migration or package
  upload): warn the owner before ending the session and ask whether to switch to
  **finish** mode until it completes or proceed with **detach** anyway.

Before dropping a waiter in **detach** mode, check that ending it does not cancel
the job it watches: interrupting a client that submitted a job can cancel that
job. If it would, leave the client running and stop following it; if the client
itself ends with the session, treat its job as session-bound. Session-bound work
(a background shell command or subagent that ends with the session) cannot
survive detached. If cutting it off midway is safe (for example, a read-only
check or build), leave it running and say plainly on its ticket and to the owner
that it may end with the session, with the command to rerun it. If cutting it
off midway is unsafe (such as a migration or upload), warn the owner before
ending the session and offer **finish** mode as above rather than only noting it
after the fact.

## Inventory in-flight work first

Before writing anything, list every item the session started and has not
closed:

- background commands and the waiters watching them;
- queued and running jobs (checks, gates, landings), with their IDs;
- open change reviews (PRs/MRs or equivalent) and their heads, and pushed but unmerged branches;
- tickets assigned to this session in the tracker;
- worktrees, environments, scratch directories, and logs;
- live operations started or awaiting approval;
- requests sent to other sessions or people that await a reply.

For each item record its owning ticket, its identifier, where its output goes,
and when it should finish (in **stop** mode: how far it got). In **detach** mode,
also record whether it survives the end of this session.

## Write the full state on each owning ticket

Post one comment on each owning ticket (track untracked work first, as
[ticket-delivery](../ticket-delivery/SKILL.md) requires). A successor must be
able to continue from the comment alone:

1. **State:** branch, head, change review, environment, and log locations.
2. **Findings with evidence:** job IDs, timestamps, and commit SHAs, marking
   what is verified and what is inferred.
3. **In-flight items:**
   - in **detach** mode, each running or queued item's ID, output or log path,
     expected finish, and the exact follow-up command that reads its result;
     state that this session no longer tracks it, and name any session-bound
     command that cannot survive, with its rerun command;
   - in **finish** mode, each item's ID, expected finish, and where its result
     will appear;
   - in **stop** mode, what was stopped, how far it got, any partial effects it
     left (pushed commits, uploaded artifacts, half-applied live changes), and
     the exact command to resume or rerun it.
4. **Blocked items:** what blocks each one (a missing permission, an owner
   decision, an outage).
5. **Next steps:** in order, with exact commands.
6. **Context a successor cannot infer:** owner decisions and every approval with
   its exact scope; an approval covers only the operation it named
   ([owner-escalation](../owner-escalation/SKILL.md)).

Then update each owning ticket's assignee to match the comment: assign the
successor when the tracker can name one, otherwise clear your own assignment so
the successor claims the ticket after reading it. This holds in every mode,
including **finish**, where this session keeps reporting results on tickets it no
longer holds. Never leave a ticket assigned to a session that has stopped working
on it.

When a later finding changes the picture, post a follow-up comment that says
what it corrects; never leave a wrong handoff standing. Never put secrets,
credentials, or tokens in a ticket comment.

## Give a short successor prompt

Give the owner a prompt of a few lines for the next agent: which tickets to take
over (the successor claims each through its assignee before starting), a pointer
to the handoff comments instead of a copy of them, the immediate next step, and
the rules that govern the work (repository instructions, the landing path,
approval boundaries). In **detach** mode, the immediate next step
includes checking the items left running, because nobody else is watching them.

## End or keep tracking, by mode

In **detach** mode, the handoff ends once the ticket comments and successor
prompt are delivered. Start no new waiter or timer, and do not stay awake for
results or post later updates; the successor reads them with the recorded
follow-up commands.

In **finish** mode, keep watching tracked items through the host's background
notifications or a bounded waiter, never an in-turn polling loop. When an item
finishes, append its result to the ticket and tell the owner in one line. If
the session must end first, tell the owner which items are still running and
where the successor reads their output.

In **stop** mode, confirm that each item this session owned has stopped, correct
the ticket if one finished first, and end the handoff. Nothing remains to track.

After a handoff in any mode, answer a status question plainly: what is finished,
what is still running (IDs and expected finish), and what now belongs to the
successor. In **detach** mode, check once to answer; do not resume tracking.

## Automatic low-credit coordinator handoff

Running `claude`, `codex`, or `agy` directly keeps manual handoffs unchanged.
Automatic cross-host coordinator handoff is opt-in and activates only inside a
single-baton `agrein coord` session (`AGREIN_COORD_MANAGED=1`).

1. **Check only at clean turn boundaries:** between tasks or completed steps
   (never mid-edit or mid-tool sequence), run `agrein handoff --check --json`.
   This evaluates active host headroom, hysteresis (`low_headroom_pct` and
   `min_target_headroom_pct`), and cooldown (`cooldown_seconds`) without
   mutating state.
2. **Respect owner gates and unsafe session-bound work:** never auto-handoff
   while waiting on an unsettled product/policy ruling or a per-operation live
   approval under [owner-escalation](../owner-escalation/SKILL.md), or while a
   session-bound command unsafe to cut off midway is running. Resolve the gate
   or operation first; hand off manually only if the owner asks.
3. **Reuse detach mode and transfer the single baton:** when `should_handoff` is
   `true` and no gate blocks handoff:
   - inventory in-flight work and post full state on every owning ticket in
     **detach** mode so external jobs survive and the successor continues from
     the ticket comments alone;
   - write only the short successor prompt (referencing those ticket comments,
     immediate next checks, and governing rules) and run
     `agrein handoff --auto --prompt-file <path> --reason "<summary>"` (adding
     `--pre-create` when pre-warming a supported target session);
   - if `--auto` reports `no_eligible_target` or `cooldown_active`, the active
     baton is preserved—continue working or report low credit to the owner
     without releasing it.
4. **Report the new holder and exit cleanly:** state which host and baton
   generation/session now hold the workstream, then exit the outgoing TUI
   cleanly (`/exit` or `Ctrl+D`) so the `agrein coord` tmux pane launches the
   successor host in place; a `/exit` without a handoff closes the session.

See [automatic low-credit handoff](references/automatic-handoff.md) for the
baton lifecycle, host launch/exit mechanics, and a worked cross-host example.

Close the exchange with the handoff sections in
[ticket-delivery](../ticket-delivery/SKILL.md), adding the decision sections
from [owner-escalation](../owner-escalation/SKILL.md) when rulings or approvals
remain open, and link the ticket comments. See the
[worked handoff](references/worked-handoff.md) for a detach (default), a finish,
and a stop example.
