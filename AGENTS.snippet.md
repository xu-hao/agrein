Default top-level implementation intake, first and later requests, to
workstream-coordinator; honor explicit workflows. Use ticket-delivery before
changes, epic-queue within epics, bug-investigation for defects, owner-escalation
for rulings/live approvals, and handoff to wrap up. Delegate non-trivial
implementation, bug-fix, and independent-review tickets where subagents exist;
keep read-only questions, ticket upkeep, owner escalations, and explicit
single-session/no-subagent fallback inline. Briefs name role and owning ticket
or epic: leaf workers execute directly via ticket-delivery without delegation;
epic/interior coordinators use epic-queue and dispatch the next level, returning
child briefs to their parent if nested spawning is unavailable.
