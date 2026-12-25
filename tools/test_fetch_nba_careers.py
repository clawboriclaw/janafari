#!/usr/bin/env python3
"""Offline tests for fetch_nba_careers.py: small made-up articles, no network.

    python3 tools/test_fetch_nba_careers.py
"""
import copy, datetime, json, os, sys, tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_nba_careers as f

TODAY = datetime.date(2026, 12, 24)
failed = []


def ok(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        failed.append(name)


def article(born="2000|1|1", draft=(), stints=(), rows=(), category="", height=("6", "6")):
    """stints: [(years field, team field)]; rows: [(season, franchise)]."""
    lines = ["{{Infobox basketball biography", "| name = X", "| height_ft = " + height[0], "| height_in = " + height[1],
             "| birth_date = {{birth date and age|%s}}" % born]
    lines += ["| %s = %s" % kv for kv in draft]
    for n, (years, team) in enumerate(stints, 1):
        lines += ["| years%d = %s" % (n, years), "| team%d = %s" % (n, team)]
    lines += ["}}", "Prose.", "{{NBA player statistics start}}"]
    for y, team in rows:
        lines += ["|-", "| {{nbay|%d}}" % y, "| [[%d–%02d %s season|X]]" % (y, (y + 1) % 100, team), "| 10"]
    lines += ["{{s-end}}"]
    if category:
        lines.append("[[Category:%s]]" % category)
    return "\n".join(lines)


def S(y):
    return "{{nbay|%d|start}}" % y


def E(y):
    return "{{nbay|%d|end}}" % y


def T(name):
    return "[[%s]]" % name


def teams(text):
    t = f.parse_teams(f.infobox(text), f.season_rows(text), 2026)
    return t and [(s["team"], s["from"], s["to"]) for s in t]


def draft(text):
    return f.parse_draft(f.infobox(text), text, 2026)


# ---------- draft ----------
picked = [("draft_year", "2018"), ("draft_round", "1"), ("draft_pick", "3"), ("draft_team", T("Atlanta Hawks"))]
ok("drafted: team is the one that picked him",
   draft(article(draft=picked, stints=[(S(2018) + "–present", T("Dallas Mavericks"))]))
   == {"year": 2018, "round": 1, "pick": 3, "team": "ATL"})
ok("undrafted needs the article to say so",
   draft(article(draft=[("draft_year", "2016")], category="Undrafted NBA players")) == {"undrafted": True})
ok("undrafted in prose about that draft counts",
   draft(article(draft=[("draft_year", "2016")]) + "\nHe went undrafted in the [[2016 NBA draft]].") == {"undrafted": True})
ok("a missing pick is unknown, never undrafted", draft(article(draft=[("draft_year", "2016")])) is None)
ok("no draft fields at all is unknown", draft(article()) is None)
ok("impossible pick is unknown", draft(article(draft=[("draft_year", "2018"), ("draft_round", "1"), ("draft_pick", "45"),
                                                     ("draft_team", T("Atlanta Hawks"))])) is None)

# ---------- teams ----------
ok("return stint stays two stints", teams(article(
    stints=[(S(2003) + "–" + E(2009), T("Cleveland Cavaliers")), (S(2010) + "–" + E(2013), T("Miami Heat")),
            (S(2014) + "–present", T("Cleveland Cavaliers"))],
    rows=[(2003, "Cleveland Cavaliers"), (2010, "Miami Heat"), (2014, "Cleveland Cavaliers")]))
   == [("CLE", 2003, 2009), ("MIA", 2010, 2013), ("CLE", 2014, 2026)])
trade = article(stints=[(S(2022) + "–" + E(2023), T("Toronto Raptors")), (E(2023) + "–present", T("Indiana Pacers"))],
                rows=[(2022, "Toronto Raptors"), (2023, "Toronto Raptors"), (2023, "Indiana Pacers"), (2024, "Indiana Pacers")])
ok("mid-season trade shows both teams in order", teams(trade) == [("TOR", 2022, 2023), ("IND", 2023, 2026)])
ok("table order contradicting the infobox is unknown", teams(article(
    stints=[(S(2023) + "–" + E(2023), T("Toronto Raptors")), (E(2023) + "–present", T("Indiana Pacers"))],
    rows=[(2023, "Indiana Pacers"), (2023, "Toronto Raptors")])) is None)
ok("a mid-season move labelled 'start' is dated by the table", teams(article(
    stints=[(S(2016) + "–" + S(2019), T("Dallas Mavericks")), (S(2019) + "–present", T("Sacramento Kings"))],
    rows=[(2016, "Dallas Mavericks"), (2017, "Dallas Mavericks"), (2018, "Dallas Mavericks"), (2018, "Sacramento Kings"),
          (2019, "Sacramento Kings")])) == [("DAL", 2016, 2018), ("SAC", 2018, 2026)])
ok("a season belongs to the return, not the stint before", teams(article(
    stints=[(S(2020) + "–" + S(2022), T("Golden State Warriors")), ("{{nbay|2022|full=y}}", T("Portland Trail Blazers")),
            (E(2022) + "–present", T("Golden State Warriors"))],
    rows=[(2020, "Golden State Warriors"), (2021, "Golden State Warriors"), (2022, "Portland Trail Blazers"),
          (2022, "Golden State Warriors")])) == [("GSW", 2020, 2021), ("POR", 2022, 2022), ("GSW", 2022, 2026)])
ok("G League, loans and foreign clubs are left out; same-team stints merge", teams(article(
    stints=[("2015–2018", T("Real Madrid Baloncesto|Real Madrid")), (S(2018), T("Los Angeles Lakers")),
            ("2019", "→[[South Bay Lakers]]"), (S(2019) + "–present", "Los Angeles Lakers")]))
   == [("LAL", 2018, 2026)])
ok("a season the infobox cannot explain means unknown", teams(article(
    stints=[(S(2020) + "–present", T("Utah Jazz"))], rows=[(2018, "Miami Heat"), (2020, "Utah Jazz")])) is None)
ok("no NBA stint is unknown, not empty", teams(article(stints=[("2020–present", T("ASVEL Basket"))])) is None)

moved = article(draft=[("draft_year", "2007"), ("draft_round", "1"), ("draft_pick", "2"), ("draft_team", T("Seattle SuperSonics"))],
                stints=[(S(2007) + "–" + E(2008), "[[Oklahoma City Thunder|Seattle SuperSonics]]"),
                        (S(2009) + "–present", T("New Jersey Nets"))])
got = f.parse_teams(f.infobox(moved), [], 2026)
ok("relocation: current code plus the name of the time",
   got[0] == {"team": "OKC", "from": 2007, "to": 2008, "label": "Seattle SuperSonics"}
   and got[1]["team"] == "BKN" and got[1]["label"] == "New Jersey Nets"
   and draft(moved)["team"] == "OKC" and draft(moved)["label"] == "Seattle SuperSonics")

# ---------- matching ----------
def player(pid, name, age=26, team="UTA", avatar=None, height=78):
    return {"id": pid, "name": name, "age": age, "team": team, "avatar": avatar, "height": height, "college": "Duke"}


def pages_from(store):
    return lambda titles: {t: (t, store[t]) for t in titles if t in store}


def matched(p, index, store):
    return f.match([p], {}, index, pages_from(store), 2026, TODAY)


jazz = [(S(2022) + "–present", T("Utah Jazz"))]
store = {"Chris Smith": article(born="1970|1|1", stints=jazz), "Chris Smith (basketball)": article(born="2000|3|1", stints=jazz)}
index = [("1", "Chris Smith"), ("2", "Chris Smith (basketball)")]
p = player("chris-smith", "Chris Smith")
ok("name collision: age picks the right man", matched(p, index, store)["chris-smith"][0] == "Chris Smith (basketball)")
ok("name collision: two equally good is no match",
   matched(p, index, dict(store, **{"Chris Smith": store["Chris Smith (basketball)"]})) == {})
ok("same name, wrong age is no match", matched(p, [], {"Chris Smith": store["Chris Smith"]}) == {})
ok("the NBA id decides between namesakes", matched(
    player("chris-smith", "Chris Smith", avatar="https://cdn.nba.com/headshots/nba/latest/260x190/2.png"),
    index, dict(store, **{"Chris Smith": store["Chris Smith (basketball)"]}))["chris-smith"][0] == "Chris Smith (basketball)")

bare_sheet = dict(player("chris-smith", "Chris Smith", age=None), college=None)
again = lambda who, title: f.match([who], {}, [], pages_from(store), 2026, TODAY, {"chris-smith": title})
ok("a page 2K emptied is no match by itself", matched(bare_sheet, index, store) == {})
ok("a page 2K emptied keeps the article matched before",
   again(bare_sheet, "Chris Smith (basketball)")["chris-smith"][0] == "Chris Smith (basketball)")
ok("a remembered article that contradicts the age is dropped",
   again(player("chris-smith", "Chris Smith", team="BOS", height=70), "Chris Smith") == {})

# ---------- a whole run: exit codes and the thin-data guard ----------
class Fake:
    def __init__(self, store):
        self.store = store

    def index(self):
        return []

    def pages(self, titles):
        return pages_from(self.store)(titles)


names = ["Player Number%d" % i for i in range(420)]
full = {n: article(born="2000|3|1", draft=picked, stints=jazz) for n in names}
with tempfile.TemporaryDirectory() as d:
    out = os.path.join(d, "careers.json")
    json.dump({"players": [player("p%d" % i, n) for i, n in enumerate(names)]}, open(os.path.join(d, "ratings.json"), "w"))
    json.dump({"players": []}, open(os.path.join(d, "free-agents.json"), "w"))
    run = lambda store: f.run([], web=Fake(store), data=d, out=out, today=TODAY)
    ok("first run writes and returns 0", run(full) == 0)
    before = open(out).read()
    stamped = json.loads(before)
    stamped["fetched"] = "2000-01-01T00:00:00Z"
    json.dump(stamped, open(out, "w"))
    ok("unchanged returns 3 even though the clock moved", run(full) == 3 and json.load(open(out)) == stamped)

    def refused(store):
        try:
            run(store)
        except RuntimeError:
            return json.load(open(out)) == stamped
        return False

    thin = [dict(player("p%d" % i, n), **({"age": None, "college": None} if i < 5 else {})) for i, n in enumerate(names)]
    json.dump({"players": thin}, open(os.path.join(d, "ratings.json"), "w"))
    ok("a run keeps the players whose 2K page went empty", run(full) == 3 and json.load(open(out)) == stamped)
    ok("thin feed is refused and the good file kept", refused({n: full[n] for n in names[:100]}))
    bare = article(born="2000|3|1", stints=jazz)
    ok("losing many drafts at once is refused", refused(dict(full, **{n: bare for n in names[:60]})))

print("%d failed" % len(failed))
sys.exit(1 if failed else 0)
