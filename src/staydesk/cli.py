"""Setup and local server commands."""
import argparse
import logging
import os
import secrets

import uvicorn

from . import auth, service
from .db import connect, database_path, migrate, transaction
from .service import Actor

DEMO_DATE = "2026-06-10"


def seed(path, password):
    """Five rooms, one block, one arrival and one departure, both in room 102."""
    with connect(path) as db:
        with transaction(db):
            for role in ("reception", "manager", "auditor"):
                db.execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                           (role, auth.hash_password(password), role))
        manager = Actor("manager", "manager", "seed")
        service.set_demo_date(db, manager, "2026-06-08")
        rooms = [service.save_room(db, manager, *room) for room in (
            ("101", "Standard", 2, "1500"), ("102", "Standard", 2, "1500"), ("103", "Family", 3, "2200"),
            ("104", "Suite", 4, "3000"), ("105", "Single", 1, "900"))]
        leaving = service.add_guest(db, manager, "Sample Guest One", "one@example.com")
        coming = service.add_guest(db, manager, "Sample Guest Two", "two@example.com")
        service.block_room(db, manager, rooms[4], "2026-06-09", "2026-06-12", "Repainting")
        stay, _ = service.create_booking(db, manager, rooms[1], leaving, "2026-06-08", DEMO_DATE, 2,
                                         "seed-departure", 300000)
        service.check_in(db, manager, stay)
        service.add_receipt(db, manager, stay, "1000", "seed-receipt")
        service.create_booking(db, manager, rooms[1], coming, DEMO_DATE, "2026-06-12", 2, "seed-arrival", 300000)
        service.set_demo_date(db, manager, DEMO_DATE)


def reset(path):
    for suffix in ("", "-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="run.py", description="StayDesk hotel front desk demo")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply pending database migrations")
    commands.add_parser("demo", help="replace the demo database with fresh synthetic data")
    serve = commands.add_parser("serve", help="start the site on this computer only")
    serve.add_argument("--port", type=int, default=8602)
    args = parser.parse_args(argv)
    path = database_path()
    if args.command == "migrate":
        print("Applied:", ", ".join(migrate(path)) or "nothing, already up to date")
    elif args.command == "demo":
        reset(path)
        migrate(path)
        password = os.environ.get("STAYDESK_DEMO_PASSWORD") or secrets.token_urlsafe(9)
        seed(path, password)
        print(f"Demo ready, dated {DEMO_DATE}. Users: reception, manager, auditor.")
        if not os.environ.get("STAYDESK_DEMO_PASSWORD"):
            print(f"Password for all three, on this computer only: {password}")
    else:
        migrate(path)
        logging.basicConfig(level=logging.INFO, format="%(message)s", filename=path.with_name("events.log"))
        print(f"StayDesk is at http://127.0.0.1:{args.port}")
        uvicorn.run("staydesk.web:app", host="127.0.0.1", port=args.port, access_log=False, log_level="warning")
    return 0
