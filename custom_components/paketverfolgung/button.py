"""One "jetzt aktualisieren" button per entry, for own dashboards."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([RefreshButton(coordinator, entry)])


class RefreshButton(ButtonEntity):
    """Poll this entry's provider now instead of waiting for the next round.

    Goes through the coordinator's own refresh, so its debounce and the
    providers' request limits apply as for the panel's refresh.
    """

    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_refresh"
        self._attr_name = f"{entry.title} aktualisieren"

    async def async_press(self) -> None:
        await self._coordinator.async_request_refresh()
