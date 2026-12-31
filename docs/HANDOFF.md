# Handoff

**What it is:** a single-hotel front desk demo. Python, FastAPI, Jinja, SQLite. The app is live at https://payal-staydesk.vercel.app, from the `work/serverless` branch.

**Layout:** `run.py` (commands), `src/staydesk/` with `service.py` (all booking rules), `web.py` (pages and forms), `auth.py`, `db.py`, `cli.py` (demo data, server), `migrations/`, `templates/`.

**Look:** neutral surfaces, thin borders and tinted status labels, modelled on the ReUI component library (reui.io). None of its code is used. Light and dark follow the system setting.

**Run and test:** see the README. Local data and `events.log` are in `var/`.

**Where to change things:** a rule belongs in `service.py`, where every write checks the role, opens one transaction and adds a history event. A schema change is a new migration. [DESIGN.md](DESIGN.md) explains the choices.

**Public version:** `run.py host` seeds a template database and sets `app.state.visits` (`hosted.py`), which gives each visitor a copy. It is `None` locally. The limits are constants in `hosted.py`; they count in memory, so run one process only.

**Demo page:** `docs/index.html`, `demo.mp4` and `demo.jpg`. It stands alone and belongs to this project only. GitHub Pages can serve it from the `docs` folder of `work/initial-build`; after that, every push to the branch updates it.

**Done:** H01 to H10 on SQLite. **Open:** the list at the end of [REQUIREMENTS.md](REQUIREMENTS.md).

**Latest interface checks:** [Desktop, phone and dark mode](UI_VERIFICATION.md), with updated screenshots.
