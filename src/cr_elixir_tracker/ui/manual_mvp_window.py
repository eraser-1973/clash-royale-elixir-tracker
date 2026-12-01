"""Qt side panel for the manual and audited MVP flows."""

from collections.abc import Callable
from fractions import Fraction
import re
from time import monotonic_ns
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from cr_elixir_tracker.application.live_mvp import LiveUpdate, SuggestionInbox, display_estimate
from cr_elixir_tracker.application.runtime_coordinator import CommandContext
from cr_elixir_tracker.application.manual_match_controller import ManualMatchController
from cr_elixir_tracker.application.manual_match_snapshot import (
    ManualMatchSnapshot,
    ManualPlaySnapshot,
    NS_PER_SECOND,
    TIEBREAKER_WARNING,
    format_match_time,
)


def _display_elixir(value: Fraction | None) -> str:
    if value is None:
        return "—"
    whole, hundredths = divmod(round(value * 100), 100)
    return f"{whole}.{hundredths:02d}"


def _deployment_time_ns(text: str) -> int:
    cleaned = text.strip()
    if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,9})?", cleaned) is None:
        raise ValueError("Enter deployment time in seconds, with up to 9 decimal places.")
    seconds, _, fraction = cleaned.partition(".")
    return int(seconds) * NS_PER_SECOND + int(fraction.ljust(9, "0"))


