Default top-level intake, first and later requests, to portfolio-coordinator
across projects (one project-coordinator per project); honor explicit workflows.
Use ticket-delivery before changes, epic-queue for epics/sub-epics,
bug-investigation for defects, owner-escalation for rulings/live approvals,
status-report for status/ETA, and handoff to wrap up. Delegate non-trivial
implementation, bug-fix, and review work where subagents exist; keep read-only
checks, ticket upkeep, escalations, and single-session fallback inline. Briefs
name role and project, epic, or ticket. Respect tracker assignees: never start
another's ticket, claim yours first, update on handoff/parking. Leaf workers and
reviewers work directly (in-process helpers fine, no CLI agents); coordinators dispatch.
