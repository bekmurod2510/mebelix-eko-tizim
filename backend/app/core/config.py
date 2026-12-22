import os
from enum import StrEnum
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from pydantic import SecretStr, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Tsex mahalliy vaqti — hisobot/audit kunlari va chek timestamp'lari shu zonada.
TASHKENT_TZ = ZoneInfo("Asia/Tashkent")

# Defaults referenced both by `Settings` field defaults and by the production-readiness validator below.
_DEFAULT_SECRET_KEY = "secret-key-change-in-production"
_DEFAULT_ADMIN_PASSWORD = "!Ch4ng3Th1sP4ssW0rd!"
_DEFAULT_ADMIN_PHONE = "+998901234567"
_DEFAULT_POSTGRES_PASSWORD = "postgres"


class EnvironmentOption(StrEnum):
    LOCAL = "local"
    STAGING = "staging"
    PRODUCTION = "production"


class ProcessRole(StrEnum):
    """Jarayon qaysi trafikni xizmat qiladi (EKO TIZIM TZ §2.2).

    Kod bitta image'da; compose har konteynerga o'z rolini beradi va Caddy sex
    yo'llarini `api-sex` ga, qolganini `api` (ofis) ga yuboradi. Maqsad — ofisdagi
    og'ir so'rov terminal skanini sekinlashtirmasin.
    """

    ALL = "all"  # bitta jarayon hammasini xizmat qiladi (lokal ishlab chiqish, eski deploy)
    SEX = "sex"  # terminal, skan, pachka, tablo, bridge-agent — qisqa so'rovlar
    OFIS = "ofis"  # hujjatlar, kassa, moliya, hisobotlar
    WORKER = "worker"  # arq ishchilari


class TenancyMode(StrEnum):
    SINGLE = "single"
    MULTI = "multi"


#: Rol bo'yicha standart `statement_timeout` (ms). 0 = cheklovsiz (Postgres sukuti).
#: `DB_STATEMENT_TIMEOUT_MS` berilsa shu jadval e'tiborsiz qoladi.
_STATEMENT_TIMEOUT_MS = {
    ProcessRole.ALL: 0,
    ProcessRole.SEX: 3_000,
    ProcessRole.OFIS: 30_000,
    ProcessRole.WORKER: 300_000,
}


