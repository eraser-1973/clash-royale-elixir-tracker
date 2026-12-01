"""Run with python -m cr_elixir_tracker.manual_mvp from the project root."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sys

from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.config import load_versioned_yaml
from cr_elixir_tracker.persistence.mvp1_worker import default_database_path, open_mvp_audit


EIGHT_CARD_MODEL_NAME = "CR Elixir Tracker 八卡识别模型"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manual and live Windows Elixir tracker")
    parser.add_argument("--config-dir", type=Path, default=Path("configs"))
    parser.add_argument("--template-dir", type=Path, default=Path("assets/templates/mvp_red_objects"))
    parser.add_argument("--audit-recovery", action="store_true", help="Inspect the existing audit database read-only")
    parser.add_argument("--model-dir", type=Path, help=f"{EIGHT_CARD_MODEL_NAME} weights directory")
    parser.add_argument("--katacr-model-dir", dest="model_dir", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    audit_path = default_database_path()
    if args.audit_recovery:
        return _report_recovery(audit_path, args.config_dir)
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as error:
        print(f"PySide6 is required for the desktop MVP. Install the manual-mvp extra. ({error})", file=sys.stderr)
        return 2

    import yaml
    from cr_elixir_tracker.ui.manual_mvp_window import ManualMvpWindow

    model_name = EIGHT_CARD_MODEL_NAME if args.model_dir is not None else None
    catalog_name = "cards.eight-card.yaml" if model_name is not None else "cards.mvp.yaml"
    catalog_path = args.config_dir / catalog_name
    try:
        cards = load_versioned_yaml(catalog_path).card_catalog
        rules = load_versioned_yaml(args.config_dir / "rules.mvp.yaml").game_rules
        if cards is None or rules is None:
            raise ValueError("Expected an eight-card catalog and a game rules configuration.")
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"Cannot start manual MVP. Configuration error: {error}", file=sys.stderr)
        return 2

    app = QApplication([])
    from cr_elixir_tracker.application.live_mvp import AuditRuntimeWorker, AuditedLiveSession, LiveCapture
    from cr_elixir_tracker.application.live_vision import PROFILES, audit_vision_config, make_pipeline
    from cr_elixir_tracker.application.runtime_coordinator import RuntimeCoordinator
    from cr_elixir_tracker.capture.windows_client import WindowsClientBackend

    live = None
    frozen_manifest_hash = None
    live_unavailable = ""
    template_dir = args.template_dir.resolve()
    vision_config = audit_vision_config()
    enabled = frozenset(card.card_id for card in cards.enabled_cards)
    if args.model_dir is not None:
        import numpy as np
        from cr_elixir_tracker.application.katacr_detector import KataCRDetector, WEIGHTS
        from cr_elixir_tracker.application.katacr_vision import (
            BUILDING_RECENT_NS, BUILDING_STEP_LIMIT, CARD_BY_UNIT, CUE_EXPIRY_NS, CUE_RADIUS,
            GROUP_SIZE, KataCRPipeline, MAX_DEPLOYMENT_NS, RECENT_UNIT_NS, SCAN_NS,
            STATIONARY_UNITS, UNIT_RADIUS, UNIT_STEP_LIMIT,
        )

        print(f"正在加载 {model_name}…", flush=True)
        try:
            card_by_unit = {label: card for label, card in CARD_BY_UNIT.items()
                            if card in enabled}
            allowed_labels = frozenset(card_by_unit) | {"clock"}
            if "goblins" in enabled:
                allowed_labels |= {"spear-goblin"}  # Distinguish Goblin Gang in legacy catalogs.
            detector = KataCRDetector(args.model_dir, allowed_labels=allowed_labels)
            model_labels = {label for model in detector.models for label in model.names.values()}
            if enabled != set(card_by_unit.values()) or not allowed_labels <= model_labels:
                raise ValueError("Model weights do not cover the enabled card catalog and deployment clock.")
            detector(np.zeros((840, 648, 3), dtype=np.uint8))
        except (ImportError, OSError, ValueError, RuntimeError) as error:
            print(f"{model_name} 启动失败。{error}", file=sys.stderr)
            return 2
        template_dir = None
        vision_config = {
            "pipeline_version": "katacr-opponent-cue-v4",
            "profiles": vision_config["profiles"],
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
            return KataCRPipeline(PROFILES[size], detector, enabled_cards=enabled)
    else:
        def pipeline_factory(size):
            return make_pipeline(size, template_dir, enabled, expected_manifest_sha256=frozen_manifest_hash)

    try:
        backend = WindowsClientBackend()
    except (ValueError, OSError, AttributeError) as error:
        live_unavailable = f"Live capture unavailable: {error}"
    else:
        live = LiveCapture(backend, pipeline_factory, audit=True)

    @contextmanager
    def open_session():
        nonlocal frozen_manifest_hash
        with open_mvp_audit(audit_path, args.config_dir, template_dir=template_dir if live else None,
                            vision_config=vision_config, allow_manual_fallback=True,
                            card_catalog_path=catalog_path) as audit:
            if audit.cards != cards or audit.rules != rules:
                raise ValueError("Configuration changed during startup.")
            if live is not None and template_dir is not None and not audit.live_provisioning_error:
                frozen_manifest_hash = audit.bundle.resource_manifest["template_manifest_sha256"]
            recovery = audit.recovery()
            issues = len([s for s in recovery.sessions if s.issues])
            summary = f"{issues} prior session(s) have recovery findings" if issues else ""
            detail = " · ".join(filter(None, (summary, audit.live_provisioning_error)))
            yield AuditedLiveSession(RuntimeCoordinator(audit, recovery_detail=detail), live,
                                     live_issue=audit.live_provisioning_error)

    worker = AuditRuntimeWorker(open_session)
    try:
        window = ManualMvpWindow(ManualMatchController(cards, rules), live=live,
                                 live_unavailable=live_unavailable, audit_worker=worker)
        if model_name is not None:
            window.setWindowTitle(model_name)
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
