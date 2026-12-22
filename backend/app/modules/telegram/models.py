from sqlalchemy import BigInteger, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class TgMijoz(BaseModel):
    """Telegram hisobi ↔ mijoz kartasi.

    Juftlik: bitta Telegram hisobi bir nechta kartaga bog'lanishi mumkin (raqam bir kartada `phone`, boshqasida
    `phone_alt` bo'lsa), bitta kartaga esa bir nechta hisob (asosiy va qo'shimcha raqam egalari). Bog'lanish
    FAQAT Telegram tasdiqlagan o'z raqami bilan yaratiladi (`bot.py: _contact`).
    """

    __tablename__ = "tg_mijoz"

    __table_args__ = (
        # Tirik juftlik bitta; shu indeks `tg_user_id` bo'yicha qidiruvni ham yopadi
        Index("ux_tg_mijoz_juft", "tg_user_id", "client_id", unique=True, postgresql_where=text("NOT is_deleted")),
    )

    #: Telegram foydalanuvchi id — 52 bitgacha, `Integer` ga sig'maydi
    tg_user_id: Mapped[int] = mapped_column(BigInteger, kw_only=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("client.id"), index=True, kw_only=True)
    #: Xabarnoma yuboriladigan chat (shaxsiy chatda foydalanuvchi id bilan bir xil, lekin alohida saqlanadi)
    chat_id: Mapped[int] = mapped_column(BigInteger, kw_only=True)
    #: Bog'lanish paytida Telegram tasdiqlagan raqam (`+998XXXXXXXXX`) — keyin kartadagi raqam o'zgarsa ham iz qoladi
    phone: Mapped[str] = mapped_column(String(13), kw_only=True)
    username: Mapped[str | None] = mapped_column(String(64), default=None, kw_only=True)
    full_name: Mapped[str] = mapped_column(String(150), default="", kw_only=True)
