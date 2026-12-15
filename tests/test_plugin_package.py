"""Observable package contracts and native-validator orchestration behavior."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
SKILLS = {
    "ticket-delivery",
    "epic-queue",
    "bug-investigation",
    "owner-escalation",
    "handoff",
    "workstream-coordinator",
}
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json")
SKILL_DOCS = sorted((ROOT / "skills").rglob("*.md"))


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("manifest", MANIFESTS)
def test_manifest_contract(manifest):
    data = load_json(ROOT / manifest)
    assert isinstance(data, dict)
    assert data["name"] == "agrein"
    assert data["version"] == "0.6.0"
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
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", metadata["name"])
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
    "ticket-delivery": {
        "epic-queue", "bug-investigation", "owner-escalation", "handoff",
        "references/worktrees-and-cleanup.md", "references/independent-review.md",
        "references/github-workflow.md",
    },
    "epic-queue": {
        "bug-investigation", "owner-escalation", "ticket-delivery",
        "workstream-coordinator", "references/github-sub-issues.md",
        "references/coordination.md",
    },
    "bug-investigation": {"owner-escalation", "ticket-delivery"},
    "owner-escalation": {
        "ticket-delivery", "handoff", "references/worked-rulings-and-gates.md",
    },
    "handoff": {
        "ticket-delivery",
        "owner-escalation",
        "references/worked-handoff.md",
        "references/automatic-handoff.md",
    },
    "workstream-coordinator": {
        "ticket-delivery", "epic-queue", "owner-escalation", "handoff",
        "references/github-projects.md",
    },
}


def skill_link_edges(skill):
    folder = ROOT / "skills" / skill
    edges = set()
    for target in relative_targets(folder / "SKILL.md"):
        if target.name == "SKILL.md" and target.parent.parent == ROOT / "skills":
            edges.add(target.parent.name)
        else:
            edges.add(target.relative_to(folder).as_posix())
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


def fences(document, info):
    tokens = MarkdownIt().parse(document.read_text(encoding="utf-8"))
    return [token for token in tokens if token.type == "fence" and token.info == info]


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
    assert readme[0].content.encode("utf-8") == raw


def test_agents_managed_block_matches_canonical_snippet():
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    blocks = re.findall(
        r"(?m)^<!-- agrein:begin -->\n(.*?)^<!-- agrein:end -->$",
        agents,
        flags=re.DOTALL,
    )
    assert len(blocks) == 1
    assert blocks[0].encode("utf-8") == SNIPPET.read_bytes()


def test_quickstart_includes_canonical_agents_snippet():
    quickstart = ROOT / "docs" / "quickstart.md"
    assert fences(quickstart, "text") == []
    (include,) = fences(quickstart, "{literalinclude} ../AGENTS.snippet.md")
    assert include.content == ":language: text\n"
    assert (quickstart.parent / "../AGENTS.snippet.md").resolve() == SNIPPET


def test_contributor_symlink_resolves_to_canonical_instructions():
    link = ROOT / "CLAUDE.md"
    if (ROOT / "PKG-INFO").is_file() and not (ROOT / ".git").exists():
        # Setuptools materializes symlinks as regular files in a source archive.
        assert link.is_file()
    else:
        assert link.is_symlink()
        assert link.readlink() == Path("AGENTS.md")
        assert link.resolve() == ROOT / "AGENTS.md"
    assert link.read_bytes() == (ROOT / "AGENTS.md").read_bytes()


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
        ".antigravity-plugin", "skills", "AGENTS.snippet.md", "hooks.json"
    }
    snippet = root / "AGENTS.snippet.md"
    assert snippet.read_bytes() == (Path.cwd() / "AGENTS.snippet.md").read_bytes()
    assert (root / "hooks.json").read_bytes() == (Path.cwd() / "hooks.json").read_bytes()
    assert (root / ".antigravity-plugin" / "plugin.json").is_file()
    assert {p.parent.name for p in root.glob("skills/*/SKILL.md")} == {
        "ticket-delivery",
        "epic-queue",
        "bug-investigation",
        "owner-escalation",
        "handoff",
        "workstream-coordinator",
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
count = 6
if (case == "checkout-count" and not strict) or (case == "strict-count" and strict):
    count = 4
hooks_count = 1
if (case == "checkout-hooks-count" and not strict) or (case == "strict-hooks-count" and strict):
    hooks_count = 0
print(json.dumps({"components": {"skills": count, "hooks": hooks_count}, "findings": findings}))
'''


@pytest.fixture
def native_check(tmp_path):
    # Use a disposable package with the real instruction symlink and script.
    package = tmp_path / "agrein-ticket-test-package"
    package.mkdir()
    for folder in ("skills", "hooks", ".agents", ".claude-plugin", ".antigravity-plugin", "scripts"):
        shutil.copytree(ROOT / folder, package / folder)
    for file in ("plugin.json", "hooks.json", "AGENTS.md", "AGENTS.snippet.md"):
        shutil.copy2(ROOT / file, package / file)
    (package / "CLAUDE.md").symlink_to("AGENTS.md")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for host in ("claude", "agy"):
        binary = binaries / host
        binary.write_text(FAKE_CLIENT)
        binary.chmod(0o755)
    log = tmp_path / "native-calls.jsonl"

    def run(case, *, without=()):
        for name in without:
            (package / name).unlink()
        env = {
            **os.environ,
            "PATH": str(binaries) + os.pathsep + os.environ["PATH"],
            "TMPDIR": str(tmp_path),
            "AGREIN_TEST_LOG": str(log),
            "AGREIN_TEST_CASE": case,
        }
        result = subprocess.run(
            [sys.executable, str(package / "scripts" / "check-plugins.py")],
            cwd=package, env=env, capture_output=True, text=True, timeout=30,
        )
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        # Validation must never rewrite the checkout or leave a temporary payload.
        assert (package / "CLAUDE.md").is_symlink()
        assert (package / "CLAUDE.md").read_bytes() == (ROOT / "AGENTS.md").read_bytes()
        assert not list(tmp_path.glob("agrein-ticket-test-package-native-plugin-*"))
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


@pytest.mark.parametrize("missing_file", ["AGENTS.snippet.md", "hooks.json"])
def test_native_check_fails_without_strict_payload_file_before_strict_validation(native_check, missing_file):
    result, calls = native_check("success", without=(missing_file,))
    assert result.returncode != 0
    assert missing_file in result.stderr
    assert [call["host"] for call in calls] == ["claude", "agy"]


def test_hook_manifests_declare_expected_events_and_commands():
    agy_hooks = load_json(ROOT / "hooks.json")
    assert set(agy_hooks) == {"agrein-topology"}
    group = agy_hooks["agrein-topology"]
    assert set(group) == {"SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "Stop"}
    assert group["SessionStart"][0]["command"] == "agrein hook session-start --host agy"
    assert group["PreInvocation"][0]["command"] == "agrein hook pre-invocation --host agy"
    assert group["PreToolUse"][0]["matcher"] == "swarm|invoke_subagent|run_command"
    assert group["PreToolUse"][0]["hooks"][0]["command"] == "agrein hook pre-tool --host agy"
    assert group["PostToolUse"][0]["matcher"] == "swarm|invoke_subagent|manage_subagents|run_command"
    assert group["PostToolUse"][0]["hooks"][0]["command"] == "agrein hook post-tool --host agy"
    assert group["Stop"][0]["command"] == "agrein hook stop --host agy"

    shared_hooks = load_json(ROOT / "hooks" / "hooks.json")
    assert set(shared_hooks["hooks"]) == {"SessionStart", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"}
    assert shared_hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"] == "agrein hook session-start"
    assert shared_hooks["hooks"]["PreToolUse"][0]["matcher"] == "Agent|Bash|spawn_agent"
    assert shared_hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "agrein hook pre-tool"
    assert shared_hooks["hooks"]["PostToolUse"][0]["matcher"] == "Agent|Bash|TaskStop|spawn_agent|close_agent"
    assert shared_hooks["hooks"]["PostToolUse"][0]["hooks"][0]["command"] == "agrein hook post-tool"
    assert shared_hooks["hooks"]["Stop"][0]["hooks"][0]["command"] == "agrein hook stop"
    assert shared_hooks["hooks"]["SessionEnd"][0]["hooks"][0]["command"] == "agrein hook session-end"


def test_no_unused_host_specific_skill_copies():
    canonical = {path.read_bytes() for path in (ROOT / "skills").rglob("*.md")}
    for host_root in (".claude-plugin", ".antigravity-plugin", ".agents"):
        for path in (ROOT / host_root).rglob("*"):
            assert path.name != "skills", f"Duplicate host skill tree: {path}"
            if path.is_file():
                assert path.name != "SKILL.md", f"Duplicate host skill entry: {path}"
                assert path.read_bytes() not in canonical, f"Duplicate host skill copy: {path}"


def verifier_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("verify_wheel", ROOT / "scripts" / "verify-wheel.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_python_build_metadata_contract():
    import tomllib

    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert data["build-system"] == {"requires": ["setuptools>=77"], "build-backend": "setuptools.build_meta"}
    assert data["project"]["requires-python"] == ">=3.11"
    assert data["project"]["dependencies"] == []
    extras = data["project"]["optional-dependencies"]
    assert set(extras) == {"test", "docs"}
    assert set(extras["test"]) == {"pytest>=8", "PyYAML>=6", "markdown-it-py>=3", "build>=1.2", "setuptools>=77"}
    assert set(extras["docs"]) == {"sphinx>=8", "myst-parser>=4", "furo"}


@pytest.mark.parametrize("change", ["python-floor", "test-extra", "docs-extra", "runtime-dependency"])
def test_wheel_verifier_rejects_wrong_metadata(tmp_path, change):
    import zipfile

    verifier = verifier_module()
    metadata = "Version: 0.6.0\nRequires-Python: >=3.11\nProvides-Extra: test\nProvides-Extra: docs\n"
    if change == "python-floor":
        metadata = metadata.replace(">=3.11", ">=3.10")
    elif change in ("test-extra", "docs-extra"):
        metadata = metadata.replace(f"Provides-Extra: {change.split('-')[0]}\n", "")
    else:
        metadata += "Requires-Dist: dependency\n"
    wheel = tmp_path / "test.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path in (ROOT / "src" / "agrein").glob("*"):
            if path.is_file():
                archive.writestr("agrein/" + path.name, path.read_bytes())
        archive.writestr("agrein-0.6.0.dist-info/METADATA", metadata)
        archive.writestr("agrein-0.6.0.dist-info/entry_points.txt", "[console_scripts]\nagrein = agrein.cli:main\n")
    with pytest.raises(AssertionError):
        verifier.check_wheel(wheel, "0.6.0")


@pytest.mark.parametrize("missing", [
    "CLAUDE.md",
    ".howhard-description",
    "docs/cli.md",
    "hooks.json",
    "hooks/hooks.json",
    "skills/ticket-delivery/references/github-workflow.md",
    "src/agrein/hooks.py",
    "src/agrein/validation.py",
])
def test_sdist_verifier_rejects_any_missing_package_file(tmp_path, missing):
    import tarfile

    sdist = tmp_path / "test.tar.gz"
    # A complete disposable archive, minus one real file, avoids rebuilding in tests.
    paths = [ROOT / name for name in ("AGENTS.md", "CLAUDE.md", "AGENTS.snippet.md", "README.md",
                                      "CHANGELOG.md", "LICENSE", "pyproject.toml", ".howhard-description", "plugin.json",
                                      "hooks.json", "MANIFEST.in", ".readthedocs.yaml", "agcoord.toml", "gardenia.toml")]
    for folder in ("skills", "hooks", "docs", "scripts", "tests", "src/agrein", ".agents", ".claude-plugin", ".antigravity-plugin"):
        paths.extend(p for p in (ROOT / folder).rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts and "_build" not in p.parts)
    with tarfile.open(sdist, "w:gz", dereference=True) as archive:
        for path in paths:
            name = path.relative_to(ROOT).as_posix()
            if name != missing:
                archive.add(path, arcname="agrein-0.6.0/" + name, recursive=False)
    with pytest.raises(AssertionError, match=re.escape(missing)):
        verifier_module().check_sdist(sdist, "0.6.0")


@pytest.fixture
def symlinked_tmpdir(tmp_path, monkeypatch):
    """Route ``tempfile`` through a symlink, as agc's tmpfs and macOS /var/folders do."""
    import tempfile

    real = tmp_path / "real-tmp"
    real.mkdir()
    (tmp_path / "linked-tmp").symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "linked-tmp"))
    monkeypatch.setattr(tempfile, "tempdir", None)  # gettempdir() caches its first answer
    return real


