"""Windows native ctypes SendInput driver implementation."""

from __future__ import annotations

import ctypes
import time
from typing import Literal

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120

_WIN_VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "option": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "escape": 0x1B,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "page_up": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "page_down": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "super": 0x5B,
    "meta": 0x5B,
    "command": 0x5B,
    "cmd": 0x5B,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("union", _INPUT_UNION),
    ]


def build_win32_mouse_input(flags: int, dx: int = 0, dy: int = 0, mouse_data: int = 0) -> _INPUT:
    """Build a Win32 ``INPUT`` struct for a mouse event."""
    inp = _INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = _MOUSEINPUT(
        dx=int(dx),
        dy=int(dy),
        mouseData=int(mouse_data) & 0xFFFFFFFF,
        dwFlags=int(flags),
        time=0,
        dwExtraInfo=0,
    )
    return inp


def build_win32_key_input(
    vk: int, key_up: bool = False, scan: int = 0, extra_flags: int = 0
) -> _INPUT:
    """Build a Win32 ``INPUT`` struct for a keyboard event."""
    flags = int(extra_flags) | (KEYEVENTF_KEYUP if key_up else 0)
    inp = _INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = _KEYBDINPUT(
        wVk=int(vk) & 0xFFFF,
        wScan=int(scan) & 0xFFFF,
        dwFlags=flags,
        time=0,
        dwExtraInfo=0,
    )
    return inp


class Win32DriverMixin:
    """Windows SendInput helpers mixed into :class:`InputDriver`."""

    @staticmethod
    def _win32_send_inputs(inputs: list[_INPUT]) -> int:
        arr_type = _INPUT * len(inputs)
        arr = arr_type(*inputs)
        return int(ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT)))  # type: ignore[attr-defined]

    @staticmethod
    def _win32_get_cursor_pos() -> tuple[int, int] | None:
        try:
            pt = _POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):  # type: ignore[attr-defined]
                return (int(pt.x), int(pt.y))
        except Exception:
            pass
        return None

    @staticmethod
    def _win32_set_cursor_pos(x: int, y: int) -> None:
        ctypes.windll.user32.SetCursorPos(int(x), int(y))  # type: ignore[attr-defined]

    @staticmethod
    def _win32_key_to_vk(key: str) -> int:
        k = key.strip().lower()
        if k in _WIN_VK_MAP:
            return _WIN_VK_MAP[k]
        if len(k) == 1 and k.isalnum():
            return ord(k.upper())
        return 0

    def _win32_move_to(self, x: int, y: int) -> bool:
        try:
            self._win32_set_cursor_pos(int(x), int(y))
            return True
        except Exception:
            return False

    def _win32_click(
        self,
        x: int | None,
        y: int | None,
        button: Literal["left", "middle", "right"],
        clicks: int,
        restore_cursor: bool,
    ) -> bool:
        try:
            orig_pos = self._win32_get_cursor_pos() if restore_cursor else None
            if x is not None and y is not None:
                self._win32_set_cursor_pos(int(x), int(y))
                time.sleep(0.02)

            down_flag = (
                MOUSEEVENTF_LEFTDOWN
                if button == "left"
                else (MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_MIDDLEDOWN)
            )
            up_flag = (
                MOUSEEVENTF_LEFTUP
                if button == "left"
                else (MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_MIDDLEUP)
            )
            for _ in range(clicks):
                self._win32_send_inputs([build_win32_mouse_input(down_flag)])
                time.sleep(0.015)
                self._win32_send_inputs([build_win32_mouse_input(up_flag)])
                time.sleep(0.015)

            time.sleep(0.03)
            if orig_pos is not None:
                self._win32_set_cursor_pos(orig_pos[0], orig_pos[1])
            return True
        except Exception:
            return False

    def _win32_drag(self, from_x: int, from_y: int, to_x: int, to_y: int, duration: float) -> bool:
        try:
            self._win32_set_cursor_pos(int(from_x), int(from_y))
            time.sleep(0.05)
            self._win32_send_inputs([build_win32_mouse_input(MOUSEEVENTF_LEFTDOWN)])
            time.sleep(0.05)
            steps = max(10, int(duration * 60))
            for i in range(1, steps + 1):
                cx = int(from_x + (to_x - from_x) * (i / steps))
                cy = int(from_y + (to_y - from_y) * (i / steps))
                self._win32_set_cursor_pos(cx, cy)
                if duration > 0:
                    time.sleep(duration / steps)
            self._win32_send_inputs([build_win32_mouse_input(MOUSEEVENTF_LEFTUP)])
            time.sleep(0.05)
            return True
        except Exception:
            return False

    def _win32_scroll(
        self, amount: int, x: int | None, y: int | None, restore_cursor: bool
    ) -> bool:
        try:
            orig_pos = self._win32_get_cursor_pos() if restore_cursor else None
            if x is not None and y is not None:
                self._win32_set_cursor_pos(int(x), int(y))
                time.sleep(0.02)
            clicks = int(amount)
            delta = clicks * WHEEL_DELTA if abs(clicks) < WHEEL_DELTA else clicks
            self._win32_send_inputs([build_win32_mouse_input(MOUSEEVENTF_WHEEL, mouse_data=delta)])
            time.sleep(0.02)
            if orig_pos is not None:
                self._win32_set_cursor_pos(orig_pos[0], orig_pos[1])
            return True
        except Exception:
            return False

    def _win32_type_text(self, text: str) -> bool:
        try:
            import pyperclip

            prev_clip: str | None = None
            try:
                prev_clip = pyperclip.paste()
            except Exception:
                prev_clip = None
            try:
                pyperclip.copy(text)
                time.sleep(0.03)
                vk_ctrl = _WIN_VK_MAP["ctrl"]
                vk_v = ord("V")
                self._win32_send_inputs(
                    [
                        build_win32_key_input(vk_ctrl, key_up=False),
                        build_win32_key_input(vk_v, key_up=False),
                        build_win32_key_input(vk_v, key_up=True),
                        build_win32_key_input(vk_ctrl, key_up=True),
                    ]
                )
                time.sleep(0.04)
                return True
            finally:
                if prev_clip is not None:
                    try:
                        pyperclip.copy(prev_clip)
                    except Exception:
                        pass
        except Exception:
            return False

    def _win32_press_key(self, key: str) -> bool:
        vk = self._win32_key_to_vk(key)
        if not vk:
            return False
        try:
            self._win32_send_inputs(
                [build_win32_key_input(vk, key_up=False), build_win32_key_input(vk, key_up=True)]
            )
            return True
        except Exception:
            return False

    def _win32_hotkey(self, keys: tuple[str, ...]) -> bool:
        vks = [self._win32_key_to_vk(k) for k in keys]
        if not vks or not all(vks):
            return False
        try:
            events = [build_win32_key_input(vk, key_up=False) for vk in vks]
            events.extend(build_win32_key_input(vk, key_up=True) for vk in reversed(vks))
            self._win32_send_inputs(events)
            return True
        except Exception:
            return False
