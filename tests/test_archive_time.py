"""HA-free tests: when a delivered parcel moves into the archive if the carrier
names only the day (DPD account), and saving what is still pending."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import ha_stubs

coordinator, sensor = ha_stubs.load("pv_archive_under_test", "coordinator", "sensor")
DAY = datetime(2026, 12, 24, tzinfo=timezone.utc)


def _archived(monkeypatch, datum, seen, now):
    monkeypatch.setattr(coordinator.dt_util, "utcnow", lambda: now)
    monkeypatch.setattr(
        coordinator.dt_util, "as_utc", lambda m: m.replace(tzinfo=m.tzinfo or timezone.utc)
    )
    coord = object.__new__(coordinator.DpdAccountDataUpdateCoordinator)
    coord.entry = ha_stubs.Entry()
    coord._delivered_since = {"P": seen.isoformat()} if seen else {}
    coord._archive_dirty = False
    item = {"id": "P", "delivered": True, "events": [{"datum": datum, "status": "x"}]}
    asyncio.run(coord._apply_archive(item))
    return item["archived"], datetime.fromisoformat(item["delivered_at"])


def test_day_only_parcel_stays_for_24_hours(monkeypatch):
    seen = DAY + timedelta(hours=15)
    for hours, archived in ((23, False), (24, True)):
        now = seen + timedelta(hours=hours)
        assert _archived(monkeypatch, "2026-12-24", seen, now) == (archived, seen)


def test_parcel_seen_days_later_is_archived_at_once(monkeypatch):
    seen = DAY + timedelta(days=3)
    archived, moment = _archived(monkeypatch, "2026-12-24", seen, seen)
    assert archived and moment.date() == DAY.date()


def test_exact_time_is_used_as_it_is(monkeypatch):
    now = DAY + timedelta(hours=20)
    exact = "2026-12-24T09:30:00+00:00"
    assert _archived(monkeypatch, exact, None, now) == (False, datetime.fromisoformat(exact))


@pytest.mark.parametrize("changed", [True, False])
def test_unload_writes_only_what_is_pending(changed):
    ha_stubs.Store.files.clear()
    coord = object.__new__(coordinator.DpdAccountDataUpdateCoordinator)
    coord._known, coord._known_unsaved = {"P": {"id": "P"}}, False
    coord._known_store = ha_stubs.Store(None, 1, "known")
    if changed:
        coord._save_known()
    asyncio.run(coord.async_save_pending())
    assert ha_stubs.Store.files == ({"known": {"P": {"id": "P"}}} if changed else {})


def test_events_are_not_recorded():
    skipped = [
        c._unrecorded_attributes
        for c in vars(sensor).values()
        if isinstance(c, type) and "_unrecorded_attributes" in vars(c)
    ]
    assert skipped == [{"vehicle", "events"}]
