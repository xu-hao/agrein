"""Read-only native validation of the checkout and an exact disposable payload."""

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt


ROOT = Path(__file__).resolve().parents[1]
SKILL_COUNT = 7
# The plugin ships no runtime hooks, so Antigravity must report none.
HOOK_COUNT = 0
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json")
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SKILL_INVOCATION = re.compile(rf"/?agrein:({SKILL_NAME.pattern})")
# These exact literals in the shipped prose are not workflow references.
# Do not exempt a spelling pattern (digits, hashes, prefixes, etc.): it would
# also exempt possible skill IDs. Qualified invocations never use this list.
NON_SKILL_INLINE_IDS = {
    # Session roles, example lifecycle phases, and prose placeholders.
    "epic-coordinator", "leaf-worker", "reviewer",
    "scope", "implement", "verify", "review", "land", "billing", "label",
    # Commands, tools, paths, data literals, and diagram keywords.
    "agc", "agroute", "agy", "claude", "codex", "gh", "grep", "head",
    "sh", "tail", "tee", "test", "main", "bin", "null", "unknown", "end", "subgraph",
    "0", "404", "12345", "67890",
    # Exact commit, job, and branch IDs used in the worked examples.
    "a1b2c3d", "e4f5a6b", "7c8d9e0", "9f0e1d2", "4e1b2c9", "9c3d1e0", "b81f0d2",
    "check-310a", "check-90c1", "check-51d2", "check-4410", "check-4467", "land-7f3a",
    "issue-83-skill-links", "issue-88-docs-hang", "issue-41-payload-links", "issue-57-docs-timeout",
}


def run(*command):
    print("$ " + " ".join(map(str, command)), flush=True)
    executable = shutil.which(str(command[0])) or str(command[0])
    result = subprocess.run(
        (executable, *command[1:]),
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=60,
    )
    print(result.stdout, flush=True)
    if result.stderr:
        print(result.stderr, flush=True)
    result.check_returncode()
    return result.stdout


def plugin_version():
    # The release version lives only in the manifests, so they must all agree.
    versions = {
        manifest: json.loads((ROOT / manifest).read_text(encoding="utf-8"))["version"]
        for manifest in MANIFESTS
    }
    if len(set(versions.values())) != 1:
        raise ValueError(f"Plugin manifest versions disagree: {versions}")
    return versions[MANIFESTS[0]]


def verify_payload_link(payload, document, children, index, shipped):
    token = children[index]
    attribute = "href" if token.type == "link_open" else "src"
    url = urlsplit(token.attrGet(attribute))
    if url.scheme or url.netloc or not url.path:
        return
    link = Path(unquote(url.path))
    target = (document.parent / link).resolve()
    source = document.relative_to(payload).as_posix()
    if not target.is_relative_to(payload) or not target.is_file():
        raise ValueError(f"{source} links to an unshipped file: {url.path}")
    if token.type != "link_open" or link.name != "SKILL.md":
        return
    if target not in shipped:
        raise ValueError(f"{source} links to an unshipped skill: {url.path}")
    # A plain skill ID as link text also names the workflow. Descriptive labels
    # such as "work-unit ownership" describe a passage in the linked skill.
    label = children[index + 1]
    if (
        label.type in {"text", "code_inline"}
        and children[index + 2].type == "link_close"
        and SKILL_NAME.fullmatch(label.content)
        and label.content != shipped[target]
    ):
        raise ValueError(f"{source} names skill {label.content!r} but links to {shipped[target]!r}")


def verify_payload_references(payload):
    skill_root = payload / "skills"
    shipped = {
        path.resolve(): path.parent.name for path in skill_root.glob("*/SKILL.md") if path.is_file()
    }
    names = set(shipped.values())
    for name in sorted(names):
        if not SKILL_NAME.fullmatch(name):
            raise ValueError(f"Invalid shipped skill name: {name!r}")
    snippet = payload / "AGENTS.snippet.md"
    markdown = MarkdownIt()
    # The snippet uses inline code for all skill IDs. Skill docs use links,
    # native invocations, and bare IDs with the same grammar as skill names.
    for document in (snippet, *sorted(skill_root.rglob("*.md"))):
        source = document.relative_to(payload).as_posix()
        for token in markdown.parse(document.read_text(encoding="utf-8")):
            children = token.children or ()
            for index, child in enumerate(children):
                if child.type in {"link_open", "image"}:
                    verify_payload_link(payload, document, children, index, shipped)
                if child.type != "code_inline":
                    continue
                content = child.content
                invocation = SKILL_INVOCATION.fullmatch(content)
                if invocation:
                    name = invocation.group(1)
                elif document == snippet or (
                    SKILL_NAME.fullmatch(content) and content not in NON_SKILL_INLINE_IDS
                ):
                    name = content
                else:
                    continue
                if name not in names:
                    raise ValueError(f"{source} names unshipped skill {name!r}")


def validate_agy(path, *, strict=False):
    flags = ("--strict", "--json") if strict else ("--json",)
    report = json.loads(run("agy", "plugin", "validate", str(path), *flags))
    # Fail closed even if a client returns exit zero with error findings.
    forbidden = {"error", "warning"} if strict else {"error"}
    findings = report["findings"]
    if any(finding["severity"] in forbidden for finding in findings):
        raise ValueError(f"Antigravity reported rejected findings for {path}")
    count = report["components"]["skills"]
    if type(count) is not int or count != SKILL_COUNT:
        raise ValueError(f"Expected {SKILL_COUNT} skills in {path}, got {count!r}")
    hooks = report["components"]["hooks"]
    if type(hooks) is not int or hooks != HOOK_COUNT:
        raise ValueError(f"Expected {HOOK_COUNT} hooks in {path}, got {hooks!r}")


def main():
    version = plugin_version()
    print(f"Verified {len(MANIFESTS)} plugin manifests at version {version}", flush=True)
    # The checkout includes portable metadata and contributor instructions that
    # Antigravity intentionally ignores. Check its exact host payload strictly.
    # Copy only these paths: CLAUDE.md -> AGENTS.md stays untouched in the
    # checkout and is never copied as a dangling symlink into the host payload.
    with tempfile.TemporaryDirectory(prefix=f"{ROOT.name}-native-plugin-") as directory:
        payload = Path(directory).resolve()
        shutil.copytree(ROOT / ".antigravity-plugin", payload / ".antigravity-plugin")
        shutil.copytree(ROOT / "skills", payload / "skills")
        shutil.copy2(ROOT / "AGENTS.snippet.md", payload / "AGENTS.snippet.md")
        verify_payload_references(payload)
        print("Verified relative file links and skill references in the exact plugin payload", flush=True)
        run("claude", "plugin", "validate", str(ROOT), "--strict")
        validate_agy(ROOT)
        validate_agy(payload, strict=True)
    print("Verified Claude manifests and Antigravity checkout/exact payload; no installs")


if __name__ == "__main__":
    main()
