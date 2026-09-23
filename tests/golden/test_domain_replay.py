"""A hand-derived domain contract, independent of current Decision/Clock policy."""

from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
import json
from pathlib import Path

import pytest

from cr_elixir_tracker.domain import serialization
from cr_elixir_tracker.domain.elixir import calculate_elixir
from cr_elixir_tracker.domain.ids import ActionId, DecisionId, DetectionId, EventId, SessionId
from cr_elixir_tracker.domain.timeline import project_timeline


FIXTURE_PATH = Path("tests/golden/domain/corrected-match.json")


def replay(case):
    projection = project_timeline(
        case.records, case.cutoff_runtime_sequence, clock_model=case.clock_model,
    )
    result = calculate_elixir(
        projection.view, case.rules, case.cards, case.query_time_ns,
    )
    return projection, result


def assert_golden_contract(case, projection, result):
    expected = case.expected
    assert projection.view.effective_events == expected.effective_events
    assert projection.view.revision == expected.revision
    assert projection.view.timeline_hash == expected.timeline_hash
    assert projection.view.pending_reviews == ()
    assert projection.diagnostics == ()
    assert [(str(item.event_id), item.status, item.runtime_sequence)
            for item in projection.view.recent_statuses] == [
        ("00000000-0000-0000-0000-000000000304", "USER_REJECTED", 14),
        ("00000000-0000-0000-0000-000000000302", "USER_CONFIRMED", 11),
        ("00000000-0000-0000-0000-000000000301", "AUTO_ACCEPTED", 9),
        ("00000000-0000-0000-0000-000000000303", "MANUAL", 8),
    ]
    assert str(result.raw_estimated_elixir) == expected.raw_elixir
    assert str(result.physical_display_elixir) == expected.display_elixir
    assert result.consistency_status is expected.consistency_status
    assert result.is_complete is expected.is_complete
    assert result.diagnostics == expected.diagnostics
    assert result.current_phase.name == "double"
    assert result.current_rate.units_numerator == 1
    assert result.current_rate.nanoseconds_denominator == 2_000_000_000
    assert result.trace == ()


def test_corrected_match_golden_contract_is_repeatable_after_independent_reload():
    case = serialization.load_domain_golden(FIXTURE_PATH)
    first = replay(case)
    second = replay(case)
    independently_loaded = serialization.load_domain_golden(FIXTURE_PATH)
    third = replay(independently_loaded)

    for projection, result in (first, second, third):
        assert_golden_contract(case, projection, result)
    assert first == second == third
    assert independently_loaded == case
    assert independently_loaded is not case
    assert independently_loaded.records[0] is not case.records[0]
    assert case.records[0].predicted_card_id == "fireball"
    assert case.records[0].estimated_play_monotonic_ns == 102_000_000_000


def test_golden_prefixes_freeze_single_pass_revision_and_action_order():
    case = serialization.load_domain_golden(FIXTURE_PATH)
    # The later revert cannot erase the earlier correction's transition.
    assert [project_timeline(case.records, cutoff, clock_model=case.clock_model).view.revision
            for cutoff in range(15)] == [0, 0, 1, 1, 1, 2, 3, 4, 5, 6, 7, 8, 8, 8, 8]
    before_restore = project_timeline(case.records, 9, clock_model=case.clock_model).view
    after_restore = project_timeline(case.records, 11, clock_model=case.clock_model).view
    assert [str(event.event_id) for event in before_restore.effective_events] == [
        "00000000-0000-0000-0000-000000000301",
        "00000000-0000-0000-0000-000000000302",
        "00000000-0000-0000-0000-000000000303",
    ]
    assert [str(event.event_id) for event in after_restore.effective_events] == [
        "00000000-0000-0000-0000-000000000301",
        "00000000-0000-0000-0000-000000000303",
        "00000000-0000-0000-0000-000000000302",
    ]


def write_fixture(tmp_path, data):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def fixture_data():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def at_path(data, path):
    for key in path:
        data = data[key]
    return data


def test_loader_preserves_record_order_and_constructs_all_eight_fact_types(tmp_path):
    data = fixture_data()
    data["records"].reverse()
    case = serialization.load_domain_golden(write_fixture(tmp_path, data))
    assert [record.runtime_sequence for record in case.records] == list(range(14, 0, -1))
    assert {type(record).__name__ for record in case.records} == {
        "RawDetectionFact", "DetectionDecisionFact", "UserReviewActionFact",
        "UserCorrectionFact", "ManualEventAddedFact", "EventWithdrawalFact",
        "EventRestoredFact", "UserActionRevertedFact",
    }
    raw, decision, review = case.records[13], case.records[12], case.records[9]
    assert type(raw.session_id) is SessionId
    assert type(raw.detection_id) is DetectionId
    assert type(decision.decision_id) is DecisionId
    assert type(decision.event_id) is EventId
    assert type(review.action_id) is ActionId
    assert raw.event_confidence == Fraction(99, 100)
    assert raw.card_confidence == Fraction(97, 100)
    assert raw.combined_confidence == Fraction(24, 25)
    assert_golden_contract(case, *replay(case))


