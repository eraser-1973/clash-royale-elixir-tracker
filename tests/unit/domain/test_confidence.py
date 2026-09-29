from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from pathlib import Path
import subprocess
import sys
from uuid import UUID

import pytest

from cr_elixir_tracker.domain.confidence import (
    ConfidencePolicy,
    DecisionContext,
    DecisionRoute,
    decide_detection,
)
from cr_elixir_tracker.domain.ids import (
    DecisionId,
    DetectionId,
    EventId,
    SessionId,
)
from cr_elixir_tracker.domain.timeline_facts import RawDetectionFact


SESSION_ID = SessionId.parse("11111111-1111-1111-1111-111111111111")
DETECTION_ID = DetectionId.parse("22222222-2222-2222-2222-222222222222")
DUPLICATE_ID = DetectionId.parse("23232323-2323-2323-2323-232323232323")
DECISION_ID = DecisionId.parse("33333333-3333-3333-3333-333333333333")
EVENT_ID = EventId.parse("44444444-4444-4444-4444-444444444444")


@pytest.fixture
def policy() -> ConfidencePolicy:
    return ConfidencePolicy(
        policy_ref="policy-v1",
        auto_accept_threshold=Fraction(9, 10),
        review_threshold=Fraction(3, 5),
    )


@pytest.fixture
def context() -> DecisionContext:
    return DecisionContext(
        decision_id=DECISION_ID,
        event_id=EVENT_ID,
        runtime_sequence=12,
        decided_at_monotonic_ns=1_200,
    )


def make_raw(**changes: object) -> RawDetectionFact:
    values = {
        "session_id": SESSION_ID,
        "generation": 2,
        "runtime_sequence": 11,
        "detection_id": DETECTION_ID,
        "estimated_play_monotonic_ns": 1_000,
        "emitted_monotonic_ns": 1_100,
        "predicted_card_id": "fireball",
        "event_confidence": Fraction(9, 10),
        "card_confidence": Fraction(9, 10),
        "combined_confidence": Fraction(9, 10),
        "vision_config_ref": "vision-v3",
        "clock_revision": 4,
        "structural_valid": True,
        "auto_blocking_warnings": (),
        "duplicate_of_detection_id": None,
        "diagnostic_ref": "asset://diagnostics/detection-1",
        "source_command_id": "capture-7",
    }
    values.update(changes)
    return RawDetectionFact(**values)


@pytest.mark.parametrize(
    ("field", "score", "route"),
    [
        ("event_confidence", Fraction(9, 10), DecisionRoute.AUTO_ACCEPTED),
        ("card_confidence", Fraction(9, 10), DecisionRoute.AUTO_ACCEPTED),
        ("combined_confidence", Fraction(9, 10), DecisionRoute.AUTO_ACCEPTED),
        ("event_confidence", Fraction(899, 1000), DecisionRoute.PENDING_REVIEW),
        ("card_confidence", Fraction(899, 1000), DecisionRoute.PENDING_REVIEW),
        ("combined_confidence", Fraction(899, 1000), DecisionRoute.PENDING_REVIEW),
        ("event_confidence", Fraction(3, 5), DecisionRoute.PENDING_REVIEW),
        ("card_confidence", Fraction(3, 5), DecisionRoute.PENDING_REVIEW),
        ("combined_confidence", Fraction(3, 5), DecisionRoute.PENDING_REVIEW),
        ("event_confidence", Fraction(599, 1000), DecisionRoute.RECORD_ONLY),
        ("card_confidence", Fraction(599, 1000), DecisionRoute.RECORD_ONLY),
        ("combined_confidence", Fraction(599, 1000), DecisionRoute.RECORD_ONLY),
    ],
)
def test_each_score_independently_obeys_exact_boundaries(
    policy, context, field, score, route
):
    raw = make_raw(**{field: score})

    assert decide_detection(raw, policy, context).route is route


def test_unknown_card_with_strong_event_is_reviewable_but_never_automatic(
    policy, context
):
    raw = make_raw(predicted_card_id=None)

    assert decide_detection(raw, policy, context).route is DecisionRoute.PENDING_REVIEW


@pytest.mark.parametrize("weak_field", ["card_confidence", "combined_confidence"])
def test_unknown_card_still_requires_each_score_to_reach_review_threshold(
    policy, context, weak_field
):
    raw = make_raw(
        predicted_card_id=None,
        **{weak_field: Fraction(599, 1000)},
    )

    assert decide_detection(raw, policy, context).route is DecisionRoute.RECORD_ONLY


@pytest.mark.parametrize(
    "changes",
    [
        {"structural_valid": False},
        {"auto_blocking_warnings": ("sampling_gap",)},
        {"duplicate_of_detection_id": DUPLICATE_ID},
    ],
)
def test_auto_blocking_structural_and_duplicate_evidence_requires_review(
    policy, context, changes
):
    assert (
        decide_detection(make_raw(**changes), policy, context).route
        is DecisionRoute.PENDING_REVIEW
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"predicted_card_id": None},
        {"structural_valid": False},
        {"auto_blocking_warnings": ("sampling_gap",)},
        {"duplicate_of_detection_id": DUPLICATE_ID},
    ],
)
def test_weak_event_is_record_only_before_other_gates(policy, context, changes):
    raw = make_raw(event_confidence=Fraction(599, 1000), **changes)

    assert decide_detection(raw, policy, context).route is DecisionRoute.RECORD_ONLY


