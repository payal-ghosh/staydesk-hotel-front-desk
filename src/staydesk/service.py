"""Front-desk rules. Every write checks the role, runs in one transaction and leaves an audit event."""
import hashlib
import json
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from psycopg import errors

from .db import utc_now

IST = timezone(timedelta(hours=5, minutes=30))
STAFF = ("reception", "manager")
READERS = ("manager", "auditor")
SYNTHETIC_CONTACT = re.compile(r"[A-Za-z0-9._+-]+@example\.(com|org|net)")


class Invalid(ValueError):
    status = 422


class Forbidden(Exception):
    status = 403


class NotFound(Exception):
    status = 404


class Conflict(Exception):
    status = 409


class PriceUnconfirmed(Conflict):
    def __init__(self, total):
        self.total = total
        super().__init__("Confirm the current price before saving.")


@dataclass(frozen=True)
class Actor:
    username: str
    role: str
    request_id: str


def require(actor, *roles):
    if actor.role not in roles:
        raise Forbidden("Your role cannot do this.")


def parse_day(text):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text or ""):
        raise Invalid("Enter dates as YYYY-MM-DD.")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise Invalid("That date does not exist.") from None


def parse_int(text, label):
    if not re.fullmatch(r"[0-9]{1,9}", str(text)):
        raise Invalid(f"{label} must be a whole number.")
    return int(text)


def parse_money(text):
    if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,2})?", str(text)):
        raise Invalid("Enter an amount in rupees with at most two decimals.")
    return int(Decimal(text) * 100)


def parse_text(text, label, limit=80):
    text = (text or "").strip()
    if not text or len(text) > limit or not text.isprintable():
        raise Invalid(f"{label} must be 1 to {limit} characters on one line.")
    return text


def rupees(paise):
    return f"{Decimal(paise) / 100:,.2f}"


def _stay(arrival, departure):
    start, end = parse_day(arrival), parse_day(departure)
    if start >= end:
        raise Invalid("Departure must be after arrival.")
    return start, end


def _one(db, sql, *args):
    row = db.execute(sql, args).fetchone()
    if row is None:
        raise NotFound("That record does not exist.")
    return row


def _id(value):
    return parse_int(value, "ID")


def _audit(db, actor, action, *, reservation=None, room=None, old=None, new=None, reason=None):
    db.execute("INSERT INTO audit (at, business_date, actor, action, reservation_id, room_id, old_state,"
               " new_state, reason, request_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
               (utc_now(), str(today(db)), actor.username, action, reservation, room, old, new, reason,
                actor.request_id))


@contextmanager
def _inventory(message="Those dates were just taken. Search again for a free room."):
    """The database constraint decides overlaps. Turn its refusal into a readable conflict."""
    try:
        yield
    except errors.ExclusionViolation:
        raise Conflict(message) from None


# Dates

def today(db):
    row = db.execute("SELECT value FROM settings WHERE key = 'business_date'").fetchone()
    return date.fromisoformat(row["value"]) if row else datetime.now(IST).date()


def set_demo_date(db, actor, day):
    require(actor, "manager")
    day = parse_day(str(day))
    if not 2000 <= day.year <= 2100:
        raise Invalid("Choose a date between 2000 and 2100.")
    with db.transaction():
        old = str(today(db))
        db.execute("INSERT INTO settings VALUES ('business_date', %s)"
                   " ON CONFLICT (key) DO UPDATE SET value = excluded.value", (str(day),))
        _audit(db, actor, "demo_date_changed", old=old, new=str(day))


# Rooms, blocks and housekeeping

