# agrein

**ag** + **rein**, *“a grain”*: seven portable contributor workflows for agent-assisted
projects, shipped as a plugin. The MIT plugin ships the same Agent Skills to Codex, Claude
Code, and Antigravity through thin native manifests. It has no Python package and no
`agrein` command. Coordinator continuity across hosts is provided by the optional portula
companion; users of the earlier CLI should read the [switch guide](switch-guide.md).

Start with native installation, then add the project instruction trigger. The
workflows cover project coordination, recursive epic queues, single-ticket
delivery, bug investigation, owner escalations, status reports, and handoffs.
The [work-tree report](coordinator-work-tree.md) shows how those workflows use
tracker ancestry to assign coordinators.

```{toctree}
:maxdepth: 2

quickstart
skills
coordinator-work-tree
switch-guide
contributing
changelog
```

Source and license: [xu-hao/agrein](https://github.com/xu-hao/agrein).
