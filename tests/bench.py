"""C07: 30 warm page loads through the app. Run after `python run.py demo` with STAYDESK_DEMO_PASSWORD set."""
import os
import time

from tests import sys  # noqa: F401  (adds src to the path)
from fastapi.testclient import TestClient
from staydesk.web import app

client = TestClient(app, base_url="http://localhost")
client.post("/login", data={"username": "manager", "password": os.environ["STAYDESK_DEMO_PASSWORD"]})
for path in ("/", "/search?arrival=2026-06-10&departure=2026-06-12&party=2", "/bookings/1", "/report"):
    times = []
    for _ in range(31):
        start = time.perf_counter()
        client.get(path).raise_for_status()
        times.append(time.perf_counter() - start)
    warm = sorted(times[1:])
    print(f"{path.split('?')[0]:<12} 30 warm reads, p95 {warm[28] * 1000:.0f} ms, max {warm[-1] * 1000:.0f} ms")
