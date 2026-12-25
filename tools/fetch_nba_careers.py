#!/usr/bin/env python3
"""Snapshot each NBA player's draft and team history into data/nba/careers.json.

Sources (both allow automated access through these APIs; stdlib only, no browser):
    Wikidata query service   NBA.com player id (property P3647) -> English Wikipedia article. CC0.
    Wikipedia Action API     the article's infobox (draft, teams in order), its NBA regular-season
                             tables (which seasons) and its "Undrafted NBA players" category.
                             Text is CC BY-SA 4.0; each entry keeps the article title in "wiki".
One SPARQL query plus about 20 batched article requests, one at a time, 3 seconds apart (Wikipedia asks to wait now and then: Retry-After is obeyed), so every
run simply reads everyone again. The User-Agent is generic on purpose (no names or addresses).

    python3 tools/fetch_nba_careers.py             # fetch and write
    python3 tools/fetch_nba_careers.py --check     # fetch, print coverage, write nothing
    python3 tools/fetch_nba_careers.py --cache DIR # keep raw responses in DIR (development only)

Exit codes match fetch_nba_ratings.py:
    0  changed, file written        3  unchanged, nothing written
    2  the fetch or a sanity check failed (any exception lands here too, never on 1)

How to read the file:
    from/to are the year a season STARTS (2025-26 -> 2025).
    draft.team is the franchise that made the pick. "tradedTo" is never written: the source's
    infobox does not say it, and it is not inferred.
    team codes are this site's codes; "label" is the franchise's name at the time, when different.
    A missing "draft" or "teams" key means unknown. {"undrafted": true} is only written when the
    article says so itself.
    "missing" lists players with no unambiguous article.
    "teamMismatch" lists players whose latest team here differs from their team in ratings.json.
"""
import datetime, hashlib, json, os, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "nba")
OUT = os.path.join(DATA, "careers.json")
UA = "JanafariCareers/1.0 (static ratings site; Python urllib)"
WIKI_API = "https://en.wikipedia.org/w/api.php"
SPARQL = "https://query.wikidata.org/sparql"

TEAMS = {
    "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN", "Charlotte Hornets": "CHA",
    "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE", "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN",
    "Detroit Pistons": "DET", "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
    "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL", "Memphis Grizzlies": "MEM", "Miami Heat": "MIA",
    "Milwaukee Bucks": "MIL", "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NOP",
    "New York Knicks": "NYK", "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI",
    "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC", "San Antonio Spurs": "SAS",
    "Toronto Raptors": "TOR", "Utah Jazz": "UTA", "Washington Wizards": "WAS",
}
OLD_NAMES = {
    "Seattle SuperSonics": "OKC", "New Jersey Nets": "BKN", "Charlotte Bobcats": "CHA",
    "New Orleans Hornets": "NOP", "New Orleans/Oklahoma City Hornets": "NOP",
    "Vancouver Grizzlies": "MEM", "Washington Bullets": "WAS",
}
NAMES = dict(TEAMS, **OLD_NAMES)


# ---------- wikitext ----------

def strip_noise(text):
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref[^>/]*/>", "", text)
    return re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.S)