def test_loaded_case_cannot_be_mutated_through_nested_collections():
    case = serialization.load_domain_golden(FIXTURE_PATH)
    before = replay(case)
    for value, attribute, replacement in (
        (case, "query_time_ns", 0),
        (case.records[0], "predicted_card_id", "giant"),
        (case.cards.cards[0], "base_elixir_cost", 99),
        (case.rules.phases[0].rate, "units_numerator", 99),
        (case.clock_model.segments[0], "match_anchor_ns", 99),
        (case.expected.effective_events[0], "card_id", "giant"),
        (case.expected.diagnostics[0], "available_elixir", Fraction(99)),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(value, attribute, replacement)
    with pytest.raises(TypeError):
        case.cards._by_id["knight"] = case.cards.cards[1]
    for sequence in (case.records, case.cards.cards, case.rules.phases,
                     case.clock_model.segments, case.records[0].auto_blocking_warnings,
                     case.expected.effective_events,
                     case.expected.effective_events[0].contributing_records,
                     case.expected.diagnostics):
        assert type(sequence) is tuple
    assert replay(case) == before


def test_loader_preserves_nullable_evidence_and_record_only_route(tmp_path):
    data = fixture_data()
    raw, decision = data["records"][2:4]
    for record in (raw, decision):
        record["auto_blocking_warnings"] = ["border clipped"]
        record["duplicate_of_detection_id"] = "00000000-0000-0000-0000-000000000101"
        record["source_command_id"] = "recorded-command"
    raw["predicted_card_id"] = None
    raw["diagnostic_ref"] = None
    decision["route"] = "RECORD_ONLY"
    data["records"][5]["replacement_card_id"] = None
    data["records"][6]["corrected_match_time_ns"] = None
    data["records"][7]["source_command_id"] = None

    case = serialization.load_domain_golden(write_fixture(tmp_path, data))

    raw, decision = case.records[2:4]
    assert raw.predicted_card_id is None
    assert raw.diagnostic_ref is None
    assert decision.route == "RECORD_ONLY"
    for record in (raw, decision):
        assert record.auto_blocking_warnings == ("border clipped",)
        assert record.duplicate_of_detection_id == DetectionId.parse(
            "00000000-0000-0000-0000-000000000101",
        )
        assert record.source_command_id == "recorded-command"
    assert case.records[5].replacement_card_id is None
    assert case.records[5].corrected_match_time_ns == 4_000_000_000
    assert case.records[6].replacement_card_id == "giant"
    assert case.records[6].corrected_match_time_ns is None
    assert case.records[7].source_command_id is None


@pytest.mark.parametrize("field", ["schema_version", "generation", "numerator"])
def test_loader_rejects_duplicate_json_keys_including_nested_fields(tmp_path, field):
    # Even equal duplicate values are ambiguous schema input, not defaults.
    body = FIXTURE_PATH.read_text(encoding="utf-8")
    marker = f'"{field}": '
    start = body.index(marker) + len(marker)
    end = body.index(",", start)
    value = body[start:end]
    body = body[:end] + f', "{field}": {value}' + body[end:]
    path = tmp_path / "duplicate.json"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON field"):
        serialization.load_domain_golden(path)


# Each object shape is checked at its JSON boundary, including every fact tag.
OBJECT_PATHS = [
    (), ("clock_model",), ("clock_model", "segments", 0), ("cards", 0),
    ("rules",), ("rules", "phases", 0), ("rules", "phases", 0, "rate"),
    *(("records", i) for i in (0, 1, 4, 5, 7, 8, 9, 10)),
    ("records", 0, "event_confidence"), ("expected",),
    ("expected", "effective_events", 0),
    ("expected", "effective_events", 0, "contributing_records", 0),
    ("expected", "diagnostics", 0),
]


@pytest.mark.parametrize("path", OBJECT_PATHS)
@pytest.mark.parametrize("change", ["missing", "unknown", "wrong_type"])
def test_loader_rejects_malformed_object_shapes(tmp_path, path, change):
    data = fixture_data()
    value = at_path(data, path)
    if change == "missing":
        del value[next(iter(value))]
    elif change == "unknown":
        value["unrecognized"] = None
    elif path:
        at_path(data, path[:-1])[path[-1]] = []
    else:
        data = []
    with pytest.raises((TypeError, ValueError)):
        serialization.load_domain_golden(write_fixture(tmp_path, data))


@pytest.mark.parametrize("path", [
    (*path, field) for path in OBJECT_PATHS
    for field in at_path(fixture_data(), path)
])
def test_every_schema_field_is_required_including_nullable_fact_fields(tmp_path, path):
    data = fixture_data()
    del at_path(data, path[:-1])[path[-1]]
    with pytest.raises(ValueError, match="missing required fields"):
        serialization.load_domain_golden(write_fixture(tmp_path, data))


BAD_VALUES = [
    (("schema_version",), 2), (("schema_version",), True),
    (("records", 0, "fact_type"), "FutureFact"),
    (("records", 0, "session_id"), "bad-uuid"),
    (("records", 0, "detection_id"), 101),
    (("records", 0, "generation"), True),
    (("records", 0, "runtime_sequence"), 1.0),
    (("records", 0, "estimated_play_monotonic_ns"), "102000000000"),
    (("records", 0, "event_confidence", "numerator"), True),
    (("records", 0, "event_confidence", "denominator"), 0),
    (("records", 0, "event_confidence", "denominator"), -1),
    (("records", 0, "card_confidence"), 0.97),
    (("records", 0, "combined_confidence", "numerator"), 101),
    (("records", 0, "auto_blocking_warnings"), "warning"),
    (("records", 0, "auto_blocking_warnings"), [1]),
    (("records", 0, "structural_valid"), 1),
    (("records", 0, "duplicate_of_detection_id"), "bad-uuid"),
    (("records", 0, "diagnostic_ref"), 2),
    (("records", 0, "source_command_id"), []),
    (("records", 1, "route"), "MAYBE"),
    (("records", 4, "confirmed"), 1),
    (("records", 5, "corrected_match_time_ns"), True),
    (("records", 7, "effective_match_time_ns"), -1),
    (("records", 8, "target_action_id"), "not-an-action"),
    (("records",), {}), (("cards",), {}),
    (("cards", 0, "base_elixir_cost"), True),
    (("cards", 0, "enabled_for_mvp"), 1),
    (("cards", 0, "card_type"), "unknown"),
    (("rules", "initial_elixir"), True),
    (("rules", "regeneration_model"), "discrete_tick"),
    (("rules", "phases"), {}),
    (("rules", "phases", 0, "rate", "units_numerator"), 1.0),
    (("rules", "phases", 0, "rate", "nanoseconds_denominator"), True),
    (("cutoff_runtime_sequence",), True), (("query_time_ns",), True),
    (("query_time_ns",), -1), (("query_time_ns",), 30_000_000_000),
    (("expected", "revision"), True),
    (("expected", "timeline_hash"), "invalid"),
    (("expected", "raw_elixir"), -2.5),
    (("expected", "raw_elixir"), "1/0"),
    (("expected", "raw_elixir"), "1.25"),
    (("expected", "display_elixir"), "0/2"),
    (("expected", "consistency_status"), "unknown"),
    (("expected", "is_complete"), 1),
    (("expected", "is_complete"), False),
    (("expected", "effective_events", 0, "source"), "unknown"),
    (("expected", "effective_events", 0, "acceptance_source"), "unknown"),
    (("expected", "effective_events", 0, "contributing_records", 0, "record_type"), "UnknownFact"),
    (("expected", "diagnostics", 0, "code"), "unknown"),
    (("expected", "diagnostics", 0, "available_elixir"), "no-fraction"),
]


@pytest.mark.parametrize("path,value", BAD_VALUES)
def test_loader_rejects_invalid_nested_values(tmp_path, path, value):
    data = fixture_data()
    at_path(data, path[:-1])[path[-1]] = value
    with pytest.raises((TypeError, ValueError)):
        serialization.load_domain_golden(write_fixture(tmp_path, data))


@pytest.mark.parametrize("change", ["fact", "card", "time", "order"])
def test_frozen_contract_detects_meaningful_input_mutations(change):
    case = serialization.load_domain_golden(FIXTURE_PATH)
    records = list(case.records)
    if change == "fact":
        records[8] = replace(records[8], target_action_id=records[5].action_id)
    elif change == "card":
        # A catalog change alters the numeric result but not the Timeline hash.
        altered = replace(case.cards.cards[0], base_elixir_cost=2)
        case = replace(case, cards=type(case.cards)((altered, *case.cards.cards[1:])))
    elif change == "time":
        records[5] = replace(records[5], corrected_match_time_ns=5_000_000_000)
    else:
        # Restore before the manual add changes the stable same-time order.
        records[7] = replace(records[7], runtime_sequence=12)
        records[11] = replace(records[11], runtime_sequence=8)
    case = replace(case, records=tuple(records))
    with pytest.raises(AssertionError):
        assert_golden_contract(case, *replay(case))
