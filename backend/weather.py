"""Weather for the watch: Open-Meteo forecast -> CMF WEATHER_SET_1 payload (layout from Gadgetbridge)."""
import asyncio
import json
import logging
import math
import struct
import urllib.parse
import urllib.request
from typing import Awaitable, Callable

log = logging.getLogger("weather")
REFRESH_S = 60 * 60
_UA = {"User-Agent": "cmf-desk"}

# Open-Meteo WMO weather codes -> CMF watch icon bytes (from Gadgetbridge Weather.mapToCmfCondition)
_WMO = {0: 1, 1: 26, 2: 26, 3: 3, 45: 6, 48: 6,
        51: 4, 53: 4, 55: 4, 56: 14, 57: 14, 61: 4, 63: 4, 65: 4, 66: 14, 67: 14,
        71: 5, 73: 5, 75: 5, 77: 5, 80: 4, 81: 4, 82: 4, 85: 5, 86: 5, 95: 9, 96: 9, 99: 9}
_NIGHT = {1: 23, 26: 24}   # clear -> stars, partly cloudy -> cloud with moon


def wmo_to_cmf(code: int, is_day: bool) -> int:
    c = _WMO.get(int(code), 3)
    return c if is_day else _NIGHT.get(c, c)


def _r(x) -> int:
    return int(math.floor(float(x) + 0.5))


def _t(celsius) -> int:
    return max(0, min(255, _r(celsius) + 100))   # watch wants degC + 100 in one byte


def _block(cond: int, temp, tmax, tmin, hum, uv, wind) -> bytes:
    return struct.pack(">BBBBBHBB", cond, _t(temp), _t(tmax), _t(tmin),
                       max(0, min(100, _r(hum))), 0, max(0, min(255, _r(uv))), max(0, min(255, _r(wind))))


_EMPTY_DAY = bytes([0, 1, 1, 1, 0, 0, 0, 0, 0])


def build_payload(fc: dict, location: str, now: float) -> bytes:
    cur, d, h = fc["current"], fc["daily"], fc["hourly"]
    out = _block(wmo_to_cmf(cur["weather_code"], bool(cur.get("is_day", 1))), cur["temperature_2m"],
                 d["temperature_2m_max"][0], d["temperature_2m_min"][0], cur.get("relative_humidity_2m", 0),
                 cur.get("uv_index", 0), cur.get("wind_speed_10m", 0))
    for i in range(1, 7):                       # 6 future days, tomorrow first
        if i < len(d["weather_code"]):
            mx = d["temperature_2m_max"][i]
            out += _block(wmo_to_cmf(d["weather_code"][i], True), mx, mx, d["temperature_2m_min"][i],
                          (d.get("relative_humidity_2m_mean") or [0] * 7)[i] or 0,
                          (d.get("uv_index_max") or [0] * 7)[i] or 0, 0)
        else:
            out += _EMPTY_DAY
    next_hour = math.ceil(now / 3600) * 3600
    hours = b""
    for t, temp, code, day in zip(h["time"], h["temperature_2m"], h["weather_code"], h.get("is_day", [])):
        if t < next_hour:
            continue
        if len(hours) == 48:
            break
        hours += bytes([_t(temp), wmo_to_cmf(code, bool(day))])
    out += hours + b"\x01\x00" * (24 - len(hours) // 2)
    name = location.encode()[:30].decode(errors="ignore").encode()
    return out + name.ljust(30, b"\0")


# ---------- Open-Meteo (blocking; run in a thread) ----------
def _get(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=15) as r:
        return json.loads(r.read().decode())


def _geocode(name: str) -> dict | None:
    q = urllib.parse.urlencode({"name": name, "count": 1, "language": "en", "format": "json"})
    res = _get(f"https://geocoding-api.open-meteo.com/v1/search?{q}").get("results") or []
    if not res:
        return None
    r = res[0]
    label = ", ".join(x for x in (r.get("name"), r.get("admin1"), r.get("country")) if x)
    return {"name": r["name"], "label": label, "lat": r["latitude"], "lon": r["longitude"]}


def _forecast(lat: float, lon: float) -> dict:
    q = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "timezone": "auto", "timeformat": "unixtime", "forecast_days": 7,
        "current": "temperature_2m,relative_humidity_2m,weather_code,is_day,wind_speed_10m,uv_index",
        "hourly": "temperature_2m,weather_code,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,relative_humidity_2m_mean,uv_index_max"})
    return _get(f"https://api.open-meteo.com/v1/forecast?{q}")


async def geocode(name: str) -> dict | None:
    return await asyncio.to_thread(_geocode, name)


async def fetch(lat: float, lon: float) -> dict:
    return await asyncio.to_thread(_forecast, lat, lon)


async def run(refresh: Callable[[], Awaitable[None]], wake: asyncio.Event) -> None:
    """Calls `refresh` every hour, or right away when `wake` is set."""
    while True:
        try:
            await refresh()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("weather refresh failed: %s", e)
        try:
            await asyncio.wait_for(wake.wait(), REFRESH_S)
        except asyncio.TimeoutError:
            pass
        wake.clear()
