import pytest

from cr_elixir_tracker.domain.ids import (
    ActionId,
    ClockDecisionId,
    ClockObservationId,
    DecisionId,
    DetectionId,
    EventId,
    SessionId,
)


def test_typed_id_round_trips_and_rejects_wrong_type():
    session_id = SessionId.parse("2f1d8bb7-6fc1-44f5-a438-f6d3078f6818")
    assert str(session_id) == "2f1d8bb7-6fc1-44f5-a438-f6d3078f6818"
    with pytest.raises(ValueError, match="valid UUID"):
        SessionId.parse("match-one")


@pytest.mark.parametrize(
    "id_type",
    [
        SessionId,
        DetectionId,
        DecisionId,
        EventId,
        ActionId,
        ClockObservationId,
        ClockDecisionId,
    ],
)
def test_each_typed_id_can_generate_a_uuid(id_type):
    identifier = id_type.new()

    assert isinstance(identifier, id_type)
    assert str(identifier) == str(identifier.value)
