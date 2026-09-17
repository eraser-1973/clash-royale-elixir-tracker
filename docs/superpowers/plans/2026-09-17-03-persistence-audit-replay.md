# Persistence, Audit, and Replay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建立 SQLite append-only 权威审计库、版本化 codec、恢复检查和按历史 cutoff 精确重建的 Audit-only Replay。

**Architecture:** Domain/Application payload 保持普通不可变对象，由显式注册 codec 包装进 AuditRecord envelope。SQLite 单 writer 使用 WAL 和配置化 durability；Replay 按 runtime sequence 解码并调用既有 Clock/Timeline/Elixir API。

**Tech Stack:** Python 3.12、pytest、标准库 sqlite3/json/hashlib/pathlib

**Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Global Constraints

- SQLite 是唯一权威 Audit Store，不创建第二份运行时 JSONL 日志。
- 业务事实只追加，不 UPDATE/DELETE。
- 所有 payload 使用显式 schema version；未知版本必须失败。
- 每局冻结配置正文 hash、规则版本、阈值版本和资源 manifest。
- Persistence API 不导入 PySide6、OpenCV 或 Worker 线程实现。
- Replay 恢复保存的 `resulting_clock_state`，不重跑当前同步算法。
- 慢或失败状态必须显式报告，不可静默丢事实。

---

### Task 1: Audit Envelope and Deterministic Checksums

**Files:**
- Create: `src/cr_elixir_tracker/persistence/__init__.py`
- Create: `src/cr_elixir_tracker/persistence/audit.py`
- Test: `tests/unit/persistence/test_audit_record.py`

**Interfaces:**
- Consumes: `AuditRecord.create(record_type, session_id, generation, runtime_sequence, occurred_monotonic_ns, payload, config_refs, source_command_id)`.
- Produces: immutable envelope with `schema_version`, record ID, UTC recording text and SHA-256 checksum; `verify_checksum() -> bool`.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.persistence.audit import AuditRecord

def test_audit_checksum_changes_when_payload_changes(audit_record_factory):
    original = audit_record_factory(payload={"card_id": "knight"})
    tampered = original.with_unverified_payload({"card_id": "archers"})
    assert original.verify_checksum()
    assert not tampered.verify_checksum()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/persistence/test_audit_record.py -v`  
Expected: FAIL with missing persistence package.

- [ ] **Step 3: Write minimal implementation**

Use a frozen dataclass. Checksum covers envelope schema, record type, session/generation, runtime sequence, occurrence time, payload schema, canonical payload, config refs and source command ID; it excludes database row ID and recording UTC so equivalent records hash identically. Canonical encoding is sorted compact UTF-8 JSON and rejects float values recursively.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/persistence/test_audit_record.py -v && python -m pytest -q`  
Expected: PASS for tampering, float rejection and deterministic key-order tests.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/persistence tests/unit/persistence/test_audit_record.py
git commit -m "feat: define checksummed audit envelope"
```

### Task 2: Explicit Fact Codec Registry

**Files:**
- Create: `src/cr_elixir_tracker/persistence/codec.py`
- Create: `src/cr_elixir_tracker/application/__init__.py`
- Create: `src/cr_elixir_tracker/application/session_facts.py`
- Test: `tests/unit/persistence/test_codec.py`

**Interfaces:**
- Consumes: `AuditCodec.encode(payload: object) -> EncodedPayload`, `decode(record_type: str, schema_version: int, data: dict[str, object]) -> object`.
- Produces: exact round trips for timeline facts, clock facts/state and `SessionStartedFact`, `SessionEndedFact`, `CaptureGapStartedFact`, `CaptureGapEndedFact`, `WorkerFaultFact`.

- [ ] **Step 1: Write the failing test**

```python
import pytest
from cr_elixir_tracker.persistence.codec import build_default_codec

def test_codec_round_trips_raw_detection(raw_detection):
    codec = build_default_codec()
    encoded = codec.encode(raw_detection)
    assert codec.decode(encoded.record_type, encoded.schema_version, encoded.data) == raw_detection

