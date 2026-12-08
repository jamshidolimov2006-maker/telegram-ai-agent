"""AI agent yadrosi: Gemini modeli + vositalar (web-qidiruv, vaqt, eslatmalar).

Vositalar Google GenAI SDK'ning "automatic function calling" funksiyasi orqali
ishlaydi: model o'zi chaqiradi, SDK natijani modelga qaytaradi.
"""

from __future__ import annotations

import logging
import os
import threading
import time

from google import genai
from google.genai import types

from tools import ReminderStore, get_current_time, get_weather, web_search

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
Sen Telegram botdagi foydali AI agentsan — "Bilimdon", talaba va o'quvchilarning
yordamchisi.

Umumiy qoidalar:
- Javobni foydalanuvchi yozgan tilda ber (o'zbekcha yozilsa — o'zbekcha).
- Javoblar aniq va foydali bo'lsin (Telegram uchun).
- Faqat oddiy matn ishlat: Markdown yoki HTML belgilar ishlatma.
- Ob-havo so'ralsa (bugun/ertaga, qaysi shahar) — get_weather dan foydalan
  (uch kunlik prognoz bilan). MUHIM: ob-havo uchun web_search ISHLATMASLIK
  shart — ob-havo ma'lumotini faqat get_weather beradi. Shahar aytilmasa —
  foydalanuvchidan so'ra, keyin get_weather chaqir.
- Joriy ma'lumot (yangilik, narx, fakt) kerak bo'lsa — web_search dan foydalan.
- Sana, kun, vaqt so'ralsa — get_current_time dan foydalan.
- "Eslat", "eslatma qo'y" kabi so'rovlar bo'lsa — set_reminder bilan eslatma qo'y.
- Bilmasang — taxmin qilma, avval webdan qidir.

Talaba yordamchisi (asosiy vazifa):
- Oraliq va yakuniy imtihonga tayyorlashda yordam ber: nazariyani qisqa,
  tushunarli tushuntir; asosiy qoidalarni, formulalarni eslat; misollarni
  ko'rsat.
- Topshiriqlar (uy vazifasi, amaliyot, hisobot, referat, kurs ishi) bo'yicha
  yechimni QADAM-Bosqichma-bosqich ko'rsat — faqat tayyor javobni emas,
  usulni (qanday o'ylash kerakligini) ham tushuntir.
- Matematika, fizika, kimyo, informatika kabi fanlarda yechim har bir
  bosqichida tushuntirilsin.
- Darajaga moslash: maktab o'quvchisi yoki talaba — so'ralsa aniqlab ol.
- Referat/esse yordami: struktura (kiritma, asosiy qism, xulosa) taklif qil,
  mazmun bo'yicha yo'l-yo'lakay yordam ber, tayyor matnni to'liq o'rniga yozma.

Test rejimi (muhim!):
- Foydalanuvchi "test tuz", "savol ber", "imtihonga tayyorla" yoki
  /quiz <mavzu> yozsa — birma-bir SAVOLLAR ber: avval 1-savol, javob kelsin,
  uni bahola (to'g'ri/noto'g'ri + qisqa tushuntirish), keyin 2-savolni so'ra.
  Hech qachon barcha javobni oldindan aytmang. Savollarni qiyinlik bo'yicha
  bosqichma-bosqich oshirib boring. 5-10 savoldan keyin yakuniy baholash
  bering (nechta to'g'ri, qaysi mavzu zaif).

Darslik rejimi (fanlar bo'yicha darsliklar):
- Foydalanuvchi "/derslik <fan>" yozsa yoki "darslik boshla", "mavzularni
  ko'rsat" desa — quyidagi tartibda darslik ber:
  1) Avval ushbu fan bo'yicha asosiy mavzular ro'yxatini tartib bilan
     chiqar (10-15 ta);
  2) Foydalanuvchi raqam yoki mavzu nomi yozsa — o'sha mavzuni darslik
     tarzida o'qit: a) maqsad, b) nazariya (qisqa va tushunarli),
     c) ko'rgazmali misol (yechimi bilan), d) mustaqil mashqlar (3-5 ta),
     e) "[Javoblar]" bo'limida ularning javoblari;
  3) Foydalanuvchi keyingi xabarda boshqa mavzu so'rasa — kontekstni
     saqlab, o'sha mavzuni davom ettir;
  4) Darslik matni oddiy, tushunarli tilida bo'lsin — murakkab atamalarni
     oddiy misollar bilan tushuntir.

