from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.ids import (
    ActionId,
    DecisionId,
    DetectionId,
    EventId,
    SessionId,
)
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


SESSION_ID = SessionId.parse("11111111-1111-1111-1111-111111111111")
DETECTION_ID = DetectionId.parse("22222222-2222-2222-2222-222222222222")
OTHER_DETECTION_ID = DetectionId.parse("23232323-2323-2323-2323-232323232323")
DECISION_ID = DecisionId.parse("33333333-3333-3333-3333-333333333333")
EVENT_ID = EventId.parse("44444444-4444-4444-4444-444444444444")
ACTION_ID = ActionId.parse("55555555-5555-5555-5555-555555555555")
TARGET_ACTION_ID = ActionId.parse("66666666-6666-6666-6666-666666666666")

FACT_ID_FIELDS = [
    (fixture, field)
    for fixture, fields in (
        ("raw_detection", ("session_id", "detection_id", "duplicate_of_detection_id")),
        ("decision", (
            "session_id", "decision_id", "detection_id", "event_id",
            "duplicate_of_detection_id",
        )),
        ("review_action", ("session_id", "action_id", "event_id", "decision_id")),
        ("correction", ("session_id", "action_id", "event_id")),
        ("manual_event", ("session_id", "action_id", "event_id")),
        ("withdrawal", ("session_id", "action_id", "event_id")),
        ("restoration", ("session_id", "action_id", "event_id")),
        ("revert_action", ("session_id", "action_id", "target_action_id")),
    )
    for field in fields
]


class UUIDSubclass(UUID):
    pass


@pytest.fixture
def raw_detection() -> RawDetectionFact:
    return RawDetectionFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=1,
        detection_id=DETECTION_ID,
        estimated_play_monotonic_ns=1_000,
        emitted_monotonic_ns=1_100,
        predicted_card_id="fireball",
        event_confidence=Fraction(9, 10),
        card_confidence=Fraction(4, 5),
        combined_confidence=Fraction(17, 20),
        vision_config_ref="vision-v1",
        clock_revision=2,
        structural_valid=True,
        auto_blocking_warnings=("sampling_gap",),
        duplicate_of_detection_id=OTHER_DETECTION_ID,
        diagnostic_ref="asset://diagnostics/detection-1",
        source_command_id=None,
    )


@pytest.fixture
def decision() -> DetectionDecisionFact:
    return DetectionDecisionFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=2,
        decision_id=DECISION_ID,
        detection_id=DETECTION_ID,
        event_id=EVENT_ID,
        decided_at_monotonic_ns=1_200,
        route="PENDING_REVIEW",
        event_confidence=Fraction(9, 10),
        card_confidence=Fraction(4, 5),
        combined_confidence=Fraction(17, 20),
        policy_ref="decision-v1",
        auto_accept_threshold=Fraction(9, 10),
        review_threshold=Fraction(3, 5),
        structural_valid=True,
        auto_blocking_warnings=("sampling_gap",),
        duplicate_of_detection_id=OTHER_DETECTION_ID,
        source_command_id=None,
    )


@pytest.fixture
def review_action() -> UserReviewActionFact:
    return UserReviewActionFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=3,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        decision_id=DECISION_ID,
        occurred_monotonic_ns=1_300,
        confirmed=True,
        action_config_ref="ui-v1",
        source_command_id="command-review-1",
    )


@pytest.fixture
def correction() -> UserCorrectionFact:
    return UserCorrectionFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=4,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        occurred_monotonic_ns=1_400,
        replacement_card_id="knight",
        corrected_match_time_ns=9_000_000_000,
        action_config_ref="ui-v1",
        source_command_id="command-correct-1",
    )


@pytest.fixture
def manual_event() -> ManualEventAddedFact:
    return ManualEventAddedFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=5,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        occurred_monotonic_ns=1_500,
        card_id="knight",
        effective_match_time_ns=8_000_000_000,
        action_config_ref="ui-v1",
        source_command_id="command-manual-1",
    )


@pytest.fixture
def withdrawal() -> EventWithdrawalFact:
    return EventWithdrawalFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=6,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        occurred_monotonic_ns=1_600,
        action_config_ref="ui-v1",
        source_command_id="command-withdraw-1",
    )


@pytest.fixture
def restoration() -> EventRestoredFact:
    return EventRestoredFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=7,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        occurred_monotonic_ns=1_700,
        action_config_ref="ui-v1",
        source_command_id="command-restore-1",
    )


