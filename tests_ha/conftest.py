"""Tests against a real Home Assistant core, with simulated carriers."""
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.paketverfolgung as integration
from custom_components.paketverfolgung import coordinator, hermes_account, hermes_coordinator
from custom_components.paketverfolgung.const import DOMAIN


@pytest.fixture(name="mock_bluetooth_adapters")
def _no_bluetooth():
    yield


@pytest.fixture(autouse=True)
def _environment(enable_custom_integrations, hass):
    hass.config.components.update({"http", "panel_custom"})
    with patch.object(integration, "_async_register_panel", AsyncMock()):
        yield


class Carriers:
    """What the simulated carriers answer; an exception is raised."""

    def __init__(self):
        self.dhl, self.hermes, self.password = [], [], "old"

    @staticmethod
    def _answer(value):
        if isinstance(value, Exception):
            raise value
        return [dict(v) for v in value]


@pytest.fixture
def carriers():
    state = Carriers()

    class _Response:
        status = 200

        async def __aenter__(self):
            if isinstance(state.dhl, Exception):
                raise state.dhl
            return self

        async def __aexit__(self, *exc):
            return False

        async def json(self, content_type=None):
            return {"sendungen": state.dhl}

    class _Session:
        def get(self, *args, **kwargs):
            return _Response()

    async def login(self, username, password):
        if password != state.password:
            raise hermes_account.HermesAuthError("rejected")
        self.signed_in = password

    async def shipments(self):
        if getattr(self, "signed_in", None) != state.password:
            raise hermes_account.HermesAuthError("expired")
        return state._answer(state.hermes)

    async def nothing(self, *args):
        return None

    client = hermes_account.HermesAccountClient
    with (
        patch.object(coordinator, "async_get_clientsession", lambda hass: _Session()),
        patch.object(coordinator.DpdTrackingApiClient, "fetch", nothing),
        patch.object(hermes_coordinator.HermesTrackingApiClient, "fetch", nothing),
        patch.object(client, "login", login),
        patch.object(client, "fetch_shipments", shipments),
    ):
        yield state


@pytest.fixture
def add_entry(hass):
    async def add(data, options=None):
        entry = MockConfigEntry(domain=DOMAIN, data=data, options=options or {})
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return add
