"""Small adapter from the desktop coordinator to the existing Plan 3 store."""

from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid5

from cr_elixir_tracker.config import load_versioned_yaml
from cr_elixir_tracker.replay.audit_replay import AuditReplay, ReplayRunSpec

from .assets import AssetStore
from .audit import (
    AuditRecord, FrozenConfigBundle, SessionEndManifest, SessionManifest,
    canonical_json_bytes, content_hash,
)
from .codec import build_default_codec
from .recovery import scan_store
from .sqlite_store import DurabilityProfile, SQLiteAuditStore


def default_database_path() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "ClashRoyaleElixirTracker" / "data" / "tracker.sqlite3"


def _config_body(config, version):
    return {"config_version": version, **config.data}


def _prepare_assets(assets, template_dir):
    resources = {"schema_version": 1, "config_version": "mvp1-resources-v1", "assets": []}
    if template_dir is None:
        return resources
    root = template_dir.resolve()
    data = (root / "manifest.json").read_bytes()
    manifest = json.loads(data)
    resources["template_manifest_sha256"] = sha256(data).hexdigest()
    resources["recognition"] = {
        key: manifest[key] for key in ("schema_version", "config_version", "canonical_size", "match_method")
    }
    for card in manifest["cards"]:
        for entry in card["templates"]:
            path = (root / entry["path"]).resolve(strict=True)
            if not path.is_relative_to(root):
                raise ValueError("Template path leaves the provisioned directory.")
            content = path.read_bytes()
            if sha256(content).hexdigest() != entry["sha256"]:
                raise ValueError(f"Template SHA256 mismatch: {entry['path']}")
            ref = assets.put(content, "image/png")
            resources["assets"].append({
                **asdict(ref), "role": "recognition_template", "card_id": card["card_id"],
                "template_path": entry["path"], "candidate_id": entry["source_candidate_id"],
                "status": entry["status"],
                **{key: entry[key] for key in ("bbox_xyxy_half_open", "side") if key in entry},
            })
    return resources


@contextmanager
def open_mvp_audit(path: Path, config_dir: Path, *, template_dir: Path | None = None,
                   vision_config=None, readonly: bool = False, allow_manual_fallback: bool = False,
                   card_catalog_path: Path | None = None):
    """Open and close the SQLite connection on its single owning thread."""
    path = Path(path)
    assets = AssetStore(path.parent / "assets")
    profile = DurabilityProfile()
    if readonly:
        with SQLiteAuditStore.open_readonly(path) as db:
            yield MvpAudit(db, assets)
        return

    cards = load_versioned_yaml(card_catalog_path if card_catalog_path is not None else config_dir / "cards.mvp.yaml")
    rules = load_versioned_yaml(config_dir / "rules.mvp.yaml")
    sync = load_versioned_yaml(config_dir / "time-sync.example.yaml")
    if cards.card_catalog is None or rules.game_rules is None or sync.time_sync_config is None:
        raise ValueError("MVP configuration kind does not match its file.")
    with SQLiteAuditStore.open(path, profile) as db:
        live_error = ""
        try:
            resources = _prepare_assets(assets, template_dir)
        except (OSError, ValueError, TypeError, KeyError) as error:
            if not allow_manual_fallback or template_dir is None:
                raise
            resources = _prepare_assets(assets, None)
            live_error = f"Live templates unavailable. Select Manual only. ({error})"
        resource_hash = content_hash(resources)
        bodies = {
            "card_catalog": _config_body(cards, cards.data.get("config_id", "manual-mvp-cards-v1")),
            "game_rules": _config_body(rules, rules.game_rules.rule_config_ref),
            "time_sync": {**sync.data, "runtime_mode": "MANUAL_MONOTONIC"},
            "vision": {"schema_version": 1, "config_version": "mvp1-vision-v1",
                       "resource_manifest_ref": "sha256:" + resource_hash, **(vision_config or {}),
                       "runtime_profiles_available": bool(resources["assets"])},
            "confidence_policy": {"schema_version": 1, "config_version": "mvp-recognized-auto-v2",
                                  "auto_accept_threshold": [0, 1], "review_threshold": [0, 1],
                                  "require_human_confirmation": False, "unknown_spends_elixir": False},
            "durability_profile": {**asdict(profile), "config_version": profile.name},
            "target_metrics": {"schema_version": 1, "config_version": "mvp1-manual-targets-v1",
                               "metric_evaluation": "NOT_EVALUATED"},
        }
        bundle = FrozenConfigBundle(1, bodies, {k: content_hash(v) for k, v in bodies.items()},
                                    resources, resource_hash)
        yield MvpAudit(db, assets, bundle, cards.card_catalog, rules.game_rules, live_error)


