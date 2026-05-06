#!/usr/bin/env python3
"""Vision-based bot for the FlySafair "Flappy" game.

Drives a Chromium browser via Playwright, screenshots the game canvas,
locates the airplane (by its distinctive magenta tail) and the next pillar
gap (by scanning columns of cloud-coloured pixels), and taps the canvas to
flap when the plane needs to climb.

Usage:
    python bot.py                 # show the browser
    python bot.py --headless      # run without a visible window
    python bot.py --debug         # print per-frame telemetry
"""

import argparse
import asyncio
import io
import time
from typing import Optional, Tuple

import numpy as np
from PIL import Image
from playwright.async_api import async_playwright, TimeoutError as PWTimeout

URL = "https://flappy.flysafair.co.za"


def find_plane(img: np.ndarray) -> Optional[Tuple[int, int]]:
    """Return the (x, y) centroid of the airplane, or None if not found.

    The plane sprite has a hot-pink/magenta tail that doesn't appear in the
    sky, clouds, mountains, or UI buttons, so a colour mask isolates it.
    """
    r = img[..., 0].astype(np.int16)
    g = img[..., 1].astype(np.int16)
    b = img[..., 2].astype(np.int16)
    mask = (r > 180) & (g < 130) & (b > 90) & (b < 210) & ((r - g) > 70)
    ys, xs = np.where(mask)
    if xs.size < 15:
        return None
    return int(np.median(xs)), int(np.median(ys))


def _longest_false_run(col: np.ndarray) -> Tuple[int, int, int]:
    """Longest run of False values in a 1-D bool array. Returns (start, end, len)."""
    not_col = (~col).astype(np.int8)
    if not_col.size == 0:
        return 0, 0, 0
    padded = np.concatenate([[0], not_col, [0]])
    diff = np.diff(padded)
    starts = np.flatnonzero(diff == 1)
    ends = np.flatnonzero(diff == -1)
    if starts.size == 0:
        return 0, 0, 0
    lengths = ends - starts
    i = int(np.argmax(lengths))
    return int(starts[i]), int(ends[i]), int(lengths[i])


def find_next_gap(img: np.ndarray, plane_x: int) -> Optional[Tuple[float, int]]:
    """Find the next pillar's gap to the right of the plane.

    Returns (gap_center_y, pillar_x) or None if no pillar is detected within
    the look-ahead range.
    """
    h, w, _ = img.shape
    r = img[..., 0]
    g = img[..., 1]
    b = img[..., 2]
    cloud = (r > 215) & (g > 215) & (b > 215)

    look_start = max(plane_x + 15, 0)
    look_end = min(plane_x + int(w * 0.7), w)

    for x in range(look_start, look_end, 2):
        col = cloud[:, x]
        # Pillar columns have heavy cloud coverage from the top decoration +
        # top pillar segment + bottom pillar segment + bottom decoration.
        # Empty columns only have the top/bottom decoration.
        if col.mean() < 0.50:
            continue
        s, e, length = _longest_false_run(col)
        if length < int(0.10 * h):
            continue
        return float((s + e) / 2.0), x
    return None