def test_codec_rejects_unknown_schema(raw_detection):
    codec = build_default_codec()
    encoded = codec.encode(raw_detection)
    with pytest.raises(ValueError, match="unsupported schema"):
        codec.decode(encoded.record_type, 999, encoded.data)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/persistence/test_codec.py -v`  
Expected: FAIL with missing `codec`.

- [ ] **Step 3: Write minimal implementation**

Implement a dictionary registry keyed by `(record_type, schema_version)` with explicit encoder/decoder callables. Register each concrete fact separately; do not infer dataclass import paths and do not add BaseFact. IDs encode as UUID strings, enums by stable value, Fractions as numerator/denominator, Clock segments as ordered dictionaries. Session facts live in Application because they describe lifecycle, not Domain truth.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/persistence/test_codec.py -v && python -m pytest -q`  
Expected: PASS for every registered payload and unknown type/version rejection.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/persistence/codec.py src/cr_elixir_tracker/application tests/unit/persistence/test_codec.py
git commit -m "feat: encode domain and session audit payloads"
```

### Task 3: SQLite Append Store, WAL, and Runtime Sequence Rules

**Files:**
- Create: `src/cr_elixir_tracker/persistence/sqlite_store.py`
- Test: `tests/integration/persistence/test_sqlite_store.py`

**Interfaces:**
- Consumes: `SQLiteAuditStore.open(path: Path, profile: DurabilityProfile)`, `append(batch: Sequence[AuditRecord]) -> AppendReceipt`.
- Produces: ordered reads `read_session(session_id, generation, cutoff_runtime_sequence)`, durability watermark and duplicate-command result lookup.

- [ ] **Step 1: Write the failing test**

```python
import pytest
import sqlite3
from cr_elixir_tracker.persistence.sqlite_store import SQLiteAuditStore

def test_append_is_atomic_and_enforces_unique_runtime_sequence(tmp_path, records):
    store = SQLiteAuditStore.open(tmp_path / "audit.db")
    receipt = store.append(records[:2])
    assert receipt.durable_through_runtime_sequence == 2
    with pytest.raises(sqlite3.IntegrityError):
        store.append((records[1],))
    assert [r.runtime_sequence for r in store.read_session(records[0].session_id, 1, 99)] == [1, 2]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/persistence/test_sqlite_store.py -v`  
Expected: FAIL with missing `SQLiteAuditStore`.

- [ ] **Step 3: Write minimal implementation**

Create tables `audit_records`, `sessions`, `config_snapshots`, `asset_manifests`, `processed_commands`. Use primary/unique constraints on record ID and `(session_id,generation,runtime_sequence)`. On open execute `PRAGMA journal_mode=WAL` and configured `PRAGMA synchronous`. Encode each batch in one transaction and return watermark only after commit. For `SQLITE_BUSY/LOCKED`, retry only the whole uncommitted transaction with configured `max_attempts` and integer backoff supplied through an injected wait callable; checksum/constraint/disk errors are never retried. `read_session` orders by runtime sequence and applies cutoff in SQL.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/persistence/test_sqlite_store.py -v && python -m pytest -q`  
Expected: PASS for atomic rollback, ordering, cutoff, WAL mode and reopen persistence.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/persistence/sqlite_store.py tests/integration/persistence/test_sqlite_store.py
git commit -m "feat: persist ordered audit records in SQLite"
```

### Task 4: Durability Profiles, Session Freeze, and Idempotent Commands

**Files:**
- Modify: `src/cr_elixir_tracker/persistence/sqlite_store.py`
- Modify: `src/cr_elixir_tracker/persistence/audit.py`
- Test: `tests/integration/persistence/test_session_durability.py`

**Interfaces:**
- Consumes: `begin_session(SessionManifest)`, `record_command_result(command_id, result)`, `end_session(SessionEndManifest)`.
- Produces: `FrozenConfigBundle`, frozen config snapshots, audit cutoff, completeness, watermarks and repeatable command results.

- [ ] **Step 1: Write the failing test**

```python
def test_session_freezes_config_and_returns_same_processed_command(store, session_manifest):
    store.begin_session(session_manifest)
    store.record_command_result("cmd-1", {"status": "accepted", "revision": 4})
    assert store.get_command_result("cmd-1") == {"status": "accepted", "revision": 4}
    with pytest.raises(ValueError, match="already processed"):
        store.record_command_result("cmd-1", {"status": "accepted", "revision": 5})
    assert store.load_session_manifest(session_manifest.session_id).config_hashes == session_manifest.config_hashes
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/persistence/test_session_durability.py -v`  
Expected: FAIL because session and processed-command APIs are absent.

- [ ] **Step 3: Write minimal implementation**

Define `DurabilityProfile(name, synchronous, max_batch_records, flush_interval_ms, shutdown_flush_deadline_ms)`, `FrozenConfigBundle(schema_version, canonical_bodies, content_hashes, resource_manifest_hash)`, immutable SessionManifest and SessionEndManifest. Store each canonical config body once by hash and link the bundle to session; reject hash/body mismatch. Store command result canonical JSON under unique command ID. Session end persists cutoff, capture gaps, `incomplete_live_observation`, final enqueued/durable watermarks and profile name in one transaction.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/persistence/test_session_durability.py -v && python -m pytest -q`  
Expected: PASS for config mismatch, duplicate command, cutoff and incomplete flag tests.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/persistence tests/integration/persistence/test_session_durability.py
git commit -m "feat: freeze durable session manifests"
```

### Task 5: Content-addressed Diagnostic Assets

**Files:**
- Create: `src/cr_elixir_tracker/persistence/assets.py`
- Test: `tests/unit/persistence/test_assets.py`

**Interfaces:**
- Consumes: `AssetStore.put(content: bytes, media_type: str) -> AssetReference`.
- Produces: SHA-256 path, byte length, media type and verified reads; no asset becomes an authority for domain state.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.persistence.assets import AssetStore

def test_asset_is_content_addressed_and_verified(tmp_path):
    store = AssetStore(tmp_path / "assets")
    first = store.put(b"frame-patch", "application/octet-stream")
    second = store.put(b"frame-patch", "application/octet-stream")
    assert first == second
    assert store.read_verified(first) == b"frame-patch"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/persistence/test_assets.py -v`  
