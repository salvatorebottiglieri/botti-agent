"""The guards job must be able to fail for the defect it names (#229).

A guard that runs only when someone remembers is a prompt, not a check
(spec `docs/specs/guards-ci.md`). These tests prove the CI gate is mechanical:
the committed index is the tree's projection (I1), every named guard runs in the
`guards` job (I2), the job needs no credential (I3), the vendored copy is
complete and attributed (I4), and a red guard is red for its named defect, not
because it could not run (I6).

The stale-index case runs on a copy of `src/`, `guards/`, `laptop-minion/` and
`docs/models/` under `tmp_path`, so the working tree is never mutated. The
projection test reads the real checkout, because its subject is the committed
bytes.
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
GUARDS = ROOT / "guards"
PROVENANCE = GUARDS / "PROVENANCE.md"

HEX_COMMIT = re.compile(r"\b[0-9a-f]{40}\b")


def _guard(
    script: str, *args: str, root: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    """Run a vendored guard from *root*, capturing its exit code and output."""
    return subprocess.run(
        [sys.executable, str(root / "guards" / script), *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def _guards_job() -> dict[str, Any]:
    """The `guards` job of `.github/workflows/ci.yml`."""
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    assert "guards" in jobs, ".github/workflows/ci.yml has no `guards` job"
    job: dict[str, Any] = jobs["guards"]
    return job


def _copy_tree(destination: Path) -> Path:
    """Copy the tree the guards read into *destination*, caches excluded."""
    for relative in ("src", "guards", "laptop-minion", "docs/models"):
        shutil.copytree(
            ROOT / relative,
            destination / relative,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    return destination


def test_the_committed_index_is_the_projection() -> None:
    """I1: the committed index is byte-identical to a fresh render of the tree."""
    result = _guard("system_map.py", "--check", "--strict-cycles")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "system-map: ok" in result.stdout
    assert "0 cycles" in result.stdout


def test_a_broken_index_fails_the_check_and_a_restore_passes_it(
    tmp_path: Path,
) -> None:
    """I6: a hand-edited level is STALE (not a shrug), and --write restores it."""
    root = _copy_tree(tmp_path)
    index = root / "docs" / "models" / "README.md"
    current = _guard("system_map.py", "--check", "--strict-cycles", root=root)
    assert current.returncode == 0, current.stdout + current.stderr
    text = index.read_text(encoding="utf-8")
    assert "| 0 | " in text
    index.write_text(text.replace("| 0 | ", "| 9 | ", 1), encoding="utf-8")

    broken = _guard("system_map.py", "--check", "--strict-cycles", root=root)
    assert broken.returncode == 1, broken.stdout + broken.stderr
    assert "system-map: STALE" in broken.stdout

    assert _guard("system_map.py", "--write", root=root).returncode == 0
    restored = _guard("system_map.py", "--check", "--strict-cycles", root=root)
    assert restored.returncode == 0, restored.stdout + restored.stderr


def test_the_guards_job_runs_every_mechanical_guard() -> None:
    """I2: a deleted or weakened step turns this red."""
    job = _guards_job()
    text = "\n".join(step.get("run", "") for step in job["steps"])
    for command in (
        "guards/system_map.py --check --strict-cycles",
        "guards/check_design.py",
        "guards/check_model.py",
        "docker compose config -q",
    ):
        assert command in text, f"the guards job does not run {command!r}"
    assert "--allow-removing" not in text
    assert "--write" not in text


def test_the_guards_job_reads_no_secret() -> None:
    """I3: a fork's pull request runs the gate without a credential."""
    job = _guards_job()
    text = yaml.safe_dump(job)
    for forbidden in ("secrets.", "git clone", "submodules", "continue-on-error"):
        assert forbidden not in text, f"the guards job contains {forbidden!r}"

    env = job.get("env") or {}
    env_text = yaml.safe_dump(env)
    for credential in ("TOKEN", "SECRET", "PASSWORD", "CREDENTIAL"):
        assert credential not in env_text.upper(), (
            f"the guards job env carries a credential-shaped name: {credential}"
        )

    uses = [step["uses"] for step in job["steps"] if "uses" in step]
    assert uses, "the guards job has no checkout step"
    assert all(use.startswith("actions/checkout@") for use in uses), uses


def test_every_vendored_guard_has_a_provenance_row() -> None:
    """I4: every copied script names the workflow commit it came from."""
    text = PROVENANCE.read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("|")]
    for script in sorted(GUARDS.glob("*.py")):
        row = next((line for line in rows if script.name in line), None)
        assert row is not None, f"{script.name} has no row in guards/PROVENANCE.md"
        assert HEX_COMMIT.search(row), (
            f"the row for {script.name} carries no 40-hex source commit"
        )


def test_the_vendored_guards_import_every_sibling() -> None:
    """I4: an import with no file beside it is the ModuleNotFoundError CI would see."""
    for path in sorted(GUARDS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module.split(".")[0]] if node.module else []
            else:
                continue
            for module in modules:
                if module in sys.stdlib_module_names:
                    continue
                sibling = GUARDS / f"{module}.py"
                assert sibling.is_file(), (
                    f"guards/{path.name} imports {module}, but {sibling} is not vendored"
                )
