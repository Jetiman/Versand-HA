"""The Paketverfolgung integration."""
from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration

from .amazon_coordinator import AmazonAccountDataUpdateCoordinator
from .hermes_coordinator import HermesAccountDataUpdateCoordinator
from .picnic_coordinator import PicnicAccountDataUpdateCoordinator
from .owner import async_hand_over_summary_sensors
from .const import (
    ATTR_CARRIER,
    ATTR_DIRECTION,
    ATTR_NAME,
    ATTR_TRACKING_NUMBER,
    CARRIER_AUTO,
    CARRIERS,
    CONF_AMAZON_COOKIES,
    CONF_CARRIER_OVERRIDES,
    CONF_DHL_SESSION,
    CONF_DIRECTION_OVERRIDES,
    CONF_DPD_PASSWORD,
    CONF_HERMES_PASSWORD,
    CONF_KEEP_VANISHED,
    CONF_MANUAL_ARCHIVE,
    CONF_NAMES,
    CONF_NOTIFY_ENABLED,
    CONF_NOTIFY_ON_NEW,
    CONF_NOTIFY_ON_STATUS_CHANGE,
    CONF_NOTIFY_OUT_FOR_DELIVERY_ONLY,
    CONF_NOTIFY_SHORT_NAME,
    CONF_NOTIFY_TARGETS,
    CONF_PICNIC_TOKEN,
    CONF_PROVIDER,
    CONF_TRACKING_NUMBERS,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL_MINUTES,
    DIRECTION_AUTO,
    DIRECTIONS,
    DOMAIN,
    PANEL_ICON,
    PANEL_STATIC_URL,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PROVIDER_AMAZON,
    PROVIDER_DHL_ACCOUNT,
    PROVIDER_DPD,
    PROVIDER_HERMES,
    PROVIDER_NUMBERS,
    PROVIDER_PICNIC,
    SERVICE_ADD_TRACKING_NUMBER,
    SERVICE_ARCHIVE_NOW,
    SERVICE_REMOVE_TRACKING_NUMBER,
    SERVICE_SET_CARRIER,
    SERVICE_SET_DIRECTION,
    SERVICE_SET_KEEP_VANISHED,
    SERVICE_SET_NAME,
    SERVICE_SET_NOTIFICATIONS,
    SERVICE_TEST_NOTIFICATION,
    SERVICE_UNARCHIVE,
    SIGNAL_COORDINATOR_UPDATED,
)
from .coordinator import (
    DhlAccountDataUpdateCoordinator,
    DpdAccountDataUpdateCoordinator,
    TrackingNumbersDataUpdateCoordinator,
    format_notification,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "button"]

_STATIC_PATH_KEY = "_static_path_registered"

# Files the coordinators keep per entry: "<domain>.<name>.<entry id>"
_STORES = ("archive", "known", "ups", "numbers", "amazon_keys")

_NOTIFY_OPTIONS = (
    CONF_NOTIFY_ENABLED,
    CONF_NOTIFY_TARGETS,
    CONF_NOTIFY_ON_NEW,
    CONF_NOTIFY_ON_STATUS_CHANGE,
    CONF_NOTIFY_OUT_FOR_DELIVERY_ONLY,
    CONF_NOTIFY_SHORT_NAME,
)


async def _async_register_panel(hass: HomeAssistant) -> None:
    """Register (or refresh) the Paketverfolgung sidebar panel.

    Serves the buildless web component straight from the integration's
    `frontend/` folder. The static path can only be registered once per HA
    run, but the panel itself is re-registered on every setup so an
    integration *reload* is enough to pick up a new version (i.e. new panel
    JS) - no full restart needed. The version in the URL busts the browser
    cache.
    """
    version = (await async_get_integration(hass, DOMAIN)).version
    if not hass.data[DOMAIN].get(_STATIC_PATH_KEY):
        hass.data[DOMAIN][_STATIC_PATH_KEY] = True
        frontend_dir = Path(__file__).parent / "frontend"
        try:
            await hass.http.async_register_static_paths(
                [StaticPathConfig(PANEL_STATIC_URL, str(frontend_dir), False)]
            )
        except RuntimeError:
            # Path already registered earlier this run.
            pass

    if PANEL_URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)

    try:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name="paketverfolgung-panel",
            module_url=(
                f"{PANEL_STATIC_URL}/paketverfolgung-panel.js?v={version}"
            ),
            sidebar_title=PANEL_TITLE,
            sidebar_icon=PANEL_ICON,
            require_admin=False,
        )
    except ValueError:
        _LOGGER.debug("Paketverfolgung panel already registered")


