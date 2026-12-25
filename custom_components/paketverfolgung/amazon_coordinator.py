"""Amazon account coordinator for Paketverfolgung."""
from __future__ import annotations

import copy
import logging
import re
from datetime import datetime, timedelta, timezone

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store

from .amazon_api import AmazonApiError, AmazonAuthError, AmazonBlockedError
from .amazon_session import export_cookie_store, load_cookie_store
from .amazon_tracking import AmazonTrackingApiClient
from .const import (
    AMAZON_STOPS_UPDATE_INTERVAL,
    CONF_AMAZON_COOKIES,
    CONF_NAMES,
    CONF_UPDATE_INTERVAL,
    DEFAULT_STATUS,
    DEFAULT_UPDATE_INTERVAL_MINUTES,
    DOMAIN,
    GROUP_DELIVERED,
    GROUP_OUT_FOR_DELIVERY,
    GROUP_REGISTERED,
    GROUP_TRANSIT,
)
from .coordinator import ARCHIVED_RECHECK, _BaseCoordinator

_LOGGER = logging.getLogger(__name__)


# An order that was refunded or cancelled will never be delivered; it counts
# as finished (and moves into the archive like a delivered one) instead of
# staying "registered" forever.
_FINISHED_MARKERS = (
    "erstattung",
    "erstattet",
    "storniert",
    "cancelled",
    "canceled",
    "refund",
)


# "zugestellt" alone does not mean delivered: "wird heute zugestellt", "konnte
# nicht zugestellt werden". Checked sentence by sentence.
_DELIVERY_FAILED_RE = re.compile(
    r"nicht\b[^.]*\b(?:zugestellt|möglich|erfolgreich)|zustellversuch|unzustellbar"
    r"|undeliverable|\bnot (?:be )?delivered|delivery (?:attempt|failed)"
)
_DELIVERY_AHEAD_RE = re.compile(
    r"\b(?:wird|werden|soll|voraussichtlich)\b|zugestellt bis|\b(?:will|to) be delivered"
)
_DELIVERED_RE = re.compile(r"zugestellt|\bdelivered\b")
_OUT_FOR_DELIVERY_RE = re.compile(
    r"in zustellung|wird (?:heute )?zugestellt|out for delivery"
    r"|unterwegs zur zustellung"
)


def _group_from_status(status: str, short_status: str | None = None) -> str:
    """Phase of a parcel, from Amazon's own code if it sends one.

    Seen on real parcels: ORDER_PLACED, IN_TRANSIT, OUT_FOR_DELIVERY and
    DELIVERED. The text decides for everything else.
    """
    code = str(short_status or "").strip().upper()
    text = str(status or "").lower()
    if code == "DELIVERED":
        return GROUP_DELIVERED
    if any(marker in text for marker in _FINISHED_MARKERS):
        return GROUP_DELIVERED
    if _DELIVERY_FAILED_RE.search(text):
        return GROUP_TRANSIT
    if code == "OUT_FOR_DELIVERY":
        return GROUP_OUT_FOR_DELIVERY
    if any(
        _DELIVERED_RE.search(sentence) and not _DELIVERY_AHEAD_RE.search(sentence)
        for sentence in text.split(".")
    ):
        return GROUP_DELIVERED
    if _OUT_FOR_DELIVERY_RE.search(text):
        return GROUP_OUT_FOR_DELIVERY
    if code == "IN_TRANSIT" or any(
        marker in text
        for marker in (
            "versandt",
            "versendet",
            "unterwegs",
            "auf dem weg",
            "shipped",
            "in transit",
            "transport",
            "verlassen",
            "hat die einrichtung",
            "einrichtung des versand",
            "zugestellt",
        )
    ):
        return GROUP_TRANSIT
    return GROUP_REGISTERED


# Once a parcel showed a live stop countdown it stays on the "last stretch"
# until it is delivered: Amazon drops the countdown now and then ("Du bist
# der nächste Halt" -> "In Zustellung") although the van is still on its way.
# Without a new countdown for this long it falls back to normal polling.
FINAL_STRETCH_HOLD = timedelta(hours=2)


