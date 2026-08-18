"""
db.py
-----
SQLite persistence layer for the AI-Based Multi-Sensor Survivor Detection &
Rescue Prioritization System.

Purpose
-------
Every simulated scenario run ("session") is logged to disk so that a full
run can be replayed, audited, or exported for the report's testing /
evaluation chapter, independent of the in-memory ScenarioState used by
api.py for live serving.

Tables
------
sessions
    One row per POST /scenario/start call: session_id, start time, and the
    scenario parameters (seed, degradation flag) used for that run.

sensor_readings
    One row per raw sensor reading emitted by sensor_simulator.py during a
    detection cycle (six per victim per cycle: thermal, PIR motion,
    acoustic, CO2, heart-rate radar, RGB camera).

detection_results
    One row per victim per detection cycle, capturing the fused output of
    fusion_engine.py: confidence %, triage class, hazard-adjusted SPS, and
    which sensors contributed.

rescue_status_events
    One row per rescue-team status change: multi-team auto-dispatch
    assignments (ALPHA/BRAVO) *and* single-agent dispatch-simulation
    arrivals ("victim reached"), each tagged by `event_type`.

network_alerts
    One row per simulated GSM/LoRa network-alert attempt fired for a
    HIGH-priority victim (see alert_dispatch.py) - latency, packet loss,
    retry count, and the sensor node's battery level at send time, so a
    reader can distinguish "alert badge shown in-app" from "alert actually
    made it out over the (simulated) network".

Everything is written through a short-lived sqlite3 connection per call
(simple and safe for this simulated, low-throughput workload - no
long-lived connection/locking concerns).

Query / export
---------------
export_session_csv(session_id)      -> CSV text, full unified session log
export_session_csv_file(session_id, path) -> writes CSV to `path`, returns path
list_sessions()                      -> summary of all logged sessions
"""

from __future__ import annotations

import csv
import io
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterable, Optional


# --------------------------------------------------------------------------- #
# Connection management
# --------------------------------------------------------------------------- #

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "survivor_detection.db")


@contextmanager
def _connect(db_path: Optional[str] = None):
    conn = sqlite3.connect(db_path or DEFAULT_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id          TEXT PRIMARY KEY,
    started_at           TEXT NOT NULL,
    seed                  INTEGER,
    enable_degradation    INTEGER NOT NULL,
    victim_count          INTEGER NOT NULL,
    scenario_id            TEXT,
    scenario_name           TEXT
);

CREATE TABLE IF NOT EXISTS sensor_readings (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         TEXT NOT NULL REFERENCES sessions(session_id),
    cycle               INTEGER NOT NULL,
    victim_id           TEXT NOT NULL,
    sensor_type         TEXT NOT NULL,
    value                REAL NOT NULL,
    unit                 TEXT,
    sensor_confidence    REAL,
    noisy                 INTEGER NOT NULL DEFAULT 0,
    timestamp            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sensor_readings_session
    ON sensor_readings(session_id);

CREATE TABLE IF NOT EXISTS detection_results (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id             TEXT NOT NULL REFERENCES sessions(session_id),
    cycle                   INTEGER NOT NULL,
    victim_id               TEXT NOT NULL,
    timestamp                TEXT NOT NULL,
    confidence_pct           REAL NOT NULL,
    triage_class             TEXT NOT NULL,
    sps                       REAL NOT NULL,
    hazard_multiplier         REAL NOT NULL,
    tapping_detected          INTEGER NOT NULL DEFAULT 0,
    contributing_sensors      TEXT
);
CREATE INDEX IF NOT EXISTS idx_detection_results_session
    ON detection_results(session_id);

CREATE TABLE IF NOT EXISTS rescue_status_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         TEXT NOT NULL REFERENCES sessions(session_id),
    timestamp           TEXT NOT NULL,
    event_type          TEXT NOT NULL,      -- 'team_dispatched' | 'victim_reached' | ...
    team_id              TEXT,
    victim_id            TEXT,
    availability          TEXT,
    eta_minutes           REAL,
    arrival_order         INTEGER,
    travel_seconds         REAL,
    notes                  TEXT
);
CREATE INDEX IF NOT EXISTS idx_rescue_status_events_session
    ON rescue_status_events(session_id);

