# GitHub Projects coordination

Use this reference when the repository supplies an accessible GitHub Project
for coordination. A Project is the durable intake and scheduling board; epics
and delivery tickets remain native repository issues. Reuse the supplied
Project and its configured fields and options. Do not require hardcoded Project
or field IDs, or create a new schema. Suggested field meanings are Status,
Priority, and Workstream when the Project already provides them.

## Reconcile intake and issues

1. Inspect the supplied Project, its draft and issue items, configured fields,
   and the linked repository issues. A Project can hold several workstreams:
   dispatch and reprioritize only your own workstream's items. Without a
   Workstream field, those are the epics and tickets your session snapshot links.
   Reconcile draft requests and incoming requests against both the Project and
   issue tracker before creating anything.
2. Classify each request as a duplicate/update, continuation of an existing
   epic, standalone ticket, new epic in this workstream, or unrelated to this
   workstream. Set an unrelated item to the workstream it belongs to, tell the
   owner, and do not start it. Update or reuse the matching Project item and issue.
   Convert an accepted draft to the appropriate issue-backed item or create the
   issue and link it to the draft item so the relationship remains visible. If an
   operation partially fails, inspect the Project and repository before retrying;
   reuse any issue or item already created rather than making a duplicate.
3. Set status, priority, workstream, ownership (the issue's assignee), and
   blocker information using available Project fields and the owning issue. Put
   detailed acceptance, dependency, and execution state on the owning issue or
   epic. Keep a concise session snapshot with Project item and issue links,
   active owner, current state, blocker, and next action as a recovery aid.

Use the connected Project tools when available. If the host instead supplies
the GitHub CLI and the required permissions, inspect the current CLI help before
using its Project commands; use the supplied Project identifier and configured
field names/options. For example, inspect boards, fields, and items with
`gh project list`, `gh project field-list <project-number> --owner <owner>`, and
`gh project item-list <project-number> --owner <owner>`. Add an existing issue
with `gh project item-add <project-number> --owner <owner> --url <issue-url>`;
edit field values with the supported `gh project item-edit` options. Issue
operations remain in the owning repository with `gh issue`. Convert a draft
issue using the Projects UI or the GraphQL
`convertProjectV2DraftIssueItemToIssue` mutation; alternatively create the
repository issue and add it to the Project, preserving/correlating the draft
item before retrying any partially failed operation. Verify each mutation in
both the Project and issue after a partial failure.

## Example: intake arrives during active work

You coordinate the `Public API` workstream. Its Project has an active
`API migration` epic and two draft items: an audit of the API documentation, and
a fix to invoice totals.

The audit belongs to your workstream but not to the migration. Check for matching
issues and Project items. If no audit exists, convert or link the draft to one new
epic issue, assign it your workstream and a priority, and dispatch its own
`epic-queue` sub-coordinator if capacity permits. Leave the migration's current
owner undisturbed. If no worker is free, keep the audit visible as queued with
its next action and dependencies.

The invoice fix belongs to the separate `Billing` workstream. Set the item's
workstream to `Billing`, tell the owner it is waiting there for that workstream's
coordinator, and do not start it.

Record both epics and their owners in the session snapshot, then resume from
Project state on the next update.

If no Project was supplied or it is inaccessible, use the repository's issue
tracker and delivery conventions, link every tracked item in the session
snapshot, and report the missing Project access. Do not silently create a new
Project or claim board updates occurred.
