"""Home Assistant stand-ins: just enough to import and run the integration's
modules without Home Assistant installed."""
import importlib
import importlib.machinery
import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock


class _StubModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = MagicMock(name=f"{self.__name__}.{name}")
        setattr(self, name, value)
        return value


class _Finder:
    def find_spec(self, name, path=None, target=None):
        if name == "homeassistant" or name.startswith("homeassistant."):
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        module = _StubModule(spec.name)
        module.__path__ = []
        return module

    def exec_module(self, module):
        pass


class Coordinator:
    def __init__(self, hass=None, logger=None, name=None, update_interval=None, **kw):
        self.hass = hass
        self.update_interval = update_interval
        self.data = None

    def __class_getitem__(cls, item):
        return cls


class AuthFailed(Exception):
    pass


class UpdateFailed(Exception):
    pass


class Plain:
    """Stand-in base class for HA entity classes (sensor.py subclasses them)."""

    def __init__(self, *args, **kwargs):
        pass

    async def async_remove(self):
        pass

    def __class_getitem__(cls, item):
        return cls


class ConfigFlow:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__()


class OptionsFlow:
    def async_create_entry(self, title, data):
        return {"type": "create_entry", "title": title, "data": data}


class Store:
    """Keeps "files" in memory. A delayed save stays pending, as in the first
    seconds after a change on a real system."""

    files: dict = {}

    def __init__(self, hass, version, key):
        self.key = key

    async def async_load(self):
        return self.files.get(self.key)

    async def async_save(self, data):
        self.files[self.key] = data

    def async_delay_save(self, data_func, delay=0):
        pass


def _parse_datetime(value):
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def install():
    """Make ``import homeassistant…`` work with the stand-ins."""
    if not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.append(_Finder())

    def set_on(module, **attrs):
        vars(importlib.import_module(f"homeassistant.{module}")).update(attrs)

    set_on(
        "helpers.update_coordinator",
        DataUpdateCoordinator=Coordinator,
        UpdateFailed=UpdateFailed,
        CoordinatorEntity=type("CoordinatorEntity", (Plain,), {}),
    )
    set_on("exceptions", ConfigEntryAuthFailed=AuthFailed)
    set_on("core", callback=lambda f: f)
    set_on("config_entries", ConfigFlow=ConfigFlow, OptionsFlow=OptionsFlow)
    set_on("components.sensor", SensorEntity=type("SensorEntity", (Plain,), {}))
    set_on("helpers.storage", Store=Store)
    set_on(
        "util.dt",
        utcnow=lambda: datetime.now(timezone.utc),
        parse_datetime=_parse_datetime,
        as_utc=lambda moment: moment.astimezone(timezone.utc),
    )
    # "from homeassistant.util import dt" reads the attribute of the package
    set_on("util", dt=importlib.import_module("homeassistant.util.dt"))


PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "paketverfolgung"


def load(package, *modules):
    """Import modules of the integration under a package name of their own."""
    install()
    if package not in sys.modules:
        pkg = types.ModuleType(package)
        pkg.__path__ = [str(PKG_DIR)]
        sys.modules[package] = pkg
    return [importlib.import_module(f"{package}.{name}") for name in modules]


def load_init(package):
    """Import the integration's own ``__init__.py``."""
    install()
    spec = importlib.util.spec_from_file_location(
        f"{package}.integration_init", PKG_DIR / "__init__.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Entry:
    def __init__(self, entry_id="E1", data=None, options=None):
        self.entry_id, self.title = entry_id, entry_id
        self.data, self.options = dict(data or {}), dict(options or {})


class Hass:
    """Records the notification events the integration fires."""

    def __init__(self, entries=()):
        self.entries, self.events, self.data = list(entries), [], {}
        self.config_entries = types.SimpleNamespace(
            async_entries=lambda domain: self.entries,
            async_update_entry=self._update_entry,
        )
        self.bus = types.SimpleNamespace(
            async_fire=lambda name, data: self.events.append(data)
        )
        self.services = types.SimpleNamespace(
            async_services=lambda: {}, async_call=MagicMock()
        )
        self.async_create_task = MagicMock()

    @staticmethod
    def _update_entry(entry, **changes):
        for key, value in changes.items():
            setattr(entry, key, value)

    def reported(self):
        """(action, shipment, status) of every notification so far."""
        return [(e["action"], e["tracking_id"], e["status"]) for e in self.events]


async def poll(coordinator):
    """One refresh the way Home Assistant does it: the result becomes ``data``."""
    coordinator.data = await coordinator._async_update_data()
    return coordinator.data
