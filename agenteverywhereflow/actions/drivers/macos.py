"""macOS native Quartz CGEvent driver implementation."""

from __future__ import annotations

import time
from typing import Any, Literal

_MAC_KEYCODES: dict[str, int] = {
    "a": 0x00,
    "s": 0x01,
    "d": 0x02,
    "f": 0x03,
    "h": 0x04,
    "g": 0x05,
    "z": 0x06,
    "x": 0x07,
    "c": 0x08,
    "v": 0x09,
    "b": 0x0B,
    "q": 0x0C,
    "w": 0x0D,
    "e": 0x0E,
    "r": 0x0F,
    "y": 0x10,
    "t": 0x11,
    "1": 0x12,
    "2": 0x13,
    "3": 0x14,
    "4": 0x15,
    "6": 0x16,
    "5": 0x17,
    "=": 0x18,
    "9": 0x19,
    "7": 0x1A,
    "-": 0x1B,
    "8": 0x1C,
    "0": 0x1D,
    "]": 0x1E,
    "o": 0x1F,
    "u": 0x20,
    "[": 0x21,
    "i": 0x22,
    "p": 0x23,
    "enter": 0x24,
    "return": 0x24,
    "l": 0x25,
    "j": 0x26,
    "'": 0x27,
    "k": 0x28,
    ";": 0x29,
    "\\": 0x2A,
    ",": 0x2B,
    "/": 0x2C,
    "n": 0x2D,
    "m": 0x2E,
    ".": 0x2F,
    "tab": 0x30,
    "space": 0x31,
    "`": 0x32,
    "backspace": 0x33,
    "escape": 0x35,
    "esc": 0x35,
    "command": 0x37,
    "cmd": 0x37,
    "super": 0x37,
    "meta": 0x37,
    "shift": 0x38,
    "capslock": 0x39,
    "alt": 0x3A,
    "option": 0x3A,
    "opt": 0x3A,
    "ctrl": 0x3B,
    "control": 0x3B,
    "f1": 0x7A,
    "f2": 0x78,
    "f3": 0x63,
    "f4": 0x76,
    "f5": 0x60,
    "f6": 0x61,
    "f7": 0x62,
    "f8": 0x64,
    "f9": 0x65,
    "f10": 0x6D,
    "f11": 0x67,
    "f12": 0x6F,
    "home": 0x73,
    "pageup": 0x74,
    "page_up": 0x74,
    "pgup": 0x74,
    "delete": 0x75,
    "del": 0x75,
    "end": 0x77,
    "pagedown": 0x79,
    "page_down": 0x79,
    "pgdn": 0x79,
    "left": 0x7B,
    "right": 0x7C,
    "down": 0x7D,
    "up": 0x7E,
}


def _normalize_mac_key(key: str) -> str:
    """Normalize key aliases for macOS (e.g. ``cmd`` -> ``command``)."""
    k = key.strip().lower()
    if k in ("cmd", "super", "meta", "win"):
        return "command"
    if k in ("opt", "alt"):
        return "option"
    if k == "control":
        return "ctrl"
    if k == "esc":
        return "escape"
    return k


def _get_quartz() -> Any | None:
    """Lazily load Quartz on macOS."""
    try:
        import Quartz

        return Quartz
    except Exception:
        return None