_ADD_TRACKING_NUMBER_SCHEMA = vol.Schema(
    # HA's automation templates render a purely-numeric string back into an
    # int/float (native-type rendering), so accept anything and coerce to
    # str here rather than fighting that on the caller side.
    {vol.Required(ATTR_TRACKING_NUMBER): vol.Coerce(str)}
)

_SET_CARRIER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TRACKING_NUMBER): vol.Coerce(str),
        vol.Required(ATTR_CARRIER): vol.In([*CARRIERS, CARRIER_AUTO]),
    }
)

_SET_NAME_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TRACKING_NUMBER): vol.Coerce(str),
        vol.Optional(ATTR_NAME, default=""): vol.Coerce(str),
    }
)

_SET_DIRECTION_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TRACKING_NUMBER): vol.Coerce(str),
        vol.Required(ATTR_DIRECTION): vol.In([*DIRECTIONS, DIRECTION_AUTO]),
    }
)


def _as_str_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value]


_SET_KEEP_VANISHED_SCHEMA = vol.Schema({vol.Optional("enabled", default=True): vol.Coerce(bool)})

_SET_NOTIFICATIONS_SCHEMA = vol.Schema(
    {
        vol.Optional("enabled", default=True): vol.Coerce(bool),
        # No defaults: what a call leaves out stays as it is.
        vol.Optional("targets"): _as_str_list,
        vol.Optional("on_new"): vol.Coerce(bool),
        vol.Optional("on_status_change"): vol.Coerce(bool),
        vol.Optional("out_for_delivery_only"): vol.Coerce(bool),
        vol.Optional("short_name"): vol.Coerce(bool),
    }
)


