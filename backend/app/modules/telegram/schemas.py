from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel

from app.models.enums import OrderStatus


class TgMe(BaseModel):
    """Mini-ilovani ochgan odam: kartaga bog'langanmi va kim."""

    linked: bool
    #: Bog'langan bo'lsa — mijoz kartasidagi ism, aks holda Telegram ismi
    full_name: str
    #: «Botga o'tish» havolasi uchun (`https://t.me/<bot_username>`); bo'sh — bot nomi olinmadi
    bot_username: str


class TgOrderCard(BaseModel):
    """Ro'yxatdagi bitta buyurtma — mijoz ko'radigan qism (ichki izoh, tannarx, hodimlar YO'Q)."""

    id: int
    number: str
    name: str | None
    status: OrderStatus
    #: Mijozga ko'rsatiladigan holat matni — ichki yorliqdan («TEXNOLOGDA») farq qiladi, `orders.py: STATUS_LABELS`
    status_label: str
    deadline: date | None
    amount: Decimal | None
    #: Avans + kassa orderlari (EKO 4)
    paid: Decimal
    #: Narx belgilanmagan bo'lsa `None`
    debt: Decimal | None
    #: 0..100; `None` — marshrut hali yo'q (ishlab chiqarishga uzatilmagan)
    progress: int | None
    created_at: datetime


class TgProduct(BaseModel):
    name: str
    count: int


class TgStage(BaseModel):
    """Ishlab chiqarish bosqichi (post) bo'yicha bajarilish."""

    code: str
    name: str
    done: int
    total: int
    percent: int


class TgOrderDetail(TgOrderCard):
    products: list[TgProduct]
    stages: list[TgStage]
    production_started_at: datetime | None
    completed_at: datetime | None
    delivered_at: datetime | None
    cancelled_at: datetime | None
    #: Anketadagi xizmatlar
    packaging: bool
    delivery: bool
    installation: bool
    #: 3D model ochiq havolasi tokeni (`/3d/{token}`); `None` — havola berilmagan
    share_token: str | None