def save_room(db, actor, number, kind, capacity, rate, active=True, room_id=None):
    require(actor, "manager")
    number, kind = parse_text(number, "Room number", 10), parse_text(kind, "Room type", 40)
    capacity, rate = parse_int(capacity, "Capacity"), parse_money(rate)
    if not capacity:
        raise Invalid("Capacity must be at least 1.")
    try:
        with db.transaction():
            if room_id is None:
                room_id = db.execute("INSERT INTO rooms (number, type, capacity, rate_paise, active)"
                                     " VALUES (%s,%s,%s,%s,%s) RETURNING id",
                                     (number, kind, capacity, rate, bool(active))).fetchone()["id"]
                _audit(db, actor, "room_added", room=room_id, new="active" if active else "inactive")
                return room_id
            old = _one(db, "SELECT * FROM rooms WHERE id = %s", _id(room_id))
            if old["active"] and not active and db.execute(
                    "SELECT 1 FROM slots WHERE room_id = %s AND active AND end_date > %s UNION ALL"
                    " SELECT 1 FROM reservations WHERE room_id = %s AND state = 'checked_in'",
                    (old["id"], str(today(db)), old["id"])).fetchone():
                raise Conflict("This room has current or future bookings or blocks. Move or release them first.")
            if db.execute("SELECT 1 FROM reservations WHERE room_id = %s AND party_size > %s"
                          " AND state IN ('confirmed', 'checked_in')", (old["id"], capacity)).fetchone():
                raise Conflict("An open booking has more guests than the new capacity.")
            db.execute("UPDATE rooms SET number=%s, type=%s, capacity=%s, rate_paise=%s, active=%s WHERE id=%s",
                       (number, kind, capacity, rate, bool(active), old["id"]))
            _audit(db, actor, "room_changed", room=old["id"], old="active" if old["active"] else "inactive",
                   new="active" if active else "inactive")
            return old["id"]
    except errors.UniqueViolation:
        raise Conflict("That room number is already used.") from None


def block_room(db, actor, room_id, start, end, reason):
    require(actor, "manager")
    (first, last), reason = _stay(start, end), parse_text(reason, "Reason", 200)
    with db.transaction():
        room = _one(db, "SELECT * FROM rooms WHERE id = %s", _id(room_id))
        if first < today(db):
            raise Invalid("A block cannot start in the past.")
        if first == today(db) and _in_house(db, room["id"]):
            raise Conflict("A guest is still checked in. Check them out before blocking the room today.")
        with _inventory("The block overlaps a booking or another block."):
            slot = db.execute("INSERT INTO slots (room_id, start_date, end_date, kind)"
                              " VALUES (%s,%s,%s,'maintenance') RETURNING id",
                              (room["id"], str(first), str(last))).fetchone()["id"]
        _audit(db, actor, "room_blocked", room=room["id"], new=f"{first} to {last}", reason=reason)
        return slot


def release_block(db, actor, slot_id):
    require(actor, "manager")
    with db.transaction():
        slot = _one(db, "SELECT * FROM slots WHERE id = %s AND kind = 'maintenance'", _id(slot_id))
        if not slot["active"]:
            return
        if slot["end_date"] <= str(today(db)):
            raise Conflict("This block has already ended.")
        now = str(today(db))
        if slot["start_date"] < now:  # keep the nights already lost, free the rest
            db.execute("UPDATE slots SET end_date = %s WHERE id = %s", (now, slot["id"]))
        else:
            db.execute("UPDATE slots SET active = FALSE WHERE id = %s", (slot["id"],))
        _audit(db, actor, "block_released", room=slot["room_id"], old=f"{slot['start_date']} to {slot['end_date']}")


def _in_house(db, room_id):
    return db.execute("SELECT * FROM reservations WHERE room_id = %s AND state = 'checked_in'",
                      (room_id,)).fetchone()


def mark_clean(db, actor, room_id):
    require(actor, *STAFF)
    with db.transaction():
        room = _one(db, "SELECT * FROM rooms WHERE id = %s", _id(room_id))
        if room["cleaning_state"] == "clean":
            return
        db.execute("UPDATE rooms SET cleaning_state = 'clean' WHERE id = %s", (room["id"],))
        _audit(db, actor, "room_cleaned", room=room["id"], old="dirty", new="clean")


# Guests

def add_guest(db, actor, name, contact=""):
    require(actor, *STAFF)
    name, contact = parse_text(name, "Name"), (contact or "").strip()
    if contact and (len(contact) > 80 or not SYNTHETIC_CONTACT.fullmatch(contact)):
        raise Invalid("Use a made-up contact ending in @example.com. Do not enter real details.")
    with db.transaction():
        guest = db.execute("INSERT INTO guests (display_name, contact) VALUES (%s,%s) RETURNING id",
                           (name, contact or None)).fetchone()["id"]
        _audit(db, actor, "guest_added", new=f"guest {guest}")
        return guest


# Availability and reservations

def search(db, arrival, departure, party):
    start, end = _stay(arrival, departure)
    party = parse_int(party, "Party size")
    if not party:
        raise Invalid("Party size must be at least 1.")
    if start < today(db):
        raise Invalid("Arrival cannot be in the past.")
    nights = (end - start).days
    rooms = db.execute(
        "SELECT * FROM rooms r WHERE active AND capacity >= %s AND NOT EXISTS (SELECT 1 FROM slots s"
        " WHERE s.room_id = r.id AND s.active AND s.start_date < %s AND %s < s.end_date) ORDER BY rate_paise, number",
        (party, str(end), str(start))).fetchall()
    return [dict(r, nights=nights, total_paise=nights * r["rate_paise"]) for r in rooms]


