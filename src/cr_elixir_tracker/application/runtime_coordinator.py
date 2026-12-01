"""Serial, audit-first runtime for the semi-automated desktop MVP."""

from dataclasses import dataclass, replace
from fractions import Fraction
from time import monotonic_ns
from uuid import uuid4, uuid5

from .manual_match_controller import calculate_match_snapshot
from .manual_match_snapshot import ManualMatchSnapshot, ManualPlaySnapshot
from .session_facts import (
    CaptureGapEndedFact, CaptureGapStartedFact, CommandCompletedFact, CommandIntentFact,
    SessionEndedFact, SessionStartedFact, WorkerFaultFact,
)
from cr_elixir_tracker.domain.clock_facts import ClockModelState
from cr_elixir_tracker.domain.confidence import ConfidencePolicy, DecisionContext, decide_detection
from cr_elixir_tracker.domain.ids import ActionId, DecisionId, DetectionId, EventId, SessionId
from cr_elixir_tracker.domain.timeline import TimelineFact, project_timeline
from cr_elixir_tracker.domain.timeline_facts import (
    DetectionDecisionFact, ManualEventAddedFact, RawDetectionFact, UserCorrectionFact,
    UserReviewActionFact,
)

_POLICY = "mvp-recognized-auto-v2"
_POLICY_EXPLICIT = _POLICY + ":explicit-card"
_POLICY_RECORD = _POLICY + ":record-only"


@dataclass(frozen=True, slots=True)
class CommandContext:
    session_id: SessionId
    generation: int
    expected_revision: int
    command_id: str