def disposable_wheel(directory, version):
    """Write an installable wheel of the checkout's package without invoking a build backend."""
    import zipfile

    dist_info = f"agrein-{version}.dist-info"
    members = {f"agrein/{path.name}": path.read_bytes() for path in (ROOT / "src" / "agrein").iterdir() if path.is_file()}
    members[f"{dist_info}/METADATA"] = f"Metadata-Version: 2.1\nName: agrein\nVersion: {version}\n".encode()
    members[f"{dist_info}/WHEEL"] = b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    members[f"{dist_info}/entry_points.txt"] = b"[console_scripts]\nagrein = agrein.cli:main\n"
    members[f"{dist_info}/RECORD"] = "".join(f"{name},,\n" for name in (*members, f"{dist_info}/RECORD")).encode()
    wheel = directory / f"agrein-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return wheel


def test_wheel_smoke_test_passes_canonical_roots_under_symlinked_tmpdir(tmp_path, symlinked_tmpdir):
    verifier = verifier_module()
    version = verifier.read_checkout_version()
    # agrein fail-closes on symlinks in capture_root/state_root, so the smoke test must hand it real paths.
    verifier.smoke_test_installed_wheel(disposable_wheel(tmp_path, version), version)
    assert list(symlinked_tmpdir.iterdir()) == []


