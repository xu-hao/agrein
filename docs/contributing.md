# Contributing

Keep all contributions self-contained to `xu-hao/agrein`. This repository is a plugin only:
the shared seven-skill, three-host native plugin (`skills/`) and its native manifests. It ships
no Python package and no CLI. Read the repository's
[contributor instructions](https://github.com/xu-hao/agrein/blob/main/AGENTS.md)
and the seven skills before changing tracked content.

## Track and isolate work

Create a GitHub issue before implementation. Multi-ticket work uses
`epic-queue` to attach native GitHub sub-issues and batch product/policy
questions upfront. Develop in a dedicated ticket worktree from `origin/main` (under `/var/tmp` on
POSIX or `%TEMP%` on Windows); the primary checkout stays read-only during
development. Replace `N` below with the ticket number:

```sh
git fetch origin
git worktree add /var/tmp/agrein-N-wt -b issue-N-short-description origin/main
python3 -m venv /var/tmp/agrein-N-venv
. /var/tmp/agrein-N-venv/bin/activate
cd /var/tmp/agrein-N-wt
python -m pip install -r requirements-check.txt
```

On Windows (PowerShell), place the worktree and virtualenv under `$env:TEMP`
(`$env:TEMP\agrein-N-wt`, `python -m venv $env:TEMP\agrein-N-venv`, and
`$env:TEMP\agrein-N-venv\Scripts\Activate.ps1`).

`requirements-check.txt` declares every dependency of the gate and of the Read the Docs build:
pytest, PyYAML, markdown-it-py, Sphinx, MyST, and Furo. A fresh virtualenv built from it provides
the gate's Python dependencies. `scripts/check` also needs `claude` and `agy` on `PATH`.

Keep logs and scratch state in `/var/tmp/agrein-N-scratch/` (or
`%TEMP%\agrein-N-scratch\` on Windows). For bugs, follow
`bug-investigation` to reproduce with a failing behavioral test before changing
production files. Test relevant failure paths as well as the working path.

## Run the complete gate

`claude` and `agy` must be installed and on `PATH`. The checks validate local files;
they do not install the plugin or call a live agent. Run:

```sh
./scripts/check
```

On Windows without `bash`, run the three check commands directly
(`python -m pytest -q`, `python scripts/check-plugins.py`, and
`python -m sphinx -W --keep-going -b html docs docs/_build/html`).

Where `agc` is available, coordinate the same gate inside the repository's toolchain image
(`.agcoord/Dockerfile`, no local virtualenv, `PATH=...`, or `--no-overflow` needed). `agc`
takes its resource claims and gate command from `agcoord.toml`:

```sh
agc run --label "agrein-N-check" -- ./scripts/check
```

The gate runs `python -m pytest -q`, `python scripts/check-plugins.py`, and
`python -m sphinx -W --keep-going -b html docs docs/_build/html`. The pytest suite
(`tests/test_plugin_package.py`) checks the manifest contract, that every manifest declares
the same version, that no manifest declares hooks or a command, shared skill discovery, YAML
frontmatter, relative reference links, the `AGENTS.snippet.md` contract, and native validator
orchestration. `scripts/check-plugins.py` fails when the manifest versions disagree. They do not
claim that prose assertions prove an agent will obey a skill.

Native validation checks Claude Code strictly, checks Antigravity's checkout for errors and
exactly seven skills, and checks an exact disposable Antigravity payload strictly. The full
multi-host checkout can produce warnings for intentionally ignored files. Codex manifest
consistency is checked structurally; no successful native installation is claimed. See the
script for the read-only symlink handling.

In shipped skill Markdown, link workflow references to the target `SKILL.md` or use a
plugin-qualified inline ID such as `agrein:ticket-delivery`. The checker also validates bare
inline IDs with the same grammar as skill names: one or more lowercase ASCII letters or
digits, optionally followed by hyphen-separated groups of those characters. A hyphen is
not required; a digit may occur anywhere in a group. Thus `handoff2`, `2status-report`,
and `status-report2` all name unshipped skills and fail before native validation.
The checker explicitly lists the existing non-skill inline literals (session roles,
commands, data values, and worked-example artifact IDs) by exact spelling. It does not
exclude a character class or prefix. These exceptions apply only to bare inline code in
skill documents, never to the intake snippet, skill-link labels, or qualified invocations.
Use a qualified invocation or a skill link whenever a name could be confused with a literal.

The [work-tree report](coordinator-work-tree.md#structural-verification) describes the
Mermaid subset checked by the stdlib-only diagram checker. Regression tests mutate disposable
copies of the shipped report and package, exercise checker exit codes, and ensure rejected
references never reach native validators. To see each mutation's expected and actual exit,
run the package tests with `python -m pytest -q -s tests/test_plugin_package.py`.

## Land and clean up

Review the diff, keep generated output untracked, and open a PR containing `Closes #N`.
Land approved PRs when repository gates pass and any independent review that
`ticket-delivery` requires has no open blocking findings; do not infer approval
for a release, deployment, upload, host/service installation, or state reset from
a merge approval.
An explicit authorization already given for the specific operation remains valid.

Where available, run one guarded landing with the same gate:

```sh
agc land PR_NUMBER --label "agrein-N-land"
```

After merge, verify the commit on `origin/main` and ticket closure, check
`git status --porcelain` and `git cherry origin/main`, and remove generated
output, the merged worktree and branch, and its external environment/scratch files
after retaining evidence. Fast-forward the primary checkout only after landing.
End changed-state exchanges with a handoff (`1. What I did`, `2. What is open`,
plus `3. Decisions needed` and `4. Options and recommendation` when an owner
ruling or live-operation approval remains).
