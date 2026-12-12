import gzip
import math
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_STATION_ID = "0"
DEFAULT_STATION_NAME = "Diagnostic station"
READING_FIELDS = {
    "windSpeed": "wind_speed",
    "windDirection": "wind_direction",
    "electricField": "electric_field",
    "temperature": "temperature",
    "humidity": "humidity",
    "pressure": "pressure",
}


def normalize_timestamp(value):
    if isinstance(value, datetime):
        timestamp = value
    else:
        text = str(value or "").strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        timestamp = datetime.fromisoformat(text)

    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)

    return timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def numeric_value(value):
    if value is None or value == "":
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return number if math.isfinite(number) else None


class HistoryStore:
    def __init__(self, database_path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.database_path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 10000")
            with connection:
                yield connection

    def _initialize(self):
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS stations (
                    station_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS readings (
                    station_id TEXT NOT NULL REFERENCES stations(station_id),
                    timestamp TEXT NOT NULL,
                    wind_speed REAL,
                    wind_direction REAL,
                    electric_field REAL,
                    temperature REAL,
                    humidity REAL,
                    pressure REAL,
                    PRIMARY KEY (station_id, timestamp)
                );

                CREATE INDEX IF NOT EXISTS readings_by_time
                    ON readings(timestamp);

                CREATE TABLE IF NOT EXISTS sensor_state (
                    station_id TEXT NOT NULL REFERENCES stations(station_id),
                    sensor_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    value REAL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (station_id, sensor_id)
                );

                CREATE TABLE IF NOT EXISTS station_health (
                    station_id TEXT PRIMARY KEY REFERENCES stations(station_id),
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS alert_state (
                    station_id TEXT NOT NULL REFERENCES stations(station_id),
                    sensor_id TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    value REAL,
                    threshold REAL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (station_id, sensor_id)
                );

                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    station_id TEXT NOT NULL REFERENCES stations(station_id),
                    timestamp TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    sensor_id TEXT NOT NULL,
                    severity TEXT,
                    value REAL,
                    threshold REAL,
                    UNIQUE (station_id, timestamp, event_type, sensor_id)
                );

                CREATE INDEX IF NOT EXISTS events_by_station_time
                    ON events(station_id, timestamp);

                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

            migrated = connection.execute(
                "SELECT 1 FROM metadata WHERE key LIKE 'legacy_%' LIMIT 1"
            ).fetchone()
            if migrated:
                self._dedupe_sensor_transitions(connection)

    @staticmethod
    def _dedupe_sensor_transitions(connection, cleanup_key="legacy_sensor_event_cleanup_v2"):
        if connection.execute(
            "SELECT 1 FROM metadata WHERE key = ?",
            (cleanup_key,),
        ).fetchone():
            return

        rows = connection.execute(
            """
            SELECT event_id, station_id, sensor_id, event_type
            FROM events
            WHERE event_type IN ('SENSOR_LOSS', 'SENSOR_RESTORED')
            ORDER BY station_id, sensor_id, timestamp, event_id
            """
        ).fetchall()
        previous_status = {}
        duplicate_ids = []

        for row in rows:
            key = (row["station_id"], row["sensor_id"])
            status = "FAILED" if row["event_type"] == "SENSOR_LOSS" else "OK"
            if previous_status.get(key) == status:
                duplicate_ids.append((row["event_id"],))
            else:
                previous_status[key] = status

        if duplicate_ids:
            connection.executemany(
                "DELETE FROM events WHERE event_id = ?",
                duplicate_ids,
            )

        connection.execute(
            "INSERT INTO metadata (key, value) VALUES (?, ?)",
            (cleanup_key, datetime.now(timezone.utc).isoformat()),
        )

    @staticmethod
    def _ensure_station(connection, station_id, name, timestamp):
        station_id = str(station_id or "").strip()
        name = str(name or station_id).strip()
        if not station_id:
            raise ValueError("station_id must not be empty")

        connection.execute(
            """
            INSERT INTO stations (station_id, name, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(station_id) DO UPDATE SET name =
                CASE
                    WHEN excluded.name = excluded.station_id THEN stations.name
                    ELSE excluded.name
                END
            """,
            (station_id, name, timestamp),
        )
        return station_id

    @staticmethod
    def _insert_event(
        connection,
        station_id,
        timestamp,
        event_type,
        sensor_id,
        severity=None,
        value=None,
        threshold=None,
    ):
        connection.execute(
            """
            INSERT OR IGNORE INTO events
                (station_id, timestamp, event_type, sensor_id, severity, value, threshold)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (station_id, timestamp, event_type, sensor_id, severity, value, threshold),
        )

    @staticmethod
    def _reading_values(values):
        return {
            column: numeric_value(values.get(field))
            for field, column in READING_FIELDS.items()
        }

    def record_reading(self, station_id, station_name, timestamp, values):
        normalized_time = normalize_timestamp(timestamp)
        clean_values = self._reading_values(values)
        columns = list(clean_values)

        with self._connect() as connection:
            self._ensure_station(connection, station_id, station_name, normalized_time)
            cursor = connection.execute(
                f"""
                INSERT OR IGNORE INTO readings
                    (station_id, timestamp, {", ".join(columns)})
                VALUES (?, ?, {", ".join("?" for _ in columns)})
                """,
                (station_id, normalized_time, *(clean_values[column] for column in columns)),
            )

            if cursor.rowcount == 0:
                return False

            for sensor_id, column in READING_FIELDS.items():
                value = clean_values[column]
                status = "OK" if value is not None else "FAILED"
                previous = connection.execute(
                    "SELECT status FROM sensor_state WHERE station_id = ? AND sensor_id = ?",
                    (station_id, sensor_id),
                ).fetchone()

                if previous is None and status == "FAILED":
                    self._insert_event(
                        connection,
                        station_id,
                        normalized_time,
                        "SENSOR_LOSS",
                        sensor_id,
                        value=value,
                    )
                elif previous is not None and previous["status"] != status:
                    event_type = "SENSOR_LOSS" if status == "FAILED" else "SENSOR_RESTORED"
                    self._insert_event(
                        connection,
                        station_id,
                        normalized_time,
                        event_type,
                        sensor_id,
                        value=value,
                    )

                connection.execute(
                    """
                    INSERT INTO sensor_state (station_id, sensor_id, status, value, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(station_id, sensor_id) DO UPDATE SET
                        status = excluded.status,
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (station_id, sensor_id, status, value, normalized_time),
                )

            return True

    def migrate_legacy(self, history_files, event_files=(), alert_files=()):
        migration_key = "legacy_xml_migration_v1"
        imported = 0
        imported_events = False

        with self._connect() as connection:
            for source_path in history_files:
                path = Path(source_path)
                if not path.is_file():
                    continue

                source_key = "legacy_history:" + str(path.resolve())
                if connection.execute(
                    "SELECT 1 FROM metadata WHERE key = ?",
                    (source_key,),
                ).fetchone():
                    continue

                opener = gzip.open if path.suffix == ".gz" else open
                try:
                    with opener(path, "rb") as source:
                        for _, element in ET.iterparse(source, events=("end",)):
                            if element.tag != "reading":
                                continue
                            timestamp = element.findtext("timestamp")
                            if timestamp:
                                values = {
                                    field: element.findtext(field)
                                    for field in READING_FIELDS
                                }
                                try:
                                    imported += self._insert_legacy_reading(
                                        connection,
                                        timestamp,
                                        values,
                                    )
                                except ValueError:
                                    pass
                            element.clear()
                    connection.execute(
                        "INSERT INTO metadata (key, value) VALUES (?, ?)",
                        (source_key, datetime.now(timezone.utc).isoformat()),
                    )
                except (OSError, ET.ParseError):
                    continue

            for source_path in event_files:
                path = Path(source_path)
                if not path.is_file():
                    continue

                source_key = "legacy_events:" + str(path.resolve())
                if connection.execute(
                    "SELECT 1 FROM metadata WHERE key = ?",
                    (source_key,),
                ).fetchone():
                    continue

                try:
                    for _, element in ET.iterparse(path, events=("end",)):
                        if element.tag != "event":
                            continue
                        timestamp = element.findtext("timestamp") or element.findtext("time")
                        event_type = (element.findtext("type") or "").upper()
                        sensor_id = element.findtext("sensor") or "unknown"
                        if timestamp and event_type in {"LOSS", "RESTORED"}:
                            try:
                                normalized_time = normalize_timestamp(timestamp)
                            except ValueError:
                                element.clear()
                                continue
                            self._ensure_station(
                                connection,
                                DEFAULT_STATION_ID,
                                DEFAULT_STATION_NAME,
                                normalized_time,
                            )
                            self._insert_event(
                                connection,
                                DEFAULT_STATION_ID,
                                normalized_time,
                                "SENSOR_" + event_type,
                                sensor_id,
                            )
                        element.clear()
                    connection.execute(
                        "INSERT INTO metadata (key, value) VALUES (?, ?)",
                        (source_key, datetime.now(timezone.utc).isoformat()),
                    )
                    imported_events = True
                except (OSError, ET.ParseError):
                    continue

            for source_path in alert_files:
                path = Path(source_path)
                if not path.is_file():
                    continue

                source_key = "legacy_alerts:" + str(path.resolve())
                if connection.execute(
                    "SELECT 1 FROM metadata WHERE key = ?",
                    (source_key,),
                ).fetchone():
                    continue

                try:
                    for _, alert in ET.iterparse(path, events=("end",)):
                        if alert.tag != "alert":
                            continue

                        timestamp = alert.findtext("timestamp")
                        sensor_id = alert.findtext("sensor") or "unknown"
                        severity = (alert.findtext("severity") or "WARNING").upper()
                        if severity == "HAZARDOUS":
                            severity = "DANGEROUS"
                        value = numeric_value(alert.findtext("reading"))
                        threshold = numeric_value(alert.findtext("threshold"))

                        if timestamp and severity in {"WARNING", "DANGEROUS"}:
                            try:
                                normalized_time = normalize_timestamp(timestamp)
                            except ValueError:
                                alert.clear()
                                continue

                            self._ensure_station(
                                connection,
                                DEFAULT_STATION_ID,
                                DEFAULT_STATION_NAME,
                                normalized_time,
                            )
                            self._insert_event(
                                connection,
                                DEFAULT_STATION_ID,
                                normalized_time,
                                "ALERT_RECORDED",
                                sensor_id,
                                severity,
                                value,
                                threshold,
                            )
                        alert.clear()

                    connection.execute(
                        "INSERT INTO metadata (key, value) VALUES (?, ?)",
                        (source_key, datetime.now(timezone.utc).isoformat()),
                    )
                    imported_events = True
                except (OSError, ET.ParseError):
                    continue

            if imported_events:
                connection.execute(
                    "DELETE FROM metadata WHERE key = 'legacy_sensor_event_cleanup_v2'"
                )
            self._dedupe_sensor_transitions(connection)

            connection.execute(
                "INSERT OR IGNORE INTO metadata (key, value) VALUES (?, ?)",
                (migration_key, datetime.now(timezone.utc).isoformat()),
            )

        return imported

    def _insert_legacy_reading(self, connection, timestamp, values):
        normalized_time = normalize_timestamp(timestamp)
        clean_values = self._reading_values(values)
        columns = list(clean_values)
        self._ensure_station(
            connection,
            DEFAULT_STATION_ID,
            DEFAULT_STATION_NAME,
            normalized_time,
        )
        cursor = connection.execute(
            f"""
            INSERT OR IGNORE INTO readings
                (station_id, timestamp, {", ".join(columns)})
            VALUES (?, ?, {", ".join("?" for _ in columns)})
            """,
            (
                DEFAULT_STATION_ID,
                normalized_time,
                *(clean_values[column] for column in columns),
            ),
        )
        return cursor.rowcount

    @staticmethod
    def _row_to_reading(row):
        return {
            "stationId": row["station_id"],
            "timestamp": row["timestamp"],
            "windSpeed": row["wind_speed"],
            "windDirection": row["wind_direction"],
            "electricField": row["electric_field"],
            "temperature": row["temperature"],
            "humidity": row["humidity"],
            "pressure": row["pressure"],
        }

    def get_history(self, station_id, start=None, end=None, limit=5000):
        clauses = ["station_id = ?"]
        parameters = [station_id]

        if start is not None:
            clauses.append("timestamp >= ?")
            parameters.append(normalize_timestamp(start))
        if end is not None:
            clauses.append("timestamp <= ?")
            parameters.append(normalize_timestamp(end))

        try:
            row_limit = min(max(int(limit), 1), 10000)
        except (TypeError, ValueError):
            row_limit = 5000

        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM readings
                WHERE {" AND ".join(clauses)}
                ORDER BY timestamp ASC
                LIMIT ?
                """,
                (*parameters, row_limit),
            ).fetchall()
        return [self._row_to_reading(row) for row in rows]

    def export_station_rows(self, station_id):
        with self._connect() as connection:
            readings = connection.execute(
                "SELECT * FROM readings WHERE station_id = ? ORDER BY timestamp ASC",
                (station_id,),
            ).fetchall()
            events = connection.execute(
                "SELECT * FROM events WHERE station_id = ? ORDER BY timestamp ASC, event_id ASC",
                (station_id,),
            ).fetchall()
        return [self._row_to_reading(row) for row in readings], [dict(row) for row in events]

    def delete_station(self, station_id):
        with self._connect() as connection:
            for table in (
                "readings",
                "events",
                "sensor_state",
                "alert_state",
                "station_health",
                "stations",
            ):
                connection.execute(
                    f"DELETE FROM {table} WHERE station_id = ?",
                    (station_id,),
                )

    def prune_before(self, cutoff):
        normalized_cutoff = normalize_timestamp(cutoff)
        removed = {}
        with self._connect() as connection:
            for table, timestamp_column in (
                ("readings", "timestamp"),
                ("events", "timestamp"),
                ("sensor_state", "updated_at"),
                ("alert_state", "updated_at"),
                ("station_health", "updated_at"),
            ):
                cursor = connection.execute(
                    f"DELETE FROM {table} WHERE {timestamp_column} < ?",
                    (normalized_cutoff,),
                )
                removed[table] = cursor.rowcount
        return removed

    def nearest_reading(self, station_id, timestamp):
        normalized_time = normalize_timestamp(timestamp)
        with self._connect() as connection:
            before = connection.execute(
                """
                SELECT * FROM readings
                WHERE station_id = ? AND timestamp <= ?
                ORDER BY timestamp DESC LIMIT 1
                """,
                (station_id, normalized_time),
            ).fetchone()
            after = connection.execute(
                """
                SELECT * FROM readings
                WHERE station_id = ? AND timestamp >= ?
                ORDER BY timestamp ASC LIMIT 1
                """,
                (station_id, normalized_time),
            ).fetchone()

        if before is None:
            return self._row_to_reading(after) if after else None
        if after is None:
            return self._row_to_reading(before)

        before_distance = abs(
            (datetime.fromisoformat(normalized_time) - datetime.fromisoformat(before["timestamp"])).total_seconds()
        )
        after_distance = abs(
            (datetime.fromisoformat(after["timestamp"]) - datetime.fromisoformat(normalized_time)).total_seconds()
        )
        return self._row_to_reading(before if before_distance <= after_distance else after)

    def thin_readings_before(self, cutoff, bucket_seconds=60):
        """Replace readings older than cutoff with one averaged row per bucket."""
        if bucket_seconds <= 0 or 86400 % bucket_seconds:
            raise ValueError("bucket_seconds must divide a day evenly")

        cutoff_epoch = (
            int(datetime.fromisoformat(normalize_timestamp(cutoff)).timestamp())
            // bucket_seconds * bucket_seconds
        )
        cutoff_text = normalize_timestamp(datetime.fromtimestamp(cutoff_epoch, timezone.utc))
        mark_key = f"thinned_through_{bucket_seconds}"

        with self._connect() as connection:
            mark = connection.execute(
                "SELECT value FROM metadata WHERE key = ?", (mark_key,)
            ).fetchone()
            first = connection.execute(
                "SELECT MIN(timestamp) FROM readings WHERE timestamp < ?",
                (cutoff_text,),
            ).fetchone()[0]

        if first is None:
            return 0

        # Only look at data newer than the previous run; older data is already thinned.
        start_epoch = int(datetime.fromisoformat(first).timestamp())
        if mark is not None:
            start_epoch = max(start_epoch, int(mark["value"]))
        window_start = start_epoch // 86400 * 86400
        removed = 0

        while window_start < cutoff_epoch:
            window_end = min(window_start + 86400, cutoff_epoch)
            removed += self._thin_window(
                normalize_timestamp(datetime.fromtimestamp(window_start, timezone.utc)),
                normalize_timestamp(datetime.fromtimestamp(window_end, timezone.utc)),
                bucket_seconds,
            )
            window_start = window_end

        with self._connect() as connection:
            connection.execute(
                "INSERT INTO metadata(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (mark_key, str(cutoff_epoch)),
            )
        return removed

    def _thin_window(self, start_text, end_text, bucket_seconds):
        columns = list(READING_FIELDS.values())
        removed = 0
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT station_id, timestamp, {", ".join(columns)}
                FROM readings
                WHERE timestamp >= ? AND timestamp < ?
                ORDER BY station_id, timestamp
                """,
                (start_text, end_text),
            ).fetchall()

            groups = {}
            for row in rows:
                epoch = int(datetime.fromisoformat(row["timestamp"]).timestamp())
                groups.setdefault((row["station_id"], epoch // bucket_seconds), []).append(row)

            for (station_id, bucket), group in groups.items():
                if len(group) < 2:
                    continue

                merged = {}
                for column in columns:
                    values = [row[column] for row in group if row[column] is not None]
                    if not values:
                        merged[column] = None
                    elif column == "wind_direction":
                        sin_total = sum(math.sin(math.radians(value)) for value in values)
                        cos_total = sum(math.cos(math.radians(value)) for value in values)
                        merged[column] = math.degrees(math.atan2(sin_total, cos_total)) % 360
                    else:
                        merged[column] = sum(values) / len(values)

                connection.executemany(
                    "DELETE FROM readings WHERE station_id = ? AND timestamp = ?",
                    [(station_id, row["timestamp"]) for row in group],
                )
                connection.execute(
                    f"""
                    INSERT INTO readings(station_id, timestamp, {", ".join(columns)})
                    VALUES (?, ?, {", ".join("?" for _ in columns)})
                    """,
                    (
                        station_id,
                        normalize_timestamp(
                            datetime.fromtimestamp(bucket * bucket_seconds, timezone.utc)
                        ),
                        *[merged[column] for column in columns],
                    ),
                )
                removed += len(group) - 1
        return removed

    def compact(self):
        """Return freed disk space to the operating system after deleting rows."""
        before = self.file_size_bytes()
        connection = sqlite3.connect(self.database_path, timeout=60, isolation_level=None)
        try:
            connection.execute("PRAGMA busy_timeout = 60000")
            connection.execute("VACUUM")
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            connection.close()
        return max(before - self.file_size_bytes(), 0)

    def file_size_bytes(self):
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += Path(str(self.database_path) + suffix).stat().st_size
            except OSError:
                pass
        return total

    def get_storage_stats(self):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT s.station_id, s.name, COUNT(r.timestamp) AS readings,
                    MIN(r.timestamp) AS first_reading
                FROM stations s
                LEFT JOIN readings r ON r.station_id = s.station_id
                GROUP BY s.station_id, s.name
                ORDER BY s.station_id
                """
            ).fetchall()

        total_bytes = self.file_size_bytes()
        total_readings = sum(row["readings"] for row in rows)
        return {
            "databaseBytes": total_bytes,
            "totalReadings": total_readings,
            "stations": [
                {
                    "stationId": row["station_id"],
                    "name": row["name"],
                    "readings": row["readings"],
                    "firstReading": row["first_reading"],
                    # Approximate: the file is shared, so split it by reading count.
                    "approximateBytes": (
                        round(total_bytes * row["readings"] / total_readings)
                        if total_readings else 0
                    ),
                }
                for row in rows
            ],
        }

    def backup_to(self, destination):
        """Write a consistent copy of the database, safe while it is in use."""
        target = sqlite3.connect(destination)
        try:
            with self._connect() as source:
                source.backup(target)
        finally:
            target.close()

    @staticmethod
    def _wind_gust_summary(rows):
        # Peak gust = highest speed sample in the range (the 1 and 10 minute
        # gusts on the dashboard can never exceed it). Also the highest rolling
        # 1 and 10 minute average speeds.
        samples = [
            (
                datetime.fromisoformat(row["timestamp"]).timestamp(),
                row["timestamp"],
                row["wind_speed"],
                row["wind_direction"],
            )
            for row in rows
        ]
        summary = {"peakGust": None, "highestAverage1": None, "highestAverage10": None}
        if not samples:
            return summary

        peak = max(samples, key=lambda sample: sample[2])
        summary["peakGust"] = {
            "speed": peak[2],
            "direction": peak[3],
            "timestamp": peak[1],
        }

        for label, seconds in (("highestAverage1", 60), ("highestAverage10", 600)):
            best = None
            start = 0
            total = 0.0
            for index, (moment, stamp, speed, _) in enumerate(samples):
                total += speed
                while moment - samples[start][0] > seconds:
                    total -= samples[start][2]
                    start += 1
                average = total / (index - start + 1)
                if best is None or average > best["speed"]:
                    best = {"speed": average, "timestamp": stamp}
            summary[label] = best
        return summary
        return summary

    def get_report(self, station_id, start, end):
        normalized_start = normalize_timestamp(start)
        normalized_end = normalize_timestamp(end)
        if normalized_start > normalized_end:
            raise ValueError("report start must be before report end")

        aggregate_fields = [
            "COUNT(*) AS sample_count",
            "MIN(timestamp) AS first_reading",
            "MAX(timestamp) AS last_reading",
        ]
        for column in READING_FIELDS.values():
            aggregate_fields.extend([
                f"COUNT({column}) AS {column}_count",
                f"MIN({column}) AS {column}_minimum",
                f"MAX({column}) AS {column}_maximum",
                f"AVG({column}) AS {column}_average",
            ])

        with self._connect() as connection:
            station = connection.execute(
                "SELECT name FROM stations WHERE station_id = ?",
                (station_id,),
            ).fetchone()
            aggregate = connection.execute(
                f"""
                SELECT {", ".join(aggregate_fields)}
                FROM readings
                WHERE station_id = ? AND timestamp >= ? AND timestamp <= ?
                """,
                (station_id, normalized_start, normalized_end),
            ).fetchone()

            direction_values = connection.execute(
                """
                SELECT wind_direction FROM readings
                WHERE station_id = ? AND timestamp >= ? AND timestamp <= ?
                    AND wind_direction IS NOT NULL
                """,
                (station_id, normalized_start, normalized_end),
            )
            sin_total = 0.0
            cos_total = 0.0
            direction_count = 0
            for value_row in direction_values:
                radians = math.radians(value_row["wind_direction"])
                sin_total += math.sin(radians)
                cos_total += math.cos(radians)
                direction_count += 1

            event_rows = connection.execute(
                """
                SELECT event_type, COUNT(*) AS count
                FROM events
                WHERE station_id = ? AND timestamp >= ? AND timestamp <= ?
                GROUP BY event_type
                """,
                (station_id, normalized_start, normalized_end),
            ).fetchall()

        with self._connect() as connection:
            wind_rows = connection.execute(
                """
                SELECT timestamp, wind_speed, wind_direction FROM readings
                WHERE station_id = ? AND timestamp >= ? AND timestamp <= ?
                    AND wind_speed IS NOT NULL
                ORDER BY timestamp
                """,
                (station_id, normalized_start, normalized_end),
            ).fetchall()
        wind_gusts = self._wind_gust_summary(wind_rows)

        sample_count = aggregate["sample_count"]
        sensors = {}
        for sensor_id, column in READING_FIELDS.items():
            count = aggregate[f"{column}_count"]
            sensors[sensor_id] = {
                "count": count,
                "missing": sample_count - count,
                "minimum": aggregate[f"{column}_minimum"],
                "maximum": aggregate[f"{column}_maximum"],
                "average": aggregate[f"{column}_average"],
                "circularMean": None,
            }

        if direction_count:
            direction_mean = math.degrees(math.atan2(sin_total, cos_total)) % 360
            sensors["windDirection"]["circularMean"] = direction_mean

        event_counts = {row["event_type"]: row["count"] for row in event_rows}
        alert_transitions = sum(
            count for event_type, count in event_counts.items()
            if event_type.startswith("ALERT_")
        )
        sensor_transitions = sum(
            count for event_type, count in event_counts.items()
            if event_type.startswith("SENSOR_")
        )
        station_transitions = sum(
            count for event_type, count in event_counts.items()
            if event_type.startswith("STATION_")
        )

        return {
            "stationId": station_id,
            "stationName": station["name"] if station else station_id,
            "start": normalized_start,
            "end": normalized_end,
            "sampleCount": sample_count,
            "firstReading": aggregate["first_reading"],
            "lastReading": aggregate["last_reading"],
            "sensors": sensors,
            "windGusts": wind_gusts,
            "events": {
                "total": sum(event_counts.values()),
                "alertTransitions": alert_transitions,
                "sensorTransitions": sensor_transitions,
                "stationTransitions": station_transitions,
                "byType": event_counts,
            },
        }

    def get_events(self, station_id, start=None, end=None, limit=100, order="desc"):
        clauses = ["station_id = ?"]
        parameters = [station_id]
        if start is not None:
            clauses.append("timestamp >= ?")
            parameters.append(normalize_timestamp(start))
        if end is not None:
            clauses.append("timestamp <= ?")
            parameters.append(normalize_timestamp(end))

        direction = "ASC" if str(order).lower() == "asc" else "DESC"
        try:
            row_limit = min(max(int(limit), 1), 1000)
        except (TypeError, ValueError):
            row_limit = 100

        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM events
                WHERE {" AND ".join(clauses)}
                ORDER BY timestamp {direction}, event_id {direction}
                LIMIT ?
                """,
                (*parameters, row_limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_alert_state(self, station_id, timestamp, active_alerts):
        normalized_time = normalize_timestamp(timestamp)
        current = {}
        for alert in active_alerts:
            sensor_id = str(alert.get("sensor", "")).strip()
            severity = str(alert.get("severity", "")).upper()
            if not sensor_id or severity not in {"WARNING", "DANGEROUS"}:
                continue
            current[sensor_id] = {
                "severity": severity,
                "value": numeric_value(alert.get("value")),
                "threshold": numeric_value(alert.get("threshold")),
            }

        transitions = 0
        with self._connect() as connection:
            self._ensure_station(connection, station_id, station_id, normalized_time)
            previous_rows = connection.execute(
                "SELECT * FROM alert_state WHERE station_id = ?",
                (station_id,),
            ).fetchall()
            previous = {row["sensor_id"]: row for row in previous_rows}

            for sensor_id, old_state in previous.items():
                if sensor_id not in current:
                    self._insert_event(
                        connection,
                        station_id,
                        normalized_time,
                        "ALERT_CLEARED",
                        sensor_id,
                        old_state["severity"],
                        old_state["value"],
                        old_state["threshold"],
                    )
                    connection.execute(
                        "DELETE FROM alert_state WHERE station_id = ? AND sensor_id = ?",
                        (station_id, sensor_id),
                    )
                    transitions += 1

            for sensor_id, state in current.items():
                old_state = previous.get(sensor_id)
                if old_state is None:
                    event_type = "ALERT_TRIGGERED"
                elif old_state["severity"] != state["severity"]:
                    event_type = "ALERT_ESCALATED" if state["severity"] == "DANGEROUS" else "ALERT_CHANGED"
                else:
                    event_type = None

                if event_type:
                    self._insert_event(
                        connection,
                        station_id,
                        normalized_time,
                        event_type,
                        sensor_id,
                        state["severity"],
                        state["value"],
                        state["threshold"],
                    )
                    transitions += 1

                connection.execute(
                    """
                    INSERT INTO alert_state
                        (station_id, sensor_id, severity, value, threshold, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(station_id, sensor_id) DO UPDATE SET
                        severity = excluded.severity,
                        value = excluded.value,
                        threshold = excluded.threshold,
                        updated_at = excluded.updated_at
                    """,
                    (
                        station_id,
                        sensor_id,
                        state["severity"],
                        state["value"],
                        state["threshold"],
                        normalized_time,
                    ),
                )

        return transitions

    def get_stations(self, now=None, stale_after_seconds=30, warning_after_seconds=10):
        current_time = normalize_timestamp(now or datetime.now(timezone.utc))
        current_datetime = datetime.fromisoformat(current_time)
        with self._connect() as connection:
            stations = connection.execute(
                "SELECT * FROM stations ORDER BY name, station_id"
            ).fetchall()
            result = []

            for station in stations:
                first_last = connection.execute(
                    """
                    SELECT MIN(timestamp) AS first_seen, MAX(timestamp) AS last_seen
                    FROM readings WHERE station_id = ?
                    """,
                    (station["station_id"],),
                ).fetchone()
                last_reading = connection.execute(
                    """
                    SELECT * FROM readings
                    WHERE station_id = ? ORDER BY timestamp DESC LIMIT 1
                    """,
                    (station["station_id"],),
                ).fetchone()
                sensor_rows = connection.execute(
                    "SELECT sensor_id, status, value, updated_at FROM sensor_state WHERE station_id = ?",
                    (station["station_id"],),
                ).fetchall()
                alert_rows = connection.execute(
                    "SELECT sensor_id, severity, value, threshold, updated_at FROM alert_state WHERE station_id = ?",
                    (station["station_id"],),
                ).fetchall()

                last_seen = first_last["last_seen"]
                age = None
                if last_seen:
                    age = (
                        current_datetime - datetime.fromisoformat(last_seen)
                    ).total_seconds()
                if age is None or age > stale_after_seconds:
                    state = "OFFLINE"
                elif age > warning_after_seconds:
                    state = "WARNING"
                else:
                    state = "ONLINE"

                previous_state = connection.execute(
                    "SELECT status FROM station_health WHERE station_id = ?",
                    (station["station_id"],),
                ).fetchone()

                if previous_state is None or previous_state["status"] != state:
                    if state == "OFFLINE":
                        event_type = "STATION_OFFLINE"
                    elif state == "WARNING":
                        event_type = "STATION_WARNING"
                    elif previous_state is not None:
                        event_type = "STATION_RECOVERED"
                    else:
                        event_type = "STATION_ONLINE"

                    self._insert_event(
                        connection,
                        station["station_id"],
                        current_time,
                        event_type,
                        "station",
                        state,
                    )
                    connection.execute(
                        """
                        INSERT INTO station_health (station_id, status, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(station_id) DO UPDATE SET
                            status = excluded.status,
                            updated_at = excluded.updated_at
                        """,
                        (station["station_id"], state, current_time),
                    )

                result.append({
                    "stationId": station["station_id"],
                    "name": station["name"],
                    "status": state,
                    "ageSeconds": age,
                    "firstSeen": first_last["first_seen"],
                    "lastSeen": last_seen,
                    "sensors": {
                        row["sensor_id"]: {
                            "status": row["status"],
                            "value": row["value"],
                            "updatedAt": row["updated_at"],
                        }
                        for row in sensor_rows
                    },
                    "activeAlerts": [
                        {
                            "sensor": row["sensor_id"],
                            "severity": row["severity"],
                            "value": row["value"],
                            "threshold": row["threshold"],
                            "updatedAt": row["updated_at"],
                        }
                        for row in alert_rows
                    ],
                    "current": self._row_to_reading(last_reading) if last_reading else None,
                })

        return result
