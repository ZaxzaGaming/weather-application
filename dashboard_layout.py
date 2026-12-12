import json
import os
import re
import tempfile
import threading
from pathlib import Path


WIDGET_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
STATION_ID = re.compile(r"^[A-Za-z0-9_-]{0,40}$")
MAX_WIDGETS = 50
MAX_LAYOUTS = 10
DEFAULT_NAME = "Default"
# Keep these widget types in sync with WIDGET_TYPES in app.js.
STATION_WIDGET_TYPES = (
    "wind-direction", "wind-direction-trend", "wind-speed", "wind-speed-trend",
    "environmental", "active-alerts", "sensor-events",
)
WIDGET_TYPES = frozenset((*STATION_WIDGET_TYPES, "station-overview", "station-health"))


def station_ids_for_user(state, username, first_live_station):
    assigned = state["assignments"].get(username.lower()) or [state["active"]]
    allowed = set()
    for name in assigned:
        layout = state["layouts"].get(name)
        if layout is None:
            continue
        widgets = [widget for widget in layout["widgets"] if widget["type"] in WIDGET_TYPES]
        if not widgets:
            widgets = [
                {"id": widget_type, "type": widget_type, "station": ""}
                for widget_type in STATION_WIDGET_TYPES
            ]
        hidden = set(layout["hidden"])
        for widget in widgets:
            if widget["type"] in STATION_WIDGET_TYPES and widget["id"] not in hidden:
                station_id = widget["station"] or first_live_station
                if station_id:
                    allowed.add(station_id)
    return allowed


def validate_order(order):
    if not isinstance(order, list) or len(order) > MAX_WIDGETS:
        raise ValueError("order must be an array of widget IDs")
    if any(not isinstance(item, str) or not WIDGET_ID.match(item) for item in order):
        raise ValueError("order contains an invalid widget ID")
    if len(set(order)) != len(order):
        raise ValueError("order contains duplicate widget IDs")
    return list(order)


def validate_widget(widget):
    if not isinstance(widget, dict):
        raise ValueError("each widget must be an object")
    instance_id = widget.get("id")
    widget_type = widget.get("type")
    station = widget.get("station", "")
    if station is None:
        station = ""
    if not isinstance(instance_id, str) or not WIDGET_ID.match(instance_id):
        raise ValueError("widget has an invalid instance ID")
    if not isinstance(widget_type, str) or not WIDGET_ID.match(widget_type):
        raise ValueError("widget has an invalid type")
    if not isinstance(station, str) or not STATION_ID.match(station):
        raise ValueError("widget has an invalid station ID")
    return {"id": instance_id, "type": widget_type, "station": station}


def validate_widgets(widgets):
    if not isinstance(widgets, list) or len(widgets) > MAX_WIDGETS:
        raise ValueError(f"widgets must be an array of up to {MAX_WIDGETS} entries")
    cleaned = [validate_widget(widget) for widget in widgets]
    if len({widget["id"] for widget in cleaned}) != len(cleaned):
        raise ValueError("widgets contain duplicate instance IDs")
    return cleaned


def widgets_from_order(order):
    """Convert a legacy widget-ID order into station-unbound widget entries."""
    return [
        {"id": widget_id, "type": widget_id, "station": ""}
        for widget_id in validate_order(order)
    ]


def validate_layout(layout):
    if not isinstance(layout, dict):
        raise ValueError("layout must be an object")
    if "widgets" in layout:
        widgets = validate_widgets(layout["widgets"])
    else:
        widgets = widgets_from_order(layout.get("order", []))
    return {
        "widgets": widgets,
        "hidden": validate_order(layout.get("hidden", [])),
    }


def validate_state(layouts, active):
    if not isinstance(layouts, dict) or not 1 <= len(layouts) <= MAX_LAYOUTS:
        raise ValueError(f"between 1 and {MAX_LAYOUTS} layouts are required")
    cleaned = {}
    for name, layout in layouts.items():
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
            raise ValueError("layout names must be 1-40 characters")
        cleaned[name.strip()] = validate_layout(layout)
    if len(cleaned) != len(layouts):
        raise ValueError("layout names must be unique")
    if active not in cleaned:
        raise ValueError("active layout does not exist")
    return cleaned, active


