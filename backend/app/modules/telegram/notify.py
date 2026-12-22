"""Holat o'zgarganda mijozga xabar.

Manba — mavjud WS hodisalari (`order.started` va b.): ular commitdan KEYIN chiqadi va buyurtma kodiga tegish
shart emas. Hodisa Redis orqali HAR gunicorn ishchisiga keladi, shuning uchun xabarni faqat Redis'da kalitni
birinchi bo'lib qo'ygan ishchi yuboradi.

Chegarasi: pub/sub kafolatsiz — hodisa chiqqan lahzada API ishlamay turgan bo'lsa xabar yuborilmaydi
(mijoz holatni baribir bot va ilovada ko'radi). Kafolat kerak bo'lsa — `integratsiya` outbox naqshi.
"""

import logging
from html import escape
from typing import Any

from sqlalchemy import select

from app.core.db import local_session
from app.core.tenancy import DEFAULT_TENANT, tkey, use_tenant
from app.core.utils.rate_limit import rate_limiter
from app.models import Order
from app.modules.telegram import api
from app.modules.telegram.models import TgMijoz

logger = logging.getLogger(__name__)

#: Hodisa → matn (`{n}` — buyurtma raqami). Ro'yxatda yo'q hodisa mijozga bormaydi.
MESSAGES: dict[str, str] = {
    "order.started": "🛠 <b>{n}</b> buyurtmangiz ishlab chiqarishga topshirildi.",
    "order.completed": "✅ <b>{n}</b> buyurtmangiz tayyor!\n\nTopshirish bo'yicha menejer siz bilan bog'lanadi.",
    "order.delivered": "📦 <b>{n}</b> buyurtmangiz topshirildi.\n\nXaridingiz uchun rahmat!",
    "order.cancelled": "❌ <b>{n}</b> buyurtmangiz bekor qilindi.\n\nSavol bo'lsa menejeringizga murojaat qiling.",
}

#: Shu oraliqda o'sha buyurtmaning o'sha hodisasi qayta yuborilmaydi: ishchilararo takror (millisekundlar) va
#: «tayyor → skan bekor qilindi → yana tayyor» kabi tebranish mijozga ikki marta bormasin
DEDUPE_SECONDS = 300


async def _first(key: str) -> bool:
    """Shu kalit bo'yicha birinchimizmi. Redis yo'q bo'lsa — ha (xabar yo'qolgandan ko'ra takror yaxshi)."""
    if rate_limiter.client is None:
        return True
    try:
        return bool(await rate_limiter.client.set(key, "1", nx=True, ex=DEDUPE_SECONDS))
    except Exception:
        logger.exception("Telegram xabarnoma kaliti yozilmadi (%s)", key)
        return True


async def on_event(event: dict[str, Any]) -> None:
    """`ws_manager.hooks` tinglovchisi (`core/setup.py` da ulanadi)."""
    kind = str(event.get("type") or "")
    template = MESSAGES.get(kind)
    if template is None or not api.enabled():
        return
    order_id = (event.get("payload") or {}).get("order_id")
    if not isinstance(order_id, int):
        return
    with use_tenant(str(event.get("tenant") or DEFAULT_TENANT)):
        if not await _first(tkey(f"tg:xabar:{order_id}:{kind}")):
            return
        async with local_session() as db:
            row = (
                await db.execute(
                    select(Order.number, Order.client_id).where(
                        Order.id == order_id,
                        Order.is_deleted == False,  # noqa: E712
                    )
                )
            ).first()
            if row is None:
                return
            chats = set(
                (
                    await db.execute(
                        select(TgMijoz.chat_id).where(
                            TgMijoz.client_id == row.client_id,
                            TgMijoz.is_deleted == False,  # noqa: E712
                        )
                    )
                )
                .scalars()
                .all()
            )
    if not chats:
        return
    markup = {"inline_keyboard": [[{"text": "Batafsil", "callback_data": f"o:{order_id}"}]]}
    for chat_id in chats:
        await api.send(chat_id, template.format(n=escape(row.number)), markup)
