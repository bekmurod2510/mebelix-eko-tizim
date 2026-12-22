"""Mijoz ko'radigan buyurtma ma'lumoti — chat ham, mini-ilova ham shu yerdan oladi (raqamlar ajralib ketmasin).

Har so'rov `client_ids` bilan cheklangan: buyurtma id si tashqaridan kelsa ham, u shu mijozniki bo'lmasa topilmaydi.
"""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.models import ORDER_FAT_COLUMNS, Client, Order, PartRoute, Post, Product
from app.models.enums import OrderStatus, PostCode
from app.modules.kassa import service as kassa
from app.modules.telegram.models import TgMijoz
from app.modules.telegram.schemas import TgOrderCard, TgOrderDetail, TgProduct, TgStage

#: Mijozga ko'rsatiladigan holat. Ichki yorliqlar (`enums.ORDER_STATUS_LABELS`: «QORALAMA», «TEXNOLOGDA») tsex
#: tili — mijozga hech narsa demaydi.
STATUS_LABELS: dict[OrderStatus, str] = {
    OrderStatus.DRAFT: "Rasmiylashtirilmoqda",
    OrderStatus.TECHNICAL_REVIEW: "Loyihalanmoqda",
    OrderStatus.PRODUCTION: "Ishlab chiqarilmoqda",
    OrderStatus.COMPLETED: "Tayyor",
    OrderStatus.DELIVERED: "Topshirilgan",
    OrderStatus.CANCELLED: "Bekor qilingan",
}

#: Ro'yxat tartibi: jonli buyurtmalar tepada, tugaganlari pastda
_STATUS_RANK: dict[OrderStatus, int] = {
    OrderStatus.PRODUCTION: 0,
    OrderStatus.COMPLETED: 1,
    OrderStatus.TECHNICAL_REVIEW: 2,
    OrderStatus.DRAFT: 3,
    OrderStatus.DELIVERED: 4,
    OrderStatus.CANCELLED: 5,
}

#: Bosqich nomlari mijoz tilida (`Post.name` — «TMO», «Rover» — tsex atamasi)
STAGE_LABELS: dict[PostCode, str] = {
    PostCode.ARRA: "Kesish",
    PostCode.KROMKA: "Kromkalash",
    PostCode.OVAL: "Egri kromkalash",
    PostCode.PRISADKA: "Teshiklar ochish",
    PostCode.ROVER: "Frezalash",
    PostCode.STOLYARKA: "Stolyarlik ishlari",
    PostCode.BOYOQ: "Bo'yash",
    PostCode.UPAKOVKA: "Qadoqlash",
    PostCode.TMO: "Omborga qabul",
}


async def client_ids(db: AsyncSession, tg_user_id: int) -> list[int]:
    """Shu Telegram hisobiga bog'langan TIRIK mijoz kartalari."""
    rows = await db.execute(
        select(TgMijoz.client_id)
        .join(Client, Client.id == TgMijoz.client_id)
        .where(
            TgMijoz.tg_user_id == tg_user_id,
            TgMijoz.is_deleted == False,  # noqa: E712
            Client.is_deleted == False,  # noqa: E712
        )
        .order_by(TgMijoz.id)
    )
    return list(rows.scalars().all())


