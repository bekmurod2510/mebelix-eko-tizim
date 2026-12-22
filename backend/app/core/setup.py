import asyncio
import gc
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import anyio
import fastapi
from arq import create_pool
from arq.connections import RedisSettings as ArqRedisSettings
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from redis.asyncio import Redis as AsyncRedis
from sqlalchemy.exc import DBAPIError
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.api.deps import get_current_superuser
from app.core import perf
from app.core.db import dispose_tenant_engines
from app.core.health import check_database_connection, check_redis_connection
from app.core.logger import setup_logging
from app.core.middleware import RequestLoggingMiddleware
from app.core.tenancy_middleware import TenantMiddleware
from app.core.utils.rate_limit import rate_limiter
from app.core.ws import ws_manager
from app.modules.telegram import service as telegram

from .config import EnvironmentOption, settings
from .utils import queue

logger = logging.getLogger(__name__)

#: Muzlatilmagan (GC har to'liq yig'imda aylanib chiqadigan) obyektlar shundan oshsa qayta muzlatiladi
REFREEZE_OBJECTS = 20_000
#: ...shu oraliqda tekshiriladi (soniya)
REFREEZE_CHECK_S = 60


# -------------- thread pool --------------
def set_threadpool_tokens() -> None:
    """Raise AnyIO's thread-pool size (`THREADPOOL_TOKENS`) so blocking calls don't queue behind each other."""
    anyio.to_thread.current_default_thread_limiter().total_tokens = settings.THREADPOOL_TOKENS


# -------------- GC --------------
async def _refreeze_loop() -> None:
    """Ishchi ishlay boshlagach to'planadigan uzoq yashovchi obyektlarni ham GC'ning to'liq yig'imidan chiqaradi.

    `lifespan` dagi birinchi `gc.freeze()` faqat import paytidagi obyektlarni qamraydi. Prod muzlash yozuvlarida
    (2026-09-27..10-03) to'liq yig'im qayta ishga tushgach 2–21 ms, bir-ikki soat ishdan keyin yana 75–130 ms
    edi; muzlash vaqtining 28% i GC, 20 ta muzlashda GC'ning o'zi 200 ms dan oshgan.

    Jonli ishchida aynan nima to'planishi PRODDA O'LCHANMAGAN. Lokal o'lchovda bu keshlar: 30 endpoint
    chaqirilgach muzlatilmagan obyektlar 0,6 mingdan 52 mingga chiqdi (SQLAlchemy so'rov keshi, asyncpg tur
    keshi, FastAPI bog'liqliklari), qayta muzlatilgach ~0,3 mingda qoldi. Lokalda ular to'liq yig'imdan ~5 ms
    oladi; proddagi 75–130 ms uchun taxminan 140–240 ming obyekt kerak. Haqiqiy son va vaqt — pastdagi logda.

    Hajm bo'yicha va faqat ishchi bo'sh paytda: `gc.collect()` — to'liq yig'im, so'rov o'rtasiga tushmasin.
    Lokal sinovda 1–6 parallel so'rovda ikki marta ishlab to'xtadi, prodda esa to'xtamaydi: 2026-10-04 ertalab
    08:17–12:10 da ikki ishchida jami 7 marta (oraliq 12–98 daqiqa), har safar 20–25 ming obyekt, pauza 44–63 ms.
    `freeze` o'sha lahzada tirik hamma narsani muzlatadi, muzlatilgan siklik chiqindi esa tozalanmaydi — shuning
    uchun `perf.recent` so'rov obyektlarini ushlamaydi. Qolgan qoldiq lokal o'lchovda bir muzlatishga ~190 obyekt
    (~30 KB); takror ko'p bo'lgani uchun u to'planadi, prodda hajmi o'lchanmagan."""
    while True:
        await asyncio.sleep(REFREEZE_CHECK_S)
        if perf.inflight or len(gc.get_objects()) < REFREEZE_OBJECTS:
            continue
        t0, before = time.perf_counter(), gc.get_freeze_count()
        gc.collect()
        gc.freeze()
        logger.info(
            "GC: %d obyekt qayta muzlatildi (yig'im %d ms)",
            gc.get_freeze_count() - before,
            (time.perf_counter() - t0) * 1000,
        )


