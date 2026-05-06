# flappy-bot

A vision-based bot that plays the FlySafair "Flappy" game at
<https://flappy.flysafair.co.za>. It uses Playwright to drive Chromium,
screenshots the game canvas every frame, locates the airplane and the next
pillar's gap, and taps the canvas to flap when the plane needs to climb.

## How it works

1. **Drive the browser.** Playwright launches Chromium with iPhone 13
   emulation (the game is mobile-first) and loads the page.
2. **Find the plane.** The plane sprite has a distinctive magenta tail. A
   colour mask isolates those pixels and the bot uses their median position
   as the plane's `(x, y)`.
3. **Find the next gap.** Starting just to the right of the plane, the bot
   scans columns of the canvas looking for one whose pixels are mostly
   white (cloud). That column is part of the next pillar; the longest
   contiguous run of *non-cloud* pixels in that column is the gap.
4. **Decide to flap.** The bot aims a configurable number of pixels above
   the gap centre (since gravity will pull the plane back down). If the
   plane is currently below that target, it taps the canvas — subject to a
   short cooldown so flaps don't stack.
5. **Recover.** If the plane vanishes (crash / menu) or its `y` stays
   frozen for ~1.5 s (game over), the bot taps the canvas to start a new
   round.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## Run

```bash
python bot.py            # show the browser window
python bot.py --headless # no window
python bot.py --debug    # per-frame telemetry to stdout
```

Useful tuning flags:

- `--target-offset N` — aim N pixels above the gap centre (default 20).
  Increase if the plane keeps clipping the bottom pillar; decrease if it
  clips the top.
- `--flap-cooldown S` — minimum seconds between flaps (default 0.18).
  Increase if the plane is climbing too aggressively.

Stop the bot with Ctrl-C.
