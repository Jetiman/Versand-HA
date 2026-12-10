"""HA-free test: a shifted delivery time window alone sends no notification,
a new day or a new status still does."""
import ast
import re
from pathlib import Path

SRC = (
    Path(__file__).resolve().parents[1]
    / "custom_components" / "paketverfolgung" / "coordinator.py"
).read_text()
WANTED = {"_VOLATILE_STATUS_RE", "_TIME_WINDOW_RE", "_stable_status"}
nodes = [
    n
    for n in ast.parse(SRC).body
    if (isinstance(n, ast.FunctionDef) and n.name in WANTED)
    or (isinstance(n, ast.Assign) and any(getattr(t, "id", None) in WANTED for t in n.targets))
]
ns = {"re": re}
exec(compile(ast.Module(nodes, []), "coordinator", "exec"), ns)
stable = ns["_stable_status"]


def test_shifted_window_is_no_change():
    assert stable("In Zustellung. Zustellung heute 15:15 - 17:15") == stable(
        "In Zustellung. Zustellung heute 15:30 - 17:30"
    )
    assert stable("Zustellung heute 15:15 – 17:15 Uhr") == stable(
        "Zustellung heute 15:30 bis 17:30 Uhr"
    )


def test_other_day_or_status_is_a_change():
    assert stable("Zustellung heute 15:15 - 17:15") != stable(
        "Zustellung morgen 15:15 - 17:15"
    )
    assert stable("In Zustellung. Zustellung heute 15:15 - 17:15") != stable(
        "Zugestellt"
    )
    assert stable("Zustellung heute 15:15 - 17:15") != stable("Zustellung heute")


def test_stop_count_still_ignored():
    assert stable("In Zustellung. 5 Stopps entfernt") == stable(
        "In Zustellung. 2 Stopps entfernt"
    )
