from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Telegram
    bot_token: str = Field(default="")
    bot_username: str = Field(default="oknobot")
    webhook_secret: str = Field(default="")
    webhook_base_url: str = Field(default="")
    webhook_path: str = Field(default="/tg/webhook")
    #: Пустой код закрывает регистрацию мастеров совсем.
    master_invite_code: str = Field(default="")

    # Инфраструктура
    database_url: str = Field(default="postgresql+psycopg://okno:okno@localhost:5432/okno")
    redis_url: str = Field(default="redis://localhost:6379/0")

    # Прочее
    default_tz: str = Field(default="Europe/Moscow")
    log_level: str = Field(default="INFO")
    debug: bool = Field(default=False)

    @property
    def webhook_url(self) -> str:
        if not self.webhook_base_url:
            return ""
        return f"{self.webhook_base_url.rstrip('/')}{self.webhook_path}"

    @property
    def bot_configured(self) -> bool:
        return bool(self.bot_token)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
