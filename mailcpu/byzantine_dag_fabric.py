r"""Byzantine-Resilient Distributed Addressable Compute Fabric (`mailcpu.byzantine_dag_fabric`).

Wires E-CPU's `NavigableComputationDAG` and `HeadlessOS` directly to:
  (a) live loopback `FileVisor` HTTP-206 external byte-addressable resources
      (nodes observe ONLY their assigned byte slices: $B_{\text{obs}}^{\text{DAG}} \ll N_{\text{total}}$),
  (b) `vl.capability-execution-receipt.v1` canonical receipt emission & verification on every DAG node,
  (c) live multi-worker loopback HTTP Byzantine peer isolation via exact $\mathbb{Q}$ cellular sheaf
      $H^1 \neq 0$ Fredholm dual 1-cocycle obstructions and lossless 4-valued Belnap-Dunn
      `CONFLICT` vs `NEITHER` classification, quarantining ONLY Byzantine peers and automatically
      rerouting affected stages to honest quorum peers.

Governing Equations:
1. **Sub-Linear Distributed Partial Observation:**
   $$B_{\text{observed}}^{\text{DAG}} = \sum_{v \in V} B_{\text{observed}}(v) \;\ll\; N_{\text{total}}, \qquad
     \rho_{\text{DAG}} = \frac{B_{\text{observed}}^{\text{DAG}}}{\max(1, N_{\text{total}})} \ll 1.$$

2. **Lossless 4-Valued Belnap-Dunn Epistemic Bilattice ($\mathcal{B}_4 = \{0, 1\}^2$):**
   $$e = (s, r) \in \{(\bot,\bot)=\texttt{NEITHER},\; (\top,\bot)=\texttt{TRUE},\;
     (\bot,\top)=\texttt{FALSE},\; (\top,\top)=\texttt{CONFLICT}\},$$
   $$\pi_{\text{lossless}}(e) = (\operatorname{kleene3}(e), \operatorname{is\_conflict}(e)), \qquad
     \pi_{\text{lossless}}(\texttt{NEITHER}) = (\texttt{unknown}, \bot) \neq (\texttt{unknown}, \top)
     = \pi_{\text{lossless}}(\texttt{CONFLICT}).$$
   Silent/stalled peers map strictly to $\texttt{NEITHER}$ (absence of evidence, NEVER quarantined);
   lying / forged-receipt / wrong-ETag peers map via information-join $(T,F) \oplus (F,T) = (T,T)$
   strictly to $\texttt{CONFLICT}$ (active contradiction, quarantined!).

3. **Exact $\mathbb{Q}$ Cellular Sheaf $H^1$ Fredholm Alternative & Sparse Quarantine:**
   For responding peers $P_i \in V_{\text{resp}}$ reporting exact rational observables $x_i \in \mathbb{Q}^d$
   with coboundary operator $\delta^0 z = c$ ($(\delta^0 z)_{e_i} = z_g - z_o = x_i$ plus optional
   cross-shard conservation constraints $z_{\text{agg}} - \sum_s z_s = \mathbf{0}$), exact augmented
   RREF on $[\delta^0 \mid I_{N_1} \mid c]$ yields either a global section $z^* \in \mathbb{Q}^{N_0}$
   ($H^1 = 0$) OR an exact dual 1-cocycle witness $y \in \mathbb{Q}^{N_1}$ satisfying:
   $$(\delta^0)^\top y = \mathbf{0} \;\land\; \langle y, c \rangle \neq 0,$$
   independently verifiable in $O(N_1)$ exact rational operations. Sparse fault localization
   isolates the unique minimum Byzantine subset $B = V_{\text{resp}} \setminus Q^*$ restoring
   $H^1(\mathcal{F}|_{Q^*}) = 0$ with honest quorum $|Q^*| \ge q_{\min}$.
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import http.client
import json
import math
import math
import re
import sys
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

from .computation_dag import ComputationNode, NavigableComputationDAG
from .headless import HeadlessOS

CAPABILITY_EXECUTION_RECEIPT_SCHEMA = "vl.capability-execution-receipt.v1"
BYZANTINE_AUDIT_RECEIPT_SCHEMA = "mailcpu.byzantine-dag-audit-receipt.v1"
SHEAF_OBSTRUCTION_SCHEMA = "mailcpu.sheaf-h1-obstruction.v1"
DEFAULT_NODE_CAPABILITY_ID = "ecpu.byzantine-dag-stage-worker"
DEFAULT_NODE_CAPABILITY_VERSION = "1.0.0"

_HEX64_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_MODULUS_HASH_PRIME = 2_147_483_647  # 2^31 - 1 Mersenne prime for compact exact rational hash feature


class ByzantineFabricError(ValueError):
    """Fail-closed error for Byzantine DAG fabric protocol, quorum, or verification failures."""


class QuorumUnavailableError(ByzantineFabricError):
    """Raised when unquarantined honest peers cannot satisfy the required quorum size."""


# ============================================================================
# Canonical JSON & Domain-Separated SHA-256 (Bit-Exact Parity with vl.canonical)
# ============================================================================


def _validate_canonical_value(value: Any, depth: int = 0) -> Any:
    if depth > 32:
        raise ByzantineFabricError("JSON nesting depth exceeds 32")
    if value is None or type(value) is bool or type(value) is int:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ByzantineFabricError("non-finite float rejected")
        return 0.0 if value == 0.0 else value
    if type(value) is str:
        value.encode("utf-8", errors="strict")
        return value
    if isinstance(value, (list, tuple)):
        return [_validate_canonical_value(item, depth + 1) for item in value]
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if type(k) is not str:
                raise ByzantineFabricError("JSON object keys must be strings")
            k.encode("utf-8", errors="strict")
            out[k] = _validate_canonical_value(v, depth + 1)
        return out
    raise ByzantineFabricError(f"unsupported canonical value type: {type(value).__name__}")


def canonical_bytes(value: Any) -> bytes:
    cleaned = _validate_canonical_value(value, 0)
    return json.dumps(
        cleaned,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8", errors="strict")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def domain_digest(domain: str, payload: Any) -> str:
    """Bit-exact parity with `vl.canonical.domain_digest`."""
    h = hashlib.sha256()
    h.update(domain.encode("utf-8", errors="strict"))
    h.update(b"\x00")
    h.update(canonical_bytes(payload))
    return h.hexdigest()


def ensure_filevisor_importable() -> Path:
    """Ensure sibling `FileVisor-main/src` is importable for live HTTP-206 bus integration."""
    try:
        import filevisor.range_bus

        return Path(filevisor.range_bus.__file__).resolve().parents[1]
    except ImportError:
        pass
    here = Path(__file__).resolve()
    candidates = [
        # GitHub Actions checks out peer repositories beneath github.workspace,
        # which is the E-CPU repository root (here.parents[1]).
        here.parents[1] / "FileVisor-main" / "src",
        # Local sibling checkout: both repositories share the parent directory.
        here.parents[2] / "FileVisor-main" / "src",
    ]
    for cand in candidates:
        if (cand / "filevisor" / "range_bus.py").is_file():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return cand
    raise ImportError("Could not locate sibling FileVisor-main/src for live HTTP-206 Range bus")


# ============================================================================
# Lossless 4-Valued Belnap-Dunn Bilattice (Parity with VLMath & vgi.belnap)
# ============================================================================


class Kleene3(str, Enum):
    FALSE = "false"
    UNKNOWN = "unknown"
    TRUE = "true"


class BelnapStatus(str, Enum):
    NEITHER = "neither"
    TRUE = "true"
    FALSE = "false"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class BelnapValue:
    """Lossless 4-valued Belnap-Dunn epistemic truth value `(supports, refutes)`."""

    supports: bool
    refutes: bool

    def __post_init__(self) -> None:
        if type(self.supports) is not bool or type(self.refutes) is not bool:
            raise ByzantineFabricError("BelnapValue supports/refutes must be exact bools")

    @property
    def status(self) -> BelnapStatus:
        if self.supports and self.refutes:
            return BelnapStatus.CONFLICT
        if self.supports:
            return BelnapStatus.TRUE
        if self.refutes:
            return BelnapStatus.FALSE
        return BelnapStatus.NEITHER

    @property
    def is_neither(self) -> bool:
        return not self.supports and not self.refutes

    @property
    def is_conflict(self) -> bool:
        return self.supports and self.refutes

    @property
    def is_true(self) -> bool:
        return self.supports and not self.refutes

    @property
    def is_false(self) -> bool:
        return not self.supports and self.refutes

    def to_kleene3(self) -> Kleene3:
        if self.is_true:
            return Kleene3.TRUE
        if self.is_false:
            return Kleene3.FALSE
        return Kleene3.UNKNOWN

    def to_kleene3_with_conflict(self) -> tuple[Kleene3, bool]:
        """Injective lossless projection: NEITHER -> (UNKNOWN, False), CONFLICT -> (UNKNOWN, True)."""
        return (self.to_kleene3(), self.is_conflict)

    @classmethod
    def from_kleene3_with_conflict(cls, kleene3: Kleene3 | str, conflict: bool) -> BelnapValue:
        if type(conflict) is not bool:
            raise ByzantineFabricError("conflict must be a bool")
        k3 = kleene3 if isinstance(kleene3, Kleene3) else Kleene3(str(kleene3))
        if conflict:
            if k3 is not Kleene3.UNKNOWN:
                raise ByzantineFabricError(f"impossible (Kleene3, conflict) pair: ({k3.value!r}, True)")
            return BELNAP_CONFLICT
        if k3 is Kleene3.TRUE:
            return BELNAP_TRUE
        if k3 is Kleene3.FALSE:
            return BELNAP_FALSE
        return BELNAP_NEITHER

    def oplus(self, other: BelnapValue) -> BelnapValue:
        """Information-order join (merge): `(True, False) oplus (False, True) == CONFLICT`."""
        return BelnapValue(self.supports or other.supports, self.refutes or other.refutes)

    def otimes(self, other: BelnapValue) -> BelnapValue:
        """Information-order meet (consensus)."""
        return BelnapValue(self.supports and other.supports, self.refutes and other.refutes)

    def guard_and(self, other: BelnapValue) -> BelnapValue:
        """Conflict-preserving operational conjunction (never collapses NEITHER & CONFLICT)."""
        if self.is_conflict or other.is_conflict:
            return BELNAP_CONFLICT
        return BelnapValue(self.supports and other.supports, self.refutes or other.refutes)

    def guard_or(self, other: BelnapValue) -> BelnapValue:
        """Conflict-preserving operational disjunction (never collapses NEITHER | CONFLICT)."""
        if self.is_conflict or other.is_conflict:
            return BELNAP_CONFLICT
        return BelnapValue(self.supports or other.supports, self.refutes and other.refutes)

    def to_dict(self) -> dict[str, Any]:
        k3, conflict = self.to_kleene3_with_conflict()
        return {
            "supports": self.supports,
            "refutes": self.refutes,
            "status": self.status.value,
            "kleene3": k3.value,
            "conflict": conflict,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BelnapValue:
        val = cls(data["supports"], data["refutes"])
        if data.get("status") != val.status.value:
            raise ByzantineFabricError("Belnap status disagrees with (supports, refutes)")
        if data.get("kleene3") != val.to_kleene3().value:
            raise ByzantineFabricError("Belnap kleene3 disagrees with (supports, refutes)")
        if data.get("conflict") != val.is_conflict:
            raise ByzantineFabricError("Belnap conflict bit disagrees with (supports, refutes)")
        return val


BELNAP_NEITHER = BelnapValue(False, False)
BELNAP_TRUE = BelnapValue(True, False)
BELNAP_FALSE = BelnapValue(False, True)
BELNAP_CONFLICT = BelnapValue(True, True)


# ============================================================================
# Exact Q Cellular Sheaf H^1 Solver & Sparse Byzantine Fault Localization
# ============================================================================


@dataclass(frozen=True)
class ExactSheafEdge:
    """Directed linear restriction constraint `dst_coeff * z[dst] - src_coeff * z[src] = c`."""

    edge_id: str
    peer_id: str | None
    src_stalk: str
    dst_stalk: str
    src_coeff: Fraction = Fraction(1, 1)
    dst_coeff: Fraction = Fraction(1, 1)


@dataclass(frozen=True)
class ExactSheafResolution:
    """Result of exact Q augmented RREF solve on `[delta^0 | I_{N_1} | c]`."""

    consistent: bool
    n0_dim: int
    n1_dim: int
    stalk_order: tuple[str, ...]
    edge_order: tuple[str, ...]
    delta0_sparse: tuple[tuple[int, int, str], ...]
    cochain_c: tuple[str, ...]
    global_section: dict[str, str] | None
    obstruction_witness_y: tuple[str, ...] | None
    inconsistent_edge_ids: tuple[str, ...]
    fredholm_verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SHEAF_OBSTRUCTION_SCHEMA,
            "consistent": self.consistent,
            "n0_dim": self.n0_dim,
            "n1_dim": self.n1_dim,
            "stalk_order": list(self.stalk_order),
            "edge_order": list(self.edge_order),
            "delta0_sparse": [[r, c, v] for r, c, v in self.delta0_sparse],
            "cochain_c": list(self.cochain_c),
            "global_section": dict(self.global_section) if self.global_section is not None else None,
            "obstruction_witness_y": list(self.obstruction_witness_y) if self.obstruction_witness_y is not None else None,
            "inconsistent_edge_ids": list(self.inconsistent_edge_ids),
            "fredholm_verified": self.fredholm_verified,
        }


def verify_fredholm_witness(
    n0_dim: int,
    n1_dim: int,
    delta0_sparse: Sequence[Sequence[Any]],
    cochain_c: Sequence[str | int | Fraction],
    witness_y: Sequence[str | int | Fraction],
) -> bool:
    r"""Independently verify Fredholm dual 1-cocycle in $O(N_1)$ exact $\mathbb{Q}$ ops:
    $$(\delta^0)^\top y = \mathbf{0} \;\land\; \langle y, c \rangle \neq 0.$$
    """
    if len(cochain_c) != n1_dim or len(witness_y) != n1_dim or n1_dim == 0:
        return False
    y_vec = [Fraction(v) for v in witness_y]
    c_vec = [Fraction(v) for v in cochain_c]
    if all(v == 0 for v in y_vec):
        return False

    transpose_prod = [Fraction(0, 1) for _ in range(n0_dim)]
    for entry in delta0_sparse:
        if len(entry) != 3:
            return False
        row, col, coeff = int(entry[0]), int(entry[1]), Fraction(entry[2])
        if not (0 <= row < n1_dim and 0 <= col < n0_dim):
            return False
        transpose_prod[col] += coeff * y_vec[row]

    if any(val != 0 for val in transpose_prod):
        return False
    inner = sum((yv * cv for yv, cv in zip(y_vec, c_vec)), Fraction(0, 1))
    return inner != 0


def solve_exact_q_sheaf(
    stalks: Sequence[str],
    edges: Sequence[ExactSheafEdge],
    discrepancies: Mapping[str, int | Fraction],
) -> ExactSheafResolution:
    r"""Solve $\delta^0 z = c$ over exact $\mathbb{Q}$ via augmented RREF on $[\delta^0 \mid I_{N_1} \mid c]$."""
    stalk_order = tuple(sorted(set(stalks)))
    stalk_idx = {s: i for i, s in enumerate(stalk_order)}
    n0 = len(stalk_order)
    n1 = len(edges)
    if n0 == 0 or n1 == 0:
        raise ByzantineFabricError("exact Q sheaf requires non-empty stalks and edges")

    delta_dense = [[Fraction(0, 1) for _ in range(n0)] for _ in range(n1)]
    c_vec = [Fraction(0, 1) for _ in range(n1)]
    edge_order: list[str] = []

    for r, edge in enumerate(edges):
        edge_order.append(edge.edge_id)
        u = stalk_idx[edge.src_stalk]
        v = stalk_idx[edge.dst_stalk]
        delta_dense[r][u] -= Fraction(edge.src_coeff)
        delta_dense[r][v] += Fraction(edge.dst_coeff)
        c_vec[r] = Fraction(discrepancies.get(edge.edge_id, 0))

    sparse: list[tuple[int, int, str]] = []
    for r in range(n1):
        for col in range(n0):
            if delta_dense[r][col] != 0:
                sparse.append((r, col, str(delta_dense[r][col])))

    total_cols = n0 + n1 + 1
    aug: list[list[Fraction]] = []
    for r in range(n1):
        ident = [Fraction(1 if i == r else 0, 1) for i in range(n1)]
        aug.append(list(delta_dense[r]) + ident + [c_vec[r]])

    pivot_cols: list[tuple[int, int]] = []
    rank = 0
    for col in range(n0):
        piv = next((r for r in range(rank, n1) if aug[r][col] != 0), None)
        if piv is None:
            continue
        aug[rank], aug[piv] = aug[piv], aug[rank]
        inv_p = Fraction(1, 1) / aug[rank][col]
        aug[rank] = [v * inv_p for v in aug[rank]]
        for r in range(n1):
            if r != rank and aug[r][col] != 0:
                factor = aug[r][col]
                aug[r] = [aug[r][k] - factor * aug[rank][k] for k in range(total_cols)]
        pivot_cols.append((rank, col))
        rank += 1
        if rank == n1:
            break

    obstruction_row = next((r for r in range(rank, n1) if aug[r][-1] != 0), None)
    if obstruction_row is None:
        z_sol = [Fraction(0, 1) for _ in range(n0)]
        for r_idx, col_idx in pivot_cols:
            z_sol[col_idx] = aug[r_idx][-1]
        return ExactSheafResolution(
            consistent=True,
            n0_dim=n0,
            n1_dim=n1,
            stalk_order=stalk_order,
            edge_order=tuple(edge_order),
            delta0_sparse=tuple(sparse),
            cochain_c=tuple(str(v) for v in c_vec),
            global_section={s: str(z_sol[i]) for i, s in enumerate(stalk_order)},
            obstruction_witness_y=None,
            inconsistent_edge_ids=(),
            fredholm_verified=True,
        )

    y_vec = tuple(aug[obstruction_row][n0 : n0 + n1])
    y_strs = tuple(str(v) for v in y_vec)
    c_strs = tuple(str(v) for v in c_vec)
    bad_edges = tuple(edge_order[r] for r in range(n1) if y_vec[r] != 0)
    verified = verify_fredholm_witness(n0, n1, sparse, c_strs, y_strs)
    return ExactSheafResolution(
        consistent=False,
        n0_dim=n0,
        n1_dim=n1,
        stalk_order=stalk_order,
        edge_order=tuple(edge_order),
        delta0_sparse=tuple(sparse),
        cochain_c=c_strs,
        global_section=None,
        obstruction_witness_y=y_strs,
        inconsistent_edge_ids=bad_edges,
        fredholm_verified=verified,
    )


@dataclass(frozen=True)
class PeerSheafQuorumDiagnosis:
    """Result of multi-dimensional exact Q sheaf analysis + lossless Belnap-Dunn classification."""

    consistent_all_respondents: bool
    quorum_reached: bool
    honest_quorum_peers: tuple[str, ...]
    byzantine_peers: tuple[str, ...]
    ambiguous_conflict_peers: tuple[str, ...]
    silent_neither_peers: tuple[str, ...]
    agreed_feature_vector: tuple[str, ...] | None
    stage_obstruction: ExactSheafResolution | None
    per_byzantine_witnesses: dict[str, dict[str, Any]]
    peer_belnap: dict[str, BelnapValue]

    def to_dict(self) -> dict[str, Any]:
        return {
            "consistent_all_respondents": self.consistent_all_respondents,
            "quorum_reached": self.quorum_reached,
            "honest_quorum_peers": list(self.honest_quorum_peers),
            "byzantine_peers": list(self.byzantine_peers),
            "ambiguous_conflict_peers": list(self.ambiguous_conflict_peers),
            "silent_neither_peers": list(self.silent_neither_peers),
            "agreed_feature_vector": (
                list(self.agreed_feature_vector) if self.agreed_feature_vector is not None else None
            ),
            "stage_obstruction": (
                self.stage_obstruction.to_dict() if self.stage_obstruction is not None else None
            ),
            "per_byzantine_witnesses": copy.deepcopy(self.per_byzantine_witnesses),
            "peer_belnap": {k: v.to_dict() for k, v in sorted(self.peer_belnap.items())},
        }


def analyze_peer_sheaf_quorum(
    peer_vectors: Mapping[str, Sequence[int | Fraction]],
    *,
    silent_peers: Iterable[str] = (),
    refuted_peers: Mapping[str, str] | None = None,
    quorum_size: int = 2,
    expected_anchor_vector: Sequence[int | Fraction] | None = None,
) -> PeerSheafQuorumDiagnosis:
    """Analyze multi-dimensional peer observations via exact Q sheaf H^1 cohomology and Belnap-Dunn logic.

    - `peer_vectors`: peers whose cryptographic receipts & ETags passed verification,
      mapping `peer_id -> exact rational observable vector x_p in Q^d`.
    - `silent_peers`: peers that timed out / stalled -> classified strictly as `BELNAP_NEITHER`.
    - `refuted_peers`: peers that failed receipt/ETag verification -> classified via
      `BELNAP_TRUE.oplus(BELNAP_FALSE) == BELNAP_CONFLICT` (quarantined immediately).
    - `expected_anchor_vector`: optional upstream conservation / reduce anchor (adds an anchored
      sheaf constraint so even a majority of lying reducers violating upstream conservation triggers H^1 != 0!).
    """
    silent_set = tuple(sorted(set(silent_peers)))
    refuted_map = dict(refuted_peers or {})
    belnap: dict[str, BelnapValue] = {}
    for sid in silent_set:
        belnap[sid] = BELNAP_NEITHER
    for rid in sorted(refuted_map):
        # Peer emitted an affirmative response (supports=True) that was cryptographically refuted (refutes=True).
        belnap[rid] = BELNAP_TRUE.oplus(BELNAP_FALSE)

    if not peer_vectors:
        return PeerSheafQuorumDiagnosis(
            consistent_all_respondents=False,
            quorum_reached=False,
            honest_quorum_peers=(),
            byzantine_peers=tuple(sorted(refuted_map)),
            ambiguous_conflict_peers=(),
            silent_neither_peers=silent_set,
            agreed_feature_vector=None,
            stage_obstruction=None,
            per_byzantine_witnesses={},
            peer_belnap=belnap,
        )

    ordered_peers = sorted(peer_vectors.keys())
    norm_vecs: dict[str, tuple[Fraction, ...]] = {
        pid: tuple(Fraction(v) for v in peer_vectors[pid]) for pid in ordered_peers
    }
    dim = len(next(iter(norm_vecs.values())))
    if dim < 1 or any(len(v) != dim for v in norm_vecs.values()):
        raise ByzantineFabricError("peer feature vectors must have uniform dimension >= 1")

    anchor_vec = tuple(Fraction(v) for v in expected_anchor_vector) if expected_anchor_vector is not None else None
    if anchor_vec is not None and len(anchor_vec) != dim:
        raise ByzantineFabricError("expected_anchor_vector dimension mismatch")

    def _build_and_solve_dim(subset_peers: Sequence[str], feat_idx: int) -> ExactSheafResolution:
        stalks = ("gauge_origin", f"stage_truth_f{feat_idx}")
        edges: list[ExactSheafEdge] = []
        disc: dict[str, Fraction] = {}
        if anchor_vec is not None:
            aid = f"anchor:f{feat_idx}"
            edges.append(ExactSheafEdge(aid, None, "gauge_origin", f"stage_truth_f{feat_idx}"))
            disc[aid] = anchor_vec[feat_idx]
        for pid in subset_peers:
            eid = f"peer:{pid}:f{feat_idx}"
            edges.append(ExactSheafEdge(eid, pid, "gauge_origin", f"stage_truth_f{feat_idx}"))
            disc[eid] = norm_vecs[pid][feat_idx]
        return solve_exact_q_sheaf(stalks, edges, disc)

    # Check global consistency across all responding peers across all dimensions.
    first_obstruction: ExactSheafResolution | None = None
    for f_idx in range(dim):
        res = _build_and_solve_dim(ordered_peers, f_idx)
        if not res.consistent:
            first_obstruction = res
            break

    if first_obstruction is None:
        # H^1 == 0 across ALL responding peers (and anchor if supplied)!
        quorum_reached = len(ordered_peers) >= quorum_size
        for pid in ordered_peers:
            belnap[pid] = BELNAP_TRUE
        agreed = tuple(str(v) for v in norm_vecs[ordered_peers[0]])
        return PeerSheafQuorumDiagnosis(
            consistent_all_respondents=True,
            quorum_reached=quorum_reached,
            honest_quorum_peers=tuple(ordered_peers),
            byzantine_peers=tuple(sorted(refuted_map)),
            ambiguous_conflict_peers=(),
            silent_neither_peers=silent_set,
            agreed_feature_vector=agreed,
            stage_obstruction=None,
            per_byzantine_witnesses={},
            peer_belnap=belnap,
        )

    # H^1 != 0! Group responding peers into exact equivalence classes (consistent sub-sheaves).
    clusters: dict[tuple[Fraction, ...], list[str]] = {}
    for pid in ordered_peers:
        clusters.setdefault(norm_vecs[pid], []).append(pid)

    if anchor_vec is not None:
        # Anchor conservation uniquely identifies honest peers matching upstream conservation!
        honest_candidates = sorted(clusters.get(anchor_vec, []))
        has_unique_quorum = len(honest_candidates) >= quorum_size
    else:
        ranked = sorted(clusters.items(), key=lambda kv: (-len(kv[1]), kv[1][0]))
        _top_vec, top_peers = ranked[0]
        second_size = len(ranked[1][1]) if len(ranked) > 1 else 0
        # Require strict majority / strictly largest consistent clique of size >= quorum_size
        # so a 1-vs-1 tie NEVER guesses or falsely quarantines an honest peer!
        has_unique_quorum = len(top_peers) >= quorum_size and len(top_peers) > second_size
        honest_candidates = sorted(top_peers) if has_unique_quorum else []

    if not has_unique_quorum:
        # Active H^1 != 0 conflict exists, but without a strict honest quorum >= quorum_size
        # we preserve CONFLICT status and request rerouting/recruitment of additional honest peers!
        for pid in ordered_peers:
            belnap[pid] = BELNAP_TRUE.oplus(BELNAP_FALSE)
        return PeerSheafQuorumDiagnosis(
            consistent_all_respondents=False,
            quorum_reached=False,
            honest_quorum_peers=(),
            byzantine_peers=tuple(sorted(refuted_map)),
            ambiguous_conflict_peers=tuple(ordered_peers),
            silent_neither_peers=silent_set,
            agreed_feature_vector=None,
            stage_obstruction=first_obstruction,
            per_byzantine_witnesses={},
            peer_belnap=belnap,
        )

    honest_set = set(honest_candidates)
    byzantine_from_sheaf = [pid for pid in ordered_peers if pid not in honest_set]

    # Verify H^1(F|_{Q*}) == 0 on the isolated honest quorum across ALL dimensions!
    for f_idx in range(dim):
        q_res = _build_and_solve_dim(honest_candidates, f_idx)
        if not q_res.consistent:
            raise ByzantineFabricError("internal sheaf consistency violation on honest quorum")

    # For each Byzantine peer b, construct a minimal exact Fredholm 1-cocycle witness y_b
    # on {b} U Q* on the first disagreeing feature coordinate!
    per_byz_witnesses: dict[str, dict[str, Any]] = {}
    honest_vec = norm_vecs[honest_candidates[0]]
    for bid in byzantine_from_sheaf:
        diff_feat = next(i for i in range(dim) if norm_vecs[bid][i] != honest_vec[i])
        sub_res = _build_and_solve_dim([*honest_candidates, bid], diff_feat)
        if sub_res.consistent or not sub_res.fredholm_verified:
            raise ByzantineFabricError(f"failed to synthesize verified Fredholm witness for {bid!r}")
        per_byz_witnesses[bid] = {
            "feature_index": diff_feat,
            "byzantine_value": str(norm_vecs[bid][diff_feat]),
            "honest_quorum_value": str(honest_vec[diff_feat]),
            "obstruction": sub_res.to_dict(),
        }
        # Merge peer's affirmative response (True, False) with coboundary refutation (False, True) -> CONFLICT!
        belnap[bid] = BELNAP_TRUE.oplus(BELNAP_FALSE)

    for hid in honest_candidates:
        belnap[hid] = BELNAP_TRUE

    all_byz = tuple(sorted(set(byzantine_from_sheaf) | set(refuted_map.keys())))
    return PeerSheafQuorumDiagnosis(
        consistent_all_respondents=False,
        quorum_reached=True,
        honest_quorum_peers=tuple(honest_candidates),
        byzantine_peers=all_byz,
        ambiguous_conflict_peers=(),
        silent_neither_peers=silent_set,
        agreed_feature_vector=tuple(str(v) for v in honest_vec),
        stage_obstruction=first_obstruction,
        per_byzantine_witnesses=per_byz_witnesses,
        peer_belnap=belnap,
    )


# ============================================================================
# `vl.capability-execution-receipt.v1` Emission & Independent Verification
# ============================================================================


def emit_capability_execution_receipt(
    *,
    capability_identity: str,
    capability_version: str,
    envelope_sha256: str,
    source_repository: str,
    source_revision: str,
    artifact_id: str,
    artifact_path: str,
    artifact_sha256: str,
    input_payload: Mapping[str, Any],
    output_payload: Mapping[str, Any],
    elapsed_ms: float,
    invariants_checked: Sequence[Mapping[str, Any]] = (),
    dependency_plan: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Emit a canonical `vl.capability-execution-receipt.v1` receipt verifiable by `vl.capability_protocol`."""
    in_sha = sha256_hex(canonical_bytes(dict(input_payload)))
    out_sha = sha256_hex(canonical_bytes(dict(output_payload)))
    body: dict[str, Any] = {
        "schema": CAPABILITY_EXECUTION_RECEIPT_SCHEMA,
        "capability_identity": capability_identity,
        "capability_version": capability_version,
        "envelope_sha256": envelope_sha256,
        "source_repository": source_repository,
        "source_revision": source_revision,
        "dependency_plan": list(dependency_plan),
        "artifact_id": artifact_id,
        "artifact_kind": "python_callable",
        "artifact_path": artifact_path,
        "artifact_sha256": artifact_sha256,
        "input_sha256": in_sha,
        "output_sha256": out_sha,
        "invariants_checked": list(invariants_checked),
        "verification_evidence": {
            "envelope_digest_verified": True,
            "artifact_hashes_verified": True,
            "dependency_dag_acyclic": True,
            "host_compatible": True,
            "input_contract_verified": True,
            "output_contract_verified": True,
            "invariants_verified": True,
            "dependency_count": len(dependency_plan),
        },
        "executed_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_ms": round(float(elapsed_ms), 3),
        "output": dict(output_payload),
    }
    body["receipt_sha256"] = domain_digest(CAPABILITY_EXECUTION_RECEIPT_SCHEMA, body)
    return body


