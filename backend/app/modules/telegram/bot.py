"""Bot suhbati: Telegram yangilanishi (`Update`) → javob.

Oqim: `/start` → telefon so'raladi → mijoz O'Z kontaktini yuboradi → raqam kartaga mos kelsa bog'lanadi →
buyurtmalar ro'yxati va kartochkasi tugmalar bilan (bitta xabar tahrirlanadi, chat to'lib ketmaydi).

Matn quruvchilar (`list_view`, `detail_view`) sof funksiya — xabarnoma (`notify.py`) ham shularni ishlatadi.
"""

import logging
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from html import escape
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import TASHKENT_TZ
from app.crud import log_action
from app.models import Client
from app.models.enums import OrderStatus
from app.modules.telegram import api, orders
from app.modules.telegram.models import TgMijoz
from app.modules.telegram.schemas import TgOrderCard, TgOrderDetail

logger = logging.getLogger(__name__)

#: Chatdagi ro'yxat chegarasi: xabar 4096 belgidan oshmasin, qolgani mini-ilovada
LIST_LIMIT = 15

STATUS_EMOJI: dict[OrderStatus, str] = {
    OrderStatus.DRAFT: "📝",
    OrderStatus.TECHNICAL_REVIEW: "📐",
    OrderStatus.PRODUCTION: "🛠",
    OrderStatus.COMPLETED: "✅",
    OrderStatus.DELIVERED: "📦",
    OrderStatus.CANCELLED: "❌",
}

#: Tugagan buyurtmada muddat va qoldiq eslatmasi ortiqcha
_YOPIQ = (OrderStatus.DELIVERED, OrderStatus.CANCELLED)

#: `setMyCommands` ro'yxati (`service.sozla`) — bu yerda, chunki ishlovi ham shu faylda
COMMANDS: list[dict[str, str]] = [
    {"command": "buyurtmalar", "description": "Buyurtmalarim"},
    {"command": "yordam", "description": "Yordam"},
    {"command": "chiqish", "description": "Hisobni botdan uzish"},
]

_HELP = (
    "Bu bot orqali buyurtmalaringiz holatini kuzatasiz.\n\n"
    "/buyurtmalar — buyurtmalar ro'yxati\n"
    "/chiqish — hisobingizni botdan uzish\n\n"
    "Holat o'zgarganda bot o'zi xabar beradi."
)


# ── Formatlash ────────────────────────────────────────────────────────────────


def pul(value: Decimal | None) -> str:
    """`18 500 000 so'm`; tiyin faqat bo'lsa ko'rsatiladi. Ajratkich — uzilmaydigan bo'shliq."""
    if value is None:
        return "—"
    tiyin = int((value * 100).to_integral_value())
    belgi, tiyin = ("−" if tiyin < 0 else ""), abs(tiyin)
    butun = f"{tiyin // 100:,}".replace(",", "\u00a0")
    kasr = f",{tiyin % 100:02d}" if tiyin % 100 else ""
    return f"{belgi}{butun}{kasr}\u00a0so'm"


def sana(value: date | datetime | None) -> str:
    """`05.01.2027` — tsex vaqti bo'yicha (vaqt tamg'alari bazada UTC)."""
    if value is None:
        return "—"
    if isinstance(value, datetime):
        value = value.astimezone(TASHKENT_TZ).date()
    return value.strftime("%d.%m.%Y")


def _title(o: TgOrderCard) -> str:
    name = f" — {escape(o.name)}" if o.name else ""
    return f"{STATUS_EMOJI[o.status]} <b>{escape(o.number)}</b>{name}"


def _status_line(o: TgOrderCard) -> str:
    foiz = f" · {o.progress}%" if o.progress is not None and o.status == OrderStatus.PRODUCTION else ""
    return f"{o.status_label}{foiz}"


# ── Klaviaturalar ─────────────────────────────────────────────────────────────


def contact_kb() -> dict[str, Any]:
    return {
        "keyboard": [[{"text": "📱 Telefon raqamni yuborish", "request_contact": True}]],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def _app_row() -> list[list[dict[str, Any]]]:
    url = api.miniapp_url()
    return [[{"text": "📱 Ilovada ochish", "web_app": {"url": url}}]] if url else []


def menu_kb() -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "📋 Buyurtmalarim", "callback_data": "list"}], *_app_row()]}


# ── Ko'rinishlar ──────────────────────────────────────────────────────────────


def list_view(cards: list[TgOrderCard]) -> tuple[str, dict[str, Any]]:
    if not cards:
        return "Sizda hozircha buyurtma yo'q.", {"inline_keyboard": _app_row()}
    lines = ["📋 <b>Buyurtmalaringiz</b>"]
    rows: list[list[dict[str, Any]]] = []
    for o in cards[:LIST_LIMIT]:
        muddat = f"\n     Muddat: {sana(o.deadline)}" if o.deadline and o.status not in _YOPIQ else ""
        lines.append(f"\n{_title(o)}\n     {_status_line(o)}{muddat}")
        rows.append([{"text": f"{STATUS_EMOJI[o.status]} {o.number}", "callback_data": f"o:{o.id}"}])
    if len(cards) > LIST_LIMIT:
        lines.append(f"\nYana {len(cards) - LIST_LIMIT} ta buyurtma — ilovada.")
    return "\n".join(lines), {"inline_keyboard": [*rows, *_app_row()]}