def _percent(done: int, total: int) -> int:
    """Butun foiz; tugamagan ish 100 bo'lib ko'rinmaydi (yaxlitlash emas, pastga kesish)."""
    return 0 if total <= 0 else min(100, done * 100 // total)


async def _progress(db: AsyncSession, order_ids: list[int]) -> dict[int, list[tuple[PostCode, int, int]]]:
    """Buyurtma → bosqichlar `(post kodi, bajarilgan, kerak)` post tartibida.

    Filtr tablo va skan dvijoki bilan AYNAN bir xil (`is_enabled`, `NOT is_deleted`): mijoz ko'rgan foiz
    devordagi taxtadagi bilan mos tushsin.
    """
    if not order_ids:
        return {}
    rows = await db.execute(
        select(
            PartRoute.order_id,
            Post.code,
            func.coalesce(func.sum(PartRoute.total_done), 0),
            func.coalesce(func.sum(PartRoute.total_required), 0),
        )
        .join(Post, Post.id == PartRoute.post_id)
        .where(
            PartRoute.order_id.in_(order_ids),
            PartRoute.is_enabled == True,  # noqa: E712
            PartRoute.is_deleted == False,  # noqa: E712
        )
        .group_by(PartRoute.order_id, Post.code, Post.order_index)
        .order_by(PartRoute.order_id, Post.order_index)
    )
    out: dict[int, list[tuple[PostCode, int, int]]] = {}
    for order_id, code, done, total in rows.all():
        out.setdefault(order_id, []).append((PostCode(code), int(done), int(total)))
    return out


def _card(order: Order, paid: Decimal, stages: list[tuple[PostCode, int, int]]) -> TgOrderCard:
    total = sum(s[2] for s in stages)
    progress: int | None = _percent(sum(s[1] for s in stages), total) if total else None
    # Holat hisoblagichlardan ustun: tayyor/topshirilgan buyurtma 100% (brak qayta ishlangan bo'lsa ham)
    if order.status in (OrderStatus.COMPLETED, OrderStatus.DELIVERED):
        progress = 100
    return TgOrderCard(
        id=order.id,
        number=order.number,
        name=order.project_name,
        status=order.status,
        status_label=STATUS_LABELS[order.status],
        deadline=order.deadline,
        amount=order.amount,
        paid=paid,
        debt=None if order.amount is None else order.amount - paid,
        progress=progress,
        created_at=order.created_at,
    )


async def _paid(db: AsyncSession, orders: list[Order]) -> dict[int, Decimal]:
    """To'langan = qo'lda yozilgan avans + kassa orderlari — ofisdagi `paidTotal` (lib/mes.ts) bilan bir formula."""
    kassadan = await kassa.tolangan(db, [o.id for o in orders])
    return {o.id: (o.advance_payment or Decimal(0)) + kassadan.get(o.id, Decimal(0)) for o in orders}


async def cards(db: AsyncSession, ids: list[int]) -> list[TgOrderCard]:
    """Mijoz(lar)ning hamma buyurtmasi: jonlilari tepada, ichida yangisi birinchi."""
    if not ids:
        return []
    orders = list(
        (
            await db.execute(
                select(Order)
                .options(*(defer(c) for c in ORDER_FAT_COLUMNS))
                .where(Order.client_id.in_(ids), Order.is_deleted == False)  # noqa: E712
            )
        )
        .scalars()
        .all()
    )
    orders.sort(key=lambda o: (_STATUS_RANK[o.status], -o.id))
    paid = await _paid(db, orders)
    progress = await _progress(db, [o.id for o in orders])
    return [_card(o, paid[o.id], progress.get(o.id, [])) for o in orders]


async def detail(db: AsyncSession, ids: list[int], order_id: int) -> TgOrderDetail | None:
    """Bitta buyurtma; shu mijozniki bo'lmasa yoki o'chirilgan bo'lsa — `None` (mavjudligini ham bildirmaymiz)."""
    if not ids:
        return None
    order = (
        await db.execute(
            select(Order)
            # `survey` kerak (xizmatlar), qolgan og'ir ustunlar — yo'q
            .options(defer(Order.cutmap), defer(Order.material_usage), defer(Order.machine_assignments))
            .where(Order.id == order_id, Order.client_id.in_(ids), Order.is_deleted == False)  # noqa: E712
        )
    ).scalar_one_or_none()
    if order is None:
        return None
    stages = (await _progress(db, [order.id])).get(order.id, [])
    products = (
        await db.execute(
            select(Product.name, Product.count)
            .where(Product.order_id == order.id, Product.is_deleted == False)  # noqa: E712
            .order_by(Product.id)
        )
    ).all()
    survey = order.survey or {}
    card = _card(order, (await _paid(db, [order]))[order.id], stages)
    return TgOrderDetail(
        **card.model_dump(),
        products=[TgProduct(name=name, count=count) for name, count in products],
        stages=[
            TgStage(code=code.value, name=STAGE_LABELS[code], done=done, total=total, percent=_percent(done, total))
            for code, done, total in stages
            if total > 0
        ],
        production_started_at=order.production_started_at,
        completed_at=order.completed_at,
        delivered_at=order.delivered_at,
        cancelled_at=order.cancelled_at,
        packaging=bool(survey.get("packaging")),
        delivery=bool(survey.get("delivery")),
        installation=bool(survey.get("installation")),
        share_token=order.share_token,
    )
