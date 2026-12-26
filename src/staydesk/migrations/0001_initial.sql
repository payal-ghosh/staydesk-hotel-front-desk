CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('reception', 'manager', 'auditor'))
);
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    csrf TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- Money is stored as whole paise, so sums are exact.
CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    rate_paise INTEGER NOT NULL CHECK (rate_paise >= 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    cleaning_state TEXT NOT NULL DEFAULT 'clean' CHECK (cleaning_state IN ('clean', 'dirty'))
);
CREATE TABLE guests (
    id INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    contact TEXT
);
CREATE TABLE reservations (
    id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    guest_id INTEGER NOT NULL REFERENCES guests(id),
    arrival TEXT NOT NULL,
    departure TEXT NOT NULL,
    party_size INTEGER NOT NULL CHECK (party_size > 0),
    rate_paise INTEGER NOT NULL CHECK (rate_paise >= 0),
    state TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (state IN ('confirmed', 'checked_in', 'checked_out', 'cancelled', 'no_show')),
    version INTEGER NOT NULL DEFAULT 1,
    request_key TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    CHECK (arrival < departure)
);
CREATE UNIQUE INDEX one_guest_in_house ON reservations(room_id) WHERE state = 'checked_in';

-- Bookings and maintenance share one inventory table. Ranges are half-open: [start, end).
CREATE TABLE slots (
    id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('stay', 'maintenance')),
    reservation_id INTEGER UNIQUE REFERENCES reservations(id),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    CHECK (start < end),
    CHECK ((kind = 'stay') = (reservation_id IS NOT NULL))
);
CREATE INDEX slots_by_room ON slots(room_id, start) WHERE active = 1;
CREATE TRIGGER slots_no_overlap_insert BEFORE INSERT ON slots WHEN NEW.active = 1
BEGIN
    SELECT RAISE(ABORT, 'slot_overlap') WHERE EXISTS (
        SELECT 1 FROM slots WHERE room_id = NEW.room_id AND active = 1
            AND start < NEW.end AND NEW.start < end);
END;
CREATE TRIGGER slots_no_overlap_update BEFORE UPDATE ON slots WHEN NEW.active = 1
BEGIN
    SELECT RAISE(ABORT, 'slot_overlap') WHERE EXISTS (
        SELECT 1 FROM slots WHERE room_id = NEW.room_id AND active = 1 AND id <> OLD.id
            AND start < NEW.end AND NEW.start < end);
END;

CREATE TABLE ledger (
    id INTEGER PRIMARY KEY,
    reservation_id INTEGER NOT NULL REFERENCES reservations(id),
    type TEXT NOT NULL CHECK (type IN ('receipt', 'reversal')),
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    reversal_of INTEGER UNIQUE REFERENCES ledger(id),
    request_key TEXT NOT NULL UNIQUE,
    actor TEXT NOT NULL,
    business_date TEXT NOT NULL,
    at TEXT NOT NULL,
    CHECK ((type = 'reversal') = (reversal_of IS NOT NULL))
);
CREATE TABLE audit (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    business_date TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    reservation_id INTEGER REFERENCES reservations(id),
    room_id INTEGER REFERENCES rooms(id),
    old_state TEXT,
    new_state TEXT,
    reason TEXT,
    request_id TEXT NOT NULL
);
CREATE TRIGGER ledger_no_update BEFORE UPDATE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
