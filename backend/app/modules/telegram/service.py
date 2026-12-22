"""telegram moduli ochiq interfeysi — tashqaridan faqat shu fayl import qilinadi."""

from typing import Any

from app.core.config import settings
from app.modules.telegram import api, auth, bot
from app.modules.telegram.api import TgXato, enabled
from app.modules.telegram.notify import on_event

__all__ = ["TgXato", "enabled", "holat", "on_event", "sozla"]

WEBHOOK_PATH = "/api/v1/tg/webhook"


async def sozla(public_url: str | None = None, miniapp_url: str | None = None) -> dict[str, Any]:
    """Botni Telegram tomonida sozlaydi: webhook, buyruqlar ro'yxati, menyu tugmasi (mini-ilova).

    Manzillar berilmasa sozlamadan (`TELEGRAM_PUBLIC_URL`, `TELEGRAM_MINIAPP_URL`) olinadi. Takror yurgizish
    xavfsiz — tunnel manzili o'zgarganda shu buyruq qayta chaqiriladi (`python -m app.commands.telegram sozla`).
    """
    base = (public_url or settings.TELEGRAM_PUBLIC_URL or "").strip().rstrip("/")
    if not base.startswith("https://"):
        raise TgXato(0, "Webhook manzili https:// bilan boshlanishi shart (TELEGRAM_PUBLIC_URL yoki --public-url)")
    await api.call(
        "setWebhook",
        {
            "url": base + WEBHOOK_PATH,
            "secret_token": auth.webhook_secret(),
            "allowed_updates": ["message", "callback_query"],
        },
    )
    await api.call("setMyCommands", {"commands": bot.COMMANDS})
    app = (miniapp_url or settings.TELEGRAM_MINIAPP_URL or "").strip().rstrip("/")
    if app.startswith("https://"):
        button: dict[str, Any] = {"type": "web_app", "text": "Buyurtmalar", "web_app": {"url": f"{app}/tg"}}
    else:
        button = {"type": "commands"}
    await api.call("setChatMenuButton", {"menu_button": button})
    return await holat()


async def holat() -> dict[str, Any]:
    """Telegram tomonidagi joriy holat: bot, webhook manzili, navbat va oxirgi xato."""
    me, wh, menu = await api.call("getMe"), await api.call("getWebhookInfo"), await api.call("getChatMenuButton")
    return {
        "bot": f"@{me.get('username')}",
        "webhook": wh.get("url") or "(o'rnatilmagan)",
        "kutayotgan": wh.get("pending_update_count", 0),
        "oxirgi_xato": wh.get("last_error_message") or "",
        "menyu": (menu.get("web_app") or {}).get("url") or menu.get("type"),
    }
