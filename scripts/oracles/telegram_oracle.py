"""Mijoz Telegram boti (docs/15): bog'lanish, himoya, ko'rinishlar, xabarnoma.

HAQIQIY ishlovchilar haqiqiy Postgres ustida; Telegramga chiqish (`api._call`) yozib oluvchi bilan almashtirilgan.
Boshqa orakllardan farqi: jadvallarni TRUNCATE QILMAYDI — o'z mijozini yaratadi va oxirida o'chiradi.

    cd backend && uv run python ../scripts/oracles/telegram_oracle.py      # Postgres + Redis kerak
"""

import asyncio
import hashlib
import hmac
import json
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import delete, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tg_demo_seed  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.db import local_session  # noqa: E402
from app.core.utils.rate_limit import rate_limiter  # noqa: E402
from app.models import Client, Order  # noqa: E402
from app.models.enums import OrderStatus  # noqa: E402
from app.modules.telegram import api, auth, bot, notify, orders  # noqa: E402
from app.modules.telegram.models import TgMijoz  # noqa: E402

PHONE, OTHER_PHONE = "+998000009901", "+998000009902"
UID, CHAT = 770001, 770001
sent: list[tuple[str, dict[str, Any]]] = []
ok = jami = 0


def check(nom: str, shart: bool, izoh: object = "") -> None:
    global ok, jami
    jami += 1
    ok += bool(shart)
    print(f"  {'OK ' if shart else 'XATO'} {nom}" + (f" — {izoh}" if not shart and izoh != "" else ""))


def fake_call(method: str, payload: dict[str, Any] | None, timeout: int) -> Any:
    sent.append((method, payload or {}))
    return {"username": "sinov_bot"} if method == "getMe" else True


def msgs() -> list[dict[str, Any]]:
    """Oxirgi qadamda yuborilgan/tahrirlangan xabarlar; ro'yxat tozalanadi."""
    out = [p for m, p in sent if m in ("sendMessage", "editMessageText")]
    sent.clear()
    return out


def message(text: str = "", *, contact: dict[str, Any] | None = None, chat_type: str = "private") -> dict[str, Any]:
    m: dict[str, Any] = {
        "chat": {"id": CHAT, "type": chat_type},
        "from": {"id": UID, "first_name": "Sinov"},
        "text": text,
    }
    if contact is not None:
        m["contact"] = contact
    return {"message": m}


def callback(data: str) -> dict[str, Any]:
    return {
        "callback_query": {
            "id": "1",
            "from": {"id": UID},
            "data": data,
            "message": {"message_id": 5, "chat": {"id": CHAT, "type": "private"}},
        }
    }


