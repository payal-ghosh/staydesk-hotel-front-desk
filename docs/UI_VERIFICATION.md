# Interface verification

Checked on 31 December 2026 after the redesign, on a developer's computer with made-up data.

## What changed

Each room is a door hanger that says what state it is in, and each stay is a ribbon across seven nights. The lists below still hold every booking.

## Evidence

- `python -m unittest`: 41 tests passed.
- Chromium at 1366 and 360 px: no page overflow and no script errors. Wide tables and pictures scroll inside their own frames.
- The demo recording runs through the main steps and stops if one gives the wrong result.

[Desktop](screenshots/today-1366.png) · [Phone](screenshots/today-360.png)

## Limits

The phone check uses a narrow browser window, not a real phone. Safari, Firefox and screen readers were not checked. The fonts need an internet connection; without one, system fonts are used.
