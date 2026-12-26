"""SQLite connection, migrations and transactions."""
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS = Path(__file__).parent / "migrations"
ROOT = Path(__file__).resolve().parents[2]


def database_path():
    return Path(os.environ.get("STAYDESK_DB", ROOT / "var" / "staydesk.db"))


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect(path):
    """One connection per request. mode=rw refuses to create a database by accident."""
    db = sqlite3.connect(f"{Path(path).absolute().as_uri()}?mode=rw", uri=True,
                         isolation_level=None, timeout=5, check_same_thread=False)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        yield db
    finally:
        db.close()


@contextmanager
def transaction(db):
    """Take the write lock first, so every check and write inside sees one consistent state."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


def migrate(path):
    """Apply each migration once, in name order. Returns the names applied now."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(path).close()
    applied = []
    with connect(path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        done = {r["name"] for r in db.execute("SELECT name FROM schema_migrations")}
        for script in sorted(MIGRATIONS.glob("*.sql")):
            if script.name in done:
                continue
            try:
                db.executescript(
                    f"BEGIN IMMEDIATE;\n{script.read_text(encoding='utf-8')}\n"
                    f"INSERT INTO schema_migrations VALUES ('{script.name}', '{utc_now()}');\nCOMMIT;")
            except sqlite3.Error:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            applied.append(script.name)
    return applied