CREATE TABLE IF NOT EXISTS network_alerts (
    alert_id             TEXT PRIMARY KEY,
    session_id            TEXT NOT NULL REFERENCES sessions(session_id),
    victim_id              TEXT,
    channel                 TEXT,
    triage_class             TEXT,
    sps                       REAL,
    status                    TEXT,
    attempts                  INTEGER,
    latency_ms                 REAL,
    battery_pct_at_send          REAL,
    reason                        TEXT,
    timestamp                     TEXT
);
CREATE INDEX IF NOT EXISTS idx_network_alerts_session
    ON network_alerts(session_id);
"""


def init_db(db_path: Optional[str] = None) -> None:
    """Create all tables (idempotent) if they don't already exist."""
    with _connect(db_path) as conn:
        conn.executescript(_SCHEMA)
        _ensure_admin_registry_tables(conn)   # Step 29: Personnel/Scenario-history/Teams registry
        # Migration for DB files created before scenario_id/scenario_name
        # were added to `sessions` (Step 8: scenario config system) -
        # ALTER TABLE ADD COLUMN is a no-op-safe way to upgrade in place.
        existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}
        for col in ("scenario_id", "scenario_name"):
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE sessions ADD COLUMN {col} TEXT")


# --------------------------------------------------------------------------- #
# Writes - sessions
# --------------------------------------------------------------------------- #

def create_session(
    session_id: str,
    seed: Optional[int],
    enable_degradation: bool,
    victim_count: int,
    started_at: Optional[str] = None,
    scenario_id: Optional[str] = None,
    scenario_name: Optional[str] = None,
    db_path: Optional[str] = None,
) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO sessions
                (session_id, started_at, seed, enable_degradation, victim_count,
                 scenario_id, scenario_name)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id, started_at or _now(), seed, int(enable_degradation),
                victim_count, scenario_id, scenario_name,
            ),
        )


def update_session_victim_count(
    session_id: str,
    victim_count: int,
    db_path: Optional[str] = None,
) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE sessions SET victim_count = ? WHERE session_id = ?",
            (victim_count, session_id),
        )


# --------------------------------------------------------------------------- #
# Writes - detection cycle (sensor readings + fused results)
# --------------------------------------------------------------------------- #

