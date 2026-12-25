#!/usr/bin/env python3
"""The player card and its "Draft and teams" section, driven in a real browser (app.js: paintCareer, loadCareers).

Runs the page against SYNTHETIC data written to a temp folder (the league from test_free_agents.py plus made-up
careers files), never the committed data/. Every request off 127.0.0.1 is aborted.

    python3 tools/test_careers_ui.py          # exit 0 = every check passed; about half a minute

JANAFARI_ROOT=<dir> runs the same checks against another copy of the page (a broken one must fail).
Without Playwright it skips with exit 0 locally, and fails in CI."""
import functools, http.server, json, os, re, shutil, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("JANAFARI_ROOT") or os.path.dirname(HERE)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    ci = os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI")
    print(("FAIL" if ci else "SKIP") + ": playwright is not installed")
    sys.exit(1 if ci else 0)

# the synthetic league is test_free_agents.py's; only its builder is taken, not its checks
_src = open(os.path.join(HERE, "test_free_agents.py"), encoding="utf-8").read()
_ns = {"__file__": os.path.join(HERE, "test_free_agents.py")}
exec(compile(_src[:_src.index("class Quiet")], "league", "exec"), _ns)
_ns["REPO"] = REPO

fails, count = [], [0]


def ck(name, cond, extra=""):
    count[0] += 1
    if not cond:
        fails.append(name)
        print("  FAIL", name, extra)


def stint(team, a, b=None, label=None):
    s = {"team": team, "from": a, "to": b if b is not None else a}
    if label:
        s["label"] = label
    return s


LONG = ["CIN", "SEA", "KC", "PHI", "CIN", "SEA", "KC", "PHI", "CIN", "SEA", "KC", "PHI", "CIN"]
NFL = {
    "1": {"draft": {"year": 2020, "round": 2, "pick": 41, "team": "CIN"}, "teams": [stint("CIN", 2020, 2026)]},
    "2": {"draft": {"undrafted": True}, "teams": [stint("SEA", 2020, 2022), stint("CIN", 2023, 2026)]},   # ends CIN, plays CIN
    "3": {"teams": [stint("CIN", 2026)]},                                                              # unknown draft
    "4": {"draft": {"year": 2019, "round": 1, "pick": 3, "team": "KC"}},                               # unknown teams
    "5": {"draft": {"year": 2010, "round": 5, "pick": 160, "team": "SEA"},
          "teams": [stint(t, 2010 + i) for i, t in enumerate(LONG[:12])] + [stint("CIN", 2026)]},
    "6": {"draft": {"year": 2013, "round": 3, "pick": 76, "team": "KC", "label": "Old Town Chiefs"},
          "teams": [stint("KC", 2013, 2016, "Old Town Chiefs"), stint("SEA", 2017, 2020), stint("KC", 2021, 2026)]},  # feed: CIN
    "7": {"draft": {"year": 2018, "round": 1, "pick": 9, "team": "KC", "tradedTo": "SEA"}, "teams": [stint("CIN", 2018, 2024)]},  # to < latest
    "900": {"teams": [stint("CIN", 2024, 2026)]},                                                      # free agent
    "8": {"draft": {"year": "soon", "team": 4}, "teams": [stint("CIN", 2020), {"team": "SEA"}]},      # wrong shapes
    "9": "nonsense",
}
NBA = {
    "nba-p-1": {"wiki": "Rory Röstered (basketball)", "draft": {"year": 2018, "round": 1, "pick": 3, "team": "LAL"},
                "teams": [stint("BOS", 2018, 2019), stint("LAL", 2021), stint("LAL", 2022, 2026)]},
}


def build():
    _ns["REPO"] = REPO
    root = _ns["build_site"]()
    path = os.path.join(root, "data", "ratings.json")
    doc = json.load(open(path))
    doc["players"][0]["name"] = "Jonathan Taylor"            # has hand-written draft facts in app.js
    doc["players"][10]["name"] = "Justin Jefferson"          # same, and no careers record (id 11)
    doc["players"][1]["abilities"] = [{"label": "Skill %d" % i, "type": "X-Factor" if i == 8 else "Superstar Ability"} for i in range(9)]
    hist = os.path.join(root, "data", "history.json")
    weeks = json.load(open(hist))
    weeks[0]["ratings"]["2"] = doc["players"][1]["ovr"] - 2     # up 2
    weeks[0]["ratings"]["3"] = doc["players"][2]["ovr"] + 3     # down 3
    del weeks[0]["ratings"]["4"]                                # no earlier rating
    json.dump(doc, open(path, "w"))
    json.dump(weeks, open(hist, "w"))
    put(root, "nfl", {"attribution": "Test attribution from nflverse.", "sourceUrl": "https://example.org/src",
                      "licenseUrl": "https://example.org/lic", "players": NFL})
    put(root, "nba", {"players": NBA})
    return root


