"""The record of who changed a fault, when and why. The app never edits or deletes it."""


def record(db, fault, changes, user_id, reason=""):
    """Save each value that is really different. user_id is None when Thiqa did it."""
    changed = {key: value for key, value in changes.items() if fault[key] != value}
    for key, value in changed.items():
        db.execute("""
            INSERT INTO changes (fault_id, user_id, field, old_value, new_value, reason)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (fault["id"], user_id, key, fault[key], value, reason))
    return changed


def list_changes(db, fault_id):
    rows = db.execute("""
        SELECT coalesce(username, faults.reported_by) AS username, field, old_value, new_value, reason, changes.created_at
        FROM changes JOIN faults ON faults.id = fault_id LEFT JOIN users ON users.id = user_id
        WHERE fault_id = ? ORDER BY changes.id
    """, (fault_id,)).fetchall()
    return [dict(row) for row in rows]