def _bookable(db, room_id, party):
    room = _one(db, "SELECT * FROM rooms WHERE id = %s", _id(room_id))
    if not room["active"]:
        raise Conflict("That room is not in use.")
    if party > room["capacity"]:
        raise Invalid(f"Room {room['number']} holds {room['capacity']} guests.")
    return room


def create_booking(db, actor, room_id, guest_id, arrival, departure, party, request_key, confirmed_total):
    """Returns (reservation id, created). Repeating an identical request returns the first booking."""
    require(actor, *STAFF)
    (start, end), party = _stay(arrival, departure), parse_int(party, "Party size")
    request_key = parse_text(request_key, "Request key")
    if not party:
        raise Invalid("Party size must be at least 1.")
    payload = [actor.username, _id(room_id), _id(guest_id), str(start), str(end), party, str(confirmed_total)]
    request_hash = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
    with db.transaction():
        earlier = db.execute("SELECT * FROM reservations WHERE request_key = %s", (request_key,)).fetchone()
        if earlier:
            if earlier["request_hash"] != request_hash:
                raise Conflict("This form was already used for a different booking. Start again.")
            return earlier["id"], False
        if start < today(db):
            raise Invalid("Arrival cannot be in the past.")
        room = _bookable(db, room_id, party)
        _one(db, "SELECT 1 FROM guests WHERE id = %s", _id(guest_id))
        total = (end - start).days * room["rate_paise"]
        if str(confirmed_total) != str(total):
            raise PriceUnconfirmed(total)
        booking = db.execute(
            "INSERT INTO reservations (room_id, guest_id, arrival, departure, party_size, rate_paise,"
            " request_key, request_hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (room["id"], _id(guest_id), str(start), str(end), party, room["rate_paise"],
             request_key, request_hash)).fetchone()["id"]
        with _inventory():
            db.execute("INSERT INTO slots (room_id, start_date, end_date, kind, reservation_id) VALUES (%s,%s,%s,'stay',%s)",
                       (room["id"], str(start), str(end), booking))
        _audit(db, actor, "booked", reservation=booking, room=room["id"], new="confirmed")
        return booking, True


def _booking(db, booking_id):
    return _one(db, "SELECT * FROM reservations WHERE id = %s", _id(booking_id))


def amend_booking(db, actor, booking_id, version, room_id, arrival, departure, confirmed_total=None):
    """Move dates or room before check-in, at the target room's current rate."""
    require(actor, *STAFF)
    start, end = _stay(arrival, departure)
    with db.transaction():
        old = _booking(db, booking_id)
        if old["state"] != "confirmed":
            raise Conflict("Only a confirmed booking can be changed.")
        if parse_int(version, "Version") != old["version"]:
            raise Conflict("Someone else changed this booking. Review the latest details and try again.")
        if start < today(db):
            raise Invalid("Arrival cannot be in the past.")
        room = _bookable(db, room_id, old["party_size"])
        total = (end - start).days * room["rate_paise"]
        if folio(db, old)["received"] > total:
            raise Conflict("The new price is below what was received. Ask a manager to reverse a receipt first.")
        with _inventory():
            db.execute("UPDATE slots SET room_id = %s, start_date = %s, end_date = %s WHERE reservation_id = %s",
                       (room["id"], str(start), str(end), old["id"]))
        if str(confirmed_total) != str(total):
            raise PriceUnconfirmed(total)  # rolls the move back
        db.execute("UPDATE reservations SET room_id=%s, arrival=%s, departure=%s, rate_paise=%s, version=version+1"
                   " WHERE id=%s", (room["id"], str(start), str(end), room["rate_paise"], old["id"]))
        _audit(db, actor, "amended", reservation=old["id"], room=room["id"],
               old=f"room {old['room_id']}, {old['arrival']} to {old['departure']}",
               new=f"room {room['id']}, {start} to {end}")


def _move(db, actor, booking, state, action, reason=None):
    db.execute("UPDATE reservations SET state = %s, version = version + 1 WHERE id = %s", (state, booking["id"]))
    _audit(db, actor, action, reservation=booking["id"], room=booking["room_id"], old=booking["state"],
           new=state, reason=reason)