def log_detection_cycle(
    session_id: str,
    cycle: int,
    readings: Iterable,
    fusion_results_by_victim: dict,
    db_path: Optional[str] = None,
) -> None:
    """
    Log one detection cycle in a single transaction:
      * every raw SensorReading emitted this cycle (`readings`)
      * the current fused DetectionResult / FusionResult per victim
        (`fusion_results_by_victim`, victim_id -> FusionResult)

    Safe to call every simulator tick - each call is its own transaction.
    """
    with _connect(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO sensor_readings
                (session_id, cycle, victim_id, sensor_type, value, unit,
                 sensor_confidence, noisy, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    session_id,
                    cycle,
                    r.victim_id,
                    r.sensor_type.value if hasattr(r.sensor_type, "value") else r.sensor_type,
                    r.value,
                    r.unit,
                    r.confidence,
                    int(bool(r.noisy)),
                    r.timestamp,
                )
                for r in readings
            ],
        )

        conn.executemany(
            """
            INSERT INTO detection_results
                (session_id, cycle, victim_id, timestamp, confidence_pct,
                 triage_class, sps, hazard_multiplier, tapping_detected,
                 contributing_sensors)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    session_id,
                    cycle,
                    victim_id,
                    result.timestamp,
                    result.confidence_pct,
                    result.triage_class.value if hasattr(result.triage_class, "value") else result.triage_class,
                    result.sps,
                    result.hazard_multiplier,
                    int(bool(result.tapping_detected)),
                    ",".join(result.contributing_sensors) if result.contributing_sensors else "",
                )
                for victim_id, result in fusion_results_by_victim.items()
            ],
        )


# --------------------------------------------------------------------------- #
# Writes - rescue team status events
# --------------------------------------------------------------------------- #

def log_rescue_status_event(
    session_id: str,
    event_type: str,
    team_id: Optional[str] = None,
    victim_id: Optional[str] = None,
    availability: Optional[str] = None,
    eta_minutes: Optional[float] = None,
    arrival_order: Optional[int] = None,
    travel_seconds: Optional[float] = None,
    notes: str = "",
    timestamp: Optional[str] = None,
    db_path: Optional[str] = None,
) -> None:
    """
    Log a single rescue-team status change, e.g.:
      * event_type="team_dispatched" - a multi-team auto-dispatch assignment
        (ALPHA/BRAVO en route to a victim, with ETA)
      * event_type="victim_reached"  - the single-agent dispatch simulation
        physically arriving at a victim (with arrival order + travel time)
    """
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO rescue_status_events
                (session_id, timestamp, event_type, team_id, victim_id,
                 availability, eta_minutes, arrival_order, travel_seconds, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                timestamp or _now(),
                event_type,
                team_id,
                victim_id,
                availability,
                eta_minutes,
                arrival_order,
                travel_seconds,
                notes,
            ),
        )


# --------------------------------------------------------------------------- #
# Admin registry - Personnel / Scenario history / Teams (Step 29)
# --------------------------------------------------------------------------- #
# These are deliberately separate from the sensor-fusion tables above: they
# persist across scenario reset/restart (a rescuer's staff record shouldn't
# vanish just because the demo scenario was reset), and Personnel is
# explicitly NOT the same entity as a victim/needy-person (V1-V4, lat/lng) -
# conflating the two would be a safety-critical mistake (assigning a
# disaster victim as if they were rescue-team staff).

def _ensure_admin_registry_tables(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS personnel (
            person_id TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            dob TEXT, gender TEXT, phone TEXT, email TEXT, address TEXT,
            role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Active',
            badge_id TEXT,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS admin_scenarios (
            scenario_ref_id TEXT PRIMARY KEY,
            scenario_name TEXT NOT NULL, hazard_type TEXT NOT NULL,
            victim_count INTEGER NOT NULL, latitude REAL, longitude REAL,
            status TEXT NOT NULL DEFAULT 'Active',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS admin_teams (
            team_ref_id TEXT PRIMARY KEY,
            team_name TEXT NOT NULL, team_type TEXT, description TEXT,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS admin_team_members (
            team_ref_id TEXT NOT NULL, person_id TEXT NOT NULL,
            role_on_team TEXT, added_at TEXT NOT NULL,
            FOREIGN KEY(team_ref_id) REFERENCES admin_teams(team_ref_id)
        )
    """)


def add_personnel(person_id, full_name, role, dob=None, gender=None, phone=None,
                   email=None, address=None, status="Active", badge_id=None,
                   created_at=None, db_path=None) -> None:
    with _connect(db_path) as conn:
        _ensure_admin_registry_tables(conn)
        conn.execute(
            "INSERT INTO personnel (person_id, full_name, dob, gender, phone, email, address, role, status, badge_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (person_id, full_name, dob, gender, phone, email, address, role, status, badge_id,
             created_at or _now()),
        )


def list_personnel(db_path=None) -> list:
    with _connect(db_path) as conn:
        _ensure_admin_registry_tables(conn)
        rows = conn.execute("SELECT * FROM personnel ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def log_admin_scenario(scenario_ref_id, scenario_name, hazard_type, victim_count,
                        latitude=None, longitude=None, created_at=None, db_path=None) -> None:
    with _connect(db_path) as conn:
        _ensure_admin_registry_tables(conn)
        conn.execute(
            "INSERT INTO admin_scenarios (scenario_ref_id, scenario_name, hazard_type, victim_count, latitude, longitude, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (scenario_ref_id, scenario_name, hazard_type, victim_count, latitude, longitude, created_at or _now()),
        )


