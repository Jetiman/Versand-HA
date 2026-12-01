"""HA-free test: the Amazon status line stays the same when only Amazon's
wording of the delivery promise changes between two polls."""
import importlib
import sys
import types
from pathlib import Path

import pytest

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "paketverfolgung"
PKG = "pv_amazon_status_under_test"

pkg = types.ModuleType(PKG)
pkg.__path__ = [str(PKG_DIR)]
sys.modules[PKG] = pkg
api = importlib.import_module(f"{PKG}.amazon_api")


@pytest.mark.parametrize("promise", ["Ankunft Donnerstag", "Zustellung: Donnerstag"])
def test_promise_wording_does_not_change_the_status(promise):
    status = api._compose_status(
        "Versendet", ["Das Paket ist an einem Amazon-Standort eingetroffen.", promise]
    )
    assert status == (
        "Versendet. Das Paket ist an einem Amazon-Standort eingetroffen. "
        "Zustellung: Donnerstag"
    )


def test_a_new_delivery_day_is_still_a_change():
    first = api._compose_status("Versendet", ["Ankunft Donnerstag"])
    later = api._compose_status("Versendet", ["Zustellung: Freitag"])
    assert first != later


def test_duplicate_and_empty_parts_are_dropped():
    assert api._compose_status("Unterwegs", ["Unterwegs.", "", "  "]) == "Unterwegs"
