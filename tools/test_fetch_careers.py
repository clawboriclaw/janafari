#!/usr/bin/env python3
"""Draft and team history: what may be claimed about a player, and what must stay unknown. Offline.

Small made-up nflverse files are written to a temp folder and run through tools/fetch_careers.py.

    python3 tools/test_fetch_careers.py        # exit 0 = every check passed
"""
import csv, gzip, json, os, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_careers as F

fails = []


def ck(name, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + name + (("  " + str(extra)) if not cond and extra else ""))
    if not cond:
        fails.append(name)


# the floors are for real downloads; the fixtures are tiny
FLOORS = ("MIN_PLAYERS_ROWS", "MIN_DRAFT_ROWS", "MIN_WEEKLY_ROWS", "MIN_CURRENT_ROWS", "MIN_TEAMS")
for name in FLOORS:
    setattr(F, name, 0)
F.MIN_MATCHED = 0.5

PLAYER_COLS = ("gsis_id display_name first_name common_first_name football_name last_name birth_date college_name "
               "position_group jersey_number height rookie_season last_season pfr_id draft_year draft_round "
               "draft_pick draft_team").split()
DRAFT_COLS = "season round pick team gsis_id pfr_player_id pfr_player_name".split()
WEEK_COLS = "season team status full_name football_name last_name birth_date college jersey_number gsis_id week draft_number".split()

ea_players, nfl, picks, weeks, born, names = [], [], [], {}, {}, {}


def ea(pid, name, team, age, college="State", jersey=10, years=3, pos="WR"):
    ea_players.append({"id": pid, "name": name, "team": team, "age": age, "college": college,
                       "jersey": jersey, "yearsPro": years, "pos": pos, "height": 72})


def person(gsis, name, birth, college="State", jersey=10, rookie=2023, **extra):
    first, last = name.split(" ", 1)
    born[gsis], names[gsis] = birth, name
    row = {"gsis_id": gsis, "display_name": name, "first_name": first, "last_name": last, "birth_date": birth,
           "college_name": college, "position_group": "WR", "jersey_number": jersey, "height": 72,
           "rookie_season": rookie, "last_season": 2026}
    row.update(extra)
    nfl.append(row)


def on(gsis, season, team, week_numbers, status="ACT", full=None, number=""):
    for week in week_numbers:
        weeks.setdefault(season, []).append({
            "season": season, "team": team, "status": status, "week": week, "gsis_id": gsis,
            "full_name": full or names[gsis], "birth_date": born[gsis], "draft_number": number})


def pick(season, rnd, overall, team, gsis, name):
    picks.append({"season": season, "round": rnd, "pick": overall, "team": team, "gsis_id": gsis, "pfr_player_name": name})


