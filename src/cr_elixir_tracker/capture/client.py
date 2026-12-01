"""Small capture contract shared by the native backend and the live adapter."""

from dataclasses import dataclass
from time import monotonic_ns

import numpy as np


SUPPORTED_CLIENT_SIZES = ((675, 1200), (1920, 1200))


class CaptureError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, slots=True)
class WindowTarget:
    hwnd: int
    pid: int
    title: str


@dataclass(frozen=True, slots=True)
class ClientRect:
    left: int
    top: int
    width: int
    height: int

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height


@dataclass(frozen=True, slots=True, eq=False)
class ClientFrame:
    image: np.ndarray
    sequence: int
    captured_ns: int


class WindowGrabber:
    """Owns sequence and timestamp for a single selected client and run."""

    def __init__(self, backend, target: WindowTarget, *, clock=monotonic_ns):
        self.backend = backend
        self.target = target
        self.clock = clock
        self.size = None
        self.sequence = 0
        self.last_capture_ns = -1

    def sample(self) -> ClientFrame:
        try:
            rect = self.backend.client_rect(self.target)
            if rect.size not in SUPPORTED_CLIENT_SIZES:
                raise CaptureError("UNSUPPORTED_RESOLUTION", f"Client is {rect.width} x {rect.height} physical pixels")
            if self.size is not None and rect.size != self.size:
                raise CaptureError("RESIZED", "Client size changed during the match. Select Start again after End.")
            stamp = self.clock()
            if type(stamp) is not int or stamp <= self.last_capture_ns:
                raise CaptureError("CAPTURE_FAILED", "Capture timestamps must strictly increase.")
            image = self.backend.grab(rect)
            if self.backend.client_rect(self.target) != rect:
                raise CaptureError("WINDOW_MOVED", "Client bounds changed during capture.")
            if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                    or image.shape != (rect.height, rect.width, 3)):
                raise CaptureError("CAPTURE_FAILED", "Capture did not return the exact client size in BGR.")
        except OSError as error:
            raise CaptureError("CAPTURE_FAILED", str(error)) from error
        self.size = rect.size
        frame = ClientFrame(image, self.sequence, stamp)
        self.sequence += 1
        self.last_capture_ns = stamp
        return frame

