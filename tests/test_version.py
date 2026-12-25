"""HA-free tests: the version shown and used for the panel's cache comes from
manifest.json, the only place a release changes."""
import asyncio
import json
import types
from unittest.mock import AsyncMock

import ha_stubs

PKG = "pv_version_under_test"
sensor, const = ha_stubs.load(PKG, "sensor", "const")
VERSION = json.loads((ha_stubs.PKG_DIR / "manifest.json").read_text())["version"]


def _integration(*args):
    return types.SimpleNamespace(version=VERSION)


def test_no_second_version_in_the_code():
    for name in ("INTEGRATION_VERSION", "INTEGRATION_COMMIT", "PANEL_VERSION"):
        assert not hasattr(const, name)


def test_panel_address_carries_the_version(monkeypatch):
    init = ha_stubs.load_init(PKG)
    register = AsyncMock()
    monkeypatch.setattr(init, "async_get_integration", AsyncMock(side_effect=_integration))
    monkeypatch.setattr(init.panel_custom, "async_register_panel", register)
    hass = ha_stubs.Hass()
    hass.data[const.DOMAIN] = {init._STATIC_PATH_KEY: True}
    asyncio.run(init._async_register_panel(hass))
    assert register.await_args.kwargs["module_url"].endswith(f".js?v={VERSION}")


def test_sensor_shows_the_version(monkeypatch):
    monkeypatch.setattr(sensor, "async_get_loaded_integration", _integration)
    entity = object.__new__(sensor.CombinedOutForDeliveryTodaySensor)
    entity.hass = ha_stubs.Hass()
    entity.hass.data[const.DOMAIN] = {}
    assert entity.extra_state_attributes["integration_version"] == VERSION
