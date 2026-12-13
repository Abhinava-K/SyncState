import os
import secrets
from typing import Optional

# Try importing BaseSettings, otherwise fallback to BaseModel or standard class
try:
    from pydantic_settings import BaseSettings
    class BaseConfig(BaseSettings):
        class Config:
            env_file = ".env"
            extra = "ignore"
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
    GEMINI_API_KEY: Optional[str] = os.getenv("GEMINI_API_KEY", None)
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")
    EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "text-embedding-004")
    
    # Tracker Integrations (GitHub & Linear)
    INTEGRATION_MODE: str = os.getenv("INTEGRATION_MODE", "mock") # "mock" or "live"
    LINEAR_API_KEY: Optional[str] = os.getenv("LINEAR_API_KEY", None)
    LINEAR_TEAM_ID: Optional[str] = os.getenv("LINEAR_TEAM_ID", None)
    GITHUB_TOKEN: Optional[str] = os.getenv("GITHUB_TOKEN", None)
    GITHUB_REPO: str = os.getenv("GITHUB_REPO", "acme-corp/product-roadmap")

    # Billing & Entitlement Verification (fail-closed if unconfigured)
    STRIPE_SECRET_KEY: Optional[str] = os.getenv("STRIPE_SECRET_KEY", None)
    STRIPE_WEBHOOK_SECRET: Optional[str] = os.getenv("STRIPE_WEBHOOK_SECRET", None)
    STRIPE_PRICE_ID_PRO: Optional[str] = os.getenv("STRIPE_PRICE_ID_PRO", None)
    STRIPE_PRICE_ID_MAX: Optional[str] = os.getenv("STRIPE_PRICE_ID_MAX", None)
    BILLING_ADMIN_SECRET: Optional[str] = os.getenv("BILLING_ADMIN_SECRET", None)
    FRONTEND_APP_URL: str = os.getenv("FRONTEND_APP_URL", "http://localhost:3000")
    
    # Security & Auth
    AUTH_SECRET: str = os.getenv("AUTH_SECRET") or os.urandom(32).hex()
    ALLOWED_ORIGINS: str = os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:3000,http://localhost:3001,http://127.0.0.1:3000,https://syncstate-frontend.onrender.com"
    )

    # Storage & Scaling Configuration
    DATABASE_PATH: str = os.getenv("DATABASE_PATH", "syncstate.db")
    PERSISTENT_DATA_DIR: Optional[str] = os.getenv("PERSISTENT_DATA_DIR", None)
    DATABASE_URL: Optional[str] = os.getenv("DATABASE_URL", None)
    REDIS_URL: Optional[str] = os.getenv("REDIS_URL", None)

def _resolve_db_path(configured_path: str, persistent_dir: Optional[str]) -> str:
    if persistent_dir and configured_path == "syncstate.db":
        os.makedirs(persistent_dir, exist_ok=True)
        return os.path.join(persistent_dir, "syncstate.db")
    return configured_path

def _load_or_create_auth_secret(db_path: str) -> str:
    env_secret = os.getenv("AUTH_SECRET")
    if env_secret:
        return env_secret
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
settings.AUTH_SECRET = _load_or_create_auth_secret(settings.DATABASE_PATH)
if os.getenv("SYNCSTATE_OFFLINE_MODE") == "1":
    settings.GEMINI_API_KEY = None
