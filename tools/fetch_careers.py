#!/usr/bin/env python3
"""Snapshot draft facts and team history for every Madden player into data/careers.json.

    python3 tools/fetch_careers.py                 # download, match, write; exit 0 when changed
    python3 tools/fetch_careers.py --source DIR    # read the nflverse .csv.gz files from DIR instead

Data: nflverse-data GitHub releases (https://github.com/nflverse/nflverse-data), licensed CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Draft picks there are courtesy of Pro Football
Reference. The attribution is written into the file and belongs on the page that shows it. The data
is filtered and reshaped here: matched to EA's player ids and collapsed into draft + team stints.

EA and nflverse share no id, so players are matched by name AND corroboration (age, college, team,
position, jersey, years pro). Anything doubtful is left out and listed in "missing". A fact that is
not known is an omitted key; "undrafted" needs positive evidence.

"teams" are regular-season and playoff rosters (active, inactive, injured reserve, suspended) from the
weekly rosters, which begin in 2002. Practice-squad stints and offseason-only signings are not listed,
except a practice squad that is the player's current club.

Exit codes (same as fetch_ratings.py): 0 changed, files written · 3 unchanged · 2 failed."""
import csv, datetime, gzip, json, os, re, shutil, sys, tempfile, time, unicodedata, urllib.error, urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "data")
BASE_URL = "https://github.com/nflverse/nflverse-data/releases/download"
HEADERS = {"User-Agent": "janafari-data"}
FIRST_WEEKLY = 2002

# Floors: a feed or result thinner than this is a broken download, not news.
MIN_PLAYERS_ROWS = 15000
MIN_DRAFT_ROWS = 9000
MIN_WEEKLY_ROWS = 10000          # a finished season
MIN_CURRENT_ROWS = 1000          # the running one (one week is already ~2,000)
MIN_MATCHED = 0.80               # share of EA players matched
MIN_TEAMS = 32                   # clubs in a finished season's rosters
MIN_KEEP = 0.95                  # of the previous file's draft / team counts

# nflverse and PFR codes -> this site's codes
CODES = {"ARZ": "ARI", "PHO": "ARI", "BLT": "BAL", "CLV": "CLE", "HST": "HOU", "LA": "LAR", "RAM": "LAR",
         "SL": "LAR", "STL": "LAR", "SD": "LAC", "SDG": "LAC", "OAK": "LV", "RAI": "LV", "LVR": "LV",
         "GNB": "GB", "KAN": "KC", "NOR": "NO", "NWE": "NE", "SFO": "SF", "TAM": "TB", "WAS": "WSH"}
SITE_CODES = set("ARI ATL BAL BUF CAR CHI CIN CLE DAL DEN DET GB HOU IND JAX KC LAC LAR LV MIA MIN NE NO "
                 "NYG NYJ PHI PIT SEA SF TB TEN WSH".split())
# the city of the time, when the franchise has since moved
LABELS = {"SL": "St. Louis Rams", "STL": "St. Louis Rams", "SD": "San Diego Chargers", "SDG": "San Diego Chargers",
          "OAK": "Oakland Raiders", "RAI": "Los Angeles Raiders", "PHO": "Phoenix Cardinals"}

# CUT / TRD / TRC / TRT / RET / NWT rows say a player has left (or never reported); DEV is the practice squad.
ON_ROSTER = {"ACT", "INA", "RES", "SUS", "PUP", "RSN", "RSR", "EXE", "E14", "E01"}
PRACTICE = "DEV"

NICKNAMES = [("mike", "michael"), ("matt", "matthew"), ("chris", "christopher"), ("josh", "joshua"),
             ("zach", "zachary", "zack"), ("alex", "alexander"), ("nick", "nicholas"), ("cam", "cameron"),
             ("will", "william", "bill", "billy"), ("rob", "robert", "bobby", "bob"), ("tony", "anthony"),
             ("dan", "daniel", "danny"), ("dave", "david"), ("joe", "joseph"), ("jon", "jonathan", "john", "johnny"),
             ("sam", "samuel"), ("ben", "benjamin"), ("andy", "andrew", "drew"), ("ken", "kenneth", "kenny"),
             ("greg", "gregory"), ("jeff", "jeffrey"), ("pat", "patrick"), ("tom", "thomas", "tommy"),
             ("jim", "james", "jimmy"), ("steve", "steven", "stephen"), ("gabe", "gabriel"), ("nate", "nathan", "nathaniel"),
             ("vince", "vincent"), ("trey", "tre"), ("jake", "jacob"), ("ed", "edward", "eddie"), ("marquise", "hollywood"),
             ("isaiah", "zay"), ("deandre", "dre"), ("mitch", "mitchell"), ("tim", "timothy"), ("ron", "ronald")]
