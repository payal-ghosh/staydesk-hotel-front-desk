# StayDesk

[Watch the recorded demo](https://payal-ghosh.github.io/project-demos/#staydesk)

StayDesk is a front desk for one small hotel. Reception can find a room, book it, check the guest in, record a mock receipt and check them out. A manager also looks after rooms, blocks, reversals and the report. An auditor can read everything with guest details masked, and change nothing.

**Status:** working local prototype with made-up guests. It has not been used by a hotel. It takes no payments and must not hold real guest details.

![Booking page with sample data](docs/screenshots/booking-1366.png)

## Set up (Windows PowerShell, Python 3.12)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
```

Installation needs the internet. Everything after it runs offline.

## Try the demo

```powershell
python run.py demo
python run.py serve
```

`demo` replaces the local demo database, then prints a password for the users `reception`, `manager` and `auditor`. Open http://127.0.0.1:8602.

The hotel date is fixed at 10 June 2026; the manager can change it on the Today page. A walkthrough:

1. As reception, open booking 2 and try to check in. The previous guest is still in room 102.
2. As manager, reverse the ₹1,000 receipt on booking 1. The balance returns to ₹3,000.
3. As reception, record ₹3,000 and check booking 1 out. Room 102 now needs cleaning.
4. Mark it clean under Housekeeping, then check booking 2 in.
5. Open the same free room in two browser windows and confirm both. The second is refused and shown the rooms still free.

To start with an empty database, run `python run.py migrate`. There is no screen for creating users yet, so only the demo has sign-ins.

## How double booking is prevented

Stays and maintenance blocks share one table of date ranges per room. A database trigger rejects any overlap, and each change runs in a transaction that takes the write lock first. A stay ends on its departure date, so another guest can arrive that day.

The database is SQLite, which needs no server. The original specification asked for Django with PostgreSQL and its exclusion constraint; neither was installed. SQLite allows one writer at a time, which suits a single front desk but not a busy multi-site system.

More detail: [data model and booking states](docs/DESIGN.md), [sample folio](docs/SAMPLE_FOLIO.md).

## Tests

```powershell
python -m unittest
```

[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) links each requirement to its test and lists what is unverified.

## Limitations

- One room per booking. No early departure, tax, extras, channel manager or card handling.
- Sellable nights use the rooms in use today, because past changes to that setting are not stored by date.
- Sign-in has no rate limit and cookies are sent over plain HTTP. Do not expose it beyond this computer.

**Latest interface checks:** [Desktop, phone and dark mode](docs/UI_VERIFICATION.md), with updated screenshots.