# -------------- application factory --------------
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator:
    """Open Redis pools, verify connections, then yield. Closes pools on shutdown."""
    set_threadpool_tokens()
    # Import paytida yaratilgan ~216 ming doimiy obyekt (modullar, sxemalar, marshrutlar) GC'ning har
    # to'liq yig'imida qayta ko'rilardi: prodda har safar ~120 ms loop to'xtashi. Muzlatilgach YANGI ishchida
    # 3–18 ms (prod probe, 2026-09-27); ishlay boshlagach to'ladigan keshlar uchun — `_refreeze_loop`.
    # Avval yig'iladi: muzlatilgan chiqindi keyin hech qachon tozalanmaydi.
    # Monitor'dan OLDIN — ishga tushishdagi bir martalik yig'im muzlash bo'lib yozilmasin
    gc.collect()
    gc.freeze()
    ws_redis: AsyncRedis | None = None
    # Ishchi umri davomidagi fon vazifalari: har gunicorn ishchisi o'z loop'ini o'lchaydi va o'lchovni
    # soniyasiga bir yozadi («Tizim holati», `core/perf.py`), keshlar to'lgach GC'ni qayta muzlatadi
    worker_tasks = [
        asyncio.create_task(perf.lag_monitor()),
        asyncio.create_task(perf.flush_loop()),
        asyncio.create_task(_refreeze_loop()),
    ]
    try:
        queue.pool = await create_pool(ArqRedisSettings(host=settings.REDIS_HOST, port=settings.REDIS_PORT))
        rate_limiter.initialize(settings.REDIS_URL)
        await check_redis_connection()
        # Real-time bridge: cross-worker WS fan-out over Redis pub/sub.
        ws_redis = AsyncRedis.from_url(settings.REDIS_URL)
        await ws_manager.start_listener(ws_redis)

        await check_database_connection()
        yield
    finally:
        for task in worker_tasks:
            task.cancel()
        await perf.flush()  # oxirgi soniya yo'qolmasin
        await ws_manager.stop_listener()
        if ws_redis is not None:
            await ws_redis.aclose()
        if queue.pool is not None:
            await queue.pool.aclose()  # type: ignore
        await dispose_tenant_engines()
        if rate_limiter.client is not None:
            await rate_limiter.client.aclose()  # type: ignore[attr-defined]


def _install_docs_router(application: FastAPI) -> None:
    """In production: no docs at all. In staging: docs require a superuser. In local: docs are open."""
    if settings.ENVIRONMENT == EnvironmentOption.PRODUCTION:
        return

    deps = [Depends(get_current_superuser)] if settings.ENVIRONMENT != EnvironmentOption.LOCAL else []
    docs_router = APIRouter(dependencies=deps)

    @docs_router.get("/docs", include_in_schema=False)
    async def get_swagger_documentation() -> fastapi.responses.HTMLResponse:
        return get_swagger_ui_html(openapi_url="/openapi.json", title="docs")

    @docs_router.get("/redoc", include_in_schema=False)
    async def get_redoc_documentation() -> fastapi.responses.HTMLResponse:
        return get_redoc_html(openapi_url="/openapi.json", title="docs")

    @docs_router.get("/openapi.json", include_in_schema=False)
    async def openapi() -> dict[str, Any]:
        # `application.openapi()` title/description/version ni o'zi oladi va sxemani keshlaydi.
        return application.openapi()

    application.include_router(docs_router)


#: Vaqtinchalik to'qnashuv: qulf kutish chegarasi, o'zaro qulflanish, ketma-ketlik xatosi, so'rov vaqti
_BAND = {"55P03", "40P01", "40001", "57014"}
#: Baza qoidasi buzildi: CHECK cheklovi yoki o'zgarmas jurnal trigger'i (EKO 2.4) — kodda xato bor
_QOIDA = {"23514", "23001"}


