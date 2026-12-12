"""Listen-only packet sniffer: prints every unhandled packet the watch sends.

It attaches to the running CMF Desk app (it never opens its own Bluetooth link, since
the watch takes one client) and sends nothing to the watch.

Usage:
  1. Start CMF Desk and let the watch connect.
  2. python sniff.py
  3. Type a label + Enter before each action (e.g. "news", "voice"), then do it on the watch.
Everything is also written to %APPDATA%/CMFDesk/sniff-<time>.log.
"""
import asyncio
import json
import sys
import threading
import time

import websockets

from backend import config

URL = "ws://127.0.0.1:8765/ws"
# Already understood, shown dimmed so the new stuff stands out.
KNOWN = {("0065", "0003"): "notification receipt"}


def main() -> None:
    config.DIR.mkdir(parents=True, exist_ok=True)
    path = config.DIR / f"sniff-{time.strftime('%Y%m%d-%H%M%S')}.log"
    out = open(path, "a", encoding="utf-8")

    def emit(line: str) -> None:
        line = f"{time.strftime('%H:%M:%S')}  {line}"
        print(line, flush=True)
        out.write(line + "\n")
        out.flush()

    def read_labels() -> None:
        for raw in sys.stdin:
            if raw.strip():
                emit(f"===== {raw.strip()} =====")

    async def run() -> None:
        async with websockets.connect(URL) as ws:
            emit(f"listening (log: {path})  type a label + Enter before each test, Ctrl+C to stop")
            backlog = True
            # The server replays up to 20 old events on connect; skip them.
            loop = asyncio.get_running_loop()
            start = loop.time()
            async for msg in ws:
                ev = json.loads(msg)
                if backlog and loop.time() - start < 0.5:
                    continue
                backlog = False
                t = ev.get("type")
                if t == "raw":
                    codes = tuple(ev.get("codes") or ())
                    name = ev.get("cmd") or "/".join(codes)
                    note = KNOWN.get(codes)
                    emit(f"{'  (' + note + ')' if note else 'RAW'} {name}  {ev.get('payload', '')}")
                elif t in ("find_phone", "music_button", "state", "error"):
                    emit(f"{t} {json.dumps({k: v for k, v in ev.items() if k != 'type'})}")

    threading.Thread(target=read_labels, daemon=True).start()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except OSError:
        print("Can't reach CMF Desk on 127.0.0.1:8765. Is it running?")
    finally:
        out.close()


if __name__ == "__main__":
    main()
