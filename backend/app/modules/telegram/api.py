"""Telegram Bot API mijozi.

HTTP — standart `urllib`, alohida oqimda (`integratsiya/kroy.py` bilan bir qoida: MES da HTTP kutubxona yo'q,
so'rovlar kam va qisqa).

Token manzilning O'ZIDA turadi (`/bot<token>/sendMessage`). Shuning uchun xato matniga manzil hech qachon
qo'shilmaydi va istisno zanjiri uziladi (`from None`) — aks holda token traceback bilan logga tushardi.
"""

import asyncio
import json
import logging
import urllib.error
import urllib.request
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

API_URL = "https://api.telegram.org"


class TgXato(Exception):
    """Telegram rad etdi yoki javob bermadi. `code` — HTTP kodi (0 — ulanish xatosi)."""

    def __init__(self, code: int, description: str) -> None:
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


def token() -> str:
    t = settings.TELEGRAM_BOT_TOKEN
    return t.get_secret_value().strip() if t is not None else ""


def enabled() -> bool:
    return bool(token())


def miniapp_url() -> str | None:
    """Mini-ilova sahifasi manzili (`.../tg`) yoki sozlanmagan bo'lsa `None`. Telegram faqat `https` ni qabul qiladi."""
    base = (settings.TELEGRAM_MINIAPP_URL or "").strip().rstrip("/")
    return f"{base}/tg" if base.startswith("https://") else None


def _call(method: str, payload: dict[str, Any] | None, timeout: int) -> Any:
    req = urllib.request.Request(  # noqa: S310 — manzil qat'iy
        f"{API_URL}/bot{token()}/{method}",
        data=json.dumps(payload or {}, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            body = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            description = str(json.load(e).get("description") or e.reason)
        except (ValueError, AttributeError):
            description = str(e.reason)
        raise TgXato(e.code, description) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise TgXato(0, f"Telegramga ulanib bo'lmadi ({type(e).__name__})") from None
    if not isinstance(body, dict) or not body.get("ok"):
        raise TgXato(0, "Telegram javobi noto'g'ri")
    return body.get("result")


async def call(method: str, payload: dict[str, Any] | None = None, timeout: int = 15) -> Any:
    return await asyncio.to_thread(_call, method, payload, timeout)


async def send(chat_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> bool:
    """Xabar yuboradi (HTML). Yiqilsa log yozib `False` qaytaradi — chaqiruvchi so'rovni yiqitmaydi:
    foydalanuvchi botni bloklagan bo'lishi mumkin (403), bu xato emas."""
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        await call("sendMessage", payload)
    except TgXato as e:
        logger.warning("Telegram xabari yuborilmadi (chat %s): %s", chat_id, e)
        return False
    return True


async def edit(chat_id: int, message_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> bool:
    """Mavjud xabarni almashtiradi (tugma bosilganda chat xabarlar bilan to'lib ketmasin)."""
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        await call("editMessageText", payload)
    except TgXato as e:
        # Matn o'zgarmagan (o'sha tugma ikki marta bosildi) — xato emas
        if "not modified" not in e.description:
            logger.warning("Telegram xabari tahrirlanmadi (chat %s): %s", chat_id, e)
            return False
    return True


_me: dict[str, Any] | None = None


async def bot_username() -> str:
    """Bot nomi (`@` siz) — mini-ilova «botga o'tish» havolasi uchun. Bir marta so'raladi."""
    global _me
    if _me is None:
        try:
            _me = await call("getMe")
        except TgXato as e:
            logger.warning("Telegram getMe yiqildi: %s", e)
            return ""
    return str((_me or {}).get("username") or "")
