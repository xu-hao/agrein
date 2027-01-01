Forward work for the same goal to its live `project-coordinator`. An active
portfolio routes each project to its one project coordinator. Without either,
use `ticket-delivery` for a ticket (`bug-investigation` for defects),
`epic-queue` for one epic, and `project-coordinator` for wider work.
Preserve tracker ancestry. Count active immediate children at each parent.
Carry a sole active epic child directly. Give each epic with active siblings one coordinator.
Dispatch tickets directly with independent review. Honor explicit workflows.
Use `owner-escalation` for rulings/approvals, `status-report` for status, `handoff` to wrap up.
Coordinators delegate long work. Briefs name role and scope. Respect assignees.
Workers and reviewers work directly without CLI agents.
