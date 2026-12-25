"""HA-free tests: an error or robot-check page from Amazon is not an account
without orders - the known shipments stay and nothing is reported as new."""
import asyncio
from datetime import timedelta

import pytest

import ha_stubs

PKG = "pv_amazon_blocked_under_test"
api, amazon, const = ha_stubs.load(PKG, "amazon_api", "amazon_coordinator", "const")

CAPTCHA = "<html><form action='/errors/validateCaptcha'>captcha</form></html>"
EMPTY = "<html><body>Du hast noch keine Bestellungen aufgegeben.</body></html>"
ORDERS = (
    "<html><body><div class='order-card' data-order-id='302-1234567-7654321'>"
    "<a class='yohtmlc-product-title'>Lampe</a></div></body></html>"
)


class _Response:
    def __init__(self, status, html, url):
        self.status, self._html, self.url = status, html, url

    async def text(self):
        return self._html

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, status, html):
        self.status, self.html = status, html

    def get(self, url, **kwargs):
        return _Response(self.status, self.html, url)


def _with_page(status, html, call):
    async def go():
        client = api.AmazonApiClient()
        await client._session.close()
        client._session = _Session(status, html)
        return await call(client)

    return asyncio.run(go())


@pytest.mark.parametrize(
    ("status", "html"), [(503, EMPTY), (429, EMPTY), (500, ORDERS), (200, CAPTCHA)]
)
def test_blocked_order_page_is_an_error(status, html):
    with pytest.raises(api.AmazonBlockedError):
        _with_page(status, html, lambda c: c.fetch_shipments())


@pytest.mark.parametrize(("status", "html"), [(503, ""), (200, CAPTCHA)])
def test_blocked_tracking_page_is_an_error(status, html):
    with pytest.raises(api.AmazonBlockedError):
        _with_page(status, html, lambda c: c._load_tracking_html("https://www.amazon.de/x"))


def test_real_pages_are_read_as_before():
    shipments, _ = _with_page(200, EMPTY, lambda c: c.fetch_shipments())
    assert shipments == []
    # a page with orders is no robot check, whatever words it contains
    page = ORDERS.replace("Lampe", "Captcha - Das Buch")
    shipments, _ = _with_page(200, page, lambda c: c.fetch_shipments())
    assert [s["name"] for s in shipments] == ["Captcha - Das Buch"]


# --- the coordinator -------------------------------------------------------
def _shipment(sid):
    return {
        "id": sid, "provider": "amazon", "order_id": sid, "name": sid,
        "status": "Unterwegs", "tracking_id": None, "carrier": None,
        "tracking_url": None, "short_status": None, "events": [],
    }


def _coordinator(monkeypatch, answers):
    class _Client:
        def __init__(self, **kwargs):
            pass

        async def fetch_shipments(self):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer, {}

        async def close(self):
            pass

    monkeypatch.setattr(amazon, "AmazonTrackingApiClient", _Client)
    monkeypatch.setattr(amazon, "load_cookie_store", lambda client, store: True)
    monkeypatch.setattr(amazon, "export_cookie_store", lambda client: None)
    ha_stubs.Store.files.clear()
    entry = ha_stubs.Entry(
        options={const.CONF_NOTIFY_ENABLED: True, const.CONF_UPDATE_INTERVAL: 15}
    )
    hass = ha_stubs.Hass([entry])
    return hass, amazon.AmazonAccountDataUpdateCoordinator(
        hass, entry, timedelta(minutes=15)
    )


@pytest.mark.parametrize(
    "error", [api.AmazonBlockedError("CAPTCHA"), api.AmazonApiError("timeout")]
)
def test_known_shipments_survive_and_are_not_new_again(monkeypatch, error):
    hass, coord = _coordinator(
        monkeypatch, [[_shipment("O1")], error, [_shipment("O1")]]
    )

    async def polls():
        first = await ha_stubs.poll(coord)
        assert await ha_stubs.poll(coord) is first
        await ha_stubs.poll(coord)

    asyncio.run(polls())
    assert list(coord.data) == ["O1"] and hass.reported() == []


def test_first_poll_without_anything_to_show_fails(monkeypatch):
    _, coord = _coordinator(monkeypatch, [api.AmazonBlockedError("CAPTCHA")])
    with pytest.raises(ha_stubs.UpdateFailed):
        asyncio.run(ha_stubs.poll(coord))


def test_block_ends_the_one_minute_polling(monkeypatch):
    _, coord = _coordinator(monkeypatch, [api.AmazonBlockedError("503")])
    coord.data = {"O1": {"id": "O1"}}
    coord.update_interval = timedelta(minutes=1)
    asyncio.run(ha_stubs.poll(coord))
    assert coord.update_interval == timedelta(minutes=15)


def test_a_slow_answer_does_not_end_it(monkeypatch):
    _, coord = _coordinator(monkeypatch, [api.AmazonApiError("timeout")])
    coord.data = {"O1": {"id": "O1"}}
    coord.update_interval = timedelta(minutes=1)
    asyncio.run(ha_stubs.poll(coord))
    assert coord.update_interval == timedelta(minutes=1)
