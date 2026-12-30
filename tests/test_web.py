"""H09 and the shared rules, through HTTP."""
import re
import unittest
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient

from tests.support import DatabaseTest
from staydesk.db import connect
from staydesk.demo import seed
from staydesk.web import app


class WebTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        seed(self.db, "test-only")
        patcher = patch("staydesk.web.connect", lambda: connect(self.schema))
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self, role=None):
        client = TestClient(app, base_url="http://localhost", raise_server_exceptions=False)
        if role:
            page = client.post("/login", data={"username": role, "password": "test-only"})
            self.assertEqual(page.status_code, 200)
            client.csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
        return client

    def post(self, client, path, **data):
        return client.post(path, data={"csrf": client.csrf, **data})

    def test_C02_no_session_is_401(self):
        client = self.client()
        for path in ("/", "/search", "/bookings/1", "/report", "/audit.csv", "/rooms"):
            self.assertEqual(client.get(path).status_code, 401, path)
        self.assertEqual(client.post("/bookings/2/cancel", data={"reason": "x"}).status_code, 401)
        self.assertEqual(client.post("/login", data={"username": "manager", "password": "wrong"}).status_code, 401)

    def test_C02_missing_csrf_and_foreign_host_are_refused(self):
        client = self.client("manager")
        self.assertEqual(client.post("/bookings/2/cancel", data={"reason": "x"}).status_code, 403)
        self.assertEqual(client.get("/", headers={"host": "evil.example"}).status_code, 400)
        self.assertEqual(self.value("SELECT state FROM reservations WHERE id = 2"), "confirmed")

    def test_H09_auditor_cannot_cancel_and_sees_masked_data(self):
        client = self.client("auditor")
        self.assertEqual(self.post(client, "/bookings/2/cancel", reason="x").status_code, 403)
        self.assertEqual(self.value("SELECT state FROM reservations WHERE id = 2"), "confirmed")
        pages = "".join(client.get(p).text for p in ("/", "/guests", "/bookings/1", "/audit", "/audit.csv", "/housekeeping"))
        self.assertNotIn("Sample Guest", pages)
        self.assertNotIn("one@example.com", pages)
        self.assertNotIn("Repainting", pages)
        self.assertIn("o***@example.com", pages)

    def test_H09_reception_has_no_manager_pages(self):
        client = self.client("reception")
        for path in ("/rooms", "/report", "/audit", "/audit.csv"):
            self.assertEqual(client.get(path).status_code, 403, path)
        self.assertEqual(self.post(client, "/receipts/1/reverse", reason="x").status_code, 403)

    def test_walkthrough(self):
        desk, manager = self.client("reception"), self.client("manager")
        self.assertIn("previous guest", self.post(desk, "/bookings/2/check-in").text)
        self.assertEqual(self.post(desk, "/bookings/1/check-out").status_code, 409)
        self.post(manager, "/receipts/1/reverse", reason="Wrong amount")
        self.assertIn("₹3,000.00", desk.get("/bookings/1").text)
        self.post(desk, "/bookings/1/receipt", amount="3000", request_key="web-1")
        self.assertIn("Checked out", self.post(desk, "/bookings/1/check-out").text)
        self.assertEqual(self.post(desk, "/bookings/2/check-in").status_code, 409)
        self.post(desk, "/rooms/2/clean")
        self.assertIn("Checked in", self.post(desk, "/bookings/2/check-in").text)

    def test_double_booking_shows_a_fresh_search(self):
        client = self.client("reception")
        form = dict(room_id="1", guest_id="1", arrival="2026-06-10", departure="2026-06-11", party="1",
                    confirmed_total="150000")
        self.assertEqual(self.post(client, "/bookings", request_key="a", **form).status_code, 200)
        taken = self.post(client, "/bookings", request_key="b", **form)
        self.assertEqual(taken.status_code, 409)
        self.assertIn("just taken", taken.text)
        self.assertIn("Choose 103", taken.text)
        self.assertNotIn("Choose 101", taken.text)

    def test_amend_asks_for_the_new_price(self):
        client = self.client("reception")
        change = dict(version="1", room_id="3", arrival="2026-06-11", departure="2026-06-12")
        self.assertIn("₹2,200.00", self.post(client, "/bookings/2/amend", **change).text)
        self.assertEqual(self.value("SELECT version FROM reservations WHERE id = 2"), 1)
        self.post(client, "/bookings/2/amend", confirmed_total="220000", **change)
        self.assertEqual(self.value("SELECT room_id FROM reservations WHERE id = 2"), 3)

    def test_C06_storage_failure_is_readable_and_logged(self):
        client = self.client("reception")
        with self.assertLogs("staydesk", "INFO") as logs, \
                patch("staydesk.service._move", side_effect=psycopg.OperationalError("disk I/O error")):
            page = self.post(client, "/bookings/2/cancel", reason="Private words")
        self.assertEqual(page.status_code, 503)
        self.assertNotIn("disk I/O", page.text)
        reference = re.search(r"<code>(\w+)</code>", page.text)[1]
        self.assertIn(reference, "".join(logs.output))
        self.assertNotIn("Private words", "".join(logs.output))
        self.assertEqual(self.value("SELECT active FROM slots WHERE reservation_id = 2"), True)
        self.assertEqual(self.post(client, "/bookings/2/cancel", reason="Retry").status_code, 200)

    def test_C06_impossible_values_are_refused(self):
        client = self.client("reception")
        self.assertEqual(client.get("/guests?q=%00").status_code, 422)
        self.assertEqual(client.get("/bookings/" + "9" * 30).status_code, 404)

    def test_guest_text_is_escaped(self):
        client = self.client("reception")
        self.post(client, "/guests", name="<script>alert(1)</script>")
        self.assertNotIn("<script>", client.get("/guests").text)


if __name__ == "__main__":
    unittest.main()
