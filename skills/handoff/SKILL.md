---
name: handoff
description: >-
  Use when the owner asks for a handoff—to hand off, wrap up, or pass a
  session's unfinished work to another agent—or at clean turn boundaries inside
  an opt-in `portula coord` session for automatic low-credit coordinator handoff.
  Inventory in-flight work, write the full state on each owning ticket, and give
  a short successor prompt. By default detach: leave external work running and
  stop tracking it. When the owner asks, finish (keep tracking and reporting
  results) or stop (cancel this session's work) instead. Not for a plain status
  question.
---

# Handoff

Apply when the owner asks to hand off, wrap up, or move the session's work to
another agent. A plain status, progress, or ETA question ("where do we stand?",
"how long left?") does not start a handoff: answer it read-only through
[status-report](../status-report/SKILL.md) against live ground truth instead of
answering solely from session memory.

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
  session's work. Treat in-session workers on a provider-internal board as
  session-bound: leave the internal board quiet (post no handoff notices or
  wakeups) and record each worker's branch, change review (PR/MR), worktree,
  and external-job state on its owning ticket. Record each running or queued item
  on its owning ticket (ID, output or log path, expected finish, and follow-up
  command, matching the ticket-comment checklist below), give the successor
  prompt, and finish the handoff immediately, without staying awake to report
  later updates.
- **finish (track):** leave every running and queued item alone, keep tracking
  it, append each result to its ticket, and report it in one line until the
  session ends.
- **stop:** stop everything this session owns at once: cancel its queued and
  running jobs and stop its background commands and waiters. Only in **stop**
  mode may you message or stop session-owned internal workers to cancel
  session-owned work. Never stop another session's work. Record partial effects
  and the exact command to resume or rerun each item.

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
- active in-session workers on a provider-internal board (capturing each
  worker's branch, change review, worktree, and external jobs rather than
  provider-internal handles);
- queued and running jobs (checks, gates, landings), with their IDs;
- open change reviews (PRs/MRs or equivalent) and their heads, and pushed but unmerged branches;
- tickets and epics assigned to this session in each active project's tracker,
  plus any delegated [project-coordinator](../project-coordinator/SKILL.md) or
  `epic-coordinator` sessions and resumable project snapshots;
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
2. **Sticky goal and denominator:** the session's sticky goal (including any
   explicit owner pivots) and its completion denominator (units or lifecycle
   phases, plus what 100% done means), so a successor continues without
   drifting or resetting `%`.
3. **Findings with evidence:** job IDs, timestamps, and commit SHAs, marking
   what is verified and what is inferred.
4. **In-flight items:**
   - in **detach** mode, each running or queued item's ID, output or log path,
     expected finish, and the exact follow-up command that reads its result;
     state that this session no longer tracks it, and name any session-bound
     command that cannot survive, with its rerun command;
   - in **finish** mode, each item's ID, expected finish, and where its result
     will appear;
   - in **stop** mode, what was stopped, how far it got, any partial effects it
     left (pushed commits, uploaded artifacts, half-applied live changes), and
     the exact command to resume or rerun it.
5. **Blocked items:** what blocks each one (a missing permission, an owner
   decision, an outage).
6. **Next steps:** in order, with exact commands.
7. **Context a successor cannot infer:** owner decisions and every approval with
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

### Keep handoffs portable across providers and terminals

- **No provider-internal board posts on handoff:** during manual or automatic
  cross-host coordinator handoffs, write all handoff state exclusively to each
  owning tracker ticket comment (plus the short successor prompt delivered to
  the owner or `portula handoff --prompt-file`). Do **not** post handoff
  summaries, wrap-up notes, or state updates to provider-internal message
  boards, swarm boards, team inboxes, or session-private subagent channels (such
  as Antigravity swarm boards, Claude Code team/agent boards, or Codex internal
  subagent threads): other providers cannot read them, and posting there during
  handoff either strands context off-tracker or wakes sleeping in-session
  workers unnecessarily.
- **Shared surfaces only and session-bound internal workers:** never reference
  provider-internal board sequence IDs, internal subagent handles, or
  provider-private conversation scratch directories as prerequisites for the
  successor. Treat in-session workers on a provider-internal board as
  session-bound: in **detach** mode, leave the internal board quiet and record
  their branch, change review, worktree, and external-job state on the owning
  tickets; only message or stop internal workers when **stop** mode cancels
  session-owned work.
