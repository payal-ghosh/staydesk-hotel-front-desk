"""Public demo mode: each visitor works in a private, temporary schema."""
import hashlib
import secrets

from .db import SHARED, drop, migrate, prepare
from .demo import seed

IDLE = "1 hour"
MAX_VISITS = 100
NEW_VISITS_PER_MINUTE = 20
CHANGES_PER_MINUTE = 60
MAX_SCHEMA_BYTES = 3 * 1024 * 1024


class Busy(Exception):
    """A limit was reached. The visitor can try again shortly."""


def _hash(token):
    return hashlib.sha256((token or "").encode()).hexdigest()


def _schema(token_hash):
    return f"visit_{token_hash[:32]}"


def open_visit(db, token, change):
    """Point db at the visitor's schema. False if the visit is unknown or has expired."""
    if not token:
        return False
    visit = db.execute(
        f"UPDATE {SHARED}.visits SET seen = now(),"
        " minute = CASE WHEN minute < now() - interval '1 minute' THEN now() ELSE minute END,"
        " changes = CASE WHEN minute < now() - interval '1 minute' THEN 0 ELSE changes END + %s"
        " WHERE token_hash = %s AND seen > now() - %s::interval RETURNING changes",
        (int(change), _hash(token), IDLE)).fetchone()
    if not visit:
        return False
    db.schema = _schema(_hash(token))
    if change and (visit["changes"] > CHANGES_PER_MINUTE or _size(db) > MAX_SCHEMA_BYTES):
        raise Busy
    return True


def _size(db):
    return db.execute("SELECT COALESCE(SUM(pg_total_relation_size(oid)), 0)::BIGINT AS bytes FROM pg_class"
                      " WHERE relnamespace = to_regnamespace(%s) AND relkind = 'r'", (db.schema,)).fetchone()["bytes"]


def start_visit(db):
    """Build a fresh copy of the demo, point db at it and return the token that opens it."""
    remove_expired(db)
    token = secrets.token_urlsafe(32)
    with db.transaction():  # holds the shared lock, so two new visitors cannot both take the last place
        visits = db.execute("SELECT COUNT(*) AS live, COUNT(*) FILTER (WHERE started > now() - interval '1 minute')"
                            " AS recent FROM visits").fetchone()
        if visits["live"] >= MAX_VISITS or visits["recent"] >= NEW_VISITS_PER_MINUTE:
            raise Busy
        db.execute("INSERT INTO visits (token_hash) VALUES (%s)", (_hash(token),))
    db.schema = _schema(_hash(token))
    with db.transaction():  # outside the shared lock, so visitors arriving together do not queue
        migrate(db)
        seed(db, secrets.token_urlsafe(32))  # nobody is told this password, and sign-in with one is off
    return token


def remove_expired(db):
    """Delete the schemas of visitors who left. Returns how many. Leaves db in the shared schema."""
    db.schema = SHARED
    with db.transaction():
        prepare(db)
        db.execute("CREATE TABLE IF NOT EXISTS visits (token_hash TEXT PRIMARY KEY,"
                   " started TIMESTAMPTZ NOT NULL DEFAULT now(), seen TIMESTAMPTZ NOT NULL DEFAULT now(),"
                   " minute TIMESTAMPTZ NOT NULL DEFAULT now(), changes INTEGER NOT NULL DEFAULT 0)")
        expired = db.execute("DELETE FROM visits WHERE seen <= now() - %s::interval RETURNING token_hash",
                             (IDLE,)).fetchall()
        for visit in expired:
            db.schema = _schema(visit["token_hash"])
            drop(db)
        db.schema = SHARED
    return len(expired)
