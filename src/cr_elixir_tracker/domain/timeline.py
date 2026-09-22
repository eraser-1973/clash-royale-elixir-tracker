"""Deterministic, immutable views over a causally ordered timeline audit prefix."""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import TypeAlias

from cr_elixir_tracker.domain.clock import ClockModelState
from cr_elixir_tracker.domain.ids import (
    ActionId, DecisionId, DetectionId, EventId, SessionId,
)
from cr_elixir_tracker.domain.time_values import MatchTimeNs
from cr_elixir_tracker.domain.timeline_facts import (
    DetectionDecisionFact,
    EventRestoredFact,
    EventWithdrawalFact,
    ManualEventAddedFact,
    RawDetectionFact,
    UserActionRevertedFact,
    UserCorrectionFact,
    UserReviewActionFact,
)


TimelineFact: TypeAlias = (
    RawDetectionFact | DetectionDecisionFact | UserReviewActionFact
    | UserCorrectionFact | ManualEventAddedFact | EventWithdrawalFact
    | EventRestoredFact | UserActionRevertedFact
)
_FACT_TYPES = (
    RawDetectionFact, DetectionDecisionFact, UserReviewActionFact,
    UserCorrectionFact, ManualEventAddedFact, EventWithdrawalFact,
    EventRestoredFact, UserActionRevertedFact,
)


def _snapshot_tuple(items: Sequence, item_type: type) -> tuple:
    result = tuple(items)
    if any(not isinstance(item, item_type) for item in result):
        raise TypeError(f"items must be {item_type.__name__} values")
    return result


@dataclass(frozen=True, slots=True)
class TimelineRecordRef:
    """An audit record's identity within the projection's session/generation."""

    record_type: str
    runtime_sequence: int
    record_id: DetectionId | DecisionId | ActionId


@dataclass(frozen=True, slots=True)
class EffectivePlayEvent:
    """Resolved play semantics, separate from all contributing audit facts.

    Manual plays have no detection/decision/confidence evidence. The action IDs
    identify current field provenance; contributing_records retains complete
    causal lineage as review, correction, withdrawal, and restore are added.
    """

    event_id: EventId
    card_id: str
    effective_match_time_ns: MatchTimeNs
    source: str
    detection_id: DetectionId | None
    decision_id: DecisionId | None
    event_confidence: Fraction | None
    card_confidence: Fraction | None
    combined_confidence: Fraction | None
    acceptance_source: str
    activation_runtime_sequence: int
    contributing_records: tuple[TimelineRecordRef, ...]
    card_source_action_id: ActionId | None = None
    time_source_action_id: ActionId | None = None
    acceptance_source_action_id: ActionId | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "contributing_records", _snapshot_tuple(
            self.contributing_records, TimelineRecordRef,
        ))


@dataclass(frozen=True, slots=True)
class PendingReviewItem:
    """Reviewable candidate; its projected time does not make it effective."""

    event_id: EventId
    detection_id: DetectionId
    decision_id: DecisionId
    card_id: str | None
    effective_match_time_ns: MatchTimeNs
    event_confidence: Fraction
    card_confidence: Fraction
    combined_confidence: Fraction
    runtime_sequence: int
    contributing_records: tuple[TimelineRecordRef, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "contributing_records", _snapshot_tuple(
            self.contributing_records, TimelineRecordRef,
        ))


@dataclass(frozen=True, slots=True)
class TimelineEventStatus:
    """Latest visible event status, including non-effective recorded decisions."""

    event_id: EventId
    detection_id: DetectionId | None
    decision_id: DecisionId | None
    card_id: str | None
    effective_match_time_ns: MatchTimeNs
    status: str
    runtime_sequence: int
    contributing_records: tuple[TimelineRecordRef, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "contributing_records", _snapshot_tuple(
            self.contributing_records, TimelineRecordRef,
        ))


@dataclass(frozen=True, slots=True)
class TimelineDiagnostic:
    code: str
    record: TimelineRecordRef

    @property
    def runtime_sequence(self) -> int:
        return self.record.runtime_sequence


@dataclass(frozen=True, slots=True)
class TimelineView:
    """The single query surface; no mutable fold indexes escape into callers.

    revision/timeline_hash are explicitly uncomputed until semantic versioning
    is implemented. None must not be interpreted as a valid revision or hash.
    """

    effective_events: tuple[EffectivePlayEvent, ...]
    pending_reviews: tuple[PendingReviewItem, ...]
    recent_statuses: tuple[TimelineEventStatus, ...]
    revision: int | None = None
    timeline_hash: str | None = None

    def __post_init__(self) -> None:
        for name, item_type in (
            ("effective_events", EffectivePlayEvent),
            ("pending_reviews", PendingReviewItem),
            ("recent_statuses", TimelineEventStatus),
        ):
            object.__setattr__(self, name, _snapshot_tuple(getattr(self, name), item_type))