@pytest.fixture
def revert_action() -> UserActionRevertedFact:
    return UserActionRevertedFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=8,
        action_id=ACTION_ID,
        target_action_id=TARGET_ACTION_ID,
        occurred_monotonic_ns=1_800,
        action_config_ref="ui-v1",
        source_command_id="command-revert-1",
    )


def test_raw_detection_is_immutable_and_slotted(raw_detection):
    assert raw_detection.predicted_card_id == "fireball"
    assert raw_detection.estimated_play_monotonic_ns == 1_000
    assert raw_detection.clock_revision == 2
    assert raw_detection.auto_blocking_warnings == ("sampling_gap",)
    assert not hasattr(raw_detection, "__dict__")

    with pytest.raises(FrozenInstanceError):
        raw_detection.predicted_card_id = "knight"


@pytest.mark.parametrize(
    "fact_fixture_name",
    [
        "raw_detection",
        "decision",
        "review_action",
        "correction",
        "manual_event",
        "withdrawal",
        "restoration",
        "revert_action",
    ],
)
def test_each_fact_is_independently_frozen_and_slotted(request, fact_fixture_name):
    fact = request.getfixturevalue(fact_fixture_name)

    assert not hasattr(fact, "__dict__")
    with pytest.raises(FrozenInstanceError):
        fact.runtime_sequence = 999


def test_fact_types_are_independent_dataclasses_without_a_fact_base():
    fact_types = (
        RawDetectionFact,
        DetectionDecisionFact,
        UserReviewActionFact,
        UserCorrectionFact,
        ManualEventAddedFact,
        EventWithdrawalFact,
        EventRestoredFact,
        UserActionRevertedFact,
    )

    assert all(fact_type.__bases__ == (object,) for fact_type in fact_types)
    assert len({fact_type.__mro__[1] for fact_type in fact_types}) == 1


def test_detection_decision_preserves_lineage_scores_thresholds_and_evidence(decision):
    assert decision.event_id == EVENT_ID
    assert decision.decision_id == DECISION_ID
    assert decision.detection_id == DETECTION_ID
    assert decision.route == "PENDING_REVIEW"
    assert decision.combined_confidence == Fraction(17, 20)
    assert decision.policy_ref == "decision-v1"
    assert decision.review_threshold == Fraction(3, 5)
    assert decision.duplicate_of_detection_id == OTHER_DETECTION_ID


def test_user_review_action_links_event_and_decision():
    fact = UserReviewActionFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=3,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        decision_id=DECISION_ID,
        occurred_monotonic_ns=1_300,
        confirmed=True,
        action_config_ref="ui-v1",
        source_command_id="command-review-1",
    )

    assert fact.confirmed is True
    assert fact.event_id == EVENT_ID
    assert fact.decision_id == DECISION_ID


def test_correction_can_replace_card_and_or_effective_time():
    card_only = UserCorrectionFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=4,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        occurred_monotonic_ns=1_400,
        replacement_card_id="knight",
        corrected_match_time_ns=None,
        action_config_ref="ui-v1",
        source_command_id="command-correct-1",
    )
    time_only = replace(
        card_only,
        runtime_sequence=5,
        replacement_card_id=None,
        corrected_match_time_ns=9_000_000_000,
    )

    assert card_only.replacement_card_id == "knight"
    assert time_only.corrected_match_time_ns == 9_000_000_000


def test_manual_event_has_event_and_action_ids_but_no_fake_detection_id():
    fact = ManualEventAddedFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=5,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        occurred_monotonic_ns=1_500,
        card_id="knight",
        effective_match_time_ns=8_000_000_000,
        action_config_ref="ui-v1",
        source_command_id="command-manual-1",
    )

    assert fact.event_id == EVENT_ID
    assert fact.action_id == ACTION_ID
    assert not hasattr(fact, "detection_id")


@pytest.mark.parametrize("fact_type", [EventWithdrawalFact, EventRestoredFact])
def test_withdrawal_and_restore_link_an_action_to_an_event(fact_type):
    fact = fact_type(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=6,
        action_id=ACTION_ID,
        event_id=EVENT_ID,
        occurred_monotonic_ns=1_600,
        action_config_ref="ui-v1",
        source_command_id="command-event-state-1",
    )

    assert fact.action_id == ACTION_ID
    assert fact.event_id == EVENT_ID


def test_revert_constructor_retains_target_without_resolving_reference_semantics():
    fact = UserActionRevertedFact(
        session_id=SESSION_ID,
        generation=1,
        runtime_sequence=7,
        action_id=ACTION_ID,
        target_action_id=ACTION_ID,
        occurred_monotonic_ns=1_700,
        action_config_ref="ui-v1",
        source_command_id="command-revert-1",
    )

    assert fact.target_action_id == ACTION_ID


