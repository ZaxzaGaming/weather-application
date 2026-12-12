"""Program/data separation with an explicit, versioned installed-data format."""

import json
import os
from pathlib import Path


PROGRAM_DIR = Path(__file__).resolve().parent
_configured_data = os.environ.get("WEATHER_DATA_DIR")
if _configured_data and not Path(_configured_data).is_absolute():
    raise ValueError("WEATHER_DATA_DIR must be an absolute path")
DATA_DIR = Path(_configured_data).resolve() if _configured_data else PROGRAM_DIR
INSTALLED = bool(_configured_data)
DATA_VERSION = 1


def initialize_data_directory(directory=DATA_DIR):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / "data-format.json"
    expected = {"format": "weather-app-data", "version": DATA_VERSION}
    if marker.exists():
        if json.loads(marker.read_text(encoding="utf-8")) != expected:
            raise ValueError("Unsupported data format; use a compatible release or restore a backup")
    elif INSTALLED or directory != PROGRAM_DIR:
        with marker.open("x", encoding="utf-8") as target:
            json.dump(expected, target)
            target.write("\n")
    return directory