NICK = {}
for _i, _g in enumerate(NICKNAMES):
    for _n in _g:
        NICK[_n] = _i

COLLEGES = {"ole miss": "mississippi", "pitt": "pittsburgh", "usc": "southern california", "ucf": "central florida",
            "lsu": "louisiana state", "byu": "brigham young", "smu": "southern methodist", "tcu": "texas christian",
            "miami fl": "miami", "nc state": "north carolina state", "uconn": "connecticut", "umass": "massachusetts",
            "cal": "california", "utsa": "texas san antonio", "utep": "texas el paso", "uab": "alabama birmingham",
            "unlv": "nevada las vegas"}

POS = {"QB": {"QB"}, "HB": {"RB"}, "FB": {"RB", "TE"}, "WR": {"WR"}, "TE": {"TE"},
       "LT": {"OL"}, "LG": {"OL"}, "C": {"OL"}, "RG": {"OL"}, "RT": {"OL"}, "DT": {"DL"},
       "LEDG": {"DL", "LB"}, "REDG": {"DL", "LB"}, "MIKE": {"LB", "DL"}, "WILL": {"LB", "DL", "DB"},
       "SAM": {"LB", "DL"}, "CB": {"DB"}, "FS": {"DB", "LB"}, "SS": {"DB", "LB"},
       "K": {"SPEC"}, "P": {"SPEC"}, "LS": {"SPEC", "OL", "TE", "LB"}}


class Thin(Exception):
    """A download or a result too thin or odd to trust."""


