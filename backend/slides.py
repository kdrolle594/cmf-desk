"""Slide remote: while it's on, the watch's music buttons move slides on the PC like a clicker.

Next and crown/volume up go forward, Previous and crown/volume down go back, Play/Pause blacks the
screen. Keys go to whichever window has focus, so the slideshow must be the active window.
"""
from __future__ import annotations

import sys
from typing import Callable

VK_PRIOR, VK_NEXT, VK_LEFT, VK_RIGHT, VK_B = 0x21, 0x22, 0x25, 0x27, 0x42
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2
EXTENDED = frozenset({VK_PRIOR, VK_NEXT, VK_LEFT, VK_RIGHT})

# slide_keys setting -> key per direction. "page" is what USB clickers send.
KEYS = {"page": {"next": VK_NEXT, "previous": VK_PRIOR},
        "arrows": {"next": VK_RIGHT, "previous": VK_LEFT}}

# watch music button -> slide action
ACTIONS = {"next": "next", "volume_up": "next", "previous": "previous", "volume_down": "previous",
           "play": "blank", "pause": "blank"}

TITLE = "Slide remote"
HINT = "Next / Prev move slides"
BLANK_HINT = "Screen is black"
VOLUME_MID = 8   # of nowplaying.VOLUME_MAX (15): leaves the crown room to turn both ways


def send_key(vk: int) -> None:
    """Press and release one virtual key in the focused window (Windows only)."""
    if sys.platform != "win32":
        return
    import ctypes
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0
    ctypes.windll.user32.keybd_event(vk, 0, flags, 0)
    ctypes.windll.user32.keybd_event(vk, 0, flags | KEYEVENTF_KEYUP, 0)


class SlideRemote:
    def __init__(self, send_key: Callable[[int], None] = send_key) -> None:
        self._send = send_key
        self.on = False       # never saved: starts off every time CMF Desk starts
        self.blank = False    # we sent B and haven't moved on since

    def set(self, on: bool) -> None:
        self.on = bool(on)
        self.blank = False

    def handle(self, button: str, keys: str = "page") -> str | None:
        """Send the key for a watch music button. Returns the action, or None if nothing was sent."""
        action = ACTIONS.get(button)
        if not self.on or action is None:
            return None
        if action == "blank":
            self._send(VK_B)
            self.blank = not self.blank
        else:
            self._send(KEYS.get(keys, KEYS["page"])[action])
            self.blank = False   # PowerPoint shows the slide again when you move on
        return action

    def screen(self) -> dict:
        """What the watch's music screen shows while slide mode is on."""
        return {"playing": not self.blank, "track": TITLE,
                "artist": BLANK_HINT if self.blank else HINT, "volume": VOLUME_MID}

    def state(self) -> dict:
        return {"on": self.on, "blank": self.blank}
