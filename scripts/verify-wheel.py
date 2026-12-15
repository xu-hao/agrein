"""Verify built wheel and sdist artifacts in an isolated, stdlib-only venv."""

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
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
            "agrein/files.py",
            "agrein/pre_plan.py",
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
        for expected_path in (
            "docs/index.md",
            "docs/contributing.md",
            "scripts/check",
            "scripts/check-plugins.py",
            "scripts/verify-wheel.py",
            "tests/test_plugin_package.py",
            "tests/test_topology_and_pre_plan.py",
        ):
            assert f"{prefix}/{expected_path}" in names, f"Missing {expected_path} in sdist"


def smoke_test_installed_wheel(wheel: Path, expected: str) -> None:
    with tempfile.TemporaryDirectory(prefix="agrein-wheel-") as directory:
        root = Path(directory)
        venv_dir = root / "venv"
        work_dir = root / "project"
        work_dir.mkdir()

        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("AGREIN_") and k != "PYTHONPATH"
        }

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


def main() -> None:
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
    smoke_test_installed_wheel(wheel, expected)
    print(f"Verified agrein {expected} wheel, sdist, and isolated stdlib-only CLI smoke checks")


if __name__ == "__main__":
    main()