def list_admin_scenarios(db_path=None) -> list:
    with _connect(db_path) as conn:
        _ensure_admin_registry_tables(conn)
        rows = conn.execute("SELECT * FROM admin_scenarios ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def create_admin_team(team_ref_id, team_name, team_type=None, description=None,
                       created_at=None, db_path=None) -> None:
    with _connect(db_path) as conn:
        _ensure_admin_registry_tables(conn)
        conn.execute(
            "INSERT INTO admin_teams (team_ref_id, team_name, team_type, description, created_at) VALUES (?,?,?,?,?)",
            (team_ref_id, team_name, team_type, description, created_at or _now()),
        )


def add_team_member(team_ref_id, person_id, role_on_team=None, added_at=None, db_path=None) -> None:
    with _connect(db_path) as conn:
        _ensure_admin_registry_tables(conn)
        conn.execute(
            "INSERT INTO admin_team_members (team_ref_id, person_id, role_on_team, added_at) VALUES (?,?,?,?)",
            (team_ref_id, person_id, role_on_team, added_at or _now()),
        )


def list_admin_teams(db_path=None) -> list:
    with _connect(db_path) as conn:
        _ensure_admin_registry_tables(conn)
        teams = [dict(r) for r in conn.execute("SELECT * FROM admin_teams ORDER BY created_at DESC").fetchall()]
        for t in teams:
            members = conn.execute(
                "SELECT m.person_id, p.full_name, m.role_on_team, m.added_at, p.phone "
                "FROM admin_team_members m JOIN personnel p ON p.person_id = m.person_id "
                "WHERE m.team_ref_id = ?", (t["team_ref_id"],),
            ).fetchall()
            t["members"] = [dict(m) for m in members]
            t["member_count"] = len(t["members"])
        return teams




def log_network_alert(
    session_id: str,
    alert_record: dict,
    db_path: Optional[str] = None,
) -> None:
    """Log one simulated GSM/LoRa alert attempt (see alert_dispatch.py).

    `alert_record` is the dict produced by AlertRecord.to_dict().
    """
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO network_alerts
                (alert_id, session_id, victim_id, channel, triage_class,
                 sps, status, attempts, latency_ms, battery_pct_at_send,
                 reason, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert_record["alert_id"],
                session_id,
                alert_record["victim_id"],
                alert_record["channel"],
                alert_record["triage_class"],
                alert_record["sps"],
                alert_record["status"],
                alert_record["attempts"],
                alert_record["latency_ms"],
                alert_record["battery_pct_at_send"],
                alert_record["reason"],
                alert_record["timestamp"],
            ),
        )


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #

def list_sessions(db_path: Optional[str] = None) -> list:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM sessions ORDER BY started_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def session_counts(session_id: str, db_path: Optional[str] = None) -> dict:
    """Row counts per table for a session - handy for a quick sanity check."""
    with _connect(db_path) as conn:
        counts = {}
        for table in ("sensor_readings", "detection_results", "rescue_status_events", "network_alerts"):
            n = conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE session_id = ?", (session_id,)
            ).fetchone()["n"]
            counts[table] = n
        return counts


def count_rescued_events(session_id: str, db_path: Optional[str] = None) -> int:
    """Rescue completions logged for a session - either subsystem (Step 33 analytics)."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM rescue_status_events "
            "WHERE session_id = ? AND event_type IN ('member_arrived', 'victim_reached')",
            (session_id,),
        ).fetchone()
        return row["n"]


def list_rescue_status_events(session_id: str, db_path: Optional[str] = None) -> list:
    """List all rescue status events for a session, ordered chronologically."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM rescue_status_events WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# CSV column order for the unified export. `record_type` disambiguates
# which table a row came from; irrelevant columns for that record type are
# left blank.
_EXPORT_FIELDS = [
    "record_type", "timestamp", "session_id", "cycle", "victim_id",
    # sensor_readings columns
    "sensor_type", "value", "unit", "sensor_confidence", "noisy",
    # detection_results columns
    "confidence_pct", "triage_class", "sps", "hazard_multiplier",
    "tapping_detected", "contributing_sensors",
    # rescue_status_events columns
    "event_type", "team_id", "availability", "eta_minutes",
    "arrival_order", "travel_seconds", "notes",
    # network_alerts columns
    "alert_id", "channel", "status", "attempts",
    "latency_ms", "battery_pct_at_send", "reason",
]