# two men, one name: only corroboration may tell them apart
ea(1, "Sam Twin", "CIN", 25, "Ohio State", 11)
person("g-twin-a", "Sam Twin", "2001-03-01", "Ohio State", 11)
person("g-twin-b", "Sam Twin", "1997-03-01", "Ohio State", 80, rookie=2019)
on("g-twin-a", 2026, "CIN", [1, 2])
on("g-twin-b", 2026, "DAL", [1, 2])
pick(2023, 1, 5, "CIN", "g-twin-a", "Sam Twin")
pick(2019, 6, 190, "DAL", "g-twin-b", "Sam Twin")
# two men nothing separates: no match at all
ea(2, "Pat Same", "NYG", 25)
person("g-same-a", "Pat Same", "2001-03-01")
person("g-same-b", "Pat Same", "2001-03-01")
on("g-same-a", 2026, "NYG", [1])
on("g-same-b", 2026, "NYG", [1])
# one candidate by name, but nothing else about him fits
ea(3, "Lone Name", "SEA", 22, "Alabama", 3, 1)
person("g-lone", "Lone Name", "1990-01-01", "Iowa", 77, rookie=2012)
# undrafted, on positive evidence
ea(4, "Undra Fted", "DET", 25)
person("g-udfa", "Undra Fted", "2001-03-01")
on("g-udfa", 2026, "DET", [1])
# draft unknown: no pick linked to him, but the draft list has that name in his rookie year
ea(5, "Maybe Drafted", "DET", 25)
person("g-maybe", "Maybe Drafted", "2001-03-01")
on("g-maybe", 2026, "DET", [1])
pick(2023, 4, 120, "DET", "", "Maybe Drafted")
# draft unknown: nobody knows his rookie season
ea(6, "No Rookie", "DET", 25)
person("g-norook", "No Rookie", "2001-03-01", rookie="")
on("g-norook", 2026, "DET", [1])
# leaves and comes back; consecutive seasons merge
ea(7, "Come Back", "GB", 30, years=6)
person("g-back", "Come Back", "1996-03-01", rookie=2020)
on("g-back", 2020, "GB", [1, 2])
on("g-back", 2021, "GB", [1])
on("g-back", 2022, "CHI", [1])
on("g-back", 2023, "GB", [1])
on("g-back", 2024, "GB", [1])
# traded in mid season (file order is deliberately not week order), with a CUT row that is not a stint
ea(8, "Mid Trade", "NYJ", 27, years=2)
person("g-trade", "Mid Trade", "1999-03-01", rookie=2024)
on("g-trade", 2024, "NYJ", [9, 10])
on("g-trade", 2024, "LV", [1, 2, 3])
on("g-trade", 2024, "DEN", [4], status="CUT")
# relocations, for the stints and for the drafting club; practice squad is listed only if current
ea(9, "Move West", "DAL", 30, years=8)
person("g-move", "Move West", "1996-03-01", rookie=2018)
on("g-move", 2018, "OAK", [1])
on("g-move", 2019, "OAK", [1])
on("g-move", 2020, "LV", [1])
on("g-move", 2021, "LA", [1])
on("g-move", 2022, "MIA", [1], status="DEV")
on("g-move", 2026, "DAL", [1], status="DEV")
pick(2018, 2, 40, "OAK", "g-move", "Move West")
# nflverse sometimes files another man's row under a player's id
on("g-move", 2019, "NYG", [3], full="Someone Else")

tmp = tempfile.mkdtemp()
src, data = os.path.join(tmp, "src"), os.path.join(tmp, "data")
os.makedirs(src)
os.makedirs(data)


def write_csv(name, cols, rows):
    with gzip.open(os.path.join(src, name), "wt", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, cols, restval="")
        w.writeheader()
        w.writerows(rows)


write_csv("players.csv.gz", PLAYER_COLS, nfl)
write_csv("draft_picks.csv.gz", DRAFT_COLS, picks)
for season in range(2002, 2027):
    write_csv("roster_weekly_%d.csv.gz" % season, WEEK_COLS, weeks.get(season, []))
with open(os.path.join(data, "ratings.json"), "w") as fh:
    json.dump({"game": "Madden NFL 27", "players": ea_players}, fh)
with open(os.path.join(data, "free-agents.json"), "w") as fh:
    json.dump({"players": []}, fh)
out = os.path.join(data, "careers.json")


def go():
    return F.run(["--source", src], data)


def read():
    with open(out) as fh:
        return json.load(fh)


def spans(entry):
    return [(t["team"], t["from"], t["to"]) for t in entry.get("teams", [])]


