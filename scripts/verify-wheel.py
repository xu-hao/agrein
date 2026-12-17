"""Verify built wheel and sdist artifacts in an isolated, stdlib-only venv."""

import ast
from email.parser import Parser
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SKILLS = (
    "ticket-delivery",
    "epic-queue",
    "bug-investigation",
    "owner-escalation",
    "handoff",
    "workstream-coordinator",
)
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json")
PACKAGE_DIRS = ("src", "skills", "hooks", "docs", "scripts", "tests", ".agents", ".claude-plugin", ".antigravity-plugin")
PACKAGE_FILES = (
    "CLAUDE.md", "AGENTS.md", "AGENTS.snippet.md", "README.md", "CHANGELOG.md", "LICENSE",
    "pyproject.toml", "MANIFEST.in", ".howhard-description", ".readthedocs.yaml", "plugin.json",
    "hooks.json", "agcoord.toml", "gardenia.toml",
)


def check_project_metadata(root: Path = ROOT) -> None:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["build-system"] == {"requires": ["setuptools>=77"], "build-backend": "setuptools.build_meta"}
    assert data["project"]["requires-python"] == ">=3.11"
    assert data["project"]["dependencies"] == []
    assert set(data["project"]["optional-dependencies"]) == {"test", "docs"}


def expected_sdist_paths() -> set[str]:
    """Compare the archive against every tracked package file, including references."""
    if (ROOT / ".git").exists():
        files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
        return set(PACKAGE_FILES) | {name for name in files if name.split("/", 1)[0] in PACKAGE_DIRS}
    # Verification also works from an unpacked source distribution.
    return set(PACKAGE_FILES) | {
        path.relative_to(ROOT).as_posix() for directory in PACKAGE_DIRS
        for path in (ROOT / directory).rglob("*") if path.is_file()
        and "__pycache__" not in path.parts and "_build" not in path.parts
        and not path.name.endswith((".pyc", ".pyo"))
        and not any(part.endswith(".egg-info") for part in path.parts)
    }


def read_checkout_version(root: Path = ROOT) -> str:
    """Read ``__version__`` directly from ``src/agrein/__init__.py`` without importing it."""
    init_path = root / "src" / "agrein" / "__init__.py"
    tree = ast.parse(init_path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "__version__"
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                    and node.value.value.strip()
                ):
                    return node.value.value.strip()
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__version__"
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            and node.value.value.strip()
        ):
            return node.value.value.strip()
    raise RuntimeError(f"Could not find string __version__ in {init_path}")


def check_wheel(wheel: Path, expected: str) -> None:
    if not wheel.is_file():
        raise FileNotFoundError(f"Expected built wheel at {wheel}")
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for member in (
            "agrein/__init__.py",
            "agrein/__main__.py",
            "agrein/py.typed",
            "agrein/cli.py",
            "agrein/config.py",
            "agrein/coord.py",
            "agrein/files.py",
            "agrein/hooks.py",
            "agrein/pre_plan.py",
            "agrein/quota.py",
            "agrein/shellscan.py",
            "agrein/state.py",
            "agrein/store.py",
            "agrein/validation.py",
        ):
            assert member in names, f"Missing {member} in wheel"
        assert not any(name.startswith("agrein/skills/") for name in names), (
            "Wheel must not duplicate skills/ inside the Python package"
        )
        metadata = archive.read(f"agrein-{expected}.dist-info/METADATA").decode("utf-8")
        assert f"Version: {expected}\n" in metadata
        parsed_metadata = Parser().parsestr(metadata)
        assert parsed_metadata["Requires-Python"] == ">=3.11", "Unexpected Requires-Python"
        assert set(parsed_metadata.get_all("Provides-Extra", [])) == {"test", "docs"}, "Missing dependency extras"
        runtime_deps = [
            line
            for line in metadata.splitlines()
            if line.startswith("Requires-Dist:") and "; extra ==" not in line
        ]
        assert runtime_deps == [], f"agrein must be stdlib-only at runtime, got: {runtime_deps}"
        entrypoints = archive.read(f"agrein-{expected}.dist-info/entry_points.txt").decode("utf-8")
        assert "agrein = agrein.cli:main" in entrypoints