def _adopt_notifications(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Give an entry without notification settings those of the others.

    The settings are global but stored per entry, so one that was added after
    they were made (or lost them) would silently never notify.
    """
    if CONF_NOTIFY_ENABLED in entry.options:
        return
    for other in hass.config_entries.async_entries(DOMAIN):
        if CONF_NOTIFY_ENABLED in other.options:
            adopted = {k: other.options[k] for k in _NOTIFY_OPTIONS if k in other.options}
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, **adopted}
            )
            return


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the Paketverfolgung integration."""
    _adopt_notifications(hass, entry)
    minutes = entry.options.get(
        CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES
    )
    provider = entry.data.get(CONF_PROVIDER, PROVIDER_NUMBERS)
    if provider == PROVIDER_DPD:
        coordinator = DpdAccountDataUpdateCoordinator(
            hass, entry, update_interval=timedelta(minutes=minutes)
        )
    elif provider == PROVIDER_AMAZON:
        coordinator = AmazonAccountDataUpdateCoordinator(
            hass, entry, update_interval=timedelta(minutes=minutes)
        )
    elif provider == PROVIDER_HERMES:
        coordinator = HermesAccountDataUpdateCoordinator(
            hass, entry, update_interval=timedelta(minutes=minutes)
        )
    elif provider == PROVIDER_PICNIC:
        coordinator = PicnicAccountDataUpdateCoordinator(
            hass, entry, update_interval=timedelta(minutes=minutes)
        )
    elif provider == PROVIDER_DHL_ACCOUNT:
        coordinator = DhlAccountDataUpdateCoordinator(
            hass, entry, update_interval=timedelta(minutes=minutes)
        )
    else:
        # The number list used to be DHL-only; rename the old default title
        # so its options dialog (which now covers DPD too) isn't confusing.
        if entry.title == "DHL":
            hass.config_entries.async_update_entry(entry, title="Sendungsnummern")
        coordinator = TrackingNumbersDataUpdateCoordinator(
            hass, entry, update_interval=timedelta(minutes=minutes)
        )
    coordinator._reload_snapshot = _reload_relevant(entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    # The first refresh already sent this signal, but before the coordinator was
    # in hass.data: the summary sensors left it out until the next poll.
    async_dispatcher_send(hass, SIGNAL_COORDINATOR_UPDATED)
    # Keep the coordinator polling for the entry's whole lifetime, even when
    # it currently has no shipment entities (a DPD/Amazon account between
    # parcels) - a DataUpdateCoordinator stops its timer once its last
    # listener goes away, and it still needs to poll to discover new ones.
    # The callback itself must be kept alive with a strong reference (stashed
    # on the coordinator) - the coordinator only holds a weak reference to
    # it, so a bare lambda passed inline can be garbage-collected, silently
    # dropping the listener count to zero and stopping the polling loop.
    coordinator._keepalive_listener = lambda: None
    entry.async_on_unload(
        coordinator.async_add_listener(coordinator._keepalive_listener)
    )
    await _async_register_panel(hass)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not hass.services.has_service(DOMAIN, SERVICE_ADD_TRACKING_NUMBER):

        async def _async_add_tracking_number(call: ServiceCall) -> ServiceResponse:
            return await _add_tracking_number(hass, call.data[ATTR_TRACKING_NUMBER])

        async def _async_remove_tracking_number(call: ServiceCall) -> ServiceResponse:
            return await _remove_tracking_number(hass, call.data[ATTR_TRACKING_NUMBER])

        async def _async_set_carrier(call: ServiceCall) -> ServiceResponse:
            return await _set_carrier(
                hass, call.data[ATTR_TRACKING_NUMBER], call.data[ATTR_CARRIER]
            )

        async def _async_set_name(call: ServiceCall) -> ServiceResponse:
            return await _set_name(
                hass, call.data[ATTR_TRACKING_NUMBER], call.data.get(ATTR_NAME, "")
            )

        async def _async_set_direction(call: ServiceCall) -> ServiceResponse:
            return await _set_direction(
                hass, call.data[ATTR_TRACKING_NUMBER], call.data[ATTR_DIRECTION]
            )

        async def _async_archive_now(call: ServiceCall) -> ServiceResponse:
            return await _archive_now(hass, call.data[ATTR_TRACKING_NUMBER])

        async def _async_unarchive(call: ServiceCall) -> ServiceResponse:
            return await _archive_now(hass, call.data[ATTR_TRACKING_NUMBER], archive=False)

        async def _async_set_keep_vanished(call: ServiceCall) -> None:
            _set_keep_vanished(hass, bool(call.data.get("enabled", True)))

        async def _async_set_notifications(call: ServiceCall) -> None:
            _set_notifications(hass, **call.data)

        async def _async_test_notification(call: ServiceCall) -> None:
            await _test_notification(hass)

        hass.services.async_register(
            DOMAIN,
            SERVICE_ADD_TRACKING_NUMBER,
            _async_add_tracking_number,
            schema=_ADD_TRACKING_NUMBER_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_REMOVE_TRACKING_NUMBER,
            _async_remove_tracking_number,
            schema=_ADD_TRACKING_NUMBER_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_CARRIER,
            _async_set_carrier,
            schema=_SET_CARRIER_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_DIRECTION,
            _async_set_direction,
            schema=_SET_DIRECTION_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_ARCHIVE_NOW,
            _async_archive_now,
            schema=_ADD_TRACKING_NUMBER_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_UNARCHIVE,
            _async_unarchive,
            schema=_ADD_TRACKING_NUMBER_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_NAME,
            _async_set_name,
            schema=_SET_NAME_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_NOTIFICATIONS,
            _async_set_notifications,
            schema=_SET_NOTIFICATIONS_SCHEMA,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_KEEP_VANISHED,
            _async_set_keep_vanished,
            schema=_SET_KEEP_VANISHED_SCHEMA,
        )
        hass.services.async_register(
            DOMAIN, SERVICE_TEST_NOTIFICATION, _async_test_notification
        )

    return True


def _find_numbers_entry(hass: HomeAssistant):
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.data.get(CONF_PROVIDER, PROVIDER_NUMBERS) == PROVIDER_NUMBERS:
            return entry
    return None


def _numbers_entry(hass: HomeAssistant):
    entry = _find_numbers_entry(hass)
    if entry is None:
        raise ServiceValidationError(
            "Die Sendungsnummern-Verfolgung ist nicht eingerichtet."
        )
    return entry


def _current_numbers(entry) -> list[str]:
    return list(
        entry.options.get(
            CONF_TRACKING_NUMBERS, entry.data.get(CONF_TRACKING_NUMBERS, [])
        )
    )


async def _add_tracking_number(
    hass: HomeAssistant, tracking_number: str
) -> ServiceResponse:
    """Add a tracking number to the tracking-number entry if not already tracked.

    The carrier (DHL or DPD) is auto-detected on the next coordinator
    refresh. Returns whether it was newly added, so callers (e.g. the
    Telegram automation) can send an accurate confirmation instead of
    assuming success.
    """
    cleaned = tracking_number.strip()
    if not cleaned:
        raise ServiceValidationError("Leere Sendungsnummer.")

    entry = _find_numbers_entry(hass)
    if entry is None:
        # Only account entries so far: set up the tracking-number list with
        # this first number instead of refusing it.
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data={CONF_TRACKING_NUMBERS: [cleaned]},
        )
        if result.get("type") != "create_entry":
            raise ServiceValidationError(
                "Die Sendungsnummern-Verfolgung konnte nicht eingerichtet werden."
            )
        _LOGGER.info("Paketverfolgung: Sendungsnummern eingerichtet mit %s", cleaned)
        return {"added": True, "tracking_number": cleaned}

    current = _current_numbers(entry)
    if cleaned in current:
        _LOGGER.info("Paketverfolgung: %s wird bereits verfolgt", cleaned)
        return {"added": False, "tracking_number": cleaned}

    current.append(cleaned)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_TRACKING_NUMBERS: current}
    )
    _LOGGER.info("Paketverfolgung: %s wurde hinzugefügt", cleaned)
    return {"added": True, "tracking_number": cleaned}


