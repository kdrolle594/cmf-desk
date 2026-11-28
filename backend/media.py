"""Turns watch music buttons into Windows media keys, and finds the laptop with a beep."""
import sys
import threading

VK = {"play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1,
      "volume_up": 0xAF, "volume_down": 0xAE}


def press(button: str) -> None:
    if sys.platform != "win32" or button not in VK:
        return
    import ctypes
    k = VK[button]
    ctypes.windll.user32.keybd_event(k, 0, 0, 0)       # key down
    ctypes.windll.user32.keybd_event(k, 0, 2, 0)       # key up


_ringing = threading.Event()


def ring(active: bool) -> None:
    """'Find phone' on the watch -> beep the laptop until stopped."""
    if not active:
        _ringing.clear()
        return
    if sys.platform != "win32" or _ringing.is_set():
        return
    _ringing.set()

    def loop():
        import winsound
        for _ in range(30):
            if not _ringing.is_set():
                break
            winsound.Beep(1800, 300)
            winsound.Beep(1200, 300)
        _ringing.clear()

    threading.Thread(target=loop, daemon=True).start()
