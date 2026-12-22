# 15 — Mijoz Telegram boti va mini-ilovasi

Mijoz o'z buyurtmalarini Telegram'da kuzatadi: chatda (bot) va bot ichida ochiladigan mini-ilovada (`/tg`).
Holat o'zgarganda bot o'zi xabar beradi. Kod: `backend/app/modules/telegram/`, `frontend/src/routes/tg.tsx`,
`frontend/src/lib/telegram.ts`. Holat (2026-12-22): lokal sinalgan, prodga chiqarilmagan.

## 1. Oqim

1. Mijoz botda `/start` bosadi → bot telefon raqamini so'raydi («Telefon raqamni yuborish» tugmasi).
2. Mijoz O'Z kontaktini yuboradi → raqam `client.phone` / `client.phone_alt` bilan solishtiriladi
   (`+998XXXXXXXXX` shakliga keltirib) → mos kelsa Telegram hisobi kartaga bog'lanadi (`tg_mijoz`).
3. Shundan keyin: `/buyurtmalar` — ro'yxat (har buyurtma tugma), tugma — kartochka (holat, bosqichlar, to'lov).
   Bitta xabar tahrirlanadi, chat to'lib ketmaydi. «Ilovada ochish» / menyu tugmasi mini-ilovani ochadi.
