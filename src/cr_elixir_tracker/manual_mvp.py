"""Run with python -m cr_elixir_tracker.manual_mvp from the project root."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sys

from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.config import load_versioned_yaml
from cr_elixir_tracker.persistence.mvp1_worker import default_database_path, open_mvp_audit


EIGHT_CARD_MODEL_NAME = "cr-tracker | Automatic eight-card tracking"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="cr-tracker: automatic opponent Elixir tracking for the supported eight-card deck")
    parser.add_argument("--config-dir", type=Path, default=Path("configs"))
    parser.add_argument("--audit-recovery", action="store_true", help="Inspect the existing audit database read-only")
    parser.add_argument("--model-dir", type=Path, default=Path("models"),
                        help="Directory containing both detector weights (default: models)")
    args = parser.parse_args(argv)
    audit_path = default_database_path()
    if args.audit_recovery:
        return _report_recovery(audit_path, args.config_dir)
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as error:
        print(f"PySide6 is required for the desktop MVP. Install .[manual-mvp,model]. ({error})", file=sys.stderr)
        return 2

    import yaml
    from cr_elixir_tracker.ui.manual_mvp_window import ManualMvpWindow

    catalog_path = args.config_dir / "cards.eight-card.yaml"
    try:
        cards = load_versioned_yaml(catalog_path).card_catalog
        rules = load_versioned_yaml(args.config_dir / "rules.mvp.yaml").game_rules
        if cards is None or rules is None:
            raise ValueError("Expected an eight-card catalog and a game rules configuration.")
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"Cannot start cr-tracker. Configuration error: {error}", file=sys.stderr)
        return 2

    from cr_elixir_tracker.application.live_mvp import AuditRuntimeWorker, AuditedLiveSession, LiveCapture
    from cr_elixir_tracker.application.live_vision import PROFILES, audit_vision_config
    from cr_elixir_tracker.application.runtime_coordinator import RuntimeCoordinator
    from cr_elixir_tracker.capture.windows_client import WindowsClientBackend

    enabled = frozenset(card.card_id for card in cards.enabled_cards)
    import numpy as np
    from cr_elixir_tracker.application.cr_tracker_detector import CRTrackerDetector, WEIGHTS
    from cr_elixir_tracker.application.cr_tracker_vision import (
        BUILDING_RECENT_NS, BUILDING_STEP_LIMIT, CARD_BY_UNIT, CUE_EXPIRY_NS, CUE_RADIUS,
        GROUP_SIZE, CRTrackerPipeline, MAX_DEPLOYMENT_NS, RECENT_UNIT_NS, SCAN_NS,
        STATIONARY_UNITS, UNIT_RADIUS, UNIT_STEP_LIMIT,
    )

    print(f"Loading {EIGHT_CARD_MODEL_NAME}...", flush=True)
    try:
        card_by_unit = {label: card for label, card in CARD_BY_UNIT.items() if card in enabled}
        allowed_labels = frozenset(card_by_unit) | {"clock"}
        if "goblins" in enabled:
            allowed_labels |= {"spear-goblin"}  # Distinguish Goblin Gang in legacy catalogs.
        detector = CRTrackerDetector(args.model_dir, allowed_labels=allowed_labels)
        model_labels = {label for model in detector.models for label in model.names.values()}
        if enabled != set(card_by_unit.values()) or not allowed_labels <= model_labels:
            raise ValueError("Model weights do not cover the enabled card catalog and deployment clock.")
        detector(np.zeros((840, 648, 3), dtype=np.uint8))
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        print(f"Could not load the cr-tracker model: {error}\n"
              "See the README for weights and dependencies. Use --model-dir to change the weights directory.",
              file=sys.stderr)
        return 2
    vision_config = {
        "pipeline_version": "cr-tracker-opponent-cue-v4",
        "profiles": audit_vision_config()["profiles"],
        "weights_sha256": WEIGHTS,
        "detector_output_labels": sorted(allowed_labels),
        "inference_image_size": detector.image_size,
        "minimum_score": str(detector.minimum_score),
        "overlap_threshold": str(detector.overlap_threshold),
        "device": detector.device,
        "scan_ns": SCAN_NS,
        "cue_expiry_ns": CUE_EXPIRY_NS,
        "maximum_deployment_ns": MAX_DEPLOYMENT_NS,
        "cue_radius_pixels": CUE_RADIUS,
        "unit_radius_pixels": UNIT_RADIUS,
        "unit_step_pixels": UNIT_STEP_LIMIT,
        "recent_unit_ns": RECENT_UNIT_NS,
        "building_recent_ns": BUILDING_RECENT_NS,
        "building_step_pixels": BUILDING_STEP_LIMIT,
        "stationary_units": sorted(STATIONARY_UNITS.intersection(card_by_unit)),
        "card_by_unit": card_by_unit,
        "group_size": {card: size for card, size in GROUP_SIZE.items() if card in enabled},
    }

    def pipeline_factory(size):
        return CRTrackerPipeline(PROFILES[size], detector, enabled_cards=enabled)

    try:
        backend = WindowsClientBackend()
    except (ValueError, OSError, AttributeError) as error:
        print(f"Windows game capture unavailable: {error}", file=sys.stderr)
        return 2
    live = LiveCapture(backend, pipeline_factory, audit=True)

    @contextmanager
    def open_session():
        with open_mvp_audit(audit_path, args.config_dir, vision_config=vision_config,
                            card_catalog_path=catalog_path) as audit:
            if audit.cards != cards or audit.rules != rules:
                raise ValueError("Configuration changed during startup.")
            recovery = audit.recovery()
            issues = len([s for s in recovery.sessions if s.issues])
            summary = f"{issues} prior session(s) have recovery findings" if issues else ""
            yield AuditedLiveSession(RuntimeCoordinator(audit, recovery_detail=summary), live)

    app = QApplication([])
    worker = AuditRuntimeWorker(open_session)
    try:
        window = ManualMvpWindow(ManualMatchController(cards, rules), live=live,
                                 audit_worker=worker, require_capture=True)
        window.setWindowTitle(EIGHT_CARD_MODEL_NAME)
        window.show()
        return app.exec()
    finally:
        try:
            worker.close()
        except RuntimeError as error:
            print(f"Audit shutdown failed. Use --audit-recovery. ({error})", file=sys.stderr)


def _report_recovery(path, config_dir):
    from dataclasses import asdict
    import sqlite3

    try:
        with open_mvp_audit(path, config_dir, readonly=True) as audit:
            report = audit.recovery()
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Cannot open audit recovery report: {error}", file=sys.stderr)
        return 2
    sessions = [{
        "session_id": session.session_id, "generation": session.generation,
        "last_contiguous_durable_sequence": session.last_contiguous_durable_sequence,
        "audit_integrity_valid": session.audit_integrity_valid,
        "audit_complete": session.audit_complete,
        "clean_shutdown_verified": session.clean_shutdown_verified,
        "replay_eligible": session.replay_eligible,
        "issues": [asdict(issue) for issue in session.issues],
    } for session in report.sessions]
    print(json.dumps({"sessions": sessions}, indent=2))
    return 1 if any(not s.audit_integrity_valid for s in report.sessions) else 0


if __name__ == "__main__":
    raise SystemExit(main())