class FlappyBot:
    def __init__(self, headless: bool, debug: bool, target_offset: int,
                 flap_cooldown: float):
        self.headless = headless
        self.debug = debug
        self.target_offset = target_offset
        self.flap_cooldown = flap_cooldown

    async def _tap(self, page, box):
        cx = box["x"] + box["width"] / 2
        cy = box["y"] + box["height"] / 2
        try:
            await page.touchscreen.tap(cx, cy)
        except Exception:
            await page.mouse.click(cx, cy)

    async def run(self):
        async with async_playwright() as p:
            iphone = p.devices["iPhone 13"]
            browser = await p.chromium.launch(headless=self.headless)
            context = await browser.new_context(**iphone)
            page = await context.new_page()

            print(f"[bot] loading {URL}")
            await page.goto(URL, wait_until="domcontentloaded")

            try:
                await page.wait_for_selector("canvas", timeout=30_000)
            except PWTimeout:
                print("[bot] no <canvas> element appeared - aborting")
                await browser.close()
                return

            canvas = await page.query_selector("canvas")
            await asyncio.sleep(1.0)

            box = await canvas.bounding_box()
            if box is None:
                print("[bot] canvas has no bounding box - aborting")
                await browser.close()
                return

            # Tap a couple of times to dismiss any splash/menu and start play.
            for _ in range(2):
                await self._tap(page, box)
                await asyncio.sleep(0.4)

            last_flap = 0.0
            no_plane_streak = 0
            stuck_y_streak = 0
            prev_plane_y: Optional[int] = None
            frame = 0
            start = time.perf_counter()

            while True:
                frame_start = time.perf_counter()

                box = await canvas.bounding_box()
                if box is None:
                    await asyncio.sleep(0.1)
                    continue

                try:
                    png = await canvas.screenshot()
                except Exception as exc:
                    if self.debug:
                        print(f"[bot] screenshot failed: {exc}")
                    await asyncio.sleep(0.1)
                    continue

                img = np.array(Image.open(io.BytesIO(png)).convert("RGB"))

                plane = find_plane(img)
                if plane is None:
                    no_plane_streak += 1
                    if no_plane_streak >= 8:
                        if self.debug:
                            print("[bot] no plane detected, tapping to retry")
                        await self._tap(page, box)
                        await asyncio.sleep(0.4)
                        no_plane_streak = 0
                        prev_plane_y = None
                        stuck_y_streak = 0
                    continue
                no_plane_streak = 0

                plane_x, plane_y = plane

                # Game-over heuristic: the plane is at fixed x but its y should
                # change every frame from gravity or flaps. A frozen y for ~1.5s
                # means the round ended.
                if prev_plane_y is not None and abs(plane_y - prev_plane_y) < 2:
                    stuck_y_streak += 1
                else:
                    stuck_y_streak = 0
                prev_plane_y = plane_y
                if stuck_y_streak >= 45:
                    if self.debug:
                        print("[bot] plane y is stuck, tapping to retry")
                    await self._tap(page, box)
                    await asyncio.sleep(0.4)
                    stuck_y_streak = 0
                    continue

                gap = find_next_gap(img, plane_x)
                now = time.perf_counter()

                if gap is None:
                    target_y = img.shape[0] * 0.55
                else:
                    gap_y, _pillar_x = gap
                    target_y = gap_y - self.target_offset

                should_flap = plane_y > target_y

                if should_flap and (now - last_flap) > self.flap_cooldown:
                    await self._tap(page, box)
                    last_flap = now

                if self.debug and frame % 15 == 0:
                    elapsed = now - start
                    fps = frame / elapsed if elapsed > 0 else 0.0
                    gap_str = (f"gap_y={gap[0]:.0f} pillar_x={gap[1]}"
                               if gap is not None else "no pillar")
                    print(f"[bot] f={frame} fps={fps:.1f} plane=({plane_x},{plane_y}) "
                          f"target={target_y:.0f} {gap_str} flap={should_flap}")

                frame += 1

                # Cap loop rate around 30 fps so we don't busy-spin.
                elapsed = time.perf_counter() - frame_start
                if elapsed < 0.033:
                    await asyncio.sleep(0.033 - elapsed)


def main():
    ap = argparse.ArgumentParser(description="FlySafair Flappy bot")
    ap.add_argument("--headless", action="store_true",
                    help="run Chromium without a visible window")
    ap.add_argument("--debug", action="store_true",
                    help="print per-frame telemetry")
    ap.add_argument("--target-offset", type=int, default=20,
                    help="pixels above the gap centre to aim for (default: 20)")
    ap.add_argument("--flap-cooldown", type=float, default=0.18,
                    help="minimum seconds between flaps (default: 0.18)")
    args = ap.parse_args()

    bot = FlappyBot(
        headless=args.headless,
        debug=args.debug,
        target_offset=args.target_offset,
        flap_cooldown=args.flap_cooldown,
    )
    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        print("\n[bot] stopped")


if __name__ == "__main__":
    main()
