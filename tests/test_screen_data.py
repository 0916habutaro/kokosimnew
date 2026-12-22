"""正式な画面のデータの層と、JavaScript から呼ぶ入口（game_definition.md §9）。

ウィンドウは開かない（ADR-044）。
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest

from phase2_engine import DataRepository, LiveGameService
from phase2_engine.career_state import CareerState
from phase2_engine.screen.app import ScreenApi, WEB_DIR, build_parser, open_session
from phase2_engine.screen.data import GameScreenData


ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data"


class ScreenDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = DataRepository(DATA_ROOT)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = LiveGameService(
            self.repo, DATA_ROOT, save_root=self.tmp.name,
            autosave_after_action=False,
        )
        self.session = self.service.new_game(
            "screen", rng_seed=20261022, save_initial=False,
        )
        self.data = GameScreenData(self.service, self.session)

    def tearDown(self):
        self.tmp.cleanup()

    def test_shell_has_menu_and_header(self):
        shell = self.data.shell()
        self.assertEqual(
            ["today", "competitions", "matches", "schools", "records", "ability_rankings", "saves"],
            [item["id"] for item in shell["menu"]],
        )
        # 能力のランクの境目（S から順に下がる）
        ranks = list(shell["ability_ranks"].values())
        self.assertEqual(sorted(ranks, reverse=True), ranks)
        header = shell["header"]
        self.assertEqual("2026-04-01", header["date"])
        self.assertEqual("2026年4月1日（水）", header["date_label"])
        self.assertEqual(2026, header["school_year"])
        self.assertEqual(
            header["today_match_count"], len(self.data.today_matches())
        )
        self.assertTrue(header["active_competitions"])

    def test_featured_matches_come_from_several_competitions(self):
        # 1つの大会からは上限まで。上限の範囲で選べるだけ選ぶ
        featured = self.data.featured_matches()
        rule = self.data.config["featured_match"]
        limit = rule["max_per_competition"]
        today = [m["competition_id"] for m in self.data.today_matches()]
        picked = [m["competition_id"] for m in featured]
        self.assertTrue(all(picked.count(cid) <= limit for cid in picked))
        self.assertEqual(
            min(rule["count"], sum(min(limit, today.count(cid)) for cid in set(today))),
            len(featured),
        )

    def test_advance_one_day(self):
        result = self.data.advance("day")
        self.assertEqual("2026-04-01", result["from_date"])
        self.assertEqual("2026-04-02", result["to_date"])
        self.assertEqual("2026-04-02", result["header"]["date"])

    def test_advance_to_next_match_day(self):
        result = self.data.advance("next_match_day")
        self.assertEqual("match_day", result["stopped_reason"])
        self.assertGreater(result["to_date"], "2026-04-01")
        self.assertTrue(self.data.today_matches())

    def test_stop_before_big_scene(self):
        result = self.data.advance(
            "date", target_date="2026-08-31", stop_at_big_scene=True,
        )
        self.assertEqual("big_scene", result["stopped_reason"])
        self.assertLess(result["to_date"], "2026-08-31")
        # 止まった日の試合はまだしていない
        finals = result["big_scene_matches"]
        self.assertTrue(finals)
        self.assertTrue(all(row["round_name"] == "決勝" for row in finals))
        self.assertTrue(all(row["status"] != "completed" for row in finals))

    def test_advance_until_competition_ends(self):
        competition = self.data.active_competitions()[0]
        result = self.data.advance(
            "competition_end",
            competition_id=competition["competition_id"],
            school_year=competition["school_year"],
        )
        self.assertEqual("competition_end", result["stopped_reason"])
        season = self.session.state.seasons[competition["school_year"]]
        self.assertTrue(
            season.competitions[competition["competition_id"]].is_complete
        )

    def test_progress_is_reported_each_day(self):
        days = []
        self.data.advance(
            "date", target_date="2026-04-05", on_day=days.append,
        )
        self.assertEqual(4, len(days))
        self.assertEqual("2026-04-05", self.data.header()["date"])

    def test_invalid_requests_are_errors(self):
        with self.assertRaises(ValueError):
            self.data.advance("date", target_date="2026-04-01")
        with self.assertRaises(ValueError):
            self.data.advance("sideways")


class FixtureSeason:
    def __init__(self, year, today, repo, dates):
        self.year = year
        self.start_date = self.current_date = date.fromisoformat(today)
        self.repo = repo
        self.annual_templates = dict.fromkeys(dates)
        self.calendar_rows = {cid: {"start_date": day} for cid, day in dates.items()}
        self.stage_date_lists = {}
        self.competitions = {}

    def add_match(self, cid, day, round_name="1回戦"):
        match = SimpleNamespace(match_date=day, round_name=round_name, status="pending")
        self.competitions[cid] = SimpleNamespace(
            is_complete=False, competition_name=self.repo.competitions[cid]["competition_name"],
            matches={cid: match}, next_scheduled_date=lambda: day,
        )
        return match

    def today_matches(self):
        return [
            {"competition_id": cid, "stage_code": "MAIN", "round_name": match.round_name}
            for cid, scheduled in self.competitions.items()
            for match in scheduled.matches.values()
            if match.match_date == self.current_date.isoformat() and match.status == "pending"
        ]

    def next_day(self):
        matches = self.today_matches()
        for row in matches:
            cid = row["competition_id"]
            self.competitions[cid].matches[cid].status = "completed"
            self.competitions[cid].is_complete = True
        self.current_date += timedelta(days=1)
        return {"played_match_count": len(matches)}


class CompetitionStartTests(unittest.TestCase):
    def setUp(self):
        types = {
            "later": ("夏の架空乙県大会", "summer_local_qualifier"),
            "first": ("夏の架空甲県大会", "summer_local_qualifier"),
            "started": ("架空春季大会", "spring_prefectural"),
            "national": ("架空全国大会", "national_championship"),
            "next_year": ("翌年度の架空春季大会", "spring_prefectural"),
            "april": ("4月の架空春季大会", "spring_prefectural"),
        }
        repo = SimpleNamespace(competitions={
            cid: {"competition_name": name, "competition_type": kind}
            for cid, (name, kind) in types.items()
        })
        self.season = FixtureSeason(2026, "2026-07-01", repo, {
            "later": "2026-07-08", "started": "2026-07-01",
            "first": "2026-07-06", "national": "2026-07-20",
        })
        self.first_match = self.season.add_match("first", "2026-07-05")
        self.season.add_match("started", "2026-07-01")
        self.seasons = {2026: self.season}
        self.service = LiveGameService.__new__(LiveGameService)
        self.service.repo = repo
        self.service.autosave_after_action = False
        self.data = GameScreenData.__new__(GameScreenData)
        self.data.service = self.service
        self.data.session = SimpleNamespace(slot_id="fixture")
        self.data.config = {
            "advance": {"max_days": 30},
            "big_scene": {
                "stage_codes": ["MAIN"], "round_names": ["決勝"],
                "competition_types": ["spring_prefectural"],
            },
        }
        self.data.competition_names = lambda cid, name: name
        self.data._competition_prefs = {"later": ["02"], "first": ["01"]}
        self.data.prefectures = {"01": "架空甲県", "02": "架空乙県"}
        self.set_career()

    def set_career(self):
        self.data.session.state = CareerState(
            self.seasons, current_date=self.season.current_date,
            plans={year: SimpleNamespace(entries={}) for year in self.seasons},
        )

    def test_stops_on_first_match_day_before_playing(self):
        result = self.data.advance("competition_start", competition_id="first")
        self.assertEqual("2026-07-05", result["to_date"])
        self.assertEqual("competition_start", result["stopped_reason"])
        self.assertEqual("夏の架空甲県大会が今日から始まります", result["stop_message"])
        self.assertEqual("pending", self.first_match.status)
        self.assertEqual(1, result["played_match_count"])
        self.assertNotIn("first", [row["competition_id"]
                                  for row in self.data.upcoming_competitions()["individual"]])

    def test_options_exclude_started_and_sort_first_match_days(self):
        upcoming = self.data.header()["upcoming_competitions"]
        self.assertEqual(["first", "later", "national"],
                         [row["competition_id"] for row in upcoming["individual"]])
        self.assertEqual(["01"], upcoming["individual"][0]["prefectures"])
        self.assertEqual([["01", "架空甲県"], ["02", "架空乙県"]], upcoming["prefectures"])
        with self.assertRaisesRegex(ValueError, "まだ始まっていない大会"):
            self.data.advance("competition_start", competition_id="started")

    def test_group_stops_at_earliest_member(self):
        result = self.data.advance("competition_start", competition_group="summer_local_qualifier")
        self.assertEqual("2026-07-05", result["to_date"])
        self.assertEqual("夏の地方大会が今日から始まります", result["stop_message"])
        self.assertEqual("pending", self.first_match.status)
        self.assertEqual("2026-07-08",
                         result["header"]["upcoming_competitions"]["groups"][0]["start_date"])

    def load_next_season(self, today):
        self.season.current_date = date.fromisoformat(today)
        self.seasons[2027] = FixtureSeason(2027, today, self.service.repo, {
            "next_year": "2027-03-13", "april": "2027-04-02",
        })
        match = self.seasons[2027].add_match("next_year", "2027-03-13")
        self.set_career()
        return match

    def test_march_candidates_include_next_year_spring_but_exclude_april(self):
        self.load_next_season("2027-02-28")
        self.assertEqual([], self.data.upcoming_competitions()["individual"])
        self.data.session.state.next_day()
        upcoming = self.data.upcoming_competitions()
        self.assertEqual([(2027, "next_year")], [
            (row["school_year"], row["competition_id"]) for row in upcoming["individual"]
        ])
        group = upcoming["groups"][0]
        self.assertEqual("spring_prefectural", group["competition_group"])
        self.assertEqual("2027-03-13", group["start_date"])
        self.assertEqual([(2027, "next_year")], group["members"])

    def test_march_opening_is_selectable_individually_and_as_group(self):
        for choice in (
            {"competition_id": "next_year", "school_year": 2027},
            {"competition_group": "spring_prefectural"},
        ):
            with self.subTest(choice=choice):
                match = self.load_next_season("2027-03-10")
                result = self.data.advance("competition_start", **choice)
                self.assertEqual("2027-03-13", result["to_date"])
                self.assertEqual("competition_start", result["stopped_reason"])
                self.assertEqual("pending", match.status)

    def test_empty_after_last_march_opening_until_year_turns(self):
        self.load_next_season("2027-03-31")
        self.assertEqual(
            {"school_year": 2026, "groups": [], "individual": [], "prefectures": []},
            self.data.header()["upcoming_competitions"],
        )
        with self.assertRaisesRegex(ValueError, "今年度にこれから始まる大会はありません"):
            self.data.advance("competition_start", competition_id="april")
        self.load_next_season("2027-04-01")
        self.assertEqual(["april"], [
            row["competition_id"] for row in self.data.upcoming_competitions()["individual"]
        ])

    def test_previous_day_can_be_today(self):
        self.first_match.match_date = "2026-07-02"
        self.data.config["advance"]["competition_start_previous_day"] = True
        result = self.data.advance("competition_start", competition_id="first")
        self.assertEqual("2026-07-01", result["to_date"])
        self.assertEqual("夏の架空甲県大会が明日から始まります", result["stop_message"])
        self.assertEqual(0, result["played_match_count"])

    def test_big_scene_can_stop_before_opening(self):
        final = self.season.add_match("started", "2026-07-03", "決勝")
        result = self.data.advance(
            "competition_start", competition_id="first", stop_at_big_scene=True,
        )
        self.assertEqual("2026-07-03", result["to_date"])
        self.assertEqual("big_scene", result["stopped_reason"])
        self.assertEqual("pending", final.status)

    def test_day_limit_before_or_on_opening(self):
        self.data.config["advance"]["max_days"] = 2
        result = self.data.advance("competition_start", competition_id="first")
        self.assertEqual("2026-07-03", result["to_date"])
        self.assertEqual("", result["stopped_reason"])
        result = self.data.advance("competition_start", competition_id="first")
        self.assertEqual("2026-07-05", result["to_date"])
        self.assertEqual("competition_start", result["stopped_reason"])

    def test_stops_when_revised_opening_date_has_already_passed(self):
        def revise_opening(_step):
            self.first_match.match_date = "2026-07-01"

        result = self.data.advance("competition_start", competition_id="first", on_day=revise_opening)
        self.assertEqual("2026-07-02", result["to_date"])
        self.assertEqual("competition_start", result["stopped_reason"])
        self.assertEqual("夏の架空甲県大会はすでに始まっています", result["stop_message"])


class ScreenApiTests(unittest.TestCase):
    def test_api_returns_errors_instead_of_raising(self):
        repo = DataRepository(DATA_ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            service = LiveGameService(
                repo, DATA_ROOT, save_root=tmp, autosave_after_action=False,
            )
            session = open_session(service, "slot01", 20261022, "テスト")
            api = ScreenApi(GameScreenData(service, session))
            self.assertIn("menu", api.shell())
            self.assertIn("error", api.advance({"mode": "sideways"}))
            result = api.advance({"mode": "day"})
            self.assertEqual("2026-04-02", result["header"]["date"])
            self.assertEqual({"running": False}, api.progress())
            # 同じスロットは読み込む
            reopened = open_session(service, "slot01", 1, "別")
            self.assertEqual(
                date(2026, 4, 1), reopened.state.start_date
            )

    def test_default_paths_do_not_depend_on_working_directory(self):
        args = build_parser().parse_args([])
        self.assertEqual(DATA_ROOT.resolve(), Path(args.data_dir))
        self.assertEqual(ROOT.resolve() / "out" / "saves", Path(args.save_root))

    def test_exe_saves_go_to_the_user_folder(self):
        from unittest import mock
        import sys
        from phase2_engine.screen import app

        # 設定の save_root のドライブがない（Windows でない）ときはユーザーのフォルダ
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", str(ROOT), create=True), \
                mock.patch.dict("os.environ", {"LOCALAPPDATA": "/users/me/local"}):
            self.assertEqual(
                Path("/users/me/local/KokosimNew/saves"), app.default_save_root()
            )

    def test_screen_calls_only_existing_api_methods(self):
        script = (WEB_DIR / "app.js").read_text(encoding="utf-8")
        called = set(re.findall(r"api\(\)\.(\w+)\(", script))
        called |= set(re.findall(r"call\(\"(\w+)\"", script))
        self.assertTrue(called)
        for name in called:
            self.assertTrue(
                callable(getattr(ScreenApi, name, None)), name
            )
        for name in ("index.html", "style.css", "app.js"):
            self.assertTrue((WEB_DIR / name).is_file(), name)
        # 書体など、CSS から読むファイルもそろっている（EXE には web/ ごと入る）
        style = (WEB_DIR / "style.css").read_text(encoding="utf-8")
        for name in re.findall(r'url\("([^"]+)"\)', style):
            self.assertTrue((WEB_DIR / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
