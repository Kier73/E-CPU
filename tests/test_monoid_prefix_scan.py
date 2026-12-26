"""Tests for E-CPU associative monoid prefix-scan segment tree (ChronoVL Pillar 4 + Gate 4)."""
from __future__ import annotations

import ast
import random
from pathlib import Path

import pytest

from mailcpu.monoid_prefix_scan import (
    TROP_NEG_INF,
    IncrementalMonoidTape,
    MonoidAdmissionError,
    MonoidTransfer,
    admit_aliasing_free_block,
)


def test_monoid_prefix_scan_strict_zero_float_ast() -> None:
    src_path = Path(__file__).resolve().parents[1] / "mailcpu" / "monoid_prefix_scan.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        assert not (
            isinstance(node, ast.Constant) and isinstance(node.value, float)
        ), f"Float literal forbidden: {node.value}"
        assert not isinstance(node, ast.Div), "True division `/` forbidden in zero-float monoid core"
        assert not (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "float"
        ), "float() cast forbidden"


def test_affine_mod_incremental_tape_live_edits_and_prefixes_exact() -> None:
    mod = 65536

    def sym_transfer(sym: int) -> MonoidTransfer:
        a = (2 * sym + 3) % mod
        b = (5 * sym + 1) % mod
        return MonoidTransfer.affine_mod(((a, 1), (0, 1)), (b, sym % mod), mod)

    rng = random.Random(2026)
    symbols = [rng.randint(0, 31) for _ in range(512)]
    tape = IncrementalMonoidTape(symbols, sym_transfer, chunk_size=16, block_opcodes=["ADD", "MUL", "XOR"])
    s0 = (17, 42)

    def ref_eval(syms: list[int], n: int) -> tuple[int, ...]:
        st = s0
        for x in syms[:n]:
            st = sym_transfer(x).apply(st)
        return st

    assert tape.evaluate(s0) == ref_eval(symbols, len(symbols))
    for k in (0, 1, 15, 16, 17, 137, 511, 512):
        assert tape.evaluate_prefix(k, s0) == ref_eval(symbols, k)

    # 30 chained live edits -> O(log P) merges and 0-LSB exact match with sequential replay
    for _ in range(30):
        idx = rng.randint(0, len(symbols) - 1)
        new_val = rng.randint(0, 31)
        symbols[idx] = new_val
        merges = tape.edit_symbol(idx, new_val)
        assert merges == 5  # log2(512 / 16) = log2(32) = 5
        assert tape.evaluate(s0) == ref_eval(symbols, len(symbols))
        probe = rng.randint(0, len(symbols))
        assert tape.evaluate_prefix(probe, s0) == ref_eval(symbols, probe)


def test_fsm_and_tropical_monoids_and_aliasing_refusal() -> None:
    # 1. FSM transfer monoid (parity + 3-state automaton)
    t0 = MonoidTransfer.fsm((1, 2, 0))
    t1 = MonoidTransfer.fsm((2, 0, 1))
    tape_fsm = IncrementalMonoidTape([0, 1, 0, 0, 1, 1, 0], lambda s: t0 if s == 0 else t1, chunk_size=2)
    st = (0,)
    for s in [0, 1, 0, 0, 1, 1, 0]:
        st = (t0 if s == 0 else t1).apply(st)
    assert tape_fsm.evaluate((0,)) == st

    # 2. Tropical max-plus DP monoid (exact integer longest-path)
    def trop_step(w: int) -> MonoidTransfer:
        return MonoidTransfer.tropical(((0, w), (TROP_NEG_INF, w)))

    vals = [3, -2, 7, 1, -4, 9, 2]
    tape_trop = IncrementalMonoidTape(vals, trop_step, chunk_size=3)
    st_t = (0, 0)
    for w in vals:
        st_t = trop_step(w).apply(st_t)
    assert tape_trop.evaluate((0, 0)) == st_t

    # 3. Fail-closed aliasing guard MUST reject LOAD+STORE blocks
    with pytest.raises(MonoidAdmissionError, match="REFUSED_MEMORY_ALIASING"):
        admit_aliasing_free_block(["LOAD", "ADD", "STORE"])
    with pytest.raises(MonoidAdmissionError, match="REFUSED_MEMORY_ALIASING"):
        IncrementalMonoidTape([0, 1], lambda s: t0, block_opcodes=["READ_PAGE", "WRITE_PAGE"])

    # 4. Atomic rollback: rejected edit_symbol MUST NOT corrupt self.symbols or poison chunk
    def strict_sym(sym: int) -> MonoidTransfer:
        if sym == 0:
            return t0
        if sym == 1:
            return t1
        raise MonoidAdmissionError(f"Out-of-alphabet symbol: {sym}")

    tape_atomic = IncrementalMonoidTape([0, 1, 0, 1], strict_sym, chunk_size=2)
    before = tape_atomic.evaluate((0,))
    with pytest.raises(MonoidAdmissionError, match="Out-of-alphabet"):
        tape_atomic.edit_symbol(3, 999)
    assert tape_atomic.symbols == [0, 1, 0, 1]
    assert tape_atomic.evaluate((0,)) == before
    # Subsequent valid edit in the same chunk must succeed cleanly!
    tape_atomic.edit_symbol(2, 1)
    assert tape_atomic.symbols == [0, 1, 1, 1]
    assert tape_atomic.evaluate((0,)) == t1.apply(t1.apply(t1.apply(t0.apply((0,)))))
