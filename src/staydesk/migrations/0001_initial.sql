CREATE TABLE users (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('reception', 'manager', 'auditor'))
);
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    csrf TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- Money is stored as whole paise, so sums are exact.
CREATE TABLE rooms (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    rate_paise BIGINT NOT NULL CHECK (rate_paise >= 0),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    cleaning_state TEXT NOT NULL DEFAULT 'clean' CHECK (cleaning_state IN ('clean', 'dirty'))
);
CREATE TABLE guests (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    display_name TEXT NOT NULL,
    contact TEXT
);
CREATE TABLE reservations (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    guest_id INTEGER NOT NULL REFERENCES guests(id),
    arrival DATE NOT NULL,
    departure DATE NOT NULL,
    party_size INTEGER NOT NULL CHECK (party_size > 0),
    rate_paise BIGINT NOT NULL CHECK (rate_paise >= 0),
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
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('stay', 'maintenance')),
    reservation_id INTEGER UNIQUE REFERENCES reservations(id),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    CHECK (start_date < end_date),
    CHECK ((kind = 'stay') = (reservation_id IS NOT NULL)),
    CONSTRAINT slots_no_overlap EXCLUDE USING gist
        (room_id WITH =, daterange(start_date, end_date) WITH &&) WHERE (active)
);

CREATE TABLE ledger (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reservation_id INTEGER NOT NULL REFERENCES reservations(id),
    type TEXT NOT NULL CHECK (type IN ('receipt', 'reversal')),
    amount_paise BIGINT NOT NULL CHECK (amount_paise > 0),
    reversal_of INTEGER UNIQUE REFERENCES ledger(id),
    request_key TEXT NOT NULL UNIQUE,
    actor TEXT NOT NULL,
    business_date DATE NOT NULL,
    at TEXT NOT NULL,
    CHECK ((type = 'reversal') = (reversal_of IS NOT NULL))
);
CREATE TABLE audit (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at TEXT NOT NULL,
    business_date DATE NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    reservation_id INTEGER REFERENCES reservations(id),
    room_id INTEGER REFERENCES rooms(id),
    old_state TEXT,
    new_state TEXT,
    reason TEXT,
    request_id TEXT NOT NULL
);
CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;
CREATE TRIGGER ledger_is_kept BEFORE UPDATE OR DELETE ON ledger FOR EACH ROW EXECUTE FUNCTION refuse_change();
CREATE TRIGGER audit_is_kept BEFORE UPDATE OR DELETE ON audit FOR EACH ROW EXECUTE FUNCTION refuse_change();