- **Plain copy-pasteable URLs and paths only:** in successor prompts, closing
  handoff messages, and ticket handoff pointers, write every URL and filesystem
  path as a literal, directly copy-pasteable string (for example, bare
  `https://...`, `owner/repo#41`, `/var/tmp/agrein-41-wt`, or
  `%TEMP%\agrein-41-wt`). Never wrap URLs or paths in `[label](target)` Markdown
  links—terminal TUIs collapse them to `label`, hiding the URL or path when
  copy-pasted—and never emit non-pasteable schemes such as `file://...`,
  `conversation://...`, `sidecar://...`, or editor-only URIs. Keep ordinary
  repo-internal navigation links between skill docs untouched.

## Give a short successor prompt

Give the owner a prompt of a few lines for the next agent: which projects,
epics, or tickets to take over (the successor claims each through its assignee
before starting), the sticky session goal (including any explicit owner pivots)
and completion denominator (plus the resumable project snapshot when handing
off a `project-coordinator`), plain copy-pasteable pointers to the handoff
comments instead of a copy of them (bare `https://...` URLs and `owner/repo#N`
references—never `[label](target)` links or non-pasteable schemes, and never
provider-internal board sequence IDs, internal subagent handles, or
provider-private scratch paths), the immediate next step, and
the rules that govern the work (repository instructions, the landing path,
approval boundaries). In **detach** mode, the immediate next step includes
checking the items left running, because nobody else is watching them.

## End or keep tracking, by mode

In **detach** mode, the handoff ends once the ticket comments and successor
prompt are delivered. Leave any provider-internal board quiet, start no new
waiter or timer, and do not stay awake for results or post later updates; the
successor reads them with the recorded follow-up commands.

In **finish** mode, keep watching tracked items through the host's background
notifications or a bounded waiter, never an in-turn polling loop. When an item
finishes, append its result to the ticket and tell the owner in one line. If
the session must end first, tell the owner which items are still running and
where the successor reads their output.

In **stop** mode, confirm that each item this session owned has stopped (only
here messaging or stopping session-owned internal workers if needed to cancel
their work, while still recording the stopped state on the owning tickets
rather than posting a handoff summary to an internal board), correct
the ticket if one finished first, and end the handoff. Nothing remains to track.

After a handoff in any mode, answer a status, progress, or ETA question through
[status-report](../status-report/SKILL.md): check live state once (what is
finished, what is still running with IDs and expected finish, and what now
belongs to the successor) without resuming tracking.

## Automatic low-credit coordinator handoff

Automatic cross-host coordinator handoff is not part of this plugin. The optional
[portula](https://github.com/xu-hao/portula) companion provides it: inside a `portula coord`
session, check host credit at clean turn boundaries with `portula handoff --check`, and when
the active host runs low, transfer the single coordinator baton with `portula handoff --auto`
or `--to`. Use portula's coordinator-handoff skill for those steps and for launch and exit
mechanics.

Running `claude`, `codex`, or `agy` directly keeps manual handoffs unchanged. Before any
automatic handoff, apply this skill's procedure:

1. **Respect owner gates and unsafe session-bound work:** never hand off while waiting on an
   unsettled product/policy ruling or a per-operation live approval under
   [owner-escalation](../owner-escalation/SKILL.md), or while a session-bound command that is
   unsafe to cut off midway is running. Resolve the gate or operation first, and hand off by
   hand only if the owner asks.
2. **Reuse detach mode:** inventory in-flight work and write all handoff state
   exclusively on each owning tracker ticket comment in **detach** mode (plus
   the short successor prompt delivered to the owner or
   `portula handoff --prompt-file`), so external jobs survive and the successor
   continues from the ticket comments alone. Post no handoff summaries, wrap-up
   notes, or state updates to provider-internal message boards, swarm boards,
   team inboxes, or session-private subagent channels; leave in-session
   workers on an internal board quiet and record their branch, PR, worktree,
   and external-job state on the owning tickets without citing internal board
   sequence IDs, subagent handles, or provider-private scratch paths. Then give
   the short successor prompt, referring to those comments, the immediate next
   checks, and the governing rules using plain copy-pasteable URLs and paths.
3. **Report the new holder:** state in your handoff message which host now holds the
   coordinator baton.

Close the exchange with the handoff sections in
[ticket-delivery](../ticket-delivery/SKILL.md), adding the decision sections
from [owner-escalation](../owner-escalation/SKILL.md) when rulings or approvals
remain open, and include plain copy-pasteable URLs for the ticket comments
(never wrapped `[label](target)` Markdown links or non-pasteable URI schemes
such as `file://`, `conversation://`, or `sidecar://`). See the
[worked handoff](references/worked-handoff.md) for a detach (default), a finish,
and a stop example.