class MacOSDriverMixin:
    """macOS Quartz CGEvent helpers mixed into :class:`InputDriver`."""

    @staticmethod
    def _mac_get_cursor_pos(quartz: Any) -> tuple[float, float] | None:
        try:
            evt = quartz.CGEventCreate(None)
            loc = quartz.CGEventGetLocation(evt)
            return (float(loc.x), float(loc.y))
        except Exception:
            return None

    @staticmethod
    def _mac_post_mouse_event(
        quartz: Any,
        event_type: int,
        x: float,
        y: float,
        button: int,
        click_state: int | None = None,
    ) -> None:
        evt = quartz.CGEventCreateMouseEvent(None, event_type, (float(x), float(y)), button)
        if click_state is not None:
            field_id = int(getattr(quartz, "kCGMouseEventClickState", 1))
            quartz.CGEventSetIntegerValueField(evt, field_id, int(click_state))
        tap = int(getattr(quartz, "kCGHIDEventTap", 0))
        quartz.CGEventPost(tap, evt)

    def _mac_move_to(self, quartz: Any, x: int, y: int) -> bool:
        try:
            self._mac_post_mouse_event(
                quartz,
                int(getattr(quartz, "kCGEventMouseMoved", 5)),
                float(x),
                float(y),
                int(getattr(quartz, "kCGMouseButtonLeft", 0)),
            )
            return True
        except Exception:
            return False

    def _mac_click(
        self,
        quartz: Any,
        x: int | None,
        y: int | None,
        button: Literal["left", "middle", "right"],
        clicks: int,
        restore_cursor: bool,
    ) -> bool:
        try:
            orig_mac_pos = self._mac_get_cursor_pos(quartz) if restore_cursor else None
            if x is not None and y is not None:
                target_x, target_y = float(x), float(y)
                self._mac_post_mouse_event(
                    quartz,
                    int(getattr(quartz, "kCGEventMouseMoved", 5)),
                    target_x,
                    target_y,
                    int(getattr(quartz, "kCGMouseButtonLeft", 0)),
                )
            elif orig_mac_pos is not None:
                target_x, target_y = orig_mac_pos
            else:
                target_x, target_y = self._mac_get_cursor_pos(quartz) or (0.0, 0.0)

            if button == "right":
                down_type = int(getattr(quartz, "kCGEventRightMouseDown", 3))
                up_type = int(getattr(quartz, "kCGEventRightMouseUp", 4))
                cg_btn = int(getattr(quartz, "kCGMouseButtonRight", 1))
            elif button == "middle":
                down_type = int(getattr(quartz, "kCGEventOtherMouseDown", 25))
                up_type = int(getattr(quartz, "kCGEventOtherMouseUp", 26))
                cg_btn = int(getattr(quartz, "kCGMouseButtonCenter", 2))
            else:
                down_type = int(getattr(quartz, "kCGEventLeftMouseDown", 1))
                up_type = int(getattr(quartz, "kCGEventLeftMouseUp", 2))
                cg_btn = int(getattr(quartz, "kCGMouseButtonLeft", 0))

            for click_idx in range(1, clicks + 1):
                self._mac_post_mouse_event(
                    quartz, down_type, target_x, target_y, cg_btn, click_state=click_idx
                )
                time.sleep(0.015)
                self._mac_post_mouse_event(
                    quartz, up_type, target_x, target_y, cg_btn, click_state=click_idx
                )
                if click_idx < clicks:
                    time.sleep(0.02)

            if orig_mac_pos is not None:
                self._mac_post_mouse_event(
                    quartz,
                    int(getattr(quartz, "kCGEventMouseMoved", 5)),
                    orig_mac_pos[0],
                    orig_mac_pos[1],
                    int(getattr(quartz, "kCGMouseButtonLeft", 0)),
                )
            return True
        except Exception:
            return False

    def _mac_drag(
        self, quartz: Any, from_x: int, from_y: int, to_x: int, to_y: int, duration: float
    ) -> bool:
        try:
            btn = int(getattr(quartz, "kCGMouseButtonLeft", 0))
            self._mac_post_mouse_event(
                quartz,
                int(getattr(quartz, "kCGEventLeftMouseDown", 1)),
                float(from_x),
                float(from_y),
                btn,
                click_state=1,
            )
            steps = max(8, int(duration * 60))
            drag_type = int(getattr(quartz, "kCGEventLeftMouseDragged", 6))
            for i in range(1, steps + 1):
                cx = from_x + (to_x - from_x) * (i / steps)
                cy = from_y + (to_y - from_y) * (i / steps)
                self._mac_post_mouse_event(quartz, drag_type, cx, cy, btn)
                if duration > 0:
                    time.sleep(duration / steps)
            self._mac_post_mouse_event(
                quartz,
                int(getattr(quartz, "kCGEventLeftMouseUp", 2)),
                float(to_x),
                float(to_y),
                btn,
                click_state=1,
            )
            return True
        except Exception:
            return False

    def _mac_scroll(
        self,
        quartz: Any,
        amount: int,
        x: int | None,
        y: int | None,
        restore_cursor: bool,
    ) -> bool:
        if not hasattr(quartz, "CGEventCreateScrollWheelEvent"):
            return False
        try:
            orig_mac_pos = self._mac_get_cursor_pos(quartz) if restore_cursor else None
            if x is not None and y is not None:
                self._mac_post_mouse_event(
                    quartz,
                    int(getattr(quartz, "kCGEventMouseMoved", 5)),
                    float(x),
                    float(y),
                    int(getattr(quartz, "kCGMouseButtonLeft", 0)),
                )
            unit = int(getattr(quartz, "kCGScrollEventUnitLine", 1))
            evt = quartz.CGEventCreateScrollWheelEvent(None, unit, 1, int(amount))
            tap = int(getattr(quartz, "kCGHIDEventTap", 0))
            quartz.CGEventPost(tap, evt)
            if orig_mac_pos is not None:
                self._mac_post_mouse_event(
                    quartz,
                    int(getattr(quartz, "kCGEventMouseMoved", 5)),
                    orig_mac_pos[0],
                    orig_mac_pos[1],
                    int(getattr(quartz, "kCGMouseButtonLeft", 0)),
                )
            return True
        except Exception:
            return False

    def _mac_press_key(self, quartz: Any, norm_key: str) -> bool:
        if norm_key not in _MAC_KEYCODES:
            return False
        try:
            kc = _MAC_KEYCODES[norm_key]
            tap = int(getattr(quartz, "kCGHIDEventTap", 0))
            quartz.CGEventPost(tap, quartz.CGEventCreateKeyboardEvent(None, kc, True))
            quartz.CGEventPost(tap, quartz.CGEventCreateKeyboardEvent(None, kc, False))
            return True
        except Exception:
            return False

    def _mac_hotkey(self, quartz: Any, norm_keys: list[str]) -> bool:
        main_k = norm_keys[-1]
        if main_k not in _MAC_KEYCODES:
            return False
        try:
            mod_flags = 0
            for mk in norm_keys[:-1]:
                if mk == "command":
                    mod_flags |= int(getattr(quartz, "kCGEventFlagMaskCommand", 1 << 20))
                elif mk == "shift":
                    mod_flags |= int(getattr(quartz, "kCGEventFlagMaskShift", 1 << 17))
                elif mk == "option":
                    mod_flags |= int(getattr(quartz, "kCGEventFlagMaskAlternate", 1 << 19))
                elif mk == "ctrl":
                    mod_flags |= int(getattr(quartz, "kCGEventFlagMaskControl", 1 << 18))
            kc = _MAC_KEYCODES[main_k]
            tap = int(getattr(quartz, "kCGHIDEventTap", 0))
            down = quartz.CGEventCreateKeyboardEvent(None, kc, True)
            up = quartz.CGEventCreateKeyboardEvent(None, kc, False)
            if mod_flags:
                quartz.CGEventSetFlags(down, mod_flags)
                quartz.CGEventSetFlags(up, mod_flags)
            quartz.CGEventPost(tap, down)
            quartz.CGEventPost(tap, up)
            return True
        except Exception:
            return False
