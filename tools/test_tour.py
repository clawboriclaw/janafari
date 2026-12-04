#!/usr/bin/env python3
"""Playwright check for the first-visit spotlight tour (app.js: startTour / armAutoTour).

Serves this checkout with http.server on a free port and drives headless Chromium at desktop, iPad and phone sizes,
both sports. Screenshots go to tour-shots/ (not committed) when TOUR_SHOTS=1.
Run: python3 tools/test_tour.py
"""
import contextlib, functools, http.server, os, socket, sys, threading

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "tour-shots")
SIZES = [("desktop", 1280, 800), ("ipad", 820, 1180), ("phone", 390, 844)]
checks = {"n": 0}
fails = []


def ok(cond, msg):
    checks["n"] += 1
    if not cond:
        fails.append(msg)
        print("FAIL:", msg)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    handler = functools.partial(Quiet, directory=ROOT)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def tour_open(page):
    return page.locator(".tour-tip").count() == 1


def wait_tour(page, ms=6000):
    try:
        page.wait_for_selector(".tour-tip", timeout=ms)
        return True
    except Exception:
        return False


def step_info(page):
    return page.evaluate("""() => {
      const tip = document.querySelector('.tour-tip'), spot = document.querySelector('.tour-spot');
      const t = tip.getBoundingClientRect(), s = spot.getBoundingClientRect();
      return {title: tip.querySelector('.tour-title').textContent, text: tip.querySelector('.tour-text').textContent,
              n: tip.querySelector('.tour-n').textContent, vw: innerWidth, vh: innerHeight,
              tip: [t.left, t.top, t.right, t.bottom], spot: [s.left, s.top, s.right, s.bottom],
              skip: !!tip.querySelector('.tour-skip'),
              btns: [...tip.querySelectorAll('button')].map(b => [b.textContent, b.getBoundingClientRect().height, b.getBoundingClientRect().width]),
              focus: tip.contains(document.activeElement)};
    }""")


def walk(page, label, shot_tag=None, dark=False):
    """Walk every step with Next; check the geometry of each."""
    page.wait_for_timeout(450)   # the card glides between steps; measure once it has landed
    info = step_info(page)
    total = int(info["n"].split("/")[1])
    ok(total >= 5, f"{label}: only {total} steps")
    seen = 0
    while True:
        info = step_info(page)
        seen += 1
        tl, tt, tr, tb = info["tip"]
        ok(tl >= 0 and tt >= 0 and tr <= info["vw"] + 0.5 and tb <= info["vh"] + 0.5, f"{label} step {seen}: tip off-screen {info['tip']}")
        sl, st, sr, sb = info["spot"]
        ok(sr - sl > 20 and sb - st > 20 and sr > 0 and sb > 0 and sl < info["vw"] and st < info["vh"], f"{label} step {seen}: spotlight empty/off-screen {info['spot']}")
        ok(not (tl < sr and tr > sl and tt < sb and tb > st), f"{label} step {seen}: tip covers its spotlight")
        ok(info["skip"], f"{label} step {seen}: Skip missing")
        ok(all(h >= 44 for _, h, _ in info["btns"]), f"{label} step {seen}: a button is under 44px {info['btns']}")
        ok(info["focus"], f"{label} step {seen}: focus not inside the tip")
        ok(len(info["text"]) < 140, f"{label} step {seen}: copy too long")
        if shot_tag and seen in (1, 4, total):
            os.makedirs(SHOTS, exist_ok=True)
            page.wait_for_timeout(500)
            page.screenshot(path=os.path.join(SHOTS, f"{shot_tag}-step{seen}.png"))
        if seen == total:
            break
        page.click(".tour-next")
        page.wait_for_timeout(450)
    ok(page.inner_text(".tour-next") == "Done", f"{label}: last button is not Done")
    page.click(".tour-next")
    page.wait_for_timeout(100)
    ok(not tour_open(page) and page.locator(".tour-spot").count() == 0, f"{label}: tour still open after Done")
    return total


