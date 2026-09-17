"""Typed identifiers used by the domain."""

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


@dataclass(frozen=True, slots=True)
class DetectionId:
    value: UUID

    @classmethod
    def parse(cls, text: str) -> "DetectionId":
        try:
            return cls(UUID(text))
        except (ValueError, AttributeError) as exc:
            raise ValueError("DetectionId must be a valid UUID") from exc

    @classmethod
    def new(cls) -> "DetectionId":
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class DecisionId:
    value: UUID

    @classmethod
    def parse(cls, text: str) -> "DecisionId":
        try:
            return cls(UUID(text))
        except (ValueError, AttributeError) as exc:
            raise ValueError("DecisionId must be a valid UUID") from exc

    @classmethod
    def new(cls) -> "DecisionId":
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class EventId:
    value: UUID

    @classmethod
    def parse(cls, text: str) -> "EventId":
        try:
            return cls(UUID(text))
        except (ValueError, AttributeError) as exc:
            raise ValueError("EventId must be a valid UUID") from exc

    @classmethod
    def new(cls) -> "EventId":
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class ActionId:
    value: UUID

    @classmethod
    def parse(cls, text: str) -> "ActionId":
        try:
            return cls(UUID(text))
        except (ValueError, AttributeError) as exc:
            raise ValueError("ActionId must be a valid UUID") from exc

    @classmethod
    def new(cls) -> "ActionId":
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class ClockObservationId:
    value: UUID

    @classmethod
    def parse(cls, text: str) -> "ClockObservationId":
        try:
            return cls(UUID(text))
        except (ValueError, AttributeError) as exc:
            raise ValueError("ClockObservationId must be a valid UUID") from exc

    @classmethod
    def new(cls) -> "ClockObservationId":
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class ClockDecisionId:
    value: UUID

    @classmethod
    def parse(cls, text: str) -> "ClockDecisionId":
        try:
            return cls(UUID(text))
        except (ValueError, AttributeError) as exc:
            raise ValueError("ClockDecisionId must be a valid UUID") from exc

    @classmethod
    def new(cls) -> "ClockDecisionId":
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)