class RuntimeCoordinator:
    """Own one session and its committed projection on a single consumer thread.

    The audit port owns configuration freezing, encoding and SQLite. The live
    state advances only after a receipt covers the whole contiguous batch.
    """

    def __init__(self, audit, *, clock=monotonic_ns, recovery_detail=""):
        self.audit = audit
        self.cards = audit.cards
        self._enabled_ids = frozenset(card.card_id for card in self.cards.enabled_cards)
        self.rules = audit.rules
        self._clock = clock
        self._clock_model = None
        self._snapshot = ManualMatchSnapshot(audit_status="READY", audit_detail=recovery_detail)
        self._sequence = 0
        self._facts: tuple[TimelineFact, ...] = ()
        self._projection = None
        self._gaps: tuple[str, ...] = ()
        self._open_gap = None

    def get_snapshot(self) -> ManualMatchSnapshot:
        return self._snapshot

    def _fault(self, status, error):
        self._snapshot = replace(self._snapshot, audit_status=status, audit_detail=str(error),
                                 estimated_elixir=None)

    def _persist(self, operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except Exception as error:
            self._fault("PERSISTENCE_FAILED", error)
            raise RuntimeError(f"Persistence failed: {error}") from error

    def _scope(self, session_id, generation):
        if (session_id is None or session_id != self._snapshot.session_id
                or generation != self._snapshot.generation):
            raise ValueError("Wrong session or generation.")

    def _active(self):
        if self._snapshot.audit_status != "COMMITTED":
            raise ValueError("The audit session is unavailable.")
        if self._snapshot.match_status not in ("RUNNING", "TIEBREAKER"):
            raise ValueError("No active session.")

    def start_session(self, *, started_at_ns=None, capture=False) -> ManualMatchSnapshot:
        current = self._snapshot
        if current.match_status in ("RUNNING", "TIEBREAKER") or current.audit_status not in ("READY", "COMMITTED"):
            raise ValueError("Cannot begin another audit session.")
        now = self._clock() if started_at_ns is None else started_at_ns
        clock_model = ClockModelState.initial(now)
        session_id, generation = SessionId.new(), current.generation + 1
        start = SessionStartedFact(session_id, generation, 1, now, now, clock_model, 0,
                                   self.audit.bundle_ref, self.audit.config_refs)
        self._persist(self.audit.begin, session_id, generation)
        self._commit((start,))
        self._facts, self._projection, self._gaps = (), None, ()
        self._open_gap = None
        self._clock_model = clock_model
        self._snapshot = ManualMatchSnapshot(
            session_id=session_id, generation=generation, audit_status="COMMITTED",
            capture_status="STARTING" if capture else "MANUAL",
        )
        return self._project_committed(now)

    def refresh(self) -> ManualMatchSnapshot:
        if self._snapshot.match_status in ("RUNNING", "TIEBREAKER") and self._snapshot.audit_status == "COMMITTED":
            return self._publish(self._clock())
        return self._snapshot

    def _commit(self, facts, **command):
        try:
            watermark = self.audit.commit(facts, **command)
            if watermark != facts[-1].runtime_sequence:
                raise RuntimeError("Commit receipt did not acknowledge the expected contiguous sequence.")
        except Exception as error:
            self._fault("PERSISTENCE_FAILED", error)
            raise RuntimeError(f"Persistence failed: {error}") from error
        self._sequence = watermark

    def _publish(self, now):
        timed = replace(self._snapshot, audit_revision=self._sequence)
        plays = []
        for event in reversed(self._projection.view.effective_events):
            try:
                card = self.cards.get(event.card_id)
            except KeyError:
                name, cost = event.card_id, None
            else:
                name, cost = card.name, card.base_elixir_cost
            corrected = event.card_source_action_id is not None or event.time_source_action_id is not None
            status = ("CORRECTED" if corrected and event.acceptance_source != "MANUAL"
                      else event.acceptance_source)
            if event.acceptance_source == "MANUAL" and any(
                ref.record_type == "UserCorrectionFact" for ref in event.contributing_records
            ):
                status = "CORRECTED"
            plays.append(ManualPlaySnapshot(event.event_id, event.card_id, name, cost,
                                            event.effective_match_time_ns, status))
        explicit = {f.event_id for f in self._facts
                    if isinstance(f, DetectionDecisionFact) and f.policy_ref == _POLICY_EXPLICIT}
        pending = tuple(replace(p, card_id=None) if p.event_id in explicit else p
                        for p in self._projection.view.pending_reviews)
        self._snapshot = calculate_match_snapshot(
            replace(timed, recent_confirmed_plays=tuple(plays), pending_reviews=pending),
            self._projection, self.cards, self.rules, now, self._clock_model.project(now),
        )
        return self._snapshot

    def _project_committed(self, now, facts=()):
        self._facts += tuple(f for f in facts if isinstance(f, TimelineFact))
        try:
            projection = project_timeline(self._facts, self._sequence, clock_model=self._clock_model)
            if projection.diagnostics:
                raise RuntimeError("Committed facts could not be projected cleanly.")
            self._projection = projection
            return self._publish(now)
        except Exception as error:
            try:
                last_in_scope = (self._clock_model.segments[0].monotonic_anchor_ns
                                 + self.rules.maximum_match_time_ns - 1)
                result = self.audit.replay(self._snapshot.session_id, self._snapshot.generation,
                                           self._sequence, min(now, last_in_scope))
                if result.timeline.diagnostics:
                    raise RuntimeError("Audit Replay has unresolved timeline diagnostics.")
                self._facts = tuple(f for f in result.decoded_records if isinstance(f, TimelineFact))
                self._projection = result.timeline
                self._clock_model = result.clock_state
                return self._publish(now)
            except Exception as rebuild_error:
                self._fault("PROJECTION_FAILED", rebuild_error)
                raise RuntimeError(f"Committed Audit requires recovery: {rebuild_error}") from error

    def _identity(self, name):
        return uuid5(self._snapshot.session_id.value, f"{self._snapshot.generation}:{name}")

    def _vision_decision(self, raw, policy_ref, sequence, now):
        context = DecisionContext(
            DecisionId(self._identity("decision:" + str(raw.detection_id))),
            EventId(self._identity("event:" + str(raw.detection_id))),
            sequence, max(now, raw.emitted_monotonic_ns),
        )
        decision = decide_detection(raw, ConfidencePolicy(policy_ref, Fraction(0), Fraction(0)), context)
        route = {_POLICY_RECORD: "RECORD_ONLY", _POLICY_EXPLICIT: "PENDING_REVIEW"}.get(
            policy_ref, decision.route.value)
        return replace(decision, route=route)

    def handle_vision_output(self, outputs, suggestions=()) -> ManualMatchSnapshot:
        self._active()
        session, generation = self._snapshot.session_id, self._snapshot.generation
        now = self._clock()
        started = self._clock_model.segments[0].monotonic_anchor_ns
        cutoff = started + self.rules.maximum_match_time_ns
        if any(r.session_id != str(session) or r.generation != generation for r in outputs):
            raise ValueError("Wrong Vision session or generation.")
        by_id = {f.detection_id: f for f in self._facts if isinstance(f, RawDetectionFact)}
        decided = {f.detection_id for f in self._facts if isinstance(f, DetectionDecisionFact)}
        batch = []
        metadata = []
        for r in outputs:
            if r.lifecycle_outcome != "FINALIZED":
                continue
            detection = DetectionId(self._identity("detection:" + r.candidate_id))
            if detection in by_id:
                continue
            valid = started <= r.estimated_play_at_monotonic_ns < cutoff
            raw = RawDetectionFact(
                session, generation, self._sequence + len(batch) + 1, detection,
                r.estimated_play_at_monotonic_ns, r.emitted_at_monotonic_ns, r.predicted_card_id,
                Fraction(str(r.event_confidence)), Fraction(str(r.card_confidence)),
                Fraction(str(r.combined_confidence)), self.audit.config_refs["vision"], 0,
                structural_valid=valid,
            )
            by_id[detection] = raw
            metadata.append(r)
            batch.append(raw)

        for output, raw in zip(metadata, tuple(batch)):
            if output.insufficient_patch_quality:
                batch.append(self._vision_decision(raw, _POLICY_RECORD, self._sequence + len(batch) + 1, now))
                decided.add(raw.detection_id)

        for suggestion in suggestions:
            ids = tuple(DetectionId(self._identity("detection:" + c)) for c in suggestion.candidate_ids)
            if not ids or len(set(ids)) != len(ids) or any(i not in by_id for i in ids):
                raise ValueError("Vision suggestion is missing original detection evidence.")
            if any(i in decided for i in ids):
                if all(i in decided for i in ids):
                    continue
                raise ValueError("Vision suggestion overlaps an already decided group.")
            pairs = list(zip(suggestion.candidate_ids, ids))
            primary = min(pairs,
                          key=lambda pair: (by_id[pair[1]].estimated_play_monotonic_ns, pair[0]))[1]
            if suggestion.identity_candidate_id is not None:
                primary = dict(pairs).get(suggestion.identity_candidate_id)
                if primary is None or not suggestion.card_id or by_id[primary].predicted_card_id != suggestion.card_id:
                    raise ValueError("Named review must reference its matching raw object detection.")
            for detection in ids:
                raw = by_id[detection]
                recognized = (suggestion.card_id in self._enabled_ids and suggestion.card_id == raw.predicted_card_id
                              and (len(ids) == 1 or suggestion.identity_candidate_id is not None))
                policy_ref = _POLICY if recognized else _POLICY_EXPLICIT
                if detection != primary or not raw.structural_valid or suggestion.side != "TOP_RED":
                    policy_ref = _POLICY_RECORD
                batch.append(self._vision_decision(raw, policy_ref, self._sequence + len(batch) + 1, now))
                decided.add(detection)
        if batch:
            if metadata:
                refs = self._persist(self.audit.save_vision_evidence, metadata)
                for index, ref in enumerate(refs):
                    batch[index] = replace(batch[index], diagnostic_ref=ref)
            sequences = {key: raw.runtime_sequence for key, raw in by_id.items()}
            self._commit(tuple(batch), raw_sequences=sequences)
            return self._project_committed(now, batch)
        return self._snapshot

    def _command(self, token, payload, make_facts):
        self._scope(token.session_id, token.generation)
        if type(token.command_id) is not str or not token.command_id.strip():
            raise ValueError("A command ID is required.")
        # Consult durable evidence before rejecting an idempotent replay of an old revision.
        result = self._persist(self.audit.command_result, token.session_id, token.generation, token.command_id)
        if result is not None:
            if result["input"] != payload:
                raise ValueError("This command ID belongs to a different operation.")
            if self._snapshot.audit_status != "COMMITTED":
                raise ValueError("Recover the committed session before retrying.")
            return self._snapshot
        self._active()
        if type(token.expected_revision) is not int or token.expected_revision != self._sequence:
            raise ValueError("The command revision is stale.")
        now = self._clock()
        if self._clock_model.project(now) >= self.rules.maximum_match_time_ns:
            raise ValueError("The match is outside the configured rules.")
        seq = self._sequence + 1
        context = dict(session_id=token.session_id, generation=token.generation,
                       runtime_sequence=seq + 1, occurred_monotonic_ns=now,
                       action_id=ActionId(self._identity("action:" + token.command_id)),
                       action_config_ref=_POLICY, source_command_id=token.command_id)
        facts = make_facts(context)
        ids = tuple(uuid5(token.session_id.value, f"audit:{token.generation}:{f.runtime_sequence}")
                    for f in facts)
        correlation = self._identity("command:" + token.command_id)
        intent = CommandIntentFact(token.session_id, token.generation, seq, now, token.command_id,
                                   correlation, ids)
        completed = CommandCompletedFact(
            token.session_id, token.generation, seq + len(facts) + 1, now,
            token.command_id, correlation, ids, {"status": "accepted", "input": payload},
        )
        self._commit((intent, *facts, completed), command_id=token.command_id, correlation_id=correlation)
        return self._project_committed(now, facts)

    def _enabled_card(self, card_id):
        try:
            card = self.cards.get(card_id)
        except KeyError:
            raise ValueError("Unknown card ID.") from None
        if not card.enabled_for_mvp:
            raise ValueError("Card is not enabled for this MVP.")

    def _pending(self, event_id):
        for pending in self._snapshot.pending_reviews:
            if pending.event_id == event_id:
                return pending
        raise ValueError("The event is no longer pending review.")

    def confirm_event(self, token, event_id: EventId, *, card_id=None) -> ManualMatchSnapshot:
        def facts(context):
            item = self._pending(event_id)
            if card_id is None and item.card_id is None:
                raise ValueError("Select a card before confirming this suggestion.")
            if card_id is None:
                return (UserReviewActionFact(**context, event_id=event_id,
                                             decision_id=item.decision_id, confirmed=True),)
            self._enabled_card(card_id)
            correction = UserCorrectionFact(**context, event_id=event_id, replacement_card_id=card_id,
                                            corrected_match_time_ns=None)
            follow_up = {**context, "runtime_sequence": correction.runtime_sequence + 1,
                         "action_id": ActionId(self._identity("confirm:" + token.command_id))}
            return (correction, UserReviewActionFact(**follow_up, event_id=event_id,
                                                    decision_id=item.decision_id, confirmed=True))
        return self._command(token, {"action": "confirm", "event_id": str(event_id), "card_id": card_id}, facts)

    def reject_event(self, token, event_id: EventId) -> ManualMatchSnapshot:
        def facts(context):
            item = self._pending(event_id)
            return (UserReviewActionFact(**context, event_id=event_id,
                                         decision_id=item.decision_id, confirmed=False),)
        return self._command(token, {"action": "reject", "event_id": str(event_id)}, facts)

    def _match_time(self, context, chosen):
        now = self._clock_model.project(context["occurred_monotonic_ns"])
        if chosen is None:
            return now
        if type(chosen) is not int or not 0 <= chosen <= now:
            raise ValueError("Event time must be between match start and the current time.")
        return chosen

    def correct_event(self, token, event_id: EventId, *, card_id=None, match_time_ns=None) -> ManualMatchSnapshot:
        def facts(context):
            if not any(p.event_id == event_id for p in self._snapshot.recent_confirmed_plays):
                raise ValueError("Select a confirmed event.")
            if card_id is not None:
                self._enabled_card(card_id)
            if match_time_ns is not None:
                self._match_time(context, match_time_ns)
            return (UserCorrectionFact(**context, event_id=event_id, replacement_card_id=card_id,
                                       corrected_match_time_ns=match_time_ns),)
        return self._command(token, {"action": "correct", "event_id": str(event_id),
                                    "card_id": card_id, "match_time_ns": match_time_ns}, facts)

    def add_manual_event(self, token, card_id: str, *, match_time_ns=None) -> ManualMatchSnapshot:
        def facts(context):
            self._enabled_card(card_id)
            return (ManualEventAddedFact(**context, event_id=EventId(self._identity("manual:" + token.command_id)),
                                         card_id=card_id, effective_match_time_ns=self._match_time(context, match_time_ns)),)
        return self._command(token, {"action": "manual", "card_id": card_id, "match_time_ns": match_time_ns}, facts)

    def capture_gap_transition(self, transition, timestamp):
        self._active()
        snap = self._snapshot
        context = (snap.session_id, snap.generation, self._sequence + 1, timestamp)
        if transition == "START" and self._open_gap is None:
            gap = uuid4()
            self._commit((CaptureGapStartedFact(*context, gap, "capture_vision", "WINDOW_OCCLUDED"),))
            self._open_gap = gap
            self._gaps += (str(gap),)
            self._snapshot = replace(snap, incomplete_live_observation=True)
        elif transition == "END" and self._open_gap is not None:
            self._commit((CaptureGapEndedFact(*context, self._open_gap, "capture_vision"),))
            self._open_gap = None
            self._snapshot = replace(snap, capture_status="STARTING", capture_detail="")

    def capture_obstructed(self, detail):
        self._active()
        self._snapshot = replace(self._snapshot, capture_status="WINDOW_OCCLUDED", capture_detail=detail)

    def capture_live(self):
        self._active()
        self._snapshot = replace(self._snapshot, capture_status="LIVE", capture_detail="")

    def capture_stopped(self):
        if self._snapshot.capture_status not in ("FAILED", "MANUAL"):
            self._snapshot = replace(self._snapshot, capture_status="STOPPED")

    def capture_failed(self, reason, detail):
        self._active()
        if self._snapshot.capture_status == "FAILED":
            return self._snapshot
        session, generation = self._snapshot.session_id, self._snapshot.generation
        now = self._clock()
        facts = (WorkerFaultFact(session, generation, self._sequence + 1, now, uuid4(),
                                 "capture_vision", reason, False, None),)
        gap_id = self._open_gap or uuid4()
        if self._open_gap is None:
            facts += (CaptureGapStartedFact(session, generation, self._sequence + 2, now,
                                            gap_id, "capture_vision", reason),)
        self._commit(facts)
        if self._open_gap is None:
            self._open_gap = gap_id
            self._gaps += (str(gap_id),)
        self._snapshot = replace(self._snapshot, capture_status="FAILED", capture_detail=detail,
                                 incomplete_live_observation=True)
        return self._project_committed(now)

    def end_session(self, session_id, generation) -> ManualMatchSnapshot:
        self._scope(session_id, generation)
        if self._snapshot.match_status == "ENDED":
            return self._snapshot
        self._active()
        now, seq = self._clock(), self._sequence + 1
        end = SessionEndedFact(session_id, generation, seq, now, seq, not self._gaps,
                               len(self._gaps), seq, seq, 0, self.audit.config_refs)
        self._commit((end,))
        self._persist(self.audit.finish, end, self._gaps)
        snap = self._project_committed(now)
        self._snapshot = replace(snap, match_status="ENDED")
        return self._snapshot
