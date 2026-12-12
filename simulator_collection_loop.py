import subprocess
import sys
import time

print(
    "Simulator Collection Loop Started"
)

while True:

    try:

        subprocess.run(
            [
                sys.executable,
                "history_collector.py"
            ],
            check=False
        )

    except Exception as ex:

        print(
            f"Simulator Collection Error: {ex}"
        )

    time.sleep(1)