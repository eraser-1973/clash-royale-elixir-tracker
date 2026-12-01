"""Run with python -m cr_elixir_tracker.manual_mvp from the project root."""

import argparse
from pathlib import Path
import sys

from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.config import load_versioned_yaml


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manual and live Windows Elixir tracker")
    parser.add_argument("--config-dir", type=Path, default=Path("configs"))
    parser.add_argument("--template-dir", type=Path, default=Path("assets/templates/mvp_provisional"))
    args = parser.parse_args(argv)
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as error:
        print(f"PySide6 is required for the desktop MVP. Install the manual-mvp extra. ({error})", file=sys.stderr)
        return 2

    import yaml
    from cr_elixir_tracker.ui.manual_mvp_window import ManualMvpWindow

    try:
        cards = load_versioned_yaml(args.config_dir / "cards.mvp.yaml").card_catalog
        rules = load_versioned_yaml(args.config_dir / "rules.mvp.yaml").game_rules
        if cards is None or rules is None:
            raise ValueError("Expected an eight-card catalog and a game rules configuration.")
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"Cannot start manual MVP. Configuration error: {error}", file=sys.stderr)
        return 2

    app = QApplication([])
    from cr_elixir_tracker.application.live_mvp import LiveCapture
    from cr_elixir_tracker.application.live_vision import make_pipeline
    from cr_elixir_tracker.capture.windows_client import WindowsClientBackend

    live = None
    live_unavailable = ""
    try:
        backend = WindowsClientBackend()
    except (ValueError, OSError, AttributeError) as error:
        live_unavailable = f"Live capture unavailable: {error}"
    else:
        enabled = frozenset(card.card_id for card in cards.enabled_cards)
        template_dir = args.template_dir.resolve()
        live = LiveCapture(backend, lambda size: make_pipeline(size, template_dir, enabled))
    window = ManualMvpWindow(ManualMatchController(cards, rules), live=live, live_unavailable=live_unavailable)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
