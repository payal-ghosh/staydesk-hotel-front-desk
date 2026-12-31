"""Public demo mode: separate data, no passwords, and limits."""
import os
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

from tests.support import DatabaseTest
from staydesk import hosted
from staydesk.db import SHARED, connect
from staydesk.hosted import Busy
from staydesk.web import app


class HostedTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        hosted.remove_expired(self.db)
        self.later("1 day")
        hosted.remove_expired(self.db)
        for patcher in (patch.object(app.state, "public", True),
                        patch.dict(os.environ, {"STAYDESK_PUBLIC_HOST": "demo.example", "CRON_SECRET": "test-secret"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def later(self, interval):
        """Let time pass, by moving every recorded time back."""
        self.db.execute(f"UPDATE {SHARED}.visits SET started = started - %(i)s::interval,"
                        " seen = seen - %(i)s::interval, minute = minute - %(i)s::interval", {"i": interval})

    def schemas(self):
        return self.value("SELECT COUNT(*) FROM pg_namespace WHERE nspname LIKE 'visit%'")

    def visitor(self, role="manager"):
        client = TestClient(app, base_url="https://demo.example", raise_server_exceptions=False)
        self.enter(client, role)
        return client

    def enter(self, client, role, **extra):
        page = client.post("/try", data={"role": role, **extra})
        self.assertEqual(page.status_code, 200)
        client.csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]

    def cancel(self, client):
        return client.post("/bookings/2/cancel", data={"csrf": client.csrf, "reason": "Test"})

    def test_visitors_never_share_data(self):
        first, second = self.visitor(), self.visitor()
        self.assertIn("Cancelled", self.cancel(first).text)
        self.assertIn("Confirmed", second.get("/bookings/2").text)

    def test_changes_survive_a_role_switch_until_a_fresh_start(self):
        client = self.visitor()
        self.cancel(client)
        self.enter(client, "auditor")
        page = client.get("/bookings/2").text
        self.assertIn("Cancelled", page)
        self.assertNotIn("Sample Guest", page)
        self.assertEqual(self.cancel(client).status_code, 403)
        self.enter(client, "manager", fresh="yes")
        self.assertIn("Confirmed", client.get("/bookings/2").text)

    def test_the_hangers_follow_the_room_and_hide_names_from_the_auditor(self):
        client = self.visitor()
        page = client.get("/").text
        self.assertIn('class="door leaving"', page)
        self.assertIn('class="door closed"', page)
        self.assertIn("Wednesday 10 June 2026", page)
        client.post("/bookings/1/receipt", data={"csrf": client.csrf, "amount": "2000", "request_key": "k"})
        client.post("/bookings/1/check-out", data={"csrf": client.csrf})
        page = client.get("/").text
        self.assertIn('class="door dirty"', page)
        self.assertNotIn('class="door leaving"', page)
        self.enter(client, "auditor")
        self.assertNotIn("Sample Guest", client.get("/").text)

    def test_a_new_visitor_does_not_hold_up_the_next(self):
        def seed(*args):
            with connect() as other:
                lock = "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0)) AS free"
                free.append(other.execute(lock, (SHARED,)).fetchone()["free"])
            return real_seed(*args)
        free, real_seed = [], hosted.seed
        with patch.object(hosted, "seed", seed):
            self.visitor()
        self.assertEqual(free, [True])

    def test_nothing_opens_without_choosing_a_role(self):
        client = TestClient(app, base_url="https://demo.example")
        page = client.get("/")
        self.assertEqual(page.status_code, 401)
        self.assertIn("Try as manager", page.text)
        self.assertNotIn("Password", page.text)
        self.assertEqual(client.post("/try", data={"role": "owner"}).status_code, 404)
        self.assertEqual(client.post("/login", data={"username": "manager", "password": "test-only"}).status_code, 401)
        self.assertEqual(self.visitor().post("/login", data={"username": "manager", "password": "test-only"}).status_code, 404)
        self.assertEqual(client.get("/", headers={"host": "other.example"}).status_code, 400)

    def test_cookies_are_protected(self):
        client = TestClient(app, base_url="https://demo.example")
        cookies = client.post("/try", data={"role": "manager"}, follow_redirects=False).headers.get_list("set-cookie")
        self.assertEqual(len(cookies), 2)
        for cookie in cookies:
            for flag in ("HttpOnly", "Secure", "SameSite=strict"):
                self.assertIn(flag, cookie)

    def test_a_visit_expires_and_its_copy_is_deleted(self):
        client = self.visitor()
        self.assertEqual(self.schemas(), 1)
        self.later("61 minutes")
        self.assertEqual(client.get("/").status_code, 401)
        self.assertEqual(client.get("/cleanup").status_code, 404)
        self.assertEqual(client.get("/cleanup", headers={"authorization": "Bearer wrong"}).status_code, 404)
        self.assertEqual(self.schemas(), 1)
        self.assertEqual(client.get("/cleanup", headers={"authorization": "Bearer test-secret"}).json(), {"removed": 1})
        self.assertEqual(self.schemas(), 0)

    def test_limits(self):
        client = self.visitor()
        with patch.object(hosted, "CHANGES_PER_MINUTE", 2):
            self.cancel(client)
            self.cancel(client)
            self.assertEqual(self.cancel(client).status_code, 429)
            self.later("61 seconds")
            self.assertNotEqual(self.cancel(client).status_code, 429)
        with patch.object(hosted, "MAX_SCHEMA_BYTES", 1):
            self.assertEqual(self.cancel(client).status_code, 429)
        self.assertEqual(client.post("/try", content=b"x" * 70_000).status_code, 413)
        with patch.object(hosted, "MAX_VISITS", 1), self.assertRaises(Busy):
            hosted.start_visit(self.db)
        with patch.object(hosted, "NEW_VISITS_PER_MINUTE", 1):
            self.later("61 seconds")
            hosted.start_visit(self.db)
            other = TestClient(app, base_url="https://demo.example")
            self.assertEqual(other.post("/try", data={"role": "manager"}).status_code, 429)

    def test_simultaneous_visitors_cannot_both_take_the_last_place(self):
        def arrive(_):
            return TestClient(app, base_url="https://demo.example").post("/try", data={"role": "manager"}).status_code

        with patch.object(hosted, "MAX_VISITS", 1), ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(arrive, range(2))), [200, 429])
        self.assertEqual(self.schemas(), 1)

    def test_local_mode_has_no_demo_door(self):
        with patch.object(app.state, "public", False):
            client = TestClient(app, base_url="http://localhost")
            self.assertEqual(client.post("/try", data={"role": "manager"}).status_code, 404)
            self.assertIn("Password", client.get("/login").text)

    def test_unexpected_errors_stay_readable(self):
        client = self.visitor()
        with patch("staydesk.service.today", side_effect=RuntimeError("private detail")):
            page = client.get("/")
        self.assertEqual(page.status_code, 500)
        self.assertIn("Something went wrong", page.text)
        self.assertNotIn("private detail", page.text)


if __name__ == "__main__":
    unittest.main()
