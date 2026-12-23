import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = BASE_DIR / "shop.db"
SESSIONS_DIR = BASE_DIR / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


def _require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Не задана обязательная переменная окружения: {name} (проверьте .env)")
    return value


BOT_TOKEN: str = _require_env("BOT_TOKEN")
ADMIN_ID: int = int(_require_env("ADMIN_ID"))

# Cloud PostgreSQL URL (Neon / Supabase). If empty, uses local SQLite shop.db
DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()
PORT: int = int(os.getenv("PORT", "8080") or "8080")

# Telethon API credentials (https://my.telegram.org/apps)
TG_API_ID: int = int(os.getenv("TG_API_ID", "0") or "0")
TG_API_HASH: str = os.getenv("TG_API_HASH", "").strip()
PROXY_URL: str = os.getenv("PROXY_URL", "").strip()

# Shop settings
MIN_DEPOSIT: float = float(os.getenv("MIN_DEPOSIT", "50"))
REFERRAL_BONUS: float = float(os.getenv("REFERRAL_BONUS", "10"))

# Default payment requisites (seeded into DB settings, editable from admin panel)
DEFAULT_SBP_BANK: str = os.getenv("SBP_BANK", "Не указан").strip()
DEFAULT_SBP_PHONE: str = os.getenv("SBP_PHONE", "Не указан").strip()
DEFAULT_SBP_RECEIVER: str = os.getenv("SBP_RECEIVER", "Не указан").strip()
DEFAULT_CRYPTO_WALLET: str = os.getenv("CRYPTO_WALLET", "").strip()

# Links
SUPPORT_USERNAME: str = os.getenv("SUPPORT_USERNAME", "support").strip().lstrip("@")
REVIEWS_URL: str = os.getenv("REVIEWS_URL", "").strip()
TERMS_URL: str = os.getenv("TERMS_URL", "").strip()
PRIVACY_URL: str = os.getenv("PRIVACY_URL", "").strip()

# Optional media file_ids
WELCOME_PHOTO_ID: str = os.getenv("WELCOME_PHOTO_ID", "").strip()
MENU_PHOTO_ID: str = os.getenv("MENU_PHOTO_ID", "").strip()