class Settings(BaseSettings):
    """All application settings, flat. Grouped by `# === Section ===` comments for readability only."""

    # === Application ===
    APP_NAME: str = "MebeliX"
    APP_VERSION: str = "0.1.0"  # reported by /health and /ready

    # === Crypto / JWT ===
    SECRET_KEY: SecretStr = SecretStr(_DEFAULT_SECRET_KEY)
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    # Monoblok/TABLO qurilmasi bir marta, o'rnatishda kiradi va boshqa hech qachon
    # parol termaydi — tsexda klaviatura yo'q. Token har ishlatilganda yangilanadi,
    # ya'ni har kuni ishlaydigan qurilma hech qachon chiqmaydi; uzun muddat esa
    # ta'til yoki uzoq to'xtashdan keyin ham qayta kirish kerak bo'lmasligi uchun.
    DEVICE_REFRESH_TOKEN_EXPIRE_DAYS: int = 90
    BCRYPT_ROUNDS: int = 12

    # === PostgreSQL ===
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = _DEFAULT_POSTGRES_PASSWORD
    POSTGRES_SERVER: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "postgres"
    POSTGRES_ASYNC_PREFIX: str = "postgresql+asyncpg://"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    #: Bo'sh = rol jadvalidan (`_STATEMENT_TIMEOUT_MS`); son berilsa — aynan shu (0 = cheklovsiz)
    DB_STATEMENT_TIMEOUT_MS: int | None = None
    #: Qatorni qulfni ko'pi bilan shuncha kutadi, keyin «tizim band» (503) — qotib qolmaydi (EKO 2.4). 0 = cheklovsiz
    DB_LOCK_TIMEOUT_MS: int = 5000
    #: Ochiq qolib ketgan tranzaksiyani baza o'zi uzadi va qulflarni bo'shatadi (EKO 2.4). 0 = cheklovsiz
    DB_IDLE_TX_TIMEOUT_MS: int = 60000

    # === MX Kroy integratsiyasi (EKO TZ §6, 3-bosqich) ===
    #: MX → MES xizmat tokeni (qoldiq ombori API va webhook). MX serverida `MES_API_TOKEN` /
    #: `MES_WEBHOOK_TOKEN` shu qiymat. Bo'sh — integratsiya o'chiq (503)
    KROY_API_TOKEN: str | None = None
    #: MX manzili server → server (`http://mx-kroy:8000`). Bo'sh — «Kroy» tugmasi va K1 o'chiq
    MX_URL: str | None = None
    #: Brauzer ochadigan MX manzili (proksi ortida, masalan `https://mes.mebelix.uz/kroy`); bo'sh — `MX_URL`
    MX_PUBLIC_URL: str | None = None
    #: SSO imzo kaliti — RSA PEM (`python -m app.commands.kroy_kalit` yasaydi; muhitda qator ko'chishi o'rniga `\n`).
    #: MX da ochiq kaliti: `MEBELIX_JWT_PUBLIC_KEY`
    MX_SSO_PRIVATE_KEY: SecretStr | None = None
    #: MX sessiyasi (soat emas, daqiqa): kroychi MX da smena davomida ishlaydi
    MX_SSO_TTL_MIN: int = 480
    #: MX `MEBELIX_JWT_AUDIENCE` bilan bir xil (bo'sh — tekshirilmaydi)
    MX_SSO_AUDIENCE: str | None = None

    # === Mijoz Telegram boti va mini-ilovasi (docs/15) ===
    #: BotFather tokeni. Bo'sh — bot ham, mini-ilova API'si ham o'chiq (503)
    TELEGRAM_BOT_TOKEN: SecretStr | None = None
    #: Backendning INTERNETDAN ko'rinadigan manzili (`https://...`, oxirida `/` yo'q): Telegram webhook shu yerga
    #: keladi. Lokal sinovda — cloudflared tunnel manzili
    TELEGRAM_PUBLIC_URL: str | None = None
    #: Mini-ilova (frontend) manzili, `https://...`: «Ilovani ochish» tugmasi `<shu>/tg` ni ochadi.
    #: Bo'sh — bot faqat chatda ishlaydi (tugma chiqmaydi)
    TELEGRAM_MINIAPP_URL: str | None = None

    # === Process role (EKO TIZIM TZ §2.2) ===
    API_ROLE: ProcessRole = ProcessRole.ALL

    # === Obuna / ko'p ijarachi (EKO TIZIM TZ §2.4) ===
    #: `single` — bitta korxona, bitta baza (`POSTGRES_DB`); mijoz serveri va hozirgi MES.
    #: `multi` — `POSTGRES_DB` platforma bazasi, har obunachi `t_<kod>` bazasida, kod subdomendan.
    TENANCY_MODE: TenancyMode = TenancyMode.SINGLE
    #: `multi` da obunachi manzili `<kod>.<BASE_DOMAIN>`
    BASE_DOMAIN: str = "localhost"
    #: Har obunachi engine'i kichik: yuzlab obunachi bitta Postgres'ga sig'sin (oldida PgBouncer)
    TENANT_DB_POOL_SIZE: int = 2
    TENANT_DB_MAX_OVERFLOW: int = 3
    #: Obunachi holati (faol/to'xtatilgan, modullar) jarayon ichida shuncha soniya keshlanadi
    TENANT_CACHE_SECONDS: int = 30
    #: `single` rejimda yoqilgan modullar (`multi` da — obunachi tarifidan)
    ENABLED_MODULES: list[str] = ["mes", "ombor", "kassa", "moliya", "soliq", "buxgalteriya", "kroy", "telegram"]

    # === First admin user (created on startup) ===
    ADMIN_NAME: str = "admin"
    ADMIN_PHONE: str = _DEFAULT_ADMIN_PHONE
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str = _DEFAULT_ADMIN_PASSWORD

    # === Redis (caching, queue, rate limit) ===
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379

    # === Rate limit ===
    LOGIN_RATE_LIMIT_ATTEMPTS: int = 5
    LOGIN_RATE_LIMIT_PERIOD: int = 300

    # === Pagination ===
    DEFAULT_PAGE_SIZE: int = 50
    MAX_PAGE_SIZE: int = 100

    # === File storage ===
    UPLOAD_DIR: str = "uploads"  # project/scx/label files root; S3 mount later if needed
    MAX_PROJECT_FILE_SIZE: int = 50 * 1024 * 1024  # .project files in the corpus are < 5 MB

    # === Production floor ===
    # E004: detalning O'Z marshrutidagi oldingi qadam tugamaguncha skan qabul qilinmaydi.
    # Tsexda tartib qat'iy — operator o'tkazib yubora olmaydi.
    STRICT_STAGE_ORDER: bool = True
    SCAN_UNDO_SECONDS: int = 60  # BEKOR QILISH window

    # === Printing ===
    # Yorliqlar bridge-agent navbati orqali USB GoDEX'ga boradi (G500-U'da tarmoq porti yo'q).
    # Legacy back-compat: printerlar admin paneldagi pairing tokeni bilan ulanadi
    # (bridge_agent.token_hash). Bu bo'sh bo'lsa ham /ws/bridge ishlayveradi.
    BRIDGE_TOKEN: str = ""

    # === Startup probes ===
    STARTUP_RETRY_MAX_ATTEMPTS: int = 5
    STARTUP_RETRY_DELAY_SECONDS: int = 2

    # === Threadpool ===
    THREADPOOL_TOKENS: int = 100  # AnyIO sync-bridge slots; raise if blocking calls back up.

    # === Reverse-proxy trust ===
    # X-Forwarded-* HAQIQAT deb qabul qilinadigan upstream manzillar (CIDR bo'lishi mumkin).
    #
    # `*` QO'YMANG. `*` da uvicorn XFF'ning ENG CHAP qiymatini oladi, u esa butunlay
    # so'rov yuboruvchi qo'lida: o'lchandi — har so'rovda `X-Forwarded-For` ni
    # almashtirib turgan mijoz login rate-limitini TO'LIQ aylanib o'tadi
    # (12 urinishdan 0 tasi bloklandi, chunki `rate_limit.py` kaliti
    # `request.client.host` ga bog'langan), audit logdagi IP ham soxta bo'ladi.
    # Konkret ro'yxat berilganda uvicorn XFF'ni O'NGDAN chapga yuradi va birinchi
    # ISHONILMAGAN manzilni oladi — ya'ni Caddy haqiqatan ko'rgan mijoz IP'sini.
    #
    # Standart qiymat — docker compose tarmoqlari diapazoni: api konteyneri uchun
    # yagona kirish yo'li Caddy konteyneri, u esa shu tarmoqda.
    FORWARDED_ALLOW_IPS: list[str] = ["172.16.0.0/12"]

    # === Environment / CORS ===
    ENVIRONMENT: EnvironmentOption = EnvironmentOption.LOCAL
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]
    CORS_METHODS: list[str] = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    CORS_HEADERS: list[str] = ["*"]

    model_config = SettingsConfigDict(
        env_file=os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def POSTGRES_URI(self) -> str:
        return self.postgres_uri_for(self.POSTGRES_DB)

    def postgres_uri_for(self, database: str) -> str:
        """Shu serverdagi boshqa baza (obunachi `t_<kod>`) uchun URI."""
        # DSN'da band belgili parol (@ / : # ? %) xom f-string'da host/bazaga aylanadi — user/password
        # percent-encode qilinadi. Baza nomi EMAS: SQLAlchemy faqat user/password'ni unquote qiladi.
        credentials = f"{quote(self.POSTGRES_USER, safe='')}:{quote(self.POSTGRES_PASSWORD, safe='')}"
        location = f"{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{database}"
        return f"{credentials}@{location}"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def STATEMENT_TIMEOUT_MS(self) -> int:
        if self.DB_STATEMENT_TIMEOUT_MS is not None:
            return self.DB_STATEMENT_TIMEOUT_MS
        return _STATEMENT_TIMEOUT_MS[self.API_ROLE]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def REDIS_URL(self) -> str:
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}"


