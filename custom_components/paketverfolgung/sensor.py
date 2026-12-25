"""Sensor platform for Paketverfolgung.

One sensor entity per tracked shipment/parcel (from either coordinator -
they share the same normalized shape), plus a single provider-wide
"In Zustellung" summary sensor. Entities appear and disappear as
shipments enter and leave the coordinators' data.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.loader import async_get_loaded_integration
from homeassistant.util import dt as dt_util, slugify

from .amazon_coordinator import AmazonAccountDataUpdateCoordinator
from .hermes_coordinator import HermesAccountDataUpdateCoordinator
from .picnic_coordinator import PicnicAccountDataUpdateCoordinator
from .const import (
    CONF_DHL_AUTO_DISCOVERY,
    CONF_KEEP_VANISHED,
    CONF_NOTIFY_ENABLED,
    CONF_NOTIFY_ON_NEW,
    CONF_NOTIFY_ON_STATUS_CHANGE,
    CONF_NOTIFY_OUT_FOR_DELIVERY_ONLY,
    CONF_NOTIFY_SHORT_NAME,
    CONF_NOTIFY_TARGETS,
    CONF_PROVIDER,
    DEFAULT_ICON,
    DEFAULT_STATUS,
    DOMAIN,
    GROUP_ICONS,
    GROUP_OUT_FOR_DELIVERY,
    PROVIDER_NUMBERS,
    SIGNAL_COORDINATOR_UPDATED,
)
from .coordinator import (
    DhlAccountDataUpdateCoordinator,
    DpdAccountDataUpdateCoordinator,
    TrackingNumbersDataUpdateCoordinator,
)
from .owner import singleton_owner_id as _singleton_owner_id
from .tracking_util import is_return

_SHIPMENT_COORDINATORS = (
    TrackingNumbersDataUpdateCoordinator,
    DpdAccountDataUpdateCoordinator,
    AmazonAccountDataUpdateCoordinator,
    HermesAccountDataUpdateCoordinator,
    PicnicAccountDataUpdateCoordinator,
)

_DELIVERY_TODAY_UID = f"{DOMAIN}_out_for_delivery_today"
_NEXT_REFRESH_UID = f"{DOMAIN}_next_refresh"
_CANONICAL_UIDS = {_DELIVERY_TODAY_UID, _NEXT_REFRESH_UID}

# A shipment sensor whose shipment has been missing from the provider's data
# for this long loses its registry entry as well (see ``_expire_missing``). A
# provider that only hiccups for a moment (Amazon sometimes returns an
# incomplete order list) must not cost anyone their entities.
STALE_ENTITY_GRACE = timedelta(hours=3)
# unique-id suffixes of this entry's sensors that are not shipments
_NON_SHIPMENT_IDS = {
    "dhl_account_status",
    "out_for_delivery_today",
    "next_refresh",
    "last_refresh",
}


def _cleanup_singletons(hass: HomeAssistant, owner_id: str) -> None:
    """Drop stale summary-sensor registry entries (old per-entry unique
    ids, or a canonical one stuck on the wrong entry) so the freshly
    added ones reclaim the plain `sensor.heute_in_zustellung` /
    `sensor.naechste_aktualisierung` ids."""
    registry = er.async_get(hass)
    legacy = {
        f"{entry.entry_id}_out_for_delivery_today"
        for entry in hass.config_entries.async_entries(DOMAIN)
    }
    for entity in list(registry.entities.values()):
        if entity.platform != DOMAIN or entity.domain != "sensor":
            continue
        uid = entity.unique_id
        if uid in legacy or (
            uid in _CANONICAL_UIDS and entity.config_entry_id != owner_id
        ):
            registry.async_remove(entity.entity_id)

    # Reclaim the plain entity_id if a "_2"/"_3" suffixed leftover still
    # holds a canonical unique id.
    for uid in _CANONICAL_UIDS:
        eid = registry.async_get_entity_id("sensor", DOMAIN, uid)
        if not eid:
            continue
        base = re.sub(r"_\d+$", "", eid)
        if base != eid and registry.async_get(base) is None:
            registry.async_update_entity(eid, new_entity_id=base)


def _amazon_entity_id(item_id: str) -> str:
    """Canonical entity id for an Amazon shipment: sensor.amazon_<order-number>."""
    return f"sensor.amazon_{slugify(item_id)}"


def _picnic_entity_id(item_id: str) -> str:
    """Stable entity id for a Picnic delivery: sensor.picnic_<delivery-id>.

    The delivery's name carries the article count, which can still change, so
    it must not decide the entity id."""
    return f"sensor.picnic_{slugify(item_id)}"


def _migrate_amazon_entity_ids(hass: HomeAssistant, entry_id: str, coordinator) -> None:
    """Give live Amazon entities the stable ``sensor.amazon_<order-number>``
    id, and drop leftover registry entries from builds that keyed Amazon
    shipments by the carrier tracking number (order numbers contain dashes,
    tracking numbers don't)."""
    registry = er.async_get(hass)
    live = set(coordinator.data or {})
    prefix = f"{entry_id}_"
    for entity in list(registry.entities.values()):
        if entity.platform != DOMAIN or entity.domain != "sensor":
            continue
        if not entity.unique_id.startswith(prefix):
            continue
        item_id = entity.unique_id[len(prefix):]
        if item_id in _NON_SHIPMENT_IDS:
            continue
        if item_id in live:
            desired = _amazon_entity_id(item_id)
            if entity.entity_id != desired and registry.async_get(desired) is None:
                registry.async_update_entity(entity.entity_id, new_entity_id=desired)
        elif entity.entity_id.startswith("sensor.amazon_") and "-" not in item_id:
            registry.async_remove(entity.entity_id)


def _shipment_item_id(entry_id: str, entity) -> str | None:
    """The shipment id behind a registry entry of this entry, or None if the
    entry is not a shipment sensor (status/summary sensors, other domains)."""
    prefix = f"{entry_id}_"
    uid = entity.unique_id
    if entity.domain != "sensor" or not uid.startswith(prefix):
        return None
    item_id = uid[len(prefix):]
    return None if item_id in _NON_SHIPMENT_IDS else item_id


def _drop_stale_shipment_entities(
    hass: HomeAssistant, entry: ConfigEntry, coordinator
) -> None:
    """Remove registry entries of shipments the DHL account no longer lists.

    DHL drops a shipment from the account list once it is archived in the DHL
    app. Its sensor then has nothing to show; without this it would stay
    behind as a "restored" / unavailable entity after every restart. Only the
    dedicated DHL-account entry does this, and only after a successful poll,
    so a DHL hiccup never deletes live shipments.
    """
    if not isinstance(coordinator, DhlAccountDataUpdateCoordinator):
        return
    if not coordinator.last_update_success or not isinstance(coordinator.data, dict):
        return
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        item_id = _shipment_item_id(entry.entry_id, entity)
        if item_id is not None and item_id not in coordinator.data:
            registry.async_remove(entity.entity_id)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    _drop_stale_shipment_entities(hass, entry, coordinator)
    if isinstance(coordinator, AmazonAccountDataUpdateCoordinator):
        _migrate_amazon_entity_ids(hass, entry.entry_id, coordinator)
    _setup_dynamic_entities(entry, coordinator, async_add_entities)
    async_add_entities([LastRefreshSensor(coordinator, entry)])

    # Diagnostic read-out of the DHL-account auto-discovery - only where it
    # is in use (a "DHL-Konto" entry, or the number list with the switch on).
    # Otherwise it would sit at "Aus" forever, so a leftover one is removed.
    status_uid = f"{entry.entry_id}_dhl_account_status"
    if isinstance(coordinator, DhlAccountDataUpdateCoordinator) or (
        isinstance(coordinator, TrackingNumbersDataUpdateCoordinator)
        and coordinator._config(CONF_DHL_AUTO_DISCOVERY)
    ):
        async_add_entities([DhlAccountStatusSensor(coordinator, entry.entry_id)])
    else:
        registry = er.async_get(hass)
        stale = registry.async_get_entity_id("sensor", DOMAIN, status_uid)
        if stale:
            registry.async_remove(stale)

    # The combined summary sensors span every provider; exactly one entry
    # owns them.
    if entry.entry_id == _singleton_owner_id(hass):
        _cleanup_singletons(hass, entry.entry_id)
        async_add_entities(
            [CombinedOutForDeliveryTodaySensor(hass), NextRefreshSensor(hass)]
        )


def _remove_registry_entry(hass: HomeAssistant, entry: ConfigEntry, item_id: str) -> bool:
    """Remove the registry entry (and with it the entity) of one shipment."""
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{item_id}"
    )
    if not entity_id:
        return False
    registry.async_remove(entity_id)
    return True


