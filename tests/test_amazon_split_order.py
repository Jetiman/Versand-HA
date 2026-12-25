"""HA-free tests for Amazon orders split into several packages: every package
gets its own entity (also before it has a tracking number), with the product
names from its own tracking page, and keeps that entity once it ships."""
import ast
import asyncio
import importlib
import json
import sys
import types
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "paketverfolgung"
PKG = "pv_amazon_split_under_test"

pkg = types.ModuleType(PKG)
pkg.__path__ = [str(PKG_DIR)]
sys.modules[PKG] = pkg
api = importlib.import_module(f"{PKG}.amazon_api")

ORDER = "302-1234567-7654321"
TRACK = "https://www.amazon.de/progress-tracker/package/?orderId={order}&shipmentId={sid}&packageIndex=0&itemId={item}"


def _load_bind():
    src = (PKG_DIR / "amazon_coordinator.py").read_text()
    nodes = [
        n
        for n in ast.parse(src).body
        if isinstance(n, ast.FunctionDef) and n.name == "bind_package_keys"
    ]
    ns: dict = {}
    exec(compile(ast.Module(nodes, []), "amazon_coordinator", "exec"), ns)
    return ns["bind_package_keys"]


bind = _load_bind()


def _tracking_page(products, promise, tracking=None, in_package=True):
    state = {"promise": {"promiseMessage": promise}, "shortStatus": "ORDER_PLACED"}
    imgs = "".join(f'<img class="asin-image" alt="{p}">' for p in products)
    box = f'<div id="ordersInPackage-container">{imgs}</div>' if in_package else imgs
    code = (
        f'<div class="pt-delivery-card-trackingId">Trackingnummer {tracking}</div>'
        if tracking
        else ""
    )
    return f"""<html><body>
    <script type="a-state" data-a-state='{{"key":"page-state"}}'>{json.dumps(state)}</script>
    {code}{box}
    <div class="a-carousel"><img class="asin-image" alt="Empfehlung"></div>
    </body></html>"""


def _url(sid, item):
    return TRACK.format(order=ORDER, sid=sid, item=item)


def test_unshipped_package_is_kept_with_its_own_name():
    shipment = api.AmazonApiClient._parse_tracking_page(
        None,
        _tracking_page(["T-Shirt blau"], "Ankunft Freitag"),
        _url("Gfri", "i3"),
        "T-Shirt schwarz",
    )
    assert shipment["tracking_id"] is None
    assert shipment["package_ref"] == "Gfri:0"
    assert shipment["name"] == "T-Shirt blau"
    assert shipment["status"] == "Ankunft Freitag"
    assert shipment["order_id"] == ORDER


def test_page_without_any_package_reference_is_still_skipped():
    url = f"https://www.amazon.de/progress-tracker/package/?orderId={ORDER}"
    page = _tracking_page(["X"], "Ankunft Freitag")
    assert api.AmazonApiClient._parse_tracking_page(None, page, url, "") is None


def test_items_of_the_package_win_over_other_product_images():
    page = _tracking_page(["T-Shirt weiß"], "Ankunft morgen", tracking="DE111222333")
    shipment = api.AmazonApiClient._parse_tracking_page(None, page, _url("Gw", "i2"), "")
    assert shipment["name"] == "T-Shirt weiß"
    assert shipment["tracking_id"] == "DE111222333"


def test_without_product_names_the_card_title_is_used():
    page = _tracking_page([], "Ankunft morgen", tracking="DE111222333")
    shipment = api.AmazonApiClient._parse_tracking_page(
        None, page, _url("Gw", "i2"), "Karte"
    )
    assert shipment["name"] == "Karte"


def test_item_id_identifies_a_package_without_shipment_id():
    url = f"https://www.amazon.de/progress-tracker/package/?orderId={ORDER}&itemId=abc"
    page = _tracking_page(["Y"], "Ankunft Freitag")
    shipment = api.AmazonApiClient._parse_tracking_page(None, page, url, "")
    assert shipment["package_ref"] == "item:abc"


class _Response:
    status = 200

    def __init__(self, html, url):
        self._html, self.url = html, url

    async def text(self):
        return self._html

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, **kwargs):
        return _Response(self.pages[url], url)

    async def close(self):
        pass


def _fetch(pages):
    async def run():
        client = api.AmazonApiClient()
        await client._session.close()
        client._session = _Session(pages)
        shipments, _ = await client.fetch_shipments()
        return shipments

    return asyncio.run(run())