def detail_view(d: TgOrderDetail) -> tuple[str, dict[str, Any]]:
    lines = [_title(d), f"Holat: <b>{_status_line(d)}</b>"]
    if d.deadline and d.status not in _YOPIQ:
        lines.append(f"Muddat: {sana(d.deadline)}")
    if d.status == OrderStatus.DELIVERED and d.delivered_at:
        lines.append(f"Topshirilgan: {sana(d.delivered_at)}")
    if d.status == OrderStatus.CANCELLED and d.cancelled_at:
        lines.append(f"Bekor qilingan: {sana(d.cancelled_at)}")

    if d.products:
        lines.append("\n<b>Mahsulotlar</b>")
        lines += [f"• {escape(p.name)}" + (f" × {p.count}" if p.count > 1 else "") for p in d.products[:20]]
        if len(d.products) > 20:
            lines.append(f"… yana {len(d.products) - 20} ta")

    if d.stages and d.status in (OrderStatus.PRODUCTION, OrderStatus.COMPLETED):
        lines.append("\n<b>Bosqichlar</b>")
        for s in d.stages:
            belgi = "✅" if s.done >= s.total else ("▶️" if s.done else "⏳")
            lines.append(f"{belgi} {s.name} — {s.percent}%")

    xizmat = [
        n
        for n, bor in (("qadoqlash", d.packaging), ("yetkazib berish", d.delivery), ("o'rnatish", d.installation))
        if bor
    ]
    if xizmat:
        lines.append(f"\nXizmatlar: {', '.join(xizmat)}")

    if d.amount is not None:
        lines.append("\n<b>To'lov</b>")
        lines.append(f"Narxi: {pul(d.amount)}")
        lines.append(f"To'langan: {pul(d.paid)}")
        if d.debt is not None and d.debt > 0 and d.status != OrderStatus.CANCELLED:
            lines.append(f"Qoldiq: <b>{pul(d.debt)}</b>")

    return "\n".join(lines), {"inline_keyboard": [*_app_row(), [{"text": "⬅️ Ro'yxatga", "callback_data": "list"}]]}


# ── Ishlov ────────────────────────────────────────────────────────────────────


