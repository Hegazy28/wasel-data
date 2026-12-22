"""Fetches football fixtures from football-data.org and writes the small matches.json Wasel reads.

Run every hour by update.yml in the public repo Hegazy28/wasel-data. The app never calls football-data.org itself, so
one free token (10 calls a minute) serves every user.

  FOOTBALL_DATA_TOKEN=... python fetch_matches.py --prev old.json --out matches.json

Any failure exits with an error and writes nothing, so the last good list stays online.
Output: {v:1, updated:ISO, matches:[{id, t:ISO kick-off UTC, s:status, c:league, h:{id,n}, a:{id,n}, r?:[home,away]}],
         teams:[{id, n:short name, f:full name, c:league, a?:'LIV', k?:['#hex' club colours, main first], p?:badge pattern}], teamsAt:ISO, teamsV:int}
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.environ.get("FOOTBALL_DATA_URL", "https://api.football-data.org/v4")
PAUSE = float(os.environ.get("FOOTBALL_DATA_PAUSE", "7"))  # free plan: 10 calls a minute

# Men's senior club competitions of the free plan. World Cup (WC) and Euro (EC) are left out on purpose.
# The Champions League is last so a team is listed under its own league first.
LEAGUES = ["PL", "PD", "SA", "BL1", "FL1", "PPL", "DED", "ELC", "BSA", "CL"]
TEAMS_MAX_AGE = timedelta(days=3)
TEAMS_V = 3  # raise it when the team fields change, so the next run fetches the list again

# football-data.org gives club colours as words ("Claret / Sky Blue"). Wasel draws its own badges from
# these; club logos are never used.
COLOURS = {
    "red": "#d8202f", "dark red": "#9b1b2a", "scarlet": "#d8202f", "crimson": "#b3142b", "claret": "#7a1f3d",
    "burgundy": "#7a1f3d", "maroon": "#7a1f3d", "garnet": "#8e1f3a", "wine": "#7a1f3d", "cardinal": "#a3152c",
    "blue": "#1f5bd0", "royal blue": "#1c4fc4", "dark blue": "#16305f", "navy": "#14264d", "navy blue": "#14264d",
    "light blue": "#6cb6ea", "sky blue": "#6cb6ea", "sky": "#6cb6ea", "azure": "#1e7fd6", "celeste": "#6cb6ea",
    "white": "#ffffff", "black": "#17181c", "grey": "#8b919c", "gray": "#8b919c", "silver": "#c3c8d0",
    "yellow": "#ffd21f", "gold": "#e0ac2b", "old gold": "#f0a81c", "amber": "#f5a11a", "orange": "#f4761f",
    "green": "#138a4b", "dark green": "#0d5c38", "light green": "#57b947", "purple": "#5b2d91", "violet": "#5b2d91",
    "pink": "#ee7fae", "brown": "#6b4226", "turquoise": "#1fb5b0", "cream": "#f5ecd4",
}


RED, WHITE, BLACK, BLUE, NAVY, GREEN, YELLOW = (COLOURS[c] for c in ("red", "white", "black", "blue", "navy", "green", "yellow"))
CLARET, SKY, GOLD = COLOURS["claret"], COLOURS["sky blue"], COLOURS["old gold"]

# Shirt patterns by team id: v stripes, h hoops, s halves, c centre band, d sash. The rest are plain.
PATTERNS = {
    "v": [402, 397, 354, 67, 71, 78, 77, 81, 80, 88, 90, 92, 263, 560, 84, 322, 102, 103, 108, 109, 98, 115, 5890, 340, 356, 70, 74,
          546, 522, 503, 674, 6806, 672, 673, 718, 5575, 9136, 1767, 1765, 1770, 1766, 1768, 851, 613, 2016],
    "h": [69, 498, 1783, 1782],
    "s": [59, 104, 107, 548, 675, 610, 930],
    "c": [524, 678],
    "d": [87, 1780],
}
PATTERN = {i: p for p, ids in PATTERNS.items() for i in ids}

# Where the source has no colours, the wrong shade, or the second colour first.
FIX = {
    81: {"a": "BAR", "k": ["#1d3f94", "#a3123f", YELLOW]},
    88: {"k": ["#1d3f94", "#a3123f"]},
    354: {"k": ["#1f4fa8", "#cf2338"]},
    322: {"k": ["#f5a11a", BLACK]},
    4: {"k": [YELLOW, BLACK]},
    18: {"k": [WHITE, BLACK, GREEN]},
    76: {"k": [GOLD, BLACK]},
    74: {"k": [NAVY, WHITE]},
    100: {"k": ["#8e1f2f", GOLD]},
    586: {"k": ["#7a1f2b", WHITE]},
    109: {"k": [BLACK, WHITE]},
    115: {"k": [BLACK, WHITE]},
    5890: {"k": [YELLOW, RED]},
    524: {"k": [NAVY, RED, WHITE]},
    678: {"k": [WHITE, RED]},
    576: {"a": "RCS"},
    1903: {"k": [RED, WHITE]},
    9136: {"k": [RED, GREEN, WHITE]},
    5530: {"a": "SCL"},
    1767: {"a": "GRE"},
    1779: {"k": [WHITE, BLACK]},
    6685: {"k": [WHITE, BLACK]},
    5721: {"a": "BOD"},
    613: {"k": [NAVY, YELLOW]},
    2016: {"a": "LAS"},
}


def colours(text):
    """'Claret / Sky Blue' -> two hex colours; words we don't know are skipped."""
    out = []
    for word in re.split(r"[/,&+-]| and ", (text or "").lower()):
        word = " ".join(word.split())
        c = COLOURS.get(word) or COLOURS.get(word.split(" ")[-1] if word else "")
        if word and not c:
            print(f"Unknown colour: {word}")
        if c and c not in out:
            out.append(c)
    return out[:3]


