"""Password hashing and server-side sessions."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

SESSION_HOURS = 8


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${key.hex()}"


def verify_password(password, stored):
    return hmac.compare_digest(hash_password(password, bytes.fromhex(stored.split("$")[0])), stored)


UNKNOWN_USER = hash_password(secrets.token_hex())


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def sign_in(db, username, password):
    """Return a session token, or None. Unknown users cost the same time as wrong passwords."""
    user = db.execute("SELECT * FROM users WHERE username = %s", (username,)).fetchone()
    if not verify_password(password, user["password_hash"] if user else UNKNOWN_USER) or not user:
        return None
    return open_session(db, user["id"])


def open_session(db, user_id):
    token, now = secrets.token_urlsafe(32), datetime.now(timezone.utc)
    with db.transaction():
        db.execute("DELETE FROM sessions WHERE expires_at < %s", (now.isoformat(),))
        db.execute("INSERT INTO sessions VALUES (%s,%s,%s,%s)",
                   (_token_hash(token), user_id, secrets.token_urlsafe(32),
                    (now + timedelta(hours=SESSION_HOURS)).isoformat()))
    return token


def session(db, token):
    return db.execute("SELECT u.username, u.role, s.csrf FROM sessions s JOIN users u ON u.id = s.user_id"
                      " WHERE s.token_hash = %s AND s.expires_at > %s",
                      (_token_hash(token or ""), datetime.now(timezone.utc).isoformat())).fetchone()


def sign_out(db, token):
    db.execute("DELETE FROM sessions WHERE token_hash = %s", (_token_hash(token),))
