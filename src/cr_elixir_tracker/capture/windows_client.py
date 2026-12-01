"""Native Win32 visible client capture, in physical desktop pixels.

GDI samples only the selected client rectangle. Occlusion, clipping and invalid
window state are reported rather than passed to Vision as usable frames.
"""

from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import os

import numpy as np

from .client import CaptureError, ClientRect, WindowTarget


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

    def client_rect(self, target: WindowTarget) -> ClientRect:
        with self._physical_pixels():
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
            # Walking windows above the target is deliberately conservative. A
            # translucent window with intersecting bounds can also suspend capture.
            higher = self._GetWindow(hwnd, 3)  # GW_HWNDPREV
            seen = set()
            while higher and higher not in seen:
                seen.add(higher)
                if self._visible(higher) and not self._IsIconic(higher):
                    outer = wt.RECT()
                    if (self._GetWindowRect(higher, ct.byref(outer))
                            and first.x < outer.right and outer.left < last.x
                            and first.y < outer.bottom and outer.top < last.y):
                        raise CaptureError("WINDOW_OCCLUDED", "Keep the game client uncovered; place the panel beside it.")
                higher = self._GetWindow(higher, 3)
            return ClientRect(first.x, first.y, last.x-first.x, last.y-first.y)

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

