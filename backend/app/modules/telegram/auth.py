"""Kim so'rayapti: webhook sirli sarlavhasi va mini-ilova `initData` imzosi.

Ikkalasi ham bot tokenidan chiqadi — alohida sir saqlanmaydi, token almashsa ikkalasi ham o'zi almashadi.
"""

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import parse_qsl

from app.core.config import settings
from app.modules.telegram import api

#: Mini-ilova ochilganidan beri shuncha vaqt o'tsa `initData` eskirgan: ilova qayta ochiladi.
#: Qisqa emas — mijoz buyurtmani ochib qo'yib bir necha soatdan keyin qaytishi mumkin.
INIT_DATA_MAX_AGE_S = 24 * 3600


def webhook_secret() -> str:
    """`setWebhook(secret_token=...)` qiymati: Telegram uni har so'rovda `X-Telegram-Bot-Api-Secret-Token`
    sarlavhasida qaytaradi. Manzilni bilgan begona odam soxta yangilanish yubora olmasin."""
    return hmac.new(
        settings.SECRET_KEY.get_secret_value().encode(), f"tg-webhook:{api.token()}".encode(), hashlib.sha256
    ).hexdigest()


def verify_init_data(init_data: str, max_age_s: int = INIT_DATA_MAX_AGE_S) -> dict[str, Any] | None:
    """Mini-ilova `initData` sini tekshiradi; to'g'ri bo'lsa Telegram foydalanuvchisi (`{"id": ..., ...}`).

    Telegram qoidasi (core.telegram.org/bots/webapps — «Validating data received via the Mini App»):
    `hash` dan boshqa HAMMA maydon `kalit=qiymat` ko'rinishida kalit bo'yicha tartiblanib `\\n` bilan ulanadi;
    sir = HMAC-SHA256(kalit="WebAppData", xabar=bot tokeni); imzo = HMAC-SHA256(kalit=sir, xabar=shu satr).
    `signature` maydoni satrda QOLADI — faqat `hash` chiqariladi.
    """
    if not api.enabled() or not init_data or len(init_data) > 8192:
        return None
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    their = fields.pop("hash", "")
    if not their:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", api.token().encode(), hashlib.sha256).digest()
    ours = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(ours, their):
        return None
    try:
        auth_date = int(fields.get("auth_date", "0"))
        user = json.loads(fields.get("user") or "null")
    except ValueError:
        return None
    if auth_date <= 0 or time.time() - auth_date > max_age_s:
        return None
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        return None
    return user
