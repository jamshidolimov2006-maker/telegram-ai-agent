# Telegram AI Agent Bot
AI agent yordamida Telegram bot: savollarga javob beradi, webdan qidiradi, sana/vaqt aytadi va eslatma qo'yadi.

## Nima qiladi
- **Suhbat** — istalgan savolga AI javob beradi (o'zbek, rus, ingliz tilida)
- **Web-qidiruv** — joriy ma'lumot: yangilik, narx, ob-havo (DuckDuckGo, qo'shimcha kalitsiz)
- **Sana/vaqt** — "hozir nechi bo'ldi?" savoliga aniq javob (Asia/Tashkent)
- **Eslatmalar** — "20 daqiqadan keyin meni eslat" → bot vaqti kelgida yuboradi
- **Xotira** — suhbat tarixi saqlanadi, `/reset` bilan tozalanadi

## Loyiha tuzilishi
```
telegram-ai-agent/
├── bot.py           # Telegram bot (xabarlarni qabul qiladi)
├── agent.py         # AI agent yadrosi (Gemini + vositalar)
├── tools.py         # Vositalar: web-qidiruv, vaqt, eslatmalar
├── requirements.txt # Kutubxonalar
├── .env.example     # Kalitlar namunasi (nusxalab .env qiling)
├── render.yaml      # Render platformasi uchun sozlamalar
├── Dockerfile       # Docker bilan ishga tushirish uchun
└── Procfile         # Railway/Heroku uchun
```

## 1-qadam: Telegram bot tokeni olish
1. Telegram'da **@BotFather** botini toping va oching
2. Yozing: `/newbot`
3. Botga **ism** bering (masalan: `Mening AI Agentim`)
4. **username** bering — oxirida `bot` bo'lishi shart (masalan: `mening_ai_agentim_bot`)
5. BotFather sizga **token** beradi — ko'rinishi: `123456789:AAH...`
6. E'tibor bering: tokenni hech kim bilan ulasmang — u orqali boshqaruv sizniki

## 2-qadam: Gemini API kaliti olish (bepul)
1. **https://aistudio.google.com/apikey** sahifasini oching (Google hisobingiz bilan kiring)
2. **"Create API key"** tugmasini bosing
3. Berilgan kalitni nusxalang — ko'rinishi: `AIza...`
4. Bu bepul — karta talab qilinadi

> Boshqa model xohlasangiz (OpenAI, Anthropic va boshqalar) — `agent.py` faylini o'zgartirish kerak bo'ladi. Hozircha Gemini eng oson va bepul yo'l.

## 3-qadam: Lokal ishga tushirish (kompyuterda sinash)
```bash
# 1. Python 3.10+ o'rnatilgan bo'lishi kerak (python.org dan)
# 2. Loyihani papkaga nusxalang va kiring
cd telegram-ai-agent

# 3. Virtual muhit yarating va kutubxonalarni o'rnating
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 4. .env fayl yarating
cp .env.example .env             # Windows: copy .env.example .env
# .env faylni tahrirlang: token va API kalitni qo'ying

# 5. Ishga tushiring
python bot.py
```

Endi Telegram'da botingizga yozing — javob qaytishi kerak.

## 4-qadam: Doimiy ishga tushirish (Render — bepul)
Botingiz internetda 24/7 ishlashi uchun uni cloud'ga yuklang. Eng oson yo'l — **Render** (bepul reja).

### 4.1. GitHub'ga yuklash
```bash
# Loyiha papkasida:
git init
git add .
git commit -m "Telegram AI agent bot"
# GitHub'da yangi REPO yarating (xossiz), so'ng:
git remote add origin https://github.com/<sizning_username>/telegram-ai-agent.git
git push -u origin main
```

### 4.2. Render'da sozlash
1. **https://render.com** ga kiring (GitHub bilan ro'yxatdan o'ting)
2. **New + → Web Service** tanlang
3. GitHub repozitoriyangizni ulang
4. Render `render.yaml` ni avtomatik aniqlaydi — quyidagilar to'liq to'ldirilgan bo'ladi:
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `python bot.py`
5. **Environment** bo'limida qiymatlarni qo'ying:
   | Key | Value |
   |-----|-------|
   | `TELEGRAM_BOT_TOKEN` | 1-qadamdagi token |
   | `GEMINI_API_KEY` | 2-qadamdagi API kalit |
6. **Create Web Service** tugmasini bosing
7. 2-3 daqiqada `https://...onrender.com` manzili paydo bo'ladi — u ochilganda bot ishlaydi

### 4.3. Bot doim onlayn bo'lishi uchun (muhim!)
Render'ning bepul rejasida xizmat **15 daqiqa** faoliyatsiz qolsa uxlab qoladi va bot ishlamay qoladi. Yechim — **UptimeRobot** bilan har 5 daqiqada "ping" yuborish:
1. **https://uptimerobot.com** ga kiring (bepul)
2. **Add New Monitor** → Type: **HTTP(s)**
3. URL: `https://sizning-app.onrender.com`
4. Interval: **5 minutes** → saqlang

Endi bot 24/7 ishlaydi.

## Alternativa: Railway
1. **https://railway.com** ga kiring (GitHub bilan)
2. **New Project → Deploy from GitHub repo** → loyihangizni tanlang
3. Railway avtomatik `Procfile` ni aniqlaydi
4. **Variables** bo'limida `TELEGRAM_BOT_TOKEN` va `GEMINI_API_KEY` qo'shing
5. Redeploy bering — bot ishlaydi

> Railway'ning o'z rejalari pullik (boshlang'ich $5 oyiga). Render bepul reja bilan boshlash uchun yaxshiroq.

## Muhim eslatmalar
- **.env faylni** hech qachon GitHub'ga yuklamang — u `.gitignore` da ro'yxatda
- Eslatmalar **xotirada** saqlanadi: server qayta ishga tushsa, kutilayotgan eslatmalar yo'qoladi. Keyinchalik SQLite kabi bazaga o'tkazish mumkin
- Bepul Gemini API'da kunlik limit bor — oddiy foydalanish uchun yetarli
- Bot xabarlaringizni o'qiydi; maxfiy ma'lumot yozmang

## Tez test (kodni tekshirish)
```bash
python -m py_compile bot.py agent.py tools.py
python -c "from tools import get_current_time; print(get_current_time())"
```
