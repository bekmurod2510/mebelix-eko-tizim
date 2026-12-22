"""Mijoz Telegram botini sozlash (docs/15).

    python -m app.commands.telegram sozla [--public-url https://...] [--miniapp-url https://...]
    python -m app.commands.telegram holat

`sozla` — webhook, buyruqlar va menyu tugmasini Telegramga yozadi. Manzil berilmasa `.env` dagi
`TELEGRAM_PUBLIC_URL` / `TELEGRAM_MINIAPP_URL` olinadi. Tunnel manzili o'zgarganda qayta yurgiziladi.
"""

import argparse
import asyncio
import sys

from app.modules.telegram import service as telegram


async def _run(args: argparse.Namespace) -> int:
    if not telegram.enabled():
        print("TELEGRAM_BOT_TOKEN sozlanmagan (.env)")
        return 1
    try:
        natija = await (telegram.sozla(args.public_url, args.miniapp_url) if args.amal == "sozla" else telegram.holat())
    except telegram.TgXato as e:
        print(f"Xato: {e.description}")
        return 1
    for kalit, qiymat in natija.items():
        print(f"{kalit}: {qiymat}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Mijoz Telegram boti")
    sub = parser.add_subparsers(dest="amal", required=True)
    sozla = sub.add_parser("sozla", help="webhook, buyruqlar va menyu tugmasini o'rnatish")
    sozla.add_argument("--public-url", help="backendning internetdagi manzili (webhook uchun)")
    sozla.add_argument("--miniapp-url", help="mini-ilova (frontend) manzili")
    sub.add_parser("holat", help="Telegram tomonidagi joriy holat")
    sys.exit(asyncio.run(_run(parser.parse_args())))


if __name__ == "__main__":
    main()