def _forget_stale_entity(coordinator, entry: ConfigEntry, item_id: str) -> bool:
    """DHL account only: a shipment that left the list also leaves the registry
    at once (see ``_drop_stale_shipment_entities``), not just the state machine.
    Returns True if the registry entry (and with it the entity) was removed."""
    if not isinstance(coordinator, DhlAccountDataUpdateCoordinator):
        return False
    if not coordinator.last_update_success:
        return False
    return _remove_registry_entry(coordinator.hass, entry, item_id)


def _expire_missing(
    coordinator, entry: ConfigEntry, missing_since: dict[str, datetime], now: datetime
) -> None:
    """Drop the registry entries of shipments that have been missing for
    ``STALE_ENTITY_GRACE`` - only judged after a successful poll."""
    if not coordinator.last_update_success or not isinstance(coordinator.data, dict):
        return
    for item_id, since in list(missing_since.items()):
        if now - since >= STALE_ENTITY_GRACE:
            _remove_registry_entry(coordinator.hass, entry, item_id)
            del missing_since[item_id]


def _setup_dynamic_entities(
    entry: ConfigEntry, coordinator, async_add_entities: AddEntitiesCallback
) -> None:
    """Add one entity per item key in coordinator.data, kept in sync."""
    known_ids: set[str] = set()
    entities: dict[str, ShipmentSensor] = {}
    # shipment id -> since when it has been missing from the provider's data.
    # Everything but the DHL account (which drops entries at once, see
    # ``_forget_stale_entity``) waits ``STALE_ENTITY_GRACE`` before the
    # registry entry goes: leftovers from before a restart start counting
    # now, shipments that vanish while running from that moment on.
    graceful = not isinstance(coordinator, DhlAccountDataUpdateCoordinator)
    missing_since: dict[str, datetime] = {}
    if graceful:
        now = dt_util.utcnow()
        registry = er.async_get(coordinator.hass)
        data = coordinator.data or {}
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            item_id = _shipment_item_id(entry.entry_id, entity)
            if item_id is not None and item_id not in data:
                missing_since[item_id] = now

    @callback
    def _sync_entities() -> None:
        current_ids = set(coordinator.data or {})

        new_ids = current_ids - known_ids
        if new_ids:
            new_entities = [
                ShipmentSensor(coordinator, entry.entry_id, item_id)
                for item_id in new_ids
            ]
            for entity in new_entities:
                entities[entity.item_id] = entity
            known_ids.update(new_ids)
            async_add_entities(new_entities)

        removed_ids = known_ids - current_ids
        for item_id in removed_ids:
            entity = entities.pop(item_id, None)
            known_ids.discard(item_id)
            if entity is not None and not _forget_stale_entity(
                coordinator, entry, item_id
            ):
                coordinator.hass.async_create_task(entity.async_remove())

        if graceful:
            now = dt_util.utcnow()
            for item_id in removed_ids:
                missing_since.setdefault(item_id, now)
            for item_id in current_ids:
                missing_since.pop(item_id, None)  # it is back
            _expire_missing(coordinator, entry, missing_since, now)

    entry.async_on_unload(coordinator.async_add_listener(_sync_entities))
    _sync_entities()


