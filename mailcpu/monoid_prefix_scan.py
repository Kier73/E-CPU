r"""Associative Monoid Prefix-Scan Segment Tree for O(log P) Incremental E-CPU Tape Updates.

Governing Equations (strictly exact integer / zero-float arithmetic):
  1. Monoid Homomorphism:
       Phi(w_1 . w_2) = Phi(w_2) o Phi(w_1) in M,
     supporting three exact finite-representation algebraic monoids:
       - `FSM`:     finite-state transformation monoid T_Q = {f : Q -> Q}
       - `AFF_MOD`: modular affine endomorphisms (M, c) mod m on (Z_m)^d
       - `TROP`:    max-plus tropical matrices over Z U {-inf}
  2. Segment Tree Composition (P = ceil(N / B) chunks):
       T_{[0, P)} = T_{P-1} o ... o T_0,   s_N = T_{[0, P)}(s_0).
     A live edit at tape index k updates chunk c = k // B in O(B + log P) exact compositions
     with 0-bit drift versus full O(N) sequential replay.
  3. Fail-Closed Aliasing Guard:
     Any tape block exhibiting data-dependent memory aliasing (LOAD/STORE overlap) is
     explicitly refused (`MonoidAdmissionError`) rather than silently mis-lifted.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

TROP_NEG_INF: int = -(10**18)


class MonoidAdmissionError(ValueError):
    """Raised fail-closed when a tape kernel or monoid composition violates algebraic preconditions."""


def _mat_mul_mod(a: tuple[tuple[int, ...], ...], b: tuple[tuple[int, ...], ...], mod: int) -> tuple[tuple[int, ...], ...]:
    n = len(a)
    m = len(b[0])
    k_dim = len(b)
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(k_dim)) % mod for j in range(m))
        for i in range(n)
    )


def _mat_vec_mod(a: tuple[tuple[int, ...], ...], v: tuple[int, ...], mod: int) -> tuple[int, ...]:
    return tuple(sum(row[j] * v[j] for j in range(len(v))) % mod for row in a)


def _trop_mul(a: tuple[tuple[int, ...], ...], b: tuple[tuple[int, ...], ...]) -> tuple[tuple[int, ...], ...]:
    n = len(a)
    m = len(b[0])
    k_dim = len(b)
    out: list[tuple[int, ...]] = []
    for i in range(n):
        row: list[int] = []
        for j in range(m):
            best = TROP_NEG_INF
            for k in range(k_dim):
                ak, bk = a[i][k], b[k][j]
                if ak > TROP_NEG_INF // 2 and bk > TROP_NEG_INF // 2:
                    val = ak + bk
                    best = max(best, val)
            row.append(best)
        out.append(tuple(row))
    return tuple(out)


def _trop_vec(a: tuple[tuple[int, ...], ...], v: tuple[int, ...]) -> tuple[int, ...]:
    out: list[int] = []
    for row in a:
        best = TROP_NEG_INF
        for j, aij in enumerate(row):
            vj = v[j]
            if aij > TROP_NEG_INF // 2 and vj > TROP_NEG_INF // 2:
                val = aij + vj
                best = max(best, val)
        out.append(best)
    return tuple(out)


@dataclass(frozen=True)
class MonoidTransfer:
    """Exact zero-float monoid transfer element (FSM, AFF_MOD, or TROP)."""

    kind: str
    fsm_table: tuple[int, ...] = ()
    matrix: tuple[tuple[int, ...], ...] = ()
    bias: tuple[int, ...] = ()
    modulus: int = 0

    @classmethod
    def fsm(cls, table: Sequence[int]) -> MonoidTransfer:
        """Mathematics: construct a finite-state-machine transfer from a total transition table."""
        tbl = tuple(int(q) for q in table)
        n = len(tbl)
        if n == 0 or any(q < 0 or q >= n for q in tbl):
            raise MonoidAdmissionError("Invalid FSM transfer table")
        return cls(kind="FSM", fsm_table=tbl)

    @classmethod
    def affine_mod(
        cls,
        matrix: Sequence[Sequence[int]],
        bias: Sequence[int],
        modulus: int,
    ) -> MonoidTransfer:
        """Mathematics: construct an affine modular transfer from a matrix, bias, and positive modulus."""
        mod = int(modulus)
        if mod <= 0:
            raise MonoidAdmissionError(f"Modulus must be positive, got {mod}")
        mat = tuple(tuple(int(v) % mod for v in row) for row in matrix)
        vec = tuple(int(v) % mod for v in bias)
        d = len(mat)
        if d == 0 or len(vec) != d or any(len(r) != d for r in mat):
            raise MonoidAdmissionError("Affine transfer matrix/bias dimension mismatch")
        return cls(kind="AFF_MOD", matrix=mat, bias=vec, modulus=mod)

    @classmethod
    def tropical(cls, matrix: Sequence[Sequence[int]]) -> MonoidTransfer:
        """Mathematics: construct a square tropical max-plus transfer matrix."""
        mat = tuple(tuple(int(v) for v in row) for row in matrix)
        d = len(mat)
        if d == 0 or any(len(r) != d for r in mat):
            raise MonoidAdmissionError("Tropical transfer matrix must be non-empty square")
        return cls(kind="TROP", matrix=mat)

    @staticmethod
    def compose(right: MonoidTransfer, left: MonoidTransfer) -> MonoidTransfer:
        """Compute exact associative composition `(right o left)(x) = right(left(x))`."""
        if right.kind != left.kind:
            raise MonoidAdmissionError(f"Cannot compose mismatched monoids: {right.kind} vs {left.kind}")
        if right.kind == "FSM":
            if len(right.fsm_table) != len(left.fsm_table):
                raise MonoidAdmissionError("FSM state-space size mismatch")
            return MonoidTransfer(
                kind="FSM",
                fsm_table=tuple(right.fsm_table[q] for q in left.fsm_table),
            )
        if right.kind == "AFF_MOD":
            if right.modulus != left.modulus or len(right.matrix) != len(left.matrix):
                raise MonoidAdmissionError("AFF_MOD dimension/modulus mismatch")
            mod = right.modulus
            m_comp = _mat_mul_mod(right.matrix, left.matrix, mod)
            mc_l = _mat_vec_mod(right.matrix, left.bias, mod)
            c_comp = tuple((mc_l[i] + right.bias[i]) % mod for i in range(len(right.bias)))
            return MonoidTransfer(kind="AFF_MOD", matrix=m_comp, bias=c_comp, modulus=mod)
        if right.kind == "TROP":
            if len(right.matrix) != len(left.matrix):
                raise MonoidAdmissionError("TROP dimension mismatch")
            return MonoidTransfer(kind="TROP", matrix=_trop_mul(right.matrix, left.matrix))
        raise MonoidAdmissionError(f"Unsupported monoid kind: {right.kind}")

    def apply(self, state: Sequence[int]) -> tuple[int, ...]:
        """Mathematics: apply this transfer to a state vector using its declared monoid algebra."""
        if self.kind == "FSM":
            if len(state) != 1:
                raise MonoidAdmissionError("FSM state must be a 1-tuple")
            q = int(state[0])
            if q < 0 or q >= len(self.fsm_table):
                raise MonoidAdmissionError(f"FSM state {q} out of range")
            return (self.fsm_table[q],)
        if self.kind == "AFF_MOD":
            if len(state) != len(self.bias):
                raise MonoidAdmissionError("AFF_MOD state dimension mismatch")
            mod = self.modulus
            s_mod = tuple(int(v) % mod for v in state)
            mv = _mat_vec_mod(self.matrix, s_mod, mod)
            return tuple((mv[i] + self.bias[i]) % mod for i in range(len(self.bias)))
        if self.kind == "TROP":
            if len(state) != len(self.matrix):
                raise MonoidAdmissionError("TROP state dimension mismatch")
            return _trop_vec(self.matrix, tuple(int(v) for v in state))
        raise MonoidAdmissionError(f"Unsupported monoid kind: {self.kind}")

    def canonical_digest(self) -> str:
        """Mathematics: compute the stable SHA-256 identity of the canonical transfer representation."""
        payload = {
            "bias": list(self.bias),
            "fsm_table": list(self.fsm_table),
            "kind": self.kind,
            "matrix": [list(r) for r in self.matrix],
            "modulus": self.modulus,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


class MonoidPrefixSegmentTree:
    """Iterative segment tree over associative `MonoidTransfer` chunks with O(log P) point updates."""

    def __init__(self, leaves: Sequence[MonoidTransfer]) -> None:
        if not leaves:
            raise MonoidAdmissionError("Segment tree requires at least one leaf transfer")
        self.num_leaves = len(leaves)
        self.size = 1
        while self.size < self.num_leaves:
            self.size <<= 1
        self.tree: list[MonoidTransfer | None] = [None] * (2 * self.size)
        for idx, leaf in enumerate(leaves):
            self.tree[self.size + idx] = leaf
        for idx in range(self.size - 1, 0, -1):
            self.tree[idx] = self._merge(self.tree[2 * idx], self.tree[2 * idx + 1])

    @staticmethod
    def _merge(
        left: MonoidTransfer | None,
        right: MonoidTransfer | None,
    ) -> MonoidTransfer | None:
        if left is None:
            return right
        if right is None:
            return left
        return MonoidTransfer.compose(right, left)

    def total_transfer(self) -> MonoidTransfer:
        """Mathematics: return the composed transfer represented by the segment-tree root."""
        root = self.tree[1]
        if root is None:
            raise MonoidAdmissionError("Empty segment tree root")
        return root

    def update_leaf(self, leaf_idx: int, transfer: MonoidTransfer) -> int:
        """Mathematics: replace one leaf and recompute affected ancestors, returning the merge count."""
        if leaf_idx < 0 or leaf_idx >= self.num_leaves:
            raise IndexError(f"Leaf index {leaf_idx} out of range [0, {self.num_leaves})")
        pos = self.size + leaf_idx
        self.tree[pos] = transfer
        pos >>= 1
        merges = 0
        while pos >= 1:
            self.tree[pos] = self._merge(self.tree[2 * pos], self.tree[2 * pos + 1])
            pos >>= 1
            merges += 1
        return merges

    def prefix_transfer(self, num_chunks: int) -> MonoidTransfer | None:
        """Return exact composition T_{num_chunks - 1} o ... o T_0 in O(log P)."""
        if num_chunks <= 0:
            return None
        hi = min(num_chunks, self.num_leaves) - 1
        l = self.size
        r = self.size + hi
        acc_l: MonoidTransfer | None = None
        acc_r: MonoidTransfer | None = None
        while l <= r:
            if l & 1:
                acc_l = self._merge(acc_l, self.tree[l])
                l += 1
            if not (r & 1):
                acc_r = self._merge(self.tree[r], acc_r)
                r -= 1
            l >>= 1
            r >>= 1
        return self._merge(acc_l, acc_r)


def admit_aliasing_free_block(opcodes: Iterable[str]) -> bool:
    """Fail-closed static check: refuse blocks that both LOAD and STORE memory (aliasing risk)."""
    ops = {str(op).upper() for op in opcodes}
    has_store = bool(ops & {"STORE", "STORE_MEM", "MEM_WRITE", "WRITE_PAGE"})
    has_load = bool(ops & {"LOAD", "LOAD_MEM", "MEM_READ", "READ_PAGE"})
    if has_store and has_load:
        raise MonoidAdmissionError(
            "REFUSED_MEMORY_ALIASING: block combines LOAD and STORE; associative monoid lifting forbidden"
        )
    return True


class IncrementalMonoidTape:
    """Chunked tape evaluator backed by `MonoidPrefixSegmentTree` for O(B + log P) live edits."""

    def __init__(
        self,
        symbols: Sequence[int],
        symbol_transfer: Callable[[int], MonoidTransfer],
        *,
        chunk_size: int = 16,
        block_opcodes: Iterable[str] = (),
    ) -> None:
        admit_aliasing_free_block(block_opcodes)
        if chunk_size <= 0:
            raise MonoidAdmissionError("chunk_size must be positive")
        if not symbols:
            raise MonoidAdmissionError("Tape symbols must be non-empty")
        self.symbols: list[int] = [int(s) for s in symbols]
        self.symbol_transfer = symbol_transfer
        self.chunk_size = int(chunk_size)
        leaves: list[MonoidTransfer] = []
        for start in range(0, len(self.symbols), self.chunk_size):
            leaves.append(self._fold_chunk(start))
        self.segtree = MonoidPrefixSegmentTree(leaves)

    def _fold_chunk(self, start: int) -> MonoidTransfer:
        end = min(start + self.chunk_size, len(self.symbols))
        acc = self.symbol_transfer(self.symbols[start])
        for idx in range(start + 1, end):
            acc = MonoidTransfer.compose(self.symbol_transfer(self.symbols[idx]), acc)
        return acc

    def evaluate(self, initial_state: Sequence[int]) -> tuple[int, ...]:
        """Mathematics: evaluate the full tape by applying its cached total transfer to the initial state."""
        return self.segtree.total_transfer().apply(initial_state)

    def edit_symbol(self, tape_index: int, new_symbol: int) -> int:
        """Apply single-symbol tape edit and update segment tree in O(chunk_size + log P).

        Rolls back `self.symbols[tape_index]` atomically if `symbol_transfer` or chunk
        composition rejects `new_symbol`, preventing tape/segment-tree divergence.
        """
        if tape_index < 0 or tape_index >= len(self.symbols):
            raise IndexError(f"Tape index {tape_index} out of range")
        old_symbol = self.symbols[tape_index]
        self.symbols[tape_index] = int(new_symbol)
        chunk_idx = tape_index // self.chunk_size
        try:
            new_leaf = self._fold_chunk(chunk_idx * self.chunk_size)
            return self.segtree.update_leaf(chunk_idx, new_leaf)
        except Exception:
            self.symbols[tape_index] = old_symbol
            raise

    def evaluate_prefix(self, num_symbols: int, initial_state: Sequence[int]) -> tuple[int, ...]:
        """Evaluate exact state after `num_symbols` in O(log P + chunk_size)."""
        if num_symbols <= 0:
            return tuple(int(v) for v in initial_state)
        n = min(num_symbols, len(self.symbols))
        full_chunks = n // self.chunk_size
        rem = n % self.chunk_size
        pref = self.segtree.prefix_transfer(full_chunks)
        state = pref.apply(initial_state) if pref is not None else tuple(int(v) for v in initial_state)
        base = full_chunks * self.chunk_size
        for idx in range(base, base + rem):
            state = self.symbol_transfer(self.symbols[idx]).apply(state)
        return state
