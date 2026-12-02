"""HA-free tests for the Amazon "last stretch": once a parcel showed a stop
countdown, fast polling and the van position stay until it is delivered."""
import ast
import importlib
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "paketverfolgung"
PKG = "pv_amazon_stretch_under_test"

pkg = types.ModuleType(PKG)
pkg.__path__ = [str(PKG_DIR)]
sys.modules[PKG] = pkg
tracking = importlib.import_module(f"{PKG}.amazon_tracking")


def _load():
    src = (PKG_DIR / "amazon_coordinator.py").read_text()
    wanted = {"FINAL_STRETCH_HOLD", "update_final_stretch"}
    nodes = [
        n
        for n in ast.parse(src).body
        if (isinstance(n, ast.FunctionDef) and n.name in wanted)
        or (
            isinstance(n, ast.Assign)
            and any(getattr(t, "id", None) in wanted for t in n.targets)
        )
    ]
    ns = {"timedelta": timedelta, "datetime": datetime}
    exec(compile(ast.Module(nodes, []), "amazon_coordinator", "exec"), ns)
    return ns["update_final_stretch"]


update = _load()
T0 = datetime(2026, 12, 1, 17, 48, tzinfo=timezone.utc)
CODE = "DE6123456789"


def test_dropped_countdown_keeps_the_last_stretch():
    # 17:48 "Du bist der nächste Halt", 17:49 Amazon only says "In Zustellung"
    seen = update({}, [{"tracking_id": CODE, "stops_away": 0}], T0)
    seen = update(seen, [{"tracking_id": CODE, "stops_away": None}], T0 + timedelta(minutes=1))
    assert seen == {CODE: T0}


def test_last_stretch_ends_on_delivery():
    seen = update({}, [{"tracking_id": CODE, "stops_away": 2}], T0)
    seen = update(seen, [{"tracking_id": CODE, "stops_away": None, "delivered": True}], T0)
    assert seen == {}


def test_last_stretch_ends_when_amazon_drops_the_parcel():
    seen = update({}, [{"tracking_id": CODE, "stops_away": 2}], T0)
    assert update(seen, [], T0 + timedelta(minutes=1)) == {}


def test_last_stretch_gives_up_without_a_new_countdown():
    seen = update({}, [{"tracking_id": CODE, "stops_away": 2}], T0)
    item = [{"tracking_id": CODE, "stops_away": None}]
    assert update(seen, item, T0 + timedelta(hours=2)) == {CODE: T0}
    assert update(seen, item, T0 + timedelta(hours=2, minutes=1)) == {}


def test_new_countdown_renews_the_last_stretch():
    seen = update({}, [{"tracking_id": CODE, "stops_away": 5}], T0)
    later = T0 + timedelta(hours=1, minutes=59)
    seen = update(seen, [{"tracking_id": CODE, "stops_away": 1}], later)
    assert seen == {CODE: later}


def test_parcel_without_countdown_is_not_on_the_last_stretch():
    assert update({}, [{"tracking_id": CODE, "stops_away": None}], T0) == {}


def test_van_position_asked_on_the_last_stretch_without_a_count():
    shipment = {"stops_away": None, "tracking_id": CODE, "carrier": "Amazon"}
    assert tracking.vehicle_wanted(shipment) is False
    assert tracking.vehicle_wanted(shipment, {CODE}) is True
    other = {"stops_away": None, "tracking_id": "DE0000000000", "carrier": "Amazon"}
    assert tracking.vehicle_wanted(other, {CODE}) is False