async def _forget_vanished(hass: HomeAssistant, number: str) -> bool:
    """Delete a shipment the provider stopped listing but that was kept in the
    archive (option "keep_vanished"), registry entry included."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        forget = getattr(coordinator, "async_forget_vanished", None)
        if forget is None or not await forget(number):
            continue
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{number}"
        )
        if entity_id:
            registry.async_remove(entity_id)
        _LOGGER.info("Paketverfolgung: %s wurde aus dem Archiv gelöscht", number)
        return True
    return False


async def _remove_tracking_number(
    hass: HomeAssistant, tracking_number: str
) -> ServiceResponse:
    """Remove a tracking number from the tracking-number entry.

    Returns whether it was actually tracked, so callers can give an
    accurate confirmation.
    """
    cleaned = tracking_number.strip()
    if await _forget_vanished(hass, cleaned):
        return {"removed": True, "tracking_number": cleaned}
    entry = _numbers_entry(hass)
    current = _current_numbers(entry)
    if cleaned not in current:
        return {"removed": False, "tracking_number": cleaned}

    current = [n for n in current if n != cleaned]

    def _without(key: str) -> dict:
        return {
            k: v
            for k, v in dict(entry.options.get(key, {})).items()
            if k != cleaned
        }

    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_TRACKING_NUMBERS: current,
            CONF_CARRIER_OVERRIDES: _without(CONF_CARRIER_OVERRIDES),
            CONF_NAMES: _without(CONF_NAMES),
            CONF_DIRECTION_OVERRIDES: _without(CONF_DIRECTION_OVERRIDES),
            CONF_MANUAL_ARCHIVE: _without(CONF_MANUAL_ARCHIVE),
        },
    )
    _LOGGER.info("Paketverfolgung: %s wurde entfernt", cleaned)
    return {"removed": True, "tracking_number": cleaned}


def _entry_for_shipment(hass: HomeAssistant, number: str):
    """The config entry whose coordinator currently holds this number."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if coordinator is not None and number in (
            getattr(coordinator, "data", None) or {}
        ):
            return entry
    return _numbers_entry(hass)