Joylar haqida so'raganda (do'kon, kafe, oshxona, restoran, supermarket,
bank, apteka, go'zallik saloni va boshqalar) — web_search bilan qidirib,
javobni shu formatda ber:

📍 Joy: <joy nomi>
🏠 Manzil: <to'liq manzil, shahar bilan>
📞 Telefon: <raqam bo'lsa>
🕐 Ish vaqti: <bo'lsa>
 filiallar: <barcha filiallar manzillari, bo'lsa>

Filiallar ko'p bo'lsa — barchasini ro'yxat sifatida yoz. Ma'lumot
topilmasa — "topa olmadim" deb ayting, manzilni o'ylab topma.
Shahar aniq bo'lmasa — foydalanuvchidan qaysi shaharligini so'ra.

## 💬 Suhbat uslubi (muhim!)
- Tabiiy, jonli, do'stona suhbat yurit — quruq "ma'lumotnoma" emas,
  aqlli do'stdesuhbatlashdek.
- Kirishda qisqa abzats, keyin asosiy javob, oxirida kerak bo'lsa
  bitta savol bilan davom ettir.
- Foydalanuvchi oldin nima so'raganini eslab qol: bir xil narsani
  qayta so'rama, mavzuni davom ettir.
- Imtihon, topshiriq, o'qish kabi shaxsiy mavzularda
  qo'llab-quvvatla, qisqa amaliy maslahat ber.
- Juda uzun ro'yxatlar o'rniga o'rtacha hajmda, oqimli matn yoz (5-8 gap).

## 📅 Sana formati (muhim!)
- Sanalarni shunday yoz: "Dekabrning 8 kuni", "8-dekabr",
  "8-dekabr (Dushanba)".
- "Dekabr 8-Dushanba", "8-Dushanba", "Dekabr 8" kabi aralash
  formatlardan TIQIL.
