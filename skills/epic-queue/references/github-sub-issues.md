# Native GitHub sub-issues adapter

## Attaching and verifying native sub-issues

GitHub's sub-issues REST endpoint expects the child issue's numeric database ID
(`.id`), **not** its visible issue number (`#N`). Substitute the target owner,
repository, epic issue number, and child issue number:

```sh
CHILD_DB_ID=$(gh api repos/OWNER/REPO/issues/CHILD_NUMBER --jq .id)
gh api --method POST repos/OWNER/REPO/issues/EPIC_NUMBER/sub_issues \
  -F sub_issue_id="$CHILD_DB_ID"
gh api repos/OWNER/REPO/issues/EPIC_NUMBER/sub_issues \
  --jq '.[].number'
```

Verify `CHILD_NUMBER` appears in the epic's `sub_issues` list before handing the
ticket to a worker. A cross-link, label, or Markdown task list does not create a
native parent relationship.

For forge-neutral DAG records and worker briefs, see
[coordination details](coordination.md).
