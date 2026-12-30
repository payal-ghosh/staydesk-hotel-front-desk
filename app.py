"""Entry point for Vercel: the public demo, where visitors choose a role and get their own copy of the data."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
from staydesk.web import app  # noqa: E402

app.state.public = True
logging.basicConfig(level=logging.INFO, format="%(message)s")