def check_in(db, actor, booking_id):
    require(actor, *STAFF)
    with db.transaction():
        booking = _booking(db, booking_id)
        if booking["state"] == "checked_in":
            return
        if booking["state"] != "confirmed":
            raise Conflict("This booking is closed.")
        if booking["arrival"] != str(today(db)):
            raise Conflict(f"Check-in is only possible on {booking['arrival']}.")
        if _in_house(db, booking["room_id"]):
            raise Conflict("The previous guest has not checked out of this room.")
        room = _one(db, "SELECT * FROM rooms WHERE id = %s", booking["room_id"])
        if room["cleaning_state"] != "clean":
            raise Conflict(f"Room {room['number']} has not been cleaned yet.")
        _move(db, actor, booking, "checked_in", "checked_in")


def _release(db, actor, booking_id, state, reason):
    booking = _booking(db, booking_id)
    if booking["state"] == state:
        return
    if booking["state"] != "confirmed":
        raise Conflict("Only a confirmed booking can be cancelled or marked as a no-show.")
    if state == "no_show" and booking["arrival"] >= str(today(db)):
        raise Conflict("A no-show can be recorded from the day after arrival.")
    if folio(db, booking)["received"]:
        raise Conflict("Money has been received. Ask a manager to reverse it first.")
    db.execute("UPDATE slots SET active = FALSE WHERE reservation_id = %s", (booking["id"],))
    _move(db, actor, booking, state, state, reason)


def cancel(db, actor, booking_id, reason):
    require(actor, *STAFF)
    reason = parse_text(reason, "Reason", 200)
    with db.transaction():
        _release(db, actor, booking_id, "cancelled", reason)


def no_show(db, actor, booking_id):
    require(actor, *STAFF)
    with db.transaction():
        _release(db, actor, booking_id, "no_show", None)


def _complete(db, actor, booking, action, reason=None):
    if folio(db, booking)["balance"]:
        raise Conflict("The balance must be zero before checkout.")
    db.execute("UPDATE rooms SET cleaning_state = 'dirty' WHERE id = %s", (booking["room_id"],))
    _move(db, actor, booking, "checked_out", action, reason)


def check_out(db, actor, booking_id):
    require(actor, *STAFF)
    with db.transaction():
        booking = _booking(db, booking_id)
        if booking["state"] == "checked_out":
            return
        if booking["state"] != "checked_in":
            raise Conflict("Only a checked-in guest can check out.")
        if booking["departure"] < str(today(db)):
            raise Conflict("This departure is overdue. A manager must record a late checkout.")
        if booking["departure"] > str(today(db)):
            raise Conflict(f"Checkout is scheduled for {booking['departure']}.")
        _complete(db, actor, booking, "checked_out")


def late_check_out(db, actor, booking_id, reason):
    """Billed dates stay as booked. The audit event keeps the real time and the reason."""
    require(actor, "manager")
    reason = parse_text(reason, "Reason", 200)
    with db.transaction():
        booking = _booking(db, booking_id)
        if booking["state"] == "checked_out":
            return
        if booking["state"] != "checked_in" or booking["departure"] >= str(today(db)):
            raise Conflict("Late checkout is only for a checked-in guest past their departure date.")
        _complete(db, actor, booking, "late_checked_out", reason)


# Folio

def folio(db, booking):
    nights = (date.fromisoformat(booking["departure"]) - date.fromisoformat(booking["arrival"])).days
    received = db.execute("SELECT COALESCE(SUM(CASE type WHEN 'receipt' THEN amount_paise ELSE -amount_paise END), 0)::BIGINT"
                          " AS paise FROM ledger WHERE reservation_id = %s", (booking["id"],)).fetchone()["paise"]
    charge = nights * booking["rate_paise"]
    return {"nights": nights, "charge": charge, "received": received, "balance": charge - received}


def _post(db, actor, booking, kind, amount, key, reversal_of=None):
    return db.execute("INSERT INTO ledger (reservation_id, type, amount_paise, reversal_of, request_key, actor,"
                      " business_date, at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (booking["id"], kind, amount, reversal_of, key, actor.username, str(today(db)),
                       utc_now())).fetchone()["id"]


