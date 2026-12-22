"""Telegram yo'llari: webhook (Telegram → MES) va mini-ilova API'si (mijoz → MES).

Ikkalasi ham MES sessiyasisiz (`api/router.py` da `_protected` dan tashqarida) — kimligi boshqacha tasdiqlanadi:

* webhook — `setWebhook` da berilgan sir sarlavhada qaytadi (`auth.webhook_secret`);
* mini-ilova — `Authorization: tma <initData>`: Telegram bot tokeni bilan imzolagan ochilish ma'lumoti. Undan
  Telegram foydalanuvchisi olinadi, buyurtmalar esa FAQAT unga bog'langan mijoz kartalari bo'yicha qidiriladi.

Javoblarda ichki izoh, tannarx, hodim va brak YO'Q (`schemas.py`).
"""

import hmac
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request

from app.api.deps import SessionDep
from app.core.exceptions import ForbiddenException, NotFoundException, UnauthorizedException
from app.core.tenancy import tkey
from app.core.utils.rate_limit import RateLimit, rate_limiter
from app.models import Client
from app.modules.telegram import api, auth, bot, orders
from app.modules.telegram.schemas import TgMe, TgOrderCard, TgOrderDetail

logger = logging.getLogger(__name__)

#: Faqat MUVAFFAQIYATSIZ urinish hisoblanadi (noto'g'ri sir / imzo) — `public.py` bilan bir naqsh
_RATE_LIMIT = RateLimit(limit=60, period=300)


def _enabled() -> None:
    if not api.enabled():
        raise HTTPException(status_code=503, detail="Telegram boti sozlanmagan.")


router = APIRouter(prefix="/tg", tags=["telegram"], dependencies=[Depends(_enabled), Depends(_RATE_LIMIT)])


@router.post("/webhook", include_in_schema=False)
async def webhook(
    db: SessionDep,
    request: Request,
    update: Annotated[dict[str, Any], Body()],
    x_telegram_bot_api_secret_token: Annotated[str | None, Header()] = None,
) -> dict[str, bool]:
    """Telegram yangilanishi. Ishlovdagi xato ham 200 qaytaradi: aks holda Telegram o'sha yangilanishni
    qayta-qayta yuboradi va navbatni to'sib qo'yadi — bitta buzuq xabar botni to'xtatmasin."""
    if not hmac.compare_digest(x_telegram_bot_api_secret_token or "", auth.webhook_secret()):
        await _RATE_LIMIT.hit(request)
        raise ForbiddenException("Ruxsat berilmagan.")
    update_id = update.get("update_id")
    # Telegram javobni kutib ololmasa yangilanishni takror yuboradi — ikki marta ishlov berilmasin
    if isinstance(update_id, int) and rate_limiter.client is not None:
        try:
            if not await rate_limiter.client.set(tkey(f"tg:upd:{update_id}"), "1", nx=True, ex=86400):
                return {"ok": True}
        except Exception:
            logger.exception("Telegram yangilanish kaliti yozilmadi")
    try:
        await bot.handle_update(db, update)
    except Exception:
        logger.exception("Telegram yangilanishi ishlovida xato (update_id=%s)", update_id)
        await db.rollback()
    return {"ok": True}


async def _tg_user(request: Request, authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    scheme, _, raw = (authorization or "").partition(" ")
    if scheme.lower() != "tma" or not raw.strip():
        raise UnauthorizedException("Ilovani Telegram ichidan oching.")
    user = auth.verify_init_data(raw.strip())
    if user is None:
        await _RATE_LIMIT.hit(request)
        raise UnauthorizedException("Sessiya eskirgan — ilovani yopib qayta oching.")
    return user


TgUser = Annotated[dict[str, Any], Depends(_tg_user)]


async def _client_ids(db: SessionDep, user: TgUser) -> list[int]:
    ids = await orders.client_ids(db, user["id"])
    if not ids:
        raise ForbiddenException("Avval botda telefon raqamingizni tasdiqlang.")
    return ids


ClientIds = Annotated[list[int], Depends(_client_ids)]


@router.get("/app/me", response_model=TgMe, operation_id="tg_me")
async def tg_me(db: SessionDep, user: TgUser) -> TgMe:
    """Ochgan odam kartaga bog'langanmi. Bog'lanmagan — xato emas: ilova raqamni tasdiqlashni taklif qiladi."""
    ids = await orders.client_ids(db, user["id"])
    client = await db.get(Client, ids[0]) if ids else None
    return TgMe(
        linked=bool(ids),
        full_name=client.full_name if client is not None else str(user.get("first_name") or ""),
        bot_username=await api.bot_username(),
    )


@router.get("/app/orders", response_model=list[TgOrderCard], operation_id="tg_orders")
async def tg_orders(db: SessionDep, ids: ClientIds) -> list[TgOrderCard]:
    return await orders.cards(db, ids)


@router.get("/app/orders/{order_id}", response_model=TgOrderDetail, operation_id="tg_order")
async def tg_order(db: SessionDep, ids: ClientIds, order_id: int) -> TgOrderDetail:
    detail = await orders.detail(db, ids, order_id)
    if detail is None:
        raise NotFoundException("Buyurtma topilmadi.")
    return detail
