"""H01 to H08 and H10 against a real database file."""
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from staydesk import service
from staydesk.cli import reset, seed
from staydesk.db import connect, migrate
from staydesk.service import Actor, Conflict, Forbidden, Invalid

DESK = Actor("reception", "reception", "test")
MANAGER = Actor("manager", "manager", "test")
AUDITOR = Actor("auditor", "auditor", "test")


class RuleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        migrate(self.path)
        connection = connect(self.path)
        self.db = connection.__enter__()
        self.addCleanup(connection.__exit__, None, None, None)
        self.on("2026-06-10")
        self.room = service.save_room(self.db, MANAGER, "1", "Double", 2, "1500")
        self.guest = service.add_guest(self.db, DESK, "Sample Guest", "guest@example.com")
        self.keys = 0

    def on(self, day):
        service.set_demo_date(self.db, MANAGER, day)

    def book(self, arrival="2026-06-10", departure="2026-06-12", room=None, party=2, key=None, total=None, db=None):
        self.keys += 1
        nights = int(departure[-2:]) - int(arrival[-2:])
        return service.create_booking(db or self.db, DESK, room or self.room, self.guest, arrival, departure, party,
                                      key or f"key-{self.keys}", nights * 150000 if total is None else total)[0]

    def row(self, table, identity):
        return self.db.execute(f"SELECT * FROM {table} WHERE id = ?", (identity,)).fetchone()

    def count(self, table):
        return self.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def events(self, action):
        return self.db.execute("SELECT * FROM audit WHERE action = ?", (action,)).fetchall()

    def settle(self, booking):
        balance = service.folio(self.db, self.row("reservations", booking))["balance"]
        return service.add_receipt(self.db, DESK, booking, str(balance // 100), f"settle-{booking}")

    def test_H01_capacity_and_half_open_dates(self):
        self.assertEqual(service.search(self.db, "2026-06-10", "2026-06-12", 3), [])
        with self.assertRaises(Invalid):
            self.book(party=3)
        self.book()
        self.assertEqual(len(service.search(self.db, "2026-06-12", "2026-06-13", 2)), 1)
        self.assertEqual(service.search(self.db, "2026-06-11", "2026-06-13", 2), [])

    def test_H01_inactive_and_blocked_rooms_are_hidden(self):
        service.block_room(self.db, MANAGER, self.room, "2026-06-20", "2026-06-22", "Repairs")
        self.assertEqual(service.search(self.db, "2026-06-21", "2026-06-23", 1), [])
        spare = service.save_room(self.db, MANAGER, "2", "Double", 2, "1500", active=False)
        self.assertNotIn(spare, [r["id"] for r in service.search(self.db, "2026-06-10", "2026-06-11", 1)])
        with self.assertRaises(Conflict):
            self.book(room=spare)

    def test_H01_bad_input(self):
        for args in (("2026-06-12", "2026-06-12", 1), ("2026-06-12", "2026-06-10", 1), ("2026-02-30", "2026-03-02", 1),
                     ("2026-06-10", "2026-06-11", 0), ("2026-06-10", "2026-06-11", "-1"), ("2026-06-09", "2026-06-11", 1)):
            with self.subTest(args), self.assertRaises(Invalid):
                service.search(self.db, *args)

    def test_H02_parallel_clients_get_one_booking(self):
        for attempt in range(10):
            day = f"2026-07-{attempt + 10}"
            gate = Barrier(2)

            def client(name):
                with connect(self.path) as db:
                    gate.wait()
                    try:
                        return self.book(day, f"2026-07-{attempt + 11}", key=f"{name}-{attempt}", db=db)
                    except Conflict:
                        return "conflict"

            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(client, "ab"))
            self.assertEqual(results.count("conflict"), 1, results)
        self.assertEqual(self.count("reservations"), 10)
        self.assertEqual(self.count("slots"), 10)

    def test_H02_database_itself_rejects_an_overlap(self):
        self.book()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "slot_overlap"):
            self.db.execute("INSERT INTO slots (room_id, start, end, kind) VALUES (?,'2026-06-11','2026-06-13','maintenance')",
                            (self.room,))

    def test_H02_retry_and_reused_key(self):
        first = self.book(key="same")
        self.assertEqual(self.book(key="same"), first)
        self.assertEqual(len(self.events("booked")), 1)
        with self.assertRaises(Conflict):
            self.book("2026-06-20", "2026-06-21", key="same")

    def test_H02_rate_is_a_snapshot_and_price_is_confirmed(self):
        booking = self.book()
        service.save_room(self.db, MANAGER, "1", "Double", 2, "1800", room_id=self.room)
        self.assertEqual(self.row("reservations", booking)["rate_paise"], 150000)
        with self.assertRaises(service.PriceUnconfirmed):
            self.book("2026-06-20", "2026-06-21")

    def test_H03_second_editor_conflicts(self):
        booking = self.book()
        service.amend_booking(self.db, DESK, booking, 1, self.room, "2026-06-11", "2026-06-12", 150000)
        with self.assertRaises(Conflict):
            service.amend_booking(self.db, DESK, booking, 1, self.room, "2026-06-13", "2026-06-14", 150000)
        self.assertEqual(self.row("reservations", booking)["arrival"], "2026-06-11")

    def test_H03_failed_or_unconfirmed_move_keeps_the_first_slot(self):
        booking = self.book()
        self.book("2026-06-14", "2026-06-16")
        with self.assertRaises(Conflict):
            service.amend_booking(self.db, DESK, booking, 1, self.room, "2026-06-15", "2026-06-17", 300000)
        with self.assertRaises(service.PriceUnconfirmed):
            service.amend_booking(self.db, DESK, booking, 1, self.room, "2026-06-10", "2026-06-13")
        slot = self.db.execute("SELECT * FROM slots WHERE reservation_id = ?", (booking,)).fetchone()
        self.assertEqual((slot["start"], slot["end"]), ("2026-06-10", "2026-06-12"))
        self.assertEqual(self.row("reservations", booking)["version"], 1)

    def test_H03_no_changes_after_check_in_or_below_receipts(self):
        booking = self.book()
        self.settle(booking)
        with self.assertRaisesRegex(Conflict, "below what was received"):
            service.amend_booking(self.db, DESK, booking, 1, self.room, "2026-06-10", "2026-06-11", 150000)
        service.check_in(self.db, DESK, booking)
        with self.assertRaises(Conflict):
            service.amend_booking(self.db, DESK, booking, 2, self.room, "2026-06-10", "2026-06-13", 450000)

    def test_H04_check_in_rules(self):
        booking = self.book()
        self.db.execute("UPDATE rooms SET cleaning_state = 'dirty'")
        with self.assertRaisesRegex(Conflict, "cleaned"):
            service.check_in(self.db, DESK, booking)
        service.mark_clean(self.db, DESK, self.room)
        service.check_in(self.db, DESK, booking)
        service.check_in(self.db, DESK, booking)
        self.assertEqual(len(self.events("checked_in")), 1)
        with self.assertRaises(Conflict):
            service.cancel(self.db, DESK, booking, "Changed plans")
        with self.assertRaises(Conflict):
            service.check_in(self.db, DESK, self.book("2026-06-20", "2026-06-21"))

    def test_H04_cancel_and_no_show_free_the_room(self):
        booking = self.book()
        service.cancel(self.db, DESK, booking, "Changed plans")
        booking = self.book()
        with self.assertRaises(Conflict):
            service.no_show(self.db, DESK, booking)
        self.on("2026-06-11")
        service.no_show(self.db, DESK, booking)
        self.assertEqual(len(service.search(self.db, "2026-06-11", "2026-06-12", 2)), 1)
        with self.assertRaises(Conflict):
            service.cancel(self.db, DESK, booking, "Too late")

    def test_H05_folio_receipts_and_reversal(self):
        booking = self.book()
        receipt = service.add_receipt(self.db, DESK, booking, "1000", "r1")
        self.assertEqual(service.add_receipt(self.db, DESK, booking, "1000", "r1"), receipt)
        balance = lambda: service.folio(self.db, self.row("reservations", booking))["balance"]  # noqa: E731
        self.assertEqual(balance(), 200000)
        for amount in ("2000.01", "0", "-5", "1e3", "1.001"):
            with self.subTest(amount), self.assertRaises(Invalid):
                service.add_receipt(self.db, DESK, booking, amount, "r2")
        with self.assertRaises(Forbidden):
            service.reverse_receipt(self.db, DESK, receipt, "Wrong booking")
        service.reverse_receipt(self.db, MANAGER, receipt, "Wrong booking")
        self.assertEqual(balance(), 300000)
        with self.assertRaises(Conflict):
            service.reverse_receipt(self.db, MANAGER, receipt, "Again")
        for table in ("ledger", "audit"):
            for sql in (f"DELETE FROM {table}", f"UPDATE {table} SET actor = 'x'"):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                    self.db.execute(sql)

    def test_H06_money_blocks_cancel_no_show_and_checkout(self):
        booking = self.book()
        service.add_receipt(self.db, DESK, booking, "1000", "r1")
        with self.assertRaisesRegex(Conflict, "Money"):
            service.cancel(self.db, DESK, booking, "Changed plans")
        service.check_in(self.db, DESK, booking)
        with self.assertRaisesRegex(Conflict, "scheduled"):
            service.check_out(self.db, DESK, booking)
        self.on("2026-06-12")
        with self.assertRaisesRegex(Conflict, "zero"):
            service.check_out(self.db, DESK, booking)
        self.settle(booking)
        service.check_out(self.db, DESK, booking)
        service.check_out(self.db, DESK, booking)
        self.assertEqual(len(self.events("checked_out")), 1)
        self.assertEqual(self.row("rooms", self.room)["cleaning_state"], "dirty")

    def test_H07_blocks_deactivation_and_cleaning(self):
        self.book()
        with self.assertRaises(Conflict):
            service.block_room(self.db, MANAGER, self.room, "2026-06-11", "2026-06-13", "Repairs")
        with self.assertRaises(Conflict):
            service.save_room(self.db, MANAGER, "1", "Double", 2, "1500", active=False, room_id=self.room)
        self.db.execute("UPDATE rooms SET cleaning_state = 'dirty'")
        service.mark_clean(self.db, DESK, self.room)
        event = self.events("room_cleaned")[0]
        self.assertEqual(event["actor"], "reception")
        self.assertTrue(event["at"])

    def test_H08_occupancy_and_money(self):
        rooms = [self.room] + [service.save_room(self.db, MANAGER, n, "Double", 2, "1500") for n in "2345"]
        for room in rooms[:2]:
            booking = self.book("2026-06-10", "2026-06-11", room=room)
            service.check_in(self.db, DESK, booking)
        self.settle(booking)
        service.block_room(self.db, MANAGER, rooms[4], "2026-06-10", "2026-06-11", "Repairs")
        self.on("2026-06-11")
        got = service.report(self.db, AUDITOR, "2026-06-10", "2026-06-12")
        self.assertEqual((got["occupied"], got["sellable"], got["occupancy"]), (2, 4, "50.00%"))
        self.assertEqual((got["earned_paise"], got["received_paise"]), (300000, 150000))
        self.assertEqual(service.report(self.db, MANAGER, "2026-06-11", "2026-06-12")["occupancy"], "Unavailable")

    def test_H10_overdue_guest_blocks_the_next_one(self):
        first = self.book()
        service.check_in(self.db, DESK, first)
        self.on("2026-06-13")
        second = self.book("2026-06-13", "2026-06-14")
        with self.assertRaisesRegex(Conflict, "previous guest"):
            service.check_in(self.db, DESK, second)
        with self.assertRaisesRegex(Conflict, "manager"):
            service.check_out(self.db, DESK, first)
        with self.assertRaises(Conflict):
            service.late_check_out(self.db, MANAGER, first, "Flight delayed")
        self.settle(first)
        with self.assertRaises(Forbidden):
            service.late_check_out(self.db, DESK, first, "Flight delayed")
        service.late_check_out(self.db, MANAGER, first, "Flight delayed")
        self.assertEqual(self.row("reservations", first)["departure"], "2026-06-12")
        with self.assertRaisesRegex(Conflict, "cleaned"):
            service.check_in(self.db, DESK, second)
        service.mark_clean(self.db, DESK, self.room)
        service.check_in(self.db, DESK, second)

    def test_H09_auditor_changes_nothing(self):
        booking = self.book()
        before = self.count("audit")
        for change in (lambda: service.cancel(self.db, AUDITOR, booking, "No"),
                       lambda: service.check_in(self.db, AUDITOR, booking),
                       lambda: service.add_receipt(self.db, AUDITOR, booking, "1", "k"),
                       lambda: service.add_guest(self.db, AUDITOR, "New"),
                       lambda: service.mark_clean(self.db, AUDITOR, self.room),
                       lambda: service.save_room(self.db, AUDITOR, "9", "x", 1, "1"),
                       lambda: service.set_demo_date(self.db, AUDITOR, "2026-06-11")):
            with self.assertRaises(Forbidden):
                change()
        self.assertEqual(self.count("audit"), before)

    def test_C08_real_contacts_are_refused(self):
        for contact in ("someone@gmail.com", "9800000000"):
            with self.assertRaises(Invalid):
                service.add_guest(self.db, DESK, "Name", contact)

    def test_C01_migrations_and_demo_repeat_cleanly(self):
        self.assertEqual(migrate(self.path), [])
        path, counts = self.path.with_name("demo.db"), []
        for _ in range(2):
            reset(path)
            migrate(path)
            seed(path, "test-only")
            with connect(path) as db:
                counts.append([db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                               for t in ("rooms", "guests", "reservations", "slots", "ledger", "audit")])
        self.assertEqual(counts[0], counts[1])
        self.assertEqual(counts[0][:5], [5, 2, 2, 3, 1])


if __name__ == "__main__":
    unittest.main()