@dataclass(frozen=True, slots=True)
class TimelineProjection:
    """The view plus immutable audit context and diagnostics for its builder."""

    view: TimelineView
    diagnostics: tuple[TimelineDiagnostic, ...]
    session_id: SessionId | None
    generation: int | None
    cutoff_runtime_sequence: int

    def __post_init__(self) -> None:
        if not isinstance(self.view, TimelineView):
            raise TypeError("view must be a TimelineView")
        object.__setattr__(self, "diagnostics", _snapshot_tuple(
            self.diagnostics, TimelineDiagnostic,
        ))


_EventAction: TypeAlias = (
    UserReviewActionFact | UserCorrectionFact | ManualEventAddedFact
    | EventWithdrawalFact | EventRestoredFact
)


@dataclass(frozen=True, slots=True)
class _ResolvedEventState:
    card_id: str | None
    effective_match_time_ns: MatchTimeNs
    eligibility: str
    status: str
    status_runtime_sequence: int
    activation_runtime_sequence: int
    acceptance_source: str
    card_source_action_id: ActionId | None
    time_source_action_id: ActionId | None
    acceptance_source_action_id: ActionId | None


@dataclass(slots=True)
class _EventFoldState:
    event_id: EventId
    source: str
    detection_id: DetectionId | None
    decision_id: DecisionId | None
    event_confidence: Fraction | None
    card_confidence: Fraction | None
    combined_confidence: Fraction | None
    base_card_id: str | None
    base_match_time_ns: MatchTimeNs
    base_status: str
    base_activation_runtime_sequence: int
    manual_action_id: ActionId | None
    actions: list[_EventAction]
    contributing_records: list[TimelineRecordRef]
    resolved: _ResolvedEventState | None = None


def _resolve_event(
    state: _EventFoldState,
    reverted_action_ids: set[ActionId],
) -> None:
    """Recompute one event using only its already-seen immutable action history."""
    card_id = state.base_card_id
    match_time = state.base_match_time_ns
    card_source = state.manual_action_id
    time_source = state.manual_action_id
    acceptance_source = state.base_status
    acceptance_source_action_id = state.manual_action_id
    activation_sequence = state.base_activation_runtime_sequence

    if state.source == "MANUAL":
        assert state.manual_action_id is not None
        manual_active = state.manual_action_id not in reverted_action_ids
        eligibility = "EFFECTIVE" if manual_active else "NONE"
        status = "MANUAL" if manual_active else "REVERTED"
    else:
        eligibility = {
            "AUTO_ACCEPTED": "EFFECTIVE",
            "PENDING_REVIEW": "PENDING",
            "RECORD_ONLY": "NONE",
        }[state.base_status]
        status = state.base_status
        acceptance_source_action_id = None

        active_reviews = [
            action for action in state.actions
            if isinstance(action, UserReviewActionFact)
            and action.action_id not in reverted_action_ids
        ]
        if active_reviews:
            latest_review = active_reviews[-1]
            acceptance_source_action_id = latest_review.action_id
            if latest_review.confirmed:
                eligibility = "EFFECTIVE"
                status = "USER_CONFIRMED"
                acceptance_source = "USER_CONFIRMED"
                activation_sequence = latest_review.runtime_sequence
            else:
                eligibility = "NONE"
                status = "USER_REJECTED"
                acceptance_source = "USER_REJECTED"

    first_card_correction_sequence: int | None = None
    for action in state.actions:
        if (
            isinstance(action, UserCorrectionFact)
            and action.action_id not in reverted_action_ids
        ):
            if action.replacement_card_id is not None:
                if first_card_correction_sequence is None:
                    first_card_correction_sequence = action.runtime_sequence
                card_id = action.replacement_card_id
                card_source = action.action_id
            if action.corrected_match_time_ns is not None:
                match_time = action.corrected_match_time_ns
                time_source = action.action_id

    # A confirmed detection without a card cannot form an effective play yet.
    # It remains reviewable so a later correction can supply the missing card.
    if eligibility == "EFFECTIVE" and card_id is None:
        eligibility = "PENDING"
    elif (
        eligibility == "EFFECTIVE"
        and state.base_card_id is None
        and first_card_correction_sequence is not None
    ):
        activation_sequence = max(
            activation_sequence, first_card_correction_sequence,
        )

    withdrawn = False
    restored_at_sequence: int | None = None
    for action in state.actions:
        if action.action_id in reverted_action_ids:
            continue
        if isinstance(action, EventWithdrawalFact):
            withdrawn = True
        elif isinstance(action, EventRestoredFact) and withdrawn:
            withdrawn = False
            restored_at_sequence = action.runtime_sequence

    if withdrawn:
        eligibility = "NONE"
        status = "WITHDRAWN"
    elif restored_at_sequence is not None and eligibility == "EFFECTIVE":
        activation_sequence = max(activation_sequence, restored_at_sequence)

    state.resolved = _ResolvedEventState(
        card_id=card_id,
        effective_match_time_ns=match_time,
        eligibility=eligibility,
        status=status,
        status_runtime_sequence=state.contributing_records[-1].runtime_sequence,
        activation_runtime_sequence=activation_sequence,
        acceptance_source=acceptance_source,
        card_source_action_id=card_source,
        time_source_action_id=time_source,
        acceptance_source_action_id=acceptance_source_action_id,
    )


