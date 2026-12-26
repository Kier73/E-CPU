"""Test bootstrap for pinned, external CIG source modules."""
from __future__ import annotations

import os
import sys
from pathlib import Path

root_value = os.environ.get("IN_FORMATION_SPACE_ROOT")
candidates = []
if root_value:
    candidates.append(Path(root_value))
repository_root = Path(__file__).resolve().parents[1]
candidates.extend((
    repository_root / "upstream" / "ifs",
    repository_root / "In-Formation-Space",
    repository_root.parent / "In-Formation-Space",
))
for root in candidates:
    source_path = root / "experiments" / "pnp-ground-navigation" / "cut_intention"
    if source_path.is_dir():
        value = str(source_path)
        if value not in sys.path:
            sys.path.insert(0, value)
        break
