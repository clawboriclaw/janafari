#!/usr/bin/env python3
"""Playwright check that malformed data cannot break the page (app.js: cleanRows, knownSport, loadSport guards).

Copies the site to a temp dir, injects bad localStorage values, null / nameless / teamless rows in the ratings and
free-agents feeds (both sports), null abilities and null stats, serves the copy with http.server and drives headless
Chromium. A control run on the untouched copy proves the board shows the same cards as the polluted one.
Run: python3 tools/test_bad_data.py
"""
import functools, http.server, json, os, re, shutil, socket, sys, tempfile, threading

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
checks = {"n": 0}
fails = []

SPORTS = {  # sport -> (query, ratings, free agents, stats dir, storage key, a real team code)
    "nfl": ("", "data/ratings.json", "data/free-agents.json", "data/stats", "janafari-v2", "CIN"),
    "nba": ("?sport=nba", "data/nba/ratings.json", "data/nba/free-agents.json", "data/nba/stats", "janafari-nba-v1", "SAS"),
}


def ok(cond, msg):
    checks["n"] += 1
    if not cond:
        fails.append(msg)
        print("FAIL:", msg)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve(directory):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Quiet, directory=directory))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def copy_site(dest):
    shutil.copytree(ROOT, dest, ignore=shutil.ignore_patterns(".git", "tools", "tour-shots", "__pycache__"))


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, doc):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f)


def pollute(site, sport):
    """Bad rows in the ratings and free-agents feeds, and a null-stats sheet, for one sport."""
    _, rat, fa, stats, _, team = SPORTS[sport]
    base = {"pos": "QB", "side": load(os.path.join(site, rat))["players"][0]["side"], "ovr": 40}
    bad = [None, 5, "x", [], {}, {"name": "No id"}]
    rows = [
        dict(base, id=990001, name="Tester Teamless", abilities=[None, 3, {"label": "Fine Ability", "type": "Gold"}]),   # no team, no teamFull
        dict(base, id=990002, name="Tester Nostats", team=team, teamName="Team", teamFull="Some Team"),               # stats null below
        dict(base, id=990003, name="Tester NoOvr", team=team, teamName="Team", teamFull="Some Team", ovr=None),       # rating missing
        dict(base, id=990004, team=team, teamName="Team", teamFull="Some Team"),                                      # no name
    ]
    path = os.path.join(site, rat)
    doc = load(path)
    doc["players"] = [bad[0]] + doc["players"][:3] + bad[1:] + doc["players"][3:] + rows + [None]
    save(path, doc)
    path = os.path.join(site, fa)
    doc = load(path)
    doc["players"] = [None, 7] + doc["players"] + [None, {"id": 990005, "name": "Tester Freeagent", "team": "FA", "abilities": [None]}]
    save(path, doc)
    path = os.path.join(site, stats, team + ".json")
    sheet = load(path)
    sheet["990002"] = {"stats": None}
    save(path, sheet)
    return rows


def new_page(browser, base, query, storage, route_fn=None):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    init = {"janafari-tour-v1": "done"}
    init.update(storage)
    ctx.add_init_script("(" + "o => { for (const k in o) { localStorage.setItem(k, o[k]); } }" + ")(" + json.dumps(init) + ")")
    page = ctx.new_page()
    errors, warns = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: warns.append(m.text) if m.type == "warning" else None)
    page.route(re.compile(r"espncdn\.com"), lambda r: r.abort())   # no network: every team logo fails to load
    if route_fn:
        route_fn(page)
    page.goto(base + "/index.html" + query)
    return ctx, page, errors, warns


def ready(page):
    page.wait_for_function("document.getElementById('loading').hidden === true && document.querySelectorAll('.pcard').length > 0", timeout=15000)


def names(page, n=5):
    return page.evaluate("n => [...document.querySelectorAll('.pcard-name')].slice(0, n).map(e => e.textContent)", n)


def card_count(page):
    return page.locator(".pcard").count()


def search(page, term):
    page.fill("#searchInput", term)
    page.wait_for_timeout(400)


def open_card(page, text):
    search(page, text)
    page.locator(".pcard", has_text=text).first.click()
    page.wait_for_selector("#playerModal:not([hidden])", timeout=5000)
    page.wait_for_timeout(500)


