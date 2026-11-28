from backend import weather as w

H = 3600
NOW = 1_795_744_800 + 15 * 60          # some time 15 min past an hour


def forecast(days=7, hours=48):
    base = NOW - 15 * 60 - 3 * H        # hourly series starts 3 h before "now"
    return {
        "current": {"temperature_2m": 21.6, "relative_humidity_2m": 55, "weather_code": 2,
                    "is_day": 1, "wind_speed_10m": 12.4, "uv_index": 3.2},
        "hourly": {"time": [base + i * H for i in range(hours)],
                   "temperature_2m": [10.0 + i for i in range(hours)],
                   "weather_code": [61] * hours, "is_day": [1] * hours},
        "daily": {"weather_code": [3, 95, 71, 0, 45, 80, 2][:days],
                  "temperature_2m_max": [24.4, 18, 2, 30, 15, 16, 17][:days],
                  "temperature_2m_min": [12.5, 9, -3, 20, 8, 9, 10][:days],
                  "relative_humidity_2m_mean": [60] * days, "uv_index_max": [5.0] * days},
    }


def test_wmo_mapping_day_and_night():
    assert w.wmo_to_cmf(0, True) == 1 and w.wmo_to_cmf(0, False) == 23
    assert w.wmo_to_cmf(2, True) == 26 and w.wmo_to_cmf(2, False) == 24
    assert w.wmo_to_cmf(3, True) == 3
    assert w.wmo_to_cmf(45, True) == 6
    assert w.wmo_to_cmf(63, True) == 4
    assert w.wmo_to_cmf(67, True) == 14
    assert w.wmo_to_cmf(75, True) == 5
    assert w.wmo_to_cmf(95, False) == 9
    assert w.wmo_to_cmf(999, True) == 3      # unknown -> overcast, never a crash


def test_payload_layout():
    p = w.build_payload(forecast(), "London", NOW)
    assert len(p) == 141
    # current: partly cloudy day, 22C, today's max 24 / min 13 (rounded), 55%, aqi 0, uv 3, wind 12
    assert p[:9] == bytes([26, 122, 124, 113, 55, 0, 0, 3, 12])
    # first forecast day = tomorrow (daily[1]): thunder, max 18 twice, min 9
    assert p[9:13] == bytes([9, 118, 118, 109])
    # day with negative min: snow, max 2, min -3
    assert p[18:22] == bytes([5, 102, 102, 97])
    # hourly starts at the next whole hour: series index 4 -> 14C, rain
    assert p[63:65] == bytes([114, 4])
    assert p[63 + 46:63 + 48] == bytes([10 + 4 + 23 + 100, 4])
    assert p[111:117] == b"London" and p[117:141] == bytes(24)


def test_payload_pads_missing_days_and_hours_and_cuts_long_names():
    p = w.build_payload(forecast(days=3, hours=10), "Llanfairpwllgwyngyllgogerychwyrndrobwll", NOW)
    assert len(p) == 141
    assert p[9 + 2 * 9: 9 + 3 * 9] == bytes([0, 1, 1, 1, 0, 0, 0, 0, 0])     # day 3 missing
    assert p[63 + 6 * 2: 63 + 7 * 2] == bytes([1, 0])                        # only 6 future hours
    assert p[111:141] == b"Llanfairpwllgwyngyllgogerychwy"
