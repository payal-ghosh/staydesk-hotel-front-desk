"""Public demo mode: each visitor works on a private, temporary copy of the demo data."""
import hashlib
import os
import secrets
import shutil
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

IDLE_SECONDS = 60 * 60
MAX_VISITS = 100
NEW_VISITS_PER_MINUTE = 20
CHANGES_PER_MINUTE = 60
MAX_DATABASE_BYTES = 5 * 1024 * 1024


class Busy(Exception):
    """A limit was reached. The visitor can try again shortly."""


@dataclass
class Visit:
    path: Path
    seen: float
    changes: deque = field(default_factory=deque)


def _within_limit(times, limit, now):
    while times and times[0] <= now - 60:
        times.popleft()
    if len(times) >= limit:
        return False
    times.append(now)
    return True


class Visits:
    """Copies of a template database, one folder for each visitor.

    ponytail: kept in memory, so it needs a single server process. Move it to a shared store to run more.
    """

    def __init__(self, folder, template, clock=time.monotonic):
        self.folder, self.template, self.clock = Path(folder), Path(template), clock
        self.visits, self.started, self.lock = {}, deque(), Lock()
        shutil.rmtree(self.folder, ignore_errors=True)  # copies left by an earlier process have no owner
        self.folder.mkdir(parents=True)

    def _remove_expired(self, now):
        for key in [k for k, v in self.visits.items() if v.seen <= now - IDLE_SECONDS]:
            shutil.rmtree(self.visits.pop(key).path.parent, ignore_errors=True)

    @staticmethod
    def _key(token):
        return hashlib.sha256((token or "").encode()).hexdigest()

    def path(self, token):
        """The visitor's database, or None if the visit is unknown or has expired."""
        with self.lock:
            now = self.clock()
            self._remove_expired(now)
            visit = self.visits.get(self._key(token))
            if visit is None:
                return None
            visit.seen = now
            return visit.path

    def start(self):
        """Make a fresh copy and return the token that opens it."""
        with self.lock:
            now = self.clock()
            self._remove_expired(now)
            if len(self.visits) >= MAX_VISITS or not _within_limit(self.started, NEW_VISITS_PER_MINUTE, now):
                raise Busy
            token = secrets.token_urlsafe(32)
            key = self._key(token)
            path = self.folder / key / "demo.db"
            path.parent.mkdir()
            shutil.copyfile(self.template, path)
            self.visits[key] = Visit(path, now)
            return token

    def check_change(self, token):
        """Refuse a visitor who sends too many changes or has filled their copy."""
        with self.lock:
            visit = self.visits.get(self._key(token))
            if visit is None:
                return
            size = sum(os.path.getsize(f) for f in visit.path.parent.glob("demo.db*"))
            if size > MAX_DATABASE_BYTES or not _within_limit(visit.changes, CHANGES_PER_MINUTE, self.clock()):
                raise Busy
