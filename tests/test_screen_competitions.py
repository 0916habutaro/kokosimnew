"""正式な画面：大会の一覧・トーナメント表・試合・校名（game_definition.md §9）。"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from phase2_engine import DataRepository, LiveGameService
from phase2_engine.screen.app import ScreenApi
from phase2_engine.screen.competition_names import (
    CompetitionNames,
    short_competition_name,
)
from phase2_engine.screen.competition_views import match_detail
from phase2_engine.screen.data import GameScreenData
from phase2_engine.screen.school_names import (
    SchoolNames,
    nikkan_names,
    prefecture_names,
    short_name,
)


ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data"


class CompetitionScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = DataRepository(DATA_ROOT)
        cls.service = LiveGameService(
            cls.repo, DATA_ROOT, save_root=cls.tmp.name,
            autosave_after_action=False,
        )
        cls.session = cls.service.new_game(
            "screen", rng_seed=20261022, save_initial=False,
        )
        cls.service.advance_through(cls.session, "2026-05-10")
        cls.data = GameScreenData(cls.service, cls.session)
        cls.listing = cls.data.competitions()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_competition_list_covers_the_season(self):
        rows = self.listing["competitions"]
        self.assertEqual(162, len(rows))
        self.assertEqual([2026], self.listing["school_years"])
        statuses = {row["status"] for row in rows}
        self.assertEqual({"upcoming", "active", "completed"}, statuses)
        for row in rows:
            self.assertTrue(row["short_name"])
            if row["status"] == "completed" and row["champion_id"]:
                self.assertTrue(row["champion_name"])
        # 日程が組まれていても、最初の試合日より前の大会は「これから」
        season = self.session.state.seasons[2026]
        for row in rows:
            scheduled = season.competitions.get(row["competition_id"])
            if row["status"] == "upcoming" and scheduled is not None:
                self.assertTrue(all(
                    m.match_date > "2026-05-10" for m in scheduled.matches.values()
                ))
        active = {row["competition_id"] for row in self.data.active_competitions()}
        self.assertEqual(
            {row["competition_id"] for row in rows if row["status"] == "active"},
            active,
        )

    def _completed_with_main(self):
        for row in self.listing["competitions"]:
            if row["status"] != "completed":
                continue
            bracket = self.data.bracket(2026, row["competition_id"])
            if bracket["main"] and len(bracket["main"]["rows"]) > 8:
                return bracket
        self.fail("no completed competition with a MAIN bracket")

    def test_bracket_layout_is_a_full_tree(self):
        bracket = self._completed_with_main()
        main = bracket["main"]
        rows, matches = main["rows"], main["matches"]
        # 1試合で1校が敗退するので、試合数は出場校数より1少ない
        self.assertEqual(len(rows) - 1, len(matches))
        self.assertEqual(
            sorted(row["y"] for row in rows),
            [float(i) for i in range(len(rows))],
        )
        for match in matches:
            self.assertEqual(2, len(match["children"]))
            ys = [child["y"] for child in match["children"]]
            self.assertAlmostEqual(sum(ys) / 2, match["y"])
            for child in match["children"]:
                self.assertLess(child["round"], match["round"])
            self.assertIn(
                match["winner_id"],
                [child["school_id"] for child in match["children"]],
            )
        final = [m for m in matches if m["round"] == main["total_rounds"]]
        self.assertEqual(1, len(final))
        self.assertEqual(final[0]["winner_id"], main["champion_id"])
        self.assertEqual(final[0]["y"], main["final_y"])
        self.assertEqual("決勝", main["round_names"][-1])
        for row in rows:
            self.assertTrue(bracket["names"][row["school_id"]])

    def test_match_without_player_details(self):
        bracket = self._completed_with_main()
        match = bracket["main"]["matches"][-1]
        detail = self.data.match(
            2026, bracket["competition"]["competition_id"], match["match_id"],
        )
        self.assertEqual("決勝", detail["round_name"])
        self.assertFalse(detail["has_detail"])
        self.assertTrue(detail["team1_name"])

    def test_every_played_match_has_a_place_in_the_bracket_page(self):
        """試合の画面の「トーナメント表で見る」は、試合をトーナメント表の交点・
        抽選で決める回戦・3位決定戦・予選の組の表のどれかで目立たせる。
        終わった試合はどれかに必ず載っている。"""
        season = self.session.state.seasons[2026]
        checked = 0
        for row in self.listing["competitions"]:
            cid = row["competition_id"]
            scheduled = season.competitions.get(cid)
            if scheduled is None:
                continue
            bracket = self.data.bracket(2026, cid)
            shown = {m["match_id"] for m in bracket["other_matches"]}
            main = bracket["main"]
            if main:
                shown |= {m["match_id"] for m in main["matches"]}
                for later in main["later_rounds"] + [main["third_place"] or {"matches": []}]:
                    shown |= {m["match_id"] for m in later["matches"]}
            for match in scheduled.matches.values():
                if match.status == "completed":
                    self.assertIn(match.match_id, shown, cid)
                    checked += 1
        self.assertGreater(checked, 0)
        script = (ROOT / "phase2_engine" / "screen" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('$("m-bracket").addEventListener("click", () => openBracketAt(', script)

    def test_today_has_headlines(self):
        """今日の見出しは前の試合日の出来事。押すと開く画面（試合か学校）を持つ。"""
        out = self.data.today()["headlines"]
        self.assertEqual(self.data.previous_day_results()["date"], out["date"])
        self.assertLessEqual(out["shown"], 8)
        for item in out["items"]:
            self.assertTrue(item["label"] and item["text"])
            self.assertIn(item["target"]["type"], ("match", "school"))

    def test_matches_on_a_day(self):
        latest = self.data.matches_on()
        self.assertEqual("2026-05-10", latest["date"])
        self.assertTrue(latest["matches"])
        self.assertTrue(latest["prev_date"] < "2026-05-10")
        self.assertEqual("", latest["next_date"])
        earlier = self.data.matches_on("2026-04-01")
        self.assertTrue(all(
            row["match_date"] == "2026-04-01" for row in earlier["matches"]
        ))
        self.assertTrue(earlier["prev_date"] < "2026-04-01")
        # ずっと前の日からも前後へ移れる（試合のない日でも）
        self.assertTrue(earlier["next_date"] > "2026-04-01")
        middle = self.data.matches_on("2026-04-15")
        self.assertTrue(middle["prev_date"] < "2026-04-15" < middle["next_date"])

    def test_api_refuses_reads_while_advancing(self):
        api = ScreenApi(self.data)
        api._advancing = True
        try:
            self.assertTrue(api.competitions()["busy"])
            self.assertTrue(api.header()["busy"])
            self.assertEqual({"running": False}, api.progress())
        finally:
            api._advancing = False
        self.assertIn("competitions", api.competitions())


class MatchDetailTests(unittest.TestCase):
    def test_board_highlights_and_stats(self):
        players = {
            "A": {"PA": SimpleNamespace(display_name="選手A", primary_position="SS")},
            "B": {"PB": SimpleNamespace(display_name="選手B", primary_position="P")},
        }
        row = {
            "competition_id": "C", "match_id": "M", "match_date": "2026-07-01",
            "round_name": "決勝", "team1_id": "A", "team2_id": "B",
            "team1_score": 3, "team2_score": 1, "winner_id": "A",
            "status": "completed",
        }
        detail = {
            "inning_scores": [
                {"inning": 1, "half": "top", "batting_team_id": "A", "runs": 3},
                {"inning": 1, "half": "bottom", "batting_team_id": "B", "runs": 1},
            ],
            "team_stats": [
                {"school_id": "A", "hits": 5, "errors": 0},
                {"school_id": "B", "hits": 2, "errors": 1},
            ],
            "highlights": [
                ["S", 1, "t", "PA", "home_run", 3],
                ["P", 2, "t", "B", "PB"],
            ],
            "batter_stats": [{"school_id": "A", "player_id": "PA", "at_bats": 4, "hits": 2}],
            "pitcher_stats": [{"school_id": "B", "player_id": "PB", "outs_recorded": 25}],
        }
        out = match_detail(row, detail, lambda sid: sid + "校", players.get)
        self.assertEqual([3] + [None] * 8, out["board"][0]["innings"])
        self.assertEqual(5, out["board"][0]["hits"])
        score, change = out["highlights"]
        self.assertEqual(("選手A", "本塁打で3点", "表", True, "3−0"),
                         (score["player_name"], score["text"], score["half"], score["is_home_run"], score["score"]))
        self.assertEqual(("pitching_change", "B校", "投手交代 → 選手B"),
                         (change["kind"], change["school_name"], change["text"]))
        self.assertEqual("配置記録なし", out["batting"]["A"][0]["position"])
        self.assertEqual("8 1/3", out["pitching"]["B"][0]["innings"])


class CompetitionNameTests(unittest.TestCase):
    def test_rule(self):
        cases = {
            "令和8年度春季埼玉県高等学校野球大会": "春季埼玉県大会",
            "令和9年度秋季近畿地区高等学校野球大会": "秋季近畿大会",
            "東京都秋季高等学校野球大会": "秋季東京都大会",
            "第108回全国高等学校野球選手権静岡大会": "夏・静岡大会",
            "第109回全国高等学校野球選手権大会": "夏の甲子園",
            "第99回選抜高等学校野球大会": "選抜大会",
            "第58回明治神宮野球大会 高校の部": "明治神宮大会",
        }
        for name, expected in cases.items():
            self.assertEqual(expected, short_competition_name(name))

    def test_short_names_are_unique(self):
        repo = DataRepository(DATA_ROOT)
        names = CompetitionNames(ROOT / "config")
        shorts = [
            names(cid, row["competition_name"])
            for cid, row in repo.competitions.items()
        ]
        self.assertEqual(len(shorts), len(set(shorts)))
        self.assertFalse([n for n in shorts if "高等学校" in n])


class SchoolNameTests(unittest.TestCase):
    def test_rule(self):
        cases = [
            ({"display_name": "滋賀県立大津高等学校", "ownership_type": "prefectural"}, "滋賀県", "大津"),
            ({"display_name": "北海道えりも高", "ownership_type": "prefectural"}, "北海道", "えりも"),
            ({"display_name": "日高", "ownership_type": "prefectural"}, "和歌山県", "日高"),
            ({"display_name": "沼津市立沼津高等学校", "ownership_type": "municipal",
              "municipality": "沼津市"}, "静岡県", "市沼津"),
            # 新聞の略し方（架空の校名）
            ({"display_name": "甲乙市立甲乙商業高等学校", "ownership_type": "municipal",
              "municipality": "甲乙市"}, "静岡県", "甲乙商"),
            ({"display_name": "私立丙丁学院高等学校", "ownership_type": "private"}, "静岡県", "丙丁学院"),
            ({"display_name": "丙丁大学附属高等学校", "ownership_type": "private"}, "静岡県", "丙丁大付"),
            ({"display_name": "丙丁大学付属戊己高等学校", "ownership_type": "private"}, "静岡県", "丙丁大戊己"),
            ({"display_name": "日本大学第九高等学校", "ownership_type": "private"}, "静岡県", "日大九"),
            ({"display_name": "丙丁工業大学戊己高等学校", "ownership_type": "private"}, "静岡県", "丙丁工大戊己"),
            ({"display_name": "丙丁農業高等学校", "ownership_type": "prefectural"}, "静岡県", "丙丁農"),
            ({"display_name": "釧路工業高等専門学校", "ownership_type": "national"}, "北海道", "釧路工業高専"),
            ({"display_name": "都立青鳥特別支援学校", "ownership_type": "prefectural"}, "東京都", "青鳥特別支援学校"),
        ]
        for school, prefecture, expected in cases:
            self.assertEqual(expected, short_name(school, prefecture))

    def test_nikkan_names_use_latest_current_name(self):
        """日刊スポーツの表記：最も新しい年、改称前の表記は使わず、連合の構成校で補う。"""
        with tempfile.TemporaryDirectory() as tmp:
            history = Path(tmp)
            (history / "summer_local_games.csv").write_text(
                "year,prefecture_code,top_team,top_school_id,bottom_team,bottom_school_id\n"
                "2021,22,丙丁第一,FAKE-A,戊己,FAKE-B\n"
                "2024,22,丙丁一,FAKE-A,戊己,FAKE-B\n"
                "2025,22,庚辛,FAKE-C,旧戊己,FAKE-B\n"
                "2025,22,庚辛,FAKE-C,壬癸・子丑,\n"
                "2021,22,庚辛,FAKE-C,寅卯・旧辰巳,\n"
                "2024,22,庚辛,FAKE-C,辰巳・午未,\n"
                "2022,22,庚辛,FAKE-C,旧辰巳・午未,\n",
                encoding="utf-8",
            )
            (history / "summer_local_team_aliases.csv").write_text(
                "prefecture_code,team_name,school_id,notes\n"
                "22,旧戊己,FAKE-B,改称前の校名（戊己）\n",
                encoding="utf-8",
            )
            (history / "summer_local_union_members.csv").write_text(
                "prefecture_code,team_name,member_name,school_id\n"
                "22,壬癸・子丑,壬癸,FAKE-D\n"
                "22,壬癸・子丑,子丑,\n"
                "22,寅卯・旧辰巳,旧辰巳,FAKE-E\n"
                "22,辰巳・午未,辰巳,FAKE-E\n"
                "22,旧辰巳・午未,旧辰巳,FAKE-E\n",
                encoding="utf-8",
            )
            self.assertEqual(
                {
                    "FAKE-A": "丙丁一", "FAKE-B": "戊己", "FAKE-C": "庚辛",
                    "FAKE-D": "壬癸", "FAKE-E": "辰巳",
                },
                nikkan_names(history),
            )
            self.assertEqual({}, nikkan_names(history / "none"))

    def test_names_are_unique_in_each_prefecture(self):
        repo = DataRepository(DATA_ROOT)
        names = SchoolNames(repo, ROOT / "config")
        by_pref = defaultdict(list)
        for school_id, name in names.all().items():
            self.assertTrue(name, school_id)
            self.assertNotIn("高等学校", name, school_id)
            by_pref[(repo.schools[school_id]["prefecture_code"], name)].append(school_id)
        duplicates = {key: ids for key, ids in by_pref.items() if len(ids) > 1}
        self.assertEqual({}, duplicates)
        self.assertEqual(47, len(prefecture_names(repo.data_dir)))


if __name__ == "__main__":
    unittest.main()
