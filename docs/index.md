# agrein

**ag** + **rein**, *“a grain”*: six portable contributor workflows and a
stdlib-only Python 3.11+ CLI for agent-assisted projects. The MIT plugin ships
the same Agent Skills to Codex, Claude Code, and Antigravity through thin native
manifests, while the `agrein` CLI and native hook manifests (`hooks.json` and
`hooks/hooks.json`) record session roles in worktree-shared state
(`topology.sqlite3`), run the opt-in single-baton coordinator (`agrein coord`,
`attach`, `handoff`), and tell a starting session its role at lifecycle events.

Start with native installation, then add the project instruction trigger. The
workflows separate single-ticket delivery, multi-ticket epic coordination,
evidence-first bug investigation, concrete owner escalations, and handoffs of
unfinished work to another agent.

```{toctree}
:maxdepth: 2

quickstart
skills
cli
contributing
changelog
```

Source and license: [xu-hao/agrein](https://github.com/xu-hao/agrein).
