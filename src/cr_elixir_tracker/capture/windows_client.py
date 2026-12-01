"""Native Win32 visible client capture, in physical desktop pixels.

GDI samples the selected client rectangle. Occlusion of the game view,
clipping and invalid window state are reported before sampling.
"""

from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import os

import numpy as np

from .client import (
    LETTERBOXED_CLIENT_SIZE,
    LETTERBOXED_PROTECTED_X,
    CaptureError,
    ClientRect,
    WindowTarget,
)


_VERIFIED_LETTERBOXED_GAME_TITLE = "部落冲突：皇室战争"


class _BitmapInfo(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
        ("planes", wt.WORD), ("bits", wt.WORD), ("compression", wt.DWORD),
        ("image_size", wt.DWORD), ("x_resolution", wt.LONG), ("y_resolution", wt.LONG),
        ("used", wt.DWORD), ("important", wt.DWORD), ("colors", wt.DWORD * 1),
    ]


class WindowsClientBackend:
    def __init__(self):
        if os.name != "nt":
            raise CaptureError("UNSUPPORTED_PLATFORM", "Live capture requires Windows.")
        user = ct.WinDLL("user32", use_last_error=True)
        gdi = ct.WinDLL("gdi32", use_last_error=True)
        dwm = ct.WinDLL("dwmapi", use_last_error=True)
        self._callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def bind(dll, name, result, *args):
            fn = getattr(dll, name)
            fn.restype = result
            fn.argtypes = args
            setattr(self, "_" + name, fn)

        for name in ("IsWindow", "IsWindowVisible", "IsIconic"):
            bind(user, name, wt.BOOL, wt.HWND)
        bind(user, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, ct.c_int, ct.c_int,
             ct.c_int, ct.c_int, wt.UINT)
        bind(user, "SetForegroundWindow", wt.BOOL, wt.HWND)
        bind(user, "EnumWindows", wt.BOOL, self._callback, wt.LPARAM)
        bind(user, "GetWindowTextW", ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int)
        bind(user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
        bind(user, "GetClientRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
        bind(user, "GetWindowRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
        bind(user, "ClientToScreen", wt.BOOL, wt.HWND, ct.POINTER(wt.POINT))
        bind(user, "SetThreadDpiAwarenessContext", wt.HANDLE, wt.HANDLE)
        bind(user, "GetWindow", wt.HWND, wt.HWND, wt.UINT)
        bind(user, "GetSystemMetrics", ct.c_int, ct.c_int)
        bind(user, "GetDC", wt.HDC, wt.HWND)
        bind(user, "ReleaseDC", ct.c_int, wt.HWND, wt.HDC)
        bind(dwm, "DwmGetWindowAttribute", wt.LONG, wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD)
        bind(gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)
        bind(gdi, "DeleteDC", wt.BOOL, wt.HDC)
        bind(gdi, "DeleteObject", wt.BOOL, wt.HANDLE)
        bind(gdi, "SelectObject", wt.HANDLE, wt.HDC, wt.HANDLE)
        bind(gdi, "CreateDIBSection", wt.HANDLE, wt.HDC, ct.POINTER(_BitmapInfo), wt.UINT,
             ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD)
        bind(gdi, "BitBlt", wt.BOOL, wt.HDC, ct.c_int, ct.c_int, ct.c_int, ct.c_int,
             wt.HDC, ct.c_int, ct.c_int, wt.DWORD)
        bind(gdi, "GdiFlush", wt.BOOL)

    @contextmanager
    def _physical_pixels(self):
        previous = self._SetThreadDpiAwarenessContext(ct.c_void_p(-4))  # Per-monitor aware V2
        if not previous:
            raise CaptureError("DPI_UNAVAILABLE", "Could not switch to physical coordinate space.")
        try:
            yield
        finally:
            self._SetThreadDpiAwarenessContext(previous)

    def _pid(self, hwnd):
        pid = wt.DWORD()
        self._GetWindowThreadProcessId(hwnd, ct.byref(pid))
        return pid.value

    def _visible(self, hwnd):
        cloaked = wt.DWORD()
        self._DwmGetWindowAttribute(hwnd, 14, ct.byref(cloaked), ct.sizeof(cloaked))
        return self._IsWindowVisible(hwnd) and not cloaked.value

    def windows(self) -> tuple[WindowTarget, ...]:
        found = []

        @self._callback
        def visit(hwnd, _):
            pid = self._pid(hwnd)
            if pid and pid != os.getpid() and self._visible(hwnd):
                title = ct.create_unicode_buffer(512)
                if self._GetWindowTextW(hwnd, title, len(title)) and title.value.strip():
                    found.append(WindowTarget(hwnd, pid, title.value))
            return True

        if not self._EnumWindows(visit, 0):
            raise CaptureError("WINDOW_ENUMERATION_FAILED", "Could not enumerate top-level windows.")
        return tuple(sorted(found, key=lambda target: (target.title.casefold(), target.pid, target.hwnd)))

    def present_target(self, target: WindowTarget):
        """Request foreground once on the user's Start click. Windows may decline."""
        if self._IsWindow(target.hwnd) and self._pid(target.hwnd) == target.pid:
            self._SetForegroundWindow(target.hwnd)

    def _client_geometry(self, target):
        hwnd = target.hwnd
        if not self._IsWindow(hwnd) or self._pid(hwnd) != target.pid:
            raise CaptureError("WINDOW_CLOSED", "The selected window closed or was replaced.")
        if self._IsIconic(hwnd):
            raise CaptureError("MINIMIZED", "Restore the selected window.")
        if not self._visible(hwnd):
            raise CaptureError("WINDOW_HIDDEN", "The selected window is hidden.")
        bounds = wt.RECT()
        if not self._GetClientRect(hwnd, ct.byref(bounds)):
            raise CaptureError("WINDOW_INACCESSIBLE", "Cannot read the selected client rectangle.")
        first = wt.POINT(bounds.left, bounds.top)
        last = wt.POINT(bounds.right, bounds.bottom)
        if not (self._ClientToScreen(hwnd, ct.byref(first)) and self._ClientToScreen(hwnd, ct.byref(last))):
            raise CaptureError("WINDOW_INACCESSIBLE", "Cannot map client corners to screen pixels.")
        left, top, width, height = (self._GetSystemMetrics(i) for i in (76, 77, 78, 79))
        if not (left <= first.x < last.x <= left+width and top <= first.y < last.y <= top+height):
            raise CaptureError("WINDOW_OFFSCREEN", "Move the full client rectangle onto the desktop.")
        return ClientRect(first.x, first.y, last.x-first.x, last.y-first.y)

    def dock_panel(self, target: WindowTarget, panel_hwnd: int):
        """Fit our panel's physical outer frame in the closest verified black sidebar."""
        if target.title != _VERIFIED_LETTERBOXED_GAME_TITLE or self._pid(panel_hwnd) != os.getpid():
            return
        with self._physical_pixels():
            try:
                client = self._client_geometry(target)
            except CaptureError:
                return  # The capture worker reports the original target error.
            panel = wt.RECT()
            if client.size != LETTERBOXED_CLIENT_SIZE or not self._GetWindowRect(panel_hwnd, ct.byref(panel)):
                return
            left, right = (client.left + x for x in LETTERBOXED_PROTECTED_X)
            if (panel.right <= left or panel.left >= right or panel.bottom <= client.top
                    or panel.top >= client.top + client.height):
                return
            if panel.left + panel.right <= left + right:
                start, end = client.left, left
            else:
                start, end = right, client.left + client.width
            width = min(panel.right - panel.left, end - start - 16)
            x = start + (end - start - width) // 2
            # SWP_NOZORDER | SWP_NOACTIVATE. Only this process's panel is moved.
            self._SetWindowPos(panel_hwnd, None, x, panel.top, width, panel.bottom - panel.top, 0x14)

    def client_rect(self, target: WindowTarget) -> ClientRect:
        with self._physical_pixels():
            hwnd = target.hwnd
            rect = self._client_geometry(target)
            first = wt.POINT(rect.left, rect.top)
            last = wt.POINT(rect.left + rect.width, rect.top + rect.height)
            protected_left, protected_right = first.x, last.x
            if rect.size == LETTERBOXED_CLIENT_SIZE and target.title == _VERIFIED_LETTERBOXED_GAME_TITLE:
                left_inset, right_edge = LETTERBOXED_PROTECTED_X
                protected_left = first.x + left_inset
                protected_right = first.x + right_edge
            # Walking windows above the target is deliberately conservative. A
            # translucent window intersecting the protected area can suspend capture.
            own_sidebar_windows = []
            higher = self._GetWindow(hwnd, 3)  # GW_HWNDPREV
            seen = set()
            while higher and higher not in seen:
                seen.add(higher)
                if self._visible(higher) and not self._IsIconic(higher):
                    outer = wt.RECT()
                    if self._GetWindowRect(higher, ct.byref(outer)):
                        x1, y1 = max(first.x, outer.left), max(first.y, outer.top)
                        x2, y2 = min(last.x, outer.right), min(last.y, outer.bottom)
                        if x1 < x2 and y1 < y2:
                            if protected_left < x2 and x1 < protected_right:
                                raise CaptureError("WINDOW_OCCLUDED",
                                    f"PID {self._pid(higher)} covers the game. Bring the game to the front "
                                    "and keep the panel beside it. Retrying automatically.")
                            if self._pid(higher) == os.getpid():
                                own_sidebar_windows.append(
                                    (x1 - first.x, y1 - first.y, x2 - first.x, y2 - first.y)
                                )
                higher = self._GetWindow(higher, 3)
            return ClientRect(rect.left, rect.top, rect.width, rect.height, tuple(own_sidebar_windows))

    def grab(self, rect: ClientRect) -> np.ndarray:
        with self._physical_pixels():
            desktop = self._GetDC(None)
            if not desktop:
                raise CaptureError("CAPTURE_FAILED", "Could not open the desktop drawing context.")
            memory = bitmap = previous = None
            try:
                memory = self._CreateCompatibleDC(desktop)
                if not memory:
                    raise CaptureError("CAPTURE_FAILED", "Could not allocate a capture context.")
                info = _BitmapInfo()
                info.size = 40  # BITMAPINFOHEADER, excluding the optional palette
                info.width, info.height, info.planes, info.bits = rect.width, -rect.height, 1, 32
                bits = ct.c_void_p()
                bitmap = self._CreateDIBSection(desktop, ct.byref(info), 0, ct.byref(bits), None, 0)
                if not bitmap or not bits.value:
                    raise CaptureError("CAPTURE_FAILED", "Could not allocate the client pixels.")
                previous = self._SelectObject(memory, bitmap)
                if not previous or previous == ct.c_void_p(-1).value:
                    previous = None
                    raise CaptureError("CAPTURE_FAILED", "Could not select the capture bitmap.")
                if not self._BitBlt(memory, 0, 0, rect.width, rect.height,
                                    desktop, rect.left, rect.top, 0x00CC0020) or not self._GdiFlush():
                    raise CaptureError("CAPTURE_FAILED", "Could not read the selected client pixels.")
                data = (ct.c_ubyte * (rect.height * rect.width * 4)).from_address(bits.value)
                image = np.ctypeslib.as_array(data).reshape(rect.height, rect.width, 4)[:, :, :3].copy()
                if not np.any(image):
                    raise CaptureError("CAPTURE_FAILED", "The selected client returned a black frame.")
                return image
            finally:
                if previous:
                    self._SelectObject(memory, previous)
                if bitmap:
                    self._DeleteObject(bitmap)
                if memory:
                    self._DeleteDC(memory)
                self._ReleaseDC(None, desktop)