def _record_ref(record: TimelineFact) -> TimelineRecordRef:
    if isinstance(record, RawDetectionFact):
        record_id = record.detection_id
    elif isinstance(record, DetectionDecisionFact):
        record_id = record.decision_id
    else:
        record_id = record.action_id
    return TimelineRecordRef(type(record).__name__, record.runtime_sequence, record_id)


def _decision_error(
    record: DetectionDecisionFact,
    raw: RawDetectionFact | None,
    decision_ids: set[DecisionId],
    decided_detections: set[DetectionId],
    event_ids: set[EventId],
) -> str | None:
    if record.decision_id in decision_ids:
        return "DUPLICATE_DECISION_ID"
    if record.detection_id in decided_detections:
        return "DUPLICATE_DETECTION_DECISION"
    if record.event_id in event_ids:
        return "DUPLICATE_EVENT_ID"
    if raw is None:
        return "MISSING_PRIOR_DETECTION"
    if record.decided_at_monotonic_ns < raw.emitted_monotonic_ns:
        return "DECISION_BEFORE_DETECTION"
    if any(getattr(record, field) != getattr(raw, field) for field in (
        "event_confidence", "card_confidence", "combined_confidence",
        "structural_valid", "auto_blocking_warnings", "duplicate_of_detection_id",
    )):
        return "DECISION_EVIDENCE_MISMATCH"
    # Recorded routes are authoritative; do not run today's policy during
    # replay. Automatic activation must still obey the recorded safety gates.
    if record.route == "AUTO_ACCEPTED" and (
        raw.predicted_card_id is None
        or not record.structural_valid
        or record.auto_blocking_warnings
        or record.duplicate_of_detection_id is not None
        or min(record.event_confidence, record.card_confidence,
               record.combined_confidence) < record.auto_accept_threshold
    ):
        return "INVALID_AUTO_ACCEPTANCE"
    return None


