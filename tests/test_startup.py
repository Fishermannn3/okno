"""Поведение бота при старте без сети.

После загрузки Windows сеть поднимается позже контейнера. Раньше бот падал
на первом обращении к Telegram, Docker перезапускал его, и так шесть раз
подряд — снаружи это выглядело как «бот лежит».
"""

import pytest
from aiogram.exceptions import TelegramNetworkError

from app.bot import __main__ as entrypoint


class FakeBot:
    """Отдаёт ошибку сети заданное число раз, потом отвечает."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    async def get_me(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise TelegramNetworkError(method=None, message="сеть недоступна")
        return "готово"


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    """Тесту незачем ждать по-настоящему."""
    monkeypatch.setattr(entrypoint, "NETWORK_RETRY_SECONDS", 0)


async def test_starts_immediately_when_network_is_up():
    bot = FakeBot(failures=0)
    assert await entrypoint.wait_for_telegram(bot) == "готово"
    assert bot.calls == 1


async def test_waits_out_a_slow_network_after_boot():
    """Сеть появилась с третьей попытки — бот должен дождаться, а не упасть."""
    bot = FakeBot(failures=2)
    assert await entrypoint.wait_for_telegram(bot) == "готово"
    assert bot.calls == 3


async def test_gives_up_when_network_never_comes(monkeypatch):
    """Ждать вечно тоже нельзя: молчащий контейнер хуже упавшего."""
    monkeypatch.setattr(entrypoint, "TELEGRAM_WAIT_SECONDS", 0)
    bot = FakeBot(failures=99)

    with pytest.raises(TelegramNetworkError):
        await entrypoint.wait_for_telegram(bot)
