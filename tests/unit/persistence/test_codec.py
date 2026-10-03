from dataclasses import FrozenInstanceError
from fractions import Fraction
from uuid import UUID

import pytest

from cr_elixir_tracker.application.session_facts import (
    CaptureGapEndedFact, CaptureGapStartedFact, SessionEndedFact,
    SessionStartedFact, WorkerFaultFact,
)
from cr_elixir_tracker.domain.clock_facts import (
    ClockModelState, OcrObservationFact, TimeSyncDecisionFact,
    TimeSyncDisposition,
)
from cr_elixir_tracker.domain.ids import (
    ActionId, ClockDecisionId, ClockObservationId, DecisionId,
    DetectionId, EventId, SessionId,
)
from cr_elixir_tracker.domain.timeline_facts import (
    DetectionDecisionFact, EventRestoredFact, EventWithdrawalFact,
    ManualEventAddedFact, RawDetectionFact, UserActionRevertedFact,
    UserCorrectionFact, UserReviewActionFact,
)
from cr_elixir_tracker.persistence.audit import canonical_json_bytes
from cr_elixir_tracker.persistence.codec import build_default_codec


def _id(kind, digit):
    return kind.parse(f"00000000-0000-4000-8000-{digit:012d}")


SESSION = _id(SessionId, 1)
DETECTION = _id(DetectionId, 2)
DECISION = _id(DecisionId, 3)
EVENT = _id(EventId, 4)
ACTION = _id(ActionId, 5)
CLOCK_OBSERVATION = _id(ClockObservationId, 6)
F = Fraction


def _facts():
    context = dict(session_id=SESSION, generation=2, runtime_sequence=3)
    action = dict(**context, action_id=ACTION, occurred_monotonic_ns=120,
                  action_config_ref="actions:1", source_command_id="command-1")
    clock = ClockModelState.initial(100).append_continuous_segment(200, 3, 2)
    return (
        RawDetectionFact(**context, detection_id=DETECTION,
                         estimated_play_monotonic_ns=110, emitted_monotonic_ns=120,
                         predicted_card_id="knight", event_confidence=F(1, 3),
                         card_confidence=F(2, 3), combined_confidence=F(2, 9),
                         vision_config_ref="vision:1", clock_revision=2,
                         structural_valid=False, auto_blocking_warnings=("blur", "occluded"),
                         duplicate_of_detection_id=_id(DetectionId, 9),
                         diagnostic_ref="sha256:abc", source_command_id="command-1"),
        DetectionDecisionFact(**context, decision_id=DECISION, detection_id=DETECTION,
                              event_id=EVENT, decided_at_monotonic_ns=121,
                              route="PENDING_REVIEW", event_confidence=F(1, 3),
                              card_confidence=F(2, 3), combined_confidence=F(2, 9),
                              policy_ref="policy:1", auto_accept_threshold=F(4, 5),
                              review_threshold=F(1, 2), structural_valid=False,
                              auto_blocking_warnings=("blur",),
                              duplicate_of_detection_id=_id(DetectionId, 9),
                              source_command_id="command-1"),
        UserReviewActionFact(**action, event_id=EVENT, decision_id=DECISION, confirmed=True),
        UserCorrectionFact(**action, event_id=EVENT, replacement_card_id="archer",
                           corrected_match_time_ns=42),
        ManualEventAddedFact(**action, event_id=EVENT, card_id="knight",
                             effective_match_time_ns=43),
        EventWithdrawalFact(**action, event_id=EVENT),
        EventRestoredFact(**action, event_id=EVENT),
        UserActionRevertedFact(**action, target_action_id=_id(ActionId, 10)),
        OcrObservationFact(CLOCK_OBSERVATION, 110, 172, 0.75, "double"),
        TimeSyncDecisionFact(_id(ClockDecisionId, 7), CLOCK_OBSERVATION,
                             TimeSyncDisposition.ACCEPT_WITH_LIMIT, "bounded", -10,
                             -8, -4, 1, 2, clock),
        clock,
        SessionStartedFact(SESSION, 2, 1, 100, 100, ClockModelState.initial(100), 0,
                           "bundle:1", {"rules": "sha256:rules"}),
        SessionEndedFact(SESSION, 2, 10, 500, 10, False, 1, 10, 9, 1,
                         {"rules": "sha256:rules"}),
        CaptureGapStartedFact(SESSION, 2, 4, 130, UUID(int=11), "capture", "STARTUP"),
        CaptureGapEndedFact(SESSION, 2, 5, 150, UUID(int=11), "capture"),
        WorkerFaultFact(SESSION, 2, 6, 160, UUID(int=12), "vision", "CRASH", False,
                        "sha256:diagnostic"),
    )