def project_timeline(
    records: Sequence[TimelineFact],
    cutoff_runtime_sequence: int,
    *,
    clock_model: ClockModelState,
    previous_projection: TimelineProjection | None = None,
) -> TimelineProjection:
    """Fold the audit prefix once, in ascending runtime_sequence.

    Duplicate sequence numbers or mixed sessions/generations invalidate the
    whole prefix. Invalid references/identities produce diagnostics and have no
    effect; a later record never retroactively resolves an earlier reference.
    Records after cutoff are excluded before context/identity validation.

    Automatic times use the supplied Clock model without modifying facts.
    Explicit active time corrections override that projection. User actions
    resolve only earlier identities, and a revert recomputes only its target's
    event from already-seen immutable history. previous_projection reserves the
    comparison basis for semantic revisioning across Clock re-projection; until
    that stage revision/hash remain None. It must belong to the same
    session/generation when the prefix is nonempty.
    """
    if type(cutoff_runtime_sequence) is not int:
        raise TypeError("cutoff_runtime_sequence must be an integer")
    if cutoff_runtime_sequence < 0:
        raise ValueError("cutoff_runtime_sequence must be non-negative")
    if not isinstance(clock_model, ClockModelState):
        raise TypeError("clock_model must be a ClockModelState")
    if previous_projection is not None and not isinstance(previous_projection, TimelineProjection):
        raise TypeError("previous_projection must be a TimelineProjection")

    prefix = []
    for record in records:
        if not isinstance(record, _FACT_TYPES):
            raise TypeError("records must contain TimelineFact values")
        if record.runtime_sequence <= cutoff_runtime_sequence:
            prefix.append(record)
    prefix.sort(key=lambda record: record.runtime_sequence)

    detections: dict[DetectionId, RawDetectionFact] = {}
    detection_ids: set[DetectionId] = set()
    decision_ids: set[DecisionId] = set()
    decided_detections: set[DetectionId] = set()
    event_ids: set[EventId] = set()
    events: dict[EventId, _EventFoldState] = {}
    decisions: dict[DecisionId, _EventFoldState] = {}
    action_records: dict[ActionId, _EventAction | UserActionRevertedFact] = {}
    action_event_ids: dict[ActionId, EventId] = {}
    reverted_action_ids: set[ActionId] = set()
    diagnostics: list[TimelineDiagnostic] = []
    session_id = None
    generation = None
    last_sequence = 0

    for record in prefix:
        if record.runtime_sequence == last_sequence:
            raise ValueError("duplicate runtime_sequence within audit cutoff")
        last_sequence = record.runtime_sequence
        if session_id is None:
            session_id, generation = record.session_id, record.generation
            if previous_projection is not None and previous_projection.session_id is not None:
                if (
                    previous_projection.session_id, previous_projection.generation,
                ) != (session_id, generation):
                    raise ValueError("previous_projection session/generation mismatch")
        elif (record.session_id, record.generation) != (session_id, generation):
            raise ValueError("records must share session_id and generation")

        ref = _record_ref(record)
        if isinstance(record, RawDetectionFact):
            if record.detection_id in detection_ids:
                diagnostics.append(TimelineDiagnostic("DUPLICATE_DETECTION_ID", ref))
            elif (record.duplicate_of_detection_id is not None
                  and record.duplicate_of_detection_id not in detections):
                diagnostics.append(TimelineDiagnostic("MISSING_PRIOR_DUPLICATE_DETECTION", ref))
            else:
                detections[record.detection_id] = record
            detection_ids.add(record.detection_id)
            continue

        if isinstance(record, DetectionDecisionFact):
            raw = detections.get(record.detection_id)
            error = _decision_error(
                record, raw, decision_ids, decided_detections, event_ids,
            )
            # An invalid audit record still owns its identity. A new record
            # cannot reuse it later to retroactively repair the first record.
            decision_ids.add(record.decision_id)
            event_ids.add(record.event_id)
            if error is not None:
                diagnostics.append(TimelineDiagnostic(error, ref))
                continue
            assert raw is not None
            try:
                match_time = clock_model.project(raw.estimated_play_monotonic_ns)
            except ValueError:
                diagnostics.append(TimelineDiagnostic("UNPROJECTABLE_DETECTION", ref))
                continue

            decided_detections.add(record.detection_id)
            state = _EventFoldState(
                event_id=record.event_id,
                source="AUTO_DETECTION",
                detection_id=record.detection_id,
                decision_id=record.decision_id,
                event_confidence=raw.event_confidence,
                card_confidence=raw.card_confidence,
                combined_confidence=raw.combined_confidence,
                base_card_id=raw.predicted_card_id,
                base_match_time_ns=match_time,
                base_status=str(record.route),
                base_activation_runtime_sequence=record.runtime_sequence,
                manual_action_id=None,
                actions=[],
                contributing_records=[_record_ref(raw), ref],
            )
            _resolve_event(state, reverted_action_ids)
            events[record.event_id] = state
            decisions[record.decision_id] = state
            continue

        # The first occurrence owns an action ID even when its causal
        # reference is invalid. A later record may never reuse that identity.
        if record.action_id in action_records:
            diagnostics.append(TimelineDiagnostic("DUPLICATE_ACTION_ID", ref))
            continue
        target_action = None
        if isinstance(record, UserActionRevertedFact):
            target_action = action_records.get(record.target_action_id)
        action_records[record.action_id] = record

        if isinstance(record, ManualEventAddedFact):
            if record.event_id in event_ids:
                diagnostics.append(TimelineDiagnostic("DUPLICATE_EVENT_ID", ref))
                continue
            event_ids.add(record.event_id)
            state = _EventFoldState(
                event_id=record.event_id,
                source="MANUAL",
                detection_id=None,
                decision_id=None,
                event_confidence=None,
                card_confidence=None,
                combined_confidence=None,
                base_card_id=record.card_id,
                base_match_time_ns=record.effective_match_time_ns,
                base_status="MANUAL",
                base_activation_runtime_sequence=record.runtime_sequence,
                manual_action_id=record.action_id,
                actions=[record],
                contributing_records=[ref],
            )
            events[record.event_id] = state
            action_event_ids[record.action_id] = record.event_id
            _resolve_event(state, reverted_action_ids)
            continue

        if isinstance(record, UserActionRevertedFact):
            if target_action is None:
                diagnostics.append(TimelineDiagnostic("MISSING_PRIOR_ACTION", ref))
                continue
            if isinstance(target_action, UserActionRevertedFact):
                diagnostics.append(TimelineDiagnostic("REVERT_TARGET_IS_REVERT", ref))
                continue
            reverted_action_ids.add(record.target_action_id)
            target_event_id = action_event_ids.get(record.target_action_id)
            if target_event_id is not None:
                state = events[target_event_id]
                state.contributing_records.append(ref)
                _resolve_event(state, reverted_action_ids)
            continue

        if isinstance(record, UserReviewActionFact):
            state = decisions.get(record.decision_id)
            if state is None:
                diagnostics.append(TimelineDiagnostic("MISSING_PRIOR_DECISION", ref))
                continue
            if record.event_id != state.event_id:
                diagnostics.append(TimelineDiagnostic(
                    "ACTION_EVENT_DECISION_MISMATCH", ref,
                ))
                continue
            if state.base_status != "PENDING_REVIEW":
                diagnostics.append(TimelineDiagnostic("DECISION_NOT_PENDING_REVIEW", ref))
                continue
        else:
            state = events.get(record.event_id)
            if state is None:
                diagnostics.append(TimelineDiagnostic("MISSING_PRIOR_EVENT", ref))
                continue

        state.actions.append(record)
        state.contributing_records.append(ref)
        action_event_ids[record.action_id] = state.event_id
        _resolve_event(state, reverted_action_ids)

    effective: list[EffectivePlayEvent] = []
    pending: list[PendingReviewItem] = []
    statuses: list[TimelineEventStatus] = []
    for state in events.values():
        resolved = state.resolved
        assert resolved is not None
        lineage = tuple(state.contributing_records)
        statuses.append(TimelineEventStatus(
            event_id=state.event_id,
            detection_id=state.detection_id,
            decision_id=state.decision_id,
            card_id=resolved.card_id,
            effective_match_time_ns=resolved.effective_match_time_ns,
            status=resolved.status,
            runtime_sequence=resolved.status_runtime_sequence,
            contributing_records=lineage,
        ))
        if resolved.eligibility == "EFFECTIVE":
            assert resolved.card_id is not None
            effective.append(EffectivePlayEvent(
                event_id=state.event_id,
                card_id=resolved.card_id,
                effective_match_time_ns=resolved.effective_match_time_ns,
                source=state.source,
                detection_id=state.detection_id,
                decision_id=state.decision_id,
                event_confidence=state.event_confidence,
                card_confidence=state.card_confidence,
                combined_confidence=state.combined_confidence,
                acceptance_source=resolved.acceptance_source,
                activation_runtime_sequence=resolved.activation_runtime_sequence,
                contributing_records=lineage,
                card_source_action_id=resolved.card_source_action_id,
                time_source_action_id=resolved.time_source_action_id,
                acceptance_source_action_id=resolved.acceptance_source_action_id,
            ))
        elif resolved.eligibility == "PENDING":
            assert state.detection_id is not None
            assert state.decision_id is not None
            assert state.event_confidence is not None
            assert state.card_confidence is not None
            assert state.combined_confidence is not None
            pending.append(PendingReviewItem(
                event_id=state.event_id,
                detection_id=state.detection_id,
                decision_id=state.decision_id,
                card_id=resolved.card_id,
                effective_match_time_ns=resolved.effective_match_time_ns,
                event_confidence=state.event_confidence,
                card_confidence=state.card_confidence,
                combined_confidence=state.combined_confidence,
                runtime_sequence=state.base_activation_runtime_sequence,
                contributing_records=lineage,
            ))

    effective.sort(key=lambda event: (
        event.effective_match_time_ns, event.activation_runtime_sequence, str(event.event_id),
    ))
    pending.sort(key=lambda item: (item.runtime_sequence, str(item.event_id)))
    statuses.sort(key=lambda item: item.runtime_sequence, reverse=True)
    return TimelineProjection(
        view=TimelineView(tuple(effective), tuple(pending), tuple(statuses)),
        diagnostics=tuple(diagnostics),
        session_id=session_id,
        generation=generation,
        cutoff_runtime_sequence=cutoff_runtime_sequence,
    )