def slim_team(t, code):
    out = {"id": t["id"], "n": short(t), "f": t.get("name") or short(t), "c": code}
    if t.get("tla"):
        out["a"] = t["tla"].strip()[:4]
    k = colours(t.get("clubColors"))
    if k:
        out["k"] = k
    if t["id"] in PATTERN:
        out["p"] = PATTERN[t["id"]]
    return {**out, **FIX.get(t["id"], {})}


def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def get(path, token):
    last = None
    for attempt in range(3):
        if attempt:
            time.sleep(PAUSE * 2)
        try:
            req = urllib.request.Request(BASE + path, headers={"X-Auth-Token": token, "User-Agent": "matches-fetcher"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            last = e
    raise RuntimeError(f"{path}: {last}")


def short(team):
    return (team.get("shortName") or team.get("name") or "").strip()


def slim_match(m):
    code = (m.get("competition") or {}).get("code")
    home, away = m.get("homeTeam") or {}, m.get("awayTeam") or {}
    # Cup rounds that aren't drawn yet have no teams.
    if code not in LEAGUES or not m.get("utcDate") or not home.get("id") or not away.get("id"):
        return None
    out = {
        "id": m["id"], "t": m["utcDate"], "s": m.get("status") or "SCHEDULED", "c": code,
        "h": {"id": home["id"], "n": short(home)}, "a": {"id": away["id"], "n": short(away)},
    }
    ft = (m.get("score") or {}).get("fullTime") or {}
    if out["s"] in ("FINISHED", "AWARDED") and ft.get("home") is not None and ft.get("away") is not None:
        out["r"] = [ft["home"], ft["away"]]
    return out


def fetch_teams(token):
    teams = {}
    for code in LEAGUES:
        time.sleep(PAUSE)
        for t in get(f"/competitions/{code}/teams", token)["teams"]:
            teams.setdefault(t["id"], slim_team(t, code))
    return sorted(teams.values(), key=lambda t: (LEAGUES.index(t["c"]), t["n"]))


def build(prev, token, now):
    # A day back and a week ahead: covers "today" in any time zone and a team's next match.
    # (The API allows at most 10 days per call.)
    a, b = (now - timedelta(days=1)).date(), (now + timedelta(days=8)).date()
    raw = get(f"/matches?dateFrom={a}&dateTo={b}", token)["matches"]
    matches = sorted((m for m in map(slim_match, raw) if m), key=lambda m: (m["t"], m["id"]))

    teams, at = prev.get("teams") or [], prev.get("teamsAt")
    ver = prev.get("teamsV")
    fresh = teams and at and ver == TEAMS_V and now - datetime.fromisoformat(at.replace("Z", "+00:00")) < TEAMS_MAX_AGE
    if not fresh:
        try:
            teams, at, ver = fetch_teams(token), iso(now), TEAMS_V
        except (RuntimeError, KeyError) as e:
            print(f"::warning::Team list not refreshed: {e}")
    # Teams that only appear in a fixture still have to be selectable.
    known = {t["id"] for t in teams}
    for m in matches:
        for side in (m["h"], m["a"]):
            if side["id"] not in known:
                known.add(side["id"])
                teams = teams + [{"id": side["id"], "n": side["n"], "f": side["n"], "c": m["c"]}]
    return {"v": 1, "updated": iso(now), "matches": matches, "teams": teams, **({"teamsAt": at} if at else {}), **({"teamsV": ver} if ver else {})}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prev", default="")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    token = os.environ.get("FOOTBALL_DATA_TOKEN", "").strip()
    if not token:
        sys.exit("FOOTBALL_DATA_TOKEN is missing")
    prev = {}
    if args.prev and os.path.exists(args.prev):
        try:
            with open(args.prev, encoding="utf-8") as f:
                prev = json.load(f)
        except ValueError:
            pass
    try:
        data = build(prev, token, datetime.now(timezone.utc))
    except (RuntimeError, KeyError) as e:
        sys.exit(f"Fetch failed, the last list stays online. {e}")
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(data['matches'])} matches, {len(data['teams'])} teams")


if __name__ == "__main__":
    main()
