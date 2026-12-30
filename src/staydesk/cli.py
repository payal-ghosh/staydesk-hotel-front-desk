"""Setup and local server commands."""
import argparse
import logging
import os
import secrets

import uvicorn

from . import web
from .db import ROOT, connect, drop, migrate, prepare
from .demo import DEMO_DATE, seed


def main(argv=None):
    parser = argparse.ArgumentParser(prog="run.py", description="StayDesk hotel front desk demo")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply pending database migrations")
    commands.add_parser("demo", help="replace the demo data with fresh synthetic data")
    serve = commands.add_parser("serve", help="start the site on this computer only")
    serve.add_argument("--port", type=int, default=8602)
    serve.add_argument("--public", action="store_true", help="preview the public demo: roles instead of passwords")
    args = parser.parse_args(argv)
    with connect() as db:
        prepare(db)
        if args.command == "demo":
            drop(db)
        applied = migrate(db)
        if args.command == "migrate":
            print("Applied:", ", ".join(applied) or "nothing, already up to date")
        elif args.command == "demo":
            password = os.environ.get("STAYDESK_DEMO_PASSWORD") or secrets.token_urlsafe(9)
            seed(db, password)
            print(f"Demo ready, dated {DEMO_DATE}. Users: reception, manager, auditor.")
            if not os.environ.get("STAYDESK_DEMO_PASSWORD"):
                print(f"Password for all three, on this computer only: {password}")
    if args.command == "serve":
        web.app.state.public = args.public
        (ROOT / "var").mkdir(exist_ok=True)
        logging.basicConfig(level=logging.INFO, format="%(message)s", filename=ROOT / "var" / "events.log")
        print(f"StayDesk is at http://127.0.0.1:{args.port}")
        uvicorn.run(web.app, host="127.0.0.1", port=args.port, access_log=False, log_level="warning")
    return 0
