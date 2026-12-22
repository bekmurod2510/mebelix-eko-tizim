"""Mijoz Telegram boti uchun DEMO ma'lumot (docs/15): bitta mijoz va har holatda bittadan buyurtma.

    cd backend && uv run python ../scripts/tg_demo_seed.py --phone +998901234567 [--name "Ism Familiya"] [--reset]

`--phone` — botga yuboriladigan Telegram raqami: bot shu raqam bo'yicha mijozni topadi. Raqam skriptga
YOZILMAYDI, faqat argument bilan beriladi. Shu raqamli mijoz bor bo'lsa — o'shanga qo'shadi.

Faqat sinov bazasi uchun (`ENVIRONMENT=local` dan boshqasida rad etadi). Marshrut hisoblagichlari
(`part_route.total_done`) to'g'ridan-to'g'ri yoziladi, SKAN qatorlari yo'q — bot va mini-ilova uchun yetarli,
lekin tsex ekranlarida bu buyurtmalar bilan ishlab bo'lmaydi.
"""

import argparse
import asyncio
import re
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, or_, select

from app.core.config import EnvironmentOption, settings
from app.core.db import local_session
from app.crud.orders import crud_orders
from app.models import Client, Order, Part, PartInstance, PartRoute, Post, Product
from app.models.enums import OrderPriority, OrderStatus, PostCode
from app.services.giblab.models import instance_qr

#: Demo buyurtma belgisi — `--reset` faqat shularni o'chiradi
MARK = "[tg-demo]"

NOW = datetime.now(UTC)


def kun(n: int) -> datetime:
    return NOW + timedelta(days=n)


#: (mahsulot kodi, nomi, soni, [(detal kodi, nomi, soni, bo'yi, eni)])
OSHXONA = [
    (
        "301401",
        "Pastki modul 600",
        3,
        [("01_001", "Yon devor", 2, 720, 560), ("01_002", "Tag", 1, 564, 560), ("01_003", "Polka", 1, 562, 520)],
    ),
    (
        "301402",
        "Yuqori modul 800",
        2,
        [("02_001", "Yon devor", 2, 720, 300), ("02_002", "Tepa", 1, 764, 300), ("02_003", "Polka", 2, 762, 280)],
    ),
    ("301403", "Penal 2100", 1, [("03_001", "Yon devor", 2, 2100, 560), ("03_002", "Polka", 5, 562, 540)]),
]
GARDEROB = [
    (
        "301501",
        "Kiyim javoni korpusi",
        1,
        [("01_001", "Yon devor", 2, 2400, 580), ("01_002", "Polka", 6, 864, 560), ("01_003", "Tepa", 1, 900, 580)],
    ),
    (
        "301502",
        "Tortmalar bloki",
        1,
        [("02_001", "Tortma old paneli", 4, 440, 180), ("02_002", "Tortma yoni", 8, 500, 150)],
    ),
]
BOLALAR = [
    ("301601", "Yozuv stoli", 1, [("01_001", "Stol usti", 1, 1200, 600), ("01_002", "Yon devor", 2, 730, 580)]),
    ("301602", "Kitob javoni", 1, [("02_001", "Yon devor", 2, 1800, 300), ("02_002", "Polka", 5, 764, 280)]),
]

#: Marshrut: (post, jarayon kodi, bitta nusxaga skan). Qadoqlash faqat anketada belgilansa.
ROUTE = [
    (PostCode.ARRA, 1, 1),
    (PostCode.KROMKA, 3, 2),
    (PostCode.PRISADKA, 6, 1),
    (PostCode.UPAKOVKA, 15, 1),
    (PostCode.TMO, 16, 1),
]


async def _add_parts(
    db, order: Order, spec, posts: dict[PostCode, int], done: dict[PostCode, float], packaging: bool
) -> None:  # type: ignore[no-untyped-def]
    """Mahsulot, detal, nusxa va marshrut qatorlari. `done` — post bo'yicha bajarilgan ulush (0..1)."""
    route = [r for r in ROUTE if packaging or r[0] != PostCode.UPAKOVKA]
    for p_code, p_name, p_count, parts in spec:
        product = Product(order_id=order.id, code=p_code, name=p_name, count=p_count)
        db.add(product)
        await db.flush()
        for code, name, count, length, width in parts:
            total = count * p_count
            part = Part(
                order_id=order.id,
                product_id=product.id,
                code=code,
                name=name,
                count=total,
                length=float(length),
                width=float(width),
                thickness=16.0,
                material_name="LDSP Egger W1000 16mm",
            )
            db.add(part)
            await db.flush()
            for n in range(1, total + 1):
                qr = instance_qr(order.number, f"{p_code}_{code}", n if total > 1 else None)
                db.add(PartInstance(order_id=order.id, part_id=part.id, instance_no=n, qr_text=qr))
            for seq, (post, process, per_instance) in enumerate(route, start=1):
                required = total * per_instance
                db.add(
                    PartRoute(
                        order_id=order.id,
                        part_id=part.id,
                        post_id=posts[post],
                        seq=seq,
                        process_code=process,
                        per_instance=per_instance,
                        total_required=required,
                        total_done=min(required, round(required * done.get(post, 0.0))),
                    )
                )


