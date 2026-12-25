"""Sensor readings, and the fault reports they open without a person.

A machine sends its temperature and vibration here. If one of them stays over
its limit for three readings in a row, a fault is opened. One high reading
alone is ignored, because it is often noise.
"""
import hmac
import secrets
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from db import get_db
from history import record

router = APIRouter()
KEY_FILE = "sensor_key.txt"
READINGS_NEEDED = 3

# Example limits. In a factory they come from the manual of each machine.
LIMITS = {
    "temperature": {"high": 80, "urgent": 95, "unit": "°C"},
    "vibration": {"high": 7, "urgent": 11, "unit": "mm/s"},
}


class Reading(BaseModel):
    machine: str = Field(min_length=1, max_length=100)
    location: str = Field("", max_length=100)
    temperature: float = Field(ge=-100, le=2000)
    vibration: float = Field(ge=0, le=1000)


class ThiqaReport(BaseModel):
    """Thiqa is a separate app that finds sensors that cannot be trusted."""
    machine: str = Field(min_length=1, max_length=100)
    location: str = Field("", max_length=100)
    subject: str = Field(min_length=1, max_length=50)  # the doubtful sensor, or "machine"
    description: str = Field(min_length=1, max_length=3000)
    priority: Literal["urgent", "high"]


def create_key():
    """Make the key that sensors send, the first time the app starts."""
    if not Path(KEY_FILE).exists():
        Path(KEY_FILE).write_text(secrets.token_urlsafe(32))


def require_sensor_key(x_sensor_key: str = Header("")):
    key = Path(KEY_FILE).read_text().strip()
    if not hmac.compare_digest(x_sensor_key.encode(), key.encode()):
        raise HTTPException(401, "Wrong sensor key")


def level(name, value):
    if value >= LIMITS[name]["urgent"]:
        return "urgent"
    return "high" if value >= LIMITS[name]["high"] else None


@router.post("/readings", dependencies=[Depends(require_sensor_key)])
def add_reading(reading: Reading):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM readings WHERE created_at < datetime('now', '-1 day')")
        db.execute("""
            INSERT INTO readings (machine, location, temperature, vibration)
            VALUES (:machine, :location, :temperature, :vibration)
        """, reading.model_dump())
        latest = db.execute("""
            SELECT * FROM readings
            WHERE machine = ? AND location = ? AND created_at > datetime('now', '-5 minutes')
            ORDER BY id DESC LIMIT ?
        """, (reading.machine, reading.location, READINGS_NEEDED)).fetchall()
        opened = [check(db, reading, name, [row[name] for row in reversed(latest)]) for name in LIMITS]
    return {"faults": [fault_id for fault_id in opened if fault_id]}


@router.post("/thiqa-reports", dependencies=[Depends(require_sensor_key)])
def add_thiqa_report(report: ThiqaReport):
    """Open a fault, or return the one that is already open for the same subject."""
    source = "thiqa:" + report.subject
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        fault = db.execute("""
            SELECT id, priority FROM faults
            WHERE machine = ? AND location = ? AND sensor = ? AND status != 'done'
        """, (report.machine, report.location, source)).fetchone()
        if fault:
            if report.priority == "urgent" and record(db, fault, {"priority": "urgent"}, None):
                db.execute("UPDATE faults SET priority = 'urgent' WHERE id = ?", (fault["id"],))
            return {"fault": fault["id"], "new": False}
        fault_id = db.execute("""
            INSERT INTO faults (machine, location, description, priority, machine_stopped,
                injuries, injury_details, damage, damage_details, reported_by, sensor)
            VALUES (?, ?, ?, ?, 0, 0, '', 0, '', 'Thiqa', ?)
        """, (report.machine, report.location, report.description, report.priority, source)).lastrowid
    return {"fault": fault_id, "new": True}


def check(db, reading, name, values):
    """Open a fault, or raise the priority of the one this sensor already opened."""
    levels = [level(name, value) for value in values]
    if len(values) < READINGS_NEEDED or None in levels:
        return None
    priority = "urgent" if set(levels) == {"urgent"} else "high"

    # Only this sensor's own fault counts. A person's report on the same machine
    # may be about something else, so it must never hide an alarm.
    fault = db.execute("""
        SELECT id, priority FROM faults
        WHERE machine = ? AND location = ? AND sensor = ? AND status != 'done'
    """, (reading.machine, reading.location, name)).fetchone()
    if fault:
        if priority == "urgent" and record(db, fault, {"priority": "urgent"}, None):
            db.execute("UPDATE faults SET priority = 'urgent' WHERE id = ?", (fault["id"],))
        return fault["id"]

    unit = LIMITS[name]["unit"]
    numbers = ", ".join(f"{value:g}" for value in values)
    description = (f"{name.capitalize()} stayed over the limit of {LIMITS[name]['high']} {unit}. "
                   f"Last {len(values)} readings: {numbers} {unit}.")
    return db.execute("""
        INSERT INTO faults (machine, location, description, priority, machine_stopped,
            injuries, injury_details, damage, damage_details, reported_by, sensor)
        VALUES (?, ?, ?, ?, 0, 0, '', 0, '', 'Sensor', ?)
    """, (reading.machine, reading.location, description, priority, name)).lastrowid


def latest_readings(db):
    """The latest reading of each machine, with its age in seconds."""
    rows = db.execute("""
        SELECT *, strftime('%s', 'now') - strftime('%s', created_at) AS age FROM readings
        WHERE id IN (SELECT max(id) FROM readings GROUP BY machine, location)
    """).fetchall()
    return [{**dict(row), "levels": {name: level(name, row[name]) for name in LIMITS}} for row in rows]
