"""AI agent vositalari: web-qidiruv, vaqt, ob-havo va eslatmalar."""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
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


def get_current_time() -> str:
    """Get the current date and time (Asia/Tashkent, UTC+5).

    Returns:
        Current date and time as a string.
    """
    now = datetime.now(UZ_TZ)
    return now.strftime("%Y-%m-%d %H:%M:%S — Asia/Tashkent (UTC+5)")


# ---------------------------------------------------------------------------
# Ob-havo: Met.no (asosiy, bepul/kalitsiz) + Open-Meteo (zaxira)
# ---------------------------------------------------------------------------

# O'zbekiston shaharlari: nom → (kenglik, uzunlik)
_CITIES: dict[str, tuple[float, float]] = {
    "toshkent": (41.31, 69.24),
    "samarqand": (39.65, 66.96),
    "buxoro": (39.77, 64.42),
    "namangan": (41.00, 71.67),
    "andijon": (40.78, 72.34),
    "fargona": (40.38, 71.79),
    "kokon": (40.53, 71.79),
    "nukus": (42.46, 59.60),
    "karshi": (38.86, 65.78),
    "termiz": (37.22, 67.28),
    "guliston": (40.49, 68.79),
    "jizzax": (40.12, 67.84),
    "urganch": (41.55, 60.63),
    "navoiy": (40.08, 65.38),
    "shahrisabz": (39.06, 66.83),
    "chirchiq": (41.47, 69.55),
    "bekobod": (40.22, 69.23),
    "denov": (38.27, 67.90),
    "koson": (39.03, 65.58),
    "kitob": (39.05, 66.57),
    "uchqorgon": (41.07, 71.20),
    "zarafshon": (41.57, 64.19),
    "xiva": (41.38, 60.36),
    "angren": (41.02, 70.14),
    "almalyk": (40.84, 69.60),
    "quvasoy": (40.30, 71.98),
    "margilon": (40.47, 71.72),
    "shahrixon": (40.62, 68.80),
    "sirdaryo": (40.84, 68.66),
    "ohangaron": (41.06, 69.22),
    "boysun": (38.21, 66.84),
    "qoqkon": (40.53, 71.79),
    "tashkent": (41.31, 69.24),
}


def _norm_city(name: str) -> str:
    """Shahar nomini soddalashtiradi: 'Toshkent shahar' → 'toshkent'."""
    s = name.strip().lower()
    for ch in ("'", "`", "ʻ", "’", "shahar", "viloyat", "sh.", ",", "."):
        s = s.replace(ch, " ")
    return " ".join(s.split())


def _resolve_city(name: str) -> tuple[float, float, str] | None:
    """Shahar nomidan (kenglik, uzunlik, nom) topadi."""
    key = _norm_city(name)
    # 1) Bazamizdagi shaharlar
    for city, coords in _CITIES.items():
        if city == key or city in key or key in city:
            return coords[0], coords[1], city.capitalize()
    # 2) Open-Meteo geocoding (ba'zan ishlaydi)
    try:
        import json
        import urllib.parse
        import urllib.request

        url = (
            "https://geocoding-api.open-meteo.com/v1/search?"
            + urllib.parse.urlencode(
                {"name": name, "count": 1, "language": "uz", "format": "json"}
            )
        )
        req = urllib.request.Request(url, headers={"User-Agent": "BilimdonBot/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            results = json.loads(resp.read().decode()).get("results") or []
        if results:
            loc = results[0]
            return loc["latitude"], loc["longitude"], loc.get("name", name)
    except Exception as e:
        logger.warning("geocoding xatosi: %r", e)
    return None


def _metno_weather(lat: float, lon: float, display: str) -> str | None:
    """Met.no (yr.no) dan ob-havo. Muvaffaqiyatsiz bo'lsa None qaytaradi."""
    import json
    import urllib.request
    from datetime import datetime as dt

    url = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat}&lon={lon}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "BilimdonBot/1.0 (student project; contact: none)"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode())

    ts = data["properties"]["timeseries"]
    if not ts:
        return None

    def _sym(part: dict | None) -> str:
        if not part:
            return ""
        code = part.get("details", {}).get("symbol_code", "") or ""
        c = code.split("_")[0]
        mapping = {
            "clearsky": "Ochiq osmon",
            "fair": "Asosan ochiq",
            "partlycloudy": "Qisman bulutli",
            "cloudy": "Bulutli",
            "fog": "Tuman",
            "lightrain": "Yengil yomg'ir",
            "rain": "Yomg'ir",
            "heavyrain": "Kuchli yomg'ir",
            "sleet": "Qor-yomg'ir",
            "snow": "Qor",
            "thunderstorm": "Chaqmoq",
        }
        for k, v in mapping.items():
            if c.startswith(k):
                return v
        return ""

    # Hozirgi holat
    cur = ts[0]
    inst = cur["data"]["instant"]["details"]
    temp = inst.get("air_temperature")
    wind = inst.get("wind_speed")
    sym = _sym(cur["data"].get("next_1_hours")) or _sym(cur["data"].get("next_6_hours"))

    # Kunlik agregat (Asia/Tashkent bo'yicha)
    days: dict[str, dict] = {}
    for item in ts:
        t = dt.fromisoformat(item["time"].replace("Z", "+00:00")).astimezone(UZ_TZ)
        day = t.strftime("%Y-%m-%d")
        a = item["data"]["instant"]["details"].get("air_temperature")
        if a is None:
            continue
        slot = days.setdefault(day, {"min": a, "max": a, "precip": 0.0, "sym": ""})
        slot["min"] = min(slot["min"], a)
        slot["max"] = max(slot["max"], a)
        h1 = item["data"].get("next_1_hours", {}).get("details", {})
        slot["precip"] += float(h1.get("precipitation_amount") or 0)
        if not slot["sym"]:
            slot["sym"] = _sym(item["data"].get("next_1_hours"))

    lines = [
        f"🌤 Ob-havo: {display} (Met.no)",
        (
            f"Hozir: {round(temp, 1) if temp is not None else '?'}°C"
            + (f", {sym}" if sym else "")
            + (f", shamol {round(wind, 1)} m/s" if wind is not None else "")
        ),
        "",
        "Prognoz (3 kun):",
    ]
    for i, (day, s) in enumerate(list(days.items())[:3]):
        precip = (
            f", yomg'ir {round(s['precip'], 1)} mm" if s["precip"] >= 0.1 else ""
        )
        lines.append(
            f"• {day}: {round(s['min'])}…{round(s['max'])}°C"
            + (f", {s['sym']}" if s["sym" if False else "sym"] else "")
            + precip
        )
    return "\n".join(lines)


