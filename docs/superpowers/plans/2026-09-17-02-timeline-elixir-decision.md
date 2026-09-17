# Timeline, Elixir, and Decision Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用不可变事实建立可重放 Effective Timeline、置信度决策和精确的 Elixir State Engine。

**Architecture:** 审计事实与 Projection 严格分离；所有用户修改通过新增事实表达。Timeline 完整 fold 后作为 Elixir Engine 的唯一出牌来源，Decision 与 Elixir 均为同步纯函数。

**Tech Stack:** Python 3.12、pytest、dataclasses、enum、fractions、hashlib/json

**Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Global Constraints

- `RawDetectionFact` 永远不被修改，也不与 `EffectivePlayEvent` 共用类型。
- 事实 append-only；Projection 可被后续事实逻辑覆盖。
- Fold 严格使用 `runtime_sequence` 处理事实，事件展示按 match time 和稳定 tie-break 排序。
- UI 和 Worker 不属于本计划。
- Elixir 使用整数时间与精确有理数，不读取系统时间。
- 未知 card 产生 `INCOMPLETE`；费用不足继续计算并产生 `INCONSISTENT`。
- MVP 使用完整重算，不实现增量缓存。

---

### Task 1: Immutable Timeline Facts and Lineage

**Files:**
- Create: `src/cr_elixir_tracker/domain/timeline_facts.py`
- Test: `tests/unit/domain/test_timeline_facts.py`

**Interfaces:**
- Consumes: typed IDs from Plan 01 and integer timestamps.
- Produces: `RawDetectionFact`, `DetectionDecisionFact`, `UserReviewActionFact`, `UserCorrectionFact`, `ManualEventAddedFact`, `EventWithdrawalFact`, `EventRestoredFact`, `UserActionRevertedFact`.

- [ ] **Step 1: Write the failing test**

```python
from dataclasses import FrozenInstanceError
import pytest
from cr_elixir_tracker.domain.timeline_facts import RawDetectionFact

def test_raw_detection_is_immutable(raw_detection):
    assert raw_detection.predicted_card_id == "fireball"
    with pytest.raises(FrozenInstanceError):
        raw_detection.predicted_card_id = "knight"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_timeline_facts.py -v`  
Expected: FAIL because `timeline_facts` is missing.

- [ ] **Step 3: Write minimal implementation**

Create separate frozen, slotted dataclasses without `BaseFact`. Every fact carries its own exact required fields: IDs, session/generation, `runtime_sequence`, relevant monotonic/match time, source linkage and config ref. Validate confidence fields in `[0,1]`. `UserCorrectionFact` carries optional replacement card and/or effective time plus `action_id`; `UserActionRevertedFact` carries `target_action_id`; manual event has an `event_id` but no fake detection ID.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_timeline_facts.py -v && python -m pytest -q`  
Expected: PASS, including construction validation and no shared fact base-class assertion.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/timeline_facts.py tests/unit/domain/test_timeline_facts.py
git commit -m "feat: define append-only timeline facts"
```

### Task 2: Confidence Decision Policy

**Files:**
- Create: `src/cr_elixir_tracker/domain/confidence.py`
- Test: `tests/unit/domain/test_confidence.py`

**Interfaces:**
- Consumes: `decide_detection(raw: RawDetectionFact, policy: ConfidencePolicy) -> DetectionDecisionFact`.
- Produces: `DecisionRoute.AUTO_ACCEPTED`, `PENDING_REVIEW`, `RECORD_ONLY`; threshold/config reference preserved in decision.

- [ ] **Step 1: Write the failing test**

```python
import pytest
from cr_elixir_tracker.domain.confidence import ConfidencePolicy, DecisionRoute, decide_detection

@pytest.mark.parametrize(("score", "route"), [
    (0.90, DecisionRoute.AUTO_ACCEPTED),
    (0.60, DecisionRoute.PENDING_REVIEW),
    (0.59, DecisionRoute.RECORD_ONLY),
])
def test_decision_boundaries(raw_detection_factory, score, route):
    raw = raw_detection_factory(combined_confidence=score)
    result = decide_detection(raw, ConfidencePolicy("policy-v1", 0.90, 0.60))
    assert result.route is route
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_confidence.py -v`  
Expected: FAIL with missing `confidence` module.