def update_final_stretch(
    seen: dict[str, datetime], items: list[dict], now: datetime
) -> dict[str, datetime]:
    """Last time each parcel (by carrier tracking number) showed a stop count.

    Delivered parcels, parcels Amazon no longer lists and parcels without a
    countdown for FINAL_STRETCH_HOLD drop out.
    """
    current: dict[str, datetime] = {}
    for item in items:
        code = str(item.get("tracking_id") or "").strip().upper()
        if not code or item.get("delivered"):
            continue
        if item.get("stops_away") is not None:
            current[code] = now
        elif code in seen and now - seen[code] <= FINAL_STRETCH_HOLD:
            current[code] = seen[code]
    return current


def bind_package_keys(keys: dict[str, str], shipments: list[dict]) -> bool:
    """Set each shipment's ``id`` to the key stored for its package.

    ``keys`` maps "<order>|<tracking number>" and "<order>|ref:<Amazon
    package reference>" to a key; both names of one package point to the same
    key, so a package keeps its entity when its tracking number arrives.
    Returns True when ``keys`` changed.
    """
    used = set(keys.values())
    changed = False
    for raw in shipments:
        order = str(raw.get("order_id") or "").strip()
        if not order:
            continue
        idents = []
        tracking = str(raw.get("tracking_id") or "").strip()
        if tracking:
            idents.append(f"{order}|{tracking}")
        ref = str(raw.get("package_ref") or "").strip()
        if ref:
            idents.append(f"{order}|ref:{ref}")
        if not idents:
            continue
        key = next((keys[i] for i in idents if i in keys), None)
        if key is None:
            key, n = order, 2
            while key in used:
                key, n = f"{order}_{n}", n + 1
            used.add(key)
        for ident in idents:
            if keys.get(ident) != key:
                keys[ident] = key
                changed = True
        raw["id"] = key
    return changed


def normalize_amazon_shipment(raw: dict) -> dict:
    """Map one Amazon order/tracking result to the shared shipment shape."""
    # ``id`` is the stable key (the Amazon order number); ``tracking_id`` is
    # the carrier's own number and may be missing on a not-yet-shipped order.
    shipment_id = str(raw.get("id") or raw.get("tracking_id") or "").strip()
    tracking_id = raw.get("tracking_id") or None
    status = str(raw.get("status") or DEFAULT_STATUS).strip()
    short_status = raw.get("short_status")
    events = raw.get("events") or []
    group = _group_from_status(status, short_status)
    if not tracking_id and group != GROUP_DELIVERED:
        # No carrier tracking number yet -> the parcel hasn't been handed
        # over, so it's just "registered" regardless of the delivery
        # estimate ("Ankunft morgen").
        group = GROUP_REGISTERED
    elif tracking_id and events and group == GROUP_REGISTERED:
        # The carrier has scanned it at least once -> it is on its way,
        # even if the wording didn't match a known transit phrase.
        group = GROUP_TRANSIT
    delivered = group == GROUP_DELIVERED
    return {
        "id": shipment_id,
        "carrier": "amazon",
        "delivery_carrier": raw.get("carrier"),
        "tracking_id": tracking_id,
        "name": raw.get("name") or f"Amazon {shipment_id}",
        "status": status,
        "group": group,
        "direction": "incoming",
        "delivery_from": None,
        "delivery_to": None,
        "tracking_url": raw.get("tracking_url"),
        "events": events,
        "delivered": delivered,
        "protected": False,
        "order_id": raw.get("order_id"),
        "short_status": short_status,
        "stops_away": raw.get("stops_away"),
        # Live position of Amazon's own delivery van on the last stretch.
        "vehicle": raw.get("vehicle") if not delivered else None,
        "forced": None,
    }


