Use workstream-coordinator for cross-workstream intake and prioritization; use
ticket-delivery before changes, epic-queue within an epic, bug-investigation for
defects, owner-escalation for unsettled rulings and live approvals, and handoff
when asked to wrap up. Where subagents exist, top-level sessions delegate
non-trivial implementation, bug-fix, and review tickets (single, cross-repo, or
epic) to dedicated workers; keep read-only questions, ticket upkeep, owner
escalations, and explicit single-session/no-subagent fallback inline. Leaf
workers execute directly; epic/interior subagents coordinate via epic-queue.
