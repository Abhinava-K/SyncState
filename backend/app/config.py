import os
import secrets
from pathlib import Path
from typing import Optional
from pydantic import AliasChoices, Field

_BACKEND_ENV = str(Path(__file__).resolve().parents[1] / ".env")
_ROOT_ENV = str(Path(__file__).resolve().parents[2] / ".env")

# Try importing BaseSettings, otherwise fallback to BaseModel or standard class
try:
    from pydantic_settings import BaseSettings, SettingsConfigDict
    class BaseConfig(BaseSettings):
        model_config = SettingsConfigDict(
            env_file=(_BACKEND_ENV, _ROOT_ENV, ".env"),
            extra="ignore",
        )
except ImportError:
    try:
        from pydantic import BaseModel
        class BaseConfig(BaseModel):
            pass
    except ImportError:
        class BaseConfig:
            def __init__(self, **kwargs):
                for k, v in kwargs.items():
                    setattr(self, k, v)

class Settings(BaseConfig):
    API_TITLE: str = "SyncState Meeting-to-Execution API"
    API_VERSION: str = "1.0.0"
    
    # AI / LLM Configuration
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_MODEL: str = "gemini-3-flash-preview"
    EMBEDDING_MODEL: str = "text-embedding-004"
    
    # Tracker Integrations (GitHub & Linear)
    INTEGRATION_MODE: str = "mock" # "mock" or "live"
    LINEAR_API_KEY: Optional[str] = None
    LINEAR_TEAM_ID: Optional[str] = None
    GITHUB_TOKEN: Optional[str] = None
    GITHUB_REPO: str = "acme-corp/product-roadmap"

    # Billing & Entitlement Verification (fail-closed if unconfigured)
    STRIPE_SECRET_KEY: Optional[str] = None
    STRIPE_WEBHOOK_SECRET: Optional[str] = None
    STRIPE_PRICE_ID_PRO: Optional[str] = None
    STRIPE_PRICE_ID_MAX: Optional[str] = None
    BILLING_ADMIN_SECRET: Optional[str] = None
    FRONTEND_APP_URL: str = "http://localhost:3000"
    
    # Security & Auth
    AUTH_SECRET: str = ""
    ALLOWED_ORIGINS: str = "http://localhost:3000,http://localhost:3001,http://127.0.0.1:3000,https://syncstate-frontend.onrender.com"

    # Storage & Scaling Configuration
    MONGO_URI: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("MONGO_URI", "MONGODB_URI", "MONGOURI"),
    )
    MONGO_DB_NAME: str = "syncstate"
    DATABASE_PATH: str = "syncstate.db"
    PERSISTENT_DATA_DIR: Optional[str] = None
    DATABASE_URL: Optional[str] = None
    REDIS_URL: Optional[str] = None

def _resolve_db_path(configured_path: str, persistent_dir: Optional[str]) -> str:
    if persistent_dir and configured_path == "syncstate.db":
        os.makedirs(persistent_dir, exist_ok=True)
        return os.path.join(persistent_dir, "syncstate.db")
    return configured_path

def _load_or_create_auth_secret(db_path: str, configured_secret: str) -> str:
    env_secret = os.getenv("AUTH_SECRET") or configured_secret
    if env_secret and len(env_secret.strip()) >= 32:
        return env_secret.strip()
    secret_dir = os.path.dirname(os.path.abspath(db_path)) or "."
    secret_file = os.path.join(secret_dir, ".syncstate_auth_secret")
    try:
        if os.path.exists(secret_file):
            with open(secret_file, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if len(val) >= 32:
                    return val
        val = secrets.token_hex(32)
        with open(secret_file, "w", encoding="utf-8") as f:
            f.write(val)
        return val
    except Exception:
        return secrets.token_hex(32)

settings = Settings()
settings.DATABASE_PATH = _resolve_db_path(settings.DATABASE_PATH, settings.PERSISTENT_DATA_DIR)
settings.AUTH_SECRET = _load_or_create_auth_secret(settings.DATABASE_PATH, settings.AUTH_SECRET)
if settings.MONGO_URI:
    settings.MONGO_URI = settings.MONGO_URI.strip() or None
if os.getenv("SYNCSTATE_OFFLINE_MODE") == "1":
    settings.GEMINI_API_KEY = None
