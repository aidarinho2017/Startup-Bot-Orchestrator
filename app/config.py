"""Application configuration loaded from environment / .env via pydantic-settings.

A single ``Settings`` instance (see ``get_settings``) is the source of truth for
which languages are *active* (have both a token and are listed in
ACTIVE_LANGUAGES), webhook secrets, admin auth, OpenAI options and behaviour
knobs.
"""

from __future__ import annotations

import secrets as _secrets
from functools import lru_cache

from pydantic import PrivateAttr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.enums import Language


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- Database ----
    database_url: str

    # ---- Telegram bot tokens ----
    bot_token_kz: str | None = None
    bot_token_en: str | None = None
    bot_token_ru: str | None = None
    admin_bot_token: str

    # ---- Active languages (raw CSV, parsed in model_post_init) ----
    active_languages: str = "KZ,EN"

    # ---- Webhooks ----
    webhook_base_url: str
    webhook_secret_kz: str | None = None
    webhook_secret_en: str | None = None
    webhook_secret_ru: str | None = None
    webhook_secret_admin: str | None = None

    # ---- Admin auth ----
    admin_ids: str = ""  # CSV of Telegram user ids
    admin_password: str
    admin_session_ttl_min: int = 720

    # ---- OpenAI ----
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_timeout: float = 8.0
    openai_max_tokens: int = 300

    # ---- Behaviour ----
    long_message_threshold: int = 100
    broadcast_rate_per_sec: float = 25.0
    broadcast_batch_size: int = 100
    broadcast_job_lock_seconds: int = 120

    # ---- App ----
    app_env: str = "dev"
    log_level: str = "INFO"
    manage_webhooks_on_startup: bool | None = None
    seed_on_startup: bool | None = None
    cron_secret: str | None = None

    # Derived, computed once in model_post_init.
    _active_langs: set[Language] = PrivateAttr(default_factory=set)
    _bot_tokens: dict[Language, str] = PrivateAttr(default_factory=dict)
    _admin_id_set: set[int] = PrivateAttr(default_factory=set)
    _webhook_secrets: dict[str, str] = PrivateAttr(default_factory=dict)

    def model_post_init(self, __context: object) -> None:
        self._active_langs = {
            Language(part.strip().upper())
            for part in self.active_languages.split(",")
            if part.strip()
        }

        token_map = {
            Language.RU: self.bot_token_ru,
            Language.KZ: self.bot_token_kz,
            Language.EN: self.bot_token_en,
        }
        # A language is "active" only if it is listed AND has a token.
        self._bot_tokens = {
            lang: token
            for lang, token in token_map.items()
            if lang in self._active_langs and token
        }

        self._admin_id_set = {
            int(part.strip()) for part in self.admin_ids.split(",") if part.strip()
        }

        secret_map = {
            Language.RU.value: self.webhook_secret_ru,
            Language.KZ.value: self.webhook_secret_kz,
            Language.EN.value: self.webhook_secret_en,
            "admin": self.webhook_secret_admin,
        }
        # Fill any missing secret with a per-process random token.
        self._webhook_secrets = {
            key: (value or _secrets.token_urlsafe(24))
            for key, value in secret_map.items()
        }

    # ---- Convenience accessors ----
    @property
    def active_languages_set(self) -> set[Language]:
        return self._active_langs

    @property
    def bot_tokens(self) -> dict[Language, str]:
        """Active language -> token (only languages we actually run)."""
        return self._bot_tokens

    @property
    def admin_id_set(self) -> set[int]:
        return self._admin_id_set

    def is_active(self, language: Language) -> bool:
        return language in self._bot_tokens

    def webhook_secret_for(self, language: Language) -> str:
        return self._webhook_secrets[language.value]

    @property
    def admin_webhook_secret(self) -> str:
        return self._webhook_secrets["admin"]

    @property
    def base_url(self) -> str:
        return self.webhook_base_url.rstrip("/")

    @property
    def should_manage_webhooks_on_startup(self) -> bool:
        if self.manage_webhooks_on_startup is not None:
            return self.manage_webhooks_on_startup
        return self.app_env == "dev"

    @property
    def should_seed_on_startup(self) -> bool:
        if self.seed_on_startup is not None:
            return self.seed_on_startup
        return self.app_env == "dev"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