class ManualMvpWindow(QWidget):
    def __init__(self, controller: ManualMatchController, *, live=None, live_unavailable="",
                 audit_worker=None, require_capture=False) -> None:
        super().__init__()
        self.controller = controller
        self._audit_worker = audit_worker
        self._audit_snapshot = ManualMatchSnapshot()
        self._audit_future = None
        self._audit_operation = None
        self._audit_queued = None
        self._close_requested = False
        self._live = live
        self._require_capture = require_capture
        self._next_dock_check_ns = 0
        self._live_running = False
        self._live_update: LiveUpdate | None = None
        self._inbox = SuggestionInbox()
        self._shown_suggestions = ()
        self._shown_plays: tuple[ManualPlaySnapshot, ...] = ()
        self.setWindowTitle("Clash Royale Elixir Tracker")
        self.resize(560 if live is None else 440, 560)
        if live is not None:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            screen = self.screen().availableGeometry()
            self.move(screen.left() + 12, screen.top() + 30)

        layout = QVBoxLayout(self)
        self.clock_warning = QLabel()
        layout.addWidget(self.clock_warning)

        controls = QHBoxLayout()
        self.start_button = QPushButton("Start")
        self.end_button = QPushButton("End")
        self.elapsed_label = QLabel()
        for widget in (self.start_button, self.end_button, QLabel("Elapsed"), self.elapsed_label):
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)
        if live is not None:
            self._add_live_controls(layout)
        elif live_unavailable:
            fallback = QLabel(live_unavailable)
            fallback.setWordWrap(True)
            layout.addWidget(fallback)

        self.elixir_label = QLabel()
        self.elixir_label.setAccessibleName("Estimated opponent Elixir and maximum")
        font = self.elixir_label.font()
        font.setPointSize(24)
        font.setBold(True)
        self.elixir_label.setFont(font)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.rules_label = QLabel()
        self.history_label = QLabel()
        self.history_label.setWordWrap(True)
        layout.addWidget(QLabel("Estimated opponent Elixir"))
        for widget in (self.elixir_label, self.status_label, self.rules_label, self.history_label):
            layout.addWidget(widget)

        layout.addWidget(QLabel("Record an opponent play"))
        card_grid = QGridLayout()
        self.card_buttons: dict[str, QPushButton] = {}
        for index, card in enumerate(controller.cards.enabled_cards):
            button = QPushButton(f"{card.name} · {card.base_elixir_cost}")
            button.clicked.connect(lambda _checked=False, card_id=card.card_id: self._manual_play(card_id))
            self.card_buttons[card.card_id] = button
            card_grid.addWidget(button, index // 2, index % 2)
        layout.addLayout(card_grid)

        layout.addWidget(QLabel("Recent plays"))
        self.plays_table = QTableWidget(0, 4)
        self.plays_table.setHorizontalHeaderLabels(("Card", "Cost", "Match time", "Status"))
        self.plays_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.plays_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.plays_table.verticalHeader().hide()
        self.plays_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.plays_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.plays_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.plays_table.itemSelectionChanged.connect(self._update_correction_button)
        layout.addWidget(self.plays_table)

        self.correct_button = QPushButton("Correct selected play")
        layout.addWidget(self.correct_button)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setAccessibleName("Command error")
        layout.addWidget(self.error_label)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(50 if audit_worker is not None else 200)
        self.refresh_timer.timeout.connect(self._refresh)
        self.start_button.clicked.connect(self._request_start)
        self.end_button.clicked.connect(self._request_end)
        self.correct_button.clicked.connect(self._correct_selection)
        if audit_worker is not None:
            self._audit_send("get_snapshot")
            self.refresh_timer.start()
        self._render(self._visible_snapshot())

    def _visible_snapshot(self):
        return self._audit_snapshot if self._audit_worker is not None else self.controller.snapshot

    @staticmethod
    def _audit_token(snapshot):
        return CommandContext(snapshot.session_id, snapshot.generation, snapshot.audit_revision, uuid4().hex)

    def _dock_selected_panel(self):
        dock = getattr(self._live, "dock_panel", None)
        if dock is not None and (target := self.target_windows.currentData()) is not None:
            dock(target, int(self.winId()))

    def _request_start(self):
        if self._require_capture and self.target_windows.currentData() is None:
            return
        start_ns = monotonic_ns()
        self._dock_selected_panel()
        if self._audit_worker is None:
            self._submit(self._start_match)
        else:
            target = self.target_windows.currentData() if self._live is not None else None
            present = getattr(self._live, "present_target", None)
            if target is not None and present is not None:
                present(target)
            self._audit_send("start_session", target, start_ns)

    def _request_end(self):
        if self._audit_worker is None:
            self._submit(self._end_match)
        else:
            snapshot = self._audit_snapshot
            self._audit_send("end_session", snapshot.session_id, snapshot.generation)

    def _manual_play(self, card_id):
        if self._audit_worker is None:
            self._submit(lambda: self.controller.add_manual_play(card_id))
        else:
            self._audit_send("add_manual_event", card_id, observed=self._audit_snapshot)

    def _audit_send(self, operation, *args, observed=None, reviewed=None, **kwargs):
        if self._audit_future is not None:
            if self._audit_operation == "tick" and self._audit_queued is None:
                self._audit_queued = (operation, args, dict(kwargs, observed=observed, reviewed=reviewed))
                self._render(self._audit_snapshot)
            return
        if observed is not None:
            current = self._audit_snapshot
            same_session = ((current.session_id, current.generation)
                            == (observed.session_id, observed.generation))
            visible = (*current.pending_reviews, *current.recent_confirmed_plays)
            if (not same_session or current.audit_status != "COMMITTED"
                    or current.match_status != "RUNNING" or (reviewed is not None and reviewed not in visible)):
                self._close_requested = False
                self.error_label.setText("The selected match or event changed. Review the current state.")
                return
            args = (self._audit_token(current), *args)
        self._audit_future = self._audit_worker.submit(operation, *args, **kwargs)
        self._audit_operation = operation
        if operation != "tick":
            self._render(self._audit_snapshot)

    def _audit_tick(self):
        if self._audit_future is not None:
            if not self._audit_future.done():
                return
            snapshot, error = self._audit_future.result()
            operation = self._audit_operation
            self._audit_future, self._audit_operation = None, None
            self._audit_snapshot = snapshot
            if error or operation != "tick":
                self.error_label.setText(error)
            if error and operation != "tick":
                self._close_requested = False
            if self._audit_queued is not None:
                operation, args, kwargs = self._audit_queued
                self._audit_queued = None
                self._audit_send(operation, *args, **kwargs)
            self._render(snapshot)
            if self._close_requested and not self._audit_busy():
                self.close()
            return
        if self._audit_snapshot.match_status in ("RUNNING", "TIEBREAKER") and self._audit_snapshot.audit_status == "COMMITTED":
            self._audit_send("tick")

    def _submit(self, command: Callable[[], ManualMatchSnapshot], *, refresh: bool = False) -> None:
        try:
            snapshot = command()
        except ValueError as error:
            self.error_label.setText(str(error))
            snapshot = self.controller.snapshot
        else:
            if not refresh:
                self.error_label.clear()
        self._render(snapshot)

    def _refresh(self) -> None:
        if self._audit_worker is not None:
            self._audit_tick()
            return
        self._poll_capture()
        self._submit(self.controller.refresh, refresh=True)

    def _add_live_controls(self, layout):
        row = QHBoxLayout()
        self.target_windows = QComboBox()
        self.target_windows.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.target_windows.setMinimumContentsLength(18)
        self.refresh_windows_button = QPushButton("Refresh windows")
        row.addWidget(self.target_windows, 1)
        row.addWidget(self.refresh_windows_button)
        layout.addLayout(row)
        self.capture_status = QLabel()
        self.capture_status.setWordWrap(True)
        layout.addWidget(self.capture_status)
        self.recognition_status = QLabel()
        self.recognition_status.setWordWrap(True)
        layout.addWidget(self.recognition_status)
        self.pending_choices = QComboBox()
        self.pending_choices.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pending_choices.setMinimumContentsLength(18)
        self.pending_choices.setAccessibleName("Pending opponent suggestions")
        layout.addWidget(self.pending_choices)
        actions = QHBoxLayout()
        self.confirm_button = QPushButton("Confirm")
        self.reject_button = QPushButton("Reject")
        self.manual_choice_button = QPushButton("Unknown / Manual selection")
        for button in (self.confirm_button, self.reject_button, self.manual_choice_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.pending_choices.currentIndexChanged.connect(self._update_suggestion_buttons)
        self.refresh_windows_button.clicked.connect(self._load_windows)
        self.confirm_button.clicked.connect(lambda: self._review_suggestion("confirm"))
        self.reject_button.clicked.connect(lambda: self._review_suggestion("reject"))
        self.manual_choice_button.clicked.connect(lambda: self._review_suggestion("pick"))
        self._load_windows()
        if self._require_capture:
            self.target_windows.currentIndexChanged.connect(lambda _index: self._render(self._visible_snapshot()))
        self._render_suggestions()

    def _load_windows(self):
        selected = self.target_windows.currentData()
        self.target_windows.clear()
        prompt = "Select the game window for automatic tracking" if self._require_capture else "Manual only — select a window for live capture"
        self.target_windows.addItem(prompt, None)
        try:
            for target in self._live.windows():
                self.target_windows.addItem(f"{target.title} · PID {target.pid} · HWND 0x{target.hwnd:X}", target)
        except (ValueError, OSError) as error:
            self.capture_status.setText(str(error))
        else:
            self.capture_status.setText("Select the game client, then click Start.")
        if selected is not None:
            for index in range(1, self.target_windows.count()):
                if self.target_windows.itemData(index) == selected:
                    self.target_windows.setCurrentIndex(index)
                    break

    def _start_match(self):
        self._live_update = None
        self._inbox = SuggestionInbox()
        target = self.target_windows.currentData() if self._live is not None else None
        if target is not None and not self._live.wait_stopped(0):
            raise ValueError("Previous capture is still stopping. Try Start again.")
        snapshot = self.controller.start_match()
        if target is None:
            if self._live is not None:
                self.capture_status.setText("Manual mode")
            return snapshot
        self._live_running = True
        self._live_update = LiveUpdate("STARTING")
        self._live.start(target, str(snapshot.session_id), snapshot.generation, snapshot.last_updated_monotonic_ns)
        return snapshot

    def _end_match(self):
        if self._live_running:
            self._poll_capture()
            self._live.stop()
            self._live_running = False
            self._inbox = SuggestionInbox()
            if self._live_update.balance_available:
                self.capture_status.setText("Capture stopped. Final snapshot.")
            else:
                self.capture_status.setText(f"Capture stopped. {self._live_update.detail or self._live_update.status}")
        return self.controller.end_match()

    def _poll_capture(self):
        if not self._live_running:
            return
        if self._live_update.status == "REVIEW_BACKLOG":
            return
        update = self._live.poll()
        if update.balance_available:
            try:
                for suggestion in update.suggestions:
                    if suggestion.side != "TOP_RED":
                        continue
                    if suggestion.card_id is None:
                        self._inbox.accept((suggestion,))
                    else:
                        self.controller.confirm_detected_play(
                            suggestion.card_id, suggestion.match_time_ns, command_id=suggestion.suggestion_id)
            except ValueError as error:
                self._live.stop()
                update = LiveUpdate("REVIEW_BACKLOG", str(error))
        if not update.balance_available:
            self._inbox = SuggestionInbox()
        self._live_update = update
        self.capture_status.setText(update.detail or f"{update.status} · {update.frame_count} frames processed")

    def _review_items(self):
        if self._audit_worker is not None:
            return self._audit_snapshot.pending_reviews
        return self._inbox.pending

    def _render_suggestions(self):
        pending = self._review_items()
        if pending != self._shown_suggestions or not self.pending_choices.count():
            selected = self.pending_choices.currentData()
            self.pending_choices.clear()
            if not pending:
                self.pending_choices.addItem("No pending suggestions", None)
            named = [item for item in pending if item.card_id]
            summary = f"Recognized plays charged automatically · {len(pending)} unresolved"
            if named:
                latest = max(named, key=lambda item: (item.match_time_ns if self._audit_worker is None
                                                     else item.effective_match_time_ns))
                summary += f" · {self.controller.cards.get(latest.card_id).name}"
            self.recognition_status.setText(summary)
            for item in sorted(pending, key=lambda item: item.card_id is None):
                try:
                    name = self.controller.cards.get(item.card_id).name if item.card_id else "Unknown"
                except KeyError:
                    name = item.card_id
                if self._audit_worker is None:
                    label = (f"{name} · candidate {item.confidence:.0%} · {item.side} · "
                             f"{format_match_time(item.match_time_ns, precise=True)} · {item.status}")
                    key = item.suggestion_id
                else:
                    identity = f" · card {float(item.card_confidence):.0%}" if item.card_id else ""
                    label = (f"{name}{identity} · candidate {float(item.event_confidence):.0%} · TOP_RED · "
                             f"{format_match_time(item.effective_match_time_ns, precise=True)} · Pending")
                    key = item.event_id
                self.pending_choices.addItem(label, key)
            if selected is not None:
                index = self.pending_choices.findData(selected)
                if index >= 0:
                    self.pending_choices.setCurrentIndex(index)
            self._shown_suggestions = pending
        self._update_suggestion_buttons()

    def _update_suggestion_buttons(self):
        key = self.pending_choices.currentData()
        if self._audit_worker is None:
            item = self._inbox.get(key)
            active = (self._live_running and self._live_update.balance_available
                      and self.controller.snapshot.match_status == "RUNNING")
        else:
            item = next((p for p in self._review_items() if p.event_id == key), None)
            active = self._audit_snapshot.match_status == "RUNNING" and self._audit_can_edit()
        self.confirm_button.setEnabled(bool(active and item and item.card_id))
        self.reject_button.setEnabled(bool(active and item))
        self.manual_choice_button.setEnabled(bool(active and item))

    def _review_suggestion(self, action):
        key = self.pending_choices.currentData()
        snapshot = self._audit_snapshot
        if self._audit_worker is not None:
            reviewed = next((p for p in snapshot.pending_reviews if p.event_id == key), None)
            if reviewed is None:
                return
            if action == "reject":
                self._audit_send("reject_event", key, observed=snapshot, reviewed=reviewed)
                return
        else:
            self._poll_capture()
            if not self._live_running or not self._live_update.balance_available or not self._inbox.get(key):
                self._render(self.controller.snapshot)
                return
            if action == "reject":
                self._inbox.reject(key)
                self._render(self.controller.snapshot)
                return
        card_id = None
        if action == "pick":
            dialog = QDialog(self)
            dialog.setWindowTitle("Select the opponent card")
            form = QFormLayout(dialog)
            cards = QComboBox(dialog)
            cards.addItem("Select a card", None)
            for card in self.controller.cards.enabled_cards:
                cards.addItem(f"{card.name} · {card.base_elixir_cost}", card.card_id)
            form.addRow("Card", cards)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
            cards.currentIndexChanged.connect(lambda index:
                buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(index > 0))
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addRow(buttons)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            card_id = cards.currentData()
            if self._audit_worker is None:
                self._poll_capture()
                if not self._live_update.balance_available:
                    self._render(self.controller.snapshot)
                    return
        if self._audit_worker is not None:
            self._audit_send("confirm_event", key, observed=snapshot, reviewed=reviewed, card_id=card_id)
        else:
            self._submit(lambda: self._inbox.confirm(key, self.controller, card_id))

    def _audit_busy(self):
        return self._audit_queued is not None or self._audit_operation not in (None, "tick")

    def _audit_can_edit(self):
        return (not self._close_requested and not self._audit_busy()
                and self._audit_snapshot.audit_status == "COMMITTED")

    def _render(self, snapshot: ManualMatchSnapshot) -> None:
        if snapshot.match_status == "TIEBREAKER" and self._live_running:
            self._live.stop()
            self._live_running = False
            self._live_update = LiveUpdate("STOPPED")
            self._inbox = SuggestionInbox()
            self.capture_status.setText("Capture stopped · Tiebreaker is out of scope")
        self.clock_warning.setText(snapshot.clock_calibration_status)
        self.elapsed_label.setText(snapshot.elapsed_time_display)
        estimate = display_estimate(snapshot, self._live_update)
        if snapshot.capture_status == "FAILED":
            estimate = None
        self.elixir_label.setText(f"{_display_elixir(estimate)} / {self.controller.rules.maximum_elixir}")
        status = f"{snapshot.match_status} · {snapshot.calculation_status}"
        if self._audit_worker is not None:
            status += f" · AUDIT {snapshot.audit_status}"
            if snapshot.audit_detail:
                status += f" · {snapshot.audit_detail}"
        self.status_label.setText(status)
        rules_text = snapshot.rules_status
        history_text = ""
        if snapshot.rules_status == "RULES_OUT_OF_SCOPE":
            rules_text = TIEBREAKER_WARNING
            if snapshot.last_valid_elixir_time_ns is not None:
                at = format_match_time(snapshot.last_valid_elixir_time_ns, precise=True)
                history_text = f"Historical estimate: {_display_elixir(snapshot.last_valid_elixir)} at {at}"
        elif snapshot.phase_name is not None:
            rules_text += f" · {snapshot.phase_name}"
        if snapshot.incomplete_live_observation and estimate is not None:
            history_text = "Capture gap · estimate uses recorded plays only; unseen plays may be missing."
        elif snapshot.capture_status == "STARTING" and estimate is not None:
            history_text = "Waiting for the first game frame."
        self.rules_label.setText(rules_text)
        self.history_label.setText(history_text)
        self.history_label.setVisible(bool(history_text))

        running = snapshot.match_status == "RUNNING"
        active = running or snapshot.match_status == "TIEBREAKER"
        can_start = self._audit_worker is None or (
            not self._close_requested and not self._audit_busy() and snapshot.audit_status in ("READY", "COMMITTED")
        )
        if self._require_capture:
            can_start = can_start and self.target_windows.currentData() is not None
        can_edit = self._audit_worker is None or self._audit_can_edit()
        self.start_button.setEnabled(not active and can_start)
        self.end_button.setEnabled(active and can_edit)
        for button in self.card_buttons.values():
            button.setEnabled(running and can_edit and (not self._live_running or self._live_update.balance_available))
        if self._live is not None:
            self.target_windows.setEnabled(not active)
            self.refresh_windows_button.setEnabled(not active)
            if self._audit_worker is not None:
                if self._require_capture and not active and not snapshot.capture_status:
                    self.capture_status.setText("Select the game window, then click Start to track plays automatically.")
                else:
                    self.capture_status.setText(snapshot.capture_detail or snapshot.capture_status)
                if snapshot.capture_status == "WINDOW_OCCLUDED" and running:
                    now = monotonic_ns()
                    if now >= self._next_dock_check_ns:
                        self._next_dock_check_ns = now + NS_PER_SECOND
                        self._dock_selected_panel()
            self._render_suggestions()
        if self._audit_worker is None:
            if active and not self.refresh_timer.isActive():
                self.refresh_timer.start()
            elif not active:
                self.refresh_timer.stop()

        if self._shown_plays != snapshot.recent_confirmed_plays:
            self._set_plays(snapshot.recent_confirmed_plays)
        self._update_correction_button()

    def _selected_play(self) -> ManualPlaySnapshot | None:
        rows = self.plays_table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._shown_plays[rows[0].row()]

    def _update_correction_button(self) -> None:
        self.correct_button.setEnabled(
            self._visible_snapshot().match_status == "RUNNING" and self._selected_play() is not None
            and (self._audit_worker is None or self._audit_can_edit())
        )

    def _set_plays(self, plays: tuple[ManualPlaySnapshot, ...]) -> None:
        selected = self._selected_play()
        self.plays_table.blockSignals(True)
        try:
            self.plays_table.clearSelection()
            self._shown_plays = plays
            self.plays_table.setRowCount(len(plays))
            for row, play in enumerate(plays):
                values = (
                    play.card_name, str(play.cost) if play.cost is not None else "—",
                    format_match_time(play.match_time_ns, precise=True),
                    play.status,
                )
                for column, value in enumerate(values):
                    self.plays_table.setItem(row, column, QTableWidgetItem(value))
                if selected is not None and selected.event_id == play.event_id:
                    self.plays_table.selectRow(row)
        finally:
            self.plays_table.blockSignals(False)

    def _correct_selection(self) -> None:
        play = self._selected_play()
        snapshot = self._audit_snapshot
        if play is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Correct play")
        form = QFormLayout(dialog)
        cards = QComboBox(dialog)
        for card in self.controller.cards.enabled_cards:
            cards.addItem(f"{card.name} · {card.base_elixir_cost}", card.card_id)
        cards.setCurrentIndex(cards.findData(play.card_id))
        seconds, fraction = divmod(play.match_time_ns, NS_PER_SECOND)
        time_input = QLineEdit(f"{seconds}.{fraction:09d}", dialog)
        form.addRow("Card", cards)
        form.addRow("Deployment time (seconds)", time_input)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        def apply_edit() -> ManualMatchSnapshot:
            corrected_time = _deployment_time_ns(time_input.text())
            card_id = cards.currentData()
            if card_id == play.card_id and corrected_time == play.match_time_ns:
                return self.controller.refresh()
            return self.controller.correct_manual_play(
                play.event_id,
                card_id=card_id if card_id != play.card_id else None,
                match_time_ns=corrected_time if corrected_time != play.match_time_ns else None,
            )

        if self._audit_worker is None:
            self._submit(apply_edit)
            return
        try:
            corrected_time = _deployment_time_ns(time_input.text())
        except ValueError as error:
            self.error_label.setText(str(error))
            return
        card_id = cards.currentData()
        if card_id != play.card_id or corrected_time != play.match_time_ns:
            self._audit_send("correct_event", play.event_id, observed=snapshot, reviewed=play,
                             card_id=card_id if card_id != play.card_id else None,
                             match_time_ns=corrected_time if corrected_time != play.match_time_ns else None)

    def closeEvent(self, event) -> None:
        if self._audit_worker is not None and self._audit_busy():
            self._close_requested = True
            self._render(self._audit_snapshot)
            event.ignore()
            return
        self.refresh_timer.stop()
        if self._live is not None and self._audit_worker is None:
            self._live.stop()
        super().closeEvent(event)
