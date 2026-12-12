"""Explicit test locations, never shipped as customer configuration."""

STATIONS = [
    {"stationId": "0", "name": "St. Kilda TOTH", "enabled": True,
     "dataSource": "simulator", "devices": ["WindSonic", "Boltek EFM-100", "MaxiMet GMX300"]},
    {"stationId": "1", "name": "St. Kilda BOTH", "enabled": True,
     "dataSource": "live", "devices": ["WindSonic"]},
    {"stationId": "2", "name": "RCB", "enabled": True,
     "dataSource": "live", "devices": ["WindSonic"]},
]
