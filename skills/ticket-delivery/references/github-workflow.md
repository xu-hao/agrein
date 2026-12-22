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

## Milestones and release readiness

Every open issue has at most one GitHub milestone: empty (untriaged, blocks
release `V`), a semver title `X.Y.Z` (blocks release `V` if `<= V`, does not
block if `> V`), or `Backlog` (triaged unscheduled, never blocks). Only the
owner defers an open issue to a future version milestone or `Backlog`; workers
and coordinators never self-defer an issue to unblock a release.

List open milestones or create a semver (`X.Y.Z`) or `Backlog` milestone:

```sh
gh api repos/OWNER/REPO/milestones --paginate \
  --jq '.[] | {number, title, state, open_issues}'
gh api -X POST repos/OWNER/REPO/milestones -f title="0.19.0" -f description="Planned for 0.19.0"
gh api -X POST repos/OWNER/REPO/milestones -f title="Backlog" -f description="Triaged, unscheduled work"
```

Assign a milestone when creating an issue, or edit or clear it afterward:

```sh
gh issue create --repo OWNER/REPO --title "One sentence describing the work" \
  --body-file issue.md --milestone "0.19.0"
gh issue edit NUMBER --repo OWNER/REPO --milestone "0.19.0"
gh issue edit NUMBER --repo OWNER/REPO --milestone "Backlog"
gh issue edit NUMBER --repo OWNER/REPO --remove-milestone
```

Audit all open issues blocking release `V` (set `V` to the target `X.Y.Z`
version and `RELEASE_ISSUE` to the release's own issue number, or `0` if none
exists yet). This skips pull requests and compares semver tuples numerically
(so `0.10.0 > 0.9.0`), allows `Backlog` and semver `> V`, and reports untriaged
(`null`), semver `<= V`, and any unrecognized non-semver milestone:

```sh
V="0.18.0"
RELEASE_ISSUE=50
gh api "repos/OWNER/REPO/issues?state=open&per_page=100" --paginate | jq -s \
  --arg v "$V" --argjson release_issue "$RELEASE_ISSUE" '
  (add // [])
  | ($v | split(".") | map(tonumber)) as $target
  | .[]
  | select(.pull_request == null and .number != $release_issue)
  | (.milestone.title // null) as $m
  | if $m == null then
      {number, title, milestone: null, reason: "untriaged"}
    elif $m == "Backlog" then
      empty
    elif ($m | test("^[0-9]+\\.[0-9]+\\.[0-9]+$")) then
      if ($m | split(".") | map(tonumber)) <= $target then
        {number, title, milestone: $m, reason: "planned <= \($v)"}
      else
        empty
      end
    else
      {number, title, milestone: $m, reason: "unrecognized milestone"}
    end
'
```

Release `V` is ready only when this audit prints no issues (and the owner has
explicitly approved release `V`). Once release `V` publishes, close milestone
`V`:

```sh
MILESTONE_NUMBER=$(gh api repos/OWNER/REPO/milestones --paginate | jq -rs \
  --arg v "$V" '(add // []) | .[] | select(.title == $v) | .number')
gh api -X PATCH "repos/OWNER/REPO/milestones/${MILESTONE_NUMBER}" -f state=closed
```

For native epic attachment and exact parent verification, use the
[GitHub sub-issues adapter](../../epic-queue/references/github-sub-issues.md).