def infobox(text):
    """Top-level parameters of the basketball biography infobox, or None."""
    m = re.search(r"\{\{\s*Infobox[ _](?:basketball biography|NBA biography)", text, re.I)
    if not m:
        return None
    depth, i, parts, cur = 0, m.start(), [], []
    while i < len(text):
        two = text[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
        elif two in ("}}", "]]"):
            depth -= 1
            if depth == 0:
                break
        elif text[i] == "|" and depth == 1:
            parts.append("".join(cur))
            cur = []
            i += 1
            continue
        step = 2 if two in ("{{", "[[", "}}", "]]") else 1
        cur.append(text[i:i + step])
        i += step
    parts.append("".join(cur))
    out = {}
    for p in parts[1:]:
        k, eq, v = p.partition("=")
        if eq:
            out[k.strip().lower()] = v.strip()
    return out


def team_names(value):
    """Every NBA franchise name in a team field, as displayed. G League and foreign clubs give none."""
    found = []
    value = value.replace("&nbsp;", " ")
    links = re.findall(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]", value)
    for target, shown in links:
        for n in ((shown or target).strip(), target.strip()):
            if n in NAMES:
                found.append(n)
                break
    if not links:
        plain = re.sub(r"\{\{[^}]*\}\}|<[^>]*>|\([^)]*\)|[→'†*]", "", value).strip()
        if plain in NAMES:
            found.append(plain)
    return found


def year_tokens(value):
    """[(calendar year shown, kind)] with kind start / end / full / plain / present."""
    pattern = r"\{\{\s*(?:nbay|NBA Year)\s*\|\s*(\d{4})([^}]*)\}\}|\[\[[^\]|]*\|\s*(\d{4})[^\]]*\]\]|(\d{4})|([Pp]resent)"
    out = []
    for m in re.finditer(pattern, value):
        if m.group(1):
            y, args = int(m.group(1)), m.group(2).replace(" ", "")
            if "full=y" in args:
                out.append((y, "full"))
            elif "|end" in args:
                out.append((y + 1, "end"))
            elif "|start" in args:
                out.append((y, "start"))
            else:
                out.append((y, "plain"))
        elif m.group(5):
            out.append((None, "present"))
        else:
            out.append((int(m.group(3) or m.group(4)), "plain"))
    return out


def season_rows(text):
    """[(team code, season start year)] from the article's NBA statistics tables, in table order."""
    rows = {}
    for block in re.findall(r"\{\{\s*NBA player statistics start.*?(?:\{\{\s*s-end|\n\|\})", text, flags=re.S | re.I):
        for y, name in re.findall(r"\[\[(\d{4})[–-]\d{2,4} ([^\]|]+?) season[\]|]", block):
            if name in NAMES:
                rows[(NAMES[name], int(y))] = None
    return list(rows)


def parse_teams(box, rows, season):
    """Chronological stints, or None when anything about them cannot be established."""
    entries = []
    numbers = sorted(int(k[4:]) for k in box if re.match(r"team\d+$", k))
    for n in numbers:
        names = team_names(box["team%d" % n])
        if not names:
            continue
        codes = {NAMES[x] for x in names}
        years = box.get("years%d" % n, "")
        tokens = year_tokens(years)
        if len(codes) != 1 or not tokens:
            return None
        span = re.search(r"[–—-]|&ndash;|\{\{\s*ndash", years)
        if len(tokens) == 1:
            first = last = tokens[0]
            if span and tokens[0][1] != "full":     # "2024–" with nothing after it
                last = (None, "present")
        else:
            first, last = tokens[0], tokens[-1]
        if first[1] == "present":
            return None
        label = names[0] if len(names) == 1 and names[0] in OLD_NAMES else None
        entries.append({"team": codes.pop(), "first": first, "last": last, "label": label})
    if not entries:
        return None
    stints, claimed = [], set()
    for i, e in enumerate(entries):
        code = e["team"]
        year, kind = e["first"]
        # A table row for the season before the year shown means he was traded in during it.
        if (code, year - 1) in rows and (code, year - 1) not in claimed:
            start = year - 1
        elif kind == "end":     # "end of X" is also written for summer signings
            start = year if (code, year) in rows else year - 1
        else:
            start = year
        year, kind = e["last"]
        if kind == "present":
            end = max(season, start)
        elif kind == "full":
            end = year
        else:
            # This season's row belongs to a later return to the same club, not to this stint.
            taken = any(x["team"] == code and x["first"][0] - (x["first"][1] in ("end", "plain")) <= year
                        for x in entries[i + 1:])
            end = year if (code, year) in rows and not taken else year - 1
        end = max(end, start)
        claimed |= {(code, y) for y in range(start, end + 1)}
        stint = {"team": code, "from": start, "to": end}
        if e["label"]:
            stint["label"] = e["label"]
        prev = stints[-1] if stints else None
        if prev and prev["team"] == code and start <= prev["to"] + 1:
            prev["to"] = max(prev["to"], end)
        else:
            stints.append(stint)
    # The tables show him playing one more season than a stale years field says, before his next club.
    for i, s in enumerate(stints):
        after = stints[i + 1]["from"] if i + 1 < len(stints) else season
        while (s["team"], s["to"] + 1) in rows and s["to"] + 1 <= after \
                and not any(x["team"] == s["team"] and x["from"] <= s["to"] + 1 for x in stints[i + 1:]):
            s["to"] += 1
    # A season in the stats table that no stint explains means the infobox is incomplete or misread.
    for code, year in rows:
        if not any(s["team"] == code and s["from"] <= year <= s["to"] for s in stints):
            return None
    # Two clubs in one season: the table lists them in order, and the stints must not contradict it.
    for (a, year), (b, other) in zip(rows, rows[1:]):
        if year == other and a != b:
            first, second = ([n for n, s in enumerate(stints) if s["team"] == c and s["from"] <= year <= s["to"]]
                             for c in (a, b))
            if min(first) >= max(second):
                return None
    if any(b["from"] < a["from"] or b["from"] < a["to"] for a, b in zip(stints, stints[1:])):
        return None
    return stints


def parse_draft(box, text, season):
    year, rnd, pick = (re.match(r"\s*(\d+)", box.get(k, "")) for k in ("draft_year", "draft_round", "draft_pick"))
    names = team_names(box.get("draft_team", ""))
    said_undrafted = bool(re.search(r"\[\[Category:\s*Undrafted (?:National Basketball Association|NBA) players", text)) \
        or any(re.search("undrafted", box.get(k, ""), re.I) for k in ("draft_round", "draft_pick", "draft_team"))
    if not said_undrafted and year:     # or the prose says so about this very draft
        said_undrafted = bool(re.search(r"undrafted(?:\]\])? in the \[\[%s NBA [Dd]raft" % year.group(1), text))
    if said_undrafted:
        return None if (pick or names) else {"undrafted": True}
    if not (year and rnd and pick and names):
        return None
    year, rnd, pick = int(year.group(1)), int(rnd.group(1)), int(pick.group(1))
    if not (1990 <= year <= season + 1 and rnd in (1, 2) and 1 <= pick <= 60 and (pick <= 30 if rnd == 1 else pick >= 28)):
        return None
    out = {"year": year, "round": rnd, "pick": pick, "team": NAMES[names[0]]}
    if names[0] in OLD_NAMES:
        out["label"] = names[0]
    return out


# ---------- matching ----------

def norm(name):
    name = re.sub(r"\s*\([^)]*\)$", "", name)
    name = unicodedata.normalize("NFKD", name.replace("đ", "dj").replace("Đ", "Dj"))
    name = "".join(c for c in name if not unicodedata.combining(c)).lower()
    words = re.sub(r"[^a-z0-9 ]", "", name.replace("-", " ")).split()
    if len(words) > 2 and words[-1] in ("jr", "sr", "ii", "iii", "iv", "v"):
        words.pop()
    return "".join(words)


def nba_id(player, photos):
    for url in (player.get("avatar"), photos.get(player["id"])):
        m = re.search(r"cdn\.nba\.com/headshots/.*/(\d+)\.png", url or "")
        if m:
            return m.group(1)
    return None


def evidence(player, box, text, today):
    """(age agrees, number of other facts that agree). None when the article states no comparison."""
    age = None
    date = box.get("birth_date", "")
    named = [re.search(r"\|\s*%s\s*=\s*(\d+)" % k, date) for k in ("year", "month", "day")]
    m = re.search(r"\{\{\s*(?:birth date and age|bda)\s*\|(?:\s*[a-z]+\s*=\s*\w+\s*\|)*\s*(\d{4})\s*\|\s*(\d+)\s*\|\s*(\d+)",
                  date, re.I) or (all(named) and re.match("(.*) (.*) (.*)", " ".join(x.group(1) for x in named)))
    if m and player.get("age"):
        born = tuple(int(x) for x in m.groups())
        real = today.year - born[0] - ((today.month, today.day) < born[1:])
        age = abs(real - player["age"]) <= 1
    other = 0
    ft, inch = (re.match(r"\s*(\d+)", box.get(k, "")) for k in ("height_ft", "height_in"))
    metres, cm = (re.match(r"\s*([\d.]+)", box.get(k, "")) for k in ("height_m", "height_cm"))
    inches = int(ft.group(1)) * 12 + (int(inch.group(1)) if inch else 0) if ft else \
        float(metres.group(1)) / 0.0254 if metres else float(cm.group(1)) / 2.54 if cm else None
    if inches and player.get("height"):
        other += abs(inches - player["height"]) <= 2
    college = norm(re.sub(r"\([^)]*\)", "", player.get("college") or ""))
    other += bool(len(college) > 3 and college in norm(box.get("college", "").replace("|", " ")))
    codes = {NAMES[n] for k, v in box.items() if re.match(r"team\d+$", k) for n in team_names(v)}
    other += player.get("team") in codes
    return age, other


def guesses(player, season):
    name, born = player["name"], (season - player["age"]) if player.get("age") else None
    out = [name, name + " (basketball)"]
    if born:
        out += ["%s (basketball, born %d)" % (name, y) for y in (born - 1, born, born + 1)]
    if re.search(r" (Jr\.|Sr\.|II|III|IV)$", name):
        out.append(name.rsplit(" ", 1)[0])
    else:
        out.append(name + " Jr.")
    return out


def match(players, photos, index, get_pages, season, today, known=None):
    """id -> (article title, wikitext). index is [(nba id, title)] from Wikidata; known is {id: title} from the last run."""
    known = known or {}
    by_id, by_name = {}, {}
    for pid, title in index:
        by_id.setdefault(pid, set()).add(title)
        by_name.setdefault(norm(title), set()).add(title)
    found = {}

    def attempt(todo, titles_for, need_id):
        wanted = {p["id"]: titles_for(p) for p in todo}
        pages = get_pages(sorted({t for ts in wanted.values() for t in ts}))
        for p in todo:
            good = {}
            for t in wanted[p["id"]]:
                if t not in pages:
                    continue
                title, text = pages[t]
                text = strip_noise(text)
                box = infobox(text)
                if box is None:
                    continue
                age, other = evidence(p, box, text, today)
                if need_id:    # the id already identifies him; only refuse a clear contradiction
                    ok = age is not False or other >= 2
                else:
                    # A missing or wrong age in the ratings needs college, height and team all to agree.
                    ok = (age is True and other >= 1) or other >= 3
                if ok:
                    good[title] = text
            if len(good) == 1:
                found[p["id"]] = good.popitem()

    ids = {p["id"]: nba_id(p, photos) for p in players}
    attempt([p for p in players if ids[p["id"]] in by_id], lambda p: sorted(by_id[ids[p["id"]]]), True)
    # 2K sometimes empties the page of a player who just moved (no age, no college), which leaves too little to
    # match on. The article he was matched to before still stands unless it now contradicts what 2K does say.
    attempt([p for p in players if p["id"] not in found and p["id"] in known], lambda p: [known[p["id"]]], True)
    attempt([p for p in players if p["id"] not in found],
            lambda p: sorted(by_name.get(norm(p["name"]), set()) | set(guesses(p, season))), False)
    # One article can only be one player.
    titles = [t for t, _ in found.values()]
    return {k: v for k, v in found.items() if titles.count(v[0]) == 1}


def build(players, photos, index, get_pages, today, fetched, known=None):
    season = today.year if today.month >= 10 else today.year - 1
    found = match(players, photos, index, get_pages, season, today, known)
    out, missing, mismatch = {}, [], []
    for p in players:
        pid = p["id"]
        if pid not in found:
            missing.append(pid)
            continue
        title, text = found[pid]
        box = infobox(text)
        entry = {"wiki": title}
        draft = parse_draft(box, text, season)
        if draft:
            entry["draft"] = draft
        teams = parse_teams(box, season_rows(text), season)
        if teams:
            entry["teams"] = teams
            if p.get("team") not in (None, "FA", teams[-1]["team"]):
                mismatch.append(pid)
        out[pid] = entry
    return {
        "source": "Wikipedia and Wikidata",
        "sourceUrl": "https://en.wikipedia.org/",
        "license": "Wikipedia text CC BY-SA 4.0 (article title per player in \"wiki\"); Wikidata CC0",
        "seasonYear": "start",
        "fetched": fetched,
        "count": len(out),
        "missing": sorted(missing),
        "teamMismatch": sorted(mismatch),
        "players": out,
    }


def check(new, old, total):
    """Refuse to replace good data with a thin result."""
    have = {k: sum(k in e for e in new["players"].values()) for k in ("draft", "teams")}
    if total < 400:
        raise RuntimeError("only %d players in the ratings files" % total)
    if new["count"] < 0.85 * total or have["draft"] < 0.75 * total or have["teams"] < 0.75 * total:
        raise RuntimeError("thin result: %d matched, %d drafts, %d histories of %d players"
                           % (new["count"], have["draft"], have["teams"], total))
    if old:
        current = set(new["players"]) | set(new["missing"])
        for k in ("draft", "teams"):
            before = [i for i, e in old.get("players", {}).items() if k in e and i in current]
            lost = [i for i in before if k not in new["players"].get(i, {})]
            if len(lost) > max(10, 0.05 * len(before)):
                raise RuntimeError("%d players would lose their %s (e.g. %s)" % (len(lost), k, ", ".join(lost[:5])))


def changed(new, old):
    strip = lambda d: {k: v for k, v in (d or {}).items() if k != "fetched"}
    return strip(new) != strip(old)


# ---------- network ----------

class Web:
    def __init__(self, cache=None):
        self.cache, self.last, self.requests = cache, 0.0, 0

    def get(self, url, data):
        body = urllib.parse.urlencode(data).encode()
        path = None
        if self.cache:
            os.makedirs(self.cache, exist_ok=True)
            path = os.path.join(self.cache, hashlib.sha1(url.encode() + body).hexdigest() + ".json")
            if os.path.exists(path):
                with open(path) as f:
                    return json.load(f)
        req = urllib.request.Request(url, data=body, headers={"User-Agent": UA, "Accept": "application/json"})
        for attempt in range(8):
            time.sleep(max(0.0, self.last + 3.0 - time.time()))
            self.last = time.time()
            self.requests += 1
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    out = json.load(r)
                if "error" in out:
                    raise RuntimeError("API error: %s" % out["error"].get("code"))
                break
            except (urllib.error.URLError, OSError, ValueError, RuntimeError) as e:
                code = getattr(e, "code", None)
                if attempt == 7 or (isinstance(code, int) and code not in (429, 500, 502, 503, 504)):
                    raise
                wait = getattr(e, "headers", None) and e.headers.get("Retry-After")
                print("retrying after %s (Retry-After: %s)" % (code or type(e).__name__, wait), file=sys.stderr)
                time.sleep(min(120, int(wait)) if str(wait).isdigit() else min(120, 5 * 2 ** attempt))
        if path:
            with open(path, "w") as f:
                json.dump(out, f)
        return out

    def index(self):
        query = ("SELECT ?id ?t WHERE { ?p wdt:P3647 ?id . ?a schema:about ?p ; "
                 "schema:isPartOf <https://en.wikipedia.org/> ; schema:name ?t . }")
        rows = self.get(SPARQL, {"query": query, "format": "json"})["results"]["bindings"]
        if len(rows) < 3000:
            raise RuntimeError("Wikidata returned only %d NBA ids" % len(rows))
        return [(r["id"]["value"], r["t"]["value"]) for r in rows]

    def pages(self, titles):
        """requested title -> (final title, wikitext), following redirects. Unknown titles are absent."""
        out = {}
        for i in range(0, len(titles), 40):
            chunk = titles[i:i + 40]
            query = {"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                     "format": "json", "formatversion": "2", "redirects": "1", "maxlag": "5",
                     "titles": "|".join(chunk)}
            text, moved, more = {}, {}, {}
            while True:
                reply = self.get(WIKI_API, dict(query, **more))
                q = reply.get("query", {})
                for m in q.get("normalized", []) + q.get("redirects", []):
                    moved[m["from"]] = m["to"]
                for page in q.get("pages", []):
                    if page.get("revisions"):
                        text[page["title"]] = page["revisions"][0]["slots"]["main"]["content"]
                more = reply.get("continue")
                if not more:
                    break
            for t in chunk:
                final, hops = t, 0
                while final in moved and hops < 5:
                    final, hops = moved[final], hops + 1
                if final in text:
                    out[t] = (final, text[final])
        return out


# ---------- main ----------

def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def run(argv, web=None, data=DATA, out=OUT, today=None):
    cache = argv[argv.index("--cache") + 1] if "--cache" in argv else None
    web = web or Web(cache)
    now = datetime.datetime.now(datetime.timezone.utc)
    today = today or now.date()
    players = load(os.path.join(data, "ratings.json"))["players"]
    seen = {p["id"] for p in players}
    players = players + [p for p in load(os.path.join(data, "free-agents.json"))["players"] if p["id"] not in seen]
    old = load(out)
    new = build(players, load(os.path.join(data, "photos.json"), {}), web.index(), web.pages, today,
                now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                {i: e["wiki"] for i, e in ((old or {}).get("players") or {}).items() if e.get("wiki")})
    print("careers: %d players, %d matched, %d drafted, %d undrafted, %d with team history, %d missing, %d team mismatches"
          % (len(players), new["count"],
             sum("year" in e.get("draft", {}) for e in new["players"].values()),
             sum("undrafted" in e.get("draft", {}) for e in new["players"].values()),
             sum("teams" in e for e in new["players"].values()), len(new["missing"]), len(new["teamMismatch"])))
    check(new, old, len(players))
    if not changed(new, old):
        print("unchanged")
        return 3
    if "--check" in argv:
        return 0
    text = json.dumps(new, ensure_ascii=False, separators=(",", ":")) + "\n"
    with open(out + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(out + ".tmp", out)
    print("wrote %s (%d bytes)" % (out, len(text.encode())))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1:]))
    except Exception as e:
        print("FAILED: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        sys.exit(2)