- [ ] **Step 3: Write minimal implementation**

Implement frozen `ConfidencePolicy(policy_ref, auto_accept_threshold, review_threshold)` with threshold ordering validation. `decide_detection` preserves event/card/combined scores and policy ref. A detection with `predicted_card_id is None` can be `PENDING_REVIEW` or `RECORD_ONLY` but never `AUTO_ACCEPTED`, regardless of combined score.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_confidence.py -v && python -m pytest -q`  
Expected: PASS for both thresholds, just-below values, missing card and invalid policy tests.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/confidence.py tests/unit/domain/test_confidence.py
git commit -m "feat: classify detections by configured confidence"
```

### Task 3: Initial Timeline Fold and Effective Events

**Files:**
- Create: `src/cr_elixir_tracker/domain/timeline.py`
- Test: `tests/unit/domain/test_timeline_projection.py`

**Interfaces:**
- Consumes: `project_timeline(records: Sequence[TimelineFact], cutoff_runtime_sequence: int) -> TimelineProjection`.
- Produces: immutable `EffectivePlayEvent`, `PendingReviewItem`, `TimelineView`, and `TimelineProjection` with revision, hash inputs and lineage. `TimelineProjection.view` is the read-only query surface consumed by Application.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.domain.timeline import project_timeline

def test_only_auto_accepted_detection_enters_effective_timeline(auto_accept_records):
    projection = project_timeline(auto_accept_records, cutoff_runtime_sequence=2)
    assert [(e.card_id, e.source) for e in projection.effective_events] == [
        ("knight", "AUTO_DETECTION")]
    assert projection.effective_events[0].detection_id == auto_accept_records[0].detection_id
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_timeline_projection.py -v`  
Expected: FAIL with missing `timeline` module.

- [ ] **Step 3: Write minimal implementation**

Fold records sorted by `runtime_sequence`, reject duplicate sequences and mismatched session/generation, ignore records beyond cutoff, and require a decision to reference an existing detection. Auto-accepted decisions create a distinct EffectivePlayEvent. Pending and record-only decisions populate their own projection collections. Sort effective events by `(effective_match_time_ns, activation_runtime_sequence, str(event_id))`. Build `TimelineView(effective_events, pending_reviews, recent_statuses, revision, timeline_hash)` from the same fold without exposing mutable indexes.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_timeline_projection.py -v && python -m pytest -q`  
Expected: PASS for auto/pending/record-only, cutoff and same-time ordering tests.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/timeline.py tests/unit/domain/test_timeline_projection.py
git commit -m "feat: project effective timeline from detections"
```

### Task 4: Review, Correction, Manual Add, Withdrawal, Restore, and Revert

**Files:**
- Modify: `src/cr_elixir_tracker/domain/timeline.py`
- Test: `tests/unit/domain/test_timeline_user_actions.py`

**Interfaces:**
- Consumes: all user-action fact types from `timeline_facts.py`.
- Produces: latest effective field provenance and deterministic action status from `project_timeline`.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.domain.timeline import project_timeline

def test_reverting_latest_correction_restores_prior_card(correction_record_chain):
    projection = project_timeline(correction_record_chain,
                                  cutoff_runtime_sequence=correction_record_chain[-1].runtime_sequence)
    event = projection.effective_events[0]
    assert event.card_id == "knight"
    assert event.card_source_action_id == correction_record_chain[2].action_id
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_timeline_user_actions.py -v`  
Expected: FAIL because corrections and reverts are not folded.

- [ ] **Step 3: Write minimal implementation**

