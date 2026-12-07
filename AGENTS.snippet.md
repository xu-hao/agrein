Use the installed agrein skills: ticket-delivery before changing code, docs, config,
infrastructure, or live state; epic-queue for multi-ticket work or subagent
coordination; bug-investigation before fixing defects or failing checks;
owner-escalation for unsettled product/policy rulings, live approvals, and decision
handoffs; and handoff to hand off or wrap up unfinished work. Where subagents exist,
top-level sessions delegate non-trivial implementation, bug-fix, and review tickets
(single, cross-repo, or epic) to dedicated workers, keeping read-only questions,
ticket upkeep, owner escalations, and explicit single-session/no-subagent fallback
inline. A leaf worker executes its ticket directly without recursive delegation; an
epic/interior subagent sub-coordinates via epic-queue.