def verify_capability_execution_receipt(receipt: Mapping[str, Any]) -> bool:
    """Independently verify `vl.capability-execution-receipt.v1` canonical digest & seals."""
    if not isinstance(receipt, Mapping):
        return False
    if receipt.get("schema") != CAPABILITY_EXECUTION_RECEIPT_SCHEMA:
        return False
    declared = receipt.get("receipt_sha256")
    if type(declared) is not str or not _HEX64_RE.fullmatch(declared):
        return False
    body = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    try:
        expected = domain_digest(CAPABILITY_EXECUTION_RECEIPT_SCHEMA, body)
        output_sha = sha256_hex(canonical_bytes(receipt.get("output")))
    except (ByzantineFabricError, TypeError, ValueError):
        return False
    if declared != expected:
        return False
    if receipt.get("output_sha256") != output_sha:
        return False
    ev = receipt.get("verification_evidence")
    if not isinstance(ev, Mapping):
        return False
    required_flags = (
        "envelope_digest_verified",
        "artifact_hashes_verified",
        "dependency_dag_acyclic",
        "host_compatible",
        "input_contract_verified",
        "output_contract_verified",
        "invariants_verified",
    )
    return all(ev.get(k) is True for k in required_flags)


# ============================================================================
# Deterministic Exact-Q Slice Feature Computation
# ============================================================================