async def _db_error(request: Request, exc: Exception) -> Response:
    """Baza xatosini 500 o'rniga tushunarli javobga aylantiradi (EKO 2.4, prototip qoidasi).

    Band — 503 va `Retry-After`: foydalanuvchi bir necha soniyadan keyin qayta bosadi, hech narsa yarim
    yozilmaydi (tranzaksiya to'liq qaytarilgan). Qoida buzilishi — 409 va ERROR logi: bu kod xatosi."""
    orig = getattr(exc, "orig", None)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if code in _BAND:
        logger.warning("DB band (%s): %s %s", code, request.method, request.url.path)
        return JSONResponse(
            status_code=503,
            content={"detail": "Tizim hozir band — bir necha soniyadan keyin qayta urinib ko'ring."},
            headers={"Retry-After": "2"},
        )
    if code in _QOIDA:
        logger.error("DB qoidasi buzildi (%s): %s %s — %s", code, request.method, request.url.path, orig)
        return JSONResponse(
            status_code=409,
            content={"detail": "Amal hisob qoidasini buzadi (masalan, qoldiq manfiy bo'lardi) — bajarilmadi."},
        )
    raise exc


def create_application(router: APIRouter) -> FastAPI:
    """Build the FastAPI app: metadata, lifespan, middleware (CORS + request logging), and env-conditional docs."""
    setup_logging()
    application = FastAPI(
        lifespan=lifespan,
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="MebeliX API",
        # FastAPI's built-in docs are always disabled — we wire our own conditional ones via `_install_docs_router`.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    application.include_router(router)
    # Buyurtma holati o'zgarganda mijozga Telegram xabari (docs/15). Hodisalar — mavjud WS oqimi
    if telegram.on_event not in ws_manager.hooks:
        ws_manager.hooks.append(telegram.on_event)
    application.add_exception_handler(DBAPIError, _db_error)
    application.add_middleware(RequestLoggingMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=settings.CORS_METHODS,
        allow_headers=settings.CORS_HEADERS,
        # Cross-origin dev'da (vite 5173 -> API 8000) Excel eksporti fayl nomini
        # o'qiy olsin — Content-Disposition CORS-safelisted emas, brauzer yashiradi.
        expose_headers=["Content-Disposition"],
    )
    # Trust X-Forwarded-* from the reverse proxy (Caddy in prod). Without this, `request.client.host` is the
    # proxy IP for every request, which would collapse all users into a single rate-limit bucket.
    # `*` QO'YILMAYDI: unda uvicorn hammaga ishonib XFF'ning eng CHAP (mijoz bergan) qiymatini olardi va
    # header almashtirish rate-limit kalitini nolga qaytarardi. Konkret CIDR (compose tarmog'i) berilganda
    # u o'ngdan chapga yurib birinchi ISHONILMAGAN hop'ni — Caddy haqiqatan ko'rgan mijoz IP'sini — oladi.
    application.add_middleware(
        ProxyHeadersMiddleware,  # type: ignore[arg-type]
        trusted_hosts=settings.FORWARDED_ALLOW_IPS,
    )
    # ENG TASHQI qatlam: obunachi ContextVar'i qolgan hamma middleware va handlerga meros o'tsin
    application.add_middleware(TenantMiddleware)
    _install_metrics(application)
    _install_docs_router(application)
    return application


# Routes excluded from request-count series and the access-log middleware. Single source of truth.
NON_BUSINESS_PATHS: list[str] = ["/metrics", "/api/v1/health", "/api/v1/ready"]


def _install_metrics(application: FastAPI) -> None:
    """Expose Prometheus metrics at `/metrics` — unauthenticated, so it never leaves the compose network:
    Caddy answers `/metrics` with a plain 403 and the scraper goes straight to `api:8000/metrics` instead."""
    Instrumentator(
        excluded_handlers=NON_BUSINESS_PATHS,
    ).instrument(application).expose(application, include_in_schema=False, should_gzip=True)
