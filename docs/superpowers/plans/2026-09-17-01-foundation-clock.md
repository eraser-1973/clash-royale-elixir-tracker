# Foundation and Clock Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建立可测试的 Python 工程基础、版本化配置值对象，以及整数时间、可序列化、单调不倒退的 Clock/Time Synchronizer。

**Architecture:** 本计划只创建 Domain 与 Config 基础，不接触 Vision、Qt、SQLite 或 Worker。Clock 是纯值模型；OCR Observation 经 Acquisition/Tracking 策略产生新 Clock state，所有算法均可由固定输入重放。

**Tech Stack:** Python 3.12、pytest、标准库 dataclasses/enum/fractions/hashlib/json、PyYAML（仅配置加载）

**Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Global Constraints

- 目标平台 Windows，Python 最低版本 3.12。
- 核心时间一律使用整数纳秒，核心映射不得使用 float。
- Domain 不导入 PySide6、OpenCV、MSS、SQLite 或 Application。
- 配置必须具有 schema version、canonical content hash 和显式验证。
- `GameRuleSet` 不得包含 Session 的 `started_at_monotonic_ns`。
- MVP 只实现 `CONTINUOUS_RATE`，不实现离散 tick。
- 不创建 Vision、UI、Persistence 或 Worker 实现。

---

### Task 1: Python Package Skeleton and Typed Identifiers

**Files:**
- Create: `pyproject.toml`
- Create: `src/cr_elixir_tracker/__init__.py`
- Create: `src/cr_elixir_tracker/domain/__init__.py`
- Create: `src/cr_elixir_tracker/domain/ids.py`
- Test: `tests/unit/domain/test_ids.py`

**Interfaces:**
- Consumes: UUID strings supplied by callers.
- Produces: `SessionId`, `DetectionId`, `DecisionId`, `EventId`, `ActionId`, `ClockObservationId`, `ClockDecisionId`; each exposes `parse(text: str)` and `new()`.

- [ ] **Step 1: Write the failing test**

```python
import pytest
from cr_elixir_tracker.domain.ids import SessionId

def test_typed_id_round_trips_and_rejects_wrong_type():
    session_id = SessionId.parse("2f1d8bb7-6fc1-44f5-a438-f6d3078f6818")
    assert str(session_id) == "2f1d8bb7-6fc1-44f5-a438-f6d3078f6818"
    with pytest.raises(ValueError, match="valid UUID"):
        SessionId.parse("match-one")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_ids.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'cr_elixir_tracker'`.

- [ ] **Step 3: Write minimal implementation**

Configure `pyproject.toml` with setuptools `src` layout, Python `>=3.12`, runtime dependency `PyYAML>=6.0,<7`, development dependency `pytest>=8.3,<9`, and pytest test path. Implement each ID as a separate frozen dataclass, using the same validated constructor pattern without a common BaseId hierarchy:

```python
from dataclasses import dataclass
from uuid import UUID, uuid4

@dataclass(frozen=True, slots=True)
class SessionId:
    value: UUID

    @classmethod
    def parse(cls, text: str) -> "SessionId":
        try:
            return cls(UUID(text))
        except (ValueError, AttributeError) as exc:
            raise ValueError("SessionId must be a valid UUID") from exc

    @classmethod
    def new(cls) -> "SessionId":
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)
```

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_ids.py -v`  
Expected: PASS. Then run `python -m pytest -q`; expected: all collected tests PASS.

- [ ] **Step 5: Commit**

```bash
git init
git add pyproject.toml src/cr_elixir_tracker tests/unit/domain/test_ids.py
git commit -m "build: establish typed domain foundation"
```

### Task 2: Integer Time and Exact Rational Values

**Files:**
- Create: `src/cr_elixir_tracker/domain/time_values.py`
- Test: `tests/unit/domain/test_time_values.py`

**Interfaces:**
- Consumes: integer nanoseconds and rational numerator/denominator.
- Produces: `Nanoseconds`, `MonotonicNs`, `MatchTimeNs`, `RationalRate`, `RationalAmount`; `RationalRate.accrue(elapsed_ns: int) -> RationalAmount`.

- [ ] **Step 1: Write the failing test**

```python
from fractions import Fraction
import pytest
from cr_elixir_tracker.domain.time_values import RationalRate