class ShipmentSensor(CoordinatorEntity, SensorEntity):
    """A single tracked shipment/parcel (carrier-agnostic)."""

    _attr_has_entity_name = True
    # The van position changes every minute, and "events" repeats the whole
    # history with every change: keep both out of the recorder's database.
    _unrecorded_attributes = frozenset({"vehicle", "events"})

    def __init__(self, coordinator, entry_id: str, item_id: str) -> None:
        super().__init__(coordinator)
        self.item_id = item_id
        self._attr_unique_id = f"{entry_id}_{item_id}"
        # Amazon's shipment "name" is the product title; suggest a stable
        # entity_id up front. The registry stays authoritative and keeps an
        # existing id for the same unique_id.
        if isinstance(coordinator, AmazonAccountDataUpdateCoordinator):
            self.entity_id = _amazon_entity_id(item_id)
        elif isinstance(coordinator, PicnicAccountDataUpdateCoordinator):
            self.entity_id = _picnic_entity_id(item_id)

    @property
    def _shipment(self) -> dict:
        return (self.coordinator.data or {}).get(self.item_id, {})

    @property
    def available(self) -> bool:
        return super().available and self.item_id in (self.coordinator.data or {})

    @property
    def name(self) -> str:
        return self._shipment.get("name") or self.item_id

    @property
    def native_value(self) -> str:
        return self._shipment.get("status") or DEFAULT_STATUS

    @property
    def icon(self) -> str:
        return GROUP_ICONS.get(self._shipment.get("group"), DEFAULT_ICON)

    @property
    def extra_state_attributes(self) -> dict:
        s = self._shipment
        return {
            "tracking_id": self.item_id,
            "carrier_tracking_id": s.get("tracking_id"),
            "carrier": s.get("carrier"),
            "delivery_carrier": s.get("delivery_carrier"),
            "forced_carrier": s.get("forced"),
            "custom_name": s.get("custom_name"),
            "group": s.get("group"),
            # Only typed-in numbers can be removed/re-assigned. The DHL-account
            # coordinator is a subclass of the number coordinator, but its
            # shipments come from the account, so it is excluded.
            "removable": (
                isinstance(self.coordinator, TrackingNumbersDataUpdateCoordinator)
                and not isinstance(self.coordinator, DhlAccountDataUpdateCoordinator)
            )
            or bool(s.get("vanished")),
            "direction": s.get("direction"),
            "forced_direction": s.get("forced_direction"),
            "delivered": s.get("delivered"),
            "archived": bool(s.get("archived")),
            "vanished": bool(s.get("vanished")),
            "delivered_at": s.get("delivered_at"),
            "protected": s.get("protected"),
            "delivery_window_from": s.get("delivery_from"),
            "delivery_window_to": s.get("delivery_to"),
            "tracking_url": s.get("tracking_url"),
            "order_id": s.get("order_id"),
            "short_status": s.get("short_status"),
            "stops_away": s.get("stops_away"),
            "vehicle": s.get("vehicle"),
            "events": s.get("events", []),
        }


