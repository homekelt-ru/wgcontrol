import hashlib
from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BAD_SECRETS = {
    "",
    "change-me-in-production-please-32chars",
    "change-me-generate-with-openssl-rand-hex-32",
    "dev-secret-change-me-please",
}
BAD_PASSWORDS = {"", "admin", "change-me-admin-password", "password"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./dev.db"
    app_secret_key: str = ""
    session_secret_key: str | None = None
    admin_username: str = "admin"
    admin_password: str = ""
    session_cookie_secure: bool = False
    frontend_dist: str = str(Path(__file__).resolve().parents[3] / "frontend" / "dist")
    stats_retention_hours: int = 24
    poller_tick_seconds: int = 5
    router_api_timeout_s: float = 10.0
    login_max_attempts: int = 10
    login_window_s: int = 300
    iplist_base_url: str = "https://iplist.opencck.org/"
    iplist_cache_ttl_s: int = 86400
    iplist_timeout_s: float = 15.0

    @model_validator(mode="after")
    def _validate_secrets(self) -> "Settings":
        if self.app_secret_key in BAD_SECRETS or len(self.app_secret_key) < 16:
            raise ValueError(
                "APP_SECRET_KEY обязателен и должен быть случайным (>=16 символов). "
                "Сгенерируйте: openssl rand -hex 32"
            )
        if self.admin_password in BAD_PASSWORDS:
            raise ValueError(
                "ADMIN_PASSWORD обязателен и не должен быть стандартным (admin/password). "
                "Задайте надёжный пароль в .env"
            )
        return self

    def effective_session_secret(self) -> str:
        """Independent session-signing key derived from the root secret and admin password.

        Changing ADMIN_PASSWORD invalidates all previously issued session cookies.
        """
        if self.session_secret_key:
            return self.session_secret_key
        material = f"session:{self.app_secret_key}|{self.admin_password}".encode("utf-8")
        return hashlib.sha256(material).hexdigest()


@lru_cache
def get_settings() -> Settings:
    return Settings()
