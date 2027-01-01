# GitHub Projects coordination

Use this reference with [project-coordinator](../SKILL.md) when the semantic
Project it coordinates has an accessible GitHub Project for coordination.

Keep three things distinct:

- The **semantic Project** is the work scope the `project-coordinator` owns. It
  is not a repository, and it may span several repositories or share one
  repository with other Projects.
- The **GitHub Project** is the durable intake and scheduling *board* for that
  scope. It is a planning view, not the definition of the Project. One board may
  hold items for several semantic Projects, so identify your Project's items by
  a configured `Project` field or by the linked epics and tickets in your
  snapshot.
- **Epics** (including parent epics grouping nested child sub-epics via native
  GitHub `sub_issues`) and **tickets** remain native repository issues, in the
  repository each ticket changes.

Reuse the supplied board and its configured fields and options. Do not require
hardcoded Project or field IDs, or create a new schema. Suggested field meanings
are `Status`, `Priority`, and (when an organization board spans multiple
semantic Projects) `Project` or owning repository/epic context when the board
already provides them.

## Reconcile intake and issues for your project

1. Inspect the supplied GitHub Project, its draft and issue items, configured
   fields, and the linked repository issues and milestones. When an organization
   board holds items for more than one semantic Project, dispatch and reprioritize
   **only** your assigned Project's items (identified by the configured `Project`
   field or by the linked epics and tickets in your project snapshot, never by
   repository alone, since one repository can hold several Projects). Reconcile
   draft items and incoming requests against both the GitHub Project and the
   repository issue tracker before creating anything.
2. Classify each item or request as a duplicate/update, continuation of an
   existing epic, child sub-epic or subticket under a parent epic, standalone
   ticket, new top-level epic, or—in an explicitly scoped session—**out-of-project**.
   Use the [live ownership rule](../SKILL.md#route-intake-to-the-live-owner) to
   route requests. In an explicitly scoped session, you can tag an out-of-project
   item using the board's `Project` field before returning it upward. Leave the
   assignee and execution with the owning project. For in-scope items, update
   or reuse the matching Project item and issue.
   Convert an accepted draft to an issue-backed item or create the repository
   issue and link it to the draft item so the relationship stays visible; for
   multi-epic initiatives inside the project, wire parent epic -> child sub-epic
   links with the
   [GitHub sub-issues adapter](../../epic-queue/references/github-sub-issues.md).
   If an operation partially fails, inspect the Project and repository before
   retrying and reuse any item or issue already created rather than duplicating
   it.
3. Set status, priority, project tag (if present on a shared board), ownership
   (the repository issue's assignee), milestone, and blocker state using
   available Project fields and the owning issue. Put detailed acceptance
   criteria, dependency DAG notes, and execution state on the owning issue or
   epic. Keep a concise project session snapshot linking Project items and
   issues, active owner, milestone, current state, blocker, and next action as a
   recovery aid.

Use connected GitHub Project tools when available. If the host instead supplies
the GitHub CLI with the required scopes, inspect current CLI help before running
Project mutations and use the supplied Project identifier and configured
field/option names. For example, inspect boards, fields, and items with
`gh project list`, `gh project field-list <project-number> --owner <owner>`, and
`gh project item-list <project-number> --owner <owner>`. Add an existing issue
with `gh project item-add <project-number> --owner <owner> --url <issue-url>`;
edit field values with supported `gh project item-edit` options. Issue,
assignee, and milestone operations remain in the owning repository with
`gh issue` and `gh api`. Convert a draft issue using the Projects UI or the
GraphQL `convertProjectV2DraftIssueItemToIssue` mutation, or create the
repository issue and add it to the Project while correlating the draft item
before retrying any partial failure. Verify each mutation in both the Project
and repository issue after a partial failure.

## Example: intake arrives during active project work

You are the `project-coordinator` for the `Public API` project. Its GitHub
Project has an active `API v2 rollout` parent epic (with two child sub-epics
attached via native GitHub `sub_issues`) and two new draft items arrive: an
`API documentation audit` initiative and an `Invoice tax rounding fix`.

The `API documentation audit` belongs to the `Public API` project, separate from
the `API v2 rollout` parent epic (or attachable as a child sub-epic if the owner
scoped `API v2 rollout` to cover documentation too). Check for matching issues
and Project items first. If none exists, convert or link the draft to a new
epic issue in `Public API` and set its priority and milestone if triaged.
Apply [work-unit ownership](../SKILL.md#work-unit-ownership) at the affected
parent. A new top-level audit gives the project two active epic children and
each gets a dedicated coordinator. Re-parent the rollout's in-flight
sessions to their new owners. If the audit is a sub-epic of the rollout,
recompute at the rollout and keep the project-level ownership decision.
When quota blocks a move, keep it pending on the org row and keep queued work
visible on the board with its next action and dependencies.

The `Invoice tax rounding fix` belongs to the separate `Billing` project. In an
explicitly scoped session, if the board is shared across the organization and
provides a `Project` field, set it to `Billing` without assigning yourself,
return the request to the parent coordinator (or tell the owner it belongs to
`Billing`). Under a portfolio, the portfolio forwards it to Billing's
project coordinator. Without a portfolio, forward it to Billing's live project
coordinator if present or use standalone intake.

Record the `Public API` epics and their owners in your project snapshot, then
reconcile against live GitHub Project and issue state on the next wakeup.

If no GitHub Project was supplied or it is inaccessible, use the project's issue
tracker and delivery conventions, link every tracked item in the project
snapshot, and report the missing Project access. Do not silently create a new
GitHub Project or claim board updates occurred.