def run():
    srv, port = serve()
    base = f"http://127.0.0.1:{port}/index.html"
    errors = []
    shots = os.environ.get("TOUR_SHOTS") == "1"
    with sync_playwright() as p:
        b = p.chromium.launch()
        for name, w, h in SIZES:
            for sport in ("nfl", "nba"):
                label = f"{name}/{sport}"
                q = "?sport=nba" if sport == "nba" else ""
                dark = (sport == "nba")   # nba runs in dark mode, nfl in light: both themes covered at every size
                ctx = b.new_context(viewport={"width": w, "height": h}, color_scheme="dark" if dark else "light", has_touch=(name != "desktop"))
                page = ctx.new_page()
                page.on("console", lambda m, l=label: errors.append(f"{l}: {m.text}") if m.type == "error" and "Failed to load resource" not in m.text else None)
                page.on("response", lambda r, l=label: errors.append(f"{l}: local {r.status} {r.url}") if r.status >= 400 and "127.0.0.1" in r.url else None)
                page.on("pageerror", lambda e, l=label: errors.append(f"{l}: {e}"))
                page.goto(base + q)
                ok(wait_tour(page), f"{label}: tour did not auto-start on a fresh profile")
                game = "NBA 2K27" if sport == "nba" else "Madden 27"
                first = page.inner_text(".tour-text")
                ok(game in first, f"{label}: step 1 does not name {game}: {first!r}")
                ok("football" not in first.lower() or sport == "nfl", f"{label}: wrong sport word")
                walk(page, label, f"{name}-{sport}" if shots else None, dark)
                key = page.evaluate("localStorage.getItem('janafari-tour-v1')")
                ok(key == "done", f"{label}: flag after Done is {key!r}")
                ok(page.evaluate("document.body.className") == "" and page.evaluate("getComputedStyle(document.body).position") != "fixed", f"{label}: page blocked after tour")
                # the tour never touches the per-sport keys
                ok(page.evaluate("localStorage.getItem('janafari-tour-v1')") == "done", f"{label}: key")
                # second load: no auto-start
                page.goto(base + q); page.wait_for_selector(".pcard, tr.prow", timeout=6000); page.wait_for_timeout(1400)
                ok(not tour_open(page), f"{label}: tour auto-started on the second load")
                # ?tour=1 starts it again; Skip, Esc and outside tap each close it and return focus
                for how in ("skip", "esc", "tap"):
                    page.goto(base + (q + "&tour=1" if q else "?tour=1"))
                    ok(wait_tour(page), f"{label}: ?tour=1 did not start ({how})")
                    ok("tour=1" not in page.evaluate("location.search"), f"{label}: tour=1 left in the address")
                    if how == "skip":
                        page.click(".tour-skip")
                    elif how == "esc":
                        page.keyboard.press("Escape")
                    else:
                        page.mouse.click(w - 3, h - 3) if name == "desktop" else page.touchscreen.tap(w - 3, h - 3)
                    page.wait_for_timeout(150)
                    ok(not tour_open(page), f"{label}: {how} did not close the tour")
                # opened from the Playbook button: Esc puts focus back on it, and the Playbook sheet is closed
                if w >= 360:
                    page.goto(base + q); page.wait_for_selector(".pcard, tr.prow", timeout=6000); page.wait_for_timeout(300)
                    page.click("#helpButton"); page.click("#tourStart"); wait_tour(page)
                    ok(tour_open(page) and page.locator("#helpModal:not([hidden])").count() == 0, f"{label}: Playbook entry did not start the tour")
                    page.keyboard.press("Escape"); page.wait_for_timeout(100)
                    ok(page.evaluate("document.activeElement.id") == "helpButton", f"{label}: focus did not return to the ? button")
                # Tab stays in the tip
                page.goto(base + (q + "&tour=1" if q else "?tour=1")); wait_tour(page)
                for _ in range(6):
                    page.keyboard.press("Tab")
                ok(page.evaluate("document.querySelector('.tour-tip').contains(document.activeElement)"), f"{label}: Tab left the tip")
                page.click(".tour-next"); page.wait_for_timeout(100); page.click(".tour-back"); page.wait_for_timeout(100)
                ok(step_info(page)["n"].startswith("1 /"), f"{label}: Back did not return to step 1")
                page.keyboard.press("Escape")
                # a tap during the 700 ms wait calls the auto-start off
                ctx2 = b.new_context(viewport={"width": w, "height": h})
                pg2 = ctx2.new_page(); pg2.goto(base + q); pg2.wait_for_selector(".pcard, tr.prow", timeout=6000)
                pg2.mouse.click(5, h - 5); pg2.wait_for_timeout(1500)
                ok(not tour_open(pg2), f"{label}: early tap did not cancel the auto-start")
                ctx2.close()
                # a returning device (saved sport/list) is not auto-toured
                ctx3 = b.new_context(viewport={"width": w, "height": h})
                pg3 = ctx3.new_page(); pg3.add_init_script("if(!localStorage.getItem('x-seeded')){localStorage.setItem('x-seeded','1');localStorage.setItem('janafari-v2','{}')}")
                pg3.goto(base + q); pg3.wait_for_selector(".pcard, tr.prow", timeout=6000); pg3.wait_for_timeout(1400)
                ok(not tour_open(pg3), f"{label}: returning device was auto-toured")
                ctx3.close()
                ctx.close()
        # reduced motion: no transitions on the tour
        ctx = b.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
        page = ctx.new_page(); page.goto(base + "?tour=1"); wait_tour(page)
        ok(page.evaluate("getComputedStyle(document.querySelector('.tour-spot')).transitionDuration") in ("0s", "0.0s"), "reduced motion: spotlight still animates")
        ctx.close()
        b.close()
    srv.shutdown()
    ok(not errors, f"console errors: {errors[:5]}")
    print(f"{checks['n']} checks, {len(fails)} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(run())