@pytest.mark.parametrize("fact", _facts(), ids=lambda fact: type(fact).__name__)
def test_every_registered_fact_has_exact_json_round_trip(fact):
    codec = build_default_codec()
    encoded = codec.encode(fact)
    assert encoded.record_type == type(fact).__name__
    assert encoded.schema_version == 1
    assert codec.decode(encoded.record_type, encoded.schema_version, encoded.data) == fact
    assert canonical_json_bytes(encoded.data)


def test_raw_detection_has_literal_fraction_uuid_and_tuple_schema():
    encoded = build_default_codec().encode(_facts()[0])
    assert encoded.data["detection_id"] == str(DETECTION)
    assert encoded.data["event_confidence"] == {"numerator": 1, "denominator": 3}
    assert encoded.data["auto_blocking_warnings"] == ("blur", "occluded")


@pytest.mark.parametrize("confidence", [0, 1, 0.0, 0.5, 0.75, 1.0])
def test_ocr_confidence_is_exact_typed_text_without_json_float(confidence):
    fact = OcrObservationFact(CLOCK_OBSERVATION, 110, None, confidence)
    codec = build_default_codec()
    encoded = codec.encode(fact)
    assert encoded.data["confidence"]["type"] == ("int" if type(confidence) is int else "float")
    assert type(encoded.data["confidence"]["value"]) is str
    decoded = codec.decode(encoded.record_type, 1, encoded.data)
    assert type(decoded.confidence) is type(confidence)
    assert decoded.confidence == confidence
    assert canonical_json_bytes(encoded.data)


def test_encoded_snapshot_does_not_change_when_source_mapping_changes():
    refs = {"rules": "sha256:rules"}
    fact = SessionStartedFact(SESSION, 2, 1, 100, 100,
                              ClockModelState.initial(100), 0, "bundle:1", refs)
    encoded = build_default_codec().encode(fact)
    refs["rules"] = "tampered"
    assert encoded.data["config_refs"]["rules"] == "sha256:rules"
    with pytest.raises(TypeError):
        encoded.data["config_refs"]["rules"] = "tampered"
    with pytest.raises(FrozenInstanceError):
        fact.generation = 3


def test_unknown_type_version_and_fields_are_rejected():
    codec = build_default_codec()
    encoded = codec.encode(_facts()[0])
    with pytest.raises(ValueError, match="unsupported schema"):
        codec.decode(encoded.record_type, 999, encoded.data)
    with pytest.raises(ValueError, match="unsupported schema"):
        codec.decode("UnregisteredFact", 1, encoded.data)
    with pytest.raises(TypeError, match="unsupported payload"):
        codec.encode(object())
    with pytest.raises(ValueError, match="unknown fields"):
        codec.decode(encoded.record_type, 1, {**encoded.data, "surprise": 1})
    with pytest.raises(ValueError, match="missing required fields"):
        codec.decode(encoded.record_type, 1,
                     {key: value for key, value in encoded.data.items() if key != "detection_id"})


@pytest.mark.parametrize("mutation", [
    {"detection_id": "not-a-uuid"},
    {"event_confidence": {"numerator": True, "denominator": 3}},
    {"event_confidence": {"numerator": 1, "denominator": 0}},
    {"auto_blocking_warnings": ["good", 1]},
    {"structural_valid": 1},
    {"generation": True},
])
def test_invalid_nested_and_scalar_values_are_rejected(mutation):
    codec = build_default_codec()
    encoded = codec.encode(_facts()[0])
    with pytest.raises((TypeError, ValueError)):
        codec.decode(encoded.record_type, 1, {**encoded.data, **mutation})


@pytest.mark.parametrize("payload", [
    {"nested": [{"value": {"bad"}}]},
    {"nested": [{7: "bad key"}]},
])
def test_audit_serialization_boundary_rejects_unsupported_nested_json(payload):
    with pytest.raises(TypeError):
        canonical_json_bytes(payload)