def put(root, sport, doc):
    path = os.path.join(root, "data", "careers.json") if sport == "nfl" else os.path.join(root, "data", "nba", "careers.json")
    if doc is None:
        if os.path.exists(path):
            os.remove(path)
    else:
        open(path, "w").write(doc if isinstance(doc, str) else json.dumps(doc))


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def offline(route):
    url = route.request.url
    (route.continue_() if url.startswith("http://127.0.0.1:") or url.startswith("data:") else route.abort())


def main():
    started = time.time()
    root = build()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=root))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/index.html" % srv.server_address[1]
    errors, held = [], []

    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        def page(sport="nfl", width=390, hold=False):
            ctx = browser.new_context(viewport={"width": width, "height": 800}, reduced_motion="reduce")
            ctx.route("**/*", offline)
            if hold:   # careers requests wait until the test lets them go
                ctx.route("**/careers.json", lambda r: held.append(r))
            ctx.add_init_script("try{localStorage.setItem('janafari-tour-v1','skipped')}catch(e){}")
            pg = ctx.new_page()
            pg.set_default_timeout(5000)
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(base + "?sport=" + sport)
            pg.wait_for_selector(".pcard")
            pg.wait_for_timeout(250)
            return pg

        def card(pg, name):
            if pg.is_visible("#playerModal"):
                pg.keyboard.press("Escape")
            pg.fill("#searchInput", name)
            exact = pg.locator(".pcard-name", has_text=re.compile("^%s$" % re.escape(name)))
            exact.first.click()
            pg.wait_for_selector("#playerModal:not([hidden])")

        def ready(pg):
            pg.wait_for_selector(".career .career-cols")

        def text(pg, sel=".career"):
            return pg.inner_text(sel)

        def stops(pg):
            return pg.eval_on_selector_all(".career-stop .career-words", "e => e.filter(x => x.offsetParent).map(x => x.innerText.trim().split('\\n').join(' | '))")

        pg = page()
        print("A. draft, teams, Now")
        card(pg, "Jonathan Taylor"); ready(pg)
        t = text(pg)
        ck("drafted", "2020 NFL Draft" in t and "Cincinnati Bengals picked him" in t and "Round 2 · Pick 41 overall" in t, t)
        ck("one stint, Now", stops(pg) == ["Cincinnati Bengals | 2020–Now"], stops(pg))
        ck("no duplicate Drafted row", pg.inner_text("#playerModal").count("Round 2") == 1 and pg.locator("#bioList dt", has_text="Drafted").count() == 0)
        ck("championships stay", "Playoffs" in text(pg, "#bioList"))
        ck("NFL heading and note", "TEAMS HE PLAYED FOR" in t.upper() and "Regular-season rosters since 2002" in t, t)
        links = pg.eval_on_selector_all(".career a", "e => e.map(a => [a.href, a.target, a.rel])")
        ck("NFL credit", "Test attribution from nflverse." in t and [l[0] for l in links] == ["https://example.org/src", "https://example.org/lic"]
           and all(l[1] == "_blank" and "noopener" in l[2] and "noreferrer" in l[2] for l in links), links)
        ck("no fold for one stint", pg.locator(".career-more").count() == 0)
        card(pg, "Player 2"); ready(pg)
        ck("undrafted", "No team picked him in the draft." in text(pg))
        ck("two stints, years and Now", stops(pg) == ["Seattle Seahawks | 2020–2022", "Cincinnati Bengals | 2023–Now"], stops(pg))
        card(pg, "Player 3"); ready(pg)
        ck("unknown draft is not undrafted", "Draft info not available yet" in text(pg) and "No team picked" not in text(pg))
        card(pg, "Player 4"); ready(pg)
        ck("unknown teams has its own line", "Team history not available yet" in text(pg) and "2019 NFL Draft" in text(pg))
        card(pg, "Justin Jefferson"); ready(pg)
        ck("hand-written facts are the fallback", "2020 NFL Draft" in text(pg) and "Pick 22 overall" in text(pg), text(pg))
        card(pg, "Player 8"); ready(pg)
        ck("wrong shapes read as unknown", "Draft info not available yet" in text(pg) and "Team history not available yet" in text(pg), text(pg))
        card(pg, "Player 9"); ready(pg)
        ck("a non-object record reads as unknown", "Draft info not available yet" in text(pg))

        print("B. long history, old names, mismatches")
        card(pg, "Player 5"); ready(pg)
        folded = stops(pg)
        ck("13 stops fold to 3", len(folded) == 3 and "2010" in folded[0] and "2021" in folded[1] and folded[2].endswith("2026–Now"), folded)
        order = pg.eval_on_selector_all(".career-list > li", "e => e.filter(x => x.offsetParent).map(x => x.className)")
        ck("button sits between first and previous", order[1] == "career-more-row" and len(order) == 4, order)
        more = pg.locator(".career-more")
        ck("button says how many", more.inner_text() == "Show all 13 stops" and more.get_attribute("aria-expanded") == "false")
        more.focus(); pg.keyboard.press("Enter")
        ck("expands in order", len(stops(pg)) == 13 and [s.split(" | ")[1][:4] for s in stops(pg)] == [str(2010 + i) for i in range(12)] + ["2026"], stops(pg))
        ck("says expanded", more.get_attribute("aria-expanded") == "true")
        more.click()
        ck("collapses again", stops(pg) == folded and more.get_attribute("aria-expanded") == "false")
        card(pg, "Player 6"); ready(pg)
        s = stops(pg)
        ck("old label kept, return stint kept", s == ["Old Town Chiefs | 2013–2016", "Seattle Seahawks | 2017–2020", "Kansas City Chiefs | 2021–2026"], s)
        ck("old label in the draft line", "Old Town Chiefs picked him" in text(pg))
        ck("no Now when the feed disagrees", "Now" not in text(pg))
        card(pg, "Player 7"); ready(pg)
        ck("tradedTo", "The Chiefs picked him. Then they traded him to the Seahawks." in text(pg), text(pg))
        ck("no Now when the stint ended earlier", stops(pg) == ["Cincinnati Bengals | 2018–2024"], stops(pg))
        card(pg, "Freddie Agent"); ready(pg)
        ck("a free agent never shows Now", stops(pg) == ["Cincinnati Bengals | 2024–2026"], stops(pg))

        print("C. comparison text")
        for name, want in (("Jonathan Taylor", "No change since Week 1"), ("Player 2", "Up 2 since Week 1"),
                           ("Player 3", "Down 3 since Week 1"), ("Player 4", "No earlier rating")):
            card(pg, name)
            ck("comparison: " + want, pg.inner_text(".bio-headline .change") == want, pg.inner_text(".bio-headline .change"))
        ck("name appears once", pg.inner_text("#playerModal .modal-sheet").count("Player 4") == 1)
        ck("jersey is named", "Jersey #1" in text(pg, "#bioHero"))

        print("D. badges")
        card(pg, "Player 2")
        shown = lambda: pg.eval_on_selector_all(".ability", "e => e.filter(x => x.offsetParent).map(x => x.lastChild.textContent)")
        btn = pg.locator(".ability-more")
        ck("six badges, highest first", len(shown()) == 6 and shown()[0] == "Skill 8", shown())
        ck("show all says the count", btn.inner_text() == "Show all 9 abilities", btn.inner_text())
        btn.click()
        ck("all nine reachable", len(shown()) == 9 and btn.get_attribute("aria-expanded") == "true")
        pg.locator(".ability", has_text="Skill 7").click()
        ck("definition still works", pg.is_visible(".ability-def") and "Skill 7" in text(pg, ".ability-def").title())
        btn.click()
        ck("collapse restores six and closes a hidden definition", len(shown()) == 6 and not pg.is_visible(".ability-def"))
        pg.locator(".ability").first.click()
        ck("definition works when collapsed", pg.is_visible(".ability-def"))

        print("E. layout and targets")
        for width in (320, 390, 768, 1440):
            pg.keyboard.press("Escape")
            pg.set_viewport_size({"width": width, "height": 800})
            pg.fill("#searchInput", ""); pg.wait_for_timeout(350)
            if width <= 600:
                cut = pg.evaluate("""() => { const s = document.querySelector('.stat-strip'), r = s.getBoundingClientRect();
                    return [...s.querySelectorAll('.stat')].filter(e => e.offsetParent).filter(e => { const b = e.getBoundingClientRect();
                      return b.left < r.left - .5 || b.right > r.right + .5; }).length + (s.scrollWidth > s.clientWidth ? 1 : 0); }""")
                ck("%d: every scoreboard number is in view" % width, cut == 0, cut)
            card(pg, "Player 5"); ready(pg)
            pg.locator(".career-more").click()
            over = pg.evaluate("""() => { const b = document.querySelector('#playerModal .modal-body');
                return [b.scrollWidth - b.clientWidth, document.documentElement.scrollWidth - innerWidth]; }""")
            ck("%d: no horizontal overflow" % width, over[0] <= 0 and over[1] <= 0, over)
            small = pg.eval_on_selector_all("#playerModal button, #playerModal a", """e => e.filter(x => x.offsetParent)
                .map(x => [x.textContent, x.getBoundingClientRect()]).filter(p => p[1].height < 43.5 || p[1].width < 43.5).map(p => p[0])""")
            ck("%d: targets at least 44px" % width, small == [], small)
        card(pg, "Player 2")
        pg.wait_for_timeout(150)
        ck("card opens at the top", pg.evaluate("document.querySelector('#playerModal .modal-body').scrollTop") == 0)
        pg.context.close()

        print("F. NBA")
        pg = page("nba")
        card(pg, "Rory Rostered"); ready(pg)
        t = text(pg)
        ck("season years", stops(pg) == ["Boston Celtics | 2018–20", "Los Angeles Lakers | 2021–22", "Los Angeles Lakers | 2022–Now"], stops(pg))
        ck("no NFL note", "since 2002" not in t and "TEAMS HE PLAYED FOR" not in t.upper())
        links = pg.eval_on_selector_all(".career a", "e => e.map(a => a.href)")
        ck("NBA credit links", links == ["https://en.wikipedia.org/wiki/Rory_R%C3%B6stered_(basketball)", "https://creativecommons.org/licenses/by-sa/4.0/"], links)
        pg.context.close()

        print("G. missing and malformed files")
        for label, doc in (("404", None), ("not JSON", "{oops"), ("array", "[1,2]"), ("players is a string", {"players": "x"}), ("null", "null")):
            put(root, "nfl", doc)
            pg = page()
            card(pg, "Jonathan Taylor"); ready(pg)
            ck(label + ": facts fallback and teams line", "2020 NFL Draft" in text(pg) and "Team history not available yet" in text(pg), text(pg))
            card(pg, "Player 2"); ready(pg)
            ck(label + ": card still works", "Draft info not available yet" in text(pg) and "Age" in text(pg, "#bioList") and pg.locator(".ability").count() == 9)
            pg.context.close()
        put(root, "nfl", {"players": NFL})

        print("H. slow file")
        pg = page(hold=True)
        card(pg, "Jonathan Taylor")
        ck("says it is looking", "Looking up draft and teams" in text(pg))
        card(pg, "Player 2")
        pg.wait_for_timeout(100)
        ck("one request for two opens", len(held) == 1, len(held))
        held.pop().continue_(); ready(pg)
        ck("the late file paints only the open player", "No team picked him" in text(pg) and "2020 NFL Draft" not in text(pg), text(pg))
        pg.context.close()

        pg = page(hold=True)
        card(pg, "Player 2")
        pg.locator(".ability-more").scroll_into_view_if_needed()
        pg.wait_for_timeout(100)
        y = pg.locator(".ability-more").bounding_box()["y"]
        held.pop().continue_(); ready(pg)
        y2 = pg.locator(".ability-more").bounding_box()["y"]
        ck("what the child is tapping does not move", abs(y2 - y) <= 1.5, (y, y2))
        pg.context.close()

        pg = page(hold=True)
        card(pg, "Jonathan Taylor")
        pg.keyboard.press("Escape")
        pg.click("[data-sport-pick=nba]")
        pg.wait_for_function("document.getElementById('loading').hidden")
        card(pg, "Rory Rostered")
        pg.wait_for_timeout(150)
        for r in list(held):   # football first, then basketball
            r.continue_()
        held.clear()
        ready(pg)
        ck("switching sport during a load", "2018 NBA Draft" in text(pg) and "NFL" not in text(pg), text(pg))
        pg.context.close()
        browser.close()

    ck("no page errors", errors == [], errors[:3])
    srv.shutdown()
    shutil.rmtree(root, ignore_errors=True)
    print("%d checks, %d failed, %.0f s" % (count[0], len(fails), time.time() - started))
    sys.exit(1 if fails else 0)


try:
    main()
except Exception as e:   # a broken page can leave a selector missing: that is a failure, said plainly
    print("FAIL: the run stopped:", str(e).splitlines()[0])
    print("%d checks, %d failed before it stopped" % (count[0], len(fails)))
    sys.exit(1)
