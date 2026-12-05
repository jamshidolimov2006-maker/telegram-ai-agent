"""AI agent vositalari: web-qidiruv, vaqt va eslatmalar."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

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

    return f"Qidiruvda natija topilmadi: {last_error}"


def get_current_time() -> str:
    """Get the current date and time (Asia/Tashkent, UTC+5).

    Returns:
        Current date and time as a string.
    """
    now = datetime.now(UZ_TZ)
    return now.strftime("%Y-%m-%d %H:%M:%S — Asia/Tashkent (UTC+5)")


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