4. `/chiqish` — hisobni botdan uzadi (juftlik yumshoq o'chiriladi).

Raqam kartada yo'q bo'lsa bot «topilmadi» deydi: mijozni menejer yaratadi, bot mijoz yaratmaydi.

## 2. Mijoz nimani ko'radi

| Ma'lumot | Manba |
| --- | --- |
| Raqam, nom, holat, muddat, sanalar | `order` |
| Narx, to'langan, qoldiq | `amount`, `advance_payment` + `kassa.tolangan()` — ofisdagi `paidTotal` bilan bir formula |
| Bosqichlar bo'yicha foiz | `part_route.total_done / total_required`, post tartibida; filtr tablo bilan bir xil (`is_enabled`, tirik) |
| Mahsulotlar | `product` |
| Xizmatlar (qadoqlash, yetkazish, o'rnatish) | `order.survey` |
| 3D model | `order.share_token` → mavjud ochiq sahifa `/3d/{token}` (docs/13) |

**Ko'rsatilmaydi:** ichki izoh, bekor qilish sababi, tannarx, hodimlar, brak. Sxemalar — `telegram/schemas.py`.

Holat va bosqich nomlari mijoz tilida (`orders.py: STATUS_LABELS`, `STAGE_LABELS`): «TEXNOLOGDA» o'rniga
«Loyihalanmoqda», «TMO» o'rniga «Omborga qabul». Ichki yorliqlar (`enums.ORDER_STATUS_LABELS`) o'zgarmagan.
Frontend matnni backenddan oladi (`status_label`, bosqich `name`) — bu yerda qo'lda oynalanadigan ro'yxat yo'q.

## 3. Himoya

- **Bog'lanish faqat Telegram tasdiqlagan o'z raqami bilan.** Kontaktdagi `user_id` yuboruvchining id siga teng
  bo'lishi shart (`bot.py: _contact`): boshqa odamning kontakti yoki qo'lda yozilgan raqam rad etiladi.
- **Webhook:** `setWebhook(secret_token)` — Telegram har so'rovda `X-Telegram-Bot-Api-Secret-Token` da qaytaradi;
  mos kelmasa 403. Sir tokendan va `SECRET_KEY` dan hosil qilinadi (`auth.webhook_secret`), alohida saqlanmaydi.
- **Mini-ilova:** `Authorization: tma <initData>`. `initData` ni Telegram bot tokeni bilan imzolaydi; backend imzoni
  va yoshini (24 soat) tekshiradi (`auth.verify_init_data`). MES sessiyasi (cookie) ishlatilmaydi.
- **Buyurtma faqat bog'langan kartalar bo'yicha qidiriladi** (`orders.py`): begona buyurtma id si 404 qaytaradi.
- Faqat shaxsiy chat: guruhda bot javob bermaydi (buyurtma va qarz hammaga ko'rinib qolardi).
- Noto'g'ri sir / imzo urinishlari IP bo'yicha cheklanadi (`public.py` bilan bir naqsh: 60 / 5 daqiqa).
- Bot tokeni logga tushmaydi: u manzilning o'zida, xato matniga manzil qo'shilmaydi (`api.py`).
- Bog'lash va uzish audit logga yoziladi (`module="telegram"`, `tg_linked` / `tg_unlinked`).

## 4. Xabarnoma

`notify.py` mavjud WS hodisalarini tinglaydi (`core/ws.py: WsManager.hooks`, `core/setup.py` da ulanadi):

| Hodisa | Mijozga |
| --- | --- |
| `order.started` | ishlab chiqarishga topshirildi |
| `order.completed` | tayyor |
| `order.delivered` | topshirildi |
| `order.cancelled` | bekor qilindi |

Hodisa Redis orqali har gunicorn ishchisiga keladi; xabarni Redis'da `tg:xabar:{order}:{hodisa}` kalitini birinchi
qo'ygan ishchi yuboradi (5 daqiqa — «tayyor → skan bekor → yana tayyor» tebranishi ham ikki marta bormaydi).

**Chegarasi:** pub/sub kafolatsiz — hodisa chiqqan lahzada API ishlamay turgan bo'lsa xabar yuborilmaydi (holat
bot va ilovada baribir to'g'ri). Kafolat kerak bo'lsa — `integratsiya` outbox naqshi (hali qilinmagan).

## 5. API

`/api/v1/tg/*` — `_protected` dan tashqarida, `require_module("telegram")` bilan (`api/router.py`).

| Yo'l | Kim | Nima |
| --- | --- | --- |
| `POST /tg/webhook` | Telegram (sir sarlavha) | yangilanish; ishlov xatosida ham 200 (aks holda Telegram navbatni to'sadi); `update_id` bo'yicha takror bostiriladi. OpenAPI'da yo'q |
| `GET /tg/app/me` | mini-ilova | bog'langanmi, ism, bot nomi |
| `GET /tg/app/orders` | mini-ilova | buyurtmalar: jonlilari tepada |
| `GET /tg/app/orders/{id}` | mini-ilova | kartochka |

Token sozlanmagan bo'lsa hammasi 503.

## 6. Jadval

`tg_mijoz` (migratsiya `3b0f2f899683`): `tg_user_id`, `client_id`, `chat_id`, `phone`, `username`, `full_name`.
Tirik juftlik `(tg_user_id, client_id)` unikal. Bitta hisob bir nechta kartaga, bitta karta bir nechta hisobga
bog'lanishi mumkin.

## 7. Frontend

- `/tg` — `_layout` dan tashqarida. Ochiq buyurtma manzilda (`?o=12`): Telegram «orqaga» tugmasi brauzer tarixi bilan.
- `lib/telegram.ts` `main.tsx` dan router yaratilishidan OLDIN yuklanadi va `initData` ni manzil hash'idan
  (`#tgWebAppData=…`) o'qib `sessionStorage` ga saqlaydi: marshrut fayli dangasa yuklanadi, u ishga tushguncha
  router manzilni qayta yozishi mumkin.
- O'z API klienti (`tgClient`): umumiy klientdagi cookie va 401 da sessiyani yangilash xodimlar uchun.
  `lib/queryClient.ts` `/tg/app/` dagi 401 da `/login` ga otmaydi.
- Telegram skripti (`telegram-web-app.js`) faqat shu sahifada yuklanadi — `index.html` da emas (terminal har
  ochilishda tashqi saytga murojaat qilmasin).
- Bog'lanmagan mijozga ilova ichida «Raqamni yuborish» (`requestContact`, Telegram 6.9+): kontakt botga boradi,
  ilova bog'lanishni 15 soniya kutadi.

## 8. Sozlash

| O'zgaruvchi | Nima |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | BotFather tokeni; bo'sh — modul o'chiq |
| `TELEGRAM_PUBLIC_URL` | backendning internetdagi manzili (`https://…`) — webhook |
| `TELEGRAM_MINIAPP_URL` | frontend manzili (`https://…`); bo'sh — tugma chiqmaydi, bot faqat chatda |
| `CORS_ORIGINS` | frontend API'ga BOSHQA domendan murojaat qilsa uning manzili — aynan, oxirida `/` siz (satr to'liq solishtiriladi) |

```bash
cd backend
uv run python -m app.commands.telegram sozla    # webhook, buyruqlar, menyu tugmasi
uv run python -m app.commands.telegram holat    # Telegram tomonidagi holat va oxirgi xato
```

`sozla` takror yurgizilishi xavfsiz. Prodda Caddy `/api*` ni backendga uzatadi — webhook uchun proksi o'zgarmaydi.

## 9. Lokal sinov

Telegram webhook va mini-ilova uchun `https` shart:

```bash
cloudflared tunnel --url http://127.0.0.1:8000      # backend → https://<nom>.trycloudflare.com
```

`TELEGRAM_PUBLIC_URL` ga shu manzil. Frontend — masalan Vercel (ildiz papka `frontend`). `frontend/vercel.json`
ikki ish qiladi: `/api/*` ni tunnelga uzatadi (`rewrites` — prodda Caddy qiladigan ish) va build'ni
`VITE_API_URL` bo'sh holda yuritadi (prod bilan bir xil: sahifa va API bitta domenda). Bitta domen shart:
kirish cookie'si `SameSite=Strict`, API boshqa domenda bo'lsa brauzer uni saqlamaydi va xodim kira olmaydi
(mini-ilovaga ta'siri yo'q — u cookie ishlatmaydi). `TELEGRAM_MINIAPP_URL` ga Vercel manzili, keyin `sozla`.

⚠️ Tez tunnel manzili har ochilganda O'ZGARADI: `TELEGRAM_PUBLIC_URL` → `sozla`; `frontend/vercel.json` dagi
`destination` → commit + push (Vercel o'zi qayta deploy qiladi). Barqaror manzil — Cloudflare'da nomli tunnel.
`vercel.json` dagi tunnel manzili faqat sinov uchun: asosiy repoga shu holda qo'shilmaydi. Vercel
sozlamasidagi `VITE_API_URL` ishlatilmaydi — build buyrug'i uni bo'sh qilib qo'yadi.

Demo ma'lumot (bitta mijoz, har holatda bittadan buyurtma; raqam — botga yuboriladigan Telegram raqami):

```bash
cd backend && uv run python ../scripts/tg_demo_seed.py --phone +998XXXXXXXXX --name "Ism Familiya"
```

Orakl: `scripts/oracles/telegram_oracle.py` — 43/43 (raqamni me'yorlash, `initData` imzosi, kontakt tekshiruvi,
begona buyurtma, foiz va qoldiq, chat ko'rinishlari, xabarnoma takrori, uzish). Jadvallarni tozalamaydi.

## 10. Qilinmagan

- Kafolatli xabarnoma (outbox), to'lov tushganda va muddat yaqinlashganda xabar.
- Ofis tomonida «mijoz botga ulanganmi» ko'rsatkichi va menejer beradigan bir martalik havola.
- `multi` (obuna) rejimi: webhook qaysi obunachiga tegishli ekani aniqlanmaydi — bitta bot, bitta korxona.
- Ruscha interfeys.
