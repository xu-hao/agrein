# GitHub workflow adapter

Use this reference when the project configures GitHub Issues and pull requests.
Keep project gates and approval rules from [ticket-delivery](../SKILL.md).

Cite tickets as `#N — one sentence describing the actual work` within an
unambiguous repository context; use `OWNER/REPO#N` or the issue URL across
repositories. Read or create the issue before editing:

```sh
gh issue view NUMBER --repo OWNER/REPO
gh issue create --repo OWNER/REPO --title "One sentence describing the work" --body-file issue.md
```

Claim the issue through its assignee before editing. `@me` is the account `gh`
runs as (`gh api user --jq .login` prints its login). An empty list means nobody
holds the issue; another login means someone else does, so do not start. Read the
list back after assigning, and stop and tell your dispatcher if someone else is
listed beside you:

```sh
gh issue view NUMBER --repo OWNER/REPO --json assignees --jq '[.assignees[].login]'
gh issue edit NUMBER --repo OWNER/REPO --add-assignee @me
```

When you hand the issue off or park it, update the assignee the same way:
`--remove-assignee @me` clears your claim, and `--add-assignee LOGIN` names a
successor that has its own login.

Open a pull request with `Closes #N` in its body (or an accepted commit message)
so merging into the default branch closes the linked issue. Use a fully
qualified issue reference for cross-repository closure. For example:

```sh
gh pr create --repo OWNER/REPO --title "Describe the resulting behavior" --body-file pr.md
gh pr view PR_NUMBER --repo OWNER/REPO --json headRefOid,state,body
```

The body file includes `Closes #N`. Run the project's configured checks and
landing command; these examples do not replace its gate. After landing, verify
the merged commit on the configured target branch and check actual issue state:

```sh
gh pr view PR_NUMBER --repo OWNER/REPO --json state,mergeCommit
gh issue view NUMBER --repo OWNER/REPO --json state
```

Require `MERGED` and `CLOSED` respectively; do not infer closure from body text.
For native epic attachment and exact parent verification, use the
[GitHub sub-issues adapter](../../epic-queue/references/github-sub-issues.md).
