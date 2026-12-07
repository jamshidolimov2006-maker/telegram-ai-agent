"""AI agent vositalari: web-qidiruv, vaqt va eslatmalar."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

# O'zbekiston — doimiy UTC+5 (yoz/qish vaqti o'zgarishi yo'q)
UZ_TZ = timezone(timedelta(hours=5))


def web_search(query: str) -> str:
    """Search the web (DuckDuckGo) for current information: news, prices, facts.

    Args:
        query: The search query.
    """
    from ddgs import DDGS

    last_error = "Hech narsa topilmadi."
    for attempt in range(2):  # ba'zan birinchi urinish vaqtincha natija bermaydi
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(query, max_results=5))
        except Exception as e:  # tarmoq xatosi, rate-limit va h.k.
            logger.warning("web_search xatosi (urinish %s): %r", attempt + 1, e)
            last_error = str(e)
            time.sleep(1.5)
            continue

        if not results:
            last_error = "Hech narsa topilmadi."
            time.sleep(1.0)
            continue

        blocks = []
        for i, r in enumerate(results, 1):
            blocks.append(
                f"{i}. {r.get('title', '')}\n"
                f"   Manba: {r.get('href', '')}\n"
                f"   {r.get('body', '')}"
            )
        return "\n\n".join(blocks)

    # DDGS ishlamasa — Vikipediya API dan zaxira qidiruv (serverlarda barqaror)
    try:
        wiki = _wiki_search(query)
        if wiki:
            logger.info("web_search: Vikipediya fallback ishladi (%s natija)", len(wiki))
            return "\n\n".join(wiki)
    except Exception as e:
        logger.warning("web_search Vikipediya xatosi: %r", e)

    return f"Qidiruvda natija topilmadi: {last_error}"


def _wiki_search(query: str, max_results: int = 3) -> list[str]:
    """Vikipediya API dan qidiruv (DDG bloklanganda zaxira)."""
    import json
    import re
    import urllib.parse
    import urllib.request

    def _get(url: str) -> dict:
        req = urllib.request.Request(
            url, headers={"User-Agent": "BilimdonBot/1.0 (student project)"}
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())

    for lang in ("uz", "ru", "en"):  # avval o'zbekcha, keyin boshqalar
        api = (
            f"https://{lang}.wikipedia.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "format": "json",
                    "utf8": "1",
                    "srlimit": max_results,
                }
            )
        )
        try:
            data = _get(api)
        except Exception:
            continue
        hits = data.get("query", {}).get("search", [])
        if not hits:
            continue
        out = []
        for i, h in enumerate(hits, 1):
            snippet = re.sub(r"<[^>]+>", "", h.get("snippet", ""))
            out.append(f"{i}. {h.get('title', '')} (Vikipediya, {lang})\n   {snippet}")
        return out
    return []


def _ddg_html_search(query: str, max_results: int = 5) -> list[str]:
    """DuckDuckGo HTML sahifasidan sodda qidiruv (API bloklanganda zaxira)."""
    import html as htmllib
    import re
    import urllib.parse
    import urllib.request

    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        page = resp.read().decode("utf-8", "ignore")

    def _clean(s: str) -> str:
        return htmllib.unescape(re.sub(r"<[^>]+>", "", s)).strip()

    titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', page, re.S)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', page, re.S)
    out = []
    for i in range(min(max_results, len(titles))):
        snip = _clean(snippets[i]) if i < len(snippets) else ""
        out.append(f"{i + 1}. {_clean(titles[i])}\n   {snip}")
    return out


def get_current_time() -> str:
    """Get the current date and time (Asia/Tashkent, UTC+5).

    Returns:
        Current date and time as a string.
    """
    now = datetime.now(UZ_TZ)
    return now.strftime("%Y-%m-%d %H:%M:%S — Asia/Tashkent (UTC+5)")


_WCODES = {
    0: "Ochiq osmon", 1: "Asosan ochiq", 2: "Bulutli", 3: "Qattiq bulutli",
    45: "Tuman", 48: "Muzli tuman",
    51: "Yengil yog'inchasi", 53: "O'rta yog'inchasi", 55: "Kuchli yog'inchasi",
    61: "Yengil yomg'ir", 63: "O'rta yomg'ir", 65: "Kuchli yomg'ir",
    66: "Muzli yomg'ir", 67: "Kuchli muzli yomg'ir",
    71: "Yengil qor", 73: "Qor", 75: "Kuchli qor", 77: "Qor donachalari",
    80: "Yomg'ir shamoli", 81: "Kuchli yomg'ir shamoli", 82: "Juda kuchli yomg'ir",
    85: "Qor shamoli", 86: "Kuchli qor shamoli",
    95: "Chaqmoqli bo'ron", 96: "Bo'ronli yomg'ir", 99: "Kuchli bo'ron",
}


def get_weather(city: str) -> str:
    """Get current weather and a 3-day forecast for a city.

    Uses the free Open-Meteo API (no API key needed).

    Args:
        city: City name, e.g. "Toshkent" or "Samarqand".
    """
    import json
    import urllib.parse
    import urllib.request

    def _fetch(url: str) -> dict:
        req = urllib.request.Request(url, headers={"User-Agent": "BilimdonBot/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())

    w = None
    last_err = None
    for attempt in range(2):  # birinchi urinish ba'zan vaqtincha uziladi
        try:
            geo_url = (
                "https://geocoding-api.open-meteo.com/v1/search?"
                + urllib.parse.urlencode(
                    {"name": city, "count": 1, "language": "uz", "format": "json"}
                )
            )
            results = _fetch(geo_url).get("results") or []
            if not results:
                return (
                    f"Shahar topilmadi: {city}. Boshqa nom bilan urinib ko'ring "
                    f"(masalan: Toshkent)."
                )
            loc = results[0]
            name = loc.get("name", city)
            country = loc.get("country", "")

            weather_url = (
                "https://api.open-meteo.com/v1/forecast?"
                + urllib.parse.urlencode(
                    {
                        "latitude": loc["latitude"],
                        "longitude": loc["longitude"],
                        "current": (
                            "temperature_2m,apparent_temperature,relative_humidity_2m,"
                            "weather_code,wind_speed_10m"
                        ),
                        "daily": (
                            "temperature_2m_max,temperature_2m_min,weather_code,"
                            "precipitation_probability_max"
                        ),
                        "forecast_days": 3,
                        "timezone": "auto",
                    }
                )
            )
            w = _fetch(weather_url)
            break
        except Exception as e:
            last_err = e
            logger.warning("get_weather xatosi (urinish %s): %r", attempt + 1, e)
            time.sleep(1.5)
    if w is None:
        return f"Ob-havoni olishda xatolik: {last_err}"

    def _wcode(c) -> str:
        return _WCODES.get(c, "Noma'lum")

    cur = w.get("current", {})
    daily = w.get("daily", {})
    times = daily.get("time", [])
    precip = daily.get("precipitation_probability_max") or [None] * len(times)

    lines = [
        f"🌤 Ob-havo: {name}" + (f", {country}" if country else ""),
        (
            f"Hozir: {cur.get('temperature_2m')}°C "
            f"(his qilinishi {cur.get('apparent_temperature')}°C), "
            f"{_wcode(cur.get('weather_code'))}"
        ),
        (
            f"Namlik: {cur.get('relative_humidity_2m')}%, "
            f"Shamol: {cur.get('wind_speed_10m')} km/s"
        ),
        "",
        "Prognoz (3 kun):",
    ]
    for i in range(min(3, len(times))):
        p = f", yomg'ir ehtimoli {precip[i]}%" if precip[i] is not None else ""
        lines.append(
            f"• {times[i]}: {daily.get('temperature_2m_min', ['?'])[i]}…"
            f"{daily.get('temperature_2m_max', ['?'])[i]}°C, "
            f"{_wcode((daily.get('weather_code') or [None])[i])}{p}"
        )
    return "\n".join(lines)


class ReminderStore:
    """Eslatmalarni saqlaydi va muddati tugaganlarini qaytaradi.

    Xotirada saqlanadi: server qayta ishga tushsa eslatmalar yo'qoladi.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[dict] = []

    def add(self, chat_id: int, text: str, minutes: float) -> str:
        minutes = max(1.0, min(1440.0, float(minutes)))
        fire_at = time.time() + minutes * 60
        with self._lock:
            self._items.append({"chat_id": chat_id, "text": text, "fire_at": fire_at})
        when = datetime.now(UZ_TZ) + timedelta(minutes=minutes)
        return (
            f"Eslatma qo'yildi: soat {when.strftime('%H:%M')} da "
            f"({int(minutes)} daqiqadan keyin) xabar beraman.\n"
            f"Eslatma: {text}"
        )

    def pop_due(self) -> list[dict]:
        """Muddati tugagan eslatmalarni olib tashlaydi (thread-safe)."""
        now = time.time()
        with self._lock:
            due = [i for i in self._items if i["fire_at"] <= now]
            self._items = [i for i in self._items if i["fire_at"] > now]
        return due
