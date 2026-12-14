"""Linux X11 input driver implementation (XTest default + opt-in XSendEvent)."""

from __future__ import annotations

import sys
import time
from typing import Any, Literal

_X11_KEY_MAP: dict[str, str] = {
    "enter": "Return",
    "return": "Return",
    "backspace": "BackSpace",
    "tab": "Tab",
    "escape": "Escape",
    "esc": "Escape",
    "space": "space",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Page_Up",
    "page_up": "Page_Up",
    "pgup": "Page_Up",
    "pagedown": "Page_Down",
    "page_down": "Page_Down",
    "pgdn": "Page_Down",
    "capslock": "Caps_Lock",
    "caps_lock": "Caps_Lock",
    "printscreen": "Print",
    "prtsc": "Print",
    "pause": "Pause",
    "ctrl": "Control_L",
    "control": "Control_L",
    "ctrlleft": "Control_L",
    "ctrlright": "Control_R",
    "shift": "Shift_L",
    "shiftleft": "Shift_L",
    "shiftright": "Shift_R",
    "alt": "Alt_L",
    "altleft": "Alt_L",
    "altright": "Alt_R",
    "option": "Alt_L",
    "super": "Super_L",
    "meta": "Super_L",
    "win": "Super_L",
    "command": "Super_L",
    "cmd": "Super_L",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
}

_X11_PUNCTUATION_MAP: dict[str, str] = {
    " ": "space",
    "\n": "Return",
    "\t": "Tab",
    "-": "minus",
    "=": "equal",
    "[": "bracketleft",
    "]": "bracketright",
    "\\": "backslash",
    ";": "semicolon",
    "'": "apostrophe",
    ",": "comma",
    ".": "period",
    "/": "slash",
    "`": "grave",
    "!": "exclam",
    "@": "at",
    "#": "numbersign",
    "$": "dollar",
    "%": "percent",
    "^": "asciicircum",
    "&": "ampersand",
    "*": "asterisk",
    "(": "parenleft",
    ")": "parenright",
    "_": "underscore",
    "+": "plus",
    "{": "braceleft",
    "}": "braceright",
    "|": "bar",
    ":": "colon",
    '"': "quotedbl",
    "<": "less",
    ">": "greater",
    "?": "question",
    "~": "asciitilde",
}

_X11_SHIFTED_CHARS = frozenset('~!@#$%^&*()_+{}|:"<>?')