def check_sdist(sdist: Path, expected: str) -> None:
    if not sdist.is_file():
        raise FileNotFoundError(f"Expected built sdist at {sdist}")
    prefix = f"agrein-{expected}"
    with tarfile.open(sdist) as archive:
        names = set(archive.getnames())
        for path in sorted(expected_sdist_paths()):
            assert f"{prefix}/{path}" in names, f"Missing {path} in sdist"
        assert not any(name.startswith(f"{prefix}/docs/_build") for name in names), (
            "sdist must exclude docs/_build"
        )
        snippet_file = archive.extractfile(f"{prefix}/AGENTS.snippet.md")
        assert snippet_file is not None
        assert snippet_file.read() == (ROOT / "AGENTS.snippet.md").read_bytes()
        for skill in SKILLS:
            assert f"{prefix}/skills/{skill}/SKILL.md" in names, f"Missing skill {skill} in sdist"
        for manifest in MANIFESTS:
            member = archive.extractfile(f"{prefix}/{manifest}")
            assert member is not None, f"Missing {manifest} in sdist"
            parsed = json.load(member)
            assert parsed["name"] == "agrein"
            assert parsed["version"] == expected
        for marketplace in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
            member = archive.extractfile(f"{prefix}/{marketplace}")
            assert member is not None, f"Missing {marketplace} in sdist"
            parsed = json.load(member)
            assert parsed["name"] == "agrein"
            assert [p["name"] for p in parsed["plugins"]] == ["agrein"]
        for hook_manifest in ("hooks.json", "hooks/hooks.json"):
            assert f"{prefix}/{hook_manifest}" in names, f"Missing {hook_manifest} in sdist"
            member = archive.extractfile(f"{prefix}/{hook_manifest}")
            assert member is not None, f"Missing {hook_manifest} in sdist"
            parsed = json.load(member)
            assert isinstance(parsed, dict) and parsed
        for expected_path in (
            "docs/index.md",
            "docs/contributing.md",
            "skills/handoff/references/automatic-handoff.md",
            "scripts/check",
            "scripts/check-plugins.py",
            "scripts/verify-wheel.py",
            "src/agrein/hooks.py",
            "src/agrein/shellscan.py",
            "tests/test_coord_handoff.py",
            "tests/test_hooks_cross_host.py",
            "tests/test_plugin_package.py",
            "tests/test_topology_and_pre_plan.py",
        ):
            assert f"{prefix}/{expected_path}" in names, f"Missing {expected_path} in sdist"


def test_unpacked_sdist(sdist: Path, expected: str) -> None:
    """Run the entire shipped suite against the archive's own files and source tree."""
    with tempfile.TemporaryDirectory(prefix="agrein-sdist-") as directory:
        with tarfile.open(sdist) as archive:
            archive.extractall(directory, filter="data")
        root = Path(directory).resolve() / f"agrein-{expected}"
        assert (root / "CLAUDE.md").is_file()
        assert (root / "CLAUDE.md").read_bytes() == (root / "AGENTS.md").read_bytes()
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        env["PYTHONPATH"] = str(root / "src")
        subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, env=env, check=True)


