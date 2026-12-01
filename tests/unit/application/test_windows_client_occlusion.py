from contextlib import nullcontext
from os import getpid

import numpy as np
import pytest

from cr_elixir_tracker.capture.client import CaptureError, ClientRect, WindowGrabber, WindowTarget
from cr_elixir_tracker.capture.windows_client import WindowsClientBackend


GAME_TITLE = "部落冲突：皇室战争"
GAME_HWND = 17
ABOVE_HWND = 18


class ClientWithWindowAbove(WindowsClientBackend):
    """Run the real client geometry checks with fixed Win32 responses."""

    def __init__(self, size, overlap):
        self.size = size
        self.overlap = overlap
        self.grabbed = []

    def _physical_pixels(self):
        return nullcontext()

    def _IsWindow(self, hwnd):
        return hwnd == GAME_HWND

    def _pid(self, hwnd):
        return 21

    def _IsIconic(self, hwnd):
        return False

    def _visible(self, hwnd):
        return True

    def _GetClientRect(self, hwnd, rect):
        rect._obj.right, rect._obj.bottom = self.size
        return True

    def _ClientToScreen(self, hwnd, point):
        point._obj.x -= 1920
        return True

    def _GetSystemMetrics(self, index):
        return {76: -1920, 77: 0, 78: 3840, 79: 1200}[index]

    def _GetWindow(self, hwnd, command):
        return ABOVE_HWND if hwnd == GAME_HWND else None

    def _GetWindowRect(self, hwnd, rect):
        x1, y1, x2, y2 = self.overlap
        rect._obj.left, rect._obj.top = x1 - 1920, y1
        rect._obj.right, rect._obj.bottom = x2 - 1920, y2
        return True

    def grab(self, rect):
        self.grabbed.append(rect)
        return np.zeros((rect.height, rect.width, 3), dtype=np.uint8)


@pytest.mark.parametrize("overlap", [(0, 0, 1, 1), (0, 0, 610, 1200), (1310, 0, 1920, 1200)])
def test_letterboxed_game_allows_sidebar_overlap_and_keeps_original_size(overlap):
    backend = ClientWithWindowAbove((1920, 1200), overlap)
    target = WindowTarget(GAME_HWND, 21, GAME_TITLE)

    captured = WindowGrabber(backend, target).sample()

    assert backend.grabbed == [ClientRect(-1920, 0, 1920, 1200)]
    assert captured.image.shape == (1200, 1920, 3)


@pytest.mark.parametrize("overlap", [(609, 0, 611, 1), (1309, 1199, 1311, 1200), (960, 0, 961, 1)])
def test_letterboxed_game_blocks_overlap_entering_protected_viewport(overlap):
    backend = ClientWithWindowAbove((1920, 1200), overlap)

    with pytest.raises(CaptureError, match="WINDOW_OCCLUDED"):
        WindowGrabber(backend, WindowTarget(GAME_HWND, 21, GAME_TITLE)).sample()

    assert not backend.grabbed


@pytest.mark.parametrize("size,title", [((675, 1200), GAME_TITLE), ((1920, 1200), "Other client")])
def test_other_clients_keep_full_client_occlusion_check(size, title):
    backend = ClientWithWindowAbove(size, (0, 0, 1, 1))

    with pytest.raises(CaptureError, match="WINDOW_OCCLUDED"):
        WindowGrabber(backend, WindowTarget(GAME_HWND, 21, title)).sample()

    assert not backend.grabbed


@pytest.mark.parametrize("same_process", [False, True])
def test_only_tracked_apps_own_sidebar_overlap_is_passed_to_layout_check(same_process):
    backend = ClientWithWindowAbove((1920, 1200), (-8, -5, 540, 760))
    if same_process:
        backend._pid = lambda hwnd: getpid() if hwnd == ABOVE_HWND else 21
    captured = WindowGrabber(backend, WindowTarget(GAME_HWND, 21, GAME_TITLE)).sample()
    assert captured.sidebar_exclusions == (((0, 0, 540, 760),) if same_process else ())

class DockingDesktop(ClientWithWindowAbove):
    def __init__(self, overlap):
        super().__init__((1920, 1200), overlap)
        self.moves = []
        self.panel_pid = getpid()

    def _pid(self, hwnd):
        return self.panel_pid if hwnd == ABOVE_HWND else 21

    def _IsWindow(self, hwnd):
        return hwnd in (ABOVE_HWND, GAME_HWND)

    def _SetWindowPos(self, hwnd, after, x, y, width, height, flags):
        assert hwnd == ABOVE_HWND and flags & 4 and flags & 16
        self.moves.append((x, y, width, height))
        self.overlap = (x+1920, y, x+1920+width, y+height)
        return True


@pytest.mark.parametrize("before", [(6, 38, 612, 853), (1000, 10, 1740, 825)])
def test_dock_own_frame_before_sampling_and_preserve_game_pixels(before):
    backend = DockingDesktop(before)
    target = WindowTarget(GAME_HWND, 21, GAME_TITLE)
    with pytest.raises(CaptureError, match="WINDOW_OCCLUDED"):
        backend.client_rect(target)
    backend.dock_panel(target, ABOVE_HWND)
    assert len(backend.moves) == 1
    assert backend.overlap[1] == before[1]
    frame = WindowGrabber(backend, target).sample()
    assert frame.image.shape == (1200,1920,3) and frame.sidebar_exclusions
    assert backend.overlap[2] < 610 or backend.overlap[0] > 1310
    backend.dock_panel(target, ABOVE_HWND)
    assert len(backend.moves) == 1


@pytest.mark.parametrize("case", ["other-process", "different-title", "portrait", "other-monitor"])
def test_docking_only_moves_tracker_on_verified_game_layout(case):
    backend = DockingDesktop((6, 38, 612, 853))
    title = GAME_TITLE
    if case == "other-process":
        backend.panel_pid = getpid()+1
    if case == "different-title":
        title = "Other client"
    if case == "portrait":
        backend.size = (675, 1200)
    if case == "other-monitor":
        backend.overlap = (1920,0,2450,815)
    backend.dock_panel(WindowTarget(GAME_HWND,21,title), ABOVE_HWND)
    assert backend.moves == []
