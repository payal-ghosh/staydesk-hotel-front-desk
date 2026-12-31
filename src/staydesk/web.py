"""HTTP layer: sessions, forms and pages. The rules live in service.py."""
import csv
import hmac
import io
import json
import logging
import os
import uuid
from datetime import date, timedelta
from pathlib import Path

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import auth, hosted, service
from .db import connect, utc_now
from .hosted import Busy
from .service import Actor, Conflict, Forbidden, Invalid, NotFound, PriceUnconfirmed

HERE = Path(__file__).parent
COOKIE, VISIT_COOKIE = "staydesk_session", "staydesk_visit"
MAX_REQUEST_BYTES = 64 * 1024
ROLES = {"reception": "Book rooms, check guests in and out", "manager": "All of that, plus rooms, reversals and the report",
         "auditor": "Read everything with guest details masked"}
log = logging.getLogger("staydesk")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.state.public = False  # True for the public demo: see app.py in the project folder
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(HERE / "templates")
templates.env.filters["rupees"] = service.rupees
templates.env.filters["words"] = lambda text: text.replace("_", " ").capitalize()
templates.env.filters["day"] = lambda day: "{0:%A} {0.day} {0:%B %Y}".format(date.fromisoformat(day))
templates.env.filters["utc"] = lambda stamp: stamp[:16].replace("T", " ") + " UTC"


class SignInRequired(Exception):
    pass


def database(request: Request):
    with connect() as db:
        if app.state.public and not hosted.open_visit(db, request.cookies.get(VISIT_COOKIE), request.method == "POST"):
            raise SignInRequired
        if request.method == "POST":
            yield db  # service.py opens the transactions, so they are saved before the answer is sent
        else:
            with db.reading():
                yield db


def signed_in(request: Request, db=Depends(database)):
    row = auth.session(db, request.cookies.get(COOKIE))
    if not row:
        raise SignInRequired
    request.state.actor = Actor(row["username"], row["role"], request.state.request_id)
    request.state.csrf = row["csrf"]
    return request.state.actor


async def raw_form(request: Request):
    return {key: value for key, value in (await request.form()).items() if isinstance(value, str)}


def checked_form(request: Request, actor=Depends(signed_in), form=Depends(raw_form)):
    if not hmac.compare_digest(form.get("csrf", "").encode(), request.state.csrf.encode()):
        raise Forbidden("This form has expired. Go back, reload the page and try again.")
    return form


def record(request, result, error=None):
    actor = getattr(request.state, "actor", None)
    log.info(json.dumps({"time": utc_now(), "operation": f"{request.method} {request.url.path}", "result": result,
                         "actor": actor.username if actor else None,
                         "correlation_id": request.state.request_id, "error": error}))


def allowed_hosts():
    """This computer and, on Vercel, the names it gives the deployment."""
    names = ("STAYDESK_PUBLIC_HOST", "VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL")
    return {"127.0.0.1", "localhost", *filter(None, map(os.environ.get, names))}


@app.middleware("http")
async def around_request(request: Request, call_next):
    request.state.request_id = uuid.uuid4().hex[:12]
    if request.url.hostname not in allowed_hosts():
        return Response("Unknown host", 400)
    if request.method == "POST":
        length = request.headers.get("content-length", "")
        if not length.isdigit() or int(length) > MAX_REQUEST_BYTES:
            return Response("The request is too large", 413)
    response = await call_next(request)
    if request.method == "POST":
        record(request, response.status_code)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com;"
        " frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers.setdefault("Cache-Control", "no-store")
    return response


def render(request, name, status=200, **context):
    context.update(actor=getattr(request.state, "actor", None), csrf=getattr(request.state, "csrf", ""),
                   roles=ROLES if app.state.public else None)
    return templates.TemplateResponse(request, name, context, status_code=status)


def redirect(path):
    return RedirectResponse(path, status_code=303)


@app.exception_handler(SignInRequired)
def sign_in_required(request, exc):
    return render(request, "login.html", 401)


@app.exception_handler(Invalid)
@app.exception_handler(Forbidden)
@app.exception_handler(NotFound)
@app.exception_handler(Conflict)
def refused(request, exc):
    return render(request, "error.html", exc.status, message=str(exc))


@app.exception_handler(psycopg.DataError)
def impossible_value(request, exc):
    return render(request, "error.html", 422, message="One of those values cannot be used. Check it and try again.")


@app.exception_handler(psycopg.Error)
def storage_failed(request, exc):
    record(request, "failed", type(exc).__name__)
    return render(request, "error.html", 503, reference=request.state.request_id,
                  message="The booking database is not responding. Nothing was changed. Try again in a moment.")


