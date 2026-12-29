# Worktrees and cleanup

## Ticket-scoped isolation

Keep all edits, build caches, environments, and logs isolated per issue so
concurrent tasks cannot clobber shared files. Issue-named worktrees,
environments, logs, and scratch directories live under `/var/tmp` on POSIX and
under `%TEMP%` on Windows (`$env:TEMP` in PowerShell). The following GitHub
example uses this repository’s conventions: `#42 — isolate ticket
scratch directories by issue number` can use:

```sh
git fetch origin
git worktree add /var/tmp/agrein-42-wt -b issue-42-isolate-scratch origin/main
mkdir -p /var/tmp/agrein-42-scratch
```

On Windows (PowerShell), use `$env:TEMP\agrein-42-wt` and
`New-Item -ItemType Directory -Force $env:TEMP\agrein-42-scratch`.

When the project uses an isolated language environment (for example, a Python
virtualenv), place it outside the checkout under the same ticket prefix (such as
`/var/tmp/agrein-42-venv` on POSIX or `%TEMP%\agrein-42-venv` on Windows) and
follow the repository's dependency setup. Keep check logs at
`/var/tmp/agrein-42-check.log` (or `%TEMP%\agrein-42-check.log` on Windows) and
point `TMPDIR` (POSIX) or `TEMP`/`TMP` (Windows) at the ticket scratch directory
when running heavy suites. Do not create a shared `.venv`, generated build tree,
or temporary payload inside the primary checkout.

## Capturing full command evidence

Redirect complete output to a ticket log or use `set -o pipefail` with `tee`
(on Windows PowerShell, redirect `*>&1 | Tee-Object -FilePath $env:TEMP\agrein-42-check.log`
and check `$LASTEXITCODE`):

```sh
set -o pipefail
./scripts/check 2>&1 | tee /var/tmp/agrein-42-check.log
```

Read the saved log to diagnose failures rather than rerunning slow commands with
different `grep` or `tail` filters.

## Squash-safe verification and cleanup

Ancestry checks such as `git branch --merged` and `git branch -d` mislabel
squash-merged change reviews (PRs/MRs or equivalent) as unmerged because the branch's original commit SHA
is not an ancestor of `origin/main` even when its exact changes landed.

After verifying the change landed on `origin/main` and the issue closed:

1. Check for uncommitted work **first** (the one thing cleanup could lose):
   ```sh
   git -C /var/tmp/agrein-42-wt status --porcelain
   ```
   Stop and inspect if output is non-empty.
2. Compare patches against `origin/main` with `git cherry`:
   ```sh
   git fetch origin
   git cherry origin/main issue-42-isolate-scratch
   ```
   Lines prefixed with `-` already have an equivalent patch upstream; any `+`
   line indicates unmerged changes that must be preserved.
3. When clean and every patch is `-`, leave the worktree and remove only this
   ticket's resources:
   ```sh
   git worktree remove /var/tmp/agrein-42-wt
   git branch -D issue-42-isolate-scratch
   rm -rf /var/tmp/agrein-42-venv /var/tmp/agrein-42-scratch /var/tmp/agrein-42-check.log
   ```
   (On Windows PowerShell, remove the ticket's worktree, branch, and
   `Remove-Item -Recurse -Force $env:TEMP\agrein-42-venv, $env:TEMP\agrein-42-scratch, $env:TEMP\agrein-42-check.log`.)

Never use broad globs (such as `/var/tmp/agrein-*` or `%TEMP%\agrein-*`) that
could delete another active ticket's environment or logs. Fast-forward the
primary checkout to `origin/main` only after landing.
