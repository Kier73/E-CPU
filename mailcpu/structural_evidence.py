"""Compose finite-window recurrence evidence with exact structural constraints.

This adapter preserves the epistemic boundary of recurrence_observer:
WINDOW_VERIFIED is a verdict about the supplied prefix, never a future-state
guarantee. Structural consistency is an independent obligation.
"""
from __future__ import annotations

from typing import Sequence

from structural_evidence import analyze_constraints


def qualify_recurrence_with_constraints(
    recurrence_window, coefficients: Sequence[Sequence[int]], rhs: Sequence[int],
) -> dict:
    required = ("verdict", "verified_equations", "order", "reason")
    if any(not hasattr(recurrence_window, name) for name in required):
        raise ValueError("recurrence_window does not satisfy the RecurrenceWindow contract")
    constraint = analyze_constraints(coefficients, rhs)
    if not constraint.consistent:
        status = "BLOCKED_INCONSISTENT"
    elif recurrence_window.verdict == "WINDOW_VERIFIED":
        status = "WINDOW_VERIFIED_ONLY"
    else:
        status = "UNRESOLVED"
    return {
        "admission_status": status,
        "recurrence_verdict": recurrence_window.verdict,
        "recurrence_order": recurrence_window.order,
        "verified_equations": recurrence_window.verified_equations,
        "recurrence_reason": recurrence_window.reason,
        "constraint_consistent": constraint.consistent,
        "constraint_rank": constraint.coefficient_rank,
        "constraint_augmented_rank": constraint.augmented_rank,
        "constraint_equation_count": constraint.equation_count,
        "scope": (
            "finite-window recurrence and supplied rational constraints only; "
            "no future-state or source-truth guarantee"
        ),
    }
