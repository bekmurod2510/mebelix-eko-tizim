"""Real-time bridge: WebSocket fan-out with Redis pub/sub across workers.

Room model: every connection registers a scope + optional post/machine filters.
Events published by API handlers go through Redis (`mes:events` channel) so all
gunicorn workers deliver to their local sockets; before the lifespan starts the
listener, or when a `PUBLISH` fails, dispatch degrades to local-only.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket
from redis.asyncio import Redis

from app.core.tenancy import DEFAULT_TENANT, tenant

logger = logging.getLogger(__name__)

#: Pub/sub uzilgach qayta obuna oralig'i. Qisqa: fan-out to'xtagan har soniya
#: terminalda "skan ko'rinmadi" degani.
_RESUBSCRIBE_SECONDS = 2

_CHANNEL = "mes:events"


@dataclass
class WsClient:
    socket: WebSocket
    scope: str  # "terminal" | "tablo" | "dashboard"
    post_id: int | None = None
    machine_id: int | None = None
    #: Ulanish ochilgan obunachi — kanal hammaga umumiy, boshqa obunachi hodisasi o'tkazilmaydi
    tenant: str = field(default_factory=tenant)

    def wants(self, event: dict[str, Any]) -> bool:
        """Terminallar O'Z posti/ish markazi eventlarini oladi;
        dashboard va TABLO hammasini; nishonsiz event esa hammaga ketadi."""
        if event.get("tenant", DEFAULT_TENANT) != self.tenant:
            return False
        target_post = event.get("post_id")
        target_machine = event.get("machine_id")
        # TABLO — devor ekrani, u BUTUN tsex matritsasini ko'rsatadi, ya'ni post
        # filtri unga ma'nosiz. Qurilma hisobi majburan ish markaziga bog'langani
        # uchun (`users.py`: TERMINAL/TABLO da `machine_id` shart) u ilgari FAQAT
        # bitta postning skanlarini olardi: taxta qolgan 8 postni jonli ko'rmay,
        # 60 soniyalik pollingni kutardi.
        if self.scope in ("dashboard", "tablo"):
            return True
        if target_post is None and target_machine is None:
            return True
        if self.post_id is not None and target_post == self.post_id:
            return True
        return self.machine_id is not None and target_machine == self.machine_id


@dataclass
class WsManager:
    clients: list[WsClient] = field(default_factory=list)
    redis: Redis | None = None
    _listener: asyncio.Task[None] | None = None
    #: Server ICHIDAGI tinglovchilar (mijoz botining xabarnomasi): har hodisada chaqiriladi. Hodisa Redis orqali
    #: HAR ishchiga keladi, ya'ni tinglovchi ham har ishchida ishlaydi — takrorni o'zi bostiradi.
    hooks: list[Callable[[dict[str, Any]], Awaitable[None]]] = field(default_factory=list)
    _hook_tasks: set[asyncio.Task[None]] = field(default_factory=set)

    async def connect(self, client: WsClient) -> None:
        await client.socket.accept()
        self.clients.append(client)

    def disconnect(self, client: WsClient) -> None:
        with contextlib.suppress(ValueError):
            self.clients.remove(client)

    async def publish(self, event_type: str, payload: dict[str, Any], **targets: int | None) -> None:
        """Fire an event: type + payload (+ post_id/machine_id targeting)."""
        event: dict[str, Any] = {"type": event_type, "payload": payload, "tenant": tenant()}
        event.update({k: v for k, v in targets.items() if v is not None})
        if self.redis is not None:
            try:
                await self.redis.publish(_CHANNEL, json.dumps(event, default=str))
                return
            except Exception:  # Redis down → degrade to local delivery
                logger.exception("WS publish Redis xatosi — lokal yetkazishga o'tildi")
        await self._dispatch(event)

    async def _run_hook(self, hook: Callable[[dict[str, Any]], Awaitable[None]], event: dict[str, Any]) -> None:
        try:
            await hook(event)
        except Exception:
            logger.exception("WS hodisa tinglovchisi yiqildi (%s)", event.get("type"))

    async def _dispatch(self, event: dict[str, Any]) -> None:
        # Tinglovchilar ALOHIDA vazifada: sekin tashqi so'rov (Telegram) terminal fan-out'ini to'xtatmasin.
        # Vazifaga kuchli havola shart — loop faqat kuchsiz havola saqlaydi va GC uni o'rtasida yig'ib ketardi.
        for hook in self.hooks:
            task = asyncio.create_task(self._run_hook(hook, event))
            self._hook_tasks.add(task)
            task.add_done_callback(self._hook_tasks.discard)
        # Snapshot SHART: `send_json` await'i paytida uzilgan mijoz
        # `disconnect()` bilan ro'yxatni siljitadi va jonli ro'yxat ustidagi
        # sikl keyingi ULANGAN mijozni jimgina o'tkazib yuboradi.
        targets = [c for c in list(self.clients) if c.wants(event)]
        # Fan-out PARALLEL: ketma-ket await'da bitta qotib qolgan mijoz
        # qolganlarni ham, Redis tinglovchi siklini ham to'sib qo'yardi.
        results = await asyncio.gather(*(client.socket.send_json(event) for client in targets), return_exceptions=True)
        for client, result in zip(targets, results, strict=True):
            if isinstance(result, Exception):
                self.disconnect(client)

    async def start_listener(self, redis: Redis) -> None:
        self.redis = redis
        pubsub = redis.pubsub()
        await pubsub.subscribe(_CHANNEL)

        async def listen() -> None:
            # Redis uzilishi tinglovchini O'LDIRMASLIGI kerak. Ilgari faqat
            # `CancelledError` ushlanardi: bitta tarmoq uzilishi task'ni tashlab
            # ketar, workerlar aro fan-out esa JIMGINA to'xtardi — terminal
            # boshqa workerdagi skanni umuman ko'rmay qolardi va buni hech kim
            # sezmasdi (log ham yo'q edi). Endi qayta obuna bo'lib davom etadi.
            while True:
                try:
                    async for message in pubsub.listen():
                        if message.get("type") != "message":
                            continue
                        with contextlib.suppress(Exception):
                            await self._dispatch(json.loads(message["data"]))
                except asyncio.CancelledError:
                    with contextlib.suppress(Exception):
                        await pubsub.unsubscribe(_CHANNEL)
                    raise
                except Exception:
                    logger.exception(
                        "WS pub/sub tinglovchisi uzildi — %s s dan keyin qayta obuna", _RESUBSCRIBE_SECONDS
                    )
                    await asyncio.sleep(_RESUBSCRIBE_SECONDS)
                    with contextlib.suppress(Exception):
                        await pubsub.subscribe(_CHANNEL)

        self._listener = asyncio.create_task(listen())

    async def stop_listener(self) -> None:
        if self._listener is not None:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener
            self._listener = None
        self.redis = None


ws_manager = WsManager()