def _validate_production_settings(s: Settings) -> None:
    """Refuse to boot with insecure defaults in any non-local environment (staging included)."""
    if s.ENVIRONMENT == EnvironmentOption.LOCAL:
        return
    problems: list[str] = []
    if s.SECRET_KEY.get_secret_value() == _DEFAULT_SECRET_KEY:
        problems.append("SECRET_KEY is the default placeholder")
    if s.ADMIN_PASSWORD == _DEFAULT_ADMIN_PASSWORD:
        problems.append("ADMIN_PASSWORD is the default placeholder")
    if s.POSTGRES_PASSWORD == _DEFAULT_POSTGRES_PASSWORD:
        problems.append("POSTGRES_PASSWORD is the default placeholder")
    if s.ADMIN_PHONE == _DEFAULT_ADMIN_PHONE:
        problems.append("ADMIN_PHONE is the default placeholder")
    # App-level ProxyHeadersMiddleware gunicorn'ning `--forwarded-allow-ips` flagidan
    # ICHKARIDA ishlaydi, ya'ni "*" bu yerda serverdagi qat'iy ro'yxatni bekor qiladi va
    # login rate-limitini (kaliti `request.client.host`) aylanib o'tish yo'lini ochadi.
    if "*" in s.FORWARDED_ALLOW_IPS:
        problems.append("FORWARDED_ALLOW_IPS trusts every caller")
    if problems:
        raise RuntimeError("Refusing to boot in production with insecure defaults: " + "; ".join(problems))


settings = Settings()
_validate_production_settings(settings)


def upload_root() -> Path:
    """UPLOAD_DIR absolyut root'i — barcha yuklamalar (project/scx/label) shu papka ostida.

    Nisbiy yo'l jarayon CWD'siga emas, `backend/` paket ildiziga bog'lanadi: aks holda
    xizmat qayerdan ishga tushirilganiga qarab fayl ombori (va path-traversal bazasi) suriladi.
    """
    path = Path(settings.UPLOAD_DIR)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    # Obunachi fayllari o'z papkasida (`t/<kod>`) — biri boshqasinikini ochib bo'lmasin.
    # `single` rejimda yo'l avvalgidek: mavjud fayllar joyida qoladi.
    from app.core.tenancy import tenant_upload_subdir

    sub = tenant_upload_subdir()
    if sub is not None:
        path = path / sub
    return path.resolve()