def run(pw_browser, clean_base, bad_base):
    for sport, (q, _, _, _, key, team) in SPORTS.items():
        # control: the untouched copy
        ctx, page, errs, _ = new_page(pw_browser, clean_base, q, {})
        ready(page)
        control = card_count(page); control_names = names(page)
        ok(control > 0, f"{sport}: control board is empty")
        ok(errs == [], f"{sport}: control page errors {errs}")
        ctx.close()

        # polluted feeds: same board, a warning, no errors
        ctx, page, errs, warns = new_page(pw_browser, bad_base, q, {})
        ready(page)
        ok(card_count(page) == control, f"{sport}: polluted board has {card_count(page)} cards, control {control}")
        ok(names(page) == control_names, f"{sport}: top of the board changed {names(page)} vs {control_names}")
        ok(any("dropped" in w and "ratings" in w for w in warns), f"{sport}: no console.warn for the ratings feed: {warns}")
        # profile of a player with no team
        open_card(page, "Tester Teamless")
        kicker = page.inner_text("#playerKicker")
        ok("TEAM UNKNOWN" in kicker.upper(), f"{sport}: teamless profile kicker {kicker!r}")
        ok("Fine Ability" in page.inner_text("#bioList"), f"{sport}: good ability missing next to null ones")
        ok("undefined" not in page.inner_text("#playerModal").lower() and "null" not in page.inner_text("#playerModal").lower(), f"{sport}: undefined/null shown in teamless profile")
        page.keyboard.press("Escape")
        # null stats sheet entry
        open_card(page, "Tester Nostats")
        ok("not available" in page.inner_text("#bioStats"), f"{sport}: null stats message missing: {page.inner_text('#bioStats')!r}")
        page.keyboard.press("Escape")
        # nameless player: ties sort, search by team still finds the board
        search(page, "Some Team")
        ok(card_count(page) >= 2, f"{sport}: nameless and unrated rows did not render ({card_count(page)} cards)")
        search(page, "")
        # Add Player: a missing rating reads as a dash
        page.click("#addButton")
        page.fill("#addSearch", "Tester NoOvr")
        page.wait_for_timeout(400)
        badge = page.inner_text("#addResults .roster-row .ovr-badge")
        ok(badge.strip() == "—", f"{sport}: Add Player rating for a missing ovr is {badge!r}")
        # a free-agent null row did not stop the free agents from loading
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        page.click("#teamChip")
        page.wait_for_selector("#teamModal:not([hidden])")
        ok(page.locator("#teamGrid .team-cell").count() > 5, f"{sport}: team picker did not build")
        ok(page.locator("#teamGrid .team-cell .team-mono").count() > 5, f"{sport}: logo fallback initials missing in the team picker")
        page.click("#teamGrid .team-cell:nth-child(3)")
        page.wait_for_timeout(300)
        ok(page.locator("#teamChip .team-mono").count() == 1, f"{sport}: logo fallback initials missing on the team chip")
        ok(errs == [], f"{sport}: polluted page errors {errs}")
        ctx.close()

        # bad saved values
        for label, storage in (
            ("sport 'constructor'", {"janafari-sport": "constructor"}),
            ("sport '__proto__'", {"janafari-sport": "__proto__"}),
            ("state is JSON null", {key: "null"}),
            ("state is not JSON", {key: "{oops"}),
            ("state has bad snapshots", {key: json.dumps({"version": 2, "watchlist": [None], "snapshots": [None, 3]})}),
            ("legacy players [null]", {"our-madden-27-board-v1": json.dumps({"players": [None, 4, {"name": None}]})}),
            ("legacy players not an array", {"our-madden-27-board-v1": json.dumps({"players": {"a": 1}})}),
        ):
            ctx, page, errs, _ = new_page(pw_browser, clean_base, q if "sport" not in label else "", storage)
            ready(page)
            ok(errs == [], f"{sport}/{label}: page errors {errs}")
            ok(card_count(page) > 0, f"{sport}/{label}: no cards")
            if "sport" in label:
                ok(page.evaluate("document.documentElement.getAttribute('data-sport')") == "nfl", f"{label}: did not default to nfl")
            ctx.close()

    # a legacy list with one real name and one null still imports the real one
    ctx, page, errs, _ = new_page(pw_browser, clean_base, "", {"our-madden-27-board-v1": json.dumps({"players": [None, {"name": names_first(clean_base)}]})})
    ready(page)
    ok(errs == [] and page.inner_text("#trackedCount").strip() == "1", f"legacy import: errors {errs}, tracked {page.inner_text('#trackedCount')!r}")
    ctx.close()

    # switching sports: the old Movers board goes, a queued search does not throw, the new feed still arrives
    def slow(page):
        def handler(route):
            page.wait_for_timeout(1200)
            route.continue_()
        page.route("**/data/nba/ratings.json*", handler)
    ctx, page, errs, _ = new_page(pw_browser, clean_base, "", {}, slow)
    ready(page)
    page.click("#moversChip")
    page.wait_for_timeout(300)
    ok(page.is_visible("#moversBoard"), "movers board did not open (control for the switch check)")
    page.fill("#searchInput", "zzz")            # queues a 150 ms search
    page.click("[data-sport-pick=nba]")
    ok(not page.is_visible("#moversBoard"), "old Movers board still visible while the new sport loads")
    page.wait_for_timeout(500)                  # the queued search would fire here, before the feed
    ready(page)
    ok(page.evaluate("document.documentElement.getAttribute('data-sport')") == "nba" and card_count(page) > 0, "nba board did not arrive after the switch")
    ok(page.input_value("#searchInput") == "", "queued search leaked into the new sport")
    ok(errs == [], f"sport switch page errors {errs}")
    ctx.close()


def names_first(base):
    import urllib.request
    return json.load(urllib.request.urlopen(base + "/data/ratings.json"))["players"][0]["name"]


def main():
    tmp = tempfile.mkdtemp(prefix="janafari-bad-data-")
    clean, bad = os.path.join(tmp, "clean"), os.path.join(tmp, "bad")
    copy_site(clean); copy_site(bad)
    for sport in SPORTS:
        pollute(bad, sport)
    s1, p1 = serve(clean); s2, p2 = serve(bad)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(args=["--no-sandbox"])
            run(b, f"http://127.0.0.1:{p1}", f"http://127.0.0.1:{p2}")
            b.close()
    finally:
        s1.shutdown(); s2.shutdown(); shutil.rmtree(tmp, ignore_errors=True)
    print(f"{checks['n']} checks, {len(fails)} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