@app.exception_handler(Busy)
def busy(request, exc):
    return render(request, "error.html", 429, message="The demo is busy. Wait a minute, then try again.")


@app.exception_handler(Exception)
def unexpected(request, exc):
    record(request, "failed", type(exc).__name__)
    return render(request, "error.html", 500, reference=request.state.request_id,
                  message="Something went wrong and nothing was changed.")


@app.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@app.post("/login")
def login(request: Request, form=Depends(raw_form), db=Depends(database)):
    if app.state.public:
        raise NotFound("The public demo has no passwords. Choose a role instead.")
    token = auth.sign_in(db, form.get("username", ""), form.get("password", ""))
    if not token:
        return render(request, "login.html", 401, error="The username or password is wrong.")
    return start_session(token)


def start_session(token, visit=None):
    response = redirect("/")
    options = {"httponly": True, "samesite": "strict", "secure": app.state.public,
               "max_age": auth.SESSION_HOURS * 3600}
    response.set_cookie(COOKIE, token, **options)
    if visit:
        response.set_cookie(VISIT_COOKIE, visit, **options)
    return response


@app.post("/try")
def try_role(request: Request, form=Depends(raw_form)):
    """Public demo only: open the chosen role on the visitor's own copy of the data."""
    if not app.state.public or form.get("role") not in ROLES:
        raise NotFound("That demo role does not exist.")
    visit = request.cookies.get(VISIT_COOKIE)
    with connect() as db:
        if form.get("fresh") or not hosted.open_visit(db, visit, change=True):
            visit = hosted.start_visit(db)
        user = db.execute("SELECT id FROM users WHERE role = %s", (form["role"],)).fetchone()
        return start_session(auth.open_session(db, user["id"]), visit)


@app.get("/cleanup")
def cleanup(request: Request):
    """Called once a day by the host's scheduler, which sends the secret."""
    secret = os.environ.get("CRON_SECRET")
    if not secret or not hmac.compare_digest(request.headers.get("authorization", "").encode(),
                                             f"Bearer {secret}".encode()):
        raise NotFound("That page does not exist.")
    with connect() as db:
        return {"removed": hosted.remove_expired(db)}


@app.post("/logout")
def logout(request: Request, form=Depends(checked_form), db=Depends(database)):
    auth.sign_out(db, request.cookies[COOKIE])
    response = redirect("/login")
    response.delete_cookie(COOKIE)
    return response


BOOKINGS = """SELECT b.*, r.number, r.cleaning_state, g.display_name, g.contact FROM reservations b
    JOIN rooms r ON r.id = b.room_id JOIN guests g ON g.id = b.guest_id """


def bookings(db, actor, where, *args):
    return [service.guest_view(actor, r)
            for r in db.execute(f"{BOOKINGS} WHERE {where} ORDER BY b.arrival, r.number", args)]


def doors(db, lists):
    """What the hanger on each door says, most urgent first."""
    guests = {b["room_id"]: (state, b) for state, rows in lists.items() for b in reversed(rows)}
    closed = {b["room_id"]: b["end_date"] for b in db.execute(
        "SELECT * FROM slots WHERE kind = 'maintenance' AND active AND start_date <= %s AND end_date > %s",
        (str(service.today(db)),) * 2)}
    for room in db.execute("SELECT * FROM rooms WHERE active ORDER BY number").fetchall():
        state, booking = guests.get(room["id"], ("free", None))
        if state in ("free", "arriving"):
            state = "dirty" if room["cleaning_state"] == "dirty" else "closed" if room["id"] in closed else state
        yield {**room, "state": state, "booking": booking, "until": closed.get(room["id"])}


def nights(db, actor, days):
    """Stays and closures that touch these days, with the days they start and end counted from the first."""
    first = days[0]
    for slot in db.execute("SELECT s.*, b.state, g.display_name, g.contact FROM slots s"
                           " LEFT JOIN reservations b ON b.id = s.reservation_id LEFT JOIN guests g ON g.id = b.guest_id"
                           " WHERE s.active AND s.start_date < %s AND s.end_date > %s ORDER BY s.start_date",
                           (str(days[-1] + timedelta(days=1)), str(first))).fetchall():
        start, end = ((date.fromisoformat(slot[edge]) - first).days for edge in ("start_date", "end_date"))
        name = service.guest_view(actor, slot)["display_name"] if slot["reservation_id"] else "Closed"
        yield {"room_id": slot["room_id"], "start": max(start, 0), "end": min(end, len(days)), "name": name,
               "tone": {None: "shut", "confirmed": "coming"}.get(slot["state"], "stay")}


