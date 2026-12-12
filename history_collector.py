import os
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from history_store import DEFAULT_STATION_ID, DEFAULT_STATION_NAME, HistoryStore
from app_paths import DATA_DIR
from station_config import simulator_feed_path


WEATHER_FILE = os.environ.get(
    "WEATHER_SIMULATOR_XML",
    str(simulator_feed_path(DATA_DIR, os.environ.get("WEATHER_SIMULATOR_STATION_ID", "0"))),
)
DATABASE_FILE = str(DATA_DIR / "history_simulator.sqlite3")
SIMULATOR_STATION_ID = os.environ.get(
    "WEATHER_SIMULATOR_STATION_ID",
    DEFAULT_STATION_ID,
)
SIMULATOR_STATION_NAME = os.environ.get(
    "WEATHER_SIMULATOR_STATION_NAME",
    DEFAULT_STATION_NAME,
)


def ingest_weather_file(
    weather_path=WEATHER_FILE,
    store=None,
    station_id=SIMULATOR_STATION_ID,
    station_name=SIMULATOR_STATION_NAME,
):
    root = ET.parse(weather_path).getroot()
    timestamp = root.findtext("timestamp")
    if not timestamp:
        raise ValueError("weather feed is missing its timestamp")

    wind = root.find("wind")
    readings = {
        "windSpeed": wind.findtext("speed") if wind is not None else None,
        "windDirection": wind.findtext("direction") if wind is not None else None,
        "electricField": root.findtext("electricField"),
        "temperature": root.findtext("temperature"),
        "humidity": root.findtext("humidity"),
        "pressure": root.findtext("pressure"),
    }

    history_store = store or HistoryStore(DATABASE_FILE)
    return history_store.record_reading(
        station_id,
        station_name,
        timestamp,
        readings,
    )


def main():
    store = HistoryStore(DATABASE_FILE)
    inserted = ingest_weather_file(store=store)
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
    removed = store.prune_before(cutoff)
    print("Station reading stored" if inserted else "Duplicate station reading skipped")
    if removed["readings"]:
        print(f"Pruned {removed['readings']} simulator readings older than 10 minutes")


if __name__ == "__main__":
    main()