class LastRefreshSensor(CoordinatorEntity, SensorEntity):
    """When this entry last fetched its data from the provider successfully.

    Moves with every successful poll (scheduled or via the refresh button),
    also when no shipment changed; a poll that failed or only served the
    previous data through a temporary error leaves it where it was.
    """

    _attr_icon = "mdi:update"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_last_refresh"
        self._attr_name = f"{entry.title} letzte Aktualisierung"

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> datetime | None:
        return getattr(self.coordinator, "last_success", None)


class DhlAccountStatusSensor(CoordinatorEntity, SensorEntity):
    """Last outcome of the optional DHL-account shipment auto-discovery."""

    _attr_has_entity_name = True
    _attr_name = "DHL-Konto Erkennung"
    _attr_icon = "mdi:account-search-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_dhl_account_status"

    @property
    def native_value(self) -> str:
        return getattr(self.coordinator, "dhl_account_status", None) or "Aus"


def _out_for_delivery(coordinator) -> list[dict]:
    out = []
    for shipment in (coordinator.data or {}).values():
        if shipment.get("group") != GROUP_OUT_FOR_DELIVERY or shipment.get("delivered"):
            continue
        if is_return(shipment):
            continue  # a return leaves the house, it is not "in delivery"
        out.append(
            {
                "tracking_id": shipment.get("id"),
                "status": shipment.get("status"),
                "tracking_url": shipment.get("tracking_url"),
                "provider": (shipment.get("carrier") or "").upper(),
            }
        )
    return out


