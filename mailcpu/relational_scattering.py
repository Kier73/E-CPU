"""REL-SCATTER-001: exact finite relational-path composition.

A path is a sequence of total, explicitly tabulated maps on one finite Ground.
The observer composes the declared maps and verifies the complete composite
truth table. This establishes a finite mathematical relation, not a claim that
an unmeasured physical channel performs the same operation.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Iterable

SCHEMA = "mailcpu.relational-scattering.v1"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_MAX_STATES = 256

class RelationalRefused(ValueError):
    """A path or certificate violates its declared finite Ground."""

def _canonical(value: object) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RelationalRefused("noncanonical relation evidence") from exc

def _digest(value: object) -> str:
    return sha256(_canonical(value)).hexdigest()

@dataclass(frozen=True)
class PathRelation:
    """One observed deterministic stage, represented by its complete table."""
    relation_id: str
    table: tuple[int, ...]

    def __post_init__(self) -> None:
        if type(self.relation_id) is not str or _ID.fullmatch(self.relation_id) is None:
            raise RelationalRefused("relation_id must be a bounded identifier")
        if type(self.table) is not tuple or not 2 <= len(self.table) <= _MAX_STATES:
            raise RelationalRefused("table must cover a bounded Ground of size 2..256")
        n = len(self.table)
        if any(type(y) is not int or not 0 <= y < n for y in self.table):
            raise RelationalRefused("relation output lies outside its Ground")

    @property
    def size(self) -> int:
        return len(self.table)

    @property
    def reversible(self) -> bool:
        return len(set(self.table)) == self.size

    def apply(self, state: int) -> int:
        if type(state) is not int or not 0 <= state < self.size:
            raise RelationalRefused("input state lies outside its Ground")
        return self.table[state]

@dataclass(frozen=True)
class RelationalCertificate:
    """Exact composition witness over a complete finite state domain."""
    ground_size: int
    path_ids: tuple[str, ...]
    composite_table: tuple[int, ...]
    stage_digests: tuple[str, ...]
    ground_digest: str
    evidence_digest: str

    def __post_init__(self) -> None:
        if type(self.ground_size) is not int or not 2 <= self.ground_size <= _MAX_STATES:
            raise RelationalRefused("invalid Ground size")
        if type(self.path_ids) is not tuple or not self.path_ids:
            raise RelationalRefused("composition must contain at least one path stage")
        if type(self.composite_table) is not tuple or len(self.composite_table) != self.ground_size:
            raise RelationalRefused("composite table must cover the entire Ground")
        if any(type(y) is not int or not 0 <= y < self.ground_size for y in self.composite_table):
            raise RelationalRefused("composite output outside Ground")
        if len(self.stage_digests) != len(self.path_ids):
            raise RelationalRefused("stage evidence count mismatch")
        expected_ground = _digest({"schema": SCHEMA, "size": self.ground_size,
                                   "table": list(self.composite_table)})
        if self.ground_digest != expected_ground:
            raise RelationalRefused("Ground digest mismatch")
        expected_evidence = _digest({"schema": SCHEMA, "path_ids": list(self.path_ids),
                                     "stage_digests": list(self.stage_digests),
                                     "ground_digest": self.ground_digest})
        if self.evidence_digest != expected_evidence:
            raise RelationalRefused("path evidence digest mismatch")

    @property
    def reversible(self) -> bool:
        return len(set(self.composite_table)) == self.ground_size

    @property
    def coverage(self) -> str:
        return "exhaustive_finite_domain"

    def apply(self, state: int) -> int:
        if type(state) is not int or not 0 <= state < self.ground_size:
            raise RelationalRefused("input state lies outside Ground")
        return self.composite_table[state]

    def inverse(self, state: int) -> int:
        if not self.reversible:
            raise RelationalRefused("composite relation is not bijective")
        if type(state) is not int or not 0 <= state < self.ground_size:
            raise RelationalRefused("input state lies outside Ground")
        return self.composite_table.index(state)

def compose_path(stages: Iterable[PathRelation]) -> RelationalCertificate:
    """Compose stages in listed order and exhaustively certify the result.

    Each stage receives the preceding stage's output. All stages must use the
    same finite Ground. Composition work is explicit: one table lookup per
    stage and input state; no claim of zero-cost or physically free computation.
    """
    items = tuple(stages)
    if not items or any(not isinstance(s, PathRelation) for s in items):
        raise RelationalRefused("expected one or more typed path relations")
    n = items[0].size
    if any(s.size != n for s in items):
        raise RelationalRefused("path stages do not share one Ground")
    table = []
    for initial in range(n):
        state = initial
        for stage in items:
            state = stage.apply(state)
        table.append(state)
    composite = tuple(table)
    stage_digests = tuple(_digest({"relation_id": s.relation_id, "table": list(s.table)}) for s in items)
    ground = _digest({"schema": SCHEMA, "size": n, "table": list(composite)})
    evidence = _digest({"schema": SCHEMA, "path_ids": [s.relation_id for s in items],
                        "stage_digests": list(stage_digests), "ground_digest": ground})
    return RelationalCertificate(n, tuple(s.relation_id for s in items),
                                 composite, stage_digests, ground, evidence)

def compare_realizers(left: RelationalCertificate, right: RelationalCertificate) -> bool:
    """True iff two independently evidenced paths realize the same exact map."""
    if not isinstance(left, RelationalCertificate) or not isinstance(right, RelationalCertificate):
        raise RelationalRefused("comparison requires relational certificates")
    return (left.ground_size == right.ground_size
            and left.ground_digest == right.ground_digest
            and left.composite_table == right.composite_table)
