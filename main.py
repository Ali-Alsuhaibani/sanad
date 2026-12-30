from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import auth
import machines
import thiqa
from auth import current_user, require_role
from db import create_tables, get_db
from duplicates import find_similar
from extract import extract
from history import list_changes, record

HERE = Path(__file__).parent
Priority = Literal["urgent", "high", "medium", "low"]
PRIORITY_ORDER = ["urgent", "high", "medium", "low"]

SELECT_FAULTS = """
    SELECT faults.*, (
        SELECT group_concat(DISTINCT username) FROM confirmations
        JOIN users ON users.id = user_id
        WHERE fault_id = faults.id AND username != reported_by
    ) AS also_reported_by, (
        EXISTS (SELECT 1 FROM confirmations WHERE fault_id = faults.id)
        OR EXISTS (SELECT 1 FROM changes WHERE fault_id = faults.id AND user_id IS NOT NULL AND reason != '')
    ) AS checked_by_person
    FROM faults
"""


@asynccontextmanager
async def lifespan(app):
    create_tables()
    thiqa.create_key()
    yield


app = FastAPI(title="Sanad", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(thiqa.router)
app.include_router(machines.router)
app.mount("/static", StaticFiles(directory=HERE / "static"))


class Report(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


class Fault(BaseModel):
    machine: str = Field(min_length=1, max_length=100)
    location: str = Field("", max_length=100)
    description: str = Field(min_length=1, max_length=3000)
    priority: Priority = "medium"
    machine_stopped: bool = False
    # No default: the person must answer these two
    injuries: bool
    injury_details: str = Field("", max_length=1000)
    damage: bool
    damage_details: str = Field("", max_length=1000)


class Correction(BaseModel):
    machine: str = Field(min_length=1, max_length=100)
    location: str = Field(max_length=100)
    description: str = Field(min_length=1, max_length=3000)
    machine_stopped: bool
    injuries: bool
    injury_details: str = Field(max_length=1000)
    damage: bool
    damage_details: str = Field(max_length=1000)
    reason: str = Field(min_length=3, max_length=500)


class StatusUpdate(BaseModel):
    status: str


class PriorityUpdate(BaseModel):
    priority: Priority


def find_fault(db, fault_id):
    row = db.execute(SELECT_FAULTS + "WHERE id = ?", (fault_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Fault not found")
    return dict(row)


@app.post("/extract")
def extract_fields(report: Report, user=Depends(current_user)):
    return extract(report.text)


@app.post("/faults")
def add_fault(fault: Fault, is_new: bool = False, user=Depends(current_user)):
    """Report a fault. Answers 409 with the similar open faults, unless is_new is true."""
    values = fault.model_dump()
    if fault.injuries:
        values["priority"] = "urgent"  # an injury is always urgent
    values["reported_by"] = user["username"]
    with get_db() as db:
        # Lock first, so two people reporting at the same moment are still compared
        db.execute("BEGIN IMMEDIATE")
        if not is_new:
            rows = db.execute(SELECT_FAULTS + "WHERE status != 'done'").fetchall()
            similar = find_similar(values, [dict(row) for row in rows])
            if similar:
                raise HTTPException(409, {"message": "This may already be reported", "similar": similar})
        cursor = db.execute("""
            INSERT INTO faults (machine, location, description, priority, machine_stopped,
                injuries, injury_details, damage, damage_details, reported_by)
            VALUES (:machine, :location, :description, :priority, :machine_stopped,
                :injuries, :injury_details, :damage, :damage_details, :reported_by)
        """, values)
        return find_fault(db, cursor.lastrowid)


@app.post("/faults/{fault_id}/confirm")
def confirm_fault(fault_id: int, report: Fault, user=Depends(current_user)):
    """Add a second report to a fault that is already open, without losing what is new in it."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        fault = find_fault(db, fault_id)
        if fault["status"] == "done":
            raise HTTPException(400, "This fault is already done. Send a new report.")
        db.execute("INSERT INTO confirmations (fault_id, user_id, description) VALUES (?, ?, ?)",
                   (fault_id, user["id"], report.description))

        merged = {"id": fault_id}
        for key in ["injuries", "damage", "machine_stopped"]:
            merged[key] = bool(fault[key]) or getattr(report, key)
        for key in ["injury_details", "damage_details"]:
            parts = [fault[key], getattr(report, key)]
            merged[key] = " / ".join(dict.fromkeys(part for part in parts if part))
        merged["priority"] = "urgent" if merged["injuries"] else min(
            fault["priority"], report.priority, key=PRIORITY_ORDER.index)
        record(db, fault, merged, user["id"])
        db.execute("""
            UPDATE faults SET injuries = :injuries, damage = :damage, machine_stopped = :machine_stopped,
                injury_details = :injury_details, damage_details = :damage_details, priority = :priority
            WHERE id = :id
        """, merged)
        return find_fault(db, fault_id)


@app.get("/faults")
def list_faults(user=Depends(current_user)):
    with get_db() as db:
        rows = db.execute(SELECT_FAULTS + """
            ORDER BY CASE priority
                WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4
            END, id
        """).fetchall()
        return [dict(row) for row in rows]


@app.get("/faults/{fault_id}")
def show_fault(fault_id: int, user=Depends(current_user)):
    """One fault with everything in it, including what each person who joined it wrote."""
    with get_db() as db:
        fault = find_fault(db, fault_id)
        rows = db.execute("""
            SELECT username, description, confirmations.created_at FROM confirmations
            JOIN users ON users.id = user_id
            WHERE fault_id = ? ORDER BY confirmations.rowid
        """, (fault_id,)).fetchall()
        return {**fault, "joined_reports": [dict(row) for row in rows], "changes": list_changes(db, fault_id)}


# Allowed next status for each current status
NEXT_STATUS = {"new": "in_progress", "in_progress": "done"}


@app.patch("/faults/{fault_id}")
def update_status(fault_id: int, update: StatusUpdate, user=Depends(current_user)):
    with get_db() as db:
        fault = find_fault(db, fault_id)
        if NEXT_STATUS.get(fault["status"]) != update.status:
            raise HTTPException(400, f"Cannot change {fault['status']} to {update.status}")
        record(db, fault, {"status": update.status}, user["id"])
        db.execute("UPDATE faults SET status = ?, assigned_to = COALESCE(assigned_to, ?) WHERE id = ?",
                   (update.status, user["username"], fault_id))
        return find_fault(db, fault_id)


@app.patch("/faults/{fault_id}/priority")
def update_priority(fault_id: int, update: PriorityUpdate,
                    user=Depends(require_role("engineer", "supervisor"))):
    with get_db() as db:
        fault = find_fault(db, fault_id)
        if fault["injuries"] and update.priority != "urgent":
            raise HTTPException(400, "A fault with injuries stays urgent")
        record(db, fault, {"priority": update.priority}, user["id"])
        db.execute("UPDATE faults SET priority = ? WHERE id = ?", (update.priority, fault_id))
        return find_fault(db, fault_id)


def check_may_correct(user, fault, correction):
    """Supervisors may correct any report. Others only their own, before a repair starts."""
    if user["role"] == "supervisor":
        return
    if fault["reported_by"] != user["username"]:
        raise HTTPException(403, "Only the person who reported this, or a supervisor, can correct it")
    if fault["status"] != "new":
        raise HTTPException(403, "The repair has started. Ask a supervisor to correct this.")
    # Nobody should be pressed into taking their own injury out of a report
    lost_details = fault["injury_details"] and not correction.injury_details.strip()
    if fault["injuries"] and (not correction.injuries or lost_details):
        raise HTTPException(403, "Only a supervisor can remove an injury")


@app.patch("/faults/{fault_id}/correct")
def correct_fault(fault_id: int, correction: Correction, user=Depends(current_user)):
    """Fix a mistake in a report. The old values and the reason stay in its history."""
    values = correction.model_dump(exclude={"reason"})
    if not correction.injuries:
        values["injury_details"] = ""
    if not correction.damage:
        values["damage_details"] = ""
    if correction.injuries:
        values["priority"] = "urgent"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        fault = find_fault(db, fault_id)
        check_may_correct(user, fault, correction)
        changed = record(db, fault, values, user["id"], correction.reason)
        if not changed:
            raise HTTPException(400, "Nothing was changed")
        # The names come from the Correction model above, never from the request
        db.execute(f"UPDATE faults SET {', '.join(f'{key} = :{key}' for key in changed)} WHERE id = :id",
                   {**changed, "id": fault_id})
        return find_fault(db, fault_id)


@app.get("/")
def dashboard():
    return FileResponse(HERE / "index.html")


@app.get("/logo.svg")
def logo():
    return FileResponse(HERE / "logo.svg")


@app.get("/icon.svg")
def icon():
    return FileResponse(HERE / "icon.svg")


@app.get("/connect")
def connect_page():
    return FileResponse(HERE / "connect.html")


@app.get("/login")
def login_page():
    return FileResponse(HERE / "login.html")