def plain(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[.'`]", "", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def name_parts(name):
    """'Kenneth Walker III' -> ('kenneth', 'walker'); A.J. and AJ, St. Brown and St Brown come out equal."""
    words = plain(name).split()
    while len(words) > 2 and words[-1] in ("jr", "sr", "ii", "iii", "iv", "v"):
        words.pop()
    if len(words) < 2:
        return ("", "".join(words))
    if len(words) > 2 and len(words[0]) == 1 and len(words[1]) == 1:
        words = [words[0] + words[1]] + words[2:]
    return (words[0], "".join(words[1:]))


def name_keys(first, last):
    keys = {first + "|" + last}
    if first in NICK:
        keys.add("#%d|%s" % (NICK[first], last))
    return keys


def college_keys(text):
    out = set()
    for part in (text or "").split(";"):
        c = plain(part)
        c = re.sub(r"(?<=\w) st$", " state", c)
        if c:
            out.add(COLLEGES.get(c, c))
    return out


def number(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def site_code(code):
    out = CODES.get(code, code)
    if out not in SITE_CODES:
        raise Thin("unknown team code %r" % code)
    return out


def read_csv(path, need):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        rows = csv.DictReader(fh)
        lost = [c for c in need if c not in (rows.fieldnames or [])]
        if lost:
            raise Thin("%s lost columns %s" % (os.path.basename(path), lost))
        for row in rows:
            yield row


def download(release, name, folder, optional=False):
    """Stream one release asset to folder; retried like fetch_ratings.get. None when optional and absent."""
    url = "%s/%s/%s" % (BASE_URL, release, name)
    path = os.path.join(folder, name)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=120) as r:
                with open(path, "wb") as fh:
                    shutil.copyfileobj(r, fh, 1 << 16)
            return path
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and optional:
                return None
            if attempt == 3:
                raise
        except Exception:
            if attempt == 3:
                raise
        time.sleep(3 * (attempt + 1))


def base_season(doc):
    """'Madden NFL 27' is the 2026 season: EA's age and yearsPro are counted from it."""
    found = re.search(r"(\d\d)\s*$", doc.get("game") or "")
    if not found:
        raise Thin("cannot tell the season from game %r" % doc.get("game"))
    return 2000 + int(found.group(1)) - 1


def load_ea(data_dir):
    with open(os.path.join(data_dir, "ratings.json")) as fh:
        ratings = json.load(fh)
    with open(os.path.join(data_dir, "free-agents.json")) as fh:
        free = json.load(fh)
    seen = {}
    for p in ratings["players"] + free["players"]:
        seen.setdefault(str(p["id"]), p)
    return base_season(ratings), seen


def load_candidates(files, base, everyone):
    """Recent players from players.csv, enriched with what the last two seasons' rosters call them."""
    cands, rows = {}, 0
    need = ("gsis_id", "display_name", "birth_date", "rookie_season", "last_season", "draft_pick")
    for r in read_csv(files["players"], need):
        rows += 1
        everyone.add(r["gsis_id"])
        rookie, last = number(r["rookie_season"]), number(r["last_season"])
        if not r["gsis_id"] or max(rookie or 0, last or 0) < base - 8:
            continue
        names = set()
        for n in (r.get("display_name"),
                  "%s %s" % (r.get("first_name", ""), r.get("last_name", "")),
                  "%s %s" % (r.get("common_first_name", ""), r.get("last_name", "")),
                  "%s %s" % (r.get("football_name", ""), r.get("last_name", ""))):
            first, lst = name_parts(n)
            if first and lst:
                names.add((first, lst))
        # a hyphenated surname is often printed with its first half only (Newman-Johnson -> Newman)
        if "-" in (r.get("last_name") or ""):
            names |= set((f, name_parts("x " + r["last_name"].split("-")[0])[1]) for f, _ in list(names))
        cands[r["gsis_id"]] = {
            "gsis": r["gsis_id"], "names": names, "born": r.get("birth_date") or "", "rookie": rookie,
            "college": college_keys(r.get("college_name")), "pos": r.get("position_group") or "",
            "jersey": {number(r.get("jersey_number"))}, "height": number(r.get("height")), "teams": set(),
            "pfr": r.get("pfr_id") or "", "dyear": number(r.get("draft_year")), "dround": number(r.get("draft_round")),
            "dpick": number(r.get("draft_pick")), "dteam": r.get("draft_team") or ""}
    if rows < MIN_PLAYERS_ROWS:
        raise Thin("players.csv has only %d rows" % rows)
    for season, path in sorted(files["weekly"].items()):
        if season < base - 1:
            continue
        for r in read_csv(path, ("gsis_id", "team", "full_name", "status")):
            c = cands.get(r["gsis_id"])
            if not c:
                continue
            for n in (r.get("full_name"), "%s %s" % (r.get("football_name", ""), r.get("last_name", ""))):
                first, lst = name_parts(n)
                if first and lst:
                    c["names"].add((first, lst))
            c["college"] |= college_keys(r.get("college"))
            c["jersey"].add(number(r.get("jersey_number")))
            if season >= base:
                c["teams"].add(CODES.get(r["team"], r["team"]))
    return cands


def age_on(born, base):
    try:
        b = datetime.date(*[int(x) for x in born.split("-")])
    except (ValueError, TypeError):
        return None
    return base - b.year - ((9, 1) < (b.month, b.day))


def score(p, c, base):
    """(points, corroborations) for an EA player against a candidate; None when something rules him out."""
    points, proof = 0, set()
    age, ea_age = age_on(c["born"], base), p.get("age")
    if age is not None and ea_age:
        gap = abs(age - ea_age)
        if gap > 2:
            return None
        if gap <= 1:
            points += 2 if gap == 0 else 1
            proof.add("age")
        else:
            points -= 1
    college = college_keys(p.get("college"))
    if college & c["college"]:
        points += 2
        proof.add("college")
    team = p.get("team")
    if team == "FA":
        team = p.get("lastTeam")
    if team in c["teams"]:
        points += 2
        proof.add("team")
    if c["pos"] in POS.get(p.get("pos"), ()):
        points += 1
    elif "college" not in proof:
        return None
    if p.get("jersey") is not None and p["jersey"] in c["jersey"]:
        points += 1
        proof.add("jersey")
    if p.get("yearsPro") is not None and c["rookie"]:
        gap = abs((base - c["rookie"]) - p["yearsPro"])
        if gap <= 1:
            points += 1
            proof.add("years")
        elif gap >= 4:
            points -= 2
    if p.get("height") and c["height"] and abs(p["height"] - c["height"]) <= 1:
        points += 1
    return points, proof


def acceptable(result):
    points, proof = result
    return points >= 5 and bool(proof & {"age", "college"}) and len(proof) >= 2


def match(ea, cands, base):
    """{ea id: gsis} and {ea id: reason}. Two plausible people, or two claimants for one, mean no match."""
    by_name, by_last = {}, {}
    for c in cands.values():
        for first, last in c["names"]:
            for key in name_keys(first, last):
                by_name.setdefault(key, set()).add(c["gsis"])
            by_last.setdefault(last, set()).add(c["gsis"])
    found, missing = {}, {}
    for pid, p in ea.items():
        first, last = name_parts(p.get("name"))
        ids = set()
        for key in name_keys(first, last):
            ids |= by_name.get(key, set())
        fallback = not ids
        if fallback:       # a first name we do not know ("JuJu"/"Julius"): same surname and much stronger proof
            ids = by_last.get(last, set())
        scored = []
        for g in sorted(ids):
            result = score(p, cands[g], base)
            if result and fallback:
                alike = any(f[:3] == first[:3] for f, l in cands[g]["names"] if l == last)
                if not ({"age", "college"} if alike else {"age", "college", "team", "jersey"}) <= result[1]:
                    result = None
            if result:
                scored.append((result[0], g, result[1]))
        scored.sort(key=lambda s: (-s[0], s[1]))
        if not scored or not acceptable((scored[0][0], scored[0][2])):
            missing[pid] = "no match"
        elif len(scored) > 1 and scored[0][0] - scored[1][0] < 3:
            missing[pid] = "ambiguous"
        else:
            found[pid] = (scored[0][1], scored[0][0])
    claims = {}
    for pid, (g, points) in found.items():
        claims.setdefault(g, []).append((points, pid))
    for g, who in claims.items():
        who.sort(reverse=True)
        keep = who[0][1] if len(who) == 1 or who[0][0] - who[1][0] >= 3 else None
        for _, pid in who:
            if pid != keep:
                del found[pid]
                missing[pid] = "ambiguous"
    return dict((pid, g) for pid, (g, _) in found.items()), missing


def same_man(row, c):
    """nflverse has the odd row carrying another player's id (and even his birth date): the surname must
    agree, or, for someone who changed surname, the start of the first name and the birth date together."""
    first, last = name_parts(row.get("full_name"))
    if last in set(l for _, l in c["names"]):
        return True
    return row.get("birth_date") == c["born"] != "" and first[:3] in set(f[:3] for f, _ in c["names"])


def load_history(files, wanted):
    """wanted = {gsis: candidate}. {gsis: {season: {week: {team code: on_roster}}}} for matched players, plus those rosters give a pick number."""
    history, numbered = {}, set()
    newest = max(files["weekly"])
    for season, path in sorted(files["weekly"].items()):
        rows, teams = 0, set()
        for r in read_csv(path, ("gsis_id", "team", "status", "week", "draft_number")):
            rows += 1
            teams.add(r["team"])
            g = r["gsis_id"]
            c = wanted.get(g)
            if not c or not same_man(r, c):
                continue
            if number(r["draft_number"]):
                numbered.add(g)
            status, week = r["status"], number(r["week"])
            if week is None or (status not in ON_ROSTER and status != PRACTICE):
                continue
            slot = history.setdefault(g, {}).setdefault(season, {}).setdefault(week, {})
            slot[r["team"]] = slot.get(r["team"], False) or status in ON_ROSTER
        floor = MIN_CURRENT_ROWS if season == newest else MIN_WEEKLY_ROWS
        if rows < floor:
            raise Thin("roster_weekly_%d has only %d rows" % (season, rows))
        if season < newest and len(teams) < MIN_TEAMS:
            raise Thin("roster_weekly_%d has only %d teams" % (season, len(teams)))
    return history, numbered


def stints(seasons, current_team, newest):
    """Chronological [{team, from, to, label?}]; None when two clubs in one week cannot be put in order."""
    weeks = []
    for season in sorted(seasons):
        for week in sorted(seasons[season]):
            weeks.append((season, week, seasons[season][week]))
    latest = weeks[-1] if weeks else None
    listed = []
    for season, week, slot in weeks:
        here = [t for t, on in slot.items() if on]
        # practice squad counts only when it is where he is now
        if not here and season == newest and current_team:
            last_on = max([w for w, s in seasons[season].items() if any(s.values())] or [0])
            here = [t for t in slot if CODES.get(t, t) == current_team and week > last_on
                    and latest[2].get(t) is not None]
        if here:
            listed.append((season, here))
    order = []                                             # (season, raw team), one per change
    for i, (season, here) in enumerate(listed):
        prev = order[-1][1] if order else None
        if len(here) > 1:
            later = next((h[0] for _, h in listed[i + 1:] if len(h) == 1), None)
            rest = [t for t in here if t not in (prev, later)]
            if len(rest) > 1 or (rest and prev not in here and later not in here):
                return None
            here = sorted(here, key=lambda t: 0 if t == prev else (2 if t == later else 1))
        for team in here:
            if not order or order[-1] != (season, team):
                order.append((season, team))
    out = []
    for season, raw in order:
        team, label = site_code(raw), LABELS.get(raw)
        last = out[-1] if out else None
        if last and last["team"] == team and last.get("label") == label and season - last["to"] <= 1:
            last["to"] = season
            continue
        item = {"team": team, "from": season, "to": season}
        if label:
            item["label"] = label
        out.append(item)
    return out


def load_drafts(files, everyone):
    by_gsis, by_pfr, by_name, rows, newest = {}, {}, {}, 0, 0
    for r in read_csv(files["draft_picks"], ("season", "round", "pick", "team", "gsis_id", "pfr_player_id", "pfr_player_name")):
        rows += 1
        year = number(r["season"])
        item = (year, number(r["round"]), number(r["pick"]), r["team"])
        newest = max(newest, year or 0)
        if r["gsis_id"] not in ("", "NA"):
            by_gsis[r["gsis_id"]] = item
        if r["pfr_player_id"] not in ("", "NA"):
            by_pfr[r["pfr_player_id"]] = item
        if r["gsis_id"] in everyone:       # the pick is a known person's, so no namesake can claim it
            continue
        first, last = name_parts(r["pfr_player_name"])
        for key in name_keys(first, last):
            by_name.setdefault(key, []).append(year)
    if rows < MIN_DRAFT_ROWS:
        raise Thin("draft_picks.csv has only %d rows" % rows)
    return by_gsis, by_pfr, by_name, newest


def draft_of(c, drafts, numbered):
    """{year, round, pick, team}, {"undrafted": True}, or None for unknown."""
    by_gsis, by_pfr, by_name, newest = drafts
    item = by_gsis.get(c["gsis"]) or (by_pfr.get(c["pfr"]) if c["pfr"] else None)
    if not item and c["dyear"] and c["dpick"]:
        item = (c["dyear"], c["dround"], c["dpick"], c["dteam"])
    if item:
        year, rnd, pick, team = item
        if not (year and rnd and pick and team):
            return None
        out = {"year": year, "round": rnd, "pick": pick, "team": site_code(team)}
        if team in LABELS:
            out["label"] = LABELS[team]
        return out
    rookie = c["rookie"]
    if not rookie or rookie > newest or c["dyear"] or c["dpick"] or c["gsis"] in numbered:
        return None
    for first, last in c["names"]:              # a namesake pick near his rookie year: perhaps him, so unknown
        for key in name_keys(first, last):
            if any(abs((y or 0) - rookie) <= 3 for y in by_name.get(key, ())):
                return None
    return {"undrafted": True}


def build(data_dir, files, today=None):
    base, ea = load_ea(data_dir)
    everyone = set()
    cands = load_candidates(files, base, everyone)
    found, missing = match(ea, cands, base)
    drafts = load_drafts(files, everyone)
    history, numbered = load_history(files, dict((g, cands[g]) for g in found.values()))
    newest = max(files["weekly"])
    players = {}
    for pid in sorted(found, key=int):
        c, p, entry = cands[found[pid]], ea[pid], {}
        draft = draft_of(c, drafts, numbered)
        if draft:
            entry["draft"] = draft
        # weekly rosters start in 2002; an older or unknown rookie would get a history with its start cut off
        if c["rookie"] and c["rookie"] >= FIRST_WEEKLY:
            teams = stints(history.get(c["gsis"], {}), p.get("team"), newest)
            if teams:
                entry["teams"] = teams
        if entry:
            players[pid] = entry
    if len(found) < len(ea) * MIN_MATCHED:
        raise Thin("matched only %d of %d players" % (len(found), len(ea)))
    return {
        "source": "nflverse-data",
        "sourceUrl": "https://github.com/nflverse/nflverse-data",
        "license": "CC BY 4.0",
        "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": "Draft and roster history from nflverse (CC BY 4.0), draft picks courtesy of "
                       "Pro Football Reference; filtered and reshaped.",
        "note": "teams = regular-season and playoff rosters since 2002; practice squads (except a current one) "
                "and offseason-only signings are not listed. A missing key means unknown.",
        "fetched": today or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "count": len(players),
        "missing": [{"id": pid, "name": ea[pid].get("name"), "reason": missing[pid]} for pid in sorted(missing, key=int)],
        "players": players,
    }


def totals(doc):
    values = doc.get("players", {}).values()
    return {"draft": sum(1 for v in values if "draft" in v), "teams": sum(1 for v in values if "teams" in v)}


def write_if_changed(doc, out):
    try:
        with open(out) as fh:
            old = json.load(fh)
    except Exception:
        old = None
    if old:
        if dict(old, fetched=None) == dict(doc, fetched=None):
            return 3
        before, after = totals(old), totals(doc)
        for key in before:
            if after[key] < before[key] * MIN_KEEP:
                raise Thin("%s facts fell from %d to %d" % (key, before[key], after[key]))
    with open(out + ".tmp", "w") as fh:
        json.dump(doc, fh, separators=(",", ":"), ensure_ascii=False)
    os.replace(out + ".tmp", out)
    return 0


def gather(folder, base, fetch):
    """Paths of the inputs: downloaded one at a time, or read from --source."""
    def get(release, name, optional=False):
        if fetch:
            return download(release, name, folder, optional)
        path = os.path.join(folder, name)
        return None if optional and not os.path.exists(path) else path

    files = {"players": get("players", "players.csv.gz"), "draft_picks": get("draft_picks", "draft_picks.csv.gz"), "weekly": {}}
    now = datetime.datetime.now(datetime.timezone.utc)
    running = max(base, now.year if now.month >= 9 else now.year - 1)
    for season in range(FIRST_WEEKLY, running + 1):
        # only a season newer than EA's game may not be published yet
        path = get("weekly_rosters", "roster_weekly_%d.csv.gz" % season, optional=season > base)
        if path:
            files["weekly"][season] = path
    return files


def main(argv, data_dir=DATA):
    source = argv[argv.index("--source") + 1] if "--source" in argv else None
    out = os.path.join(data_dir, "careers.json")
    base = load_ea(data_dir)[0]
    with tempfile.TemporaryDirectory() as tmp:
        doc = build(data_dir, gather(source or tmp, base, not source))
    rc = write_if_changed(doc, out)
    t = totals(doc)
    print("%s: %d players (%d with draft facts, %d with teams), %d unmatched"
          % ("unchanged" if rc == 3 else "wrote " + os.path.relpath(out), doc["count"], t["draft"], t["teams"], len(doc["missing"])))
    return rc


def run(argv, data_dir=DATA):
    try:
        return main(argv, data_dir)
    except Exception as exc:                      # a crash must look like a failure (2), never like "unchanged"
        print("careers fetch failed: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
