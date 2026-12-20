# Structural evidence integration: recurrence, provenance and global constraints

Date: 2026-12-20

## Existing foundation

E-CPU already has a strong finite-window recurrence boundary in
`mailcpu/recurrence_observer.py`. Its documentation is explicit: Berlekamp-
Massey infers a minimal recurrence fitting the observed sequence, and
`WINDOW_VERIFIED` describes only supplied samples. It is not a future-state
guarantee.

The shared exact rank / filtration / constraint primitives are being developed
in [In-Formation-Space](https://github.com/Kier73/In-Formation-Space/tree/bsd-structural-transfer-20261220/experiments/bsd-structural-transfer).

## Integration model

A prediction or observation should carry distinct evidence dimensions:

- **recurrence evidence:** finite sample window, coefficients, verified
  equations, margin, verdict;
- **structural independence:** exact rank contribution of its feature/lane;
- **global compatibility:** whether its constraints remain consistent with
  all previously admitted constraints;
- **provenance:** source identity, revision, locator, observation digest;
- **execution status:** planned, committed, delivered, replayed or revalidated.

These dimensions must not collapse into one confidence scalar.

## Proposed evidence flow

1. Receive source-bound observations and pin their revision.
2. Derive candidate recurrence windows from finite sequences.
3. Verify every observed recurrence equation and retain unresolved verdicts.
4. Map declared feature vectors into the shared exact-rank contract where
   exact rational coordinates are justified.
5. Test global consistency before admitting a combined interpretation.
6. Commit the operation result and evidence dependencies to the execution
   ledger.
7. On recovery, replay a committed result when its dependencies remain valid;
   otherwise revalidate or reread the source according to the existing
   recovery contract.

## Critical distinction

A lane can be linearly independent over a finite observed window while its
future is unpredictable. A recurrence can fit all observed samples while
failing on the next sample. A globally consistent constraint system can still
be an inaccurate model of its source.

E-CPU should preserve these separate claims and their source lineage.
