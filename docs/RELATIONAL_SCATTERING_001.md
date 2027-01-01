# REL-SCATTER-001 — Exact finite relational-path composition

**Status:** executable research experiment; finite mathematical model only.

## Question

Can a sequence of individually bounded information relations jointly realize a
useful transformation, and can an observer identify that composite operation
without confusing path evidence with the mathematical Ground?

## Definition

Fix a finite Ground \(X=\{0,\ldots,n-1\}\), with \(2\leq n\leq256\).
A path stage is a total map \(f_i:X\to X\), represented by its complete table.
For an ordered path \(P=(f_1,\ldots,f_k)\), define

\[
F_P=f_k\circ\cdots\circ f_1.
\]

The certificate records the complete table of \(F_P\), the ordered stage
identities, per-stage evidence digests, a semantic Ground digest, and a
separate path-evidence digest. Two paths can therefore realize the same
mathematical Ground while retaining distinct provenance.

## Implemented

- mailcpu/relational_scattering.py: bounded total finite path relations;
- ordered composition with full-domain evaluation;
- a semantic digest independent of path identity;
- separate path evidence identity;
- exact reversibility detection and inverse navigation for bijections;
- explicit refusal for invalid domains, mismatched Grounds and non-bijective
  inverse requests.

Tests: tests/test_relational_scattering.py.

## First discriminating experiments

1. Compose distinct reversible stages and compare against direct evaluation.
2. Reverse stage order and test whether the resulting operation changes.
3. Compare a two-stage path with a one-stage path realizing the same map.
4. Verify exact inverse navigation only when the composite is bijective.
5. Introduce a non-bijective stage and preserve the loss of invertibility.
6. Compare operation count: direct traversal costs \(k\) stage evaluations per
   query; a materialized composite table costs \(kn\) stage evaluations once,
   then one table lookup per query. Include table construction and storage in
   the accounting; this is amortization, not free computation.

## What this does not establish

The tables are explicit software-defined relations. They do not show that a
passive network link computes, that a physical signal realizes the table, or
that an operation can be recovered from fewer observations than its
information content requires. Full enumeration is deliberately used as a
strong finite baseline. A later measured-path experiment must bind calibration,
uncertainty, observer authority and exact source provenance to each stage.

## Next extensions

- Replace total maps with typed partial relations and explicit unknown outcomes.
- Add product Grounds and relational joins, then identify when composition
  creates a useful operation unavailable at any single stage.
- Add observer projections and spectral features with approximation/error
  contracts; keep numerical spectral evidence separate from exact symbolic
  certificates.
- Translate a certified finite relation into VGI's typed transition Ground.
- Formalize composition, identity, associativity, bijectivity and certificate
  soundness in VL-MATH / Lean.


## Exact spectral-to-symbolic translation

The experiment now also treats a deterministic finite Ground as a functional
directed graph. Let \(A\) be its adjacency matrix, with \(A_{ij}=1\) exactly
when state \(i\) transitions to state \(j\). Because each state has one
successor,

\[
\operatorname{tr}(A^k)=|\{x:f^k(x)=x\}|.
\]

These traces are exact integer spectral power sums. Möbius inversion recovers
the number \(c_d\) of directed cycles of each length \(d\):

\[
c_n=\frac{1}{n}\sum_{d\mid n}\mu(n/d)\operatorname{tr}(A^d).
\]

The implementation exposes this as functional_spectral_moments and
decode_cycle_profile. It can recover the cycle-length inventory without
reconstructing the full transition table. It cannot recover transient-tree
structure or the full state labeling; many non-isomorphic functional graphs
share the same cycle profile.

This is a deliberately modest but exact spectral-to-symbolic bridge: integer
traces become symbolic cycle counts under a proved combinatorial identity.
It is not a floating-point eigensolver, a physical signal measurement, or a
claim that arbitrary spectra uniquely encode arbitrary programs.

Tests include identity maps, a four-cycle, a transient feeding a fixed point
and a two-cycle, relabeling invariance, and malformed-moment refusal.
