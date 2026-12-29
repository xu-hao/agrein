"""Read-only native validation of the checkout and an exact disposable payload."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SKILL_COUNT = 7
# The plugin ships no runtime hooks, so Antigravity must report none.
HOOK_COUNT = 0
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json")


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
    run("claude", "plugin", "validate", str(ROOT), "--strict")
    validate_agy(ROOT)

    # The checkout includes portable metadata and contributor instructions that
    # Antigravity intentionally ignores. Check its exact host payload strictly.
    # Copy only these paths: CLAUDE.md -> AGENTS.md stays untouched in the
    # checkout and is never copied as a dangling symlink into the host payload.
    with tempfile.TemporaryDirectory(prefix=f"{ROOT.name}-native-plugin-") as directory:
        payload = Path(directory)
        shutil.copytree(ROOT / ".antigravity-plugin", payload / ".antigravity-plugin")
        shutil.copytree(ROOT / "skills", payload / "skills")
        shutil.copy2(ROOT / "AGENTS.snippet.md", payload / "AGENTS.snippet.md")
        validate_agy(payload, strict=True)
    print("Verified Claude manifests and Antigravity checkout/exact payload; no installs")


if __name__ == "__main__":
    main()
