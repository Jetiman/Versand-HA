from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryState

from custom_components.paketverfolgung.const import DOMAIN, PANEL_URL_PATH

NUMBERS = {"provider": "dhl", "tracking_numbers": ["D1"]}
HERMES = {"provider": "hermes", "hermes_username": "max", "hermes_password": "old"}
NOTIFY = {"enabled": True, "targets": ["phone"], "short_name": True}
PARCEL = {
    "id": "D1",
    "sendungsinfo": {"sendungsname": "Shop"},
    "sendungsdetails": {
        "sendungsverlauf": {
            "kurzStatus": "Unterwegs",
            "fortschritt": 2,
            "events": [{"datum": "2026-12-24T08:00:00+01:00", "status": "Unterwegs"}],
        }
    },
}
LISTED = {"id": "H1", "description": "", "sender": "Shop", "status": "unterwegs", "group": "transit"}


def _parcel(hass, number):
    return next(
        s for s in hass.states.async_all("sensor") if s.attributes.get("tracking_id") == number
    )


async def test_timeout_keeps_the_sensors(hass, carriers, add_entry):
    carriers.dhl = [PARCEL]
    entry = await add_entry(NUMBERS)
    assert _parcel(hass, "D1").state == "Unterwegs"
    carriers.dhl = TimeoutError()
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()
    assert _parcel(hass, "D1").state == "Unterwegs"


async def test_options_dialog_keeps_the_notifications(hass, carriers, add_entry):
    entry = await add_entry(NUMBERS)
    await hass.services.async_call(DOMAIN, "set_notifications", NOTIFY, blocking=True)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        form["flow_id"],
        {"tracking_numbers": ["D1"], "default_postcode": "", "update_interval_minutes": 20},
    )
    await hass.async_block_till_done()
    assert entry.options["notify_enabled"] is True
    assert entry.options["notify_targets"] == ["phone"]


async def test_switching_notifications_off_keeps_the_targets(hass, carriers, add_entry):
    entry = await add_entry(NUMBERS)
    await hass.services.async_call(DOMAIN, "set_notifications", NOTIFY, blocking=True)
    await hass.services.async_call(DOMAIN, "set_notifications", {"enabled": False}, blocking=True)
    assert entry.options["notify_enabled"] is False
    assert entry.options["notify_targets"] == ["phone"]
    assert entry.options["notify_short_name"] is True


async def test_signing_in_again(hass, carriers, add_entry):
    entry = await add_entry(HERMES)
    carriers.password = "new"
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "hermes_reauth"
    done = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"hermes_password": "new"}
    )
    await hass.async_block_till_done()
    assert done["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert hass.data[DOMAIN][entry.entry_id].last_update_success


async def test_removing_entries_cleans_up(hass, hass_storage, carriers, add_entry):
    hass.data[frontend.DATA_PANELS] = {PANEL_URL_PATH: object()}
    carriers.dhl, carriers.hermes = [PARCEL], [LISTED]
    numbers = await add_entry(NUMBERS)
    # "keep vanished": its file is written with a delay
    hermes = await add_entry(HERMES, {"keep_vanished": True})
    await hass.services.async_call(
        DOMAIN, "archive_now", {"tracking_number": "D1"}, blocking=True
    )
    await hass.async_block_till_done()

    def files(entry):
        return [k for k in hass_storage if k.endswith(entry.entry_id)]

    assert files(numbers)
    await hass.config_entries.async_remove(numbers.entry_id)
    await hass.async_block_till_done()
    assert files(numbers) == [] and PANEL_URL_PATH in hass.data[frontend.DATA_PANELS]

    await hass.config_entries.async_reload(hermes.entry_id)
    await hass.async_block_till_done()
    assert files(hermes)  # written at the reload, not 30 seconds later
    await hass.config_entries.async_remove(hermes.entry_id)
    await hass.async_block_till_done()
    assert files(hermes) == []
    assert PANEL_URL_PATH not in hass.data[frontend.DATA_PANELS]


async def test_summary_counts_an_entry_as_soon_as_it_is_set_up(hass, carriers, add_entry):
    await add_entry(NUMBERS)  # owns the summary sensor
    carriers.hermes = [{**LISTED, "status": "In Zustellung", "group": "out_for_delivery"}]
    await add_entry(HERMES)

    summary = hass.states.get("sensor.in_zustellung")
    assert summary.state == "1"
    assert summary.attributes["carriers"] == "HERMES"
