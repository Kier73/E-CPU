"""Exact finite joins of partial symbolic observations.

This module measures when multiple observers jointly distinguish states that
no individual observer distinguishes. It is a finite partition calculation:
it makes no claim that the observations are free, complete in an external
world, or physically available without cost.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import TypeAlias

ObservationSymbol: TypeAlias = str | int | bool | None
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_MAX_STATES = 4096
_MAX_OBSERVERS = 64


class ObservationRefused(ValueError):
    """An observation family violates its declared finite Ground."""


def _canonical(value: object) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ObservationRefused("observation is not canonically representable") from exc


@dataclass(frozen=True)
class FiniteObservation:
    """One observer's symbolic label for each state; None means unobserved."""
    observer_id: str
    labels: tuple[ObservationSymbol, ...]

    def __post_init__(self) -> None:
        if type(self.observer_id) is not str or _ID.fullmatch(self.observer_id) is None:
            raise ObservationRefused("observer_id must be a bounded identifier")
        if type(self.labels) is not tuple or not 2 <= len(self.labels) <= _MAX_STATES:
            raise ObservationRefused("labels must cover a Ground of size 2..4096")
        for label in self.labels:
            if label is not None and type(label) not in (str, int, bool):
                raise ObservationRefused("labels must be strings, integers, booleans, or None")
            _canonical(label)

    @property
    def ground_size(self) -> int:
        return len(self.labels)

    @property
    def class_count(self) -> int:
        return len({_canonical(label) for label in self.labels})

    @property
    def class_sizes(self) -> tuple[int, ...]:
        counts: dict[bytes, int] = {}
        for label in self.labels:
            key = _canonical(label)
            counts[key] = counts.get(key, 0) + 1
        return tuple(sorted(counts.values(), reverse=True))

    @property
    def injective(self) -> bool:
        return self.class_count == self.ground_size

    def distinguishes(self, left: int, right: int) -> bool:
        if any(type(x) is not int or not 0 <= x < self.ground_size
               for x in (left, right)):
            raise ObservationRefused("state index outside Ground")
        return _canonical(self.labels[left]) != _canonical(self.labels[right])


@dataclass(frozen=True)
class JointObservation:
    """The common refinement (partition join) induced by multiple observers."""
    observer_ids: tuple[str, ...]
    joint_labels: tuple[tuple[ObservationSymbol, ...], ...]
    partition_digest: str

    def __post_init__(self) -> None:
        if type(self.observer_ids) is not tuple or len(self.observer_ids) < 2:
            raise ObservationRefused("joint observation requires at least two observers")
        if len(set(self.observer_ids)) != len(self.observer_ids):
            raise ObservationRefused("observer identifiers must be unique")
        if type(self.joint_labels) is not tuple or not 2 <= len(self.joint_labels) <= _MAX_STATES:
            raise ObservationRefused("joint labels must cover a bounded Ground")
        width = len(self.observer_ids)
        if any(type(row) is not tuple or len(row) != width for row in self.joint_labels):
            raise ObservationRefused("joint label width does not match observer count")
        expected = _digest_partition(self.joint_labels)
        if self.partition_digest != expected:
            raise ObservationRefused("joint partition digest mismatch")

    @property
    def ground_size(self) -> int:
        return len(self.joint_labels)

    @property
    def class_count(self) -> int:
        return len({ _canonical(row) for row in self.joint_labels })

    @property
    def class_sizes(self) -> tuple[int, ...]:
        counts: dict[bytes, int] = {}
        for row in self.joint_labels:
            key = _canonical(row)
            counts[key] = counts.get(key, 0) + 1
        return tuple(sorted(counts.values(), reverse=True))

    @property
    def injective(self) -> bool:
        return self.class_count == self.ground_size

    def distinguishes(self, left: int, right: int) -> bool:
        if any(type(x) is not int or not 0 <= x < self.ground_size
               for x in (left, right)):
            raise ObservationRefused("state index outside Ground")
        return _canonical(self.joint_labels[left]) != _canonical(self.joint_labels[right])


def _digest_partition(labels: tuple[tuple[ObservationSymbol, ...], ...]) -> str:
    return sha256(_canonical({"schema": "mailcpu.joint-observation.v1",
                              "labels": [list(row) for row in labels]})).hexdigest()


def join_observations(*observers: FiniteObservation) -> JointObservation:
    """Join observer partitions by retaining their ordered joint labels.

    The join is the common refinement: two states remain equivalent exactly
    when every observer assigns them the same symbol. A None symbol is an
    explicit shared 'not observed' value, not a wildcard.
    """
    if not 2 <= len(observers) <= _MAX_OBSERVERS:
        raise ObservationRefused("join requires 2..64 observers")
    if any(not isinstance(observer, FiniteObservation) for observer in observers):
        raise ObservationRefused("all observers must be FiniteObservation values")
    ids = tuple(observer.observer_id for observer in observers)
    if len(set(ids)) != len(ids):
        raise ObservationRefused("observer identifiers must be unique")
    sizes = {observer.ground_size for observer in observers}
    if len(sizes) != 1:
        raise ObservationRefused("observers do not share the same Ground")
    labels = tuple(
        tuple(observer.labels[state] for observer in observers)
        for state in range(observers[0].ground_size)
    )
    return JointObservation(ids, labels, _digest_partition(labels))


def observation_synergy(*observers: FiniteObservation) -> bool:
    """True iff the joint observation is injective but every observer alone is not."""
    joint = join_observations(*observers)
    return joint.injective and all(not observer.injective for observer in observers)


def distinguishability_gain(*observers: FiniteObservation) -> int:
    """Joint partition class count minus the strongest individual class count.

    This is an exact finite combinatorial gain, not an entropy or physical-cost
    measure. It is zero or positive because partition joins only refine.
    """
    joint = join_observations(*observers)
    baseline = max(observer.class_count for observer in observers)
    return joint.class_count - baseline