Expected: FAIL with missing `assets` module.

- [ ] **Step 3: Write minimal implementation**

Write assets under two-level SHA-256 prefixes using exclusive create and atomic replace from a same-directory temporary file. Validate existing file length/hash before reuse. `AssetReference` contains relative path, digest, byte length and media type. Reject absolute/traversal paths on read.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/unit/persistence/test_assets.py -v && python -m pytest -q`  
Expected: PASS for deduplication, corruption detection and traversal rejection.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/persistence/assets.py tests/unit/persistence/test_assets.py
git commit -m "feat: store checksummed diagnostic assets"
```

### Task 6: Recovery Scanner and Integrity Report

**Files:**
- Create: `src/cr_elixir_tracker/persistence/recovery.py`
- Test: `tests/integration/persistence/test_recovery.py`

**Interfaces:**
- Consumes: `scan_store(store: SQLiteAuditStore, asset_store: AssetStore) -> RecoveryReport`.
- Produces: per-session checksum failures, sequence gaps, missing assets, unfinished sessions and eligibility impact.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.persistence.recovery import scan_store

def test_recovery_reports_sequence_gap_and_unfinished_session(corrupted_store, asset_store):
    report = scan_store(corrupted_store, asset_store)
    assert "RUNTIME_SEQUENCE_GAP" in report.issue_codes
    assert "SESSION_NOT_ENDED" in report.issue_codes
    assert not report.sessions[0].audit_complete
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/persistence/test_recovery.py -v`  
Expected: FAIL with missing `recovery` module.

- [ ] **Step 3: Write minimal implementation**

Read without mutating records. Verify envelope checksums, strict contiguous sequences from session start, configured cutoff availability, asset refs, config bodies/hashes and end manifest. Distinguish recoverable unfinished Session from checksum corruption. Return immutable issue records with session, runtime sequence, code and detail; never repair silently.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/persistence/test_recovery.py -v && python -m pytest -q`  
Expected: PASS for clean, gap, checksum, missing asset and unfinished cases.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/persistence/recovery.py tests/integration/persistence/test_recovery.py
git commit -m "feat: audit persisted session integrity"
```

### Task 7: Audit-only Replay with Historical Clock States

**Files:**
- Create: `src/cr_elixir_tracker/replay/__init__.py`
- Create: `src/cr_elixir_tracker/replay/audit_replay.py`
- Test: `tests/integration/replay/test_audit_replay.py`

**Interfaces:**
- Consumes: `AuditReplay.rebuild(spec: ReplayRunSpec) -> ReplayResult` where spec includes session, generation, cutoff and query time.
- Produces: decoded records, restored historical clock state, Timeline projection, Elixir result, hashes and replay diagnostics.

- [ ] **Step 1: Write the failing test**

```python
from cr_elixir_tracker.replay.audit_replay import AuditReplay, ReplayRunSpec