First determine reverted action IDs from active `UserActionRevertedFact` records, including a revert-of-revert restoring the target action. Then fold non-reverted actions in sequence. Confirmation activates pending events; rejection does not. Corrections update projected card/time while retaining raw lineage. Manual adds create the same EffectivePlayEvent type with source `MANUAL`. Withdrawal suppresses the event; restore reactivates its most recent non-reverted values. Invalid references produce projection diagnostics without mutating facts.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_timeline_user_actions.py -v && python -m pytest -q`  
Expected: PASS for multiple corrections, revert, revert-of-revert, manual event, withdraw/restore and invalid target diagnostics.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/timeline.py tests/unit/domain/test_timeline_user_actions.py
git commit -m "feat: fold user actions into effective timeline"
```

### Task 5: Timeline Revision and Canonical Hash

**Files:**
- Modify: `src/cr_elixir_tracker/domain/timeline.py`
- Test: `tests/unit/domain/test_timeline_hash.py`

**Interfaces:**
- Consumes: canonical Effective Timeline fields.
- Produces: `canonical_timeline_hash(events: Sequence[EffectivePlayEvent]) -> str`; projection revision increases only on effective change.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.domain.timeline import canonical_timeline_hash, project_timeline

def test_rejected_fact_does_not_change_effective_revision_or_hash(base_records, rejected_record):
    before = project_timeline(base_records, base_records[-1].runtime_sequence)
    after = project_timeline([*base_records, rejected_record], rejected_record.runtime_sequence)
    assert after.revision == before.revision
    assert canonical_timeline_hash(after.effective_events) == before.timeline_hash
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_timeline_hash.py -v`  
Expected: FAIL because canonical hash/revision semantics are absent.

- [ ] **Step 3: Write minimal implementation**

Serialize only effective semantic fields with `schema_version=1`, decimal integer times, stable IDs, source and lineage; hash sorted compact UTF-8 JSON using SHA-256. During fold compare canonical effective state after each activating action, incrementing revision only when it changes. Rejected, duplicate-idempotent and diagnostic-only facts leave revision unchanged.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_timeline_hash.py tests/unit/domain/test_timeline_projection.py -v && python -m pytest -q`  
Expected: PASS and stable hashes across input container ordering when runtime sequence is unchanged.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/timeline.py tests/unit/domain/test_timeline_hash.py
git commit -m "feat: version effective timeline revisions"
```

### Task 6: Elixir Regeneration, Phase Boundaries, and Cap

**Files:**
- Create: `src/cr_elixir_tracker/domain/elixir.py`
- Test: `tests/unit/domain/test_elixir_regeneration.py`

**Interfaces:**
- Consumes: `calculate_elixir(events, rules, cards, query_match_time_ns, trace=False) -> ElixirCalculationResult`.
- Produces: exact `raw_estimated_elixir`, clamped `physical_display_elixir`, phase, rate, status and optional trace.

- [ ] **Step 1: Write the failing test**

```python
from fractions import Fraction
from cr_elixir_tracker.domain.elixir import ConsistencyStatus, calculate_elixir

def test_regeneration_integrates_across_phase_boundary(empty_timeline, two_phase_rules, cards):
    result = calculate_elixir(empty_timeline, two_phase_rules, cards,
                              query_match_time_ns=15_000)
    assert result.raw_estimated_elixir == Fraction(8, 1)
    assert result.physical_display_elixir == Fraction(8, 1)
    assert result.consistency_status is ConsistencyStatus.CONSISTENT
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_elixir_regeneration.py -v`  
Expected: FAIL with missing `elixir` module.

- [ ] **Step 3: Write minimal implementation**

Walk from match time zero through every phase boundary and event up to query time. Accrue via RationalRate, cap after each interval at maximum, then subtract event cost. Resolve phase from rules and preserve exact Fraction values. Reject negative query time and events after query. `CalculationTraceEntry` is returned only when `trace=True` and is not a fact.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_elixir_regeneration.py -v && python -m pytest -q`  
Expected: PASS for initial value, phase boundary, cap dwell and same-time ordered events.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/elixir.py tests/unit/domain/test_elixir_regeneration.py
git commit -m "feat: calculate exact phase-aware elixir"
```

### Task 7: Elixir Diagnostics and Reliability Status

**Files:**
- Modify: `src/cr_elixir_tracker/domain/elixir.py`
- Test: `tests/unit/domain/test_elixir_diagnostics.py`

**Interfaces:**
- Consumes: Effective events including impossible cost or unknown card.
- Produces: `ElixirDiagnostic`, `ConsistencyStatus.CONSISTENT|INCONSISTENT|INCOMPLETE`, `is_complete`.

- [ ] **Step 1: Write the failing test**

```python
from fractions import Fraction
from cr_elixir_tracker.domain.elixir import ConsistencyStatus, calculate_elixir

