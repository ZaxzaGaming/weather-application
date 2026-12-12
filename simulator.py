import os
import sys
import time
import signal
import random
import atexit

import xml.etree.ElementTree as ET

from datetime import datetime, timezone
from app_paths import DATA_DIR
from station_config import simulator_feed_path

# ==================================================
# CONFIGURATION
# ==================================================

UPDATE_INTERVAL = 1
SIMULATE_SENSOR_FAILURES = os.environ.get(
    "WEATHER_SIMULATOR_SENSOR_FAILURES",
    "",
).strip().lower() in {"1", "true", "yes"}

WEATHER_XML = os.environ.get(
    "WEATHER_SIMULATOR_XML",
    str(simulator_feed_path(DATA_DIR, os.environ.get("WEATHER_SIMULATOR_STATION_ID", "0"))),
)
os.makedirs(os.path.dirname(os.path.abspath(WEATHER_XML)), exist_ok=True)

sensor_failures = {

    "windDirection": False,
    "windSpeed": False,
    "temperature": False,
    "humidity": False,
    "pressure": False,
    "electricField": False
}

def update_sensor_failures():

    global sensor_failures

    if not SIMULATE_SENSOR_FAILURES:
        for sensor in sensor_failures:
            sensor_failures[sensor] = False
        return

    for sensor in sensor_failures:

        if sensor == "windSpeed":
            sensor_failures[sensor] = False
            continue

        #
        # Small chance a working sensor fails
        #

        if not sensor_failures[sensor]:

            if random.random() < 0.001:

                sensor_failures[sensor] = True

                print(
                    f"{sensor} FAILED"
                )

        #
        # Slightly higher chance a failed
        # sensor recovers
        #

        else:

            if random.random() < 0.005:

                sensor_failures[sensor] = False

                print(
                    f"{sensor} RESTORED"
                )

# ==================================================
# SHUTDOWN CONTROL
# ==================================================

running = True


def stop_handler(signum=None, frame=None):
    global running

    print("\nShutdown requested")

    running = False


signal.signal(
    signal.SIGINT,
    stop_handler
)

try:
    signal.signal(
        signal.SIGTERM,
        stop_handler
    )
except Exception:
    pass

if os.name == "nt":
    try:
        signal.signal(
            signal.SIGBREAK,
            stop_handler
        )
    except Exception:
        pass


def cleanup():
    print(
        "Simulator stopped"
    )


atexit.register(
    cleanup
)

# ==================================================
# INITIAL CONDITIONS
# ==================================================

wind_speed = 12.0
wind_direction = 180.0

temperature = 15.0
humidity = 75.0

pressure = 1013.2

electric_field = 1.5

storm_timer = 0

print(
    "Weather Simulator Started"
)

# ==================================================
# MAIN LOOP
# ==================================================

while running:

    try:

        #
        # RANDOM STORM START
        #

        if (
            storm_timer == 0
            and
            random.randint(
                1,
                600
            ) == 1
        ):
            storm_timer = 120

            print(
                "Storm Event Started"
            )

        #
        # STORM MODE
        #

        if storm_timer > 0:

            storm_timer -= 1

            wind_speed += random.uniform(
                -1,
                3
            )

            humidity += random.uniform(
                0,
                2
            )

            pressure += random.uniform(
                -0.2,
                0
            )

            electric_field += random.uniform(
                0,
                3
            )

        #
        # NORMAL WEATHER
        #

        else:

            wind_speed += random.uniform(
                -1,
                1
            )

            humidity += random.uniform(
                -0.5,
                0.5
            )

            pressure += random.uniform(
                -0.05,
                0.05
            )

            electric_field += random.uniform(
                -0.5,
                0.5
            )

        #
        # DIRECTION RANDOM WALK
        #

        wind_direction += random.uniform(
            -12,
            12
        )

        wind_direction %= 360

        #
        # TEMPERATURE
        #

        temperature += random.uniform(
            -0.15,
            0.15
        )

        #
        # LIMITS
        #

        wind_speed = max(
            0,
            min(
                60,
                wind_speed
            )
        )

        temperature = max(
            -20,
            min(
                45,
                temperature
            )
        )

        humidity = max(
            20,
            min(
                100,
                humidity
            )
        )

        pressure = max(
            980,
            min(
                1045,
                pressure
            )
        )

        electric_field = max(
            -25,
            min(
                25,
                electric_field
            )
        )
        #
        # UPDATE SENSOR FAILURES
        #

        update_sensor_failures()
        print(sensor_failures)

        #
        # XML BUILD
        #

        root = ET.Element(
            "weather"
        )

        ET.SubElement(
            root,
            "timestamp"
        ).text = (
            datetime
            .now(
                timezone.utc
            )
            .isoformat()
        )

        if not sensor_failures["electricField"]:

            ET.SubElement(
                root,
                "electricField"
            ).text = (
                f"{electric_field:.1f}"
            )

        wind = ET.SubElement(
            root,
            "wind"
        )

        if not sensor_failures["windSpeed"]:

            ET.SubElement(
                wind,
                "speed"
            ).text = (
                f"{wind_speed:.1f}"
            )

        if not sensor_failures["windDirection"]:

            ET.SubElement(
                wind,
                "direction"
            ).text = (
                f"{wind_direction:.0f}"
            )

        if not sensor_failures["temperature"]:

            ET.SubElement(
                root,
                "temperature"
            ).text = (
                f"{temperature:.1f}"
            )

        if not sensor_failures["humidity"]:

            ET.SubElement(
                root,
                "humidity"
            ).text = (
                f"{humidity:.1f}"
            )

        if not sensor_failures["pressure"]:

            ET.SubElement(
                root,
                "pressure"
            ).text = (
            f"{pressure:.1f}"
            )

        ET.SubElement(
            root,
            "status"
        ).text = (
            "ONLINE"
        )

        #
        # SAFE FILE WRITE
        #

        temp_file = (
            WEATHER_XML +
            ".tmp"
        )

        tree = ET.ElementTree(
            root
        )

        tree.write(
            temp_file,
            encoding="utf-8",
            xml_declaration=True
        )

        os.replace(
            temp_file,
            WEATHER_XML
        )

        #
        # CONSOLE OUTPUT
        #

        failed = [

            sensor

            for sensor, state
            in sensor_failures.items()

            if state
        ]

        print(
            f"WS:{wind_speed:5.1f}kts  "
            f"WD:{wind_direction:6.1f}°  "
            f"T:{temperature:4.1f}°C  "
            f"RH:{humidity:5.1f}%  "
            f"P:{pressure:6.1f}hPa  "
            f"EF:{electric_field:5.1f}kV/m  "
            f"FAILED:{','.join(failed) if failed else 'NONE'}"
        )

        time.sleep(
            UPDATE_INTERVAL
        )

    except Exception as ex:

        print(
            f"SIMULATOR ERROR: {ex}"
        )

        time.sleep(2)

# ==================================================
# SHUTDOWN STATUS
# ==================================================

try:

    root = ET.Element(
        "weather"
    )

    ET.SubElement(
        root,
        "status"
    ).text = (
        "OFFLINE"
    )

    tree = ET.ElementTree(
        root
    )

    tree.write(
        WEATHER_XML,
        encoding="utf-8",
        xml_declaration=True
    )

except Exception:
    pass

print(
    "Simulator exited cleanly"
)

sys.exit(0)