"""Start CMF Desk: python run.py  ->  open http://localhost:8765
   pythonw run.py --tray [--no-browser]  ->  run from the system tray (used by Start with Windows)"""
import logging
import os
import sys
import webbrowser

import uvicorn

PORT = 8765


def main(argv: list[str], port: int = PORT) -> int:
    debug = "--debug" in argv
    no_browser = "--no-browser" in argv
    url = f"http://localhost:{port}"
    from backend import config, tray
    # Checked before either start path: a second server would open the DB and begin a
    # second BLE connect (the watch takes one client) before its port bind failed.
    if tray.is_running(port):
        print("CMF Desk is already running.")
        if not no_browser:
            webbrowser.open(url)   # a manual second start: show the running one
        return 1
    if "--tray" in argv:
        if sys.stdout is None or sys.stderr is None:   # pythonw has no console
            sys.stdout = sys.stderr = open(os.devnull, "w")
        config.DIR.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.DEBUG if debug else logging.INFO,
                            filename=config.DIR / "cmfdesk.log", encoding="utf-8",
                            format="%(asctime)s %(name)s %(levelname)s %(message)s")
        tray.main(no_browser=no_browser)
        return 0
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not no_browser:
        webbrowser.open(url)
    uvicorn.run("backend.server:app", host="127.0.0.1", port=port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
