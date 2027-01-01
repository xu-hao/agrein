"""Observable package contracts and native-validator orchestration behavior."""

import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
# Independent grammar oracle: tests-only overlays must collect on older checkers.
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SKILLS = {
    "project-coordinator",
    "ticket-delivery",
    "epic-queue",
    "bug-investigation",
    "owner-escalation",
    "status-report",
    "handoff",
}
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json")
CHECK_DEPENDENCIES = {"pytest", "pyyaml", "markdown-it-py", "sphinx", "myst-parser", "furo"}
SKILL_DOCS = sorted((ROOT / "skills").rglob("*.md"))


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def json_keys(node):
    """Yield every object key in a parsed JSON document."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from json_keys(value)
    elif isinstance(node, list):
        for value in node:
            yield from json_keys(value)


@pytest.mark.parametrize("manifest", MANIFESTS)
def test_manifest_contract(manifest):
    data = load_json(ROOT / manifest)
    assert isinstance(data, dict)
    assert data["name"] == "agrein"
    assert re.fullmatch(r"\d+\.\d+\.\d+", data["version"])
    assert isinstance(data["description"], str) and data["description"].strip()
    assert data["author"] == {"name": "agrein contributors"}
    assert data["repository"] == "https://github.com/xu-hao/agrein"
    # All hosts use their default skills/ discovery, with no divergent override.
    assert "skills" not in data
    allowed = {"name", "version", "description", "author", "repository"}
    if manifest == "plugin.json":
        assert data["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
        allowed.add("$schema")
    elif manifest.startswith(".antigravity-plugin/"):
        assert data["$schema"] == "https://antigravity.google/schemas/v1/plugin.json"
        assert data["displayName"] == "agrein"
        allowed.update(("$schema", "displayName"))
    assert set(data) == allowed


def test_manifests_declare_one_release_version():
    versions = {manifest: load_json(ROOT / manifest)["version"] for manifest in MANIFESTS}
    assert len(set(versions.values())) == 1, versions
    descriptions = {manifest: load_json(ROOT / manifest)["description"] for manifest in MANIFESTS}
    claude_marketplace = load_json(ROOT / ".claude-plugin" / "marketplace.json")
    descriptions[".claude-plugin/marketplace.json"] = claude_marketplace["description"]
    descriptions[".claude-plugin/marketplace.json#plugins[0]"] = claude_marketplace["plugins"][0]["description"]
    assert len(set(descriptions.values())) == 1, descriptions


def test_sphinx_release_is_read_from_the_manifest():
    release = runpy.run_path(str(ROOT / "docs" / "conf.py"))["release"]
    assert release == load_json(ROOT / ".claude-plugin" / "plugin.json")["version"]


# Files and directories removed with the CLI; the plugin must not bring any of them back.
REMOVED_WITH_CLI = (
    "src",
    "pyproject.toml",
    "MANIFEST.in",
    "hooks.json",
    "hooks",
    "scripts/verify-wheel.py",
    "docs/cli.md",
    "docs/requirements.txt",
)


def test_plugin_is_skills_and_manifests_only():
    for name in REMOVED_WITH_CLI:
        assert not (ROOT / name).exists(), f"{name} came back: the plugin ships no package, CLI, or hooks"


def json_strings(node):
    """Yield every string value in a parsed JSON document."""
    if isinstance(node, dict):
        for value in node.values():
            yield from json_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from json_strings(value)
    elif isinstance(node, str):
        yield node


# Any removed agrein subcommand written out as a command in a manifest string.
AGREIN_COMMAND = re.compile(
    r"\bagrein\s+(hook|coord|attach|handoff|status|paths|config|session|epic|dispatch|pre-plan|_coord-run)\b"
)


def test_plugin_manifests_declare_no_hooks_or_agrein_commands():
    manifests = [
        ROOT / "plugin.json",
        *sorted((ROOT / ".claude-plugin").glob("*.json")),
        *sorted((ROOT / ".antigravity-plugin").glob("*.json")),
        *sorted((ROOT / ".agents").rglob("*.json")),
    ]
    for path in manifests:
        data = load_json(path)
        assert not set(json_keys(data)) & {"hooks", "command"}, path
        for text in json_strings(data):
            assert not AGREIN_COMMAND.search(text), f"{path} runs an agrein command: {text!r}"


def test_check_dependencies_are_declared_for_a_fresh_virtualenv():
    lines = [line.split("#", 1)[0].strip() for line in (ROOT / "requirements-check.txt").read_text(encoding="utf-8").splitlines()]
    names = {re.split(r"[<>=!~\[ ;]", line, maxsplit=1)[0].lower() for line in lines if line}
    assert names == CHECK_DEPENDENCIES
    readthedocs = yaml.safe_load((ROOT / ".readthedocs.yaml").read_text(encoding="utf-8"))
    assert readthedocs["python"]["install"] == [{"requirements": "requirements-check.txt"}]


@pytest.mark.parametrize("host", ("codex", "claude", "antigravity"))
def test_host_discovers_identical_shared_skills(host):
    plugin_root = ROOT
    if host in {"codex", "claude"}:
        marketplace_path = (
            ".agents/plugins/marketplace.json" if host == "codex"
            else ".claude-plugin/marketplace.json"
        )
        marketplace = load_json(ROOT / marketplace_path)
        assert marketplace["name"] == "agrein"
        assert len(marketplace["plugins"]) == 1
        entry = marketplace["plugins"][0]
        assert entry["name"] == "agrein"
        if host == "codex":
            assert entry["source"] == {"source": "local", "path": "./"}
            assert entry["policy"] == {
                "installation": "AVAILABLE", "authentication": "ON_INSTALL"
            }
            assert entry["category"] == "Productivity"
            source = entry["source"]["path"]
        else:
            assert marketplace["owner"] == {"name": "agrein contributors"}
            assert isinstance(marketplace["description"], str)
            assert isinstance(entry["description"], str)
            source = entry["source"]
        plugin_root = (ROOT / source).resolve()
    assert plugin_root == ROOT
    discovered = {path.parent.name for path in (plugin_root / "skills").glob("*/SKILL.md")}
    assert discovered == SKILLS
    assert {path.name for path in (plugin_root / "skills").iterdir()} == SKILLS


@pytest.mark.parametrize("skill", sorted(SKILLS))
def test_skill_frontmatter_is_native_yaml(skill):
    text = (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    opening, frontmatter, body = text.split("---", 2)
    assert not opening
    metadata = yaml.safe_load(frontmatter)
    assert isinstance(metadata, dict)
    assert metadata["name"] == skill
    assert SKILL_NAME.fullmatch(metadata["name"])
    assert isinstance(metadata["description"], str)
    assert 0 < len(metadata["description"].strip()) <= 1024
    assert body.strip()


def relative_targets(document):
    """Parse actual Markdown links, avoiding false positives from code examples."""
    for token in MarkdownIt().parse(document.read_text(encoding="utf-8")):
        for child in token.children or ():
            target = child.attrGet("href") if child.type == "link_open" else None
            if child.type == "image":
                target = child.attrGet("src")
            if target:
                parsed = urlsplit(target)
                if not parsed.scheme and not parsed.netloc and parsed.path:
                    yield (document.parent / unquote(parsed.path)).resolve()


@pytest.mark.parametrize("document", SKILL_DOCS, ids=lambda path: str(path.relative_to(ROOT)))
def test_skill_and_reference_relative_links_resolve(document):
    for target in relative_targets(document):
        assert target.is_relative_to(ROOT), f"Link escapes package: {target}"
        assert target.is_file(), f"Broken link from {document} to {target}"


# Workflow hand-offs between skills and progressive references, as parsed links.
SKILL_LINK_GRAPH = {
    "project-coordinator": {
        "epic-queue", "ticket-delivery", "bug-investigation",
        "owner-escalation", "status-report", "handoff",
        "references/github-projects.md", "references/coordinator-work-tree.md",
    },
    "ticket-delivery": {
        "project-coordinator",
        "epic-queue", "bug-investigation", "owner-escalation", "status-report",
        "handoff", "references/worktrees-and-cleanup.md",
        "references/independent-review.md", "references/github-workflow.md",
    },
    "epic-queue": {
        "project-coordinator",
        "bug-investigation", "owner-escalation", "ticket-delivery",
        "references/github-sub-issues.md",
        "references/coordination.md",
    },
    "bug-investigation": {"owner-escalation", "ticket-delivery"},
    "owner-escalation": {
        "ticket-delivery", "handoff", "references/worked-rulings-and-gates.md",
    },
    "status-report": {
        "project-coordinator",
        "ticket-delivery", "owner-escalation", "handoff",
        "references/worked-status-report.md",
    },
    "handoff": {
        "project-coordinator",
        "ticket-delivery",
        "owner-escalation",
        "status-report",
        "references/worked-handoff.md",
    },
}


def skill_link_edges(skill):
    folder = ROOT / "skills" / skill
    edges = set()
    for target in relative_targets(folder / "SKILL.md"):
        if target.name == "SKILL.md" and target.parent.parent == ROOT / "skills":
            edges.add(target.parent.name)
        else:
            edges.add(Path(os.path.relpath(target, folder)).as_posix())
    return edges


@pytest.mark.parametrize("skill", sorted(SKILLS))
def test_skill_hand_off_and_reference_links_are_preserved(skill):
    assert skill_link_edges(skill) == SKILL_LINK_GRAPH[skill]


@pytest.mark.parametrize("skill", sorted(SKILLS))
def test_every_progressive_reference_is_reachable_from_its_skill(skill):
    folder = ROOT / "skills" / skill
    references = {
        path.relative_to(folder).as_posix() for path in folder.glob("references/*.md")
    }
    assert references <= skill_link_edges(skill)


def test_markdown_link_check_observes_missing_files_and_ignores_code(tmp_path):
    document = tmp_path / "SKILL.md"
    document.write_text("[Missing](references/not%20here.md)\n\n```text\n[x](fake.md)\n```\n")
    targets = list(relative_targets(document))
    assert targets == [tmp_path / "references" / "not here.md"]
    assert not targets[0].exists()


SNIPPET = ROOT / "AGENTS.snippet.md"
WORK_TREE_REPORT = ROOT / "skills" / "project-coordinator" / "references" / "coordinator-work-tree.md"


def fences(document, info):
    tokens = MarkdownIt().parse(document.read_text(encoding="utf-8"))
    return [token for token in tokens if token.type == "fence" and token.info == info]


def test_shipped_mermaid_diagrams_pass_structural_check():
    report = WORK_TREE_REPORT
    assert report.is_file(), f"Missing shipped Mermaid report: {report.relative_to(ROOT).as_posix()}"
    documents = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), *SKILL_DOCS]
    diagrams = {
        path.relative_to(ROOT).as_posix(): sum(
            token.type == "fence" and token.info.split()[:1] == ["mermaid"]
            for token in MarkdownIt().parse(path.read_text(encoding="utf-8"))
        )
        for path in documents
    }
    paths = sorted(path for path, count in diagrams.items() if count)
    assert report.relative_to(ROOT).as_posix() in paths
    result = subprocess.run(
        [sys.executable, "scripts/check-mermaid-diagrams.py", *paths],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"blocks checked: {sum(diagrams.values())};" in result.stdout


def test_mermaid_check_rejects_changed_id_for_a_recurring_entity():
    original = WORK_TREE_REPORT.read_text(encoding="utf-8")
    worker = 'WA1["Worker: A1"]'
    assert original.count(worker) > 1
    with TemporaryDirectory() as directory:
        report = Path(directory) / WORK_TREE_REPORT.name
        report.write_text(original.replace(worker, 'WA1new["Worker: A1"]', 1), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "scripts/check-mermaid-diagrams.py", str(report)],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "entity 'Worker: A1' has multiple IDs: WA1, WA1new" in result.stdout


def check_report_subgraphs(opening, closing):
    """Wrap the shipped first panel in a disposable report, then run the CLI."""
    original = WORK_TREE_REPORT.read_text(encoding="utf-8")
    before, body = original.split("```mermaid\nflowchart TB\n", 1)
    panel, after = body.split("```", 1)
    with TemporaryDirectory() as directory:
        report = Path(directory) / WORK_TREE_REPORT.name
        report.write_text(
            before + "```mermaid\nflowchart TB\n" + opening + panel + closing + "```" + after,
            encoding="utf-8",
        )
        return subprocess.run(
            [sys.executable, "scripts/check-mermaid-diagrams.py", str(report)],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )


def record_checker_result(case, result, expected):
    # pytest -s exposes the complete per-mutation evidence for review.
    print(f"{case}: expected exit {expected}; actual exit {result.returncode}")
    print(result.stdout, end="")
    print(result.stderr, end="")


@pytest.mark.parametrize("opening,closing,diagnostic", [
    pytest.param('  subgraph Root ["unclosed"\n', "  end\n", "invalid subgraph declaration", id="reviewer-missing-bracket"),
    pytest.param('  subgraph Root "unclosed\n', "  end\n", "unbalanced quotes", id="unclosed-quote"),
    pytest.param("  subgraph Root\n", "  end\n  end\n", "'end' without subgraph", id="extra-end"),
    pytest.param("  subgraph Root\n", "", "subgraph not closed", id="missing-end"),
    pytest.param("  subgraph Root\n  subgraph Root\n", "  end\n  end\n", "duplicate subgraph identifier", id="duplicate-identifier"),
    pytest.param("  subgraph Root\n  end\n  subgraph Root\n", "  end\n", "duplicate subgraph identifier", id="duplicate-sibling"),
    pytest.param("  subgraph\n", "  end\n", "invalid subgraph declaration", id="missing-identifier"),
    pytest.param('  subgraph 2Root ["Label"]\n', "  end\n", "invalid subgraph declaration", id="invalid-identifier"),
    pytest.param('  subgraph Root ["Label"] trailing\n', "  end\n", "invalid subgraph declaration", id="trailing-text"),
    pytest.param("  subgraph Root [Label\n", "  end\n", "invalid subgraph declaration", id="unclosed-unquoted-label"),
    pytest.param('  subgraph Root ["Label]\n', "  end\n", "invalid subgraph declaration", id="unclosed-bracketed-quote"),
])
def test_mermaid_check_rejects_invalid_subgraphs(opening, closing, diagnostic, request):
    result = check_report_subgraphs(opening, closing)
    record_checker_result(request.node.callspec.id, result, 1)
    assert result.returncode == 1, result.stdout + result.stderr
    assert diagnostic in result.stdout


@pytest.mark.parametrize("declaration", [
    "Root", 'Root "Root label"', "Root [Root label]", 'Root ["Root label"]',
    'Root["Root label"]', 'Root_2\t["Root label"]',
])
def test_mermaid_check_accepts_valid_nested_subgraphs(declaration):
    result = check_report_subgraphs(
        f"  subgraph {declaration}\n    subgraph Child [Child label]\n",
        "    end\n  end\n",
    )
    record_checker_result(declaration, result, 0)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "blocks checked: 7; stable IDs: 25; errors: 0" in result.stdout


def test_agents_snippet_names_the_shipped_skills():
    references = {
        child.content
        for token in MarkdownIt().parse(SNIPPET.read_text(encoding="utf-8"))
        for child in token.children or ()
        if child.type == "code_inline"
    }
    shipped = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}
    assert references == shipped


def test_agents_snippet_is_concise_and_matches_readme_byte_for_byte():
    assert SNIPPET.is_file() and not SNIPPET.is_symlink()
    raw = SNIPPET.read_bytes()
    text = raw.decode("utf-8")
    assert text.strip()
    # Concise trigger only: detailed workflow steps belong in skills/*/SKILL.md.
    assert text.endswith("\n") and not text.startswith(("\n", " "))
    assert len(text.splitlines()) <= 10 and len(raw) <= 800
    # Paste-ready: no HTML comment (managed block) delimiters.
    assert "<!--" not in text and "-->" not in text
    readme = fences(ROOT / "README.md", "text")
    assert len(readme) == 1
    assert readme[0].content == text


def test_agents_managed_block_matches_canonical_snippet():
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    blocks = re.findall(
        r"(?m)^<!-- agrein:begin -->\n(.*?)^<!-- agrein:end -->$",
        agents,
        flags=re.DOTALL,
    )
    assert len(blocks) == 1
    assert blocks[0] == SNIPPET.read_text(encoding="utf-8")


def test_quickstart_includes_canonical_agents_snippet():
    quickstart = ROOT / "docs" / "quickstart.md"
    assert fences(quickstart, "text") == []
    (include,) = fences(quickstart, "{literalinclude} ../AGENTS.snippet.md")
    assert include.content == ":language: text\n"
    assert (quickstart.parent / "../AGENTS.snippet.md").resolve() == SNIPPET


def test_quickstart_lists_native_invocations_for_every_skill():
    text = (ROOT / "docs" / "quickstart.md").read_text(encoding="utf-8")
    for skill in SKILLS:
        assert f"`${skill}`" in text
        assert f"`/agrein:{skill}`" in text
        assert f"`/{skill}`" in text
    assert "workstream-coordinator" not in text
    assert "portfolio-coordinator" not in text


def test_howhard_description_stays_within_limit_and_drops_removed_skill():
    text = (ROOT / ".howhard-description").read_text(encoding="utf-8").strip()
    assert 0 < len(text) <= 1000
    assert re.search(r"\bworkstream\b", text, re.IGNORECASE) is None
    assert "portfolio-coordinator" not in text


def verify_contributor_instruction_link(root: Path, *, platform: str = sys.platform) -> None:
    """Verify CLAUDE.md points to AGENTS.md as a symlink, or plain-file target on Windows."""
    link = root / "CLAUDE.md"
    agents = root / "AGENTS.md"
    assert agents.is_file()
    if link.is_symlink():
        assert link.readlink() == Path("AGENTS.md")
        assert link.resolve() == agents.resolve()
        assert link.read_bytes() == agents.read_bytes()
        return
    if platform != "win32":
        raise AssertionError(f"Expected {link} to be a symlink on {platform}")
    assert link.is_file() and not link.is_symlink()
    assert link.read_text(encoding="utf-8").strip() == "AGENTS.md"


def test_contributor_symlink_resolves_to_canonical_instructions():
    verify_contributor_instruction_link(ROOT)


@pytest.mark.parametrize("content", ["AGENTS.md", "AGENTS.md\n", "AGENTS.md\r\n"])
def test_contributor_instruction_link_windows_plain_file_materialization(tmp_path, content):
    (tmp_path / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_bytes(content.encode("utf-8"))
    verify_contributor_instruction_link(tmp_path, platform="win32")
    with pytest.raises(AssertionError, match="symlink"):
        verify_contributor_instruction_link(tmp_path, platform="linux")


@pytest.mark.parametrize("content", [None, "", "OTHER.md", "# Stale copy\n"])
def test_contributor_instruction_link_windows_rejects_wrong_target_or_missing(tmp_path, content):
    (tmp_path / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
    if content is not None:
        (tmp_path / "CLAUDE.md").write_text(content, encoding="utf-8")
    with pytest.raises(AssertionError):
        verify_contributor_instruction_link(tmp_path, platform="win32")


def test_contributor_instruction_link_windows_accepts_real_symlink(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
    try:
        (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    except OSError:
        pytest.skip("Host does not allow creating symlinks")
    verify_contributor_instruction_link(tmp_path, platform="win32")
    verify_contributor_instruction_link(tmp_path, platform="linux")


FAKE_CLIENT = '''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

host = Path(sys.argv[0]).name
args = sys.argv[1:]
root = Path(args[2])
strict = "--strict" in args
with open(os.environ["AGREIN_TEST_LOG"], "a") as log:
    log.write(json.dumps({"host": host, "args": args}) + "\\n")
case = os.environ["AGREIN_TEST_CASE"]
if host == "claude":
    assert args == ["plugin", "validate", str(root), "--strict"]
    assert (root / ".claude-plugin" / "marketplace.json").is_file()
    sys.exit(9 if case == "claude-exit" else 0)
assert args[:2] == ["plugin", "validate"]
assert args[-1] == "--json"
if strict:
    assert set(p.name for p in root.iterdir()) == {
        ".antigravity-plugin", "skills", "AGENTS.snippet.md"
    }
    snippet = root / "AGENTS.snippet.md"
    assert snippet.read_bytes() == (Path.cwd() / "AGENTS.snippet.md").read_bytes()
    assert (root / ".antigravity-plugin" / "plugin.json").is_file()
    assert {p.parent.name for p in root.glob("skills/*/SKILL.md")} == {
        "project-coordinator",
        "ticket-delivery",
        "epic-queue",
        "bug-investigation",
        "owner-escalation",
        "status-report",
        "handoff",
    }
    if case == "strict-exit":
        sys.exit(8)
elif case == "checkout-exit":
    sys.exit(7)
if case == "invalid-json":
    print("invalid JSON")
    sys.exit(0)
findings = [] if strict else [{"severity": "warning", "message": "ignored contributor file"}]
if case == "checkout-error" and not strict:
    findings = [{"severity": "error", "message": "rejected skill"}]
if case == "strict-warning" and strict:
    findings = [{"severity": "warning", "message": "ignored payload field"}]
if case == "strict-error" and strict:
    findings = [{"severity": "error", "message": "rejected payload"}]
count = 7
if (case == "checkout-count" and not strict) or (case == "strict-count" and strict):
    count = 4
hooks_count = 0
if (case == "checkout-hooks-count" and not strict) or (case == "strict-hooks-count" and strict):
    hooks_count = 1
print(json.dumps({"components": {"skills": count, "hooks": hooks_count}, "findings": findings}))
'''


@pytest.fixture
def native_check(tmp_path, request):
    # Use a disposable package with the real instruction symlink and script.
    directory = TemporaryDirectory(dir=tmp_path)
    request.addfinalizer(directory.cleanup)
    scratch = Path(directory.name)
    package = scratch / "agrein-ticket-test-package"
    package.mkdir()
    for folder in ("skills", ".agents", ".claude-plugin", ".antigravity-plugin", "scripts"):
        shutil.copytree(ROOT / folder, package / folder)
    for file in ("plugin.json", "AGENTS.md", "AGENTS.snippet.md"):
        shutil.copy2(ROOT / file, package / file)
    try:
        (package / "CLAUDE.md").symlink_to("AGENTS.md")
        was_symlink = True
    except OSError:
        if sys.platform != "win32":
            raise
        (package / "CLAUDE.md").write_text("AGENTS.md", encoding="utf-8")
        was_symlink = False
    binaries = scratch / "bin"
    binaries.mkdir()
    for host in ("claude", "agy"):
        binary = binaries / host
        binary.write_text(FAKE_CLIENT, encoding="utf-8")
        binary.chmod(0o755)
        if sys.platform == "win32":
            cmd = binaries / f"{host}.cmd"
            cmd.write_text(f'@echo off\r\n"{sys.executable}" "{binary}" %*\r\n', encoding="utf-8")
    log = scratch / "native-calls.jsonl"

    def run(case, *, without=(), edit=None):
        for name in without:
            (package / name).unlink()
        if edit is not None:
            edit(package)
        env = {
            **os.environ,
            "PATH": str(binaries) + os.pathsep + os.environ["PATH"],
            "TMPDIR": str(scratch),
            "TEMP": str(scratch),
            "TMP": str(scratch),
            "AGREIN_TEST_LOG": str(log),
            "AGREIN_TEST_CASE": case,
        }
        result = subprocess.run(
            [sys.executable, str(package / "scripts" / "check-plugins.py")],
            cwd=package, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        # Validation must never rewrite the checkout or leave a temporary payload.
        assert (package / "CLAUDE.md").is_symlink() is was_symlink
        verify_contributor_instruction_link(package)
        assert not list(scratch.glob("agrein-ticket-test-package-native-plugin-*"))
        return result, calls

    return run


def test_native_check_runs_all_hosts_and_cleans_payload(native_check):
    result, calls = native_check("success")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call["host"] for call in calls] == ["claude", "agy", "agy"]
    assert "--strict" not in calls[1]["args"]
    assert "--strict" in calls[2]["args"]
    assert not Path(calls[2]["args"][2]).exists()


@pytest.mark.parametrize("case,call_count", [
    ("claude-exit", 1), ("checkout-exit", 2), ("checkout-error", 2),
    ("checkout-count", 2), ("checkout-hooks-count", 2), ("invalid-json", 2),
    ("strict-exit", 3), ("strict-warning", 3), ("strict-error", 3),
    ("strict-count", 3), ("strict-hooks-count", 3),
])
def test_native_check_rejects_failed_or_inconsistent_validations(native_check, case, call_count):
    result, calls = native_check(case)
    assert result.returncode != 0
    assert len(calls) == call_count


def test_native_check_rejects_disagreeing_manifest_versions(native_check):
    def disagree(package):
        manifest = package / ".antigravity-plugin" / "plugin.json"
        data = load_json(manifest)
        data["version"] = "9.9.9"
        manifest.write_text(json.dumps(data), encoding="utf-8")

    result, calls = native_check("success", edit=disagree)
    assert result.returncode != 0
    assert "disagree" in result.stderr
    # The version check runs before any host validator is invoked.
    assert calls == []


def test_native_check_rejects_unshipped_skill_in_intake(native_check):
    def name_unshipped_skill(package):
        snippet = package / "AGENTS.snippet.md"
        text = snippet.read_text(encoding="utf-8")
        snippet.write_text(text.replace("ticket-delivery", "unshipped-skill"), encoding="utf-8")

    result, calls = native_check("success", edit=name_unshipped_skill)
    assert result.returncode != 0, result.stdout + result.stderr
    assert "AGENTS.snippet.md" in result.stderr
    assert "unshipped-skill" in result.stderr
    assert calls == []


def test_native_check_rejects_unshipped_skill_named_by_a_skill(native_check):
    def name_unshipped_skill(package):
        skill = package / "skills" / "project-coordinator" / "SKILL.md"
        with skill.open("a", encoding="utf-8") as document:
            document.write("\nUse [unshipped-skill](../ticket-delivery/SKILL.md).\n")

    result, calls = native_check("success", edit=name_unshipped_skill)
    assert result.returncode != 0, result.stdout + result.stderr
    assert "project-coordinator/SKILL.md" in result.stderr
    assert "unshipped-skill" in result.stderr
    assert calls == []


def test_native_check_rejects_unshipped_inline_skill_reference(native_check):
    def name_unshipped_skill(package):
        skill = package / "skills" / "ticket-delivery" / "SKILL.md"
        with skill.open("a", encoding="utf-8") as document:
            document.write("\nFor a defect, use `unshipped-skill`.\n")

    result, calls = native_check("success", edit=name_unshipped_skill)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "skills/ticket-delivery/SKILL.md names unshipped skill 'unshipped-skill'" in result.stderr
    assert calls == []


def test_native_check_rejects_digit_suffixed_inline_skill_in_description(native_check):
    def name_unshipped_skill(package):
        skill = package / "skills" / "status-report" / "SKILL.md"
        original = skill.read_text(encoding="utf-8")
        assert "`status-report`" in original.split("---", 2)[1]
        skill.write_text(original.replace("`status-report`", "`status-report2`", 1), encoding="utf-8")

    result, calls = native_check("success", edit=name_unshipped_skill)
    record_checker_result("description-status-report2", result, 1)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "names unshipped skill 'status-report2'" in result.stderr
    assert calls == []


@pytest.mark.parametrize("name", sorted(SKILLS))
def test_native_check_rejects_digit_suffixed_inline_skill_ids(native_check, name):
    unknown = name + "2"

    def name_unshipped_skill(package):
        skill = package / "skills" / name / "SKILL.md"
        with skill.open("a", encoding="utf-8") as document:
            document.write(f"\nUse `{unknown}`.\n")

    result, calls = native_check("success", edit=name_unshipped_skill)
    record_checker_result(unknown, result, 1)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"names unshipped skill {unknown!r}" in result.stderr
    assert calls == []


@pytest.mark.parametrize("unknown", [
    "2status-report", "status2-report", "status-report-2", "unshipped", "123",
    "status-reports", "agrein:status-report2",
])
def test_native_check_rejects_unshipped_ids_across_name_grammar(native_check, unknown):
    def name_unshipped_skill(package):
        skill = package / "skills" / "status-report" / "SKILL.md"
        with skill.open("a", encoding="utf-8") as document:
            document.write(f"\nUse `{unknown}`.\n")

    result, calls = native_check("success", edit=name_unshipped_skill)
    record_checker_result(unknown, result, 1)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"names unshipped skill {unknown.removeprefix('agrein:')!r}" in result.stderr
    assert calls == []


def test_native_check_rejects_link_to_checkout_only_file(native_check):
    def link_to_checkout_only_file(package):
        docs = package / "docs"
        docs.mkdir()
        (docs / "checkout only.md").write_text("# Checkout only\n", encoding="utf-8")
        skill = package / "skills" / "project-coordinator" / "SKILL.md"
        with skill.open("a", encoding="utf-8") as document:
            document.write("\nSee [checkout guide](../../docs/checkout%20only.md#checkout-only).\n")

    result, calls = native_check("success", edit=link_to_checkout_only_file)
    assert result.returncode != 0, result.stdout + result.stderr
    assert (
        "skills/project-coordinator/SKILL.md links to an unshipped file: "
        "../../docs/checkout%20only.md" in result.stderr
    )
    assert calls == []


def test_native_check_rejects_missing_intake_before_host_validation(native_check):
    result, calls = native_check("success", without=("AGENTS.snippet.md",))
    assert result.returncode != 0
    assert "AGENTS.snippet.md" in result.stderr
    assert calls == []


def test_native_check_handles_plain_file_claude_md_without_modifying_it(tmp_path):
    package = tmp_path / "agrein-ticket-test-plain-claude"
    package.mkdir()
    for folder in ("skills", ".agents", ".claude-plugin", ".antigravity-plugin", "scripts"):
        shutil.copytree(ROOT / folder, package / folder)
    for file in ("plugin.json", "AGENTS.md", "AGENTS.snippet.md"):
        shutil.copy2(ROOT / file, package / file)
    (package / "CLAUDE.md").write_text("AGENTS.md", encoding="utf-8")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for host in ("claude", "agy"):
        binary = binaries / host
        binary.write_text(FAKE_CLIENT, encoding="utf-8")
        binary.chmod(0o755)
        if sys.platform == "win32":
            cmd = binaries / f"{host}.cmd"
            cmd.write_text(f'@echo off\r\n"{sys.executable}" "{binary}" %*\r\n', encoding="utf-8")
    log = tmp_path / "native-calls.jsonl"
    env = {
        **os.environ,
        "PATH": str(binaries) + os.pathsep + os.environ["PATH"],
        "TMPDIR": str(tmp_path),
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        "AGREIN_TEST_LOG": str(log),
        "AGREIN_TEST_CASE": "success",
    }
    result = subprocess.run(
        [sys.executable, str(package / "scripts" / "check-plugins.py")],
        cwd=package, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (package / "CLAUDE.md").is_symlink()
    verify_contributor_instruction_link(package, platform="win32")


def test_no_unused_host_specific_skill_copies():
    canonical = {path.read_bytes() for path in (ROOT / "skills").rglob("*.md")}
    for host_root in (".claude-plugin", ".antigravity-plugin", ".agents"):
        for path in (ROOT / host_root).rglob("*"):
            assert path.name != "skills", f"Duplicate host skill tree: {path}"
            if path.is_file():
                assert path.name != "SKILL.md", f"Duplicate host skill entry: {path}"
                assert path.read_bytes() not in canonical, f"Duplicate host skill copy: {path}"


def test_check_executes_every_required_stage(tmp_path):
    if sys.platform == "win32" and shutil.which("bash") is None:
        pytest.skip("bash not available on Windows")
    python = tmp_path / "python"
    python.write_text(f"#!{sys.executable}\nimport json, os, sys\nwith open(os.environ['CHECK_CALLS'], 'a') as log:\n    log.write(json.dumps(sys.argv[1:]) + '\\n')\n")
    python.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    subprocess.run(["bash", str(ROOT / "scripts/check")], check=True, env={
        **os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "CHECK_CALLS": str(log),
    }, capture_output=True, text=True)
    assert [json.loads(line) for line in log.read_text().splitlines()] == [
        ["-m", "pytest", "-q"],
        ["scripts/check-plugins.py"],
        ["-m", "sphinx", "-W", "--keep-going", "-b", "html", "docs", "docs/_build/html"],
    ]


def test_agcoord_local_image_contract() -> None:
    import tomllib

    agcoord_toml = tomllib.loads((ROOT / "agcoord.toml").read_text(encoding="utf-8"))
    gate = agcoord_toml["gate"]
    assert gate["command"] == ["bash", "scripts/check"]
    assert gate["local_image"] is True
    assert "no_overflow" not in gate
    assert "environment" not in gate

    gate_resources = gate["resources"]
    assert gate_resources["cpu"] >= 2
    assert gate_resources["memory"]
    assert gate_resources["tmpfs"]
    assert gate_resources["tmpfs_inodes"] >= 65536

    run_cfg = agcoord_toml["run"]
    assert run_cfg["local_image"] is True
    assert "no_overflow" not in run_cfg
    run_resources = run_cfg["resources"]
    assert run_resources["tmpfs"]["default"]
    assert run_resources["tmpfs_inodes"]["default"] >= 65536

    overflow = json.loads((ROOT / ".agcoord" / "overflow.json").read_text(encoding="utf-8"))
    assert overflow == {"dockerfile": ".agcoord/Dockerfile", "context": "."}

    dockerfile = (ROOT / ".agcoord" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile
    assert "COPY requirements-check.txt" in dockerfile
    assert "COPY . " not in dockerfile
    assert "/usr/local/bin/claude" in dockerfile
    assert "/usr/local/bin/agy" in dockerfile
