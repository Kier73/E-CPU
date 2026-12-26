"""Run the full E-CPU test suite with its exact pinned CIG-017 source dependency."""

from __future__ import annotations

from pathlib import Path
import sys


def main() -> int:
    """Mathematics: run pytest after adding only the repository's pinned CIG-017 source and test roots."""
    root = Path(__file__).resolve().parents[1]
    if str(root / "tests") not in sys.path:
        sys.path.insert(0, str(root / "tests"))
    cig_root = root / "upstream" / "ifs" / "experiments" / "pnp-ground-navigation" / "cut_intention"
    if not cig_root.is_dir():
        raise SystemExit(f"pinned CIG-017 source tree is missing: {cig_root}")
    if str(cig_root) not in sys.path:
        sys.path.insert(0, str(cig_root))

    import pytest

    return int(pytest.main(["-q"]))


if __name__ == "__main__":
    raise SystemExit(main())