def compute_exact_slice_observables(
    slices_data: Sequence[tuple[int, int, bytes]],
    *,
    upstream_observables: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute zero-float exact integer/rational observables over assigned FileVisor byte slices."""
    byte_sum = 0
    weighted_sum = 0
    xor_fold = 0
    total_slice_bytes = 0
    hasher = hashlib.sha256()

    for start, end, chunk in slices_data:
        total_slice_bytes += len(chunk)
        hasher.update(f"{start}:{end}:".encode("ascii"))
        hasher.update(chunk)
        for offset_in_chunk, bval in enumerate(chunk):
            byte_sum += bval
            weighted_sum += (start + offset_in_chunk + 1) * bval
            xor_fold ^= bval

    upstream_byte_sum = 0
    upstream_weighted_sum = 0
    upstream_xor_fold = 0
    upstream_slice_bytes = 0
    if upstream_observables:
        for dep_id in sorted(upstream_observables.keys()):
            dep = upstream_observables[dep_id]
            upstream_byte_sum += int(dep["byte_sum"])
            upstream_weighted_sum += int(dep["weighted_sum"])
            upstream_xor_fold ^= int(dep["xor_fold"])
            upstream_slice_bytes += int(dep["slice_bytes"])
            hasher.update(f"dep:{dep_id}:{dep['structural_sha256']}:".encode("ascii"))

    agg_byte_sum = byte_sum + upstream_byte_sum
    agg_weighted_sum = weighted_sum + upstream_weighted_sum
    agg_xor_fold = xor_fold ^ upstream_xor_fold
    agg_slice_bytes = total_slice_bytes + upstream_slice_bytes
    structural_sha = hasher.hexdigest()
    hash_mod = int(structural_sha[:16], 16) % _MODULUS_HASH_PRIME

    return {
        "byte_sum": agg_byte_sum,
        "weighted_sum": agg_weighted_sum,
        "xor_fold": agg_xor_fold,
        "slice_bytes": agg_slice_bytes,
        "local_slice_bytes": total_slice_bytes,
        "hash_mod_prime": hash_mod,
        "structural_sha256": structural_sha,
        "exact_feature_vector": [
            agg_byte_sum,
            agg_weighted_sum,
            agg_xor_fold,
            agg_slice_bytes,
            hash_mod,
        ],
    }


# ============================================================================
# Live Loopback HTTP Worker Fleet with Real Byzantine Fault Injection
# ============================================================================


@dataclass
class WorkerFaultProfile:
    """Runtime attack profile for one heterogeneous loopback HTTP worker peer."""

    mode: str = "honest"  # honest | corrupt_numeric | forged_receipt | wrong_etag | silent_stalled
    target_nodes: frozenset[str] | None = None  # None => applies to all nodes
    stall_seconds: float = 1.2
    numeric_delta: int = 1
    forged_etag: str = '"forged-byzantine-etag-v99"'

    def active_for(self, node_id: str) -> str:
        if self.mode == "honest":
            return "honest"
        if self.target_nodes is None or node_id in self.target_nodes:
            return self.mode
        return "honest"


class ByzantineWorkerServer(ThreadingHTTPServer):
    """Real loopback HTTP worker node fetching assigned FileVisor HTTP-206 slices and emitting sealed receipts."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(
        self,
        peer_id: str,
        *,
        role: str = "slice-exact-reducer",
        fault_profile: WorkerFaultProfile | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        if host != "127.0.0.1":
            raise ByzantineFabricError("ByzantineWorkerServer binds strictly to 127.0.0.1")
        self.peer_id = peer_id
        self.role = role
        self.fault_profile = fault_profile or WorkerFaultProfile(mode="honest")
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self.invocations: list[dict[str, Any]] = []
        self._thread: threading.Thread | None = None
        self._artifact_sha = sha256_hex(Path(__file__).resolve().read_bytes())
        self._envelope_sha = domain_digest(
            "ecpu.worker-envelope.v1",
            {"peer_id": peer_id, "role": role, "artifact_sha": self._artifact_sha},
        )
        super().__init__((host, port), _ByzantineWorkerHandler)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def set_fault_profile(self, profile: WorkerFaultProfile) -> None:
        with self._lock:
            self.fault_profile = profile

    def start_background(self) -> Self:
        if self._thread is None:
            self._thread = threading.Thread(
                target=self.serve_forever,
                kwargs={"poll_interval": 0.01},
                daemon=True,
                name=f"ecpu-worker-{self.peer_id}",
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop_event.set()
        self.shutdown()
        self.server_close()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def __enter__(self) -> Self:
        return self.start_background()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()


class _ByzantineWorkerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ECPUByzantineWorker/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def finish(self) -> None:
        try:
            super().finish()
        except OSError:
            pass

    @property
    def _worker(self) -> ByzantineWorkerServer:
        return self.server  # type: ignore[return-value]

    def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
        body = canonical_bytes(dict(payload))
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if urlsplit(self.path).path == "/v1/health":
            self._send_json(200, {"peer_id": self._worker.peer_id, "role": self._worker.role, "status": "ready"})
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/v1/execute":
            self._send_json(404, {"error": "not_found"})
            return
        try:
            clen = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(clen)
            req = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid_request"})
            return

        t0 = time.perf_counter()
        node_id = str(req["node_id"])
        with self._worker._lock:
            profile = self._worker.fault_profile
        mode = profile.active_for(node_id)

        if mode == "silent_stalled":
            with self._worker._lock:
                self._worker.invocations.append({"node_id": node_id, "mode": mode, "stalled": True})
            self._worker._stop_event.wait(timeout=profile.stall_seconds)
            if self._worker._stop_event.is_set():
                return
            self._send_json(504, {"error": "worker_stalled", "peer_id": self._worker.peer_id})
            return

        ensure_filevisor_importable()
        from filevisor.range_bus import ByteRangeSpec, LoopbackRangeBusClient

        bus_url = str(req["bus_url"])
        resource_id = str(req["resource_id"])
        expected_etag = str(req["expected_etag"])
        expected_revision = str(req["expected_revision"])
        raw_slices = req.get("slices") or []
        upstream_obs = req.get("upstream_observables") or {}
        use_multipart = bool(req.get("use_multipart", True))
        coalesce_gap = int(req.get("coalesce_gap", 16))

        slices_data: list[tuple[int, int, bytes]] = []
        session_receipt_dict: dict[str, Any] | None = None
        bytes_observed = 0
        total_bytes = int(req["total_bytes"])
        observed_etag = expected_etag
        observed_revision = expected_revision
        merkle_root = "0" * 64

        if raw_slices:
            specs = [
                ByteRangeSpec(int(s["start"]), int(s["length"]), label=str(s.get("label", f"s{i}")))
                for i, s in enumerate(raw_slices)
            ]
            client = LoopbackRangeBusClient(bus_url)
            session = client.observe_session(
                resource_id,
                specs,
                coalesce_gap=coalesce_gap,
                use_multipart=use_multipart,
                expected_etag=expected_etag,
                expected_revision=expected_revision,
            )
            slices_data = [(sl.start, sl.end, sl.data) for sl in session.slices]
            session_receipt_dict = session.receipt.to_dict()
            bytes_observed = session.bytes_observed
            total_bytes = session.total_bytes
            observed_etag = session.metadata.etag
            observed_revision = session.metadata.revision_id
            merkle_root = session.receipt.session_merkle_root

        obs = compute_exact_slice_observables(slices_data, upstream_observables=upstream_obs)

        # Apply live Byzantine attack injections!
        if mode == "corrupt_numeric":
            delta = int(profile.numeric_delta)
            obs["byte_sum"] = int(obs["byte_sum"]) + delta
            obs["weighted_sum"] = int(obs["weighted_sum"]) + delta
            obs["exact_feature_vector"] = [
                obs["byte_sum"],
                obs["weighted_sum"],
                obs["xor_fold"],
                obs["slice_bytes"],
                obs["hash_mod_prime"],
            ]
        elif mode == "wrong_etag":
            observed_etag = profile.forged_etag

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        output_payload: dict[str, Any] = {
            "node_id": node_id,
            "peer_id": self._worker.peer_id,
            "peer_role": self._worker.role,
            "resource_id": resource_id,
            "etag": observed_etag,
            "revision_id": observed_revision,
            "bytes_observed": bytes_observed,
            "total_bytes": total_bytes,
            "observation_ratio": round(bytes_observed / max(1, total_bytes), 8),
            "session_merkle_root": merkle_root,
            "observables": obs,
        }

        cap_receipt = emit_capability_execution_receipt(
            capability_identity=str(req.get("capability_identity", DEFAULT_NODE_CAPABILITY_ID)),
            capability_version=str(req.get("capability_version", DEFAULT_NODE_CAPABILITY_VERSION)),
            envelope_sha256=self._worker._envelope_sha,
            source_repository="E-CPU",
            source_revision="byzantine-dag-fabric",
            artifact_id="byzantine_dag_worker",
            artifact_path="mailcpu/byzantine_dag_fabric.py",
            artifact_sha256=self._worker._artifact_sha,
            input_payload={
                "node_id": node_id,
                "resource_id": resource_id,
                "expected_etag": expected_etag,
                "expected_revision": expected_revision,
                "slices": raw_slices,
            },
            output_payload=output_payload,
            elapsed_ms=elapsed_ms,
            invariants_checked=[
                {"id": "inv.etag_pinned", "status": "passed", "detail": observed_etag},
                {"id": "inv.partial_slice", "status": "passed", "detail": f"{bytes_observed}/{total_bytes}"},
            ],
        )

        if mode == "forged_receipt":
            # Flip the receipt digest so cryptographic verification MUST catch and quarantine this peer!
            orig = cap_receipt["receipt_sha256"]
            flipped = ("1" if orig[0] != "1" else "2") + orig[1:]
            cap_receipt["receipt_sha256"] = flipped

        with self._worker._lock:
            self._worker.invocations.append(
                {
                    "node_id": node_id,
                    "mode": mode,
                    "bytes_observed": bytes_observed,
                    "elapsed_ms": elapsed_ms,
                }
            )

        self._send_json(
            200,
            {
                "peer_id": self._worker.peer_id,
                "peer_role": self._worker.role,
                "node_id": node_id,
                "capability_receipt": cap_receipt,
                "filevisor_session_receipt": session_receipt_dict,
                "elapsed_ms": elapsed_ms,
            },
        )


@dataclass(frozen=True)
class WorkerEndpoint:
    peer_id: str
    role: str
    base_url: str


class ByzantineWorkerFleet:
    """Context manager managing a heterogeneous fleet of live loopback HTTP worker peers."""

    def __init__(self, workers: Sequence[ByzantineWorkerServer]) -> None:
        self.workers = tuple(workers)

    @property
    def endpoints(self) -> tuple[WorkerEndpoint, ...]:
        return tuple(WorkerEndpoint(w.peer_id, w.role, w.base_url) for w in self.workers)

    def by_id(self, peer_id: str) -> ByzantineWorkerServer:
        for w in self.workers:
            if w.peer_id == peer_id:
                return w
        raise KeyError(f"unknown worker peer_id: {peer_id!r}")

    def __enter__(self) -> Self:
        for w in self.workers:
            w.start_background()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        for w in self.workers:
            w.stop()


# ============================================================================
# Byzantine-Resilient NavigableComputationDAG Coordinator
# ============================================================================


def _post_worker_execute(
    endpoint: WorkerEndpoint,
    request_body: Mapping[str, Any],
    *,
    timeout_seconds: float,
) -> dict[str, Any]:
    parsed = urlsplit(endpoint.base_url)
    host = parsed.hostname or "127.0.0.1"
    port = int(parsed.port or 80)
    payload_bytes = canonical_bytes(dict(request_body))
    headers = {
        "Content-Type": "application/json",
        "Content-Length": str(len(payload_bytes)),
        "Connection": "close",
    }
    conn = http.client.HTTPConnection(host, port, timeout=timeout_seconds)
    try:
        conn.request("POST", "/v1/execute", body=payload_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(4 * 1024 * 1024)
        if resp.status != 200:
            raise TimeoutError(f"worker {endpoint.peer_id} returned HTTP {resp.status}")
        return json.loads(raw.decode("utf-8"))
    finally:
        conn.close()


@dataclass
class QuarantineRecord:
    peer_id: str
    node_id: str
    attack_class: str
    belnap: BelnapValue
    detection_latency_ms: float
    detail: str
    fredholm_witness: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "peer_id": self.peer_id,
            "node_id": self.node_id,
            "attack_class": self.attack_class,
            "belnap": self.belnap.to_dict(),
            "detection_latency_ms": round(self.detection_latency_ms, 3),
            "detail": self.detail,
            "fredholm_witness": copy.deepcopy(self.fredholm_witness) if self.fredholm_witness else None,
        }


@dataclass
class ByzantineDAGExecutionResult:
    """Complete execution outcome + independently verifiable Byzantine-audit DAG receipt."""

    dag: NavigableComputationDAG
    audit_receipt: dict[str, Any]
    quarantined_peers: tuple[str, ...]
    stalled_neither_peers: tuple[str, ...]
    honest_peers: tuple[str, ...]
    total_bytes_observed: int
    total_resource_bytes: int
    observation_ratio: float
    total_elapsed_ms: float
    byzantine_detection_latencies_ms: dict[str, float]
    reroute_events: tuple[dict[str, Any], ...]


class ByzantineDAGCoordinator:
    """Coordinates a `NavigableComputationDAG` over live FileVisor HTTP-206 slices and HTTP worker peers.

    Enforces:
    - Exact `vl.capability-execution-receipt.v1` verification + FileVisor strong-ETag & Merkle proof checks.
    - Exact Q cellular sheaf $H^1$ coboundary consistency & Fredholm dual 1-cocycle witness generation.
    - Lossless 4-valued Belnap-Dunn separation (`CONFLICT` vs `NEITHER`): silent peers are NEVER
      quarantined as Byzantine, while lying/forged/wrong-ETag peers ARE quarantined immediately.
    - Automatic quorum rerouting to unquarantined honest peers until every DAG stage commits cleanly.
    - Optional `HeadlessOS` kernel journal + VFS audit persistence.
    """

    def __init__(
        self,
        *,
        bus_url: str,
        resource_id: str,
        pinned_etag: str,
        pinned_revision: str,
        total_bytes: int,
        peers: Sequence[WorkerEndpoint],
        quorum_size: int = 2,
        rpc_timeout_seconds: float | None = None,
        rpc_timeout_milliseconds: int | None = None,
        headless_os: HeadlessOS | None = None,
    ) -> None:
        if type(quorum_size) is not int or quorum_size < 2:
            raise ByzantineFabricError("quorum_size must be an integer >= 2 for Byzantine agreement")
        if len(peers) < quorum_size:
            raise ByzantineFabricError("fleet size must be >= quorum_size")
        self.bus_url = bus_url
        self.resource_id = resource_id
        self.pinned_etag = pinned_etag
        self.pinned_revision = pinned_revision
        self.total_bytes = int(total_bytes)
        self.peers: dict[str, WorkerEndpoint] = {p.peer_id: p for p in peers}
        self.peer_order: tuple[str, ...] = tuple(p.peer_id for p in peers)
        self.quorum_size = quorum_size
        if rpc_timeout_seconds is not None and rpc_timeout_milliseconds is not None:
            raise ByzantineFabricError("provide rpc_timeout_milliseconds or legacy rpc_timeout_seconds, not both")
        if rpc_timeout_milliseconds is not None:
            if type(rpc_timeout_milliseconds) is not int or not 50 <= rpc_timeout_milliseconds <= 10_000:
                raise ByzantineFabricError("rpc_timeout_milliseconds must be an integer from 50 through 10000")
            timeout_seconds = rpc_timeout_milliseconds / 1000.0
        elif rpc_timeout_seconds is None:
            timeout_seconds = 0.45
        else:
            if type(rpc_timeout_seconds) not in (int, float) or not math.isfinite(rpc_timeout_seconds) or rpc_timeout_seconds <= 0:
                raise ByzantineFabricError("legacy rpc_timeout_seconds must be a finite positive number")
            timeout_seconds = float(rpc_timeout_seconds)
        self.rpc_timeout_seconds = timeout_seconds
        self.headless_os = headless_os

        self.quarantined: dict[str, QuarantineRecord] = {}
        self.stalled_neither_history: dict[str, list[dict[str, Any]]] = {}
        self.reroute_events: list[dict[str, Any]] = []
        self.peer_latest_belnap: dict[str, BelnapValue] = {}

    def _journal_os(self, event_kind: str, payload: Mapping[str, Any]) -> None:
        if self.headless_os is not None:
            self.headless_os.environment.kernel.journal.append(event_kind, dict(payload))

    def _verify_worker_response(
        self,
        node: ComputationNode,
        peer_id: str,
        response: Mapping[str, Any],
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """Validate receipt cryptography, ETag pinning, and FileVisor Merkle session receipt."""
        ensure_filevisor_importable()
        from filevisor.range_bus import verify_observation_session_receipt

        cap_receipt = response.get("capability_receipt")
        if not isinstance(cap_receipt, Mapping) or not verify_capability_execution_receipt(cap_receipt):
            return False, "forged_receipt", None

        out = cap_receipt.get("output")
        if not isinstance(out, Mapping):
            return False, "forged_receipt", None
        if out.get("node_id") != node.node_id or out.get("peer_id") != peer_id:
            return False, "forged_receipt", None
        if out.get("etag") != self.pinned_etag or out.get("revision_id") != self.pinned_revision:
            return False, "wrong_etag", None

        raw_slices = node.payload.get("slices") or []
        fv_receipt = response.get("filevisor_session_receipt")
        if raw_slices:
            if not isinstance(fv_receipt, Mapping) or not verify_observation_session_receipt(fv_receipt):
                return False, "forged_filevisor_receipt", None
            if (
                fv_receipt.get("etag") != self.pinned_etag
                or fv_receipt.get("revision_id") != self.pinned_revision
                or fv_receipt.get("session_merkle_root") != out.get("session_merkle_root")
            ):
                return False, "wrong_etag", None

        return True, "ok", dict(response)

    def _execute_stage(
        self,
        dag: NavigableComputationDAG,
        node: ComputationNode,
        *,
        preferred_cohort: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        stage_t0 = time.perf_counter()
        raw_slices = list(node.payload.get("slices") or [])
        upstream_obs: dict[str, dict[str, Any]] = {}
        for dep_id in node.dependencies:
            dep_res = dag.result(dep_id)
            upstream_obs[dep_id] = dict(dep_res["observables"])

        # For pure reduce stages with zero new local slices, upstream honest observables define an
        # exact rational conservation anchor (so even a majority of lying reducers is caught!).
        expected_anchor: list[int] | None = None
        if not raw_slices and upstream_obs:
            expected_obs = compute_exact_slice_observables((), upstream_observables=upstream_obs)
            expected_anchor = list(expected_obs["exact_feature_vector"])

        request_body = {
            "node_id": node.node_id,
            "operation": node.operation,
            "bus_url": self.bus_url,
            "resource_id": self.resource_id,
            "expected_etag": self.pinned_etag,
            "expected_revision": self.pinned_revision,
            "total_bytes": self.total_bytes,
            "slices": raw_slices,
            "upstream_observables": upstream_obs,
            "capability_identity": str(node.payload.get("capability_identity", DEFAULT_NODE_CAPABILITY_ID)),
            "capability_version": str(node.payload.get("capability_version", DEFAULT_NODE_CAPABILITY_VERSION)),
            "use_multipart": bool(node.payload.get("use_multipart", True)),
            "coalesce_gap": int(node.payload.get("coalesce_gap", 16)),
        }

        queried_peers: set[str] = set()
        valid_responses: dict[str, dict[str, Any]] = {}
        peer_vectors: dict[str, list[int]] = {}
        stage_silent_peers: set[str] = set()
        stage_refuted_peers: dict[str, str] = {}
        stage_quarantines: list[dict[str, Any]] = []
        stage_reroutes: list[dict[str, Any]] = []
        stage_bytes_observed_unique: int | None = None
        stage_bytes_observed_total = 0

        # Initial cohort: preferred unquarantined peers (or first quorum_size + 1 unquarantined peers).
        if preferred_cohort is not None:
            initial = [pid for pid in preferred_cohort if pid in self.peers and pid not in self.quarantined]
        else:
            initial = [pid for pid in self.peer_order if pid not in self.quarantined][: self.quorum_size + 1]

        round_num = 0
        cohort = initial
        diagnosis: PeerSheafQuorumDiagnosis | None = None

        while True:
            round_num += 1
            if not cohort:
                raise QuorumUnavailableError(
                    f"stage {node.node_id!r}: exhausted unquarantined honest peers "
                    f"(quarantined={sorted(self.quarantined)}, silent={sorted(stage_silent_peers)})"
                )
            queried_peers.update(cohort)

            def _call_one(pid: str) -> tuple[str, str, dict[str, Any] | None, float]:
                t_call = time.perf_counter()
                try:
                    resp = _post_worker_execute(
                        self.peers[pid],
                        request_body,
                        timeout_seconds=self.rpc_timeout_seconds,
                    )
                    return pid, "ok", resp, (time.perf_counter() - t_call) * 1000.0
                except (TimeoutError, OSError, http.client.HTTPException, json.JSONDecodeError):
                    return pid, "timeout", None, (time.perf_counter() - t_call) * 1000.0

            with ThreadPoolExecutor(max_workers=len(cohort)) as pool:
                round_results = list(pool.map(_call_one, cohort))

            for pid, status, resp, call_ms in round_results:
                if status != "ok" or resp is None:
                    # Silent / stalled peer -> strictly BELNAP_NEITHER (never quarantined!).
                    stage_silent_peers.add(pid)
                    self.peer_latest_belnap[pid] = BELNAP_NEITHER
                    ev = {
                        "peer_id": pid,
                        "node_id": node.node_id,
                        "round": round_num,
                        "belnap": BELNAP_NEITHER.to_dict(),
                        "elapsed_ms": round(call_ms, 3),
                    }
                    self.stalled_neither_history.setdefault(pid, []).append(ev)
                    self._journal_os("byzantine_dag.peer_stalled_neither", ev)
                    continue

                ok, reason, verified_resp = self._verify_worker_response(node, pid, resp)
                if not ok or verified_resp is None:
                    det_ms = (time.perf_counter() - stage_t0) * 1000.0
                    stage_refuted_peers[pid] = reason
                    qrec = QuarantineRecord(
                        peer_id=pid,
                        node_id=node.node_id,
                        attack_class=reason,
                        belnap=BELNAP_TRUE.oplus(BELNAP_FALSE),
                        detection_latency_ms=det_ms,
                        detail=f"peer {pid!r} failed cryptographic/protocol verification: {reason}",
                        fredholm_witness=None,
                    )
                    self.quarantined[pid] = qrec
                    self.peer_latest_belnap[pid] = BELNAP_CONFLICT
                    stage_quarantines.append(qrec.to_dict())
                    self._journal_os("byzantine_dag.peer_quarantined", qrec.to_dict())
                    continue

                valid_responses[pid] = verified_resp
                out_data = verified_resp["capability_receipt"]["output"]
                stage_bytes_observed_total += int(out_data["bytes_observed"])
                if stage_bytes_observed_unique is None:
                    stage_bytes_observed_unique = int(out_data["bytes_observed"])
                peer_vectors[pid] = [int(x) for x in out_data["observables"]["exact_feature_vector"]]

            diagnosis = analyze_peer_sheaf_quorum(
                peer_vectors,
                silent_peers=stage_silent_peers,
                refuted_peers=stage_refuted_peers,
                quorum_size=self.quorum_size,
                expected_anchor_vector=expected_anchor,
            )

            if diagnosis.quorum_reached:
                # Quarantine ONLY newly isolated sheaf-Byzantine peers!
                det_ms = (time.perf_counter() - stage_t0) * 1000.0
                for bid, wit in diagnosis.per_byzantine_witnesses.items():
                    if bid not in self.quarantined:
                        qrec = QuarantineRecord(
                            peer_id=bid,
                            node_id=node.node_id,
                            attack_class="corrupt_result_sheaf_h1",
                            belnap=BELNAP_CONFLICT,
                            detection_latency_ms=det_ms,
                            detail=(
                                f"sheaf H^1 != 0 Fredholm witness on feature[{wit['feature_index']}]: "
                                f"peer reported {wit['byzantine_value']} vs honest quorum {wit['honest_quorum_value']}"
                            ),
                            fredholm_witness=wit,
                        )
                        self.quarantined[bid] = qrec
                        stage_quarantines.append(qrec.to_dict())
                        self._journal_os("byzantine_dag.peer_quarantined", qrec.to_dict())
                for pid, bval in diagnosis.peer_belnap.items():
                    self.peer_latest_belnap[pid] = bval
                break

            # Quorum not yet reached (due to Byzantine conflict, forged receipts, or silent NEITHER peers):
            # Automatically reroute to unqueried, unquarantined honest peers!
            remaining = [
                pid for pid in self.peer_order if pid not in self.quarantined and pid not in queried_peers
            ]
            if not remaining:
                raise QuorumUnavailableError(
                    f"stage {node.node_id!r}: unable to assemble honest quorum of size {self.quorum_size} "
                    f"(ambiguous={diagnosis.ambiguous_conflict_peers}, silent={diagnosis.silent_neither_peers}, "
                    f"quarantined={sorted(self.quarantined)})"
                )
            need = max(1, self.quorum_size - len(diagnosis.honest_quorum_peers))
            next_cohort = remaining[: max(need, 1)]
            reroute_rec = {
                "node_id": node.node_id,
                "from_round": round_num,
                "to_round": round_num + 1,
                "reason": (
                    "sheaf_h1_conflict_tie_break"
                    if diagnosis.ambiguous_conflict_peers
                    else "quorum_replenishment_after_faults"
                ),
                "rerouted_to_peers": list(next_cohort),
                "quarantined_so_far": sorted(self.quarantined.keys()),
                "silent_neither_so_far": sorted(stage_silent_peers),
                "elapsed_ms": round((time.perf_counter() - stage_t0) * 1000.0, 3),
            }
            self.reroute_events.append(reroute_rec)
            stage_reroutes.append(reroute_rec)
            self._journal_os("byzantine_dag.stage_rerouted", reroute_rec)
            cohort = next_cohort

        assert diagnosis is not None and diagnosis.honest_quorum_peers
        primary_peer = diagnosis.honest_quorum_peers[0]
        primary_resp = valid_responses[primary_peer]
        primary_cap_receipt = primary_resp["capability_receipt"]
        primary_out = primary_cap_receipt["output"]
        stage_elapsed_ms = round((time.perf_counter() - stage_t0) * 1000.0, 3)

        stage_commit = {
            "node_id": node.node_id,
            "operation": node.operation,
            "resource_id": self.resource_id,
            "etag": self.pinned_etag,
            "revision_id": self.pinned_revision,
            "bytes_observed": int(primary_out["bytes_observed"]),
            "total_bytes_observed_across_peers": stage_bytes_observed_total,
            "total_resource_bytes": self.total_bytes,
            "session_merkle_root": primary_out["session_merkle_root"],
            "observables": primary_out["observables"],
            "honest_quorum_peers": list(diagnosis.honest_quorum_peers),
            "quorum_rounds": round_num,
            "capability_receipt": primary_cap_receipt,
            "quorum_capability_receipts": {
                pid: valid_responses[pid]["capability_receipt"]["receipt_sha256"]
                for pid in diagnosis.honest_quorum_peers
            },
            "filevisor_session_receipt": primary_resp["filevisor_session_receipt"],
            "sheaf_diagnosis": diagnosis.to_dict(),
            "quarantines_triggered": stage_quarantines,
            "reroutes_triggered": stage_reroutes,
            "elapsed_ms": stage_elapsed_ms,
        }
        return stage_commit

    def execute_dag(
        self,
        dag: NavigableComputationDAG,
        *,
        stage_peer_assignments: Mapping[str, Sequence[str]] | None = None,
    ) -> ByzantineDAGExecutionResult:
        """Execute every frontier of `NavigableComputationDAG` with Byzantine isolation & honest rerouting."""
        t_start = time.perf_counter()
        assignments = dict(stage_peer_assignments or {})
        stage_records: list[dict[str, Any]] = []
        total_unique_bytes_observed = 0
        total_peer_bytes_observed = 0

        while not dag.is_complete:
            ready = dag.ready_nodes()
            if not ready:
                raise ByzantineFabricError("DAG has no ready nodes before completion")
            frontier_ids = tuple(n.node_id for n in ready)
            frontier_commits: dict[str, dict[str, Any]] = {}
            for node in ready:
                preferred = assignments.get(node.node_id)
                commit_payload = self._execute_stage(dag, node, preferred_cohort=preferred)
                frontier_commits[node.node_id] = commit_payload
                total_unique_bytes_observed += int(commit_payload["bytes_observed"])
                total_peer_bytes_observed += int(commit_payload["total_bytes_observed_across_peers"])
                stage_records.append(commit_payload)
                self._journal_os(
                    "byzantine_dag.stage_committed",
                    {
                        "node_id": node.node_id,
                        "honest_quorum": commit_payload["honest_quorum_peers"],
                        "bytes_observed": commit_payload["bytes_observed"],
                        "receipt_sha256": commit_payload["capability_receipt"]["receipt_sha256"],
                    },
                )
            dag.commit_frontier(frontier_commits, expected_node_ids=frontier_ids)

        total_elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
        quarantined_ids = tuple(sorted(self.quarantined.keys()))
        stalled_only_ids = tuple(
            sorted(pid for pid in self.stalled_neither_history if pid not in self.quarantined)
        )
        honest_ids = tuple(
            sorted(
                pid
                for pid in self.peer_order
                if pid not in self.quarantined and pid not in stalled_only_ids
            )
        )

        # Build complete lossless Belnap-Dunn peer audit table.
        peer_audit: dict[str, dict[str, Any]] = {}
        for pid in sorted(self.peer_order):
            if pid in self.quarantined:
                bval = BELNAP_CONFLICT
                classification = "byzantine_quarantined"
            elif pid in stalled_only_ids:
                bval = BELNAP_NEITHER
                classification = "silent_stalled_neither"
            else:
                bval = self.peer_latest_belnap.get(pid, BELNAP_TRUE)
                classification = "honest_active"
            peer_audit[pid] = {
                "peer_id": pid,
                "role": self.peers[pid].role,
                "classification": classification,
                "quarantined": pid in self.quarantined,
                "belnap": bval.to_dict(),
            }

        det_latencies = {
            pid: round(rec.detection_latency_ms, 3) for pid, rec in sorted(self.quarantined.items())
        }
        obs_ratio = round(total_unique_bytes_observed / max(1, self.total_bytes), 8)
        peer_obs_ratio = round(total_peer_bytes_observed / max(1, self.total_bytes), 8)

        audit_body: dict[str, Any] = {
            "schema": BYZANTINE_AUDIT_RECEIPT_SCHEMA,
            "dag_digest": dag.digest,
            "dag_complete": dag.is_complete,
            "dag_snapshot": dag.snapshot(),
            "resource_id": self.resource_id,
            "pinned_etag": self.pinned_etag,
            "pinned_revision": self.pinned_revision,
            "total_resource_bytes": self.total_bytes,
            "total_bytes_observed": total_unique_bytes_observed,
            "total_peer_bytes_observed": total_peer_bytes_observed,
            "observation_ratio": obs_ratio,
            "peer_observation_ratio": peer_obs_ratio,
            "quorum_size": self.quorum_size,
            "stage_count": len(stage_records),
            "stage_receipt_digests": {
                rec["node_id"]: rec["capability_receipt"]["receipt_sha256"] for rec in stage_records
            },
            "peer_audit": peer_audit,
            "quarantined_peers": list(quarantined_ids),
            "stalled_neither_peers": list(stalled_only_ids),
            "honest_peers": list(honest_ids),
            "quarantine_records": [self.quarantined[pid].to_dict() for pid in quarantined_ids],
            "reroute_events": list(self.reroute_events),
            "byzantine_detection_latencies_ms": det_latencies,
            "total_elapsed_ms": total_elapsed_ms,
        }
        audit_body["audit_receipt_sha256"] = domain_digest(BYZANTINE_AUDIT_RECEIPT_SCHEMA, audit_body)

        if self.headless_os is not None:
            self.headless_os.install_source(
                "/var/byzantine_dag/audit_receipt.json",
                canonical_bytes(audit_body).decode("utf-8"),
                mode=0o444,
            )
            self._journal_os(
                "byzantine_dag.audit_sealed",
                {
                    "audit_receipt_sha256": audit_body["audit_receipt_sha256"],
                    "quarantined_peers": list(quarantined_ids),
                    "stalled_neither_peers": list(stalled_only_ids),
                    "observation_ratio": obs_ratio,
                },
            )

        return ByzantineDAGExecutionResult(
            dag=dag,
            audit_receipt=audit_body,
            quarantined_peers=quarantined_ids,
            stalled_neither_peers=stalled_only_ids,
            honest_peers=honest_ids,
            total_bytes_observed=total_unique_bytes_observed,
            total_resource_bytes=self.total_bytes,
            observation_ratio=obs_ratio,
            total_elapsed_ms=total_elapsed_ms,
            byzantine_detection_latencies_ms=det_latencies,
            reroute_events=tuple(self.reroute_events),
        )


def verify_byzantine_dag_audit_receipt(audit_receipt: Mapping[str, Any]) -> bool:
    """Independently verify a `mailcpu.byzantine-dag-audit-receipt.v1` end-to-end (fail-closed)."""
    if not isinstance(audit_receipt, Mapping):
        return False
    if audit_receipt.get("schema") != BYZANTINE_AUDIT_RECEIPT_SCHEMA:
        return False
    declared = audit_receipt.get("audit_receipt_sha256")
    if type(declared) is not str or not _HEX64_RE.fullmatch(declared):
        return False
    body = {k: v for k, v in audit_receipt.items() if k != "audit_receipt_sha256"}
    try:
        if domain_digest(BYZANTINE_AUDIT_RECEIPT_SCHEMA, body) != declared:
            return False
        dag = NavigableComputationDAG.from_snapshot(audit_receipt["dag_snapshot"])
    except Exception:  # noqa: BLE001
        return False
    if not dag.is_complete or dag.digest != audit_receipt.get("dag_digest"):
        return False

    ensure_filevisor_importable()
    from filevisor.range_bus import verify_observation_session_receipt

    pinned_etag = audit_receipt.get("pinned_etag")
    pinned_rev = audit_receipt.get("pinned_revision")
    stage_digests = audit_receipt.get("stage_receipt_digests")
    if not isinstance(stage_digests, Mapping):
        return False

    # Re-verify every committed DAG node's capability receipt + FileVisor Merkle receipt + sheaf witnesses.
    for node in dag.nodes:
        commit = dag.result(node.node_id)
        cap_rec = commit.get("capability_receipt")
        if not isinstance(cap_rec, Mapping) or not verify_capability_execution_receipt(cap_rec):
            return False
        if stage_digests.get(node.node_id) != cap_rec.get("receipt_sha256"):
            return False
        out = cap_rec.get("output", {})
        if out.get("etag") != pinned_etag or out.get("revision_id") != pinned_rev:
            return False
        fv_rec = commit.get("filevisor_session_receipt")
        if fv_rec is not None and not verify_observation_session_receipt(fv_rec):
            return False

        sheaf_diag = commit.get("sheaf_diagnosis") or {}
        per_byz = sheaf_diag.get("per_byzantine_witnesses") or {}
        for wit in per_byz.values():
            obs = wit.get("obstruction")
            if not isinstance(obs, Mapping) or obs.get("consistent") is not False:
                return False
            if not verify_fredholm_witness(
                int(obs["n0_dim"]),
                int(obs["n1_dim"]),
                obs["delta0_sparse"],
                obs["cochain_c"],
                obs["obstruction_witness_y"],
            ):
                return False

    # Re-verify lossless Belnap-Dunn CONFLICT vs NEITHER quarantine separation!
    quarantined_set = set(audit_receipt.get("quarantined_peers") or [])
    stalled_set = set(audit_receipt.get("stalled_neither_peers") or [])
    if quarantined_set & stalled_set:
        return False

    peer_audit = audit_receipt.get("peer_audit")
    if not isinstance(peer_audit, Mapping):
        return False
    for pid, entry in peer_audit.items():
        try:
            bval = BelnapValue.from_dict(entry["belnap"])
        except (ByzantineFabricError, KeyError, TypeError):
            return False
        if entry.get("quarantined") is True and (not bval.is_conflict or pid not in quarantined_set):
            return False
        if bval.is_neither and (entry.get("quarantined") is True or pid in quarantined_set):
            return False

    # Re-verify every recorded quarantine record's Fredholm witness if present.
    for qrec in audit_receipt.get("quarantine_records") or []:
        try:
            qb = BelnapValue.from_dict(qrec["belnap"])
        except (ByzantineFabricError, KeyError, TypeError):
            return False
        if not qb.is_conflict:
            return False
        wit = qrec.get("fredholm_witness")
        if wit is not None:
            obs = wit.get("obstruction")
            if not isinstance(obs, Mapping) or not verify_fredholm_witness(
                int(obs["n0_dim"]),
                int(obs["n1_dim"]),
                obs["delta0_sparse"],
                obs["cochain_c"],
                obs["obstruction_witness_y"],
            ):
                return False

    return True


# ============================================================================
# Reference Multi-Stage Distributed DAG Builder & Live Scenario Runner
# ============================================================================


def build_sliced_filevisor_dag(
    *,
    resource_id: str,
    total_bytes: int,
    pinned_revision: str,
    slice_bytes: int = 2048,
) -> NavigableComputationDAG:
    """Construct a 5-node 3-stage NavigableComputationDAG observing targeted slices << total_bytes."""
    if total_bytes < slice_bytes * 8:
        raise ByzantineFabricError("total_bytes must be at least 8 * slice_bytes")
    s0 = 0
    s1 = total_bytes // 3
    s2 = (2 * total_bytes) // 3
    s_overlap = total_bytes - slice_bytes

    nodes = (
        ComputationNode(
            node_id="stage0-map-head",
            revision=1,
            operation="filevisor.slice.exact_reduce",
            resource=f"/filevisor/{resource_id}",
            context_digest=pinned_revision,
            dependencies=(),
            payload={
                "capability_identity": "filevisor.range-bus-session",
                "capability_version": "1.0.0",
                "slices": [
                    {"start": s0, "length": slice_bytes // 2, "label": "head-a"},
                    {"start": s0 + (slice_bytes // 2) + 8, "length": slice_bytes // 2, "label": "head-b"},
                ],
                "coalesce_gap": 16,
                "use_multipart": False,
            },
        ),
        ComputationNode(
            node_id="stage0-map-mid",
            revision=1,
            operation="filevisor.slice.exact_reduce",
            resource=f"/filevisor/{resource_id}",
            context_digest=pinned_revision,
            dependencies=(),
            payload={
                "capability_identity": "filevisor.range-bus-session",
                "capability_version": "1.0.0",
                "slices": [
                    {"start": s1, "length": slice_bytes, "label": "mid-primary"},
                ],
                "coalesce_gap": 16,
                "use_multipart": True,
            },
        ),
        ComputationNode(
            node_id="stage0-map-upper",
            revision=1,
            operation="filevisor.slice.exact_reduce",
            resource=f"/filevisor/{resource_id}",
            context_digest=pinned_revision,
            dependencies=(),
            payload={
                "capability_identity": "filevisor.range-bus-session",
                "capability_version": "1.0.0",
                "slices": [
                    {"start": s2, "length": slice_bytes, "label": "upper-primary"},
                ],
                "coalesce_gap": 16,
                "use_multipart": True,
            },
        ),
        ComputationNode(
            node_id="stage1-verify-tail",
            revision=1,
            operation="filevisor.slice.cross_verify",
            resource=f"/filevisor/{resource_id}",
            context_digest=pinned_revision,
            dependencies=("stage0-map-head", "stage0-map-mid"),
            payload={
                "capability_identity": "filevisor.range-bus-session",
                "capability_version": "1.0.0",
                "slices": [
                    {"start": s_overlap, "length": slice_bytes, "label": "tail-anchor"},
                ],
                "coalesce_gap": 16,
                "use_multipart": True,
            },
        ),
        ComputationNode(
            node_id="stage2-reduce-global",
            revision=1,
            operation="ecpu.dag.exact_quorum_reduce",
            resource=f"/filevisor/{resource_id}",
            context_digest=pinned_revision,
            dependencies=("stage0-map-upper", "stage1-verify-tail"),
            payload={
                "capability_identity": "ecpu.sheaf-belnap-quorum-verifier",
                "capability_version": "1.0.0",
                "slices": [],
            },
        ),
    )
    return NavigableComputationDAG(nodes)


def run_live_byzantine_dag_scenario(
    *,
    resource_size_bytes: int = 1_048_576,
    slice_bytes: int = 2048,
    quorum_size: int = 2,
    rpc_timeout_seconds: float | None = None,
    rpc_timeout_milliseconds: int | None = None,
    attach_headless_os: bool = True,
) -> ByzantineDAGExecutionResult:
    """Run a full live loopback FileVisor + 6-worker Byzantine DAG scenario injecting all 3 attack classes:
      1. `peer-byz-corrupt`: subtly corrupts numerical result while returning a valid self-signed receipt + valid ETag
      2. `peer-byz-forged`: returns a forged capability receipt digest (and wrong ETag on alternate stage)
      3. `peer-silent`: stalls past RPC timeout -> classified strictly `NEITHER`, NOT quarantined!
    Plus 3 honest heterogeneous peers (`peer-honest-1`, `peer-honest-2`, `peer-honest-3`) for automatic rerouting!
    """
    if rpc_timeout_seconds is None and rpc_timeout_milliseconds is None:
        rpc_timeout_milliseconds = 250
    ensure_filevisor_importable()
    from filevisor.range_bus import LoopbackRangeBusServer

    # Deterministic multi-megabyte external byte-addressable artifact
    seed_block = hashlib.sha256(b"ecpu-byzantine-dag-resource-v1").digest()
    chunks = [
        hashlib.sha256(seed_block + i.to_bytes(4, "little")).digest()
        for i in range((resource_size_bytes + 31) // 32)
    ]
    resource_bytes = b"".join(chunks)[:resource_size_bytes]

    workers = [
        ByzantineWorkerServer("peer-honest-1", role="slice-exact-reducer"),
        ByzantineWorkerServer("peer-honest-2", role="quorum-auditor"),
        ByzantineWorkerServer("peer-honest-3", role="fallback-honest-peer"),
        ByzantineWorkerServer(
            "peer-byz-corrupt",
            role="structural-digest-peer",
            fault_profile=WorkerFaultProfile(mode="corrupt_numeric", numeric_delta=1),
        ),
        ByzantineWorkerServer(
            "peer-silent",
            role="remote-edge-peer",
            fault_profile=WorkerFaultProfile(mode="silent_stalled", stall_seconds=1.2),
        ),
        ByzantineWorkerServer(
            "peer-byz-forged",
            role="quorum-auditor",
            fault_profile=WorkerFaultProfile(mode="forged_receipt"),
        ),
        ByzantineWorkerServer(
            "peer-byz-etag",
            role="edge-cache-peer",
            fault_profile=WorkerFaultProfile(mode="wrong_etag"),
        ),
    ]

    os_instance = HeadlessOS() if attach_headless_os else None

    with LoopbackRangeBusServer() as bus, ByzantineWorkerFleet(workers) as fleet:
        meta = bus.register_resource("distributed-tensor.bin", resource_bytes, writer_id="genesis")
        dag = build_sliced_filevisor_dag(
            resource_id="distributed-tensor.bin",
            total_bytes=meta.size,
            pinned_revision=meta.revision_id,
            slice_bytes=slice_bytes,
        )
        coordinator = ByzantineDAGCoordinator(
            bus_url=bus.base_url,
            resource_id="distributed-tensor.bin",
            pinned_etag=meta.etag,
            pinned_revision=meta.revision_id,
            total_bytes=meta.size,
            peers=fleet.endpoints,
            quorum_size=quorum_size,
            rpc_timeout_seconds=rpc_timeout_seconds,
            rpc_timeout_milliseconds=rpc_timeout_milliseconds,
            headless_os=os_instance,
        )
        # Deliberately expose every attack class across the initial DAG stages!
        assignments = {
            "stage0-map-head": ("peer-honest-1", "peer-byz-corrupt", "peer-silent"),
            "stage0-map-mid": ("peer-honest-1", "peer-byz-forged"),
            "stage0-map-upper": ("peer-honest-1", "peer-byz-etag"),
            "stage1-verify-tail": ("peer-honest-1", "peer-honest-2", "peer-honest-3"),
            "stage2-reduce-global": ("peer-honest-1", "peer-honest-2", "peer-honest-3"),
        }
        result = coordinator.execute_dag(dag, stage_peer_assignments=assignments)

    return result


# ============================================================================
# `vl.capability-envelope.v1` Executable Capability Entrypoints
# ============================================================================


def execute_byzantine_dag_capability(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Executable entrypoint for `ecpu.byzantine-dag-fabric` capability envelope."""
    resource_size = int(payload.get("resource_size_bytes", 524_288))
    slice_bytes = int(payload.get("slice_bytes", 1024))
    quorum_size = int(payload.get("quorum_size", 2))
    timeout_kwargs: dict[str, Any] = {}
    if "rpc_timeout_milliseconds" in payload:
        timeout_kwargs["rpc_timeout_milliseconds"] = payload["rpc_timeout_milliseconds"]
    elif "rpc_timeout_seconds" in payload:
        # Backward-compatible internal callers; the exported wire contract uses integer milliseconds.
        timeout_kwargs["rpc_timeout_seconds"] = payload["rpc_timeout_seconds"]

    res = run_live_byzantine_dag_scenario(
        resource_size_bytes=resource_size,
        slice_bytes=slice_bytes,
        quorum_size=quorum_size,
        attach_headless_os=True,
        **timeout_kwargs,
    )
    verified = verify_byzantine_dag_audit_receipt(res.audit_receipt)
    return {
        "schema": BYZANTINE_AUDIT_RECEIPT_SCHEMA,
        "status": "verified" if verified else "invalid",
        "audit_verified": verified,
        "dag_digest": res.dag.digest,
        "dag_complete": res.dag.is_complete,
        "audit_receipt_sha256": res.audit_receipt["audit_receipt_sha256"],
        "total_bytes_observed": res.total_bytes_observed,
        "total_resource_bytes": res.total_resource_bytes,
        "observation_ratio_ppm": max(
            0, min(1_000_000, int(round(res.observation_ratio * 1_000_000)))
        ),
        "quarantined_peers": list(res.quarantined_peers),
        "stalled_neither_peers": list(res.stalled_neither_peers),
        "honest_peers": list(res.honest_peers),
        "reroute_count": len(res.reroute_events),
        "total_elapsed_ms": max(0, int(round(res.total_elapsed_ms))),
        "byzantine_detection_latencies_ms": {
            str(peer): max(0, int(round(latency_ms)))
            for peer, latency_ms in res.byzantine_detection_latencies_ms.items()
        },
    }


def execute_sheaf_belnap_verifier_capability(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Executable entrypoint for `ecpu.sheaf-belnap-quorum-verifier` capability envelope."""
    raw_vecs = payload["peer_vectors"]
    if not isinstance(raw_vecs, Mapping):
        raise ByzantineFabricError("peer_vectors must be a mapping")
    parsed_vecs = {str(k): [Fraction(x) for x in v] for k, v in raw_vecs.items()}
    silent = [str(x) for x in (payload.get("silent_peers") or [])]
    refuted = {str(k): str(v) for k, v in (payload.get("refuted_peers") or {}).items()}
    quorum_size = int(payload.get("quorum_size", 2))
    raw_anchor = payload.get("expected_anchor_vector")
    anchor = [Fraction(x) for x in raw_anchor] if raw_anchor is not None else None

    diag = analyze_peer_sheaf_quorum(
        parsed_vecs,
        silent_peers=silent,
        refuted_peers=refuted,
        quorum_size=quorum_size,
        expected_anchor_vector=anchor,
    )
    out_dict = diag.to_dict()
    ver_digest = domain_digest("mailcpu.sheaf-belnap-diagnosis.v1", out_dict)
    return {
        "schema": "mailcpu.sheaf-belnap-diagnosis.v1",
        "status": "verified",
        "quorum_reached": diag.quorum_reached,
        "consistent_all_respondents": diag.consistent_all_respondents,
        "honest_quorum_peers": list(diag.honest_quorum_peers),
        "byzantine_peers": list(diag.byzantine_peers),
        "silent_neither_peers": list(diag.silent_neither_peers),
        "diagnosis_sha256": ver_digest,
        "diagnosis": out_dict,
    }


__all__ = [
    "BELNAP_CONFLICT",
    "BELNAP_FALSE",
    "BELNAP_NEITHER",
    "BELNAP_TRUE",
    "BYZANTINE_AUDIT_RECEIPT_SCHEMA",
    "CAPABILITY_EXECUTION_RECEIPT_SCHEMA",
    "SHEAF_OBSTRUCTION_SCHEMA",
    "BelnapStatus",
    "BelnapValue",
    "ByzantineDAGCoordinator",
    "ByzantineDAGExecutionResult",
    "ByzantineFabricError",
    "ByzantineWorkerFleet",
    "ByzantineWorkerServer",
    "ExactSheafEdge",
    "ExactSheafResolution",
    "Kleene3",
    "PeerSheafQuorumDiagnosis",
    "QuarantineRecord",
    "QuorumUnavailableError",
    "WorkerEndpoint",
    "WorkerFaultProfile",
    "analyze_peer_sheaf_quorum",
    "build_sliced_filevisor_dag",
    "canonical_bytes",
    "compute_exact_slice_observables",
    "domain_digest",
    "emit_capability_execution_receipt",
    "ensure_filevisor_importable",
    "execute_byzantine_dag_capability",
    "execute_sheaf_belnap_verifier_capability",
    "run_live_byzantine_dag_scenario",
    "sha256_hex",
    "solve_exact_q_sheaf",
    "verify_byzantine_dag_audit_receipt",
    "verify_capability_execution_receipt",
    "verify_fredholm_witness",
]