class X11DriverMixin:
    """Linux X11 (XTest + XSendEvent) helpers mixed into :class:`InputDriver`."""

    use_xsendevent: bool
    _x11_display: Any

    def _get_x11_display(self) -> Any:
        """Retrieve X11 display connection if on Linux."""
        if sys.platform.startswith("linux") and self._x11_display is None:
            try:
                from Xlib import display

                self._x11_display = display.Display()
            except Exception:
                self._x11_display = False
        return self._x11_display if self._x11_display else None

    def _resolve_valid_x11_window(self, x_disp: Any, window_handle: int) -> Any | None:
        if window_handle <= 1:
            return None
        try:
            win = x_disp.create_resource_object("window", window_handle)
            win.get_geometry()
            return win
        except Exception:
            return None

    def _find_x11_child_at(self, disp: Any, win: Any, rx: int, ry: int) -> tuple[Any, int, int]:
        """Recursively locate the innermost child widget under window-relative ``(rx, ry)``."""
        try:
            from Xlib import X

            tree = win.query_tree()
            for child in reversed(tree.children):
                try:
                    attrs = child.get_attributes()
                    if attrs.map_state != X.IsViewable:
                        continue
                except Exception:
                    continue
                cg = child.get_geometry()
                if cg.x <= rx < cg.x + cg.width and cg.y <= ry < cg.y + cg.height:
                    return self._find_x11_child_at(disp, child, rx - cg.x, ry - cg.y)
        except Exception:
            pass
        return win, rx, ry

    def _is_x11_descendant(self, candidate: Any, ancestor: Any) -> bool:
        cand_id = getattr(candidate, "id", candidate)
        anc_id = getattr(ancestor, "id", ancestor)
        if cand_id == anc_id:
            return True
        cur = candidate
        for _ in range(32):
            try:
                parent = cur.query_tree().parent
                if not parent or getattr(parent, "id", parent) in (0, 1):
                    return False
                if getattr(parent, "id", parent) == anc_id:
                    return True
                cur = parent
            except Exception:
                return False
        return False

    def _get_x11_active_input_window(self, x_disp: Any, parent_win: Any) -> Any:
        try:
            from Xlib import X

            focus = x_disp.get_input_focus().focus
            if (
                focus
                and focus not in (X.NONE, X.PointerRoot, 0, 1)
                and self._is_x11_descendant(focus, parent_win)
            ):
                return focus
        except Exception:
            pass
        return parent_win

    @staticmethod
    def _resolve_x11_keysym_and_shift(char_or_key: str) -> tuple[str, bool]:
        if len(char_or_key) == 1:
            if char_or_key in _X11_PUNCTUATION_MAP:
                return _X11_PUNCTUATION_MAP[char_or_key], char_or_key in _X11_SHIFTED_CHARS
            return char_or_key, char_or_key.isupper()
        return _X11_KEY_MAP.get(char_or_key.strip().lower(), char_or_key), False

    def _x11_keysym_to_keycode(self, x_disp: Any, keysym_name: str) -> int:
        from Xlib import XK

        keysym = XK.string_to_keysym(keysym_name)
        if not keysym and len(keysym_name) == 1:
            keysym = ord(keysym_name)
        if not keysym:
            return 0
        return int(x_disp.keysym_to_keycode(keysym) or 0)

    def _x11_query_pointer(self, x_disp: Any) -> tuple[int, int] | None:
        try:
            ptr = x_disp.screen().root.query_pointer()
            return (int(ptr.root_x), int(ptr.root_y))
        except Exception:
            return None

    def _x11_send_key_event(self, x_disp: Any, target_win: Any, keycode: int, state: int) -> None:
        from Xlib import X
        from Xlib.protocol import event

        common = {
            "time": X.CurrentTime,
            "root": x_disp.screen().root,
            "window": target_win,
            "same_screen": 1,
            "child": X.NONE,
            "root_x": 0,
            "root_y": 0,
            "event_x": 0,
            "event_y": 0,
            "state": state,
            "detail": keycode,
        }
        target_win.send_event(event.KeyPress(**common), event_mask=X.KeyPressMask)
        target_win.send_event(event.KeyRelease(**common), event_mask=X.KeyReleaseMask)

    def _x11_move_to(self, x_disp: Any, x: int, y: int) -> bool:
        try:
            from Xlib import X
            from Xlib.ext import xtest

            xtest.fake_input(x_disp, X.MotionNotify, x=int(x), y=int(y))
            x_disp.sync()
            return True
        except Exception:
            return False

    def _x11_click(
        self,
        x_disp: Any,
        x: int | None,
        y: int | None,
        button: Literal["left", "middle", "right"],
        clicks: int,
        window_handle: int,
        window_rel_x: int,
        window_rel_y: int,
        restore_cursor: bool,
        use_xsendevent: bool | None,
    ) -> bool:
        btn_code = 1 if button == "left" else (3 if button == "right" else 2)
        should_xsend = self.use_xsendevent if use_xsendevent is None else use_xsendevent

        if should_xsend and window_handle > 1:
            parent_win = self._resolve_valid_x11_window(x_disp, window_handle)
            if parent_win is not None:
                try:
                    from Xlib import X
                    from Xlib.protocol import event

                    btn_mask = (
                        X.Button1Mask
                        if button == "left"
                        else (X.Button3Mask if button == "right" else X.Button2Mask)
                    )
                    target_win, local_x, local_y = self._find_x11_child_at(
                        x_disp, parent_win, window_rel_x, window_rel_y
                    )
                    mask = X.ButtonPressMask | X.ButtonReleaseMask
                    for _ in range(clicks):
                        base = {
                            "time": X.CurrentTime,
                            "root": x_disp.screen().root,
                            "window": target_win,
                            "same_screen": 1,
                            "child": X.NONE,
                            "root_x": x or 0,
                            "root_y": y or 0,
                            "event_x": local_x,
                            "event_y": local_y,
                            "detail": btn_code,
                        }
                        target_win.send_event(event.ButtonPress(state=0, **base), event_mask=mask)
                        target_win.send_event(
                            event.ButtonRelease(state=btn_mask, **base), event_mask=mask
                        )
                    x_disp.sync()
                    return True
                except Exception:
                    pass

        try:
            from Xlib import X
            from Xlib.ext import xtest

            orig_pos = self._x11_query_pointer(x_disp) if restore_cursor else None
            if x is not None and y is not None:
                xtest.fake_input(x_disp, X.MotionNotify, x=int(x), y=int(y))
                x_disp.sync()
            for i in range(clicks):
                xtest.fake_input(x_disp, X.ButtonPress, btn_code)
                x_disp.sync()
                xtest.fake_input(x_disp, X.ButtonRelease, btn_code)
                x_disp.sync()
                if i + 1 < clicks:
                    time.sleep(0.02)
            if orig_pos is not None:
                xtest.fake_input(x_disp, X.MotionNotify, x=orig_pos[0], y=orig_pos[1])
                x_disp.sync()
            return True
        except Exception:
            return False

    def _x11_drag(
        self, x_disp: Any, from_x: int, from_y: int, to_x: int, to_y: int, duration: float
    ) -> bool:
        try:
            from Xlib import X
            from Xlib.ext import xtest

            xtest.fake_input(x_disp, X.MotionNotify, x=int(from_x), y=int(from_y))
            x_disp.sync()
            xtest.fake_input(x_disp, X.ButtonPress, 1)
            x_disp.sync()
            steps = max(5, int(duration * 60))
            for i in range(1, steps + 1):
                cx = int(from_x + (to_x - from_x) * (i / steps))
                cy = int(from_y + (to_y - from_y) * (i / steps))
                xtest.fake_input(x_disp, X.MotionNotify, x=cx, y=cy)
                x_disp.sync()
                if duration > 0:
                    time.sleep(duration / steps)
            xtest.fake_input(x_disp, X.ButtonRelease, 1)
            x_disp.sync()
            return True
        except Exception:
            return False

    def _x11_scroll(
        self,
        x_disp: Any,
        amount: int,
        x: int | None,
        y: int | None,
        restore_cursor: bool,
    ) -> bool:
        try:
            from Xlib import X
            from Xlib.ext import xtest

            orig_pos = self._x11_query_pointer(x_disp) if restore_cursor else None
            if x is not None and y is not None:
                xtest.fake_input(x_disp, X.MotionNotify, x=int(x), y=int(y))
                x_disp.sync()
            btn = 4 if amount >= 0 else 5
            for _ in range(abs(int(amount))):
                xtest.fake_input(x_disp, X.ButtonPress, btn)
                xtest.fake_input(x_disp, X.ButtonRelease, btn)
            x_disp.sync()
            if orig_pos is not None:
                xtest.fake_input(x_disp, X.MotionNotify, x=orig_pos[0], y=orig_pos[1])
                x_disp.sync()
            return True
        except Exception:
            return False

    def _x11_type_ascii(
        self,
        x_disp: Any,
        text: str,
        interval: float,
        window_handle: int,
        use_xsendevent: bool | None,
    ) -> bool:
        should_xsend = self.use_xsendevent if use_xsendevent is None else use_xsendevent
        if should_xsend and window_handle > 1:
            parent_win = self._resolve_valid_x11_window(x_disp, window_handle)
            if parent_win is not None:
                try:
                    from Xlib import X

                    target_win = self._get_x11_active_input_window(x_disp, parent_win)
                    key_events: list[tuple[int, int]] = []
                    for char in text:
                        sym_name, needs_shift = self._resolve_x11_keysym_and_shift(char)
                        keycode = self._x11_keysym_to_keycode(x_disp, sym_name)
                        if not keycode:
                            key_events = []
                            break
                        key_events.append((keycode, X.ShiftMask if needs_shift else 0))
                    if key_events:
                        for keycode, state in key_events:
                            self._x11_send_key_event(x_disp, target_win, keycode, state)
                        x_disp.sync()
                        return True
                except Exception:
                    pass

        try:
            from Xlib import X
            from Xlib.ext import xtest

            shift_keycode = self._x11_keysym_to_keycode(x_disp, "Shift_L")
            resolved: list[tuple[int, bool]] = []
            for char in text:
                sym_name, needs_shift = self._resolve_x11_keysym_and_shift(char)
                keycode = self._x11_keysym_to_keycode(x_disp, sym_name)
                if not keycode:
                    return False
                resolved.append((keycode, needs_shift))
            for keycode, needs_shift in resolved:
                if needs_shift and shift_keycode:
                    xtest.fake_input(x_disp, X.KeyPress, shift_keycode)
                xtest.fake_input(x_disp, X.KeyPress, keycode)
                xtest.fake_input(x_disp, X.KeyRelease, keycode)
                if needs_shift and shift_keycode:
                    xtest.fake_input(x_disp, X.KeyRelease, shift_keycode)
                x_disp.sync()
                if interval > 0:
                    time.sleep(interval)
            return True
        except Exception:
            return False

    def _x11_press_key(
        self,
        x_disp: Any,
        key: str,
        window_handle: int,
        use_xsendevent: bool | None,
    ) -> bool:
        sym_name, needs_shift = self._resolve_x11_keysym_and_shift(key)
        should_xsend = self.use_xsendevent if use_xsendevent is None else use_xsendevent
        if should_xsend and window_handle > 1:
            parent_win = self._resolve_valid_x11_window(x_disp, window_handle)
            if parent_win is not None:
                try:
                    from Xlib import X

                    keycode = self._x11_keysym_to_keycode(x_disp, sym_name)
                    if keycode:
                        target_win = self._get_x11_active_input_window(x_disp, parent_win)
                        self._x11_send_key_event(
                            x_disp, target_win, keycode, X.ShiftMask if needs_shift else 0
                        )
                        x_disp.sync()
                        return True
                except Exception:
                    pass

        try:
            from Xlib import X
            from Xlib.ext import xtest

            keycode = self._x11_keysym_to_keycode(x_disp, sym_name)
            if not keycode:
                return False
            shift_keycode = self._x11_keysym_to_keycode(x_disp, "Shift_L") if needs_shift else 0
            if shift_keycode:
                xtest.fake_input(x_disp, X.KeyPress, shift_keycode)
            xtest.fake_input(x_disp, X.KeyPress, keycode)
            xtest.fake_input(x_disp, X.KeyRelease, keycode)
            if shift_keycode:
                xtest.fake_input(x_disp, X.KeyRelease, shift_keycode)
            x_disp.sync()
            return True
        except Exception:
            return False

    def _x11_hotkey(
        self,
        x_disp: Any,
        keys: tuple[str, ...],
        window_handle: int,
        use_xsendevent: bool | None,
    ) -> bool:
        mod_keys = [k.strip().lower() for k in keys[:-1]]
        main_sym, main_needs_shift = self._resolve_x11_keysym_and_shift(keys[-1])
        should_xsend = self.use_xsendevent if use_xsendevent is None else use_xsendevent

        if should_xsend and window_handle > 1:
            parent_win = self._resolve_valid_x11_window(x_disp, window_handle)
            if parent_win is not None:
                try:
                    from Xlib import X

                    target_win = self._get_x11_active_input_window(x_disp, parent_win)
                    state = 0
                    if any(m in ("ctrl", "control") for m in mod_keys):
                        state |= X.ControlMask
                    if "shift" in mod_keys or main_needs_shift:
                        state |= X.ShiftMask
                    if any(m in ("alt", "option") for m in mod_keys):
                        state |= X.Mod1Mask
                    if any(m in ("super", "meta", "win", "command", "cmd") for m in mod_keys):
                        state |= X.Mod4Mask
                    keycode = self._x11_keysym_to_keycode(x_disp, main_sym)
                    if keycode:
                        self._x11_send_key_event(x_disp, target_win, keycode, state)
                        x_disp.sync()
                        return True
                except Exception:
                    pass

        try:
            from Xlib import X
            from Xlib.ext import xtest

            mod_keycodes: list[int] = []
            for mk in mod_keys:
                msym, _ = self._resolve_x11_keysym_and_shift(mk)
                mkc = self._x11_keysym_to_keycode(x_disp, msym)
                if mkc:
                    mod_keycodes.append(mkc)
            if main_needs_shift:
                shift_kc = self._x11_keysym_to_keycode(x_disp, "Shift_L")
                if shift_kc and shift_kc not in mod_keycodes:
                    mod_keycodes.append(shift_kc)
            main_kc = self._x11_keysym_to_keycode(x_disp, main_sym)
            if not main_kc:
                return False
            for mkc in mod_keycodes:
                xtest.fake_input(x_disp, X.KeyPress, mkc)
            xtest.fake_input(x_disp, X.KeyPress, main_kc)
            xtest.fake_input(x_disp, X.KeyRelease, main_kc)
            for mkc in reversed(mod_keycodes):
                xtest.fake_input(x_disp, X.KeyRelease, mkc)
            x_disp.sync()
            return True
        except Exception:
            return False
