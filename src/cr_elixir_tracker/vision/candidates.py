"""Bounded, deterministic local novelty/presence tracking for a fixed arena ROI.

This CV baseline has no card knowledge. A persistent effect can resemble a birth;
appearance changes, occlusion and motion beyond the configured radius can defeat
patch association. Its scores are evidence heuristics, not calibrated probabilities.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from types import MappingProxyType
from typing import Mapping

import cv2
import numpy as np

from .preprocess import ChangeEvidence
from .profiles import Rect


@dataclass(frozen=True, slots=True)
class CandidateConfig:
    """Explicit synthetic baseline defaults; calibrate against independent clips.

    All durations use capture nanoseconds. Intervals exceeding max_sampling_gap
    add no observed evidence; cancel_gap terminates an accumulating candidate.
    Early finalize needs minimum_window AND stable_duration observed evidence;
    otherwise recommended_window and minimum observed evidence are required.
    maximum_window is an inclusive deadline, never permission to finalize weak evidence.
    max_association_steps caps option visits per update; exhaustion diagnoses
    uncertainty for potentially competing tracks instead of reporting absence.
    """

    onset_confirmation_ns: int = 40_000_000
    minimum_window_ns: int = 80_000_000
    recommended_window_ns: int = 120_000_000
    maximum_window_ns: int = 240_000_000
    stable_duration_ns: int = 80_000_000
    cancel_timeout_ns: int = 80_000_000
    rearm_dwell_ns: int = 80_000_000
    max_sampling_gap_ns: int = 100_000_000
    cancel_gap_ns: int = 200_000_000
    association_radius_px: int = 16
    appearance_rmse: float = 12.0
    stable_rmse: float = 4.0
    min_local_contrast: float = 20.0
    min_component_pixels: int = 9
    max_component_pixels: int = 4096
    max_component_fraction: float = 0.25
    max_aspect_ratio: float = 6.0
    rearm_changed_ratio: float = 0.1
    max_tracks: int = 16
    max_association_steps: int = 10_000

    def __post_init__(self) -> None:
        for name in (
            "onset_confirmation_ns", "minimum_window_ns", "recommended_window_ns",
            "maximum_window_ns", "stable_duration_ns", "cancel_timeout_ns",
            "rearm_dwell_ns", "max_sampling_gap_ns", "cancel_gap_ns",
            "association_radius_px", "min_component_pixels", "max_component_pixels", "max_tracks",
            "max_association_steps",
        ):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in ("appearance_rmse", "stable_rmse", "min_local_contrast",
                     "max_component_fraction", "max_aspect_ratio", "rearm_changed_ratio"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number")
        if not (self.onset_confirmation_ns <= self.minimum_window_ns
                <= self.recommended_window_ns <= self.maximum_window_ns):
            raise ValueError("onset/minimum/recommended/maximum windows must be ordered")
        if self.max_sampling_gap_ns >= self.cancel_gap_ns:
            raise ValueError("cancel_gap_ns must exceed max_sampling_gap_ns")
        if self.min_component_pixels > self.max_component_pixels:
            raise ValueError("component pixel bounds must be ordered")
        if not 0 < self.max_component_fraction <= 1 or not 0 <= self.rearm_changed_ratio <= 1:
            raise ValueError("pixel ratios must lie within zero and one")
        if self.max_aspect_ratio < 1 or self.stable_rmse > self.appearance_rmse:
            raise ValueError("aspect ratio or appearance thresholds are inconsistent")


@dataclass(frozen=True, slots=True, eq=False)
class CandidateOutcome:
    """One immutable lifecycle notification in ROI-local coordinates.

    evidence_duration_ns is the onset-to-last-evidence span for the shared DTO;
    observed_evidence_ns excludes gaps and absent intervals and drives decisions.
    patch retains the initial qualifying appearance for later recognition.
    """

    kind: str
    candidate_id: str
    candidate_onset_monotonic_ns: int
    captured_at_monotonic_ns: int
    last_evidence_captured_at_monotonic_ns: int
    evidence_duration_ns: int
    observed_evidence_ns: int
    bounds: Rect
    patch: np.ndarray
    event_confidence: float
    diagnostics: Mapping[str, object]


@dataclass(frozen=True, slots=True, eq=False)
class _Track:
    candidate_id: str
    state: str
    onset: int
    last_present: int
    bounds: Rect
    patch: np.ndarray
    observed: int = 0
    stable: int = 0
    present: bool = True
    quiet: bool = False
    quiet_duration: int = 0
    max_gap: int = 0
    ambiguity: bool = False
    association_limited: bool = False


def _crop(image: np.ndarray, bounds: Rect) -> np.ndarray:
    return image[bounds.y:bounds.y + bounds.height, bounds.x:bounds.x + bounds.width]


def _overlap(a: Rect, b: Rect) -> bool:
    return (a.x < b.x + b.width and b.x < a.x + a.width
            and a.y < b.y + b.height and b.y < a.y + a.height)


def _rmse(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(np.mean((a.astype(np.float32) - b.astype(np.float32)) ** 2)))


class CandidateTracker:
    """One owner replaces a tuple of immutable tracks on each ordered capture.

    ARMED means no local slot awaits finalize/cancel/rearm. New independent
    regions may start even while other slots accumulate or remain suppressed.
    Rearmed but still visible identities stay tracked until they disappear;
    exceeding capacity reports suppression rather than evicting live identities.
    A changed component replacing a just-lost rearmed identity is cancelled with
    ambiguity and retained in suppression: appearance alone cannot distinguish
    a deployment from animation, but that uncertainty must remain observable.
    """

    def __init__(self, config: CandidateConfig):
        if not isinstance(config, CandidateConfig):
            raise TypeError("config must be CandidateConfig")
        self.config = config
        self._tracks: tuple[_Track, ...] = ()
        self._last_capture: int | None = None
        self._shape: tuple[int, int] | None = None
        self._next_id = 1

    @property
    def is_armed(self) -> bool:
        return all(t.state == "ARMED" for t in self._tracks)

    @property
    def track_count(self) -> int:
        return len(self._tracks)

    def _matches(self, image: np.ndarray, patch: np.ndarray, bounds: Rect) -> tuple[np.ndarray, int, int]:
        radius = self.config.association_radius_px
        x, y = max(0, bounds.x - radius), max(0, bounds.y - radius)
        right = min(image.shape[1], bounds.x + bounds.width + radius)
        bottom = min(image.shape[0], bounds.y + bounds.height + radius)
        scores = cv2.matchTemplate(image[y:bottom, x:right], patch, cv2.TM_SQDIFF)
        # SQDIFF has floating-point roundoff even for exact uint8 matches.
        return np.sqrt(np.maximum(scores, 0) / patch.size), x, y

    def _locations(self, image: np.ndarray, track: _Track) -> tuple[tuple[Rect, float], ...]:
        scores, x, y = self._matches(image, track.patch, track.bounds)
        rows, cols = np.where(scores <= self.config.appearance_rmse)
        distances = (cols + x - track.bounds.x) ** 2 + (rows + y - track.bounds.y) ** 2
        order = np.lexsort((cols, rows, scores[rows, cols], distances))
        return tuple(
            (Rect(x + int(cols[k]), y + int(rows[k]), track.bounds.width, track.bounds.height),
             float(scores[rows[k], cols[k]])) for k in order
        )

    def _associate(self, image: np.ndarray) -> tuple[list[tuple[Rect, float] | None], set[int], set[int]]:
        options = [self._locations(image, track) for track in self._tracks]
        assigned: list[tuple[Rect, float] | None] = [None] * len(options)
        ambiguous: set[int] = set()
        limited: set[int] = set()
        steps = 0
        exhausted = False

        def distance(i: int, bounds: Rect) -> int:
            old = self._tracks[i].bounds
            return (bounds.x - old.x) ** 2 + (bounds.y - old.y) ** 2

        def place(i: int, visited: set[int], reserved: tuple[Rect, ...]) -> bool:
            nonlocal steps, exhausted
            if i in visited:
                return False
            # Failed alternatives have different reserved geometry. Their path
            # must not prune an owner from a later, feasible alternative.
            path = visited | {i}
            for option in options[i]:
                if steps >= self.config.max_association_steps:
                    exhausted = True
                    return False
                steps += 1
                bounds = option[0]
                if any(_overlap(bounds, rect) for rect in reserved):
                    continue
                conflicts = [j for j, other in enumerate(assigned)
                             if j != i and other is not None and _overlap(bounds, other[0])]
                if not conflicts:
                    assigned[i] = option
                    return True
                if len(conflicts) == 1 and place(conflicts[0], path, reserved + (bounds,)):
                    assigned[i] = option
                    return True
                if exhausted:
                    return False
            return False

        # Closest tracks own scarce observations first. An augmenting path can
        # move an owner to another admissible location so no valid alternative
        # is discarded merely because an earlier track claimed its first choice.
        order = sorted((i for i in range(len(options)) if options[i]),
                       key=lambda i: (distance(i, options[i][0][0]), options[i][0][1], i))
        for position, i in enumerate(order):
            place(i, set(), ())
            if exhausted:
                limited.update(order[position:])
                # Conservative option envelopes propagate uncertainty to all
                # potentially competing owners; disjoint settled tracks stay valid.
                envelopes = {}
                for j in order:
                    left = min(option[0].x for option in options[j])
                    top = min(option[0].y for option in options[j])
                    right = max(option[0].x + option[0].width for option in options[j])
                    bottom = max(option[0].y + option[0].height for option in options[j])
                    envelopes[j] = Rect(left, top, right - left, bottom - top)
                pending = list(limited)
                while pending:
                    current = pending.pop()
                    for j in order:
                        if j not in limited and _overlap(envelopes[current], envelopes[j]):
                            limited.add(j)
                            pending.append(j)
                ambiguous.update(limited)
                break
        for i in order:
            if assigned[i] is not None:
                continue
            for bounds, _ in options[i]:
                conflicts = [j for j, other in enumerate(assigned)
                             if other is not None and _overlap(bounds, other[0])]
                for j in conflicts:
                    if len(conflicts) > 1 or distance(i, bounds) == distance(j, assigned[j][0]):
                        ambiguous.update((i, j))
        return assigned, ambiguous, limited

    def _was_present(self, evidence: ChangeEvidence, patch: np.ndarray, bounds: Rect) -> bool:
        scores, x, y = self._matches(evidence.previous_gray, patch, bounds)
        rows, cols = np.where(scores <= self.config.appearance_rmse)
        for row, col in zip(rows.tolist(), cols.tolist()):
            old = Rect(x + col, y + row, bounds.width, bounds.height)
            # A separate still-present lookalike is not the same physical entity.
            if (_overlap(old, bounds)
                    or _rmse(_crop(evidence.current_gray, old), patch) > self.config.appearance_rmse):
                return True
        return False

    def _qualifies(self, evidence: ChangeEvidence, bounds: Rect, pixels: int) -> bool:
        c = self.config
        if not c.min_component_pixels <= pixels <= c.max_component_pixels:
            return False
        if pixels / evidence.eligible_pixel_count > c.max_component_fraction:
            return False
        if max(bounds.width / bounds.height, bounds.height / bounds.width) > c.max_aspect_ratio:
            return False
        image = evidence.current_gray
        x, y = max(0, bounds.x - 1), max(0, bounds.y - 1)
        right, bottom = min(image.shape[1], bounds.x + bounds.width + 1), min(image.shape[0], bounds.y + bounds.height + 1)
        ring = image[y:bottom, x:right]
        outside = np.ones(ring.shape, dtype=bool)
        outside[bounds.y - y:bounds.y - y + bounds.height, bounds.x - x:bounds.x - x + bounds.width] = False
        if not outside.any():
            return False
        contrast = abs(float(np.mean(_crop(image, bounds))) - float(np.median(ring[outside])))
        return contrast >= c.min_local_contrast

    def _outcome(self, track: _Track, kind: str, now: int, reason: str) -> CandidateOutcome:
        c = self.config
        score = min(1.0, track.observed / c.minimum_window_ns)
        if track.max_gap:
            score *= c.max_sampling_gap_ns / track.max_gap
        if track.ambiguity:
            score = 0.0
        return CandidateOutcome(
            kind, track.candidate_id, track.onset, now, track.last_present,
            track.last_present - track.onset, track.observed, track.bounds, track.patch,
            score, MappingProxyType({"reason": reason, "ambiguity": track.ambiguity,
                                     "max_sampling_gap_ns": track.max_gap,
                                     "onset_confirmed": track.observed >= c.onset_confirmation_ns,
                                     "association_budget_exhausted": track.association_limited,
                                     "proposal_basis": "single_connected_component",
                                     "multiplicity": "unresolved"}),
        )

    def update(self, captured_at_ns: int, evidence: ChangeEvidence) -> tuple[CandidateOutcome, ...]:
        if type(captured_at_ns) is not int or captured_at_ns < 0:
            raise ValueError("captured_at_ns must be a non-negative integer")
        if self._last_capture is not None and captured_at_ns <= self._last_capture:
            raise ValueError("captured_at_ns must strictly increase")
        if not isinstance(evidence, ChangeEvidence):
            raise TypeError("evidence must be ChangeEvidence")
        if self._shape is not None and evidence.current_gray.shape != self._shape:
            raise ValueError("evidence shape changed; create a tracker for the new ROI")
        now, c = captured_at_ns, self.config
        interval = 0 if self._last_capture is None else now - self._last_capture
        gap = interval > c.max_sampling_gap_ns
        duration = 0 if gap else interval
        locations, ambiguous, limited = self._associate(evidence.current_gray)
        outputs: list[CandidateOutcome] = []
        tracks: list[_Track] = []
        occupied: list[Rect] = []
        released: list[Rect] = []
        for i, old in enumerate(self._tracks):
            location = locations[i]
            present = location is not None
            bounds = old.bounds if location is None else location[0]
            local_change = float(np.mean(_crop(evidence.changed_mask, bounds)))
            quiet = not present or local_change <= c.rearm_changed_ratio
            observed = old.observed + (duration if present and old.present and i not in ambiguous else 0)
            stable = (old.stable + duration if present and old.present and not gap
                      and location[1] <= c.stable_rmse else 0)
            track = replace(old, bounds=bounds, present=present,
                            last_present=now if present else old.last_present,
                            observed=observed, stable=stable, quiet=quiet,
                            quiet_duration=old.quiet_duration + duration if quiet and old.quiet and not gap else 0,
                            max_gap=max(old.max_gap, interval if gap else 0),
                            ambiguity=old.ambiguity or i in ambiguous,
                            association_limited=old.association_limited or i in limited)
            if old.state == "ACCUMULATING":
                can_finalize = (present and observed >= c.minimum_window_ns
                                and now - old.onset <= c.maximum_window_ns
                                and (stable >= c.stable_duration_ns
                                     or now - old.onset >= c.recommended_window_ns))
                reason = None
                if i in limited:
                    reason = "association_budget"
                elif i in ambiguous:
                    reason = "ambiguous_association"
                elif interval >= c.cancel_gap_ns:
                    reason = "sampling_gap"
                elif not present and now - old.last_present >= c.cancel_timeout_ns:
                    reason = "evidence_lost"
                elif now - old.onset >= c.maximum_window_ns and not can_finalize:
                    reason = "maximum_window"
                if reason:
                    outputs.append(self._outcome(track, "CANCELLED", now, reason))
                    track = replace(track, state="SUPPRESSED")
                    outputs.append(self._outcome(track, "SUPPRESSED", now, reason))
                elif can_finalize:
                    outputs.append(self._outcome(track, "FINALIZED", now, "presence_confirmed"))
                    track = replace(track, state="SUPPRESSED", quiet_duration=0)
                    outputs.append(self._outcome(track, "SUPPRESSED", now, "finalized"))
                else:
                    outputs.append(self._outcome(track, "ACCUMULATING", now, "presence" if present else "missing"))
            elif old.state == "SUPPRESSED" and track.quiet_duration >= c.rearm_dwell_ns:
                track = replace(track, state="ARMED")
                outputs.append(self._outcome(track, "REARMED", now, "low_change_dwell"))
            if track.state != "ARMED" or present:
                tracks.append(track)
                occupied.append(bounds)
            elif old.present:
                released.append(old.bounds)

        for component in sorted(evidence.components, key=lambda v: (v.y, v.x, v.width, v.height)):
            bounds = Rect(component.x, component.y, component.width, component.height)
            if any(_overlap(bounds, existing) for existing in occupied):
                continue
            if not self._qualifies(evidence, bounds, component.pixel_count):
                continue
            patch = _crop(evidence.current_gray, bounds)
            if self._was_present(evidence, patch, bounds):
                continue
            owned = np.frombuffer(patch.tobytes(), dtype=np.uint8).reshape(patch.shape)
            track = _Track(f"candidate-{self._next_id}", "ACCUMULATING", now, now, bounds, owned)
            self._next_id += 1
            if any(_overlap(bounds, previous) for previous in released):
                # Preserve the replacement appearance so static follow-up or
                # its motion cannot silently re-enter as a confident birth.
                track = replace(track, state="SUPPRESSED", ambiguity=True,
                                max_gap=interval if gap else 0)
                outputs.append(self._outcome(track, "CANCELLED", now, "released_region_change"))
                outputs.append(self._outcome(track, "SUPPRESSED", now, "released_region_change"))
                if len(tracks) < c.max_tracks:
                    tracks.append(track)
                    occupied.append(bounds)
                continue
            if len(tracks) >= c.max_tracks:
                outputs.append(self._outcome(track, "SUPPRESSED", now, "capacity"))
                continue
            if gap:
                track = replace(track, state="SUPPRESSED", max_gap=interval)
                outputs.append(self._outcome(track, "SUPPRESSED", now, "sampling_gap_birth"))
            else:
                outputs.append(self._outcome(track, "ACCUMULATING", now, "local_novelty"))
            tracks.append(track)
            occupied.append(bounds)
        self._tracks = tuple(tracks)
        self._last_capture = now
        self._shape = evidence.current_gray.shape
        return tuple(outputs)