def checks():
    """The claims about people; returns what was built. Also used to prove the checks can fail."""
    if os.path.exists(out):
        os.remove(out)
    ck("first run writes (0)", go() == 0)
    doc = read()
    p, missing = doc["players"], dict((m["id"], m["reason"]) for m in doc["missing"])
    print("who is who")
    ck("name collision settled by corroboration", p.get("1", {}).get("draft", {}).get("pick") == 5, p.get("1"))
    ck("inseparable namesakes are not matched", "2" not in p and missing.get("2") == "ambiguous", (p.get("2"), missing))
    ck("a name alone is not a match", "3" not in p and missing.get("3") == "no match", (p.get("3"), missing))
    print("draft")
    ck("undrafted", p["4"].get("draft") == {"undrafted": True}, p["4"])
    ck("an unlinked namesake pick leaves it unknown", "draft" not in p["5"], p["5"])
    ck("no rookie season leaves it unknown", "draft" not in p.get("6", {}), p.get("6"))
    ck("unknown rookie season gets no half history either", "teams" not in p.get("6", {}), p.get("6"))
    print("teams")
    ck("a return is a second stint, seasons merge", spans(p["7"]) == [("GB", 2020, 2021), ("CHI", 2022, 2022), ("GB", 2023, 2024)], spans(p["7"]))
    ck("mid-season trade in week order, CUT ignored", spans(p["8"]) == [("LV", 2024, 2024), ("NYJ", 2024, 2024)], spans(p["8"]))
    ck("relocation keeps the city of the time",
       [(t["team"], t.get("label"), t["from"], t["to"]) for t in p["9"]["teams"]][:3] ==
       [("LV", "Oakland Raiders", 2018, 2019), ("LV", None, 2020, 2020), ("LAR", None, 2021, 2021)], p["9"]["teams"])
    ck("drafting club: current code plus old name",
       p["9"]["draft"] == {"year": 2018, "round": 2, "pick": 40, "team": "LV", "label": "Oakland Raiders"}, p["9"]["draft"])
    ck("old practice squad left out, current one kept", [t[0] for t in spans(p["9"])][3:] == ["DAL"], spans(p["9"]))
    ck("another man's row under his id is ignored", "NYG" not in [t[0] for t in spans(p["9"])], spans(p["9"]))
    ck("licence recorded", doc["license"] == "CC BY 4.0" and "nflverse" in doc["attribution"])
    return doc


doc = checks()

print("running again")
before = open(out).read()
doc["fetched"] = "2000-01-01T00:00:00Z"
with open(out, "w") as fh:
    json.dump(doc, fh)
stale = open(out).read()
ck("only the date would differ: unchanged (3)", go() == 3)
ck("nothing rewritten", open(out).read() == stale)

print("bad input never replaces good data")
with open(out, "w") as fh:
    fh.write(before)
for floor, what in (("MIN_PLAYERS_ROWS", "players"), ("MIN_DRAFT_ROWS", "draft picks"), ("MIN_WEEKLY_ROWS", "rosters")):
    setattr(F, floor, 1000)
    ck("thin %s refused (2)" % what, go() == 2 and open(out).read() == before)
    setattr(F, floor, 0)
F.MIN_MATCHED = 0.99
ck("too few players matched: refused (2)", go() == 2 and open(out).read() == before)
F.MIN_MATCHED = 0.5
fat = read()
fat["players"].update(dict(("9%03d" % i, {"draft": {"undrafted": True}}) for i in range(50)))
with open(out, "w") as fh:
    json.dump(fat, fh)
kept = open(out).read()
ck("facts falling sharply: refused (2)", go() == 2 and open(out).read() == kept)
os.rename(os.path.join(src, "players.csv.gz"), os.path.join(src, "hidden"))
ck("a missing download is a failure (2), not unchanged", go() == 2)
os.rename(os.path.join(src, "hidden"), os.path.join(src, "players.csv.gz"))

print("the checks can fail: break the logic on purpose (FAIL lines below are expected)")
real = list(fails)
for label, attr, broken, expect in (
        ("undrafted whenever the draft is missing", "draft_of", lambda *a: {"undrafted": True},
         "an unlinked namesake pick leaves it unknown"),
        ("first namesake wins", "match", lambda people, cands, base: (
            {str(k): next(g for g, c in sorted(cands.items()) if F.name_parts(v["name"]) in c["names"])
             for k, v in people.items()}, {}), "inseparable namesakes are not matched"),
        ("another man's rows accepted", "same_man", lambda row, c: True, "another man's row under his id is ignored")):
    good = getattr(F, attr)
    setattr(F, attr, broken)
    del fails[:]
    print(" broken: " + label)
    checks()
    caught = expect in fails
    setattr(F, attr, good)
    del fails[:]
    fails.extend(real)
    ck("caught: " + label, caught)
    real = list(fails)

print(("\nFAILED: " + ", ".join(fails)) if fails else "\nall checks passed")
sys.exit(1 if fails else 0)