@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("session_id", "session", TypeError, "SessionId"),
        ("detection_id", "detection", TypeError, "DetectionId"),
        ("generation", True, TypeError, "integer"),
        ("generation", 0, ValueError, "positive"),
        ("runtime_sequence", 0, ValueError, "positive"),
        ("estimated_play_monotonic_ns", -1, ValueError, "non-negative"),
        ("emitted_monotonic_ns", 999, ValueError, "not precede"),
        ("predicted_card_id", " ", ValueError, "non-empty"),
        ("vision_config_ref", "", ValueError, "non-empty"),
        ("clock_revision", -1, ValueError, "non-negative"),
        ("structural_valid", 1, TypeError, "boolean"),
        ("auto_blocking_warnings", ["sampling_gap"], TypeError, "tuple"),
        ("duplicate_of_detection_id", "other", TypeError, "DetectionId"),
        ("diagnostic_ref", "", ValueError, "non-empty"),
        ("source_command_id", "", ValueError, "non-empty"),
    ],
)
def test_raw_detection_rejects_invalid_structure(
    raw_detection, field, invalid, error, message
):
    with pytest.raises(error, match=message):
        replace(raw_detection, **{field: invalid})


@pytest.mark.parametrize(
    "field",
    [
        "event_confidence",
        "card_confidence",
        "combined_confidence",
    ],
)
@pytest.mark.parametrize(
    ("invalid", "error"),
    [
        (0.5, TypeError),
        (Fraction(-1, 100), ValueError),
        (Fraction(101, 100), ValueError),
    ],
)
def test_raw_detection_requires_exact_bounded_fraction_confidence(
    raw_detection, field, invalid, error
):
    with pytest.raises(error, match=field):
        replace(raw_detection, **{field: invalid})


@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("decision_id", "decision", TypeError, "DecisionId"),
        ("event_id", "event", TypeError, "EventId"),
        ("route", "UNKNOWN", ValueError, "route"),
        ("policy_ref", "", ValueError, "non-empty"),
        ("auto_accept_threshold", Fraction(11, 10), ValueError, "auto_accept_threshold"),
        ("review_threshold", Fraction(-1, 10), ValueError, "review_threshold"),
        ("review_threshold", Fraction(19, 20), ValueError, "not exceed"),
    ],
)
def test_detection_decision_rejects_invalid_values(
    decision, field, invalid, error, message
):
    with pytest.raises(error, match=message):
        replace(decision, **{field: invalid})


@pytest.mark.parametrize(
    "field",
    [
        "event_confidence",
        "card_confidence",
        "combined_confidence",
        "auto_accept_threshold",
        "review_threshold",
    ],
)
def test_detection_decision_rejects_binary_float_confidence(decision, field):
    with pytest.raises(TypeError, match=field):
        replace(decision, **{field: 0.5})


def test_correction_requires_at_least_one_replacement():
    with pytest.raises(ValueError, match="replacement card or corrected match time"):
        UserCorrectionFact(
            session_id=SESSION_ID,
            generation=1,
            runtime_sequence=4,
            action_id=ACTION_ID,
            event_id=EVENT_ID,
            occurred_monotonic_ns=1_400,
            replacement_card_id=None,
            corrected_match_time_ns=None,
            action_config_ref="ui-v1",
            source_command_id="command-correct-1",
        )


@pytest.mark.parametrize(
    ("fact_type", "extra"),
    [
        (
            UserReviewActionFact,
            {"decision_id": DECISION_ID, "confirmed": True},
        ),
        (
            UserCorrectionFact,
            {"replacement_card_id": "knight", "corrected_match_time_ns": None},
        ),
        (
            ManualEventAddedFact,
            {"card_id": "knight", "effective_match_time_ns": 1},
        ),
        (EventWithdrawalFact, {}),
        (EventRestoredFact, {}),
    ],
)
def test_event_actions_reject_wrong_typed_ids(fact_type, extra):
    kwargs = {
        "session_id": SESSION_ID,
        "generation": 1,
        "runtime_sequence": 8,
        "action_id": "action",
        "event_id": EVENT_ID,
        "occurred_monotonic_ns": 1_800,
        "action_config_ref": "ui-v1",
        "source_command_id": "command-1",
        **extra,
    }

    with pytest.raises(TypeError, match="ActionId"):
        fact_type(**kwargs)


