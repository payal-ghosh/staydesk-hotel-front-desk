"""Synthetic demo data."""
from . import auth, service
from .service import Actor

DEMO_DATE = "2026-06-10"


def seed(db, password):
    """Five rooms, one block, one arrival and one departure, both in room 102."""
    password_hash = auth.hash_password(password)
    with db.transaction():
        for role in ("reception", "manager", "auditor"):
            db.execute("INSERT INTO users (username, password_hash, role) VALUES (%s,%s,%s)",
                       (role, password_hash, role))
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