async def _reset(db, client_id: int) -> int:  # type: ignore[no-untyped-def]
    ids = list(
        (await db.execute(select(Order.id).where(Order.client_id == client_id, Order.notes.like(f"{MARK}%")))).scalars()
    )
    if ids:
        for model in (PartRoute, PartInstance, Part, Product):
            await db.execute(delete(model).where(model.order_id.in_(ids)))
        await db.execute(delete(Order).where(Order.id.in_(ids)))
    return len(ids)


async def main(phone: str, name: str, reset: bool) -> int:
    if settings.ENVIRONMENT != EnvironmentOption.LOCAL:
        print("Faqat ENVIRONMENT=local bazada ishlaydi.")
        return 1
    async with local_session() as db:
        posts = {PostCode(p.code): p.id for p in (await db.execute(select(Post))).scalars()}
        if not posts:
            print("Postlar yo'q — avval: python -m app.commands.seed_defaults")
            return 1
        client = (
            await db.execute(
                select(Client)
                .where(or_(Client.phone == phone, Client.phone_alt == phone), Client.is_deleted == False)  # noqa: E712
                .limit(1)
            )
        ).scalar_one_or_none()
        if client is None:
            client = Client(full_name=name, phone=phone, address="Toshkent sh., Chilonzor 5-mavze")
            db.add(client)
            await db.flush()
        if reset:
            print(f"O'chirildi: {await _reset(db, client.id)} ta demo buyurtma")
        elif (
            await db.execute(
                select(Order.id).where(Order.client_id == client.id, Order.notes.like(f"{MARK}%")).limit(1)
            )
        ).first():
            print(f"{client.full_name} uchun demo buyurtmalar allaqachon bor (qayta yozish: --reset).")
            return 0

        async def order(
            status: OrderStatus, name: str, amount: int, advance: int, deadline: int, created: int, **dates: datetime
        ) -> Order:
            o = Order(
                number=await crud_orders.next_number(db),
                client_id=client.id,
                status=status,
                priority=OrderPriority.MEDIUM,
                deadline=kun(deadline).date(),
                amount=Decimal(amount),
                advance_payment=Decimal(advance),
                notes=f"{MARK} bot sinovi",
                project_name=name,
            )
            o.created_at = kun(created)
            for k, v in dates.items():
                setattr(o, k, v)
            db.add(o)
            await db.flush()
            return o

        full = dict.fromkeys(PostCode, 1.0)

        await order(OrderStatus.TECHNICAL_REVIEW, "Yotoqxona shkafi", 12_400_000, 4_000_000, 25, -2)

        o = await order(
            OrderStatus.PRODUCTION, "Oshxona mebeli", 28_500_000, 14_000_000, 9, -12, production_started_at=kun(-5)
        )
        o.survey = {"version": 1, "packaging": True, "delivery": True, "installation": True, "rooms": []}
        await _add_parts(
            db, o, OSHXONA, posts, {PostCode.ARRA: 1.0, PostCode.KROMKA: 0.7, PostCode.PRISADKA: 0.3}, packaging=True
        )

        o = await order(
            OrderStatus.COMPLETED,
            "Kiyim javoni (garderob)",
            9_800_000,
            5_000_000,
            1,
            -20,
            production_started_at=kun(-9),
            completed_at=kun(-1),
        )
        o.survey = {"version": 1, "packaging": False, "delivery": True, "installation": False, "rooms": []}
        await _add_parts(db, o, GARDEROB, posts, full, packaging=False)

        o = await order(
            OrderStatus.DELIVERED,
            "Bolalar xonasi",
            15_200_000,
            15_200_000,
            -22,
            -48,
            production_started_at=kun(-38),
            completed_at=kun(-24),
            delivered_at=kun(-21),
        )
        await _add_parts(db, o, BOLALAR, posts, full, packaging=False)

        o = await order(OrderStatus.CANCELLED, "Ofis stoli", 3_600_000, 0, -25, -33, cancelled_at=kun(-30))
        o.cancel_reason = "Mijoz buyurtmadan voz kechdi (demo)"

        await db.commit()
        rows = (
            await db.execute(
                select(Order.number, Order.status, Order.project_name)
                .where(Order.client_id == client.id)
                .order_by(Order.id)
            )
        ).all()
    print(f"Mijoz: {client.full_name} (id {client.id})")
    for number, status, nomi in rows:
        print(f"  {number}  {status.value:<17} {nomi}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Mijoz boti uchun demo ma'lumot")
    parser.add_argument("--phone", required=True, help="Telegram raqami, +998XXXXXXXXX")
    parser.add_argument("--name", default="Demo Mijoz", help="yangi mijoz ismi (mijoz bor bo'lsa ishlatilmaydi)")
    parser.add_argument("--reset", action="store_true", help="avvalgi demo buyurtmalarni o'chirib qayta yozish")
    args = parser.parse_args()
    if not re.fullmatch(r"\+998\d{9}", args.phone):
        sys.exit("Telefon +998 bilan boshlanib, 9 ta raqamdan iborat bo'lsin")
    sys.exit(asyncio.run(main(args.phone, args.name, args.reset)))