class AmazonAccountDataUpdateCoordinator(_BaseCoordinator):
    """Fetch active deliveries from one authenticated Amazon.de account."""

    _keeps_vanished = True

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, update_interval) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_amazon",
            update_interval=update_interval,
        )
        self.entry = entry
        self._keys_store = Store(hass, 1, f"{DOMAIN}.amazon_keys.{entry.entry_id}")
        self._package_keys: dict[str, str] | None = None
        # Carrier tracking number -> last time it showed a stop countdown.
        self._final_stretch: dict[str, datetime] = {}
        # Tracking pages of archived parcels: page key -> (shipment, read at).
        # Nothing changes there any more, so they are read once a day only.
        self._settled: dict[str, tuple[dict, datetime]] = {}

    async def _bind_package_keys(self, shipments: list[dict]) -> None:
        """Give every package a sensor key that stays with that package.

        Amazon lists an order's tracking links in changing order, and the
        client names packages by their position, so two packages of one
        order kept swapping keys - and every swap that landed a "delivered"
        status on a key sent a delivery notification. A package is now
        identified by (order, carrier tracking number) and, before it has
        one, by (order, Amazon's own package reference); its key is chosen
        once (the order number for the first package of an order,
        "<order>_<n>" for later ones) and stored.
        """
        if self._package_keys is None:
            stored = await self._keys_store.async_load() or {}
            self._package_keys = {str(k): str(v) for k, v in stored.items()}
        if bind_package_keys(self._package_keys, shipments):
            await self._keys_store.async_save(self._package_keys)

    async def _poll(self) -> dict[str, dict]:
        self._mark_polled()
        await self._load_archive()
        store = self.entry.data.get(CONF_AMAZON_COOKIES)
        now = datetime.now(timezone.utc)
        self._settled = {
            k: v for k, v in self._settled.items() if now - v[1] < ARCHIVED_RECHECK
        }
        client = AmazonTrackingApiClient(
            final_stretch=set(self._final_stretch),
            settled={k: v[0] for k, v in self._settled.items()},
        )
        if not load_cookie_store(client, store):
            await client.close()
            raise ConfigEntryAuthFailed("Amazon login required")

        try:
            shipments, _ = await client.fetch_shipments()
            refreshed = export_cookie_store(client)
        except AmazonAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AmazonApiError as err:
            if isinstance(err, AmazonBlockedError):
                # Asking every minute would only prolong the block.
                self.update_interval = self._base_interval()
            return self._transient("Amazon-Abruf fehlgeschlagen", err)
        finally:
            await client.close()

        if refreshed != store:
            self.hass.config_entries.async_update_entry(
                self.entry,
                data={**self.entry.data, CONF_AMAZON_COOKIES: refreshed},
            )

        await self._bind_package_keys(shipments)

        names = {
            str(k).strip(): str(v).strip()
            for k, v in (self.entry.options.get(CONF_NAMES, {}) or {}).items()
            if str(v).strip()
        }
        result: dict[str, dict] = {}
        for raw in shipments:
            item = normalize_amazon_shipment(raw)
            shipment_id = item.get("id")
            if not shipment_id:
                continue
            item["carrier_name"] = item["name"]
            item["custom_name"] = names.get(shipment_id)
            item["name"] = names.get(shipment_id) or item["carrier_name"]
            await self._apply_archive(item)
            result[shipment_id] = item
            page = raw.get("page_key")
            if page and not item["archived"]:
                self._settled.pop(page, None)
            elif page and raw.get("short_status") == "DELIVERED":
                self._settled.setdefault(page, (copy.deepcopy(raw), now))

        self._apply_direction_overrides(result)
        self._keep_vanished(result)
        await self._save_archive(set(result))
        self._notify_changes(result)
        self._tune_interval(result)
        _LOGGER.debug("Paketverfolgung (Amazon): %d delivery item(s)", len(result))
        return result

    def _base_interval(self) -> timedelta:
        return timedelta(
            minutes=self.entry.options.get(
                CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES
            )
        )

    def _tune_interval(self, result: dict[str, dict]) -> None:
        """Poll once a minute while a parcel is on the last stretch (a live
        "N Stopps entfernt" countdown, kept until delivery - see
        FINAL_STRETCH_HOLD), otherwise use the configured interval."""
        base = self._base_interval()
        self._final_stretch = update_final_stretch(
            self._final_stretch,
            [i for i in result.values() if not i.get("vanished")],
            datetime.now(timezone.utc),
        )
        live = bool(self._final_stretch)
        wanted = min(AMAZON_STOPS_UPDATE_INTERVAL, base) if live else base
        _LOGGER.debug(
            "Paketverfolgung (Amazon): last stretch=%s interval=%s",
            sorted(self._final_stretch) or "-",
            wanted,
        )
        if self.update_interval != wanted:
            self.update_interval = wanted