def test_decision_preserves_context_scores_policy_and_raw_gating_evidence(
    policy, context
):
    raw = make_raw(
        structural_valid=False,
        auto_blocking_warnings=("sampling_gap", "cropped_frame"),
        duplicate_of_detection_id=DUPLICATE_ID,
    )

    decision = decide_detection(raw, policy, context)

    assert decision.session_id == SESSION_ID
    assert decision.generation == 2
    assert decision.runtime_sequence == 12
    assert decision.decision_id == DECISION_ID
    assert decision.detection_id == DETECTION_ID
    assert decision.event_id == EVENT_ID
    assert decision.decided_at_monotonic_ns == 1_200
    assert decision.event_confidence == Fraction(9, 10)
    assert decision.card_confidence == Fraction(9, 10)
    assert decision.combined_confidence == Fraction(9, 10)
    assert decision.policy_ref == "policy-v1"
    assert decision.auto_accept_threshold == Fraction(9, 10)
    assert decision.review_threshold == Fraction(3, 5)
    assert decision.structural_valid is False
    assert decision.auto_blocking_warnings == ("sampling_gap", "cropped_frame")
    assert decision.duplicate_of_detection_id == DUPLICATE_ID
    assert decision.source_command_id == "capture-7"


def test_repeated_calls_with_same_explicit_inputs_are_deterministic(policy, context):
    raw = make_raw()

    first = decide_detection(raw, policy, context)
    second = decide_detection(raw, policy, context)

    assert first == second
    assert first is not second


def test_policy_and_context_are_immutable(policy, context):
    with pytest.raises(FrozenInstanceError):
        policy.review_threshold = Fraction(1, 2)
    with pytest.raises(FrozenInstanceError):
        context.runtime_sequence = 13
    assert not hasattr(policy, "__dict__")
    assert not hasattr(context, "__dict__")


@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("policy_ref", " ", ValueError, "policy_ref.*non-empty"),
        ("auto_accept_threshold", True, TypeError, "auto_accept_threshold.*Fraction"),
        ("auto_accept_threshold", 0.9, TypeError, "auto_accept_threshold.*Fraction"),
        ("review_threshold", False, TypeError, "review_threshold.*Fraction"),
        ("review_threshold", 0.6, TypeError, "review_threshold.*Fraction"),
        (
            "auto_accept_threshold",
            Fraction(101, 100),
            ValueError,
            "auto_accept_threshold.*between zero and one",
        ),
        (
            "review_threshold",
            Fraction(-1, 100),
            ValueError,
            "review_threshold.*between zero and one",
        ),
    ],
)
def test_policy_rejects_invalid_refs_and_non_exact_or_unbounded_thresholds(
    policy, field, invalid, error, message
):
    with pytest.raises(error, match=message):
        replace(policy, **{field: invalid})


def test_policy_rejects_review_threshold_above_auto_threshold(policy):
    with pytest.raises(ValueError, match="review_threshold.*not exceed"):
        replace(
            policy,
            review_threshold=Fraction(4, 5),
            auto_accept_threshold=Fraction(3, 5),
        )


@pytest.mark.parametrize(
    ("field", "invalid", "error", "message"),
    [
        ("decision_id", "decision", TypeError, "decision_id.*DecisionId"),
        ("event_id", "event", TypeError, "event_id.*EventId"),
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
    ],
)
def test_context_rejects_invalid_coordinator_owned_values(
    context, field, invalid, error, message
):
    with pytest.raises(error, match=message):
        replace(context, **{field: invalid})


class UUIDSubclass(UUID):
    pass


@pytest.mark.parametrize("field", ["decision_id", "event_id"])
@pytest.mark.parametrize(
    "payload",
    ["not-a-uuid", True, 1, 1.0, [], object(), UUIDSubclass(int=1)],
    ids=["string", "bool", "int", "float", "list", "object", "uuid-subclass"],
)
def test_context_rejects_a_malformed_nested_id_payload(context, field, payload):
    wrapper = type(getattr(context, field))

    with pytest.raises(TypeError, match=rf"{field}.*UUID"):
        replace(context, **{field: wrapper(payload)})


@pytest.mark.parametrize("field", ["decision_id", "event_id"])
def test_context_does_not_retain_a_mutable_id_alias(context, field):
    backing = [getattr(context, field).value]
    wrapper = type(getattr(context, field))
    accepted = []
    try:
        accepted.append(replace(context, **{field: wrapper(backing)}))
    except TypeError:
        pass

    backing.append("changed after construction")

    assert accepted == [], "mutable nested identity escaped into decision context"


def test_confidence_import_does_not_load_card_or_elixir_modules():
    project_root = Path(__file__).resolve().parents[3]
    script = """
import importlib.abc
import sys

class BlockForbiddenDomainImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == 'cr_elixir_tracker.domain.cards' or '.elixir' in fullname:
            raise AssertionError(f'forbidden confidence dependency: {fullname}')
        return None

sys.meta_path.insert(0, BlockForbiddenDomainImports())
import cr_elixir_tracker.domain.confidence
"""

    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_root,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
