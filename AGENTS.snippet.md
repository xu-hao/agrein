Default top-level implementation intake, first and later requests, to
workstream-coordinator; honor explicit workflows. Use ticket-delivery before
changes, epic-queue within epics, bug-investigation for defects, owner-escalation
for rulings/live approvals, status-report for status/ETA, and handoff to wrap up.
Delegate non-trivial implementation, bug-fix, and review tickets where subagents
exist; keep read-only checks, ticket upkeep, owner escalations, and single-session
fallback inline. Briefs name role and ticket or epic. A ticket belongs to its
tracker assignee: don't start one held by someone else, assign yourself first,
and update it on handoff or parking. Leaf workers and reviewers work directly
(in-process helpers fine, no CLI agents); epic/interior coordinators dispatch.