def test_rate_accrues_without_float_drift():
    rate = RationalRate(units_numerator=1, nanoseconds_denominator=2_800_000_000)
    assert rate.accrue(8_400_000_000).value == Fraction(3, 1)

def test_rate_rejects_non_positive_denominator():
    with pytest.raises(ValueError, match="positive"):
        RationalRate(1, 0)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_time_values.py -v`  
Expected: FAIL with missing `time_values` module.

- [ ] **Step 3: Write minimal implementation**

```python
from dataclasses import dataclass
from fractions import Fraction

Nanoseconds = int
MonotonicNs = int
MatchTimeNs = int

@dataclass(frozen=True, slots=True)
class RationalAmount:
    value: Fraction

@dataclass(frozen=True, slots=True)
class RationalRate:
    units_numerator: int
    nanoseconds_denominator: int

    def __post_init__(self) -> None:
        if self.nanoseconds_denominator <= 0:
            raise ValueError("nanoseconds_denominator must be positive")

    def accrue(self, elapsed_ns: int) -> RationalAmount:
        if elapsed_ns < 0:
            raise ValueError("elapsed_ns must be non-negative")
        return RationalAmount(Fraction(self.units_numerator * elapsed_ns,
                                       self.nanoseconds_denominator))
```

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_time_values.py -v && python -m pytest -q`  
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/time_values.py tests/unit/domain/test_time_values.py
git commit -m "feat: add exact domain time values"
```

### Task 3: Card Catalog, Game Rules, and Configuration Hashes

**Files:**
- Create: `src/cr_elixir_tracker/domain/cards.py`
- Create: `src/cr_elixir_tracker/domain/rules.py`
- Create: `src/cr_elixir_tracker/config/__init__.py`
- Create: `src/cr_elixir_tracker/config/validation.py`
- Create: `src/cr_elixir_tracker/config/loader.py`
- Create: `configs/cards.example.yaml`
- Create: `configs/standard-1v1-friendly.example.yaml`
- Test: `tests/unit/config/test_domain_config.py`

**Interfaces:**
- Consumes: YAML mappings with `schema_version` and card/rule data.
- Produces: `CardCatalog.get(card_id: str) -> CardDefinition`, `GameRuleSet.phase_at(match_time_ns: int) -> MatchPhase`, `load_versioned_yaml(path: Path) -> VersionedConfig`.

- [ ] **Step 1: Write the failing test**

```python
from fractions import Fraction
from cr_elixir_tracker.domain.cards import CardCatalog, CardDefinition, CardType
from cr_elixir_tracker.domain.rules import GameRuleSet, MatchPhase, RegenerationModel
from cr_elixir_tracker.domain.time_values import RationalRate

