from fractions import Fraction
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QDialogButtonBox, QLineEdit

from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.config import load_versioned_yaml
from cr_elixir_tracker.ui.manual_mvp_window import ManualMvpWindow

ROOT = Path(__file__).resolve().parents[3]
SECOND = 1_000_000_000


def test_desktop_controls_correction_refresh_and_tiebreaker(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    cards = load_versioned_yaml(ROOT / "configs/cards.mvp.yaml").card_catalog
    rules = load_versioned_yaml(ROOT / "configs/rules.mvp.yaml").game_rules
    now = [1]
    controller = ManualMatchController(cards, rules, monotonic_ns=lambda: now[0])
    window = ManualMvpWindow(controller)
    window.show()
    app.processEvents()
    click = Qt.MouseButton.LeftButton
    try:
        assert window.clock_warning.text() == "MANUAL CLOCK — NOT OCR CALIBRATED"
        assert window.start_button.isEnabled() and not window.end_button.isEnabled()
        assert [button.text() for button in window.card_buttons.values()] == [
            f"{card.name} · {card.base_elixir_cost}" for card in cards.enabled_cards
        ]
        assert not any(button.isEnabled() for button in window.card_buttons.values())
        QTest.mouseClick(window.start_button, click)
        assert window.refresh_timer.isActive()
        assert window.elixir_label.text() == "8.00 / 10"
        QTest.mouseClick(window.card_buttons["giant"], click)
        assert controller.facts[0].card_id == "giant"
        assert window.elixir_label.text() == "3.00 / 10"
        assert window.plays_table.item(0, 0).text() == "Giant"

        now[0] += SECOND
        window.refresh_timer.timeout.emit()
        assert controller.snapshot.estimated_elixir == 3 + Fraction(5, 14)
        assert window.elixir_label.text() == "3.36 / 10"
        window.plays_table.selectRow(0)

        def edit(dialog):
            combo = dialog.findChild(QComboBox)
            combo.setCurrentIndex(combo.findData("goblins"))
            field = dialog.findChild(QLineEdit)
            field.setText("0.5")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(QDialog, "exec", edit)
        QTest.mouseClick(window.correct_button, click)
        play = controller.snapshot.recent_confirmed_plays[0]
        assert (play.card_id, play.match_time_ns, play.status) == ("goblins", 500_000_000, "CORRECTED")
        assert window.plays_table.item(0, 0).text() == "Goblins"

        QTest.mouseClick(window.card_buttons["cannon"], click)
        QTest.mouseClick(window.card_buttons["giant"], click)
        assert window.status_label.text() == "RUNNING · INCONSISTENT"
        assert window.elixir_label.text() == "— / 10"

        # Restore a consistent ledger before testing the historical estimate.
        added = controller.snapshot.recent_confirmed_plays[0]
        controller.correct_manual_play(added.event_id, card_id="bomber")
        window.refresh_timer.timeout.emit()
        window.plays_table.selectRow(0)

        def invalid(dialog):
            dialog.findChild(QLineEdit).setText("invalid")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(QDialog, "exec", invalid)
        QTest.mouseClick(window.correct_button, click)
        assert "seconds" in window.error_label.text()

        now[0] = 1 + 300 * SECOND - 1
        window.refresh_timer.timeout.emit()
        now[0] += 1
        window.refresh_timer.timeout.emit()
        assert window.elixir_label.text() == "— / 10"
        assert window.rules_label.text() == "TIEBREAKER — ELIXIR ESTIMATION NOT CONFIGURED"
        assert "Historical estimate" in window.history_label.text()
        assert "04:59.999999999" in window.history_label.text()
        assert window.end_button.isEnabled()
        assert not any(button.isEnabled() for button in window.card_buttons.values())
        now[0] += 2 * SECOND
        window.refresh_timer.timeout.emit()
        assert window.elapsed_label.text() == "05:02"
        QTest.mouseClick(window.end_button, click)
        assert not window.refresh_timer.isActive()
        assert not window.end_button.isEnabled()
        assert controller.snapshot.match_status == "ENDED"
    finally:
        window.close()