class _AllCoordinatorsSensor(SensorEntity):
    """Base for the summary sensors that span every configured provider.

    Recomputes whenever *any* coordinator refreshes. It listens on a single
    dispatcher signal rather than subscribing per-coordinator: the entries
    are set up in parallel, so a coordinator can finish its first refresh
    after these sensors are already added and would otherwise never be
    heard from (see SIGNAL_COORDINATOR_UPDATED).
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_COORDINATOR_UPDATED,
                self._handle_coordinator_update,
            )
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()

    def _coordinators(self):
        return [
            c
            for c in self.hass.data[DOMAIN].values()
            if isinstance(c, _SHIPMENT_COORDINATORS)
        ]


class CombinedOutForDeliveryTodaySensor(_AllCoordinatorsSensor):
    """Counts shipments currently out for delivery, across *all* providers."""

    _attr_name = "In Zustellung"
    _attr_icon = "mdi:truck-delivery"
    _attr_native_unit_of_measurement = "Sendungen"

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(hass)
        self._attr_unique_id = f"{DOMAIN}_out_for_delivery_today"

    def _shipments(self) -> list[dict]:
        items: list[dict] = []
        for coordinator in self._coordinators():
            items.extend(_out_for_delivery(coordinator))
        return items

    @property
    def native_value(self) -> int:
        return len(self._shipments())

    @property
    def extra_state_attributes(self) -> dict:
        shipments = self._shipments()
        # Distinct carriers among today's deliveries, as a plain
        # comma-joined string (e.g. "DHL" / "DPD" / "DHL, DPD") so it can be
        # shown directly as a dashboard tile's secondary line via
        # state_content, without a template needing to unpack `shipments`.
        carriers = sorted({s["provider"] for s in shipments if s.get("provider")})
        next_polls = [c.next_poll for c in self._coordinators() if c.next_poll]
        entries = self.hass.config_entries.async_entries(DOMAIN)
        opts = entries[0].options if entries else {}
        notify_services = sorted(
            (self.hass.services.async_services() or {}).get("notify", {})
        )
        return {
            "shipments": shipments,
            "carriers": ", ".join(carriers),
            "next_update": min(next_polls).isoformat() if next_polls else None,
            "notify_enabled": bool(opts.get(CONF_NOTIFY_ENABLED)),
            "notify_targets": list(opts.get(CONF_NOTIFY_TARGETS) or []),
            "notify_services": notify_services,
            "notify_on_new": bool(opts.get(CONF_NOTIFY_ON_NEW, True)),
            "notify_on_status_change": bool(
                opts.get(CONF_NOTIFY_ON_STATUS_CHANGE, True)
            ),
            "notify_out_for_delivery_only": bool(
                opts.get(CONF_NOTIFY_OUT_FOR_DELIVERY_ONLY)
            ),
            "notify_short_name": bool(opts.get(CONF_NOTIFY_SHORT_NAME)),
            "keep_vanished": bool(opts.get(CONF_KEEP_VANISHED)),
            "integration_version": str(
                async_get_loaded_integration(self.hass, DOMAIN).version
            ),
        }


class NextRefreshSensor(_AllCoordinatorsSensor):
    """When the shipment data is next refreshed (soonest across providers)."""

    _attr_name = "Nächste Aktualisierung"
    _attr_icon = "mdi:timer-sync-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(hass)
        self._attr_unique_id = f"{DOMAIN}_next_refresh"

    @property
    def native_value(self) -> datetime | None:
        next_polls = [c.next_poll for c in self._coordinators() if c.next_poll]
        return min(next_polls) if next_polls else None
