"""The machines that have an open fault, with their state. Thiqa shows all the machines and their sensors."""
from fastapi import APIRouter, Depends

from auth import current_user
from db import get_db
from duplicates import words

router = APIRouter()
# The states that need someone come first
ORDER = ["stopped", "needs_repair", "under_repair"]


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
    group = {"machine": machine, "location": location, "faults": []}
    groups.append(group)
    return group


def state(faults):
    if any(fault["status"] == "in_progress" for fault in faults):
        return "under_repair"
    return "stopped" if any(fault["machine_stopped"] for fault in faults) else "needs_repair"


@router.get("/machines")
def list_machines(user=Depends(current_user)):
    groups = []
    with get_db() as db:
        # Reports with a location first, so the ones without can find their machine
        for fault in db.execute("SELECT * FROM faults WHERE status != 'done' ORDER BY location = '', id").fetchall():
            find_group(groups, fault["machine"], fault["location"])["faults"].append(fault)
    result = [{
        "machine": group["machine"],
        "location": group["location"],
        "state": state(group["faults"]),
        "machine_stopped": any(fault["machine_stopped"] for fault in group["faults"]),
        "open_orders": sorted(fault["id"] for fault in group["faults"]),
    } for group in groups]
    return sorted(result, key=lambda row: (ORDER.index(row["state"]), row["machine"]))
