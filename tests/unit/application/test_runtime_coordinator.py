"""Audit-first behavior using the actual Plan 3 store and domain."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sqlite3

import pytest

from cr_elixir_tracker.application.live_vision import PlaySuggestion
from cr_elixir_tracker.application.runtime_coordinator import CommandContext, RuntimeCoordinator
from cr_elixir_tracker.persistence.mvp1_worker import open_mvp_audit
from cr_elixir_tracker.vision.models import VisionOutput


ROOT = Path(__file__).resolve().parents[3]
START = 1_000_000_000


@pytest.fixture
def session(tmp_path):
    database = tmp_path / "tracker.sqlite3"
    with open_mvp_audit(database, ROOT / "configs") as audit:
        runtime = RuntimeCoordinator(audit, clock=lambda: START)
        runtime.start_session()
        yield runtime, audit, database


def command(runtime, name):
    snap = runtime.get_snapshot()
    return CommandContext(snap.session_id, snap.generation, snap.audit_revision, name)


def evidence(runtime, candidate="track-1", card="bomber"):
    snap = runtime.get_snapshot()
    raw = VisionOutput(
        "frame-1", candidate, str(snap.session_id), snap.generation, 0, "offline",
        START, START, START, START, START, START, 0, "FINALIZED", card,
        1.0, 1.0 if card else 0.0, 1.0 if card else 0.0, (), {},
    )
    suggestion = PlaySuggestion("suggestion:" + candidate, (candidate,), card, 1.0, 0,
                                "PROVISIONAL" if card else "UNKNOWN")
    return raw, suggestion


def pending(runtime, card="bomber"):
    raw, suggestion = evidence(runtime, card=card)
    runtime.handle_vision_output((raw,), (replace(suggestion, card_id=None),))
    return runtime.get_snapshot().pending_reviews[0]


def test_unrecognizable_patch_gets_durable_record_only_decision(session):
    runtime, audit, _ = session
    raw, _ = evidence(runtime, card=None)
    raw = replace(raw, diagnostics={"recognition":{"reason":"insufficient_patch_quality"}})
    snap = runtime.handle_vision_output((raw,))
    assert snap.pending_reviews == () and snap.recent_confirmed_plays == ()
    assert runtime.handle_vision_output((raw,)) == snap
    decisions = [r for r in audit.records(snap.session_id, snap.generation)
                 if r.record_type == "DetectionDecisionFact"]
    assert [r.payload["route"] for r in decisions] == ["RECORD_ONLY"]


def test_recognized_named_play_spends_once_on_capture_time_without_review(session):
    runtime, audit, _ = session
    assert runtime.get_snapshot().estimated_elixir == 8
    raw, suggestion = evidence(runtime, card="giant")
    raw = replace(raw, card_confidence=0.22, combined_confidence=0.65)
    before = runtime.handle_vision_output((raw,))
    assert before.estimated_elixir == 8
    after = runtime.handle_vision_output((), (suggestion,))
    assert after.estimated_elixir == 3 and not after.pending_reviews
    [play] = after.recent_confirmed_plays
    assert (play.status, play.match_time_ns) == ("AUTO_ACCEPTED", 0)
    assert runtime.handle_vision_output((raw,), (suggestion,)) == after
    assert audit.replay(after.session_id, 1, after.audit_revision, START).elixir.physical_display_elixir == 3
    fixed = runtime.correct_event(command(runtime, "correct"), play.event_id, card_id="bomber")
    assert fixed.estimated_elixir == 6


def test_unresolved_group_can_be_manually_identified_after_commit(session):
    runtime, audit, _ = session
    review = pending(runtime)
    snap = runtime.get_snapshot()
    assert snap.estimated_elixir == 8
    assert snap.recent_confirmed_plays == ()
    assert [r.record_type for r in audit.records(snap.session_id, 1)] == [
        "SessionStartedFact", "RawDetectionFact", "DetectionDecisionFact",
    ]
    token = command(runtime, "confirm")
    confirmed = runtime.confirm_event(token, review.event_id, card_id="bomber")
    assert confirmed.estimated_elixir == 6
    assert len(confirmed.recent_confirmed_plays) == 1
    assert confirmed.pending_reviews == ()
    assert runtime.confirm_event(token, review.event_id, card_id="bomber") == confirmed
    facts = audit.replay(snap.session_id, 1, confirmed.audit_revision, START)
    [event] = facts.timeline.view.effective_events
    assert event.detection_id == review.detection_id
    assert event.decision_id == review.decision_id
    assert event.acceptance_source == "USER_CONFIRMED"
    assert [r.runtime_sequence for r in audit.records(snap.session_id, 1)] == list(range(1, 8))
    with pytest.raises(ValueError, match="command ID"):
        runtime.reject_event(token, review.event_id)


def test_reject_retains_raw_and_correction_reuses_event_identity(session):
    runtime, audit, _ = session
    review = pending(runtime)
    rejected = runtime.reject_event(command(runtime, "reject"), review.event_id)
    assert rejected.estimated_elixir == 8
    assert not rejected.pending_reviews
    assert audit.records(rejected.session_id, 1)[1].payload["predicted_card_id"] == "bomber"
    manual = runtime.add_manual_event(command(runtime, "manual"), "cannon")
    assert manual.estimated_elixir == 5
    [play] = manual.recent_confirmed_plays
    corrected = runtime.correct_event(command(runtime, "edit"), play.event_id, card_id="bomber")
    assert corrected.estimated_elixir == 6
    [updated] = corrected.recent_confirmed_plays
    assert updated.event_id == play.event_id
    replay = audit.replay(corrected.session_id, 1, corrected.audit_revision, START)
    [event] = replay.timeline.view.effective_events
    assert event.detection_id is None and event.decision_id is None
    assert [r.record_type for r in event.contributing_records] == [
        "ManualEventAddedFact", "UserCorrectionFact",
    ]


def test_unidentified_detection_preserves_original_and_requires_explicit_card(session):
    runtime, audit, _ = session
    review = pending(runtime, card=None)
    assert review.card_id is None
    before = runtime.get_snapshot()
    with pytest.raises(ValueError, match="Select a card"):
        runtime.confirm_event(command(runtime, "unidentified"), review.event_id)
    assert runtime.get_snapshot() == before
    after = runtime.confirm_event(command(runtime, "resolved"), review.event_id, card_id="musketeer")
    assert after.estimated_elixir == 4
    assert audit.records(after.session_id, 1)[1].payload["predicted_card_id"] is None


def test_confirmed_out_of_catalog_card_is_incomplete_without_fake_spend(session):
    runtime, audit, _ = session
    raw, suggestion = evidence(runtime, card="outside-catalog")
    [review] = runtime.handle_vision_output((raw,), (suggestion,)).pending_reviews
    assert review.card_id is None
    with pytest.raises(ValueError, match="Select a card"):
        runtime.confirm_event(command(runtime, "external"), review.event_id)
    assert runtime.get_snapshot().estimated_elixir == 8


def test_stale_revision_and_generation_never_append(session):
    runtime, audit, _ = session
    stale = command(runtime, "old")
    review = pending(runtime)
    with pytest.raises(ValueError, match="revision"):
        runtime.confirm_event(stale, review.event_id)
    with pytest.raises(ValueError, match="session or generation"):
        runtime.confirm_event(replace(command(runtime, "bad"), generation=2), review.event_id)
    assert len(audit.records(stale.session_id, 1)) == 3


def test_sqlite_trigger_rolls_back_whole_confirmation_and_withholds_snapshot(session):
    runtime, audit, database = session
    review = pending(runtime)
    before = runtime.get_snapshot()
    with sqlite3.connect(database) as conn:
        conn.execute("""CREATE TRIGGER fail_confirmation BEFORE INSERT ON audit_records
                     WHEN NEW.record_type = 'UserReviewActionFact'
                     BEGIN SELECT RAISE(ABORT, 'injected commit failure'); END""")
    with pytest.raises(RuntimeError, match="Persistence"):
        runtime.confirm_event(command(runtime, "failed"), review.event_id, card_id="bomber")
    now = runtime.get_snapshot()
    assert now.audit_revision == before.audit_revision
    assert now.estimated_elixir is None
    assert now.recent_confirmed_plays == ()
    assert now.pending_reviews == before.pending_reviews
    assert now.audit_status == "PERSISTENCE_FAILED"
    assert len(audit.records(before.session_id, 1)) == 3


def test_reopen_recovers_durable_command_after_interruption(session):
    runtime, audit, database = session
    accepted = runtime.add_manual_event(command(runtime, "retry-on-reopen"), "bomber")
    with open_mvp_audit(database, ROOT / "configs", readonly=True) as reader:
        [recovered] = reader.recovery().sessions
        assert recovered.last_contiguous_durable_sequence == accepted.audit_revision
        assert not recovered.audit_complete
        assert recovered.command_outcome("retry-on-reopen").status == "complete"
        replay = reader.replay(accepted.session_id, 1, accepted.audit_revision, START)
        assert replay.elixir.physical_display_elixir == Fraction(6)
        assert reader.db.load_frozen_config(accepted.session_id, 1, "card_catalog")["cards"][0]["card_id"] == "giant"


def test_ends_with_consistent_cutoff_and_replays_after_reopen(session):
    runtime, _, database = session
    accepted = runtime.add_manual_event(command(runtime, "add"), "bomber")
    ended = runtime.end_session(accepted.session_id, 1)
    assert ended.match_status == "ENDED"
    assert runtime.end_session(accepted.session_id, 1) == ended
    with open_mvp_audit(database, ROOT / "configs", readonly=True) as reader:
        [entry] = reader.recovery().sessions
        assert entry.audit_complete and entry.clean_shutdown_verified
        assert entry.audit_cutoff_runtime_sequence == ended.audit_revision
        assert reader.replay(ended.session_id, 1, ended.audit_revision, START).elixir.physical_display_elixir == 6


def test_group_can_be_retried_without_duplicate_deductions_and_preserves_both_members(session):
    runtime, audit, _ = session
    first, group = evidence(runtime, "a", "goblins")
    second, _ = evidence(runtime, "b", "bomber")
    group = replace(group, candidate_ids=("a", "b"), card_id=None, status="AMBIGUOUS")
    raw_only = runtime.handle_vision_output((first, second))
    assert raw_only.estimated_elixir == 8 and raw_only.pending_reviews == ()
    pending_state = runtime.handle_vision_output((), (group,))
    [review] = pending_state.pending_reviews
    assert pending_state.estimated_elixir == 8 and review.card_id is None
    assert runtime.handle_vision_output((first, second), (group,)) == pending_state
    confirmed = runtime.confirm_event(command(runtime, "resolve"), review.event_id, card_id="bomber")
    assert confirmed.estimated_elixir == 6
    records = audit.records(confirmed.session_id, confirmed.generation)
    assert [r.payload["predicted_card_id"] for r in records if r.record_type == "RawDetectionFact"] == [
        "goblins", "bomber",
    ]
    assert [r.payload["route"] for r in records if r.record_type == "DetectionDecisionFact"] == [
        "PENDING_REVIEW", "RECORD_ONLY",
    ]


def test_pending_named_group_points_to_verified_object_even_when_fragment_guesses_same_card(session):
    runtime, audit, _ = session
    fragment, _ = evidence(runtime, "a-fragment", "bomber")
    obj, group = evidence(runtime, "z-object", "bomber")
    group = replace(group, candidate_ids=("a-fragment", "z-object"), identity_candidate_id="z-object")
    pending_state = runtime.handle_vision_output((fragment, obj), (group,))
    assert [p.card_id for p in pending_state.recent_confirmed_plays] == ["bomber"]
    records = audit.records(pending_state.session_id, 1)
    assert [r.payload["route"] for r in records if r.record_type == "DetectionDecisionFact"] == [
        "RECORD_ONLY", "AUTO_ACCEPTED",
    ]


def test_finalized_candidate_captured_before_cutoff_is_kept_when_ingested_late(session, monkeypatch):
    runtime, audit, _ = session
    output, suggestion = evidence(runtime)
    monkeypatch.setattr(runtime, "_clock", lambda: START + runtime.rules.maximum_match_time_ns)
    snap = runtime.handle_vision_output((output,), (suggestion,))
    assert snap.match_status == "TIEBREAKER"
    assert snap.audit_revision == 3
    assert len(snap.recent_confirmed_plays) == 1


def test_frame_provenance_and_decision_causation_survive_separate_commits(session):
    import json
    from cr_elixir_tracker.persistence.assets import AssetReference

    runtime, audit, _ = session
    output, suggestion = evidence(runtime)
    runtime.handle_vision_output((output,))
    runtime.handle_vision_output((), (suggestion,))
    snap = runtime.get_snapshot()
    _, raw, decision = audit.records(snap.session_id, snap.generation)
    assert decision.causation_record_id == raw.record_id
    [asset] = audit.db.read_raw_asset_manifests()
    assert raw.payload["diagnostic_ref"] == "sha256:" + asset["content_hash"]
    source = json.loads(audit.assets.read_verified(AssetReference(
        asset["relative_path"], asset["content_hash"], asset["byte_length"], asset["media_type"],
    )))
    assert (source["frame_id"], source["candidate_id"], source["profile_id"]) == (
        "frame-1", "track-1", "offline",
    )
    assert source["captured_at_monotonic_ns"] == START
    assert "ASSET_METADATA_MISSING" not in audit.recovery().issue_codes