def _fetch_unified_rows(conn: sqlite3.Connection, session_id: str) -> list:
    rows = []

    for r in conn.execute(
        "SELECT * FROM sensor_readings WHERE session_id = ? ORDER BY id", (session_id,)
    ):
        rows.append({
            "record_type": "sensor_reading",
            "timestamp": r["timestamp"],
            "session_id": r["session_id"],
            "cycle": r["cycle"],
            "victim_id": r["victim_id"],
            "sensor_type": r["sensor_type"],
            "value": r["value"],
            "unit": r["unit"],
            "sensor_confidence": r["sensor_confidence"],
            "noisy": r["noisy"],
        })

    for r in conn.execute(
        "SELECT * FROM detection_results WHERE session_id = ? ORDER BY id", (session_id,)
    ):
        rows.append({
            "record_type": "detection_result",
            "timestamp": r["timestamp"],
            "session_id": r["session_id"],
            "cycle": r["cycle"],
            "victim_id": r["victim_id"],
            "confidence_pct": r["confidence_pct"],
            "triage_class": r["triage_class"],
            "sps": r["sps"],
            "hazard_multiplier": r["hazard_multiplier"],
            "tapping_detected": r["tapping_detected"],
            "contributing_sensors": r["contributing_sensors"],
        })

    for r in conn.execute(
        "SELECT * FROM rescue_status_events WHERE session_id = ? ORDER BY id", (session_id,)
    ):
        rows.append({
            "record_type": "rescue_status_event",
            "timestamp": r["timestamp"],
            "session_id": r["session_id"],
            "victim_id": r["victim_id"],
            "event_type": r["event_type"],
            "team_id": r["team_id"],
            "availability": r["availability"],
            "eta_minutes": r["eta_minutes"],
            "arrival_order": r["arrival_order"],
            "travel_seconds": r["travel_seconds"],
            "notes": r["notes"],
        })

    for r in conn.execute(
        "SELECT * FROM network_alerts WHERE session_id = ? ORDER BY rowid", (session_id,)
    ):
        rows.append({
            "record_type": "network_alert",
            "timestamp": r["timestamp"],
            "session_id": r["session_id"],
            "victim_id": r["victim_id"],
            "alert_id": r["alert_id"],
            "channel": r["channel"],
            "triage_class": r["triage_class"],
            "sps": r["sps"],
            "status": r["status"],
            "attempts": r["attempts"],
            "latency_ms": r["latency_ms"],
            "battery_pct_at_send": r["battery_pct_at_send"],
            "reason": r["reason"],
        })

    # Chronological order across all record types makes for a readable,
    # analysis-ready timeline (e.g. for a testing/evaluation chapter).
    rows.sort(key=lambda d: (d.get("timestamp") or "", d.get("record_type") or ""))
    return rows


def export_session_csv(session_id: str, db_path: Optional[str] = None) -> str:
    """
    Export a session's full log (sensor readings + fused detection results +
    rescue-team status events) as a single CSV document, chronologically
    ordered, for use in the report's testing/evaluation chapter.

    Returns the CSV content as a string.
    """
    with _connect(db_path) as conn:
        rows = _fetch_unified_rows(conn, session_id)

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_EXPORT_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def export_session_csv_file(session_id: str, path: str, db_path: Optional[str] = None) -> str:
    """Write export_session_csv()'s output to `path` and return the path."""
    csv_text = export_session_csv(session_id, db_path=db_path)
    with open(path, "w", newline="") as f:
        f.write(csv_text)
    return path


if __name__ == "__main__":
    # quick self-test / demo when run directly: python db.py
    init_db()
    print(f"Initialized schema at {DEFAULT_DB_PATH}")
    print("Sessions logged so far:")
    for s in list_sessions():
        print(" ", s)
