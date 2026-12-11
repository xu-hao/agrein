# Native GitHub sub-issues adapter

## Attaching and verifying native sub-issues

GitHub's sub-issues REST endpoint expects the child issue's numeric database ID
(`.id`), **not** its visible issue number (`#N`). Substitute the parent and child
repository paths separately, even when they are the same repository:

```sh
PARENT_DB_ID=$(gh api repos/PARENT_OWNER/PARENT_REPO/issues/EPIC_NUMBER --jq .id)
CHILD_DB_ID=$(gh api repos/CHILD_OWNER/CHILD_REPO/issues/CHILD_NUMBER --jq .id)
```

Before attachment, read the child's current parent:

```sh
gh api repos/CHILD_OWNER/CHILD_REPO/issues/CHILD_NUMBER/parent --jq .id
```

If it succeeds with `PARENT_DB_ID`, the child is already attached; skip the POST.
If it succeeds with another ID, stop: never silently reparent it. Only proceed
when the response confirms no parent exists. A `404` can also mean missing
repository access or an unavailable endpoint: verify access and endpoint support
before treating it as no parent. Park authorization, transport, and capability
failures instead of assuming the child is unattached.

For a confirmed unattached child:

```sh
gh api --method POST repos/PARENT_OWNER/PARENT_REPO/issues/EPIC_NUMBER/sub_issues \
  -F sub_issue_id="$CHILD_DB_ID"
```

After attaching (or finding the expected existing parent), verify the direct
relationship by exact database identity before dispatch:

```sh
ACTUAL_PARENT_DB_ID=$(gh api repos/CHILD_OWNER/CHILD_REPO/issues/CHILD_NUMBER/parent --jq .id) || exit 1
test "$ACTUAL_PARENT_DB_ID" = "$PARENT_DB_ID" || exit 1
```

A different ID must fail verification even if the visible issue numbers match.
For example, comparing an actual parent ID of `12345` against expected ID `67890`
fails `test`; a missing or unreadable parent also blocks dispatch. This direct
lookup avoids pagination and repository-local issue-number ambiguity. A
cross-link, label, or Markdown task list does not create a native relationship.

For forge-neutral DAG records and worker briefs, see
[coordination details](coordination.md).