def _normalise_assignment(value, layouts):
    """Return the subset of assigned layout names that still exist."""
    names = [value] if isinstance(value, str) else value
    if not isinstance(names, list):
        return []
    cleaned = []
    for name in names:
        if isinstance(name, str) and name in layouts and name not in cleaned:
            cleaned.append(name)
    return cleaned


def _layout_with_order(layout):
    return {**layout, "order": [widget["id"] for widget in layout["widgets"]]}


class DashboardLayoutStore:
    """Shared dashboard layouts (widget instances bound to stations) set by administrators."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def get_state(self):
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if "layouts" in data:
                    layouts, active = validate_state(data["layouts"], data.get("active"))
                else:
                    layouts = {DEFAULT_NAME: validate_layout({"order": data.get("order", [])})}
                    active = DEFAULT_NAME
            except (OSError, ValueError, AttributeError, TypeError):
                layouts = {DEFAULT_NAME: {"widgets": [], "hidden": []}}
                active = DEFAULT_NAME
                data = {}
        raw = data.get("assignments") if isinstance(data, dict) else None
        assignments = {
            str(user): names
            for user, value in raw.items()
            if (names := _normalise_assignment(value, layouts))
        } if isinstance(raw, dict) else {}
        layouts = {name: _layout_with_order(layout) for name, layout in layouts.items()}
        return {
            "layouts": layouts, "active": active,
            "assignments": assignments, **layouts[active],
        }

    def get_order(self):
        return self.get_state()["order"]

    def save_order(self, order):
        """Reorder the active layout by instance ID (legacy API); unknown IDs become new widgets."""
        order = validate_order(order)
        state = self.get_state()
        layouts = state["layouts"]
        existing = {widget["id"]: widget for widget in layouts[state["active"]]["widgets"]}
        layouts[state["active"]]["widgets"] = [
            existing.get(widget_id, {"id": widget_id, "type": widget_id, "station": ""})
            for widget_id in order
        ]
        saved = self.save_state(layouts, state["active"])
        return saved["layouts"][state["active"]]["order"]

    def save_state(self, layouts, active):
        layouts, active = validate_state(layouts, active)
        assignments = {
            user: names for user, value in self.get_state()["assignments"].items()
            if (names := _normalise_assignment(value, layouts))
        }
        return self._write(layouts, active, assignments)

    def set_assignment(self, username, names):
        username = str(username).strip().lower()
        if not username or len(username) > 128:
            raise ValueError("invalid username")
        state = self.get_state()
        assignments = state["assignments"]
        if names in (None, ""):
            names = []
        elif isinstance(names, str):
            names = [names]
        if not isinstance(names, list):
            raise ValueError("assigned layouts must be a list of layout names")
        cleaned = []
        for name in names:
            if not isinstance(name, str) or name not in state["layouts"]:
                raise ValueError("layout does not exist")
            if name not in cleaned:
                cleaned.append(name)
        if cleaned:
            assignments[username] = cleaned
        else:
            assignments.pop(username, None)
        return self._write(
            {name: {"widgets": layout["widgets"], "hidden": layout["hidden"]}
             for name, layout in state["layouts"].items()},
            state["active"], assignments,
        )

    def _write(self, layouts, active, assignments):
        stored = {
            name: {"widgets": layout["widgets"], "hidden": layout["hidden"]}
            for name, layout in layouts.items()
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(
                dir=self.path.parent, prefix=self.path.name, suffix=".tmp",
            )
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as target:
                    json.dump({"layouts": stored, "active": active, "assignments": assignments}, target)
                os.replace(temporary, self.path)
            except BaseException:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
                raise
        layouts = {name: _layout_with_order(layout) for name, layout in stored.items()}
        return {
            "layouts": layouts, "active": active,
            "assignments": assignments, **layouts[active],
        }
