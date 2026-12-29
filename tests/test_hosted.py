"""Public demo mode: separate data, no passwords, and limits."""
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from staydesk import hosted
from staydesk.cli import seed
from staydesk.db import migrate
from staydesk.hosted import Busy, Visits
from staydesk.web import app


class HostedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 1000.0
        template = Path(folder.name) / "template.db"
        migrate(template)
        seed(template, "test-only")
        self.visits = Visits(Path(folder.name) / "visits", template, lambda: self.now)
        for patcher in (patch.object(app.state, "visits", self.visits),
                        patch.dict(os.environ, {"STAYDESK_PUBLIC_HOST": "demo.example"})):
            patcher.start()
            self.addCleanup(patcher.stop)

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
        self.assertEqual(len(list(self.visits.folder.iterdir())), 1)
        self.now += hosted.IDLE_SECONDS + 1
        self.assertEqual(client.get("/").status_code, 401)
        self.assertEqual(list(self.visits.folder.iterdir()), [])

    def test_limits(self):
        client = self.visitor()
        with patch.object(hosted, "CHANGES_PER_MINUTE", 2):
            self.cancel(client)
            self.cancel(client)
            self.assertEqual(self.cancel(client).status_code, 429)
            self.now += 61
            self.assertNotEqual(self.cancel(client).status_code, 429)
        with patch.object(hosted, "MAX_DATABASE_BYTES", 1):
            self.assertEqual(self.cancel(client).status_code, 429)
        self.assertEqual(client.post("/try", content=b"x" * 70_000).status_code, 413)
        with patch.object(hosted, "MAX_VISITS", 1), self.assertRaises(Busy):
            self.visits.start()
        with patch.object(hosted, "NEW_VISITS_PER_MINUTE", 1):
            self.now += 61
            self.visits.start()
            other = TestClient(app, base_url="https://demo.example")
            self.assertEqual(other.post("/try", data={"role": "manager"}).status_code, 429)

    def test_local_mode_has_no_demo_door(self):
        with patch.object(app.state, "visits", None):
            client = TestClient(app, base_url="http://localhost")
            self.assertEqual(client.post("/try", data={"role": "manager"}).status_code, 404)
            self.assertIn("Password", client.get("/login").text)

    def test_unexpected_errors_stay_readable(self):
        client = self.visitor()
        page = client.get("/bookings/" + "9" * 30)
        self.assertEqual(page.status_code, 500)
        self.assertIn("Something went wrong", page.text)
        self.assertNotIn("Traceback", page.text)


if __name__ == "__main__":
    unittest.main()