def init_data(
    user: dict[str, Any], *, age: int = 0, token: str | None = None, extra: dict[str, str] | None = None
) -> str:
    """Telegram qoidasi bo'yicha imzolangan `initData` (mustaqil yozilgan — `auth.py` ni chaqirmaydi)."""
    fields = {"auth_date": str(int(time.time()) - age), "query_id": "AAH", "user": json.dumps(user), **(extra or {})}
    satr = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    sir = hmac.new(b"WebAppData", (token or api.token()).encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(sir, satr.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


async def tozala() -> None:
    async with local_session() as db:
        ids = list((await db.execute(select(Client.id).where(Client.phone.in_([PHONE, OTHER_PHONE])))).scalars())
        if not ids:
            return
        for cid in ids:
            await tg_demo_seed._reset(db, cid)
        await db.execute(delete(TgMijoz).where(TgMijoz.client_id.in_(ids)))
        # `audit_log` ga tegilmaydi: jurnal faqat qo'shiladi (EKO 2.4 trigger'i o'chirishni rad etadi)
        await db.execute(delete(Client).where(Client.id.in_(ids)))
        await db.commit()


async def links() -> int:
    async with local_session() as db:
        return len(
            list(
                (
                    await db.execute(select(TgMijoz).where(TgMijoz.tg_user_id == UID, TgMijoz.is_deleted.is_(False)))
                ).scalars()
            )
        )  # noqa: E712


async def run(update: dict[str, Any]) -> list[dict[str, Any]]:
    async with local_session() as db:
        await bot.handle_update(db, update)
    return msgs()


async def main() -> int:
    if not api.enabled():
        print("TELEGRAM_BOT_TOKEN sozlanmagan")
        return 1
    api._call = fake_call  # type: ignore[assignment]
    rate_limiter.initialize(settings.REDIS_URL)
    await tozala()
    await tg_demo_seed.main(PHONE, "Sinov Mijoz", False)
    await tg_demo_seed.main(OTHER_PHONE, "Begona Mijoz", False)

    print("Raqamni me'yorlash")
    check("998 bilan", bot.normalize_phone("998901234567") == "+998901234567")
    check("+ va bo'shliq bilan", bot.normalize_phone("+998 90 123-45-67") == "+998901234567")
    check("9 raqam", bot.normalize_phone("901234567") == "+998901234567")
    check("boshqa mamlakat rad", bot.normalize_phone("+79261234567") is None)

    print("initData imzosi")
    u = {"id": UID, "first_name": "Sinov"}
    check("to'g'ri imzo o'tadi", (auth.verify_init_data(init_data(u)) or {}).get("id") == UID)
    check(
        "signature maydoni bilan ham",
        (auth.verify_init_data(init_data(u, extra={"signature": "abc"})) or {}).get("id") == UID,
    )
    check("o'zgartirilgan foydalanuvchi rad", auth.verify_init_data(init_data(u).replace("770001", "770002")) is None)
    check("boshqa bot tokeni rad", auth.verify_init_data(init_data(u, token="1:boshqa")) is None)
    check("eskirgan rad", auth.verify_init_data(init_data(u, age=auth.INIT_DATA_MAX_AGE_S + 60)) is None)
    check("hash'siz rad", auth.verify_init_data("auth_date=1&user=%7B%7D") is None)
    check("bo'sh rad", auth.verify_init_data("") is None)

    print("Bog'lanmagan foydalanuvchi")
    out = await run(message("/start"))
    kb = (out[0].get("reply_markup") or {}).get("keyboard") or [[{}]]
    check("/start telefon so'raydi", len(out) == 1 and kb[0][0].get("request_contact") is True, out)
    out = await run(callback("list"))
    check("tugma ham telefon so'raydi", len(out) == 1 and "telefon" in out[0]["text"], out)
    out = await run(message("/start", chat_type="group"))
    check("guruhda javob yo'q", out == [], out)

    print("Kontakt tekshiruvi")
    out = await run(message(contact={"phone_number": PHONE, "user_id": 999}))
    check("begona kontakt rad", "o'z raqamingizni" in out[0]["text"] and await links() == 0, out)
    out = await run(message(contact={"phone_number": PHONE}))
    check("user_id'siz kontakt rad", "o'z raqamingizni" in out[0]["text"] and await links() == 0, out)
    out = await run(message(contact={"phone_number": "+79261234567", "user_id": UID}))
    check("chet el raqami rad", "+998" in out[0]["text"] and await links() == 0, out)
    out = await run(message(contact={"phone_number": "+998000009999", "user_id": UID}))
    check("notanish raqam: topilmadi", "topilmadi" in out[0]["text"] and await links() == 0, out)
    out = await run(message(contact={"phone_number": PHONE.lstrip("+"), "user_id": UID}))
    check("o'z raqami: bog'landi", await links() == 1 and "Sinov Mijoz" in out[0]["text"], out)
    check("menyu tugmasi keldi", out[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "list", out)
    await run(message(contact={"phone_number": PHONE, "user_id": UID}))
    check("takror kontakt — juftlik bitta", await links() == 1)

    print("Buyurtmalar")
    async with local_session() as db:
        ids = await orders.client_ids(db, UID)
        cards = await orders.cards(db, ids)
        begona = (
            (
                await db.execute(
                    select(Order.id).join(Client, Client.id == Order.client_id).where(Client.phone == OTHER_PHONE)
                )
            )
            .scalars()
            .first()
        )
    check("5 ta buyurtma", len(cards) == 5, len(cards))
    check(
        "jonlisi tepada, bekor qilingani oxirida",
        cards[0].status == OrderStatus.PRODUCTION and cards[-1].status == OrderStatus.CANCELLED,
    )
    prod = cards[0]
    check("ishlab chiqarishdagi foiz 0<p<100", prod.progress is not None and 0 < prod.progress < 100, prod.progress)
    check(
        "qoldiq = narx − to'langan", prod.debt == prod.amount - prod.paid and str(prod.debt) == "14500000.00", prod.debt
    )
    check("tayyor buyurtma 100%", next(c for c in cards if c.status == OrderStatus.COMPLETED).progress == 100)
    check(
        "loyihadagi buyurtmada foiz yo'q",
        next(c for c in cards if c.status == OrderStatus.TECHNICAL_REVIEW).progress is None,
    )
    async with local_session() as db:
        d = await orders.detail(db, ids, prod.id)
        check("begona buyurtma ochilmaydi", await orders.detail(db, ids, begona) is None)
    assert d is not None
    by = {s.code: s for s in d.stages}
    check(
        "bosqichlar post tartibida",
        [s.code for s in d.stages] == ["ARRA", "KROMKA", "PRISADKA", "UPAKOVKA", "TMO"],
        [s.code for s in d.stages],
    )
    check("kesish 100%, omborga qabul 0%", by["ARRA"].percent == 100 and by["TMO"].percent == 0)
    jami_done, jami_total = sum(s.done for s in d.stages), sum(s.total for s in d.stages)
    check("umumiy foiz = yig'indi", d.progress == jami_done * 100 // jami_total, (d.progress, jami_done, jami_total))
    check("mahsulotlar va xizmatlar", len(d.products) == 3 and d.packaging and d.delivery and d.installation)

    print("Chat ko'rinishlari")
    out = await run(message("/buyurtmalar"))
    kb = out[0]["reply_markup"]["inline_keyboard"]
    check("ro'yxat: 5 tugma", [b[0]["callback_data"] for b in kb] == [f"o:{c.id}" for c in cards], kb)
    out = await run(callback(f"o:{prod.id}"))
    matn = out[0]["text"]
    check("kartochka: tahrirlandi, yangi xabar emas", len(out) == 1 and out[0].get("message_id") == 5)
    check("kartochka: bosqich va qoldiq", "Kesish — 100%" in matn and "14\u00a0500\u00a0000\u00a0so'm" in matn, matn)
    out = await run(callback(f"o:{begona}"))
    check("begona buyurtma tugmasi: topilmadi", out[0]["text"] == "Buyurtma topilmadi.", out)
    check("pul formati", bot.pul(prod.amount) == "28\u00a0500\u00a0000\u00a0so'm", bot.pul(prod.amount))

    print("Xabarnoma")
    tayyor = next(c for c in cards if c.status == OrderStatus.COMPLETED)
    await rate_limiter.client.delete(f"tg:xabar:{tayyor.id}:order.delivered")  # type: ignore[union-attr]
    event = {"type": "order.delivered", "payload": {"order_id": tayyor.id}, "tenant": "default"}
    await notify.on_event(event)
    out = msgs()
    check(
        "holat o'zgardi: xabar keldi",
        len(out) == 1 and out[0]["chat_id"] == CHAT and tayyor.number in out[0]["text"],
        out,
    )
    await notify.on_event(event)
    check("takror hodisa: ikkinchi xabar yo'q", msgs() == [])
    await notify.on_event({"type": "scan.recorded", "payload": {"order_id": tayyor.id}})
    check("boshqa hodisa mijozga bormaydi", msgs() == [])
    await notify.on_event({"type": "order.delivered", "payload": {"order_id": begona}, "tenant": "default"})
    check("bog'lanmagan mijozga xabar yo'q", msgs() == [])

    print("Uzish")
    out = await run(message("/chiqish"))
    check("/chiqish: juftlik o'chdi", await links() == 0 and "uzildi" in out[0]["text"], out)
    out = await run(message("/buyurtmalar"))
    check("uzilgach yana telefon so'raladi", "telefon" in out[0]["text"], out)

    await tozala()
    await rate_limiter.client.aclose()  # type: ignore[union-attr]
    print(f"\n{ok}/{jami} to'g'ri")
    return 0 if ok == jami else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
