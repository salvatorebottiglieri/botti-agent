"""The one-shot that seeds the host configuration file (#247).

Mirrors ``tests/unit/test_access_paths_init.py``: the shipped script runs under
the system ``sh`` against a throwaway directory, so the contract pinned here is
the filesystem an operator relies on.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "docker" / "config-file.sh"
SEED_BYTES = b"llm:\n  model: seeded-model\n"


def _run(config: Path, seed: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(SCRIPT), str(config), str(seed)],
        capture_output=True,
        text=True,
    )


def _owner(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_uid, info.st_gid


def _seed(tmp_path: Path, body: bytes = SEED_BYTES) -> Path:
    seed = tmp_path / "seed-config.yaml"
    seed.write_bytes(body)
    return seed


def test_the_init_seeds_a_missing_config_file(tmp_path: Path) -> None:
    config = tmp_path / "config"

    result = _run(config, _seed(tmp_path))

    assert result.returncode == 0, result.stderr
    seeded = config / "config.yaml"
    assert seeded.is_file()
    assert seeded.read_bytes() == SEED_BYTES
    assert _owner(seeded) == (os.getuid(), os.getgid())
    assert _owner(config) == (os.getuid(), os.getgid())
    assert stat.S_IMODE(config.stat().st_mode) == 0o755
    assert stat.S_IMODE(seeded.stat().st_mode) == 0o644


def test_an_existing_config_is_never_overwritten(tmp_path: Path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    existing = config / "config.yaml"
    known = b"app:\n  port: 9999\n"
    existing.write_bytes(known)

    result = _run(config, _seed(tmp_path))

    assert result.returncode == 0, result.stderr
    assert existing.read_bytes() == known
    assert _owner(existing) == (os.getuid(), os.getgid())


def test_an_empty_directory_artifact_is_replaced_by_the_file(tmp_path: Path) -> None:
    config = tmp_path / "config"
    (config / "config.yaml").mkdir(parents=True)

    result = _run(config, _seed(tmp_path))

    assert result.returncode == 0, result.stderr
    seeded = config / "config.yaml"
    assert seeded.is_file()
    assert seeded.read_bytes() == SEED_BYTES


def test_a_non_empty_directory_is_left_alone(tmp_path: Path) -> None:
    config = tmp_path / "config"
    kept = config / "config.yaml" / "keep-me"
    kept.parent.mkdir(parents=True)
    kept.write_text("precious\n", encoding="utf-8")

    result = _run(config, _seed(tmp_path))

    assert result.returncode != 0
    assert (config / "config.yaml").is_dir()
    assert kept.read_text(encoding="utf-8") == "precious\n"
    assert "config.yaml" in result.stderr


def test_an_empty_config_file_is_reseeded(tmp_path: Path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.yaml").write_bytes(b"")

    result = _run(config, _seed(tmp_path))

    assert result.returncode == 0, result.stderr
    assert (config / "config.yaml").read_bytes() == SEED_BYTES


def test_a_second_run_keeps_the_config(tmp_path: Path) -> None:
    config = tmp_path / "config"
    seed = _seed(tmp_path)

    first = _run(config, seed)
    assert first.returncode == 0, first.stderr
    known = (config / "config.yaml").read_bytes()
    second = _run(config, seed)

    assert second.returncode == 0, second.stderr
    assert (config / "config.yaml").read_bytes() == known


def test_a_missing_seed_fails_loudly(tmp_path: Path) -> None:
    config = tmp_path / "config"

    result = _run(config, tmp_path / "missing-seed.yaml")

    assert result.returncode != 0
    assert not (config / "config.yaml").exists()
    assert "seed" in result.stderr.lower()
