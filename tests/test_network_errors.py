"""HA-free tests: a carrier that is slow or answers nonsense must not take the
shipments away, and must not look like news once it answers again."""
import asyncio
from datetime import timedelta

import pytest
from aiohttp import ClientConnectionError

import ha_stubs

PKG = "pv_network_under_test"
(
    coordinator, const, dhl_api, dpd_api, hermes_api, hermes_account, amazon_api,
) = ha_stubs.load(
    PKG, "coordinator", "const", "dhl_api", "dpd_tracking_api",
    "hermes_tracking_api", "hermes_account", "amazon_api",
)


def run(coro):
    return asyncio.run(coro)


class _Broken:
    """Every request ends in ``error`` (aiohttp's total timeout raises a plain
    TimeoutError, which is no ClientError)."""

    def __init__(self, error):
        self.error = error

    def _request(self, *args, **kwargs):
        return self

    get = post = put = _request

    async def __aenter__(self):
        raise self.error

    async def __aexit__(self, *exc):
        return False


class _Answer:
    status = 200

    def __init__(self, error):
        self.error = error

    def get(self, *args, **kwargs):
        return self

    async def json(self, content_type=None):
        raise self.error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


NETWORK_ERRORS = [TimeoutError(), ClientConnectionError("reset")]


@pytest.mark.parametrize("error", NETWORK_ERRORS)
def test_every_client_turns_a_network_error_into_its_own_error(error):
    session = _Broken(error)
    calls = [
        (dhl_api.DhlApiError, dhl_api.DhlApiClient(session).fetch_shipments(["A"])),
        (dpd_api.DpdTrackingApiError, dpd_api.DpdTrackingApiClient(session).fetch("A", None)),
        (hermes_api.HermesTrackingApiError, hermes_api.HermesTrackingApiClient(session).fetch("A")),
        (hermes_account.HermesAccountError, hermes_account.HermesAccountClient(session).login("u", "p")),
        (hermes_account.HermesAccountError, hermes_account.HermesAccountClient(session).fetch_shipments()),
    ]
    for expected, call in calls:
        with pytest.raises(expected) as caught:
            run(call)
        assert type(error).__name__ in str(caught.value)  # never an empty reason


@pytest.mark.parametrize("error", NETWORK_ERRORS)
def test_amazon_turns_a_network_error_into_its_own_error(error):
    async def failing(call):
        client = amazon_api.AmazonApiClient()
        await client._session.close()
        client._session = _Broken(error)
        await call(client)

    with pytest.raises(amazon_api.AmazonApiError):
        run(failing(lambda c: c.fetch_shipments()))
    with pytest.raises(amazon_api.AmazonApiError):
        run(failing(lambda c: c._load_tracking_html("https://www.amazon.de/x")))
    with pytest.raises(amazon_api.AmazonAuthError):
        run(failing(lambda c: c.login("u", "p")))


def test_dhl_maintenance_page_is_an_error():
    session = _Answer(ValueError("Expecting value"))
    with pytest.raises(dhl_api.DhlApiError):
        run(dhl_api.DhlApiClient(session).fetch_shipments(["A"]))


# --- the number list -------------------------------------------------------
def _dhl(number, status="Unterwegs", step=2):
    return {
        "id": number,
        "sendungsinfo": {},
        "sendungsdetails": {
            "sendungsverlauf": {
                "fortschritt": step,
                "kurzStatus": status,
                "events": [{"datum": "2026-12-24T10:00:00+01:00", "status": status}],
            }
        },
    }


class _Dhl:
    """Scripted answers: a list of shipments or an error per poll."""

    def __init__(self, *answers):
        self.answers = list(answers)

    async def fetch_shipments(self, numbers):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return [s for s in answer if s["id"] in numbers]


class _Unknown:
    async def fetch(self, *args):
        return None


def _number_list(dhl, numbers, hass=None):
    entry = ha_stubs.Entry(
        options={
            const.CONF_TRACKING_NUMBERS: numbers,
            const.CONF_NOTIFY_ENABLED: True,
        }
    )
    hass = hass or ha_stubs.Hass([entry])
    coord = coordinator.TrackingNumbersDataUpdateCoordinator(
        hass, entry, timedelta(minutes=15)
    )
    coord.dhl, coord.dpd, coord.hermes = dhl, _Unknown(), _Unknown()
    return hass, coord


@pytest.fixture(autouse=True)
def _empty_storage():
    ha_stubs.Store.files.clear()


def test_timeout_keeps_the_shipments_of_the_number_list():
    dhl = _Dhl([_dhl("A")], dhl_api.DhlApiError("TimeoutError()"), [_dhl("A")])
    hass, coord = _number_list(dhl, ["A"])

    async def polls():
        for _ in range(3):
            await ha_stubs.poll(coord)
            assert coord.data["A"]["status"] == "Unterwegs"
            assert coord.data["A"]["carrier"] == const.CARRIER_DHL

    run(polls())
    assert hass.reported() == []


def test_failed_first_lookup_after_a_restart_is_no_news_later():
    async def scenario():
        _, before = _number_list(_Dhl([_dhl("A")]), ["A"])
        await ha_stubs.poll(before)
        # restarted: DHL is down at first, then answers with the old status
        dhl = _Dhl(
            dhl_api.DhlApiError("down"),
            dhl_api.DhlApiError("down"),
            [_dhl("A")],
            [_dhl("A", "In Zustellung", 4)],
        )
        hass, coord = _number_list(dhl, ["A"])
        for _ in range(3):
            await ha_stubs.poll(coord)
        assert coord.data["A"]["status"] == "Unterwegs"
        assert hass.reported() == []
        await ha_stubs.poll(coord)  # a real change still is news
        assert hass.reported() == [("changed", "A", "In Zustellung")]

    run(scenario())


def test_first_data_of_a_new_number_is_still_reported():
    dhl = _Dhl([], [_dhl("A")])
    hass, coord = _number_list(dhl, ["A"])

    async def polls():
        await ha_stubs.poll(coord)
        assert coord.data["A"]["status"] == const.NO_DATA_STATUS
        await ha_stubs.poll(coord)

    run(polls())
    assert hass.reported() == [("changed", "A", "Unterwegs")]


def test_first_number_after_an_empty_list_is_reported():
    hass, coord = _number_list(_Dhl([_dhl("A")]), [])

    async def polls():
        assert await ha_stubs.poll(coord) == {}
        coord.entry.options[const.CONF_TRACKING_NUMBERS] = ["A"]
        await ha_stubs.poll(coord)

    run(polls())
    assert hass.reported() == [("detected", "A", "Unterwegs")]
