"""Tests for the panel's redraw logic, run in Node with a minimal page."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

PANEL = (
    Path(__file__).resolve().parents[1]
    / "custom_components/paketverfolgung/frontend/paketverfolgung-panel.js"
)
SCRIPT = r"""
global.window = {
  addEventListener() {}, removeEventListener() {},
  location: { pathname: "/paketverfolgung/sensor.a" },
};
const van = { set innerHTML(v) { this.html = v; this.writes = (this.writes || 0) + 1; } };
global.HTMLElement = class {
  constructor() { this.draws = 0; }
  addEventListener() {}
  querySelector(q) { return q === "[data-vehicle]" ? van : null; }
  querySelectorAll() { return []; }
  set innerHTML(v) { this.html = v; this.draws++; }
  get innerHTML() { return this.html; }
};
let Panel;
global.customElements = { get() {}, define(name, cls) { Panel = cls; } };
require(process.argv[1]);

const attributes = {
  tracking_id: "1", carrier: "amazon", group: "out_for_delivery", events: [],
  stops_away: 3, vehicle: { latitude: 50.1, longitude: 7 },
};
const panel = new Panel();
const show = (changes) => {
  const before = panel.draws, wrote = van.writes || 0;
  panel.hass = { services: {}, states: { "sensor.a": {
    entity_id: "sensor.a", state: "In Zustellung",
    last_changed: "2026-12-25T10:00:00Z", last_updated: "2026-12-25T10:00:00Z",
    attributes: Object.assign(attributes, changes),
  } } };
  return { drawn: panel.draws > before, van: (van.writes || 0) > wrote, link: van.html || "" };
};
const out = {};
show({});
out.first = panel.innerHTML;
out.same = show({});
out.moved = show({ vehicle: { latitude: 50.9, longitude: 7 } });
out.gone = show({ vehicle: null });
out.stops = show({ stops_away: 2 });
out.direction = show({ direction: "send" });
out.windowed = show({ delivery_window_from: "2026-12-25T12:00:00Z" });
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def shown():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    done = subprocess.run(
        [node, "-e", SCRIPT, str(PANEL)], capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_van_link_is_shown(shown):
    assert "mlat=50.10000" in shown["first"]


def test_new_van_position_replaces_only_the_link(shown):
    assert shown["moved"]["van"] and not shown["moved"]["drawn"]
    assert "mlat=50.90000" in shown["moved"]["link"]


def test_link_goes_when_the_position_does(shown):
    assert shown["gone"] == {"drawn": False, "van": True, "link": ""}


def test_nothing_new_nothing_drawn(shown):
    assert not shown["same"]["drawn"] and not shown["same"]["van"]


@pytest.mark.parametrize("change", ["stops", "direction", "windowed"])
def test_changed_details_are_drawn(shown, change):
    assert shown[change]["drawn"]