def test_rules_are_session_agnostic_and_catalog_resolves_cost():
    cards = CardCatalog((CardDefinition("knight", "Knight", 3, CardType.TROOP, True),))
    rules = GameRuleSet("rules-v1", 5, 10,
        (MatchPhase("normal", 0, 10_000, RationalRate(1, 2_800)),),
        10_000, RegenerationModel.CONTINUOUS_RATE)
    assert cards.get("knight").base_elixir_cost == 3
    assert rules.phase_at(9_999).rate.accrue(2_800).value == Fraction(1, 1)
    assert not hasattr(rules, "match_start_time_ns")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/config/test_domain_config.py -v`  
Expected: FAIL with missing `cards` or `rules` module.

- [ ] **Step 3: Write minimal implementation**

Define frozen `CardDefinition(card_id, name, base_elixir_cost, card_type, enabled_for_mvp, recognition_strategy="template")`, `CardCatalog`, contiguous half-open `MatchPhase`, `RegenerationModel.CONTINUOUS_RATE`, and frozen `GameRuleSet`. Validation must reject duplicate card IDs, absent costs, non-eight-card enabled MVP configs, phase gaps/overlaps, invalid maxima, and non-continuous model. Canonical hashing uses sorted compact JSON:

```python
def canonical_hash(mapping: dict[str, object]) -> str:
    payload = json.dumps(mapping, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
```

The two example YAML files contain exactly eight enabled sample IDs (`card_01` through `card_08`) and one contiguous standard-rule phase fixture with clearly marked configuration values, not asserted live-game facts.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/config/test_domain_config.py -v && python -m pytest -q`  
Expected: PASS, including parameterized rejection tests for duplicate IDs and phase gaps.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/cards.py src/cr_elixir_tracker/domain/rules.py src/cr_elixir_tracker/config configs tests/unit/config
git commit -m "feat: define versioned card and rule configuration"
```

### Task 4: Piecewise Clock Model and Monotonic Projection

**Files:**
- Create: `src/cr_elixir_tracker/domain/clock_facts.py`
- Create: `src/cr_elixir_tracker/domain/clock.py`
- Test: `tests/unit/domain/test_clock_model.py`

**Interfaces:**
- Consumes: `ClockSegment(monotonic_anchor_ns, match_anchor_ns, rate_numerator, rate_denominator)`.
- Produces: `ClockModelState.project(monotonic_ns: int) -> int`, `ClockModelState.append_continuous_segment(update_ns: int, rate_numerator: int, rate_denominator: int) -> ClockModelState`.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.domain.clock_facts import ClockModelState, ClockSegment

def test_new_segment_is_continuous_and_projection_never_decreases():
    model = ClockModelState.initial(1_000)
    slewed = model.append_continuous_segment(2_000, 1, 2)
    assert model.project(2_000) == slewed.project(2_000) == 1_000
    projected = [slewed.project(value) for value in range(1_000, 3_001, 100)]
    assert projected == sorted(projected)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_clock_model.py -v`  
Expected: FAIL because `ClockSegment` is undefined.

- [ ] **Step 3: Write minimal implementation**

Implement half-open ordered segments. `initial(started_at_monotonic_ns)` maps the start to match time zero at rate 1/1. Projection uses integer floor division and rejects times before the first anchor. `append_continuous_segment` computes `match_anchor_ns=self.project(update_ns)`, validates positive numerator/denominator and refuses rates that can make time decrease. `ClockModelState` and `ClockSegment` are defined only in `clock_facts.py`; `clock.py` contains synchronization functions and imports those values.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_clock_model.py -v && python -m pytest -q`  
Expected: PASS, including boundary tests at every segment anchor.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/clock.py src/cr_elixir_tracker/domain/clock_facts.py tests/unit/domain/test_clock_model.py
git commit -m "feat: add monotonic piecewise clock model"
```

### Task 5: OCR Observation Intervals and Residuals

**Files:**
- Modify: `src/cr_elixir_tracker/domain/clock_facts.py`
- Modify: `src/cr_elixir_tracker/domain/clock.py`
- Test: `tests/unit/domain/test_ocr_intervals.py`

**Interfaces:**
- Consumes: `OcrObservationFact` with captured time, displayed seconds, phase hint and confidence.
- Produces: `ObservedMatchInterval(start_ns: int, end_ns: int)` and `interval_residual(predicted_match_ns: int, interval: ObservedMatchInterval) -> int`.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.domain.clock import ObservedMatchInterval, interval_residual

def test_interval_residual_is_zero_inside_and_signed_outside():
    interval = ObservedMatchInterval(10_000, 11_000)
    assert interval_residual(10_500, interval) == 0
    assert interval_residual(9_800, interval) == 200
    assert interval_residual(11_300, interval) == -300
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_ocr_intervals.py -v`  
Expected: FAIL with missing `ObservedMatchInterval`.

- [ ] **Step 3: Write minimal implementation**

```python
@dataclass(frozen=True, slots=True)
class ObservedMatchInterval:
    start_ns: int
    end_ns: int

    def __post_init__(self) -> None:
        if self.end_ns <= self.start_ns:
            raise ValueError("observed interval must be non-empty")

def interval_residual(predicted_match_ns: int, interval: ObservedMatchInterval) -> int:
    if predicted_match_ns < interval.start_ns:
        return interval.start_ns - predicted_match_ns
    if predicted_match_ns >= interval.end_ns:
        return interval.end_ns - predicted_match_ns
    return 0
```

Add frozen `OcrObservationFact` and `TimeSyncDecisionFact`; keep displayed-timer-to-interval conversion in a pure function parameterized by the rule/timer convention so integer-second OCR never becomes a point timestamp.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_ocr_intervals.py -v && python -m pytest -q`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/clock.py src/cr_elixir_tracker/domain/clock_facts.py tests/unit/domain/test_ocr_intervals.py
git commit -m "feat: model OCR time as observed intervals"
```

### Task 6: Acquisition, Tracking, Stale Filtering, and Slew

**Files:**
- Modify: `src/cr_elixir_tracker/domain/clock.py`
- Create: `src/cr_elixir_tracker/config/sync.py`
- Test: `tests/unit/domain/test_time_synchronizer.py`

**Interfaces:**
- Consumes: `TimeSynchronizer.observe(model: ClockModelState, state: SyncState, observation: OcrObservationFact, config: TimeSyncConfig) -> TimeSyncOutcome`.
- Produces: `TimeSyncOutcome(decision, resulting_clock_state, sync_state)` with `ACCEPT`, `ACCEPT_WITH_LIMIT`, `REJECT_*`; `SyncHealth` states.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.domain.clock import SyncHealth, TimeSynchronizer

def test_late_observation_is_audited_but_cannot_change_clock(sync_fixture):
    synchronizer, model, state, newer, older, config = sync_fixture
    accepted = synchronizer.observe(model, state, newer, config)
    stale = synchronizer.observe(accepted.resulting_clock_state,
                                 accepted.sync_state, older, config)
    assert stale.decision.reason == "REJECT_STALE_OBSERVATION"
    assert stale.resulting_clock_state == accepted.resulting_clock_state
    assert stale.sync_state.health in {SyncHealth.ACQUIRING, SyncHealth.SYNCED}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/domain/test_time_synchronizer.py -v`  
Expected: FAIL because `TimeSynchronizer` is undefined.

- [ ] **Step 3: Write minimal implementation**

Implement immutable `TimeSyncConfig` with separate acquisition/tracking residual limits, confidence floor, consensus count, residual spread, deadband, hard outlier, max correction and slew duration. `SyncState` stores health, consensus observations, `last_accepted_observation_capture_time`, `last_clock_update_monotonic_ns`, revision and last success. The algorithm must:

1. reject malformed, low-confidence, phase-inconsistent and stale observations with explicit reason;
2. accumulate acquisition consensus before changing the model;
3. clamp correction magnitude for `ACCEPT_WITH_LIMIT`;
4. create a continuous segment whose integer rate converges over configured slew duration;
5. forbid rate `<=0` and verify `project(update_ns+1) >= project(update_ns)`;
6. use tracking thresholds after stability count is met;
7. increment clock revision only when the mapping changes.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/domain/test_time_synchronizer.py -v && python -m pytest -q`  
Expected: PASS for positive/negative correction, single outlier, consensus acquisition, OCR disappearance and stale arrival tests.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/clock.py src/cr_elixir_tracker/config/sync.py tests/unit/domain/test_time_synchronizer.py
git commit -m "feat: add replayable OCR clock synchronization"
```

### Task 7: Clock Serialization, Canonical Hash, and Golden Fixture

**Files:**
- Create: `src/cr_elixir_tracker/domain/serialization.py`
- Create: `tests/golden/clock/acquisition-to-tracking.json`
- Test: `tests/golden/test_clock_replay.py`
- Modify: `tests/unit/domain/test_clock_model.py`

**Interfaces:**
- Consumes: `ClockModelState`, `SyncState`, and a recorded sequence of OCR observations.
- Produces: `clock_state_to_dict(state) -> dict[str, object]`, `clock_state_from_dict(data) -> ClockModelState`, `canonical_clock_hash(state) -> str`.

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
from cr_elixir_tracker.domain.serialization import (
    canonical_clock_hash, clock_state_from_dict, clock_state_to_dict)

def test_clock_state_round_trip_has_stable_hash():
    fixture = json.loads(Path("tests/golden/clock/acquisition-to-tracking.json").read_text())
    state = clock_state_from_dict(fixture["resulting_clock_state"])
    assert clock_state_from_dict(clock_state_to_dict(state)) == state
    assert canonical_clock_hash(state) == fixture["clock_hash"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/golden/test_clock_replay.py -v`  
Expected: FAIL with missing `domain.serialization`.

- [ ] **Step 3: Write minimal implementation**

Use explicit dictionaries with `schema_version: 1`, ordered segment arrays and decimal integers; reject unknown versions and missing fields. Hash UTF-8 sorted compact JSON with SHA-256. Generate the checked-in golden fixture from a fixed start, three acquisition observations and two tracking observations; include every resulting clock revision and the final hash. Replay asserts the stored resulting states directly rather than reinterpreting them with a future synchronizer.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/golden/test_clock_replay.py tests/unit/domain -v && python -m pytest -q`  
Expected: all tests PASS; repeated serialization yields byte-identical canonical JSON.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/domain/serialization.py tests/golden/clock tests/golden/test_clock_replay.py tests/unit/domain/test_clock_model.py
git commit -m "test: lock clock state replay contract"
```

### Task 8: Architectural Import Boundary Guard

**Files:**
- Create: `tools/architecture/check_imports.py`
- Create: `tests/architecture/test_import_boundaries.py`
- Modify: `pyproject.toml`

**Interfaces:**
- Consumes: `check_import_boundaries(source_root: Path, rules: Mapping[str, set[str]]) -> tuple[ImportViolation, ...]`.
- Produces: deterministic AST-based violations for forbidden package dependencies; pytest marker/config for architecture tests.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from tools.architecture.check_imports import check_import_boundaries

def test_domain_cannot_import_ui_or_infrastructure(tmp_path: Path):
    module = tmp_path / "cr_elixir_tracker" / "domain" / "bad.py"
    module.parent.mkdir(parents=True)
    module.write_text("import PySide6\nfrom cr_elixir_tracker.persistence import audit\n", encoding="utf-8")
    violations = check_import_boundaries(tmp_path, {
        "cr_elixir_tracker.domain": {"PySide6", "cv2", "mss", "sqlite3",
                                     "cr_elixir_tracker.persistence",
                                     "cr_elixir_tracker.application"}})
    assert [v.imported_name for v in violations] == [
        "PySide6", "cr_elixir_tracker.persistence"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/architecture/test_import_boundaries.py::test_domain_cannot_import_ui_or_infrastructure -v`  
Expected: FAIL with missing `tools.architecture.check_imports`.

- [ ] **Step 3: Write minimal implementation**

Parse every Python file with `ast`, derive its dotted module from `source_root`, and compare every absolute `import`/`from` target to exact or prefix-forbidden names. Configure rules for: Domain excluding Application/Persistence/UI/Vision/cv2/mss/sqlite3/PySide6; Vision excluding Application/Workers/Persistence/UI/Qt/SQLite; Application excluding concrete Workers/Windows/UI/Evaluation; UI excluding concrete MSS/SQLite/Vision Worker; runtime excluding Evaluation; Evaluation excluding UI/PySide6. Run the guard against the real `src` tree as a second test so future plans inherit enforcement.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/architecture/test_import_boundaries.py -v && python -m pytest -q`  
Expected: PASS for the synthetic violation and current source tree.

- [ ] **Step 5: Commit**

```bash
git add tools/architecture/check_imports.py tests/architecture/test_import_boundaries.py pyproject.toml
git commit -m "test: enforce module dependency direction"
```
