"""Reports from Thiqa, the app that watches the sensors of the machines.

Machines send their readings to Thiqa, not here. When a reading stays over its
limit, or a sensor cannot be trusted, Thiqa reports it and Sanad opens a fault.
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


class ThiqaReport(BaseModel):
    machine: str = Field(min_length=1, max_length=100)
    location: str = Field("", max_length=100)
    subject: str = Field(min_length=1, max_length=50)  # what it is about, so the same problem is one fault
    description: str = Field(min_length=1, max_length=3000)
    priority: Literal["urgent", "high"]


def create_key():
    """Make the key that Thiqa sends, the first time the app starts."""
    if not Path(KEY_FILE).exists():
        Path(KEY_FILE).write_text(secrets.token_urlsafe(32))


def require_sensor_key(x_sensor_key: str = Header("")):
    key = Path(KEY_FILE).read_text().strip()
    if not hmac.compare_digest(x_sensor_key.encode(), key.encode()):
        raise HTTPException(401, "Wrong sensor key")


@router.post("/thiqa-reports", dependencies=[Depends(require_sensor_key)])
def add_thiqa_report(report: ThiqaReport):
    """Open a fault, or return the one that is already open for the same subject."""
    source = "thiqa:" + report.subject
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Only Thiqa's own fault counts. A person's report on the same machine
        # may be about something else, so it must never hide an alarm.
        fault = db.execute("""
            SELECT id, priority FROM faults
            WHERE machine = ? AND location = ? AND sensor = ? AND status != 'done'
        """, (report.machine, report.location, source)).fetchone()
        if fault:
            # It got worse: raise the priority, and keep the new words in the history
            if report.priority == "urgent" and record(db, fault, {"priority": "urgent"}, None, report.description):
                db.execute("UPDATE faults SET priority = 'urgent' WHERE id = ?", (fault["id"],))
            return {"fault": fault["id"], "new": False}
        fault_id = db.execute("""
            INSERT INTO faults (machine, location, description, priority, machine_stopped,
                injuries, injury_details, damage, damage_details, reported_by, sensor)
            VALUES (?, ?, ?, ?, 0, 0, '', 0, '', 'Thiqa', ?)
        """, (report.machine, report.location, report.description, report.priority, source)).lastrowid
    return {"fault": fault_id, "new": True}
