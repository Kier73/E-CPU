# REL-OBS-001: relational observation joins

## Question

Can multiple incomplete observers jointly distinguish states that no one
observer can distinguish alone?

## Finite model

A finite observer is a map

\[
o_i : X \to \Sigma_i
\]

from a shared finite Ground \(X\) to a symbolic alphabet. The value None
is an explicit shared unobserved symbol; it is not a wildcard.

For a family of observers, define the joint map

\[
J(x)=(o_1(x),\ldots,o_m(x)).
\]

The induced partition is the common refinement of the individual observer
partitions. Two states are equivalent under \(J\) exactly when every
observer assigns them the same symbol.

A joint family is distinguishing iff \(J\) is injective. In pair language,
every distinct pair of states must be separated by at least one observer.

## Exact four-state witness

| State | Observer A | Observer B | Joint |
|---:|---|---|---|
| 0 | 0 | 0 | (0,0) |
| 1 | 0 | 1 | (0,1) |
| 2 | 1 | 0 | (1,0) |
| 3 | 1 | 1 | (1,1) |

Each observer has two equivalence classes. Their join has four singleton
classes. Neither observation identifies the state by itself; their
combination does.

## Minimal observer-family search

minimal_distinguishing_family maps each observer to a bit mask over all
unordered state pairs. A bit is set when that observer distinguishes the
corresponding pair. Finding a smallest family is therefore an exact set-cover
problem over the pair universe.

The implementation enumerates subsets in increasing cardinality and returns
the first complete cover. It records the number of combinations examined,
sets explicit Ground/observer limits, and raises on budget exhaustion rather
than reporting a false negative. The search is exponential in the worst case;
its cost is visible and bounded by the caller's combination budget.

## API

- FiniteObservation: one observer's labels on every Ground state.
- join_observations: common refinement of two or more observer partitions.
- JointObservation.injective: whether the joint map identifies every state.
- observation_synergy: true only when the joint map is injective and every
  individual observer is non-injective.
- distinguishability_gain: joint class count minus the strongest individual
  class count; an exact combinatorial statistic, not entropy.
- minimal_distinguishing_family: minimum-cardinality separating subset,
  with an explicit search receipt.

## Interpretation boundaries

This establishes relational information gain in a finite symbolic model.
It does not show that observations are physically free, that observer labels
are authenticated, or that the Ground faithfully captures an unbounded
external process. Observation, communication, decoding, storage and search
costs remain separate quantities to measure.

The result is a candidate computational primitive: select a small family of
communication paths whose combined observations resolve the distinctions
required by a downstream interpreter.


## Cross-repository interchange

FiniteObservation exports a strict JSON manifest under schema
mailcpu.finite-observation.v1. The manifest carries observer_id, the complete
ordered label vector, and a SHA-256 digest over the canonical schema/identity/
labels tuple. from_manifest rejects missing or extra fields, unsupported
schemas, malformed labels, and digest mismatches.

VGI implements the same schema and canonicalization. Both repositories pin
the same known-answer digest in tests, making this a concrete serialization
contract rather than a prose-only agreement.
