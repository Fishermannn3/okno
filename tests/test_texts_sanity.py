"""Проверки самого файла текстов.

Он плоский, длинный и правится дописыванием в конец. Из-за этого легко
объявить имя, которое уже есть выше: Python молча возьмёт последнее, а
экран, пользовавшийся первым, сломается — и не при запуске, а когда до
него дойдёт живой человек. Ровно так перестала работать правка
длительности услуги: ASK_DURATION с {title} был перекрыт одноимённым
текстом с {planned}.
"""

import ast
import collections
import pathlib
import re

import pytest

from app.texts import ru

TEXTS = pathlib.Path("app/texts/ru.py")
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def assignments():
    tree = ast.parse(TEXTS.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                yield target.id, node.lineno


def test_no_name_is_declared_twice():
    seen = collections.defaultdict(list)
    for name, line in assignments():
        seen[name].append(line)

    dupes = {n: ls for n, ls in seen.items() if len(ls) > 1}
    assert not dupes, (
        "имена объявлены повторно, победит последнее: "
        + "; ".join(f"{n} — строки {ls}" for n, ls in dupes.items())
    )


@pytest.mark.parametrize(
    "name, expected",
    [
        ("ASK_DURATION", {"title"}),
        ("ASK_BUFFER", {"title"}),
        ("ASK_WORK_TIME", {"planned"}),
        ("CONFIRMED_FOR_CLIENT", {"service", "when", "duration"}),
        ("REMIND_OFFLINE", {"client", "service", "when", "phone"}),
    ],
)
def test_templates_keep_their_placeholders(name, expected):
    """Экраны зовут эти строки с конкретными именами полей."""
    value = getattr(ru, name)
    assert set(PLACEHOLDER.findall(value)) == expected


def test_every_template_is_a_string():
    for name, _line in assignments():
        value = getattr(ru, name, None)
        assert value is not None, f"{name} не импортировался"


# ---------------------------------------------------------------- вызовы .format


def format_calls():
    """Все вызовы ru.ЧТО_ТО.format(поле=...) в коде бота.

    Вызовы с распаковкой словаря пропускаем: что в нём лежит, статически
    не узнать, и врать про такую проверку хуже, чем её не делать.
    """
    for path in pathlib.Path("app").rglob("*.py"):
        if path.name == "ru.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "format"):
                continue
            target = func.value
            if not (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "ru"
            ):
                continue
            if any(kw.arg is None for kw in node.keywords) or node.args:
                continue
            yield path, node.lineno, target.attr, {kw.arg for kw in node.keywords}


def test_every_format_call_matches_its_template():
    """Лишнее поле .format проглотит молча, недостающее — уронит экран."""
    problems = []
    for path, line, name, passed in format_calls():
        template = getattr(ru, name, None)
        if template is None:
            problems.append(f"{path}:{line} — {name} не существует")
            continue
        needed = set(PLACEHOLDER.findall(template))
        missing = needed - passed
        if missing:
            problems.append(
                f"{path}:{line} — {name} ждёт {sorted(missing)}, их не передали"
            )

    assert not problems, "\n".join(problems)


def test_the_check_actually_sees_calls():
    """Страховка от молчаливого «ноль проблем, потому что ноль проверок»."""
    assert len(list(format_calls())) > 30
