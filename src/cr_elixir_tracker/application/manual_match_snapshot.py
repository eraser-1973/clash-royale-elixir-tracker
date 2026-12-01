"""Immutable display data for the manual match application."""

from dataclasses import dataclass
from fractions import Fraction

from cr_elixir_tracker.domain.ids import EventId, SessionId
from cr_elixir_tracker.domain.timeline import PendingReviewItem

NS_PER_SECOND = 1_000_000_000
MANUAL_CLOCK_WARNING = "MANUAL CLOCK — NOT OCR CALIBRATED"
TIEBREAKER_WARNING = "TIEBREAKER — ELIXIR ESTIMATION NOT CONFIGURED"


def format_match_time(nanoseconds: int, *, precise: bool = False) -> str:
    seconds, subsecond = divmod(nanoseconds, NS_PER_SECOND)
    minutes, seconds = divmod(seconds, 60)
    text = f"{minutes:02d}:{seconds:02d}"
    return f"{text}.{subsecond:09d}" if precise else text


@dataclass(frozen=True, slots=True)
class ManualPlaySnapshot:
    event_id: EventId
    card_id: str
    card_name: str
    cost: int | None
    match_time_ns: int
    status: str


@dataclass(frozen=True, slots=True)
class ManualMatchSnapshot:
    match_status: str = "IDLE"
    session_id: SessionId | None = None
    generation: int = 0
    match_time_ns: int = 0
    elapsed_time_display: str = "00:00"
    estimated_elixir: Fraction | None = None
    raw_estimated_elixir: Fraction | None = None
    physical_display_elixir: Fraction | None = None
    calculation_status: str = "NOT_STARTED"
    rules_status: str = "NOT_STARTED"
    clock_calibration_status: str = MANUAL_CLOCK_WARNING
    recent_confirmed_plays: tuple[ManualPlaySnapshot, ...] = ()
    last_valid_elixir_time_ns: int | None = None
    last_updated_monotonic_ns: int | None = None
    last_valid_elixir: Fraction | None = None
    phase_name: str | None = None
    audit_revision: int = 0
    audit_status: str = ""
    audit_detail: str = ""
    pending_reviews: tuple[PendingReviewItem, ...] = ()
    capture_status: str = ""
    capture_detail: str = ""
    incomplete_live_observation: bool = False
