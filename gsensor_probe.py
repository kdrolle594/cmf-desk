"""Read-only probe of the watch accelerometer, through the running CMF Desk app.

It asks CMF Desk for `AT GETGSENSOR` readings (a read-only factory-shell query; CMF Desk refuses
anything else) as fast as the watch answers, for 20 s, and logs every reply. It never opens its
own Bluetooth link and sends nothing else to the watch.

Usage (CMF Desk running, watch connected):
  python gsensor_probe.py            # 20 s
  python gsensor_probe.py 30         # 30 s
Hold the watch still for 5 s, then do 5 slow curls. Run it again with the watch screen off.
Everything is also written to curl-logs/gsensor-<time>.log in this folder.
"""
import json
import sys
import time
import urllib.error
import urllib.request

from pathlib import Path

URL = "http://127.0.0.1:8765/api/gsensor"


def read() -> dict:
    with urllib.request.urlopen(URL, timeout=5) as r:
        return json.load(r)


def main() -> None:
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
    folder = Path(__file__).resolve().parent / "curl-logs"
    folder.mkdir(exist_ok=True)
    path = folder / f"gsensor-{time.strftime('%Y%m%d-%H%M%S')}.log"
    out = open(path, "a", encoding="utf-8")

    def emit(line: str) -> None:
        print(line, flush=True)
        out.write(line + "\n")
        out.flush()

    emit(f"reading for {secs:.0f} s (log: {path})")
    start = time.monotonic()
    ok = changed = 0
    last = None
    while time.monotonic() - start < secs:
        t = time.monotonic() - start
        try:
            r = read()
        except urllib.error.HTTPError as e:
            emit(f"{t:6.2f}  error {e.code}: {e.read().decode(errors='ignore')}")
            time.sleep(1)
            continue
        except Exception as e:
            emit(f"{t:6.2f}  error: {e}")
            time.sleep(1)
            continue
        ok += 1
        if r["parsed"] and r["parsed"] != last:
            changed += 1
            last = r["parsed"]
        emit(f"{t:6.2f}  {r['ms']:4d} ms  raw={r['raw']!r}  parsed={r['parsed']}")
    took = time.monotonic() - start
    emit(f"replies: {ok} in {took:.1f} s ({ok / took:.1f}/s); readings that changed: {changed} "
         f"({changed / took:.1f}/s)")
    out.close()


if __name__ == "__main__":
    main()
