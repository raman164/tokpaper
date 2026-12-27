# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Open-Meteo weather URL building, WMO code descriptions and response parsing."""

__all__ = ["weather_url", "describe", "parse_open_meteo"]

_WMO = {
    0: "Clear",
    1: "Mostly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    56: "Freezing drizzle",
    57: "Heavy freezing drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light showers",
    81: "Showers",
    82: "Heavy showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Thunderstorm with heavy hail",
}


def weather_url(lat, lon, units="metric"):
    """Return an Open-Meteo forecast API URL for the given coordinates."""
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day"
        "&hourly=temperature_2m,precipitation_probability,weather_code,is_day"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"
        "&timezone=auto&forecast_days=7"
    )
    if units == "imperial":
        url += "&temperature_unit=fahrenheit&wind_speed_unit=mph"
    return url


def describe(code):
    """Map a WMO weather code to a short English description ('Unknown' if unrecognized)."""
    try:
        code = int(code)
    except (TypeError, ValueError):
        return "Unknown"
    if code in _WMO:
        return _WMO[code]
    if 0 <= code <= 99:
        return "Cloudy" if code in (2, 3) else "Unknown conditions"
    return "Unknown"


def _hhmm(iso):
    """Extract HH:MM from an ISO timestamp like '2026-12-27T08:05'; None if unparsable."""
    if not isinstance(iso, str) or len(iso) < 16 or iso[10] != "T":
        return None
    value = iso[11:16]
    if len(value) == 5 and value[2] == ":":
        return value
    return None


def _date_part(iso):
    if not isinstance(iso, str) or len(iso) < 10:
        return None
    return iso[:10]


def parse_open_meteo(d):
    """Parse an Open-Meteo forecast JSON payload into the app's weather shape.

    Never raises; missing pieces become None or empty lists.
    """
    out = {
        "temp": None, "feels": None, "humidity": None, "wind": None,
        "code": None, "is_day": False, "desc": "Unknown",
        "hourly": [], "daily": [],
    }
    if not isinstance(d, dict):
        return out
    current = d.get("current") or {}
    if isinstance(current, dict):
        t = current.get("temperature_2m")
        out["temp"] = t if isinstance(t, (int, float)) else None
        f = current.get("apparent_temperature")
        out["feels"] = f if isinstance(f, (int, float)) else None
        h = current.get("relative_humidity_2m")
        out["humidity"] = h if isinstance(h, (int, float)) else None
        w = current.get("wind_speed_10m")
        out["wind"] = w if isinstance(w, (int, float)) else None
        code = current.get("weather_code")
        if isinstance(code, int):
            out["code"] = code
            out["desc"] = describe(code)
        out["is_day"] = bool(current.get("is_day"))

    # Hourly: next 24 entries starting at the hour of current.time.
    hourly_block = d.get("hourly") or {}
    if isinstance(hourly_block, dict):
        times = hourly_block.get("time") or []
        temps = hourly_block.get("temperature_2m") or []
        pops = hourly_block.get("precipitation_probability") or []
        codes = hourly_block.get("weather_code") or []
        days = hourly_block.get("is_day") or []
        cur_time = current.get("time") if isinstance(current, dict) else None
        start = 0
        if isinstance(cur_time, str) and len(times) > 0:
            hour_prefix = cur_time[:13]  # 'YYYY-MM-DDTHH'
            for i, t in enumerate(times):
                if isinstance(t, str) and t.startswith(hour_prefix):
                    start = i
                    break
        for i in range(start, min(start + 24, len(times))):
            entry = {"time": _hhmm(times[i]), "temp": None, "pop": None, "code": None, "is_day": None}
            tc = temps[i] if i < len(temps) else None
            entry["temp"] = tc if isinstance(tc, (int, float)) else None
            pc = pops[i] if i < len(pops) else None
            entry["pop"] = pc if isinstance(pc, (int, float)) else None
            wc = codes[i] if i < len(codes) else None
            if isinstance(wc, int):
                entry["code"] = wc
            dv = days[i] if i < len(days) else None
            if isinstance(dv, (bool, int)):
                entry["is_day"] = bool(dv)
            out["hourly"].append(entry)

    # Daily: 7 entries.
    daily_block = d.get("daily") or {}
    if isinstance(daily_block, dict):
        times = daily_block.get("time") or []
        codes = daily_block.get("weather_code") or []
        tmax = daily_block.get("temperature_2m_max") or []
        tmin = daily_block.get("temperature_2m_min") or []
        pops = daily_block.get("precipitation_probability_max") or []
        sunrises = daily_block.get("sunrise") or []
        sunsets = daily_block.get("sunset") or []
        for i in range(min(7, len(times))):
            wc = codes[i] if i < len(codes) else None
            code_val = wc if isinstance(wc, int) else None
            entry = {
                "date": _date_part(times[i]),
                "code": code_val,
                "desc": describe(code_val) if code_val is not None else "Unknown",
                "tmax": tmax[i] if i < len(tmax) and isinstance(tmax[i], (int, float)) else None,
                "tmin": tmin[i] if i < len(tmin) and isinstance(tmin[i], (int, float)) else None,
                "pop": pops[i] if i < len(pops) and isinstance(pops[i], (int, float)) else None,
                "sunrise": _hhmm(sunrises[i]) if i < len(sunrises) else None,
                "sunset": _hhmm(sunsets[i]) if i < len(sunsets) else None,
            }
            out["daily"].append(entry)
    return out