def test_revert_rejects_wrong_typed_target_id():
    with pytest.raises(TypeError, match="target_action_id.*ActionId"):
        UserActionRevertedFact(
            session_id=SESSION_ID,
            generation=1,
            runtime_sequence=7,
            action_id=ACTION_ID,
            target_action_id="target",
            occurred_monotonic_ns=1_700,
            action_config_ref="ui-v1",
            source_command_id="command-revert-1",
        )


@pytest.mark.parametrize(
    ("fact_fixture_name", "field", "expected_type_name"),
    [
        ("raw_detection", "session_id", "SessionId"),
        ("raw_detection", "detection_id", "DetectionId"),
        ("decision", "session_id", "SessionId"),
        ("decision", "decision_id", "DecisionId"),
        ("decision", "detection_id", "DetectionId"),
        ("decision", "event_id", "EventId"),
        ("review_action", "session_id", "SessionId"),
        ("review_action", "action_id", "ActionId"),
        ("review_action", "event_id", "EventId"),
        ("review_action", "decision_id", "DecisionId"),
        ("correction", "session_id", "SessionId"),
        ("correction", "action_id", "ActionId"),
        ("correction", "event_id", "EventId"),
        ("manual_event", "session_id", "SessionId"),
        ("manual_event", "action_id", "ActionId"),
        ("manual_event", "event_id", "EventId"),
        ("withdrawal", "session_id", "SessionId"),
        ("withdrawal", "action_id", "ActionId"),
        ("withdrawal", "event_id", "EventId"),
        ("restoration", "session_id", "SessionId"),
        ("restoration", "action_id", "ActionId"),
        ("restoration", "event_id", "EventId"),
        ("revert_action", "session_id", "SessionId"),
        ("revert_action", "action_id", "ActionId"),
        ("revert_action", "target_action_id", "ActionId"),
    ],
)
def test_each_typed_id_field_rejects_an_untyped_value(
    request, fact_fixture_name, field, expected_type_name
):
    fact = request.getfixturevalue(fact_fixture_name)

    with pytest.raises(TypeError, match=rf"{field}.*{expected_type_name}"):
        replace(fact, **{field: "not-a-typed-id"})


@pytest.mark.parametrize(("fact_fixture_name", "field"), FACT_ID_FIELDS)
@pytest.mark.parametrize(
    "payload",
    ["not-a-uuid", True, 1, 1.0, [], object(), UUIDSubclass(int=1)],
    ids=["string", "bool", "int", "float", "list", "object", "uuid-subclass"],
)
def test_each_fact_id_rejects_a_malformed_nested_payload(
    request, fact_fixture_name, field, payload
):
    fact = request.getfixturevalue(fact_fixture_name)
    wrapper = type(getattr(fact, field))

    with pytest.raises(TypeError, match=rf"{field}.*UUID"):
        replace(fact, **{field: wrapper(payload)})


def test_mutable_session_alias_cannot_enter_accepted_facts(raw_detection, decision):
    backing = [SESSION_ID.value]
    shared_id = SessionId(backing)
    accepted = []
    for fact in (raw_detection, decision):
        try:
            accepted.append(replace(fact, session_id=shared_id))
        except TypeError:
            pass

    backing.append("changed after construction")

    assert accepted == [], "mutable nested identity escaped into frozen facts"
    assert raw_detection.session_id == decision.session_id == SESSION_ID


@pytest.mark.parametrize("fact_fixture_name", ["raw_detection", "decision"])
@pytest.mark.parametrize(
    "field",
    ["event_confidence", "card_confidence", "combined_confidence"],
)
@pytest.mark.parametrize("invalid", [True, 0.5])
def test_every_confidence_component_rejects_bool_and_float(
    request, fact_fixture_name, field, invalid
):
    fact = request.getfixturevalue(fact_fixture_name)

    with pytest.raises(TypeError, match=field):
        replace(fact, **{field: invalid})


@pytest.mark.parametrize("field", ["auto_accept_threshold", "review_threshold"])
@pytest.mark.parametrize("invalid", [True, 0.5])
def test_decision_thresholds_reject_bool_and_float(decision, field, invalid):
    with pytest.raises(TypeError, match=field):
        replace(decision, **{field: invalid})