def test_split_order_lists_every_package_with_its_own_product():
    links = [_url("Gb", "i1"), _url("Gw", "i2"), _url("Gfri", "i3")]
    card = "".join(f'<a href="{u}">Lieferung verfolgen</a>' for u in links)
    orders = f"""<html><body><div class="order-card js-order-card" data-order-id="{ORDER}">
    <a class="yohtmlc-product-title">T-Shirt blau</a>{card}</div></body></html>"""
    pages = {
        api.AMAZON_ORDERS_URL: orders,
        links[0]: _tracking_page(["T-Shirt schwarz"], "Ankunft morgen", "DE100000001"),
        links[1]: _tracking_page(["T-Shirt weiß"], "Ankunft morgen", "DE100000002"),
        links[2]: _tracking_page(["T-Shirt blau"], "Ankunft Freitag"),
    }
    shipments = _fetch(pages)
    names = {s["name"]: s for s in shipments}
    assert set(names) == {"T-Shirt schwarz", "T-Shirt weiß", "T-Shirt blau"}
    assert names["T-Shirt blau"]["tracking_id"] is None
    assert "Freitag" in names["T-Shirt blau"]["status"]

    keys: dict = {}
    bind(keys, shipments)
    assert len({s["id"] for s in shipments}) == 3


def test_package_keeps_its_key_when_the_tracking_number_arrives():
    keys: dict = {}
    first = [
        {"order_id": ORDER, "tracking_id": "DE1", "package_ref": "Ga:0"},
        {"order_id": ORDER, "tracking_id": None, "package_ref": "Gb:0"},
    ]
    assert bind(keys, first)
    later_key = first[1]["id"]
    assert later_key == f"{ORDER}_2"

    shipped = [
        {"order_id": ORDER, "tracking_id": "DE2", "package_ref": "Gb:0"},
        {"order_id": ORDER, "tracking_id": "DE1", "package_ref": "Ga:0"},
    ]
    bind(keys, shipped)
    assert shipped[0]["id"] == later_key
    assert shipped[1]["id"] == ORDER


def test_existing_tracking_binding_is_kept_after_the_update():
    keys = {f"{ORDER}|DE1": f"{ORDER}_2", f"{ORDER}|DE2": ORDER}
    shipments = [
        {"order_id": ORDER, "tracking_id": "DE1", "package_ref": "Ga:0"},
        {"order_id": ORDER, "tracking_id": "DE2", "package_ref": "Gb:0"},
        {"order_id": ORDER, "tracking_id": None, "package_ref": "Gc:0"},
    ]
    assert bind(keys, shipments)
    assert [s["id"] for s in shipments] == [f"{ORDER}_2", ORDER, f"{ORDER}_3"]
    assert keys[f"{ORDER}|ref:Ga:0"] == f"{ORDER}_2"


def test_recommendations_are_not_taken_as_the_product():
    page = _tracking_page(["T-Shirt weiß"], "Ankunft morgen", "DE111222333", in_package=False)
    shipment = api.AmazonApiClient._parse_tracking_page(None, page, _url("Gw", "i2"), "")
    assert shipment["name"] == "T-Shirt weiß"


def _promise_card_page(products, tracking="DE111222333"):
    state = {"promise": {"promiseMessage": "Ankunft morgen"}}
    imgs = "".join(
        f'<a href="/dp/{p}"><img class="asin-image" alt="{p}"></a>'
        if p.isalnum() and p.isupper()
        else f'<img class="asin-image" alt="{p}">'
        for p in products
    )
    return f"""<html><body>
    <script type="a-state" data-a-state='{{"key":"page-state"}}'>{json.dumps(state)}</script>
    <div class="pt-delivery-card-trackingId">Trackingnummer {tracking}</div>
    <div id="ordersInPackage-container"></div>
    <div id="promise-card-asin-image-carousel" class="a-carousel">{imgs}</div>
    <div class="a-carousel"><img class="asin-image" alt="Empfehlung"></div>
    </body></html>"""


def test_empty_package_box_falls_back_to_the_promise_card():
    page = _promise_card_page(["T-Shirt schwarz"])
    shipment = api.AmazonApiClient._parse_tracking_page(None, page, _url("Gb", "i1"), "")
    assert shipment["name"] == "T-Shirt schwarz"


def test_raw_asin_label_is_not_a_product_name():
    page = _promise_card_page(["B0ABCDEF12", "T-Shirt schwarz"])
    shipment = api.AmazonApiClient._parse_tracking_page(None, page, _url("Gb", "i1"), "")
    assert shipment["name"] == "T-Shirt schwarz"


def test_split_order_never_borrows_the_card_title():
    links = [_url("Gb", "i1"), _url("Gw", "i2")]
    card = "".join(f'<a href="{u}">Lieferung verfolgen</a>' for u in links)
    orders = f"""<html><body><div class="order-card js-order-card" data-order-id="{ORDER}">
    <a class="yohtmlc-product-title">T-Shirt blau</a>{card}</div></body></html>"""
    pages = {
        api.AMAZON_ORDERS_URL: orders,
        links[0]: _promise_card_page(["T-Shirt schwarz"], "DE100000001"),
        links[1]: _tracking_page([], "Ankunft morgen", "DE100000002"),
    }
    names = sorted(s["name"] for s in _fetch(pages))
    assert names == sorted(["T-Shirt schwarz", ORDER])
