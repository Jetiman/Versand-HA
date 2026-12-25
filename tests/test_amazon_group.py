"""HA-free test for the Amazon status -> lifecycle group mapping."""
import pytest

import ha_stubs

amazon, const = ha_stubs.load("pv_amazon_group_under_test", "amazon_coordinator", "const")
group = amazon._group_from_status


def test_refund_and_cancellation_count_as_finished():
    for text in (
        "Erstattung veranlasst",
        "Ihre Bestellung wurde storniert.",
        "Rückerstattet",
        "Order cancelled",
    ):
        assert group(text) == const.GROUP_DELIVERED, text


def test_ordinary_statuses_are_unchanged():
    assert group("Zugestellt: 13. Oktober.") == const.GROUP_DELIVERED
    assert group("Versendet. Zustellung: Samstag") == const.GROUP_TRANSIT
    assert group("Bestellt. Zustellung: Donnerstag") == const.GROUP_REGISTERED


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [  # as Amazon really sent them
        ("ORDER_PLACED", "Bestellt. Zustellung: heute 18h – 22h", const.GROUP_REGISTERED),
        ("IN_TRANSIT", "Versendet. Das voraussichtliche Zeitfenster für die Zustellung wurde geplant. Zustellung: heute 18h – 22h", const.GROUP_TRANSIT),
        ("IN_TRANSIT", "Versendet. Paket ist in der letzten Lieferstation angekommen. Zustellung: heute", const.GROUP_TRANSIT),
        ("OUT_FOR_DELIVERY", "In Zustellung. Zustellung heute 13:30 - 15:30. Du bist der nächste Halt", const.GROUP_OUT_FOR_DELIVERY),
        ("DELIVERED", "Heute zugestellt. Die Sendung wurde im Briefkasten zugestellt", const.GROUP_DELIVERED),
        ("DELIVERED", "Zugestellt: 3. Dezember. Die Sendung wurde einem Hausbewohner übergeben", const.GROUP_DELIVERED),
        ("DELIVERED", "Zugestellt: 22. Dezember", const.GROUP_DELIVERED),
    ],
)
def test_real_statuses_with_and_without_the_code(code, text, expected):
    assert group(text, code) == expected
    assert group(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Sendung wird zugestellt.", const.GROUP_OUT_FOR_DELIVERY),
        ("Wird heute zugestellt", const.GROUP_OUT_FOR_DELIVERY),
        ("Paket wird voraussichtlich morgen zugestellt", const.GROUP_TRANSIT),
        ("Konnte nicht zugestellt werden", const.GROUP_TRANSIT),
        ("Zustellung nicht möglich", const.GROUP_TRANSIT),
        ("Undeliverable", const.GROUP_TRANSIT),
        ("Delivered", const.GROUP_DELIVERED),
    ],
)
def test_the_word_delivered_alone_is_not_enough(text, expected):
    assert group(text) == expected


def test_the_code_wins_over_an_unclear_text():
    assert group("Zustellung: heute", "OUT_FOR_DELIVERY") == const.GROUP_OUT_FOR_DELIVERY
    assert group("Konnte nicht zugestellt werden", "OUT_FOR_DELIVERY") == const.GROUP_TRANSIT