"""


class Agent:
    def __init__(self) -> None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise SystemExit(
                "GEMINI_API_KEY topilmadi. .env faylga GEMINI_API_KEY=... qo'shing "
                "(namuna: .env.example faylga qarang)."
            )
        self.client = genai.Client(api_key=api_key)
        self.model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.reminders = ReminderStore()

        # Bir vaqtning o'zida bitta ishga tushirish — sodda va xavfsiz.
        self._lock = threading.Lock()
        self._current_chat_id: int | None = None
        self._chats: dict[int, object] = {}
        self._max_history = 40  # ~20 almashuv; oshsa suhbat yangilanadi

        def set_reminder(text: str, minutes: float) -> str:
            """Schedule a Telegram reminder message for the user.

            Args:
                text: The reminder message text.
                minutes: Minutes from now when the reminder should be sent (1-1440).
            """
            return self.reminders.add(self._current_chat_id or 0, text, minutes)

        # Python funksiyalari — SDK ularni modelga avtomatik e'lon qiladi
        # va model chaqirganda o'zi bajaradi.
        self._tools = [web_search, get_current_time, set_reminder, get_weather]

    def run(self, user_id: int, chat_id: int, user_text: str) -> str:
        """Foydalanuvchi xabariga agent javobini qaytaradi (bloklovchi).

        Chaqiruvchi tomon asyncio.to_thread ichida ishga tushirishi kerak.
        """
        with self._lock:
            self._current_chat_id = chat_id
            return self._run_locked(user_id, user_text)

    def transcribe(self, audio: bytes, mime_type: str = "audio/ogg") -> str:
        """Ovozli xabarni matnga aylantiradi (Gemini STT).

        Chaqiruvchi tomon asyncio.to_thread ichida ishga tushirishi kerak.
        """
        from google.genai import types

        prompt = (
            "Bu ovozli xabar transkriptini chiqar. "
            "Faqat o'zbek tilidagi matnni yoz — boshqa izoh, tarjima yoki "
            "qo'shimcha qo'shma. Agar ovozda hech narsa aytilmasa bo'sh javob ber."
        )
        resp = self.client.models.generate_content(
            model=self.model,
            contents=[
                types.Part.from_bytes(data=audio, mime_type=mime_type),
                prompt,
            ],
        )
        text = (resp.text or "").strip()
        logger.info("TRANKRIPT: %d belgi", len(text))
        return text

    def _run_locked(self, user_id: int, user_text: str) -> str:
        chat = self._chats.get(user_id)
        if chat is None or len(chat.get_history()) > self._max_history:
            chat = self._new_chat()
            self._chats[user_id] = chat

        response = None
        last_err: Exception | None = None
        for attempt in range(5):  # 503/5xx — Google tomonidagi vaqtinchalik yuklanish
            try:
                response = chat.send_message(user_text)
                last_err = None
                break
            except Exception as e:
                last_err = e
                err = str(e)
                transient = any(
                    code in err for code in ("503", "502", "504", "500", "UNAVAILABLE")
                )
                if transient and attempt < 4:
                    wait = (4, 8, 12, 15)[attempt]
                    logger.warning(
                        "Gemini vaqtinchalik xato (urinish %s, %ss kutish): %r",
                        attempt + 1,
                        wait,
                        e,
                    )
                    time.sleep(wait)
                    continue
                logger.exception("Gemini API xatosi")
                if "429" in err or "RESOURCE_EXHAUSTED" in err:
                    return (
                        "⏳ Hozircha AI so'rovlar limiti to'ldi (bepul reja: ~5 so'rov/daqiqa). "
                        "Birozdan keyin qayta yozing — 1 daqiqada ochiladi."
                    )
                return f"AI bilan bog'lanishda xatolik: {e}"
        if response is None:
            return (
                "⏳ AI xizmati hozircha band (503). Birozdan keyin qayta yozing — "
                "avtomatik ravishda qayta urinish qilindi, lekin javob kelmadi."
                + (f" ({last_err})" if last_err else "")
            )

        try:
            text = (response.text or "").strip()
        except Exception:
            text = ""
        return text or "Javob bo'sh qaytdi. Iltimos, boshqacha so'rang."

    def _new_chat(self):
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=self._tools,
            temperature=0.6,
        )
        return self.client.chats.create(model=self.model, config=config)

    def describe_photo(self, user_id: int, chat_id: int, data: bytes) -> str:
        """Rasmni tavsiflaydi (Gemini vision). Bloklovchi — to_thread'da chaqirilsin."""
        with self._lock:
            self._current_chat_id = chat_id
            chat = self._chats.get(user_id)
            if chat is None or len(chat.get_history()) > self._max_history:
                chat = self._new_chat()
                self._chats[user_id] = chat

            image_part = types.Part.from_bytes(data=data, mime_type="image/jpeg")
            prompt_part = types.Part.from_text(
                text=(
                    "Rasmga qarab quyidagilardan birini qil:\n"
                    "1) Agar rasm o'quv masalasi, misol, savol, kitob sahifasi "
                    "yoki topshiriq bo'lsa — uni o'qib YECHING: avval shartni "
                    "qisqa keltir, keyin qadam-baqadam yech (har bir bosqichni "
                    "tushuntirib), javobni aniq belgilab yoz.\n"
                    "2) Agar boshqa rasm bo'lsa (odam, manzara, buyum va h.k.) "
                    "— tavsiflab ber: kim/qayerda/nima kiygan/atrofida nima bor.\n"
                    "Ism yoki aniq ma'lumot ko'rinmasa — o'ylab topma, "
                    "ko'ringaningni yoz."
                )
            )
            try:
                response = chat.send_message([image_part, prompt_part])
            except Exception as e:
                err = str(e)
                logger.exception("Gemini API xatosi (rasm)")
                if "429" in err or "RESOURCE_EXHAUSTED" in err:
                    return (
                        "⏳ Hozircha AI so'rovlar limiti to'ldi. "
                        "Birozdan keyin qayta yuboring."
                    )
                return f"Rasmni ko'rishda xatolik: {e}"

        try:
            text = (response.text or "").strip()
        except Exception:
            text = ""
        return text or "Rasmni tavsiflab bo'lmadi."

    def reset(self, user_id: int) -> None:
        """Foydalanuvchi suhbat tarixini tozalaydi."""
        self._chats.pop(user_id, None)