async def _set_name(
    hass: HomeAssistant, tracking_number: str, name: str
) -> ServiceResponse:
    """Give a shipment a custom label (empty string clears it)."""
    cleaned = tracking_number.strip()
    display = (name or "").strip()
    entry = _entry_for_shipment(hass, cleaned)
    names = {
        k: v
        for k, v in dict(entry.options.get(CONF_NAMES, {})).items()
        if k != cleaned
    }
    if display:
        names[cleaned] = display
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_NAMES: names}
    )
    _LOGGER.info("Paketverfolgung: %s -> Name %r", cleaned, display)
    return {"tracking_number": cleaned, "name": display}


async def _set_carrier(
    hass: HomeAssistant, tracking_number: str, carrier: str
) -> ServiceResponse:
    """Pin a tracking number to a carrier (or 'auto' to clear the override)."""
    entry = _numbers_entry(hass)
    cleaned = tracking_number.strip()
    if cleaned not in _current_numbers(entry):
        raise ServiceValidationError(f"{cleaned} wird nicht verfolgt.")

    overrides = dict(entry.options.get(CONF_CARRIER_OVERRIDES, {}))
    if carrier == CARRIER_AUTO:
        overrides.pop(cleaned, None)
    else:
        overrides[cleaned] = carrier

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_CARRIER_OVERRIDES: overrides}
    )
    _LOGGER.info("Paketverfolgung: %s -> Anbieter %s", cleaned, carrier)
    return {"tracking_number": cleaned, "carrier": carrier}


async def _set_direction(
    hass: HomeAssistant, tracking_number: str, direction: str
) -> ServiceResponse:
    """Pin a shipment's "Richtung" (or 'auto' to clear the override).

    Anonymous carrier tracking can't tell whether you are the sender or the
    recipient, so this lets a shipment you sent be labelled correctly.
    """
    cleaned = tracking_number.strip()
    entry = _entry_for_shipment(hass, cleaned)
    overrides = {
        k: v
        for k, v in dict(entry.options.get(CONF_DIRECTION_OVERRIDES, {})).items()
        if k != cleaned
    }
    if direction != DIRECTION_AUTO:
        overrides[cleaned] = direction
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_DIRECTION_OVERRIDES: overrides}
    )
    _LOGGER.info("Paketverfolgung: %s -> Richtung %s", cleaned, direction)
    return {"tracking_number": cleaned, "direction": direction}


async def _archive_now(
    hass: HomeAssistant, tracking_number: str, archive: bool = True
) -> ServiceResponse:
    """Move a shipment into the archive right away (delivered ones need not
    wait out ARCHIVE_AFTER_HOURS, undelivered ones are marked as done), or
    with ``archive=False`` take it back out; it then stays active until
    archived again."""
    cleaned = tracking_number.strip()
    entry = _entry_for_shipment(hass, cleaned)
    manual = dict(entry.options.get(CONF_MANUAL_ARCHIVE, {}))
    manual[cleaned] = archive
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_MANUAL_ARCHIVE: manual}
    )
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is not None and hasattr(coordinator, "async_request_refresh"):
        await coordinator.async_request_refresh()
    _LOGGER.info(
        "Paketverfolgung: %s -> %s",
        cleaned,
        "manuell archiviert" if archive else "aus dem Archiv geholt",
    )
    return {"tracking_number": cleaned}


def _set_notifications(
    hass: HomeAssistant,
    enabled: bool = True,
    targets: list[str] | None = None,
    on_new: bool | None = None,
    on_status_change: bool | None = None,
    out_for_delivery_only: bool | None = None,
    short_name: bool | None = None,
) -> None:
    """Store the notification settings on every entry; None = leave as it is."""
    if targets is not None:
        targets = [
            t[len("notify."):] if t.startswith("notify.") else t
            for t in (str(x).strip() for x in targets)
            if t
        ]
    given = {
        CONF_NOTIFY_ENABLED: enabled,
        CONF_NOTIFY_TARGETS: targets,
        CONF_NOTIFY_ON_NEW: on_new,
        CONF_NOTIFY_ON_STATUS_CHANGE: on_status_change,
        CONF_NOTIFY_OUT_FOR_DELIVERY_ONLY: out_for_delivery_only,
        CONF_NOTIFY_SHORT_NAME: short_name,
    }
    changes = {k: v for k, v in given.items() if v is not None}
    for entry in hass.config_entries.async_entries(DOMAIN):
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, **changes}
        )
    for coordinator in hass.data.get(DOMAIN, {}).values():
        if hasattr(coordinator, "async_update_listeners"):
            coordinator.async_update_listeners()
    _LOGGER.info("Paketverfolgung: Benachrichtigungen geändert: %s", changes)


