"""Tests run in a database of their own, created on the configured server and dropped afterwards."""
import atexit
import os
import secrets
import unittest

import psycopg
from psycopg import conninfo

from tests import sys  # noqa: F401  (adds src to the path)
from staydesk.db import connect, database_url, migrate, prepare

SERVER = database_url()
NAME = f"staydesk_test_{secrets.token_hex(4)}"


def _on_server(sql):
    with psycopg.connect(SERVER, autocommit=True, connect_timeout=5) as connection:
        connection.execute(sql)


_on_server(f"CREATE DATABASE {NAME}")
atexit.register(_on_server, f"DROP DATABASE {NAME} WITH (FORCE)")
os.environ["STAYDESK_DATABASE_URL"] = conninfo.make_conninfo(SERVER, dbname=NAME)
with connect() as shared:
    prepare(shared)


class DatabaseTest(unittest.TestCase):
    """Gives each test an empty, migrated schema on an open connection."""

    def setUp(self):
        self.schema = f"test_{secrets.token_hex(6)}"
        connection = connect(self.schema)
        self.db = connection.__enter__()
        self.addCleanup(connection.__exit__, None, None, None)
        migrate(self.db)

    def value(self, sql):
        return next(iter(self.db.execute(sql).fetchone().values()))