@app.get("/")
def today_page(request: Request, actor=Depends(signed_in), db=Depends(database)):
    day = str(service.today(db))
    # A guest who is in the room outranks one who is arriving, so the in-house lists come last.
    lists = {"arriving": bookings(db, actor, "b.state = 'confirmed' AND b.arrival = %s", day),
             "staying": bookings(db, actor, "b.state = 'checked_in' AND b.departure > %s", day),
             "leaving": bookings(db, actor, "b.state = 'checked_in' AND b.departure = %s", day),
             "overdue": bookings(db, actor, "b.state = 'checked_in' AND b.departure < %s", day)}
    days = [service.today(db) + timedelta(days=n) for n in range(-2, 5)]
    return render(request, "today.html", day=day, **lists, days=days,
                  doors=list(doors(db, lists)), nights=list(nights(db, actor, days)),
                  missed=bookings(db, actor, "b.state = 'confirmed' AND b.arrival < %s", day),
                  upcoming=bookings(db, actor, "b.state = 'confirmed' AND b.arrival > %s", day))


@app.post("/demo-date")
def demo_date(form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    service.set_demo_date(db, actor, form.get("day"))
    return redirect("/")


def search_page(request, db, query, status=200, error=None):
    rooms = None
    if query.get("arrival"):
        try:
            rooms = service.search(db, query["arrival"], query.get("departure"), query.get("party"))
        except Invalid as exc:
            status, error = exc.status, str(exc)
    day = service.today(db)
    overdue = {r["room_id"] for r in db.execute(
        "SELECT room_id FROM reservations WHERE state = 'checked_in' AND departure < %s", (str(day),))}
    query = {"arrival": str(day), "departure": str(day + timedelta(days=1)), "party": "1", **query}
    return render(request, "search.html", status, rooms=rooms, query=query, error=error, overdue=overdue)


@app.get("/search")
def search(request: Request, actor=Depends(signed_in), db=Depends(database)):
    service.require(actor, *service.STAFF)
    return search_page(request, db, dict(request.query_params))


@app.get("/book")
def book_page(request: Request, room: str, arrival: str, departure: str, party: str,
              actor=Depends(signed_in), db=Depends(database)):
    service.require(actor, *service.STAFF)
    query = {"arrival": arrival, "departure": departure, "party": party}
    choice = next((r for r in service.search(db, **query) if str(r["id"]) == room), None)
    if not choice:
        return search_page(request, db, query, 409, "That room is no longer free for these dates.")
    guests = db.execute("SELECT * FROM guests ORDER BY display_name").fetchall()
    return render(request, "book.html", room=choice, query=query, guests=guests, request_key=uuid.uuid4().hex)


@app.post("/bookings")
def book(request: Request, form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    query = {name: form.get(name, "") for name in ("arrival", "departure", "party")}
    try:
        booking, _ = service.create_booking(
            db, actor, form.get("room_id"), form.get("guest_id"), **query,
            request_key=form.get("request_key"), confirmed_total=form.get("confirmed_total"))
    except Conflict as exc:
        return search_page(request, db, query, exc.status, str(exc))
    return redirect(f"/bookings/{booking}")


def booking_page(request, db, actor, booking_id, status=200, error=None):
    found = bookings(db, actor, "b.id = %s", booking_id)
    if not found:
        raise NotFound("That booking does not exist.")
    entries = db.execute("SELECT l.*, EXISTS (SELECT 1 FROM ledger x WHERE x.reversal_of = l.id) AS reversed"
                         " FROM ledger l WHERE reservation_id = %s ORDER BY id", (booking_id,)).fetchall()
    rooms = db.execute("SELECT * FROM rooms WHERE active AND capacity >= %s ORDER BY number",
                       (found[0]["party_size"],)).fetchall()
    return render(request, "booking.html", status, booking=found[0], folio=service.folio(db, found[0]),
                  entries=entries, rooms=rooms, day=str(service.today(db)), error=error,
                  events=service.audit_events(db, actor, booking_id), request_key=uuid.uuid4().hex)


@app.get("/bookings/{booking_id}")
def show_booking(request: Request, booking_id: int, actor=Depends(signed_in), db=Depends(database)):
    return booking_page(request, db, actor, booking_id)


@app.post("/bookings/{booking_id}/{action}")
def change_booking(request: Request, booking_id: int, action: str, form=Depends(checked_form),
                   actor=Depends(signed_in), db=Depends(database)):
    actions = {
        "check-in": lambda: service.check_in(db, actor, booking_id),
        "check-out": lambda: service.check_out(db, actor, booking_id),
        "late-check-out": lambda: service.late_check_out(db, actor, booking_id, form.get("reason")),
        "cancel": lambda: service.cancel(db, actor, booking_id, form.get("reason")),
        "no-show": lambda: service.no_show(db, actor, booking_id),
        "receipt": lambda: service.add_receipt(db, actor, booking_id, form.get("amount"), form.get("request_key")),
        "amend": lambda: service.amend_booking(
            db, actor, booking_id, form.get("version"), form.get("room_id"), form.get("arrival"),
            form.get("departure"), form.get("confirmed_total")),
    }
    if action not in actions:
        raise NotFound("That action does not exist.")
    try:
        actions[action]()
    except PriceUnconfirmed as exc:
        booking = service._booking(db, booking_id)
        return render(request, "confirm_price.html", booking=booking, form=form, total=exc.total,
                      old_total=service.folio(db, booking)["charge"])
    except (Invalid, Conflict) as exc:
        return booking_page(request, db, actor, booking_id, exc.status, str(exc))
    return redirect(f"/bookings/{booking_id}")


@app.post("/receipts/{entry_id}/reverse")
def reverse(entry_id: int, form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    service.reverse_receipt(db, actor, entry_id, form.get("reason"))
    row = db.execute("SELECT reservation_id FROM ledger WHERE id = %s", (entry_id,)).fetchone()
    return redirect(f"/bookings/{row['reservation_id']}")


@app.get("/guests")
def guests_page(request: Request, q: str = "", actor=Depends(signed_in), db=Depends(database)):
    if actor.role == "auditor":
        q = ""  # searching on hidden values would reveal them
    rows = db.execute("SELECT * FROM guests WHERE strpos(lower(display_name), lower(%s)) > 0 ORDER BY display_name",
                      (q,)) if q else db.execute("SELECT * FROM guests ORDER BY display_name")
    return render(request, "guests.html", guests=[service.guest_view(actor, r) for r in rows], q=q)


@app.post("/guests")
def add_guest(form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    service.add_guest(db, actor, form.get("name"), form.get("contact"))
    return redirect("/guests")


@app.get("/housekeeping")
def housekeeping(request: Request, actor=Depends(signed_in), db=Depends(database)):
    rooms = db.execute("SELECT r.*, b.departure FROM rooms r LEFT JOIN reservations b ON b.room_id = r.id"
                       " AND b.state = 'checked_in' ORDER BY r.cleaning_state DESC, r.number").fetchall()
    return render(request, "housekeeping.html", rooms=rooms)


@app.post("/rooms/{room_id}/clean")
def clean(room_id: int, form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    service.mark_clean(db, actor, room_id)
    return redirect("/housekeeping")


@app.get("/rooms")
def rooms_page(request: Request, actor=Depends(signed_in), db=Depends(database)):
    service.require(actor, "manager")
    blocks = db.execute("SELECT s.*, r.number FROM slots s JOIN rooms r ON r.id = s.room_id"
                        " WHERE s.kind = 'maintenance' AND s.active AND s.end_date > %s ORDER BY s.start_date",
                        (str(service.today(db)),)).fetchall()
    return render(request, "rooms.html", blocks=blocks,
                  rooms=db.execute("SELECT * FROM rooms ORDER BY number").fetchall())


@app.post("/rooms")
def save_room(form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    service.save_room(db, actor, form.get("number"), form.get("type"), form.get("capacity"), form.get("rate"),
                      form.get("active") == "yes", form.get("room_id") or None)
    return redirect("/rooms")


@app.post("/blocks")
def block(form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    service.block_room(db, actor, form.get("room_id"), form.get("start"), form.get("end"), form.get("reason"))
    return redirect("/rooms")


@app.post("/blocks/{slot_id}/release")
def release(slot_id: int, form=Depends(checked_form), actor=Depends(signed_in), db=Depends(database)):
    service.release_block(db, actor, slot_id)
    return redirect("/rooms")


@app.get("/report")
def report_page(request: Request, start: str = "", end: str = "", actor=Depends(signed_in), db=Depends(database)):
    day = service.today(db)
    figures = service.report(db, actor, start or str(day - timedelta(days=7)), end or str(day))
    return render(request, "report.html", figures=figures)


@app.get("/audit")
def audit_page(request: Request, actor=Depends(signed_in), db=Depends(database)):
    service.require(actor, *service.READERS)
    return render(request, "audit.html", events=service.audit_events(db, actor)[:200])


@app.get("/audit.csv")
def audit_csv(actor=Depends(signed_in), db=Depends(database)):
    """No guest details and no free text: only whether a reason was given."""
    service.require(actor, *service.READERS)
    columns = ["id", "at", "business_date", "actor", "action", "reservation_id", "room_id",
               "old_state", "new_state", "request_id"]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([*columns, "reason_given"])
    for e in service.audit_events(db, actor):
        writer.writerow([*(e[c] for c in columns), "yes" if e["reason"] else "no"])
    return Response(out.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=staydesk_audit.csv"})
