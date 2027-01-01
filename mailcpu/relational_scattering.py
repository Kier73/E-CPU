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
    """Mathematics: canonical JSON bytes stabilize relation evidence identity."""
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RelationalRefused("noncanonical relation evidence") from exc

def _digest(value: object) -> str:
    """Mathematics: hash a canonical representation into a semantic digest."""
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
        """Mathematics: return the cardinality of the declared finite Ground."""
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
        """Mathematics: verify complete composite coverage and both digest bindings."""
        """Mathematics: enforce totality and codomain membership on the finite Ground."""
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
        """Mathematics: test whether the composite finite map is a permutation."""
        """Mathematics: a finite endomap is invertible exactly when its table is bijective."""
        return len(set(self.composite_table)) == self.ground_size

    @property
    def coverage(self) -> str:
        """Mathematics: name the finite-domain coverage contract."""
        return "exhaustive_finite_domain"

    def apply(self, state: int) -> int:
        """Mathematics: evaluate the certified composite table."""
        """Mathematics: evaluate the declared finite transition at one state."""
        if type(state) is not int or not 0 <= state < self.ground_size:
            raise RelationalRefused("input state lies outside Ground")
        return self.composite_table[state]

    def inverse(self, state: int) -> int:
        """Mathematics: invert the composite only when it is bijective."""
        if not self.reversible:
            raise RelationalRefused("composite relation is not bijective")
        if type(state) is not int or not 0 <= state < self.ground_size:
            raise RelationalRefused("input state lies outside Ground")
        return self.composite_table.index(state)

def compose_path(stages: Iterable[PathRelation]) -> RelationalCertificate:
    """Mathematics: construct the ordered finite composite and its certificate."""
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
    """Mathematics: compare induced maps while ignoring path-specific provenance."""
    """True iff two independently evidenced paths realize the same exact map."""
    if not isinstance(left, RelationalCertificate) or not isinstance(right, RelationalCertificate):
        raise RelationalRefused("comparison requires relational certificates")
    return (left.ground_size == right.ground_size
            and left.ground_digest == right.ground_digest
            and left.composite_table == right.composite_table)


def _mobius(n: int) -> int:
    """Mathematics: compute the number-theoretic Mobius function exactly.""" 
    """Exact number-theoretic Mobius function for positive integers."""
    if type(n) is not int or n < 1:
        raise RelationalRefused("Mobius input must be a positive integer")
    primes = 0
    p = 2
    value = n
    while p * p <= value:
        if value % p == 0:
            value //= p
            primes += 1
            if value % p == 0:
                return 0
            while value % p == 0:
                value //= p
        p += 1
    if value > 1:
        primes += 1
    return -1 if primes % 2 else 1


def functional_spectral_moments(
    relation: PathRelation, max_period: int | None = None
) -> tuple[int, ...]:
    """Mathematics: return exact traces of powers of the functional-graph adjacency matrix.

    For A[i,j] = 1 exactly when relation(i) = j, trace(A^k) equals the
    number of Ground states fixed by the k-fold iterate. These are exact
    integer spectral power sums; no floating eigensolver is involved.
    """
    if not isinstance(relation, PathRelation):
        raise RelationalRefused("spectral observation requires a PathRelation")
    limit = relation.size if max_period is None else max_period
    if type(limit) is not int or not 1 <= limit <= relation.size:
        raise RelationalRefused("spectral horizon must lie in 1..Ground size")
    moments = []
    for k in range(1, limit + 1):
        fixed = 0
        for initial in range(relation.size):
            state = initial
            for _ in range(k):
                state = relation.apply(state)
            if state == initial:
                fixed += 1
        moments.append(fixed)
    return tuple(moments)


def decode_cycle_profile(moments: tuple[int, ...]) -> tuple[int, ...]:
    """Mathematics: invert fixed-point trace moments into directed cycle counts."""
    """Mathematics: decode exact cycle counts from trace moments by Mobius inversion.

    Output position d-1 is the number of directed cycles of length d.
    This recovers cycle structure, not transient-tree structure or the
    complete transition table.
    """
    if type(moments) is not tuple or not moments:
        raise RelationalRefused("spectral moments must be a nonempty tuple")
    if any(type(v) is not int or v < 0 for v in moments):
        raise RelationalRefused("spectral moments must be non-negative integers")
    profile = []
    horizon = len(moments)
    for period in range(1, horizon + 1):
        numerator = sum(
            _mobius(period // divisor) * moments[divisor - 1]
            for divisor in range(1, period + 1)
            if period % divisor == 0
        )
        if numerator % period != 0:
            raise RelationalRefused("moments do not decode to integral cycle counts")
        count = numerator // period
        if count < 0:
            raise RelationalRefused("moments imply a negative cycle count")
        profile.append(count)
    for k, observed in enumerate(moments, start=1):
        reconstructed = sum(
            divisor * profile[divisor - 1]
            for divisor in range(1, k + 1)
            if k % divisor == 0
        )
        if reconstructed != observed:
            raise RelationalRefused("cycle profile does not reconstruct moments")
    return tuple(profile)
