"""python -m unittest discover tools/matches"""
import unittest
from datetime import datetime, timezone
from unittest import mock

import fetch_matches as f

NOW = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)


def match(i, code, status="TIMED", ft=(None, None), home=1, away=2):
    t = lambda n: {"id": n, "name": f"Team {n} FC", "shortName": f"T{n}"} if n else {"id": None, "name": None}
    return {"id": i, "utcDate": "2026-12-22T20:00:00Z", "status": status, "competition": {"code": code},
            "homeTeam": t(home), "awayTeam": t(away), "score": {"fullTime": {"home": ft[0], "away": ft[1]}}}


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.fail_teams = [], False
        self.matches = [match(1, "PL"), match(2, "WC"), match(3, "EC"), match(4, "XWSL"),
                        match(5, "CL", "FINISHED", (2, 0), 3, 4), match(6, "CL", home=None), match(7, "SA", "IN_PLAY", (1, 0))]

        def get(path, token):
            self.calls.append(path)
            if path.startswith("/matches"):
                return {"matches": self.matches}
            if self.fail_teams:
                raise RuntimeError("down")
            n = f.LEAGUES.index(path.split("/")[2])
            return {"teams": [{"id": 1, "shortName": "T1", "name": "Team 1 FC", "tla": "TEA", "clubColors": "Claret / Sky Blue"}, {"id": 100 + n, "shortName": f"L{n}", "name": f"Long {n}"}]}

        for p in (mock.patch.object(f, "get", get), mock.patch.object(f, "PAUSE", 0)):
            p.start()
            self.addCleanup(p.stop)

    def test_only_mens_club_leagues_and_drawn_fixtures(self):
        d = f.build({}, "x", NOW)
        self.assertEqual([m["id"] for m in d["matches"]], [1, 5, 7])
        self.assertEqual(self.calls[0], "/matches?dateFrom=2026-12-21&dateTo=2026-12-30")

    def test_only_final_scores(self):
        by = {m["id"]: m for m in f.build({}, "x", NOW)["matches"]}
        self.assertEqual(by[5]["r"], [2, 0])
        self.assertNotIn("r", by[7])

    def test_teams_once_under_own_league_plus_fixture_teams(self):
        d = f.build({}, "x", NOW)
        self.assertEqual([t["c"] for t in d["teams"] if t["id"] == 1], ["PL"])
        self.assertTrue({2, 3, 4} <= {t["id"] for t in d["teams"]})

    def test_short_name_and_colours(self):
        t = next(t for t in f.build({}, "x", NOW)["teams"] if t["id"] == 1)
        self.assertEqual((t["a"], t["k"]), ("TEA", ["#7a1f3d", "#6cb6ea"]))
        self.assertEqual(f.colours("Royal Blue / White / plaid"), ["#1c4fc4", "#ffffff"])
        self.assertEqual(f.colours(None), [])

    def test_corrections_and_patterns(self):
        t = f.slim_team({"id": 109, "name": "Juventus FC", "shortName": "Juventus", "tla": "JUV", "clubColors": "White / Black"}, "SA")
        self.assertEqual((t["k"][0], t["p"], t["a"]), (f.BLACK, "v", "JUV"))

    def test_older_team_lists_are_fetched_again(self):
        old = {**f.build({}, "x", NOW), "teamsV": 1}
        self.calls.clear()
        f.build(old, "x", NOW)
        self.assertEqual(len(self.calls), 1 + len(f.LEAGUES))

    def test_team_list_is_reused_for_three_days(self):
        first = f.build({}, "x", NOW)
        self.calls.clear()
        f.build(first, "x", NOW)
        self.assertEqual(len(self.calls), 1)

    def test_failed_team_refresh_keeps_the_old_list(self):
        self.fail_teams = True
        old = {"teams": [{"id": 9, "n": "Old", "f": "Old", "c": "PL"}], "teamsAt": "2026-12-01T00:00:00Z"}
        d = f.build(old, "x", NOW)
        self.assertEqual((d["teams"][0]["id"], d["teamsAt"]), (9, "2026-12-01T00:00:00Z"))


if __name__ == "__main__":
    unittest.main()