def _openmeteo_weather(lat: float, lon: float, display: str) -> str | None:
    """Open-Meteo dan ob-havo (zaxira — ba'zan 429 beradi)."""
    import json
    import urllib.parse
    import urllib.request

    url = (
        "https://api.open-meteo.com/v1/forecast?"
        + urllib.parse.urlencode(
            {
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max",
                "forecast_days": 3,
                "timezone": "auto",
            }
        )
    )
    req = urllib.request.Request(url, headers={"User-Agent": "BilimdonBot/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        w = json.loads(resp.read().decode())

    codes = {0: "Ochiq osmon", 1: "Asosan ochiq", 2: "Bulutli", 3: "Qattiq bulutli",
             45: "Tuman", 48: "Muzli tuman", 51: "Yengil yog'inchasi",
             61: "Yengil yomg'ir", 63: "O'rta yomg'ir", 65: "Kuchli yomg'ir",
             71: "Qor", 73: "Qor", 75: "Kuchli qor", 80: "Yomg'ir shamoli",
             81: "Kuchli yomg'ir", 95: "Chaqmoqli bo'ron"}
    cur = w.get("current", {})
    daily = w.get("daily", {})
    unk = "Nomaʼlum"
    cur_code = codes.get(cur.get("weather_code"), unk)
    lines = [
        f"🌤 Ob-havo: {display} (Open-Meteo)",
        f"Hozir: {cur.get('temperature_2m')}°C, {cur_code}",
        "",
        "Prognoz (3 kun):",
    ]
    for i in range(min(3, len(daily.get("time", [])))):
        p = daily.get("precipitation_probability_max") or [None] * 3
        extra = f", yomg'ir {p[i]}%" if p[i] is not None else ""
        d_code = codes.get((daily.get("weather_code") or [None])[i], unk)
        lines.append(
            f"• {daily['time'][i]}: {daily['temperature_2m_min'][i]}…"
            f"{daily['temperature_2m_max'][i]}°C, {d_code}{extra}"
        )
    return "\n".join(lines)


def get_weather(city: str) -> str:
    """Get current weather and a 3-day forecast for a city (Uzbekistan and worldwide).

    Uses Met.no (free, no API key) with Open-Meteo as fallback.

    Args:
        city: City name, e.g. "Toshkent" or "Samarqand".
    """
    resolved = _resolve_city(city)
    if not resolved:
        return (
            f"Shahar topilmadi: {city}. Quyidagilardan birini yozing: "
            f"Toshkent, Samarqand, Buxoro, Namangan, Andijon, Farg'ona, "
            f"Nukus, Qarshi, Termiz, Guliston, Jizzax, Urganch, Navoiy."
        )
    lat, lon, display = resolved

    try:
        result = _metno_weather(lat, lon, display)
        if result:
            logger.info("get_weather: Met.no ishladi (%s)", display)
            return result
    except Exception as e:
        logger.warning("get_weather Met.no xatosi: %r", e)

    try:
        result = _openmeteo_weather(lat, lon, display)
        if result:
            logger.info("get_weather: Open-Meteo ishladi (%s)", display)
            return result
    except Exception as e:
        logger.warning("get_weather Open-Meteo xatosi: %r", e)

    return (
        "Ob-havo xizmatlari hozircha javob bermayapti. "
        "Birozdan keyin qayta urinib ko'ring."
    )


class ReminderStore:
    """Eslatmalarni saqlaydi va muddati tugaganlarini qaytaradi.

    GitHub'ga (bot-state branch, reminders.json) saqlanadi — server
    qayta ishga tushsa ham eslatmalar tiklanadi. GITHUB_TOKEN bo'lmasa
    faqat xotirada ishlaydi.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._gh_repo = os.getenv("GITHUB_REPO", "").strip()
        self._gh_token = os.getenv("GITHUB_TOKEN", "").strip()
        self._gh_branch = "bot-state"
        self._gh_path = "reminders.json"
        self._load_github()

    # ---------- GitHub saqlash ----------
    def _gh_api(self, path: str, payload: dict | None = None, method: str = "GET"):
        url = f"https://api.github.com{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self._gh_token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "bilimdon-bot",
            },
            method=method,
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())

    def _load_github(self) -> None:
        if not (self._gh_repo and self._gh_token):
            logger.info("GitHub saqlash o'chirilgan — eslatmalar xotirada saqlanadi.")
            return
        try:
            info = self._gh_api(
                f"/repos/{self._gh_repo}/contents/{self._gh_path}"
                f"?ref={self._gh_branch}"
            )
            content = base64.b64decode(info["content"]).decode("utf-8")
            items = json.loads(content)
            cutoff = time.time() - 24 * 3600  # 1 soatdan oldin tugaganlar — tashlanadi
            self._items = [
                i
                for i in items
                if isinstance(i, dict) and float(i.get("fire_at", 0)) > cutoff
            ]
            logger.info("GitHub'dan %d eslatma yuklandi.", len(self._items))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                logger.info("Eslatmalar fayli yo'q (birinchi marta).")
            else:
                logger.warning("GitHub'dan o'qish xatosi: HTTP %s", e.code)
        except Exception:
            logger.exception("GitHub'dan yuklashda xatolik")

    def _save_github(self) -> None:
        if not (self._gh_repo and self._gh_token):
            return
        try:
            sha = None
            try:
                info = self._gh_api(
                    f"/repos/{self._gh_repo}/contents/{self._gh_path}"
                    f"?ref={self._gh_branch}"
                )
                sha = info.get("sha")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
            payload = {
                "message": f"bot: eslatmalar yangilandi ({len(self._items)} ta)",
                "content": base64.b64encode(
                    json.dumps(self._items, ensure_ascii=False).encode("utf-8")
                ).decode(),
                "branch": self._gh_branch,
            }
            if sha:
                payload["sha"] = sha
            try:
                self._gh_api(
                    f"/repos/{self._gh_repo}/contents/{self._gh_path}",
                    payload,
                    "PUT",
                )
            except urllib.error.HTTPError as e:
                if e.code in (404, 422) and sha is None:
                    # Branch yo'q — main dan yaratib, qayta urinamiz
                    ref = self._gh_api(f"/repos/{self._gh_repo}/git/ref/heads/main")
                    self._gh_api(
                        f"/repos/{self._gh_repo}/git/refs",
                        {
                            "ref": f"refs/heads/{self._gh_branch}",
                            "sha": ref["object"]["sha"],
                        },
                        "POST",
                    )
                    self._gh_api(
                        f"/repos/{self._gh_repo}/contents/{self._gh_path}",
                        payload,
                        "PUT",
                    )
                else:
                    raise
            logger.info(
                "GitHub'ga saqlandi: %d eslatma (branch=%s)",
                len(self._items),
                self._gh_branch,
            )
        except Exception:
            logger.exception("GitHub'ga saqlashda xatolik")

    def add(self, chat_id: int, text: str, minutes: float) -> str:
        minutes = max(1.0, min(1440.0, float(minutes)))
        fire_at = time.time() + minutes * 60
        with self._lock:
            self._items.append({"chat_id": chat_id, "text": text, "fire_at": fire_at})
        self._save_github()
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
        if due:
            self._save_github()
        return due
