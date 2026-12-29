# Requirements and evidence

Tests are in `tests/`; the ID is part of each test name.

| ID | Behaviour | Evidence |
|---|---|---|
| H01 | Availability by date, capacity and block | `test_H01_*` |
| H02 | One winner for parallel bookings; safe retries; rate snapshot | `test_H02_*`: ten rounds of two simultaneous clients, SQLite only |
| H03 | Versioned amendments with price confirmation | `test_H03_*`, `test_amend_asks_for_the_new_price` |
| H04 | Check-in, cancel and no-show rules | `test_H04_*` |
| H05 | Folio, receipts, one reversal | `test_H05_*` |
| H06 | Zero balance and scheduled date for checkout | `test_H06_*` |
| H07 | Maintenance blocks, deactivation, cleaning | `test_H07_*` |
| H08 | Occupancy and revenue definitions | `test_H08_*` |
| H09 | Roles, masking, history | `test_H09_*` |
| H10 | Overdue guests and late checkout | `test_H10_*` |
| C01 | Repeatable demo and migrations | `test_C01_*`; clean install **not verified** |
| C02 | Localhost, sign-in, roles, CSRF | `test_C02_*`; public version: `tests/test_hosted.py` |
| C03 | File import limits | Not applicable: nothing is imported |
| C04 | UTC event times, Asia/Kolkata hotel date, exact money | Schema and `test_H05_*`. Audit export contains no user-entered text |
| C05 | 360 and 1366 px, keyboard booking and check-in | `docs/screenshots/`, scripted browser run. No screen-reader test |
| C06 | Readable failure, unchanged data, sanitised log | `test_C06_*` |
| C07 | p95 under 2 s | At most 11 ms over 30 warm in-process loads of four pages (`tests/bench.py`; Ryzen 7 260, 23 GB, Windows 11, 26 December 2026). Target hardware **not tested** |
| C08 | Synthetic guests only | `test_C08_*`, [DATA_PROVENANCE.md](DATA_PROVENANCE.md) |

## Differs from the specification

FastAPI, Jinja and SQLite replace Django and PostgreSQL. The overlap rule is a trigger instead of an exclusion constraint, so the PostgreSQL concurrency test has not been run.

## Open

- Decide whether to move to Django and PostgreSQL.
- Install from `requirements.lock` in a clean environment.
- Repeat the timing on a 4-core, 8 GB computer.
- Owner's manual walkthrough.
