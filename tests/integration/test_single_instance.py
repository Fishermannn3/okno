"""Замок на единственный экземпляр.

Два процесса с одним токеном дерутся за обновления: Telegram отвечает
Conflict, aiogram уходит в вечный цикл повторов, и бот выглядит живым,
ничего не отвечая. Именно так он и падал.
"""

from app.bot import single_instance

#: Свой ключ: с боевым тесты падали бы при работающем рядом боте.
TEST_KEY = 774_312_777


async def test_second_instance_does_not_get_the_lock():
    first = await single_instance.acquire(key=TEST_KEY)
    assert first is not None

    # Ждать неоткуда — второй должен честно уйти, а не крутиться.
    second = await single_instance.acquire(wait_seconds=0, key=TEST_KEY)
    assert second is None

    await single_instance.release(first, key=TEST_KEY)


async def test_lock_is_free_again_after_release():
    first = await single_instance.acquire(key=TEST_KEY)
    await single_instance.release(first, key=TEST_KEY)

    second = await single_instance.acquire(wait_seconds=0, key=TEST_KEY)
    assert second is not None
    await single_instance.release(second, key=TEST_KEY)


async def test_release_of_nothing_is_harmless():
    await single_instance.release(None)