def test_unpacked_sdist_suite_runs_from_canonical_path_under_symlinked_tmpdir(tmp_path, symlinked_tmpdir):
    import io
    import tarfile

    verifier = verifier_module()
    version = verifier.read_checkout_version()
    probe = b"""import os
from pathlib import Path


def test_source_root_has_no_symlink_component():
    src = Path(os.environ["PYTHONPATH"])
    linked = [str(path) for path in (src, *src.parents) if path.is_symlink()]
    assert not linked, f"refusing symlink at {linked}"
"""
    sdist = tmp_path / "probe.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        for name, data in (("CLAUDE.md", b"same\n"), ("AGENTS.md", b"same\n"), ("tests/test_probe.py", probe)):
            member = tarfile.TarInfo(f"agrein-{version}/{name}")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    verifier.test_unpacked_sdist(sdist, version)
    assert list(symlinked_tmpdir.iterdir()) == []


def test_check_executes_every_required_stage(tmp_path):
    python = tmp_path / "python"
    python.write_text(f"#!{sys.executable}\nimport json, os, sys\nwith open(os.environ['CHECK_CALLS'], 'a') as log:\n    log.write(json.dumps(sys.argv[1:]) + '\\n')\n")
    python.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    subprocess.run(["bash", str(ROOT / "scripts/check")], check=True, env={
        **os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "CHECK_CALLS": str(log),
    }, capture_output=True, text=True)
    assert [json.loads(line) for line in log.read_text().splitlines()] == [
        ["-m", "pytest", "-q"], ["-m", "build"], ["scripts/verify-wheel.py"],
        ["scripts/check-plugins.py"], ["-m", "sphinx", "-W", "--keep-going", "-b", "html", "docs", "docs/_build/html"],
    ]