def add_receipt(db, actor, booking_id, amount, request_key):
    """Record a simulated receipt. No payment is taken."""
    require(actor, *STAFF)
    paise, request_key = parse_money(amount), parse_text(request_key, "Request key")
    if not paise:
        raise Invalid("The amount must be more than zero.")
    with db.transaction():
        booking = _booking(db, booking_id)
        earlier = db.execute("SELECT * FROM ledger WHERE request_key = %s", (request_key,)).fetchone()
        if earlier:
            if (earlier["reservation_id"], earlier["type"], earlier["amount_paise"], earlier["actor"]) != (
                    booking["id"], "receipt", paise, actor.username):
                raise Conflict("This form was already used for a different receipt. Start again.")
            return earlier["id"]
        if booking["state"] not in ("confirmed", "checked_in"):
            raise Conflict("This booking is closed.")
        if paise > folio(db, booking)["balance"]:
            raise Invalid("The amount is more than the balance.")
        entry = _post(db, actor, booking, "receipt", paise, request_key)
        _audit(db, actor, "receipt_added", reservation=booking["id"], new=f"entry {entry}")
        return entry


def reverse_receipt(db, actor, entry_id, reason):
    require(actor, "manager")
    reason = parse_text(reason, "Reason", 200)
    with db.transaction():
        entry = _one(db, "SELECT * FROM ledger WHERE id = %s AND type = 'receipt'", _id(entry_id))
        booking = _booking(db, entry["reservation_id"])
        if booking["state"] not in ("confirmed", "checked_in"):
            raise Conflict("This booking is closed.")
        if db.execute("SELECT 1 FROM ledger WHERE reversal_of = %s", (entry["id"],)).fetchone():
            raise Conflict("This receipt was already reversed.")
        new = _post(db, actor, booking, "reversal", entry["amount_paise"], f"reversal-{entry['id']}", entry["id"])
        _audit(db, actor, "receipt_reversed", reservation=booking["id"], old=f"entry {entry['id']}",
               new=f"entry {new}", reason=reason)


# Reports

def report(db, actor, start, end):
    """Room figures cover completed nights only. Receipts use the date they were recorded."""
    require(actor, *READERS)
    first, last = _stay(start, end)
    if (last - first).days > 366:
        raise Invalid("Choose a range of at most 366 days.")
    completed = min(last, today(db))
    stays = db.execute("SELECT * FROM reservations WHERE state IN ('checked_in', 'checked_out')"
                       " AND arrival < %s AND departure > %s", (str(completed), str(first))).fetchall()
    blocks = db.execute("SELECT * FROM slots WHERE kind = 'maintenance' AND active"
                        " AND start_date < %s AND end_date > %s", (str(completed), str(first))).fetchall()
    active = {r["id"] for r in db.execute("SELECT id FROM rooms WHERE active")}
    occupied = sellable = earned = 0
    for n in range(max(0, (completed - first).days)):
        night = str(first + timedelta(days=n))
        tonight = [s for s in stays if s["arrival"] <= night < s["departure"]]
        blocked = {b["room_id"] for b in blocks if b["start_date"] <= night < b["end_date"]}
        occupied += len(tonight)
        earned += sum(s["rate_paise"] for s in tonight)
        sellable += len((active | {s["room_id"] for s in tonight}) - blocked)
    received = db.execute(
        "SELECT COALESCE(SUM(CASE type WHEN 'receipt' THEN amount_paise ELSE -amount_paise END), 0)::BIGINT AS paise FROM ledger"
        " WHERE business_date >= %s AND business_date < %s", (str(first), str(last))).fetchone()["paise"]
    return {"start": str(first), "end": str(last), "completed_through": str(completed), "occupied": occupied,
            "sellable": sellable, "earned_paise": earned, "received_paise": received,
            "occupancy": f"{Decimal(100 * occupied) / sellable:.2f}%" if sellable else "Unavailable"}


def mask_name(name):
    return " ".join(part[0] + "***" for part in name.split())


def mask_contact(contact):
    return contact[0] + "***@" + contact.split("@")[1] if contact else None


def guest_view(actor, row):
    """Auditors never receive full names or contacts."""
    row = dict(row)
    if actor.role == "auditor":
        row["display_name"] = mask_name(row["display_name"])
        if "contact" in row:
            row["contact"] = mask_contact(row["contact"])
    return row


def audit_events(db, actor, booking_id=None):
    where, args = ("WHERE reservation_id = %s", (_id(booking_id),)) if booking_id else ("", ())
    rows = [dict(r) for r in db.execute(f"SELECT * FROM audit {where} ORDER BY id DESC", args)]
    if actor.role == "auditor":  # free text could name a person
        for row in rows:
            row["reason"] = "Recorded, hidden" if row["reason"] else None
    return rows