@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("generation", True, TypeError, "generation.*integer"),
        ("generation", 0, ValueError, "generation.*positive"),
        ("runtime_sequence", True, TypeError, "runtime_sequence.*integer"),
        ("runtime_sequence", 0, ValueError, "runtime_sequence.*positive"),
        (
            "decided_at_monotonic_ns",
            True,
            TypeError,
            "decided_at_monotonic_ns.*integer",
        ),
        (
            "decided_at_monotonic_ns",
            -1,
            ValueError,
            "decided_at_monotonic_ns.*non-negative",
        ),
        ("route", 1, TypeError, "route.*string"),
        ("route", "UNKNOWN", ValueError, "route.*known"),
        ("policy_ref", " ", ValueError, "policy_ref.*non-empty"),
        ("structural_valid", 1, TypeError, "structural_valid.*boolean"),
        ("auto_blocking_warnings", ["gap"], TypeError, "warnings.*tuple"),
        (
            "duplicate_of_detection_id",
            "detection",
            TypeError,
            "duplicate_of_detection_id.*DetectionId",
        ),
        ("source_command_id", "", ValueError, "source_command_id.*non-empty"),
    ],
)
def test_decision_rejects_each_schema_specific_invalid_value(
    decision, field, invalid, error, message
):
    with pytest.raises(error, match=message):
        replace(decision, **{field: invalid})


@pytest.mark.parametrize(
    "field",
    [
        "event_confidence",
        "card_confidence",
        "combined_confidence",
        "auto_accept_threshold",
        "review_threshold",
    ],
)
@pytest.mark.parametrize("invalid", [Fraction(-1, 100), Fraction(101, 100)])
def test_every_decision_score_and_threshold_is_bounded(decision, field, invalid):
    with pytest.raises(ValueError, match=field):
        replace(decision, **{field: invalid})


def test_decision_rejects_thresholds_in_reverse_order(decision):
    with pytest.raises(ValueError, match="review_threshold.*not exceed"):
        replace(
            decision,
            review_threshold=Fraction(4, 5),
            auto_accept_threshold=Fraction(3, 5),
        )


@pytest.mark.parametrize("invalid", [1, "yes", None])
def test_review_action_requires_boolean_confirmation(review_action, invalid):
    with pytest.raises(TypeError, match="confirmed.*boolean"):
        replace(review_action, confirmed=invalid)


@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("replacement_card_id", " ", ValueError, "replacement_card_id.*non-empty"),
        (
            "corrected_match_time_ns",
            True,
            TypeError,
            "corrected_match_time_ns.*integer",
        ),
        (
            "corrected_match_time_ns",
            -1,
            ValueError,
            "corrected_match_time_ns.*non-negative",
        ),
    ],
)
def test_correction_rejects_invalid_replacement_values(
    correction, field, invalid, error, message
):
    with pytest.raises(error, match=message):
        replace(correction, **{field: invalid})


def test_correction_rejects_missing_card_and_time(correction):
    with pytest.raises(ValueError, match="replacement card or corrected match time"):
        replace(
            correction,
            replacement_card_id=None,
            corrected_match_time_ns=None,
        )


@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("card_id", " ", ValueError, "card_id.*non-empty"),
        (
            "effective_match_time_ns",
            True,
            TypeError,
            "effective_match_time_ns.*integer",
        ),
        (
            "effective_match_time_ns",
            -1,
            ValueError,
            "effective_match_time_ns.*non-negative",
        ),
    ],
)
def test_manual_event_rejects_invalid_card_or_time(
    manual_event, field, invalid, error, message
):
    with pytest.raises(error, match=message):
        replace(manual_event, **{field: invalid})


@pytest.mark.parametrize(
    "fact_fixture_name",
    [
        "review_action",
        "correction",
        "manual_event",
        "withdrawal",
        "restoration",
        "revert_action",
    ],
)
@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("generation", True, TypeError, "generation.*integer"),
        ("generation", 0, ValueError, "generation.*positive"),
        ("runtime_sequence", True, TypeError, "runtime_sequence.*integer"),
        ("runtime_sequence", 0, ValueError, "runtime_sequence.*positive"),
        (
            "occurred_monotonic_ns",
            True,
            TypeError,
            "occurred_monotonic_ns.*integer",
        ),
        (
            "occurred_monotonic_ns",
            -1,
            ValueError,
            "occurred_monotonic_ns.*non-negative",
        ),
        ("action_config_ref", "", ValueError, "action_config_ref.*non-empty"),
        ("source_command_id", "", ValueError, "source_command_id.*non-empty"),
    ],
)
def test_each_user_action_rejects_invalid_common_context(
    request, fact_fixture_name, field, invalid, error, message
):
    fact = request.getfixturevalue(fact_fixture_name)

    with pytest.raises(error, match=message):
        replace(fact, **{field: invalid})
