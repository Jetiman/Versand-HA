"""HA-free tests: saving the number list keeps the settings made elsewhere, and
a new entry takes over the notification settings."""
import asyncio

import ha_stubs

PKG = "pv_options_under_test"
config_flow, const = ha_stubs.load(PKG, "config_flow", "const")

NOTIFY = {
    const.CONF_NOTIFY_ENABLED: True,
    const.CONF_NOTIFY_TARGETS: ["mobile_app_x"],
    const.CONF_NOTIFY_ON_NEW: False,
    const.CONF_NOTIFY_OUT_FOR_DELIVERY_ONLY: True,
    const.CONF_NOTIFY_SHORT_NAME: True,
}


def _save_number_list(entry, numbers):
    flow = config_flow.PaketverfolgungOptionsFlow(entry)
    flow.hass = ha_stubs.Hass([entry])
    result = asyncio.run(
        flow.async_step_dhl_options(
            {
                const.CONF_TRACKING_NUMBERS: numbers,
                const.CONF_DEFAULT_POSTCODE: " 12345 ",
                const.CONF_UPDATE_INTERVAL: 30,
            }
        )
    )
    return result["data"]


def test_saving_the_number_list_keeps_the_other_settings():
    entry = ha_stubs.Entry(
        options={
            **NOTIFY,
            const.CONF_KEEP_VANISHED: True,
            const.CONF_TRACKING_NUMBERS: ["A", "B"],
            const.CONF_NAMES: {"A": "Buch", "B": "Lampe"},
            const.CONF_MANUAL_ARCHIVE: {"A": True, "B": True},
        }
    )
    saved = _save_number_list(entry, ["A", "C"])
    assert {k: saved[k] for k in NOTIFY} == NOTIFY
    assert saved[const.CONF_KEEP_VANISHED] is True
    assert saved[const.CONF_TRACKING_NUMBERS] == ["A", "C"]
    assert saved[const.CONF_DEFAULT_POSTCODE] == "12345"
    assert saved[const.CONF_UPDATE_INTERVAL] == 30
    # what belongs to a removed number goes with it
    assert saved[const.CONF_NAMES] == {"A": "Buch"}
    assert saved[const.CONF_MANUAL_ARCHIVE] == {"A": True}


def test_new_entry_takes_over_the_notification_settings():
    init = ha_stubs.load_init(PKG)
    old = ha_stubs.Entry(
        "old", options={**NOTIFY, const.CONF_NAMES: {"A": "Buch"}}
    )
    new = ha_stubs.Entry("new", options={const.CONF_UPDATE_INTERVAL: 5})
    init._adopt_notifications(ha_stubs.Hass([new, old]), new)
    assert new.options == {const.CONF_UPDATE_INTERVAL: 5, **NOTIFY}


def test_own_notification_settings_are_left_alone():
    init = ha_stubs.load_init(PKG)
    other = ha_stubs.Entry("other", options=NOTIFY)
    off = ha_stubs.Entry("off", options={const.CONF_NOTIFY_ENABLED: False})
    init._adopt_notifications(ha_stubs.Hass([other, off]), off)
    assert off.options == {const.CONF_NOTIFY_ENABLED: False}


def test_nothing_to_take_over():
    init = ha_stubs.load_init(PKG)
    first = ha_stubs.Entry("first")
    init._adopt_notifications(ha_stubs.Hass([first]), first)
    assert first.options == {}
