"""OS-level mouse and keyboard driver delegating to platform-native backends.

Platform implementations live under ``agenteverywhereflow.actions.drivers``:
- ``x11.py``: Linux X11 XTest (default) and opt-in ``XSendEvent``
- ``win32.py``: Windows ``ctypes`` ``SendInput``
- ``macos.py``: macOS Quartz ``CGEvent``
"""

from __future__ import annotations

import sys
import time
from typing import Any, Literal

from agenteverywhereflow.actions.drivers.macos import (
    MacOSDriverMixin,
    _get_quartz,
    _normalize_mac_key,
)
from agenteverywhereflow.actions.drivers.win32 import (
    _INPUT,
    INPUT_HARDWARE,
    INPUT_KEYBOARD,
    INPUT_MOUSE,
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    MOUSEEVENTF_ABSOLUTE,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_MOVE,
    MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP,
    MOUSEEVENTF_WHEEL,
    WHEEL_DELTA,
    Win32DriverMixin,
    build_win32_key_input,
    build_win32_mouse_input,
)
from agenteverywhereflow.actions.drivers.x11 import X11DriverMixin


class InputDriver(X11DriverMixin, Win32DriverMixin, MacOSDriverMixin):
    """Low-level OS input driver dispatching to Linux X11, Windows Win32, macOS Quartz, or PyAutoGUI."""

    def __init__(self, use_xsendevent: bool = False) -> None:
        self.use_xsendevent: bool = use_xsendevent
        self._gui_backend: Any = None
        self._backend_available: bool | None = None
        self._x11_display: Any = None

    def _get_backend(self) -> Any:
        """Lazy-load PyAutoGUI fallback backend to prevent headless/CI import failures."""
        if self._backend_available is False:
            return None
        if self._gui_backend is None:
            try:
                import pyautogui

                pyautogui.PAUSE = 0.05
                pyautogui.FAILSAFE = False
                self._gui_backend = pyautogui
                self._backend_available = True
            except (Exception, SystemExit):
                self._backend_available = False
                self._gui_backend = None
                return None
        return self._gui_backend

    def move_to(self, x: int, y: int, duration: float = 0.1) -> None:
        """Move cursor smoothly to target screen coordinates."""
        x_disp = self._get_x11_display()
        if x_disp is not None and self._x11_move_to(x_disp, x, y):
            return
        if sys.platform == "win32" and self._win32_move_to(x, y):
            return
        if sys.platform == "darwin":
            quartz = _get_quartz()
            if quartz is not None and self._mac_move_to(quartz, x, y):
                return
        backend = self._get_backend()
        if backend:
            backend.moveTo(x, y, duration=duration)

    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        button: Literal["left", "middle", "right"] = "left",
        clicks: int = 1,
        window_handle: int = 0,
        window_rel_x: int = 0,
        window_rel_y: int = 0,
        restore_cursor: bool = True,
        use_xsendevent: bool | None = None,
    ) -> None:
        """Perform mouse click at ``(x, y)`` using native OS input injection."""
        x_disp = self._get_x11_display()
        if x_disp is not None and self._x11_click(
            x_disp,
            x,
            y,
            button,
            clicks,
            window_handle,
            window_rel_x,
            window_rel_y,
            restore_cursor,
            use_xsendevent,
        ):
            return
        if sys.platform == "win32" and self._win32_click(x, y, button, clicks, restore_cursor):
            return
        if sys.platform == "darwin":
            quartz = _get_quartz()
            if quartz is not None and self._mac_click(quartz, x, y, button, clicks, restore_cursor):
                return

        backend = self._get_backend()
        if backend:
            orig_pos = None
            if restore_cursor:
                try:
                    orig_pos = backend.position()
                except Exception:
                    orig_pos = None
            if x is not None and y is not None:
                backend.click(x=x, y=y, button=button, clicks=clicks)
            else:
                backend.click(button=button, clicks=clicks)
            if orig_pos is not None:
                try:
                    backend.moveTo(orig_pos[0], orig_pos[1])
                except Exception:
                    pass

    def double_click(
        self,
        x: int | None = None,
        y: int | None = None,
        window_handle: int = 0,
        window_rel_x: int = 0,
        window_rel_y: int = 0,
        restore_cursor: bool = True,
    ) -> None:
        """Perform a double click."""
        self.click(
            x=x,
            y=y,
            button="left",
            clicks=2,
            window_handle=window_handle,
            window_rel_x=window_rel_x,
            window_rel_y=window_rel_y,
            restore_cursor=restore_cursor,
        )

    def right_click(
        self,
        x: int | None = None,
        y: int | None = None,
        window_handle: int = 0,
        window_rel_x: int = 0,
        window_rel_y: int = 0,
        restore_cursor: bool = True,
    ) -> None:
        """Perform a right click."""
        self.click(
            x=x,
            y=y,
            button="right",
            clicks=1,
            window_handle=window_handle,
            window_rel_x=window_rel_x,
            window_rel_y=window_rel_y,
            restore_cursor=restore_cursor,
        )

    def drag_to(self, x: int, y: int, duration: float = 0.5) -> None:
        """Drag mouse to ``(x, y)``."""
        backend = self._get_backend()
        if backend:
            backend.dragTo(x, y, duration=duration)

    def drag(
        self,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
        duration: float = 0.5,
    ) -> None:
        """Drag mouse from ``(from_x, from_y)`` to ``(to_x, to_y)``."""
        x_disp = self._get_x11_display()
        if x_disp is not None and self._x11_drag(x_disp, from_x, from_y, to_x, to_y, duration):
            return
        if sys.platform == "win32" and self._win32_drag(from_x, from_y, to_x, to_y, duration):
            return
        if sys.platform == "darwin":
            quartz = _get_quartz()
            if quartz is not None and self._mac_drag(quartz, from_x, from_y, to_x, to_y, duration):
                return
        backend = self._get_backend()
        if backend:
            backend.moveTo(from_x, from_y)
            backend.dragTo(to_x, to_y, duration=duration)

    def scroll(
        self,
        amount: int,
        x: int | None = None,
        y: int | None = None,
        restore_cursor: bool = True,
    ) -> None:
        """Scroll vertical wheel. Positive is up, negative is down."""
        x_disp = self._get_x11_display()
        if x_disp is not None and self._x11_scroll(x_disp, amount, x, y, restore_cursor):
            return
        if sys.platform == "win32" and self._win32_scroll(amount, x, y, restore_cursor):
            return
        if sys.platform == "darwin":
            quartz = _get_quartz()
            if quartz is not None and self._mac_scroll(quartz, amount, x, y, restore_cursor):
                return

        backend = self._get_backend()
        if backend:
            orig_pos = None
            if restore_cursor:
                try:
                    orig_pos = backend.position()
                except Exception:
                    orig_pos = None
            if x is not None and y is not None:
                backend.moveTo(x, y)
            backend.scroll(amount)
            if orig_pos is not None:
                try:
                    backend.moveTo(orig_pos[0], orig_pos[1])
                except Exception:
                    pass

    def _clipboard_paste(
        self, text: str, paste_keys: tuple[str, str], window_handle: int = 0
    ) -> bool:
        """Copy ``text`` to clipboard, trigger paste hotkey, and restore prior clipboard."""
        import pyperclip

        prev_clip: str | None = None
        try:
            prev_clip = pyperclip.paste()
        except Exception:
            prev_clip = None

        try:
            pyperclip.copy(text)
            time.sleep(0.03)
            self.hotkey(*paste_keys, window_handle=window_handle)
            time.sleep(0.04)
            return True
        finally:
            if prev_clip is not None:
                try:
                    pyperclip.copy(prev_clip)
                except Exception:
                    pass

    def type_text(
        self,
        text: str,
        interval: float = 0.02,
        window_handle: int = 0,
        use_xsendevent: bool | None = None,
    ) -> None:
        """Type ASCII or Unicode text into the currently focused element or target window."""
        if not text:
            return
        has_unicode = any(ord(c) > 127 for c in text)

        if sys.platform == "win32" and self._win32_type_text(text):
            return
        if sys.platform == "darwin":
            try:
                if self._clipboard_paste(text, ("command", "v"), window_handle=0):
                    return
            except Exception:
                pass

        x_disp = self._get_x11_display()
        if x_disp is not None:
            if has_unicode:
                try:
                    if self._clipboard_paste(text, ("ctrl", "v"), window_handle=window_handle):
                        return
                except Exception:
                    pass
            elif self._x11_type_ascii(x_disp, text, interval, window_handle, use_xsendevent):
                return

        if has_unicode:
            paste_mod = "command" if sys.platform == "darwin" else "ctrl"
            try:
                if self._clipboard_paste(text, (paste_mod, "v"), window_handle=window_handle):
                    return
            except Exception:
                pass

        backend = self._get_backend()
        if not backend:
            return
        try:
            backend.write(text, interval=interval)
        except Exception:
            backend.write(text)

    def press_key(
        self, key: str, window_handle: int = 0, use_xsendevent: bool | None = None
    ) -> None:
        """Press and release a single key (e.g. ``'enter'``, ``'up'``, ``'f5'``)."""
        x_disp = self._get_x11_display()
        if x_disp is not None and self._x11_press_key(x_disp, key, window_handle, use_xsendevent):
            return
        if sys.platform == "win32" and self._win32_press_key(key):
            return
        if sys.platform == "darwin":
            norm_key = _normalize_mac_key(key)
            quartz = _get_quartz()
            if quartz is not None and self._mac_press_key(quartz, norm_key):
                return
            backend = self._get_backend()
            if backend:
                backend.press(norm_key)
            return

        backend = self._get_backend()
        if backend:
            backend.press(key.lower())

    def hotkey(
        self, *keys: str, window_handle: int = 0, use_xsendevent: bool | None = None
    ) -> None:
        """Press key combinations (e.g. ``('ctrl', 'a')`` or ``('command', 'v')``)."""
        if not keys:
            return
        x_disp = self._get_x11_display()
        if x_disp is not None and self._x11_hotkey(x_disp, keys, window_handle, use_xsendevent):
            return
        if sys.platform == "win32" and self._win32_hotkey(keys):
            return
        if sys.platform == "darwin":
            norm_keys = [_normalize_mac_key(k) for k in keys]
            quartz = _get_quartz()
            if quartz is not None and self._mac_hotkey(quartz, norm_keys):
                return
            backend = self._get_backend()
            if backend:
                backend.hotkey(*norm_keys)
            return

        backend = self._get_backend()
        if backend:
            backend.hotkey(*(k.lower() for k in keys))

    def wait(self, seconds: float) -> None:
        """Pause execution."""
        time.sleep(seconds)


driver = InputDriver()

__all__ = [
    "INPUT_HARDWARE",
    "INPUT_KEYBOARD",
    "INPUT_MOUSE",
    "KEYEVENTF_EXTENDEDKEY",
    "KEYEVENTF_KEYUP",
    "KEYEVENTF_UNICODE",
    "MOUSEEVENTF_ABSOLUTE",
    "MOUSEEVENTF_LEFTDOWN",
    "MOUSEEVENTF_LEFTUP",
    "MOUSEEVENTF_MIDDLEDOWN",
    "MOUSEEVENTF_MIDDLEUP",
    "MOUSEEVENTF_MOVE",
    "MOUSEEVENTF_RIGHTDOWN",
    "MOUSEEVENTF_RIGHTUP",
    "MOUSEEVENTF_WHEEL",
    "WHEEL_DELTA",
    "InputDriver",
    "_INPUT",
    "_get_quartz",
    "_normalize_mac_key",
    "build_win32_key_input",
    "build_win32_mouse_input",
    "driver",
]