def smoke_test_installed_wheel(wheel: Path, expected: str) -> None:
    with tempfile.TemporaryDirectory(prefix="agrein-wheel-") as directory:
        # agrein refuses symlinks in every path prefix, and TMPDIR may traverse one (agc's tmpfs, macOS).
        root = Path(directory).resolve()
        venv_dir = root / "venv"
        work_dir = root / "project"
        work_dir.mkdir()

        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("AGREIN_")
            and k not in (
                "PYTHONPATH",
                "CODEX_THREAD_ID",
                "CLAUDE_SESSION_ID",
                "AGY_CONVERSATION_ID",
                "ANTIGRAVITY_CONVERSATION_ID",
                "ANTIGRAVITY_LS_ADDRESS",
                "ANTIGRAVITY_CSRF_TOKEN",
            )
        }

        # Deterministic fake `tmux` / `codex`: `agrein coord` requires tmux and checks the host exists.
        fake_bin = root / "fake-bin"
        fake_bin.mkdir()
        tmux_log = root / "tmux_calls.jsonl"
        (fake_bin / "tmux").write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"open({str(tmux_log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "sys.exit(1 if 'has-session' in sys.argv else 0)\n",
            encoding="utf-8",
        )
        (fake_bin / "codex").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        for shim in fake_bin.iterdir():
            shim.chmod(0o755)
        env["PATH"] = f"{fake_bin}{os.pathsep}{env.get('PATH', '')}"

        # Clean venv without --system-site-packages proves 100% stdlib runtime.
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
        python = venv_dir / "bin" / "python"
        agrein = venv_dir / "bin" / "agrein"

        subprocess.run(
            [str(python), "-m", "pip", "install", "--quiet", "--no-deps", "--no-index", str(wheel.resolve())],
            cwd=work_dir,
            env=env,
            check=True,
        )
        assert agrein.is_file()

        version_out = subprocess.check_output(
            [str(agrein), "--version"], cwd=work_dir, env=env, text=True
        ).strip()
        assert version_out == f"agrein {expected}", f"Unexpected version output: {version_out!r}"

        module_version = subprocess.check_output(
            [str(python), "-m", "agrein", "--version"], cwd=work_dir, env=env, text=True
        ).strip()
        assert module_version == f"agrein {expected}"

        paths_out = json.loads(
            subprocess.check_output(
                [str(agrein), "paths", "--json"], cwd=work_dir, env=env, text=True
            )
        )
        assert paths_out["format"] == "agrein-paths-v1"
        assert Path(paths_out["capture_root"]) == work_dir.resolve()
        assert Path(paths_out["state_root"]) == (work_dir / ".agrein").resolve()
        assert paths_out["store_exists"] is False

        reg_out = json.loads(
            subprocess.check_output(
                [
                    str(agrein),
                    "session",
                    "register",
                    "--host",
                    "agy",
                    "--session-id",
                    "wheel-coord",
                    "--role",
                    "workstream-coordinator",
                    "--now",
                    "2026-12-15T08:00:00Z",
                    "--json",
                ],
                cwd=work_dir,
                env=env,
                text=True,
            )
        )
        assert reg_out["role"] == "workstream-coordinator"
        assert reg_out["status"] == "active"

        admit_payload = {
            "format": "agroute-pre-plan-v1",
            "evaluated_at": "2026-12-15T08:01:00Z",
            "capture_root": str(work_dir),
            "state_root": str(work_dir / ".agroute"),
            "host_agent": "agy",
            "target_agent": "codex",
            "execution_mode": "cli",
            "profile": "coordinator",
            "decision_id": "dec-wheel-1",
            "howhard_cell": {"model": "codex/gpt-5.4", "effort": "high"},
            "resolved_target": {"agent": "codex", "model": "gpt-5.4", "effort": "high", "surface": "cli"},
            "needs_review": False,
            "cap_met": True,
            "role": "Epic Coordinator",
            "subagent_type": None,
            "workspace": "inherit",
            "replaces": None,
            "prompt": "Coordinate epic #58.",
            "meta": {"role": "epic-coordinator", "epic": "#58"},
            "owner_session": {"host": "agy", "session_id": "wheel-coord"},
            "owner_process": {"pid": os.getpid()},
            "active_routes": [],
        }
        admit = subprocess.run(
            [str(agrein), "pre-plan"],
            input=json.dumps(admit_payload),
            cwd=work_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert admit.returncode == 0, admit.stdout + admit.stderr
        admit_json = json.loads(admit.stdout)
        assert admit_json["format"] == "agrein-pre-plan-result-v1"
        assert admit_json["admitted"] is True
        assert admit_json["child_role"] == "epic-coordinator"
        assert admit_json["epic"] == "#58"
        assert "warnings" not in admit_json

        deny_payload = {
            **admit_payload,
            "decision_id": "dec-wheel-2",
            "meta": {"role": "leaf-worker", "epic": "#58", "ticket": "#59"},
        }
        deny = subprocess.run(
            [str(agrein), "pre-plan"],
            input=json.dumps(deny_payload),
            cwd=work_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert deny.returncode == 1, f"Expected pre-plan denial, got {deny.returncode}"
        assert "agrein pre-plan:" in deny.stderr
        assert "#58" in deny.stderr

        status_out = json.loads(
            subprocess.check_output(
                [str(agrein), "status", "--json"], cwd=work_dir, env=env, text=True
            )
        )
        assert status_out["format"] == "agrein-status-v1"
        assert len(status_out["active_sessions"]) == 1
        assert len(status_out["admitted_dispatches"]) == 1
        assert [e["epic"] for e in status_out["epics"]] == ["#58"]
        assert status_out["coordinator_batons"] == []

        coord_out = json.loads(
            subprocess.check_output(
                [
                    str(agrein),
                    "coord",
                    "--host",
                    "codex",
                    "--no-attach",
                    "--now",
                    "2026-12-15T08:02:00Z",
                    "--json",
                ],
                cwd=work_dir,
                env=env,
                text=True,
            )
        )
        assert coord_out["format"] == "agrein-coord-v1"
        assert coord_out["attached"] is False
        assert coord_out["baton"]["host"] == "codex"
        assert coord_out["baton"]["generation"] == 1
        assert coord_out["baton"]["launch_mode"] == "tmux"
        assert coord_out["tmux"]["session"] == "agrein-default"
        new_session = [
            call
            for call in map(json.loads, tmux_log.read_text(encoding="utf-8").splitlines())
            if "new-session" in call
        ]
        assert len(new_session) == 1
        assert new_session[0][new_session[0].index("--") + 2 :][:4] == ["-P", "-m", "agrein", "_coord-run"]

        attach_out = json.loads(
            subprocess.check_output(
                [str(agrein), "attach", "--print-command", "--json"],
                cwd=work_dir,
                env=env,
                text=True,
            )
        )
        assert attach_out["format"] == "agrein-attach-v1"
        assert attach_out["host_argv"] == ["codex"]
        assert attach_out["argv"][3:] == ["attach-session", "-t", "=agrein-default"]

        handoff_out = json.loads(
            subprocess.check_output(
                [
                    str(agrein),
                    "handoff",
                    "--to",
                    "agy",
                    "--prompt",
                    "Continue coordinating #58.",
                    "--now",
                    "2026-12-15T08:05:00Z",
                    "--json",
                ],
                cwd=work_dir,
                env=env,
                text=True,
            )
        )
        assert handoff_out["format"] == "agrein-handoff-v1"
        assert handoff_out["handed_off"] is True
        assert handoff_out["baton"]["host"] == "agy"
        assert handoff_out["baton"]["generation"] == 2

        status_with_baton = json.loads(
            subprocess.check_output(
                [str(agrein), "status", "--json"], cwd=work_dir, env=env, text=True
            )
        )
        assert len(status_with_baton["coordinator_batons"]) == 1
        assert status_with_baton["coordinator_batons"][0]["host"] == "agy"

        rel_out = json.loads(
            subprocess.check_output(
                [
                    str(agrein),
                    "handoff",
                    "--release",
                    "--now",
                    "2026-12-15T08:06:00Z",
                    "--json",
                ],
                cwd=work_dir,
                env=env,
                text=True,
            )
        )
        assert rel_out["format"] == "agrein-handoff-release-v1"
        assert rel_out["released"] is True
        assert rel_out["baton"]["status"] == "released"

        # Layer 2 hook smoke checks in the clean stdlib-only wheel venv.
        hook_start = subprocess.run(
            [str(agrein), "hook", "session-start", "--host", "claude"],
            input=json.dumps({"session_id": "wheel-hook-top", "cwd": str(work_dir)}),
            cwd=work_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert hook_start.returncode == 0, hook_start.stdout + hook_start.stderr
        assert json.loads(hook_start.stdout)["hookSpecificOutput"]["hookEventName"] == "SessionStart"

        subprocess.run(
            [
                str(agrein),
                "session",
                "register",
                "--host",
                "agy",
                "--session-id",
                "wheel-leaf",
                "--role",
                "leaf-worker",
                "--ticket",
                "#60",
            ],
            cwd=work_dir,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        hook_deny = subprocess.run(
            [str(agrein), "hook", "pre-tool", "--host", "agy"],
            input=json.dumps(
                {
                    "conversationId": "wheel-leaf",
                    "cwd": str(work_dir),
                    "toolCall": {"name": "swarm", "args": {"action": "add", "name": "sub"}},
                }
            ),
            cwd=work_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert hook_deny.returncode == 0, hook_deny.stdout + hook_deny.stderr
        deny_payload_out = json.loads(hook_deny.stdout)
        assert deny_payload_out["decision"] == "deny"
        assert "leaf-worker" in deny_payload_out["reason"]


def main() -> None:
    check_project_metadata()
    expected = read_checkout_version()
    for manifest in MANIFESTS:
        data = json.loads((ROOT / manifest).read_text(encoding="utf-8"))
        assert data["version"] == expected, (
            f"{manifest} version {data['version']!r} != __version__ {expected!r}"
        )

    wheel = ROOT / "dist" / f"agrein-{expected}-py3-none-any.whl"
    sdist = ROOT / "dist" / f"agrein-{expected}.tar.gz"
    check_wheel(wheel, expected)
    check_sdist(sdist, expected)
    test_unpacked_sdist(sdist, expected)
    smoke_test_installed_wheel(wheel, expected)
    print(f"Verified agrein {expected} wheel, sdist, and isolated stdlib-only CLI smoke checks")


if __name__ == "__main__":
    main()