def test_replay_uses_saved_resulting_clock_state_not_new_sync_logic(populated_store, cards, rules):
    result = AuditReplay(populated_store, cards, rules).rebuild(
        ReplayRunSpec(populated_store.session_id, 1, cutoff_runtime_sequence=12,
                      query_monotonic_ns=9_000_000_000))
    assert result.clock_revision == 3
    assert result.timeline_hash == populated_store.expected_timeline_hash
    assert result.audit_cutoff_runtime_sequence == 12
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/replay/test_audit_replay.py -v`  
Expected: FAIL with missing replay package.

- [ ] **Step 3: Write minimal implementation**

Load and checksum records through cutoff, decode via registry, take each saved `TimeSyncDecisionFact.resulting_clock_state` as authoritative, project Timeline from timeline facts, map query monotonic time using the latest historical Clock state, then call `calculate_elixir`. Compare stored Timeline/Clock hashes when present and emit fatal replay diagnostics on mismatch. Never call `TimeSynchronizer.observe`.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/replay/test_audit_replay.py -v && python -m pytest -q`  
Expected: PASS for exact cutoff, earlier cutoff, corrupted checksum and historical-state tests.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/replay tests/integration/replay/test_audit_replay.py
git commit -m "feat: rebuild sessions from authoritative audit"
```

### Task 8: Crash/Reopen Parity, Processed-command Reconstruction, and Fault Injection

**Files:**
- Modify: `src/cr_elixir_tracker/persistence/recovery.py`
- Modify: `src/cr_elixir_tracker/replay/audit_replay.py`
- Create: `tests/integration/persistence/test_crash_reopen.py`
- Create: `tests/integration/persistence/test_fault_injection.py`

**Interfaces:**
- Consumes: abruptly closed SQLite store, injected busy/commit/disk faults and persisted processed-command rows.
- Produces: reopened `RecoveryReport`, reconstructed command outcomes and replay parity with pre-crash Timeline hash/Elixir result.

- [ ] **Step 1: Write the failing test**

```python
def test_crash_reopen_reconstructs_same_domain_result(crash_fixture):
    before = crash_fixture.replay_before_crash()
    crash_fixture.close_without_session_end()
    reopened = crash_fixture.reopen()
    after = reopened.audit_replay()
    assert after.timeline_hash == before.timeline_hash
    assert after.elixir_result == before.elixir_result
    assert reopened.command_result("cmd-correct-1") == crash_fixture.expected_command_result
    assert "SESSION_NOT_ENDED" in reopened.recovery_report.issue_codes
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/integration/persistence/test_crash_reopen.py::test_crash_reopen_reconstructs_same_domain_result -v`  
Expected: FAIL because processed-command reconstruction and parity checks are absent.

- [ ] **Step 3: Write minimal implementation**

On reopen, reconstruct processed command results from the dedicated rows and cross-check their source command IDs against audit records. Treat a committed batch as authoritative even when SessionEnded is absent; use the largest contiguous durable runtime sequence as recovery cutoff and mark the Session incomplete. Add a faulting sqlite connection wrapper used only by tests: BUSY twice then success must commit once; exception before commit must leave zero batch rows; simulated disk error must return a fatal persistence issue without retry.

- [ ] **Step 4: Run test and regressions**

Run: `python -m pytest tests/integration/persistence/test_crash_reopen.py tests/integration/persistence/test_fault_injection.py -v && python -m pytest -q`  
Expected: PASS with identical Timeline/Elixir results, no partial batch and bounded retry counts.

- [ ] **Step 5: Commit**

```bash
git add src/cr_elixir_tracker/persistence/recovery.py src/cr_elixir_tracker/replay/audit_replay.py tests/integration/persistence/test_crash_reopen.py tests/integration/persistence/test_fault_injection.py
git commit -m "test: prove crash recovery and replay parity"
```
