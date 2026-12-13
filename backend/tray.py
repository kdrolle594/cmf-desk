"""System-tray host: runs the server in a thread, offers Open / Sync now / Start with Windows /
Approve from watch / Slide remote / Quit, and shows the "not synced lately" Windows notification."""
from __future__ import annotations

import json
import logging
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

from . import config

try:
    import winreg
except ImportError:          # non-Windows: autostart unavailable
    winreg = None

PORT = 8765
URL = f"http://localhost:{PORT}"
API = f"http://127.0.0.1:{PORT}"   # localhost may resolve to IPv6; the server binds 127.0.0.1
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "CMFDesk"
REPO = Path(__file__).resolve().parent.parent
STALE_MESSAGE = ("Your watch hasn't synced in 2 days. Bring it near the PC so it doesn't run "
                 "out of storage.")
STALE_AFTER, NOTICE_EVERY = 48 * 3600, 24 * 3600
STARTUP_GRACE = 600          # let the on-connect sync run before warning
SYNC_HTTP_TIMEOUT = 960      # longer than the sync's own 900 s cap

log = logging.getLogger("tray")


# ---- single instance ---------------------------------------------------------
def is_running(port: int = PORT) -> bool:
    """True if something already holds the port (another CMF Desk, most likely)."""
    with socket.socket() as s:
        s.settimeout(0.5)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return True
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


# ---- autostart -----------------------------------------------------------------
def approvals_enabled() -> bool:
    return bool(config.load()["watch_approvals"])


def set_approvals(on: bool) -> None:
    cfg = config.load()
    cfg["watch_approvals"] = on
    config.save(cfg)


def slides_enabled() -> bool:
    """Slide mode lives in the server (it's never saved), so ask it. False if it can't answer."""
    try:
        with urllib.request.urlopen(f"{API}/api/status", timeout=1) as r:
            return bool(json.load(r).get("slides", {}).get("on"))
    except Exception:
        return False


def set_slides(on: bool) -> None:
    req = urllib.request.Request(f"{API}/api/slides", data=json.dumps({"on": on}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        r.read()


def autostart_command() -> str:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" "{REPO / "run.py"}" --tray --no-browser'


def autostart_enabled() -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
            return True
    except FileNotFoundError:
        return False


def set_autostart(on: bool) -> None:
    if winreg is None:
        raise RuntimeError("Start with Windows is only available on Windows")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE | winreg.KEY_READ) as k:
        if on:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except FileNotFoundError:
                pass


# ---- "not synced lately" ---------------------------------------------------------
class StaleNotifier:
    def __init__(self, notify: Callable[[str], None], last_sync: Callable[[], float | None],
                 clock: Callable[[], float] = time.time, grace: float = 0) -> None:
        self.notify, self.last_sync, self.clock = notify, last_sync, clock
        self.last_notice: float | None = None
        self.quiet_until = clock() + grace

    def check(self) -> None:
        last, now = self.last_sync(), self.clock()
        if now < self.quiet_until:
            return     # just started: the on-connect sync may make the warning moot
        if last is None or now - last <= STALE_AFTER:
            return     # never synced (nothing to warn about yet) or recent enough
        if self.last_notice is not None and now - self.last_notice < NOTICE_EVERY:
            return
        self.notify(STALE_MESSAGE)
        self.last_notice = now   # only once it was shown; a failed notify retries


# ---- tray ---------------------------------------------------------------------
def _image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(11, 11, 11, 255),
                        outline=(240, 240, 240, 255), width=3)
    d.ellipse((24, 24, 40, 40), fill=(215, 25, 33, 255))
    return img


def _post_sync() -> str:
    req = urllib.request.Request(f"{API}/api/health/sync", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=SYNC_HTTP_TIMEOUT) as r:
            res = json.load(r)
            return {"ok": "Sync finished.",
                    "partial": "Sync stopped early; what arrived was saved."}.get(
                res.get("status"), f"Sync {res.get('status')}.")
    except urllib.error.HTTPError as e:
        if e.code != 409:
            return f"Sync failed ({e.code})."
        try:
            detail = json.load(e).get("detail") or ""
        except Exception:
            detail = ""
        return "A sync is already running." if "already running" in detail else             "Watch not connected."
    except Exception as e:
        return f"Sync failed: {e}"


def main(no_browser: bool = False) -> None:
    import pystray
    import uvicorn

    server = uvicorn.Server(uvicorn.Config("backend.server:app", host="127.0.0.1", port=PORT,
                                           log_config=None, log_level="info"))
    srv_thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    srv_thread.start()
    stop = threading.Event()

    def open_ui(_icon=None, _item=None):
        webbrowser.open(URL)

    def sync_now(icon, _item):
        threading.Thread(target=lambda: icon.notify(_post_sync(), "CMF Desk"), daemon=True).start()

    def toggle_autostart(icon, _item):
        try:
            set_autostart(not autostart_enabled())
        except Exception as e:
            icon.notify(f"Couldn't change Start with Windows: {e}", "CMF Desk")

    def toggle_approvals(icon, _item):
        try:
            set_approvals(not approvals_enabled())
        except Exception as e:
            icon.notify(f"Couldn't change Approve from watch: {e}", "CMF Desk")

    def toggle_slides(icon, _item):
        try:
            set_slides(not slides_enabled())
        except Exception as e:
            icon.notify(f"Couldn't change Slide remote: {e}", "CMF Desk")

    def quit_(icon, _item):
        stop.set()
        server.should_exit = True
        srv_thread.join(timeout=10)
        icon.stop()

    icon = pystray.Icon("CMFDesk", _image(), "CMF Desk", menu=pystray.Menu(
        pystray.MenuItem("Open", open_ui, default=True),
        pystray.MenuItem("Sync now", sync_now),
        pystray.MenuItem("Start with Windows", toggle_autostart,
                         checked=lambda _item: autostart_enabled()),
        pystray.MenuItem("Approve from watch", toggle_approvals,
                         checked=lambda _item: approvals_enabled()),
        pystray.MenuItem("Slide remote", toggle_slides,
                         checked=lambda _item: slides_enabled()),
        pystray.MenuItem("Quit", quit_)))

    def background():
        for _ in range(100):               # wait for the server to come up (max ~10 s)
            if server.started or stop.wait(0.1):
                break
        if not no_browser and server.started:
            open_ui()
        from . import server as app_server   # same module instance uvicorn imported
        notifier = StaleNotifier(lambda msg: icon.notify(msg, "CMF Desk"), app_server.db.last_sync,
                                 grace=STARTUP_GRACE)
        while not stop.wait(STARTUP_GRACE + 1 if notifier.last_notice is None else 3600):
            try:
                notifier.check()
            except Exception:
                log.exception("stale-sync check failed")

    threading.Thread(target=background, name="tray-bg", daemon=True).start()
    icon.run()
