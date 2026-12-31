# Handoff

**What it is:** a single-hotel front desk demo. Python, FastAPI, Jinja, PostgreSQL. The app is live at https://payal-staydesk.vercel.app. Vercel deploys `work/serverless`, so merge `work/initial-build` into it to release a change.

**Layout:** `run.py` (commands), `src/staydesk/` with `service.py` (all booking rules), `web.py` (pages and forms), `auth.py`, `db.py`, `hosted.py` (public visitors), `demo.py` (demo data), `cli.py`, `migrations/`, `templates/`.

**Look:** a coral hotel corridor, with slanted Shrikhand lettering. Each room is a door hanger whose colour and words give its state, and each stay is a ribbon across seven nights. All of it is in `style.css` and the templates. There is one colour scheme, not a dark one. Fonts load from Google Fonts, with a system font as the fallback.

**Run and test:** see the README. The local log is `var/events.log`.

**Where to change things:** a rule belongs in `service.py`, where every write checks the role, opens one transaction and adds a history event. A schema change is a new migration. [DESIGN.md](DESIGN.md) explains the choices.

**Database:** `db.py`. Each statement runs in a transaction that first selects a schema, because a pooler may use another connection next time. Never rely on session settings, and never name a schema in `service.py`. A change takes the schema's lock, so two people cannot act on the same old data.

**Public version:** `app.py` sets `app.state.public`. `hosted.py` then gives each visitor a schema, kept in `shared.visits`. A daily call to `/cleanup` deletes expired ones. The limits are constants in `hosted.py`.

**Demo page:** `docs/index.html`, `demo.mp4` and `demo.jpg`. It stands alone and belongs to this project only. GitHub Pages can serve it from the `docs` folder of `work/initial-build`; after that, every push to the branch updates it.

**Done:** H01 to H10. **Open:** the list at the end of [REQUIREMENTS.md](REQUIREMENTS.md).

**Latest interface checks:** [Desktop and phone](UI_VERIFICATION.md), with updated screenshots.
