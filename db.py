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


def add_missing_column(db, table, column, definition):
    """Upgrade a database that was made by an older version of the app."""
    if column not in [row["name"] for row in db.execute(f"PRAGMA table_info({table})")]:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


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
        add_missing_column(db, "users", "active", "INTEGER NOT NULL DEFAULT 1")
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
        # "temperature" or "vibration" when a sensor opened the fault, empty when a person did
        add_missing_column(db, "faults", "sensor", "TEXT")
        db.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine TEXT NOT NULL,
                location TEXT NOT NULL,
                temperature REAL NOT NULL,
                vibration REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS readings_by_machine ON readings (machine, location, id)")
        # Other people who reported a fault that was already open
        db.execute("""
            CREATE TABLE IF NOT EXISTS confirmations (
                fault_id INTEGER NOT NULL REFERENCES faults(id),
                user_id INTEGER NOT NULL REFERENCES users(id),
                description TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Who changed what in a fault. The values have no type, so numbers stay numbers.
        db.execute("""
            CREATE TABLE IF NOT EXISTS changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fault_id INTEGER NOT NULL REFERENCES faults(id),
                user_id INTEGER REFERENCES users(id),
                field TEXT NOT NULL,
                old_value,
                new_value,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS login_attempts (
                username TEXT NOT NULL COLLATE NOCASE,
                created_at INTEGER NOT NULL
            )
        """)
