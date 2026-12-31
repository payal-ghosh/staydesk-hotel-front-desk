"""PostgreSQL connections, transactions and migrations."""
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.sql import SQL, Identifier
from psycopg.types.string import TextLoader

MIGRATIONS = Path(__file__).parent / "migrations"
ROOT = Path(__file__).resolve().parents[2]
LOCAL = "local"  # the schema used on a developer's computer
SHARED = "shared"  # extensions and, in the public demo, the list of visits


def database_url():
    return os.environ.get("STAYDESK_DATABASE_URL", "postgresql://postgres@127.0.0.1:5512/postgres")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """One connection, working in one schema.

    A pooler such as Supabase's may run each transaction on a different server connection, so the schema
    is chosen again inside every transaction instead of once per session.
    """

    def __init__(self, connection, schema):
        self.connection, self.schema = connection, schema

    def execute(self, sql, args=None):
        """Run one statement, in the open transaction or in one of its own."""
        if self.connection.info.transaction_status != TransactionStatus.IDLE:
            return self.connection.execute(sql, args)
        with self.reading():
            return self.connection.execute(sql, args)

    @contextmanager
    def reading(self):
        """Group statements that need no lock, which saves trips to the database."""
        with self.connection.transaction():
            self.connection.execute("SELECT set_config('search_path', %s, true)", (self.schema,))
            yield

    @contextmanager
    def transaction(self):
        """Take the schema's write lock first, so every check and write inside sees one consistent state."""
        with self.connection.transaction():
            self.connection.execute("SELECT set_config('search_path', %s, true), set_config('lock_timeout', '5s', true)",
                                    (self.schema,))
            self.connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (self.schema,))
            yield


@contextmanager
def connect(schema=LOCAL):
    """One connection per request. Prepared statements are off because poolers do not support them."""
    with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row, prepare_threshold=None,
                         connect_timeout=5) as connection:
        connection.adapters.register_loader("date", TextLoader)  # dates stay ISO text, as the forms use them
        yield Database(connection, schema)


def prepare(db):
    """Create what all schemas share. The overlap rule needs btree_gist."""
    db.execute(f"CREATE SCHEMA IF NOT EXISTS {SHARED}")
    db.execute(f"CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA {SHARED}")


def migrate(db):
    """Apply each migration once, in name order, all or none. Returns the names applied now."""
    applied = []
    with db.transaction():
        db.execute(SQL("CREATE SCHEMA IF NOT EXISTS {}").format(Identifier(db.schema)))
        db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        done = {r["name"] for r in db.execute("SELECT name FROM schema_migrations")}
        for script in sorted(MIGRATIONS.glob("*.sql")):
            if script.name not in done:
                db.execute(script.read_text(encoding="utf-8"))
                db.execute("INSERT INTO schema_migrations VALUES (%s, %s)", (script.name, utc_now()))
                applied.append(script.name)
    return applied


def drop(db):
    db.execute(SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(Identifier(db.schema)))