class MvpAudit:
    def __init__(self, db, assets, bundle=None, cards=None, rules=None, live_error=""):
        self.db = db
        self.assets = assets
        self.bundle = bundle
        self.cards = cards
        self.rules = rules
        self.live_provisioning_error = live_error
        self.codec = build_default_codec()

    @property
    def config_refs(self):
        return self.bundle.content_hashes

    @property
    def bundle_ref(self):
        return content_hash({
            "schema_version": self.bundle.schema_version,
            "content_hashes": self.config_refs,
            "resource_manifest_hash": self.bundle.resource_manifest_hash,
        })

    def begin(self, session_id, generation):
        self.db.begin_session(SessionManifest(session_id, generation, self.bundle, self.db.profile))

    def save_vision_evidence(self, outputs):
        """Store source-frame metadata as small verified assets before Audit references it."""
        refs = []
        for output in outputs:
            data = {
                "schema_version": 1,
                "session_id": output.session_id,
                "generation": output.generation,
                "frame_id": output.frame_id,
                "candidate_id": output.candidate_id,
                "profile_id": output.profile_id,
                "source_sequence": output.source_sequence,
                "captured_at_monotonic_ns": output.captured_at_monotonic_ns,
                "candidate_onset_monotonic_ns": output.candidate_onset_monotonic_ns,
                "first_observed_at_monotonic_ns": output.first_observed_at_monotonic_ns,
                "last_evidence_captured_at_monotonic_ns": output.last_evidence_captured_at_monotonic_ns,
                "lifecycle_outcome": output.lifecycle_outcome,
                "bounds_frame": output.diagnostics.get("bounds_frame"),
                "recognition_bounds_frame": output.diagnostics.get("recognition_bounds_frame"),
                "best_patch_bounds_roi": output.diagnostics.get("best_patch_bounds_roi"),
                "recognition_frame_id": (output.diagnostics.get("recognition_frame_id") or
                                         output.diagnostics.get("best_patch_frame", {}).get("frame_id")),
                "recognition_reason": (output.diagnostics.get("recognition_reason") or
                                       output.diagnostics.get("recognition", {}).get("reason") or
                                       ("accepted" if output.predicted_card_id else "identity_unresolved")),
                "top_two": [[card, str(score)] for card, score in output.top_scores[:2]],
                "recognition_margin": str(output.diagnostics.get("recognition_margin", "")),
            }
            refs.append(self.assets.put(canonical_json_bytes(data), "application/json"))
        self.db.register_assets(refs)
        return tuple("sha256:" + ref.sha256 for ref in refs)

    def commit(self, facts, *, command_id=None, correlation_id=None, raw_sequences=None):
        records = []
        detections = raw_sequences or {}
        for fact in facts:
            encoded = self.codec.encode(fact)
            occurred = getattr(fact, "occurred_monotonic_ns", None)
            if occurred is None:
                occurred = (fact.emitted_monotonic_ns if encoded.record_type == "RawDetectionFact"
                            else fact.decided_at_monotonic_ns)
            parent_sequence = (detections.get(fact.detection_id)
                               if encoded.record_type == "DetectionDecisionFact" else None)
            records.append(AuditRecord.create(
                encoded.record_type, fact.session_id, fact.generation, fact.runtime_sequence,
                occurred, encoded.data, self.config_refs, command_id,
                payload_schema_version=encoded.schema_version, correlation_id=correlation_id,
                causation_record_id=(uuid5(fact.session_id.value, f"audit:{fact.generation}:{parent_sequence}")
                                     if parent_sequence is not None else None),
                record_id=uuid5(fact.session_id.value, f"audit:{fact.generation}:{fact.runtime_sequence}"),
            ))
        receipt = self.db.append(records)
        return receipt.durable_through_runtime_sequence

    def command_result(self, session_id, generation, command_id):
        return self.db.get_command_result(session_id, generation, command_id)

    def finish(self, ended, gaps):
        end = self.db.end_session(SessionEndManifest(
            ended.session_id, ended.generation, ended.audit_cutoff_runtime_sequence,
            ended.is_complete, gaps, bool(gaps),
        ))
        comparisons = ("audit_cutoff_runtime_sequence", "is_complete",
                       "final_enqueued_runtime_sequence", "final_committed_runtime_sequence",
                       "critical_backlog_count", "config_refs")
        if not end.clean_shutdown_verified or any(
            getattr(end, "config_hashes" if name == "config_refs" else name) != getattr(ended, name)
            for name in comparisons
        ):
            raise RuntimeError("Session End differs from the committed end fact.")
        return end

    def records(self, session_id, generation):
        return self.db.read_session(session_id, generation)

    def replay(self, session_id, generation, cutoff, now):
        return AuditReplay(self.db).rebuild(ReplayRunSpec(session_id, generation, cutoff, now))

    def recovery(self):
        return scan_store(self.db, self.assets)