def test_insufficient_elixir_keeps_raw_negative_and_marks_inconsistent(expensive_event, rules, cards):
    result = calculate_elixir((expensive_event,), rules, cards, expensive_event.effective_match_time_ns)
    assert result.raw_estimated_elixir == Fraction(-3, 1)
    assert result.physical_display_elixir == Fraction(0, 1)
    assert result.consistency_status is ConsistencyStatus.INCONSISTENT
    assert result.diagnostics[0].code == "INSUFFICIENT_ELIXIR_BEFORE_EVENT"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_elixir_diagnostics.py -v`  
Expected: FAIL because reliability diagnostics are absent.

- [ ] **Step 3: Write minimal implementation**

Before each subtraction compare raw available with cost; append non-fatal insufficient diagnostic and continue raw arithmetic. Clamp only display value. Catch missing catalog IDs as fatal `UNKNOWN_CARD_ID`, set `is_complete=False` and `INCOMPLETE`, preserve trace up to the failure and do not pretend the unknown cost is zero. Define precedence `INCOMPLETE > INCONSISTENT > CONSISTENT`.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_elixir_diagnostics.py tests/unit/domain/test_elixir_regeneration.py -v && python -m pytest -q`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/elixir.py tests/unit/domain/test_elixir_diagnostics.py
git commit -m "feat: expose elixir consistency diagnostics"
```

### Task 8: Golden Audit-to-Timeline-to-Elixir Contract

**Files:**
- Create: `tests/golden/domain/corrected-match.json`
- Create: `tests/golden/test_domain_replay.py`
- Modify: `src/cr_elixir_tracker/domain/serialization.py`

**Interfaces:**
- Consumes: a fixed sequence of timeline facts plus frozen cards/rules and query time.
- Produces: exact Timeline revision/hash, effective events and Elixir result suitable for downstream Audit Replay.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.domain.serialization import load_domain_golden
from cr_elixir_tracker.domain.timeline import project_timeline
from cr_elixir_tracker.domain.elixir import calculate_elixir

def test_corrected_match_golden_contract():
    case = load_domain_golden("tests/golden/domain/corrected-match.json")
    timeline = project_timeline(case.records, case.cutoff_runtime_sequence)
    result = calculate_elixir(timeline.effective_events, case.rules, case.cards, case.query_time_ns)
    assert timeline.timeline_hash == case.expected_timeline_hash
    assert str(result.raw_estimated_elixir) == case.expected_raw_elixir
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/golden/test_domain_replay.py -v`  
Expected: FAIL because golden loader and fixture are absent.

- [ ] **Step 3: Write minimal implementation**

Add explicit schema-1 loaders for every timeline fact; reject unknown fact types. The fixture must contain one auto accept, one pending confirmation, two corrections to one event, a revert of the latest correction, one manual add, one withdrawal/restore and one rejected detection. Store exact expected effective order, lineage, revision, hash, raw/display elixir and reliability status.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/golden/test_domain_replay.py -v && python -m pytest -q`  
Expected: all tests PASS and a second replay produces the same hash/result.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/serialization.py tests/golden/domain tests/golden/test_domain_replay.py
git commit -m "test: freeze corrected timeline and elixir replay"
```
