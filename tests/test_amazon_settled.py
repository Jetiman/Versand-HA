"""HA-free tests: the tracking page of an archived Amazon parcel is read once a
day only."""
import asyncio
from datetime import datetime, timedelta, timezone

import ha_stubs

tracking, amazon, const = ha_stubs.load(
    "pv_amazon_settled_under_test", "amazon_tracking", "amazon_coordinator", "const"
)
LINK = "https://www.amazon.de/progress-tracker/package?ref={ref}&orderId=O{n}&shipmentId=S{n}&packageIndex=0"


def test_page_key_ignores_the_changing_part_of_the_link():
    assert tracking.page_key(LINK.format(ref="a", n=1)) == "O1|S1|0"
    assert tracking.page_key(LINK.format(ref="b", n=1)) == "O1|S1|0"
    assert tracking.page_key(LINK.format(ref="a", n=2)) != "O1|S1|0"
    assert tracking.page_key("https://www.amazon.de/x?orderId=O1&itemId=i") == ""


def _coordinator(monkeypatch, delivered_at, requests):
    class _Client(tracking.AmazonTrackingApiClient):
        async def fetch_shipments(self):
            found = await self._fetch_tracking_page(LINK.format(ref="x", n=1), "")
            found["id"] = "O1"
            return [found], {}

        async def _load_tracking_html(self, url):
            requests.append(url)
            return "", url

        def _parse_tracking_page(self, html, url, desc):
            return {
                "id": "O1", "order_id": "O1", "tracking_id": "DE1", "name": "Lampe",
                "status": "Zugestellt: heute", "short_status": "DELIVERED",
                "stops_away": None, "carrier": None, "tracking_url": url,
            }

    monkeypatch.setattr(amazon, "AmazonTrackingApiClient", _Client)
    monkeypatch.setattr(amazon, "load_cookie_store", lambda client, store: True)
    monkeypatch.setattr(amazon, "export_cookie_store", lambda client: None)
    monkeypatch.setattr(
        tracking, "parse_amazon_events",
        lambda html: [{"datum": delivered_at.isoformat(), "status": "Zugestellt"}],
    )
    ha_stubs.Store.files.clear()
    entry = ha_stubs.Entry()
    return amazon.AmazonAccountDataUpdateCoordinator(ha_stubs.Hass([entry]), entry, None)


def _poll(coord, times):
    async def go():
        for _ in range(times):
            await ha_stubs.poll(coord)

    asyncio.run(go())


def test_archived_parcel_is_read_once_a_day(monkeypatch):
    requests = []
    old = datetime.now(timezone.utc) - timedelta(days=3)
    coord = _coordinator(monkeypatch, old, requests)
    _poll(coord, 1)
    first = dict(coord.data["O1"])
    _poll(coord, 3)
    assert len(requests) == 1
    assert coord.data["O1"] == first and first["archived"] is True
    # a day later it is read again
    coord._settled = {k: (s, t - timedelta(hours=25)) for k, (s, t) in coord._settled.items()}
    _poll(coord, 2)
    assert len(requests) == 2


def test_fresh_delivery_is_still_read_every_time(monkeypatch):
    requests = []
    coord = _coordinator(monkeypatch, datetime.now(timezone.utc), requests)
    _poll(coord, 3)
    assert len(requests) == 3


def test_taken_out_of_the_archive_is_read_again(monkeypatch):
    requests = []
    old = datetime.now(timezone.utc) - timedelta(days=3)
    coord = _coordinator(monkeypatch, old, requests)
    _poll(coord, 2)
    coord.entry.options[const.CONF_MANUAL_ARCHIVE] = {"O1": False}
    _poll(coord, 3)
    assert len(requests) == 3  # first read, then again from the second poll on