def normalize_phone(raw: object) -> str | None:
    """Telegram kontakti raqami → `+998XXXXXXXXX` (`client.phone` shakli); boshqa mamlakat — `None`."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 9:
        digits = "998" + digits
    return f"+{digits}" if len(digits) == 12 and digits.startswith("998") else None


def _tg_name(user: dict[str, Any]) -> str:
    return " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip()[:150]


async def _ask_contact(chat_id: int, *, greet: bool) -> None:
    salom = "Assalomu alaykum! " if greet else ""
    await api.send(
        chat_id,
        f"{salom}Buyurtmalaringizni ko'rish uchun telefon raqamingizni tasdiqlang — pastdagi tugmani bosing.",
        contact_kb(),
    )


async def _contact(db: AsyncSession, chat_id: int, user: dict[str, Any], contact: dict[str, Any]) -> None:
    # Telegram `user_id` ni raqam EGASINING hisobi bilan to'ldiradi. Boshqa odamning kontaktini yuborgan
    # (yoki qo'lda yozilgan raqam) bu tekshiruvdan o'tmaydi — begona mijozning buyurtmalari ochilmaydi.
    if contact.get("user_id") != user["id"]:
        await api.send(chat_id, "Faqat o'z raqamingizni yuboring — pastdagi tugma orqali.", contact_kb())
        return
    phone = normalize_phone(contact.get("phone_number"))
    if phone is None:
        await api.send(chat_id, "Bot faqat O'zbekiston raqamlari (+998) bilan ishlaydi.")
        return
    clients = list(
        (
            await db.execute(
                select(Client)
                .where(or_(Client.phone == phone, Client.phone_alt == phone), Client.is_deleted == False)  # noqa: E712
                .order_by(Client.id)
            )
        )
        .scalars()
        .all()
    )
    if not clients:
        await api.send(
            chat_id,
            f"{phone} raqami bo'yicha buyurtma topilmadi.\n\n"
            "Buyurtma boshqa raqamga rasmiylashtirilgan bo'lishi mumkin — menejeringizga murojaat qiling.",
            {"remove_keyboard": True},
        )
        return
    bor = {
        row.client_id: row
        for row in (
            await db.execute(
                select(TgMijoz).where(TgMijoz.tg_user_id == user["id"], TgMijoz.is_deleted == False)  # noqa: E712
            )
        ).scalars()
    }
    for c in clients:
        row = bor.get(c.id)
        if row is not None:
            row.chat_id, row.phone = chat_id, phone
            continue
        db.add(
            TgMijoz(
                tg_user_id=user["id"],
                client_id=c.id,
                chat_id=chat_id,
                phone=phone,
                username=(str(user["username"])[:64] if user.get("username") else None),
                full_name=_tg_name(user),
            )
        )
        log_action(
            db,
            module="telegram",
            action="tg_linked",
            entity_type="client",
            entity_id=c.id,
            message=f"Telegram hisobi bog'landi: {_tg_name(user) or user['id']} ({phone})",
        )
    try:
        await db.commit()
    except IntegrityError:
        # Bir vaqtda kelgan ikkinchi so'rov juftlikni yozib bo'lgan — bog'lanish baribir bor
        await db.rollback()
    await api.send(
        chat_id,
        f"✅ Raqamingiz tasdiqlandi.\n\nAssalomu alaykum, <b>{escape(clients[0].full_name)}</b>!",
        {"remove_keyboard": True},
    )
    await api.send(chat_id, "Buyurtmalaringizni shu yerda kuzatib borasiz:", menu_kb())


async def _unlink(db: AsyncSession, chat_id: int, user_id: int) -> None:
    rows = list(
        (
            await db.execute(
                select(TgMijoz).where(TgMijoz.tg_user_id == user_id, TgMijoz.is_deleted == False)  # noqa: E712
            )
        ).scalars()
    )
    for row in rows:
        row.is_deleted, row.deleted_at = True, datetime.now(UTC)
        log_action(
            db,
            module="telegram",
            action="tg_unlinked",
            entity_type="client",
            entity_id=row.client_id,
            message=f"Telegram hisobi uzildi: {row.full_name or row.tg_user_id}",
        )
    await db.commit()
    matn = "Hisobingiz botdan uzildi. Qayta ulash uchun /start bosing." if rows else "Hisobingiz botga ulanmagan."
    await api.send(chat_id, matn, {"remove_keyboard": True})


async def _message(db: AsyncSession, msg: dict[str, Any]) -> None:
    chat, user = msg.get("chat") or {}, msg.get("from") or {}
    # Faqat shaxsiy chat: guruhda buyurtma va qarz hammaga ko'rinib qolardi
    if chat.get("type") != "private" or not isinstance(user.get("id"), int) or user.get("is_bot"):
        return
    chat_id: int = chat["id"]
    if isinstance(msg.get("contact"), dict):
        await _contact(db, chat_id, user, msg["contact"])
        return
    text = str(msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if cmd == "/chiqish":
        await _unlink(db, chat_id, user["id"])
        return
    ids = await orders.client_ids(db, user["id"])
    if not ids:
        await _ask_contact(chat_id, greet=cmd == "/start")
        return
    if cmd == "/buyurtmalar":
        matn, kb = list_view(await orders.cards(db, ids))
        await api.send(chat_id, matn, kb)
    elif cmd == "/yordam":
        await api.send(chat_id, _HELP, menu_kb())
    else:
        mijoz = await db.get(Client, ids[0])
        ism = f", <b>{escape(mijoz.full_name)}</b>" if mijoz is not None else ""
        await api.send(chat_id, f"Assalomu alaykum{ism}!\n\n{_HELP}", menu_kb())


async def _callback(db: AsyncSession, cq: dict[str, Any]) -> None:
    user, msg = cq.get("from") or {}, cq.get("message") or {}
    chat = msg.get("chat") or {}
    try:
        # Javobsiz qolsa tugma Telegramda «aylanib» turadi
        await api.call("answerCallbackQuery", {"callback_query_id": cq.get("id")})
    except api.TgXato:
        pass
    if chat.get("type") != "private" or not isinstance(user.get("id"), int):
        return
    chat_id: int = chat["id"]
    ids = await orders.client_ids(db, user["id"])
    if not ids:
        await _ask_contact(chat_id, greet=False)
        return
    data = str(cq.get("data") or "")
    if data.startswith("o:") and data[2:].isdigit():
        d = await orders.detail(db, ids, int(data[2:]))
        matn, kb = (
            detail_view(d)
            if d is not None
            else ("Buyurtma topilmadi.", {"inline_keyboard": [[{"text": "⬅️ Ro'yxatga", "callback_data": "list"}]]})
        )
    else:
        matn, kb = list_view(await orders.cards(db, ids))
    message_id = msg.get("message_id")
    # Eski xabarni tahrirlab bo'lmasa (48 soatdan o'tgan yoki o'chirilgan) — yangisi yuboriladi
    if not isinstance(message_id, int) or not await api.edit(chat_id, message_id, matn, kb):
        await api.send(chat_id, matn, kb)


async def handle_update(db: AsyncSession, update: dict[str, Any]) -> None:
    if isinstance(update.get("callback_query"), dict):
        await _callback(db, update["callback_query"])
    elif isinstance(update.get("message"), dict):
        await _message(db, update["message"])
