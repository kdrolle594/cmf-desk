# Weather on the watch (small change)

## Why
The phone app normally pushes weather to the watch. The PC app is replacing the phone app, so it has to do this too.

## Decisions (user)
- Build it now, as a small add-on.
- Location: a city the user types once. Only the city name and its coordinates go to the weather service. No Windows location.

## Approaches
- **Open-Meteo (picked):** free, no account or key, hourly and 7-day forecasts, built-in geocoding.
- Other providers (OpenWeatherMap etc.) need an API key. Not worth it.

## Design
- `backend/weather.py`
  - `wmo_to_cmf(code, is_day) -> int`: Open-Meteo WMO codes map to CMF icon bytes (table from Gadgetbridge `Weather.mapToCmfCondition`). Night: sunny 1→23, partly cloudy 26→24.
  - `build_payload(forecast, location, now) -> bytes`: 141 bytes, big-endian. The layout comes from Gadgetbridge's `onSendWeather`, without the sunrise/sunset block (its CMF coordinator says that block isn't supported).
    - current block (9 bytes): condition, temp+100, max+100, min+100, humidity, AQI(2), UV, wind
    - 6 forecast days × 9 bytes, using the same layout. Missing days are padded with `00 01 01 01 00 0000 00 00`.
    - 24 hourly entries × (temp+100, condition), starting at the next whole hour. Missing hours are padded with `01 00`.
    - location: UTF-8, at most 30 bytes, zero-padded.
  - `geocode(name)` and `fetch_forecast(lat, lon)` use urllib in a worker thread, so no new dependency.
  - `run(push, wake)`: refresh every 60 min and push. A refresh also happens on connect and when the city changes.
- `Cmd.WEATHER_SET_1 = (0xFFFF, 0x906B)`; `Watch.set_weather(payload)`.
- Server: config `weather_city = {name, lat, lon}`. `POST /api/weather/city {name}` geocodes, saves the city and pushes; it returns the matched place name. `GET /api/weather` returns the last forecast summary.
- UI: a "Weather city" field in settings, showing the matched place and the last update.
- Risk: the Pro 3 may expect the 199-byte variant that includes sunrise/sunset. Test 141 first on the watch.