def _set_keep_vanished(hass: HomeAssistant, enabled: bool) -> None:
    """Store the "keep vanished shipments in the archive" switch on every entry
    (it is read live, so it does not reload anything) and apply it now."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_KEEP_VANISHED: enabled}
        )
    for coordinator in hass.data.get(DOMAIN, {}).values():
        if hasattr(coordinator, "apply_keep_vanished"):
            coordinator.apply_keep_vanished(enabled)
        if hasattr(coordinator, "async_update_listeners"):
            coordinator.async_update_listeners()
    _LOGGER.info(
        "Paketverfolgung: verschwundene Sendungen im Archiv behalten: %s",
        "an" if enabled else "aus",
    )


async def _test_notification(hass: HomeAssistant) -> None:
    """Send a sample notification to the configured targets, in the exact
    format a real one would use (respects the current options)."""
    entries = hass.config_entries.async_entries(DOMAIN)
    opts = entries[0].options if entries else {}
    targets = [
        t[len("notify."):] if str(t).startswith("notify.") else str(t)
        for t in (opts.get(CONF_NOTIFY_TARGETS) or [])
        if str(t).strip()
    ]
    if not targets:
        raise ServiceValidationError(
            "Keine Benachrichtigungs-Ziele konfiguriert - unten in den "
            "Einstellungen unter 'Ziele' mindestens einen Dienst wählen."
        )
    sample = {
        "id": "TEST",
        "name": (
            "MejaRizon Micro HDMI auf Mini HDMI Kabel 0,25M, kompatibel mit "
            "Kamera-Tablet-Monitor, 1080p Audio-Video-Signalübertragung"
        ),
        "carrier": "dhl",
        "status": "In Zustellung. Zustellung heute 14:00 – 18:00 Uhr",
        "delivered": False,
    }
    title, message = format_notification(
        sample, "changed", bool(opts.get(CONF_NOTIFY_SHORT_NAME))
    )
    for service in targets:
        await hass.services.async_call(
            "notify",
            service,
            {
                "title": f"Test · {title}",
                "message": message,
                "data": {"clickAction": f"/{PANEL_URL_PATH}"},
            },
            blocking=False,
        )
    _LOGGER.info("Paketverfolgung: Test-Benachrichtigung an %s", targets)


def _reload_relevant(entry: ConfigEntry) -> str:
    """A signature of the entry parts whose change warrants a reload.

    Excluded: the rotating DHL OAuth token / Amazon session cookies / Picnic token that
    the coordinators persist back into ``entry.data`` themselves, the DPD /
    Hermes password (only signing in again changes it, and that reloads), and the
    notification options (read live each poll) so the panel toggle doesn't
    reload the integration.
    """
    skip_data = (
        CONF_DHL_SESSION,
        CONF_AMAZON_COOKIES,
        CONF_PICNIC_TOKEN,
        CONF_DPD_PASSWORD,
        CONF_HERMES_PASSWORD,
    )
    skip_options = (*_NOTIFY_OPTIONS, CONF_KEEP_VANISHED)
    data = {k: v for k, v in entry.data.items() if k not in skip_data}
    options = {k: v for k, v in entry.options.items() if k not in skip_options}
    return repr(sorted(data.items())) + "|" + repr(sorted(options.items()))


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    now = _reload_relevant(entry)
    if getattr(coordinator, "_reload_snapshot", None) == now:
        return  # only the DHL token was refreshed - no reload needed
    if coordinator is not None:
        coordinator._reload_snapshot = now
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """An entry was deleted: remove what it stored and, with the last entry,
    the sidebar panel; pass the summary sensors on if it owned them."""
    for name in _STORES:
        await Store(hass, 1, f"{DOMAIN}.{name}.{entry.entry_id}").async_remove()
    if not [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry.entry_id
    ]:
        if PANEL_URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
            frontend.async_remove_panel(hass, PANEL_URL_PATH)
    await async_hand_over_summary_sensors(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        if coordinator is not None:
            await coordinator.async_save_pending()
    return unload_ok
