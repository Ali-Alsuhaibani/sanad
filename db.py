import sqlite3
from contextlib import contextmanager


@contextmanager
def get_db():
    db = sqlite3.connect("maintenance.db")
    db.row_factory = sqlite3.Row
    try:
        yield db
        db.commit()
    finally:
        db.close()


def create_tables():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            )
        """)
        # Databases made before accounts could be deactivated lack this column
        columns = [row["name"] for row in db.execute("PRAGMA table_info(users)")]
        if "active" not in columns:
            db.execute("ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
        db.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                expires_at INTEGER NOT NULL
            )
        """)
        # A request from Claude to act as a person, waiting for them to press Allow
        db.execute("""
            CREATE TABLE IF NOT EXISTS connections (
                secret TEXT PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                user_id INTEGER REFERENCES users(id),
                expires_at INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS faults (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine TEXT NOT NULL,
                location TEXT NOT NULL,
                description TEXT NOT NULL,
                priority TEXT NOT NULL,
                machine_stopped INTEGER NOT NULL,
                injuries INTEGER NOT NULL,
                injury_details TEXT NOT NULL,
                damage INTEGER NOT NULL,
                damage_details TEXT NOT NULL,
                reported_by TEXT NOT NULL,
                assigned_to TEXT,
                status TEXT NOT NULL DEFAULT 'new',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Other people who reported a fault that was already open
        db.execute("""
            CREATE TABLE IF NOT EXISTS confirmations (
                fault_id INTEGER NOT NULL REFERENCES faults(id),
                user_id INTEGER NOT NULL REFERENCES users(id),
                description TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
