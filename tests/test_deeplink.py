import pytest

from app.domain.deeplink import (
    MAX_PAYLOAD_LEN,
    StartKind,
    master_link,
    parse_start_payload,
    referral_link,
)


def test_no_payload():
    assert parse_start_payload(None).kind is StartKind.none
    assert parse_start_payload("").kind is StartKind.none


def test_master_link():
    p = parse_start_payload("m_anna_nails")
    assert p.kind is StartKind.master
    assert p.master_slug == "anna_nails"


def test_referral_splits_slug_and_code_from_the_right():
    """Slug содержит подчёркивания, поэтому код отделяется справа, а не слева."""
    p = parse_start_payload("r_anna_nails_K7QX2")
    assert p.kind is StartKind.referral
    assert p.master_slug == "anna_nails"
    assert p.ref_code == "K7QX2"


def test_referral_with_simple_slug():
    p = parse_start_payload("r_anna_ABCD")
    assert p.kind is StartKind.referral
    assert p.master_slug == "anna"
    assert p.ref_code == "ABCD"


def test_booking_link():
    p = parse_start_payload("b_7f3a91")
    assert p.kind is StartKind.booking
    assert p.booking_id == "7f3a91"


@pytest.mark.parametrize(
    "raw",
    [
        "m_",  # пустой slug
        "m_Anna",  # заглавные в slug запрещены
        "m_a",  # слишком короткий
        "r_anna",  # нет кода
        "r_anna_k7qx2",  # код строчными
        "x_anna",  # неизвестный префикс
        "anna_nails",  # без префикса
        "m_anna nails",  # пробел
        "m_anna;drop",  # посторонние символы
    ],
)
def test_garbage_is_unknown_not_an_error(raw):
    assert parse_start_payload(raw).kind is StartKind.unknown


def test_too_long_payload_rejected():
    assert parse_start_payload("m_" + "a" * MAX_PAYLOAD_LEN).kind is StartKind.unknown


def test_links_round_trip():
    link = master_link("oknobot", "anna_nails")
    assert link.endswith("?start=m_anna_nails")
    assert parse_start_payload(link.split("start=")[1]).master_slug == "anna_nails"

    ref = referral_link("oknobot", "anna_nails", "K7QX2")
    parsed = parse_start_payload(ref.split("start=")[1])
    assert (parsed.master_slug, parsed.ref_code) == ("anna_nails", "K7QX2")
    assert len(ref.split("start=")[1]) <= MAX_PAYLOAD_LEN
