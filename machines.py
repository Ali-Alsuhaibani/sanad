"""One line per machine: its state, worked out from its reports and its sensor."""
from fastapi import APIRouter, Depends

from auth import current_user
from db import get_db
from duplicates import words
from sensors import latest_readings

router = APIRouter()
SIGNAL_LOST_SECONDS = 15
# The states that need someone come first
ORDER = ["stopped", "needs_repair", "over_limit", "under_repair", "no_signal", "normal", "no_open_faults"]


def find_group(groups, machine, location):
    """The group for this machine, even if its name was written another way."""
    name, place = words(machine), words(location)
    same_name = [group for group in groups if words(group["machine"]) == name]
    for group in same_name:
        if words(group["location"]) == place:
            return group
    # A missing location fits only if there is no doubt which machine it is
    if len(same_name) == 1 and (not place or not words(same_name[0]["location"])):
        same_name[0]["location"] = same_name[0]["location"] or location
        return same_name[0]
    group = {"machine": machine, "location": location, "faults": [], "reading": None}
    groups.append(group)
    return group


def state(group):
    open_faults = [fault for fault in group["faults"] if fault["status"] != "done"]
    reading = group["reading"]
    if any(fault["status"] == "in_progress" for fault in open_faults):
        return "under_repair"
    if any(fault["machine_stopped"] for fault in open_faults):
        return "stopped"
    if open_faults:
        return "needs_repair"
    if reading is None:
        return "no_open_faults"  # nobody measures it, so we cannot say it is fine
    if reading["age"] > SIGNAL_LOST_SECONDS:
        return "no_signal"
    return "over_limit" if any(reading["levels"].values()) else "normal"


@router.get("/machines")
def list_machines(user=Depends(current_user)):
    groups = []
    with get_db() as db:
        for reading in latest_readings(db):
            find_group(groups, reading["machine"], reading["location"])["reading"] = reading
        # Reports with a location first, so the ones without can find their machine
        for fault in db.execute("SELECT * FROM faults ORDER BY location = '', id").fetchall():
            find_group(groups, fault["machine"], fault["location"])["faults"].append(dict(fault))

    result = []
    for group in groups:
        open_faults = [fault for fault in group["faults"] if fault["status"] != "done"]
        reading = group["reading"]
        result.append({
            "machine": group["machine"],
            "location": group["location"],
            "state": state(group),
            "machine_stopped": any(fault["machine_stopped"] for fault in open_faults),
            "open_orders": sorted(fault["id"] for fault in open_faults),
            "reading": reading and {
                "temperature": reading["temperature"],
                "vibration": reading["vibration"],
                "levels": reading["levels"],
                "lost": reading["age"] > SIGNAL_LOST_SECONDS,
            },
        })
    return sorted(result, key=lambda row: (ORDER.index(row["state"]), row["machine"]))
