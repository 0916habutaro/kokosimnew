"""AI分析用の出力（phase2_engine/ai_export.py）。

列・行の単位・IDの結び付き・空欄・README の必須の項目・フォルダと日本語のファイル名・BOM。
選手・学校は架空の名前で組む。大会の出力は本番のデータで選手なしの小さな進行を使い、名前は見ない。
"""
from __future__ import annotations

import csv
from datetime import date
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from phase2_engine import DataRepository, LiveGameService
from phase2_engine import ai_export
from phase2_engine.screen import player_records
from phase2_engine.screen.app import ScreenApi
from phase2_engine.screen.data import GameScreenData


ROOT = Path(__file__).resolve().parents[1]


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def batter(pid, name, order, position, **stats):
    base = {key: 0 for key in (
        "plate_appearances", "at_bats", "hits", "doubles", "triples", "home_runs", "rbi", "walks",
        "hit_by_pitch", "strikeouts", "stolen_bases", "sacrifice_bunts", "sacrifice_flies")}
    return {"player_id": pid, "name": name, "batting_order": order, "position": position, **base, **stats}


def pitcher(pid, name, outs, **stats):
    base = {key: 0 for key in (
        "pitches", "hits_allowed", "walks", "hit_batters", "strikeouts", "runs_allowed", "earned_runs",
        "batters_faced")}
    whole, rest = divmod(outs, 3)
    return {"player_id": pid, "name": name, "outs": outs,
            "innings": f"{whole} {rest}/3" if rest else str(whole), **base, **stats}


class PlayerMatchRowsTests(unittest.TestCase):
    """試合の画面のデータ（match_detail の形）から、選手ごとの行を組む。"""

    def view(self):
        team = "T1"
        return {
            "match_id": "M1", "match_date": "2026-07-10", "team1_id": team, "team2_id": "T2",
            "lineups": {team: {"players": [
                {"player_id": "P1", "batting_order": 1}, {"player_id": "P2", "batting_order": 2},
            ], "starting_pitcher_id": "P2"}},
            "lineup_changes": [
                {"school_id": team, "inning": 7, "half": "裏", "reason": "pinch_hitter",
                 "incoming": {"player_id": "P3", "name": "架空 三郎"}, "batting_changes": []},
                {"school_id": team, "inning": 8, "half": "裏", "reason": "pinch_runner",
                 "incoming": {"player_id": "P5", "name": "架空 五郎"}, "batting_changes": []},
                {"school_id": team, "inning": 8, "half": "表", "reason": None, "incoming": None,
                 "batting_changes": [], "pitcher_change": {
                     "outgoing": {"player_id": "P2"}, "incoming": {"player_id": "P4", "name": "架空 四郎"}}},
            ],
            "batting": {team: [
                batter("P1", "架空 一郎", 1, "遊→二", plate_appearances=6, at_bats=4, hits=2, doubles=1,
                       walks=1, hit_by_pitch=1),
                batter("P2", "架空 二郎", 2, "投"),            # 打席に立たなかった投手
                batter("P3", "架空 三郎", 2, "守備出場なし", plate_appearances=1, at_bats=1, strikeouts=1),
                batter("P5", "架空 五郎", 3, "守備出場なし", stolen_bases=1),   # 代走で盗塁（打席なし）
                batter("P6", "架空 六郎", 4, "一", plate_appearances=1, sacrifice_flies=1, rbi=1),  # 犠飛だけ
            ]},
            "pitching": {team: [
                pitcher("P2", "架空 二郎", 21, pitches=98, walks=2, hit_batters=1, strikeouts=6,
                        runs_allowed=2, earned_runs=1, batters_faced=28),
                pitcher("P4", "架空 四郎", 6, pitches=25, strikeouts=2, batters_faced=7),
            ]},
        }

    def test_rows_for_starters_substitutes_and_pitchers(self):
        # P4 は連合チームの構成校 U2 の選手（試合に出たチームは代表校 T1）
        players = {"P1": SimpleNamespace(academic_year=3, school_id="T1"),
                   "P4": SimpleNamespace(academic_year=1, school_id="U2")}
        rows = ai_export.player_match_rows(
            self.view(), "T1", players, {("T1", "P4"): "勝"}, year=2026, competition_id="C1")
        by_id = {row["player_id"]: row for row in rows}
        self.assertEqual(["P1", "P2", "P3", "P5", "P6", "P4"], [row["player_id"] for row in rows])
        self.assertTrue(all(row["match_id"] == "M1" and row["team_school_id"] == "T1" for row in rows))
        # school_id は選手自身の学校（名簿にない選手はチームの学校）
        self.assertEqual({"P4": "U2"}, {row["player_id"]: row["school_id"] for row in rows if row["school_id"] != "T1"})
        one = by_id["P1"]
        self.assertEqual(("先発", "", "遊→二", 3), (one["出場"], one["途中出場の回"], one["守備位置"], one["学年"]))
        self.assertEqual((4, 2, 1, 2), (one["打数"], one["安打"], one["二塁打"], one["四死球"]))
        self.assertNotIn("投球回", one)               # 投げていない選手の投手の列は空欄
        two = by_id["P2"]
        self.assertNotIn("打数", two)                 # 打席に立たなかった投手の打撃の列は空欄
        self.assertEqual(("7", 98, 3, 1), (two["投球回"], two["球数"], two["与四死球"], two["自責点"]))
        three = by_id["P3"]
        self.assertEqual(("代打", "7回裏", ""), (three["出場"], three["途中出場の回"], three["守備位置"]))
        self.assertIsNone(three["学年"])              # 名簿にない選手は空欄
        four = by_id["P4"]
        self.assertEqual(("途中出場", "8回表", "2", "勝"),
                         (four["出場"], four["途中出場の回"], four["投球回"], four["勝敗"]))
        self.assertIsNone(four["打順"])
        five = by_id["P5"]
        self.assertEqual(("代走", "8回裏", 1), (five["出場"], five["途中出場の回"], five["盗塁"]))
        self.assertNotIn("打数", five)
        six = by_id["P6"]
        self.assertEqual((0, 1), (six["打数"], six["打点"]))      # 犠飛だけでも打点を出す
        self.assertNotIn("盗塁", by_id["P4"])                    # 打者の記録のない投手は空欄

    def test_every_row_uses_only_defined_columns(self):
        names = {name for name, _ in ai_export.player_match_table().columns}
        for row in ai_export.player_match_rows(self.view(), "T1", {}, {}, year=2026, competition_id="C1"):
            self.assertLessEqual(set(row), names)


class CompetitionRulesTests(unittest.TestCase):
    """大会の出力の決まり（ゲームの状態を変えない・数え方・記録の少ない試合の印）。"""

    def export(self, **attrs):
        export = ai_export.CompetitionExport.__new__(ai_export.CompetitionExport)
        export.__dict__.update(attrs)
        return export

    def test_unfixed_bench_is_not_chosen(self):
        calls = []
        data = SimpleNamespace(_players=lambda season, cid, team: calls.append(team) or {"P1": "選手"})
        season = SimpleNamespace(bench_members={"C1:T1": ("P1",)})
        export = self.export(data=data, season=season, cid="C1")
        self.assertEqual({"P1": "選手"}, export.fixed_bench("T1"))
        self.assertIsNone(export.fixed_bench("T2"))             # まだ決まっていない学校は読まない
        self.assertEqual(["T1"], calls)

    def test_appearances_count_main_entries_only(self):
        data = SimpleNamespace(_series_year=lambda cid, year: year, actual_koshien={})
        export = self.export(data=data, cid="C1", year=2028,
                             main=SimpleNamespace(entrant_school_ids=("T1",)))
        history = {"T1": {"appear": {2026}}, "T2": {"appear": {2027}}}
        self.assertEqual((None, 2, 2026), export._appearances("T1", "", history))
        # 予選だけで敗れたチームは今回を数えない（前回の本大会は残る）
        self.assertEqual((None, 1, 2027), export._appearances("T2", "", history))
        self.assertEqual((None, 0, None), export._appearances("T3", "", history))

    def test_detail_label_uses_stats_not_record_presence(self):
        done = SimpleNamespace(team1_score=None)
        empty = {"has_detail": True, "team1_id": "T1", "team2_id": "T2",
                 "batting": {"T1": [], "T2": []}, "pitching": {"T1": [], "T2": []}}
        self.assertEqual("勝敗のみ", ai_export._detail_label(True, empty, done))
        self.assertEqual("勝敗のみ", ai_export._detail_label(True, None, done))
        self.assertEqual("得点のみ", ai_export._detail_label(True, empty, SimpleNamespace(team1_score=3)))
        full = {**empty, "batting": {"T1": [{"player_id": "P1"}], "T2": []}}
        self.assertEqual("", ai_export._detail_label(True, full, done))
        self.assertEqual("", ai_export._detail_label(False, None, done))


class WriteExportTests(unittest.TestCase):
    def tables(self):
        filled = ai_export.Table("学校マスター", "1行＝1校", [("school_id", "ID"), ("学校名", "校名"), ("空き", "")],
                                 [{"school_id": "S1", "学校名": "架空高", "空き": None},
                                  {"school_id": "S2", "学校名": "架空 第二", "空き": True}])
        empty = ai_export.Table("試合結果", "1行＝1試合", [("match_id", "ID")], [])
        return [filled, empty]

    def test_folder_with_japanese_names_bom_and_no_empty_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = ai_export.folder_name("2026年度夏の大会/架空?", "2026-08-25")
            self.assertEqual("AI分析_2026年度夏の大会架空_2026-08-25", name)
            result = ai_export.write_export(tmp, name, self.tables(),
                                            lambda written: "# README\n" + "".join(t.file_name for t in written))
            folder = Path(tmp) / name
            self.assertEqual(str(folder), result["path"])
            self.assertEqual(["README.md", "学校マスター.csv"], result["files"])
            self.assertEqual(["README.md", "学校マスター.csv"], sorted(p.name for p in folder.iterdir()))
            data = (folder / "学校マスター.csv").read_bytes()
            self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
            self.assertTrue((folder / "README.md").read_bytes().startswith(b"\xef\xbb\xbf"))
            rows = read_csv(folder / "学校マスター.csv")
            # 空欄は空文字、真は「有」、空白はまとめる
            self.assertEqual([{"school_id": "S1", "学校名": "架空高", "空き": ""},
                              {"school_id": "S2", "学校名": "架空 第二", "空き": "有"}], rows)
            # 同じ名前のフォルダがあれば別の名前にする（上書きしない）
            again = ai_export.write_export(tmp, name, self.tables(), lambda written: "")
            self.assertEqual(str(folder) + "_2", again["path"])

    def test_nothing_to_write_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                ai_export.write_export(tmp, "x", [self.tables()[1]], lambda written: "")
            self.assertEqual([], list(Path(tmp).iterdir()))


class PlayerStatRowsTests(unittest.TestCase):
    """選手成績.csv：記録の画面の個人の記録の集計から、1選手×1大会の行。"""

    def data(self):
        tally = player_records.PlayerTally(year=2026)
        # 打撃：試合・打席・打数・安打・本塁打・打点・盗塁 ／ 投手：試合・アウト・自責点・奪三振・勝利
        tally.batters = {"2026|C1|S1|P1": [3, 12, 10, 4, 1, 3, 2], "2026|C1|S1|P2": [2, 5, 0, 0, 0, 0, 0],
                         "2026|C2|S1|P1": [1, 4, 4, 1, 0, 0, 0], "2026|C1|S2|P9": [1, 3, 3, 0, 0, 0, 0]}
        tally.pitchers = {"2026|C1|S1|P2": [2, 26, 3, 9, 1], "2026|C1|S1|P3": [1, 2, 0, 1, 0]}
        tally.grades = {"2026|P1": 3, "2026|P2": 2}
        names = {(2026, "S1", "P1"): "架空 一郎", (2026, "S1", "P2"): "架空 二郎", (2025, "S1", "P3"): "架空 三郎"}
        lookup = SimpleNamespace(name=lambda year, school, player: names.get((year, school, player), ""))
        return SimpleNamespace(
            player_tallies=lambda: {2026: tally}, _roster_lookup=lambda: lookup,
            competition_display_name=lambda year, cid: f"架空大会{cid}", names=lambda sid: f"架空高{sid}",
            # C2 では S1 が S2 を代表校とする連合チームで出た
            _union_teams=lambda year, cid: (SimpleNamespace(lead="S2", schools=("S2", "S1")),) if cid == "C2" else ())

    def test_one_row_per_player_and_competition(self):
        rows = ai_export.player_stat_rows(self.data(), years={2026}, competition_id="C1",
                                          school_ok=lambda sid: sid == "S1")
        rows = {row["player_id"]: row for row in rows}
        self.assertEqual({"P1", "P2", "P3"}, set(rows))                 # ほかの大会・学校は入れない
        one = rows["P1"]
        self.assertEqual((2026, "C1", "架空大会C1", "S1", "架空高S1", "架空 一郎", 3, 3),
                         (one["year"], one["competition_id"], one["大会名"], one["school_id"], one["学校名"],
                          one["選手名"], one["学年"], one["試合数"]))
        self.assertEqual((12, 10, 4, ".400", 1, 3, 2), tuple(one[k] for k in (
            "打席", "打数", "安打", "打率", "本塁打", "打点", "盗塁")))
        self.assertNotIn("登板数", one)                                  # 投げていない
        two = rows["P2"]
        self.assertEqual(("", 2, "8 2/3", 1, 9, 3, "3.12"), tuple(two[k] for k in (
            "打率", "登板数", "投球回", "勝利", "奪三振", "自責点", "防御率")))
        # 投げただけの選手（打撃の記録なし）。名簿は前の年度から引く（3月の大会）
        three = rows["P3"]
        self.assertEqual(("架空 三郎", None, 1, "0 2/3", "0.00"), (
            three["選手名"], three["学年"], three["試合数"], three["投球回"], three["防御率"]))
        self.assertNotIn("打数", three)

    def test_all_competitions_of_a_school(self):
        rows = ai_export.player_stat_rows(self.data(), school_ok=lambda sid: sid == "S1")
        self.assertEqual({("C1", "P1", "S1"), ("C1", "P2", "S1"), ("C1", "P3", "S1"), ("C2", "P1", "S2")},
                         {(row["competition_id"], row["player_id"], row["team_school_id"]) for row in rows})
        self.assertEqual({"S1"}, {row["school_id"] for row in rows})


class FeederTests(unittest.TestCase):
    """全国大会の範囲に、出場校がこの大会に出るまでに戦った予選の大会の試合を足す。"""

    @staticmethod
    def result(cid, segment, level, kind="", day="2026-07-01"):
        return {"competition_id": cid, "segment": segment, "level": level, "type": kind, "first_date": day}

    def export(self, competition_type, results):
        return SimpleNamespace(
            row={"competition_type": competition_type}, cid="NAT", year=2026,
            schools=lambda: list(results), data=SimpleNamespace(_results=lambda year: results))

    def test_feeder_competitions_by_kind(self):
        results = {
            "S1": [self.result("SPRING_PREF", "spring", "local", day="2026-04-10"),
                   self.result("SUMMER_LOCAL", "summer", "local"), self.result("NAT", "summer", "national"),
                   self.result("AUTUMN_PREF", "autumn", "prefectural", day="2026-09-10"),
                   self.result("AUTUMN_REG", "autumn", "regional", day="2026-10-20"),
                   self.result("JINGU", "autumn", "national", "national_autumn_championship", day="2026-11-14")],
            "S2": [self.result("SUMMER_LOCAL2", "summer", "local", day="2026-07-05"),
                   self.result("AUTUMN_PREF2", "autumn", "prefectural", day="2026-09-12")],
        }
        feeders = ai_export.CompetitionExport.feeder_competitions
        self.assertEqual([("SUMMER_LOCAL", {"S1"}), ("SUMMER_LOCAL2", {"S2"})],
                         feeders(self.export("national_championship", results)))
        self.assertEqual(["AUTUMN_PREF", "AUTUMN_PREF2", "AUTUMN_REG", "JINGU"],
                         [cid for cid, _ in feeders(self.export("national_invitational", results))])
        self.assertEqual([("AUTUMN_REG", {"S1"})], feeders(self.export("national_autumn_championship", results)))
        self.assertEqual([], feeders(self.export("prefectural_tournament", results)))

    def test_feeder_rows_only_entrants(self):
        """予選の行は出場校の試合と選手だけで、大会の種類は「予選」、強さの順位は空欄。"""
        made = []

        class Part:
            def __init__(self, data, year, cid, focus=()):
                made.append((cid, set(focus)))

            def details(self):
                return {}

            def match_rows(self, details):
                return [{"match_id": "M1", "大会の種類": "本大会", "先攻 強さの順位（出場校の中）": 3}]

            def player_match_rows(self, details):
                return [{"school_id": "S1", "player_id": "P1"}, {"school_id": "OTHER", "player_id": "P9"}]

        stats = [{"school_id": "S1", "player_id": "P1", "試合数": 2}]
        export = SimpleNamespace(year=2026, data=SimpleNamespace(),
                                 feeder_competitions=lambda: [("LOCAL", {"S1"})])
        feeder_rows = ai_export.CompetitionExport.feeder_rows
        with mock.patch.object(ai_export, "CompetitionExport", Part), \
                mock.patch.object(ai_export, "player_stat_rows",
                                  lambda data, **kw: [row for row in stats if kw["school_ok"](row["school_id"])]):
            (matches, players, rows), = list(feeder_rows(export))
        self.assertEqual([("LOCAL", {"S1"})], made)
        self.assertEqual(("予選", None), (matches[0]["大会の種類"], matches[0]["先攻 強さの順位（出場校の中）"]))
        self.assertEqual(["P1"], [row["player_id"] for row in players])
        self.assertEqual({"予選"}, {row["大会の種類"] for row in players + rows})

    def test_winner_next_matches_from_runtime(self):
        """勝者の進む試合：本大会は next_match_id、予選のトーナメントは後の試合の出場元から。"""
        from phase2_engine.premain_runtime_common import RuntimePreMainMatch, winner_source
        from phase2_engine.tournament_runtime import RuntimeBracketMatch, winner_next_matches

        def bracket(match_id, following=""):
            return RuntimeBracketMatch(match_id=match_id, competition_id="C", stage_id="S", round_no=1,
                                       round_name="", match_no_in_round=1, next_match_id=following)

        def block(match_id, source1="", source2=""):
            return RuntimePreMainMatch(match_id=match_id, competition_id="C", stage_id="S", stage_code="Q",
                                       phase_code="KO", round_no=1, source1=source1, source2=source2)

        runtime = {"main": {"F": bracket("F"), "SF1": bracket("SF1", "F"), "SF2": bracket("SF2", "F")},
                   "blocks": [{"B1": block("B1", "team:S1", "team:S2"), "B2": block("B2", "team:S3", "team:S4"),
                               "B3": block("B3", winner_source("B1"), winner_source("B2"))}]}
        self.assertEqual({"SF1": "F", "SF2": "F", "B1": "B3", "B2": "B3"}, winner_next_matches(runtime))

    def test_winner_next_matches_after_redraw(self):
        """抽選で組む回戦へ進む試合：抽選の前は空欄、抽選の後は勝者が入った試合（最初の組み合わせではない）。"""
        from phase2_engine.tournament_runtime import MainTournamentRuntimeState, RuntimeBracketMatch

        def match(match_id, round_no, following="", team1="", team2="", winner=""):
            return RuntimeBracketMatch(match_id=match_id, competition_id="C", stage_id="S", round_no=round_no,
                                       round_name="", match_no_in_round=1, next_match_id=following,
                                       team1=team1, team2=team2, winner=winner)

        matches = {m.match_id: m for m in (
            match("R1-1", 1, "R2-1", "A", "B", "A"), match("R1-2", 1, "R2-1", "C", "D", "D"),
            match("R1-3", 1, "R2-2", "E", "F", "E"), match("R1-4", 1, "R2-2", "G", "H"),
            match("R2-1", 2, "F"), match("R2-2", 2, "F"), match("F", 3))}
        state = SimpleNamespace(matches=matches, redraw_rounds={2: 1},
                                match_ids_by_round={1: ["R1-1", "R1-2", "R1-3", "R1-4"], 2: ["R2-1", "R2-2"], 3: ["F"]})
        links = MainTournamentRuntimeState.winner_next_matches
        # 抽選の前（1回戦が終わっていない）：抽選で組む2回戦へ進む試合は空欄
        self.assertEqual({"R2-1": "F", "R2-2": "F"}, links(state))
        # 抽選の後：A と E、D と G が対戦（最初の組み合わせの R2-1〈A・D〉とは違う）
        matches["R1-4"].winner = "G"
        matches["R2-1"].team1, matches["R2-1"].team2 = "A", "E"
        matches["R2-2"].team1, matches["R2-2"].team2 = "D", "G"
        self.assertEqual({"R1-1": "R2-1", "R1-2": "R2-2", "R1-3": "R2-1", "R1-4": "R2-2", "R2-1": "F", "R2-2": "F"},
                         links(state))


class TopRecordRowsTests(unittest.TestCase):
    """大会別上位記録.csv：全国・地区大会はベスト8以上、都道府県の大会はベスト4以上。確定した大会だけ。"""

    def test_rows_by_level(self):
        def result(cid, finish, day, **extra):
            return {"competition_id": cid, "finish": finish, "first_date": day, **extra}

        results = {2026: {
            "S1": [result("PREF", "ベスト4", "2026-04-10"), result("LOCAL", "ベスト8", "2026-07-01"),
                   result("KOSHIEN", "ベスト8", "2026-08-06"), result("REG", "予選敗退", "2026-10-01")],
            "S2": [result("REG", "優勝", "2026-10-01", union_lead="S3"), result("LOCAL", "ベスト16", "2026-07-01")],
        }}
        data = SimpleNamespace(
            _results=lambda year: results[year], names=lambda sid: f"架空高{sid}", prefectures={"90": "架空県"},
            competition_display_name=lambda year, cid: f"架空大会{cid}", state=SimpleNamespace(seasons={}),
            service=SimpleNamespace(repo=SimpleNamespace(
                schools={sid: {"prefecture_code": "90"} for sid in ("S1", "S2", "S3")},
                competitions={"PREF": {"competition_level": "prefectural"}, "LOCAL": {"competition_level": "local"},
                              "REG": {"competition_level": "regional"}, "KOSHIEN": {"competition_level": "national"}})))
        rows = ai_export.top_record_rows(data, [2026])
        self.assertEqual([("PREF", "都道府県", "ベスト4", "S1", "S1"), ("KOSHIEN", "全国", "ベスト8", "S1", "S1"),
                          ("REG", "地区", "優勝", "S2", "S3")],
                         [(r["competition_id"], r["段階"], r["成績"], r["school_id"], r["team_school_id"]) for r in rows])
        self.assertEqual({name for name, _ in ai_export.top_record_table().columns}, set(rows[0]))
        # 学校で絞る
        self.assertEqual({"S2"}, {r["school_id"] for r in ai_export.top_record_rows(
            data, [2026], school_ok=lambda sid: sid == "S2")})
        # 進行中の年度：記録の画面で「完了」でない大会（途中で敗れた学校）は入れない
        data.state.seasons = {2026: object()}
        with mock.patch.object(ai_export, "competition_status",
                               lambda season, cid: "進行中" if cid == "KOSHIEN" else "完了"):
            self.assertNotIn("KOSHIEN", {r["competition_id"] for r in ai_export.top_record_rows(data, [2026])})


class YearRecordRowsTests(unittest.TestCase):
    """年度別記録.csv：全国大会（夏の甲子園・選抜・神宮）の本大会の出場校を起点に、大会の順・成績の上から。"""

    def test_rows(self):
        def result(cid, finish, score, day, **extra):
            return {"competition_id": cid, "finish": finish, "score": score, "first_date": day, **extra}

        results = {2026: {
            "S1": [result("PREF", "優勝", 1006, "2026-07-01"), result("SUMMER", "ベスト8", 3004, "2026-08-06"),
                   result("SPRING", "準決勝進出（勝ち残り）", 3005, "2027-03-19")],
            "S2": [result("SUMMER", "優勝", 3006, "2026-08-06"), result("JINGU", "2回戦敗退", 3002, "2026-11-14")],
            "S3": [result("SPRING", "1回戦敗退", 3001, "2027-03-20", union_lead="S4")],
            "S4": [result("SPRING", "1回戦敗退", 3001, "2027-03-20", union_lead="S4")],
        }}
        names = {"SUMMER": "第200回架空選手権大会", "SPRING": "第150回架空選抜大会", "JINGU": "第80回架空神宮大会"}
        data = SimpleNamespace(
            _results=lambda year: results[year], _years=lambda: [2026], names=lambda sid: f"架空高{sid}",
            prefectures={"90": "架空県"},
            state=SimpleNamespace(current_date=date(2027, 3, 25), seasons={2026: SimpleNamespace(competitions={})}),
            competition_display_name=lambda year, cid: names.get(cid, cid),
            _basis_labels=lambda year, cid: {"S4": "21世紀枠"} if cid == "SPRING" else {},
            service=SimpleNamespace(repo=SimpleNamespace(
                schools={sid: {"prefecture_code": "90"} for sid in ("S1", "S2", "S3", "S4", "S5")},
                competitions={
                    "PREF": {"competition_level": "local", "competition_type": "summer_local_qualifier"},
                    "SUMMER": {"competition_level": "national", "competition_type": "national_championship"},
                    "SPRING": {"competition_level": "national", "competition_type": "national_invitational"},
                    "JINGU": {"competition_level": "national", "competition_type": "national_autumn_championship"},
                })))
        export = ai_export.HistoryExport(data)
        self.assertEqual([(2026, "SUMMER"), (2026, "JINGU"), (2026, "SPRING")], export.national_competitions())

        def part(cid, teams, unions=None):
            return SimpleNamespace(year=2026, cid=cid, teams=teams,
                                   members_of=lambda team: (unions or {}).get(team, (team,)))

        parts = [part("SUMMER", ["S1", "S2"]), part("JINGU", ["S2"]),
                 # 選抜は進行中：S1 は勝ち残り、S5 は初戦前（成績なし）
                 part("SPRING", ["S1", "S4", "S5"], {"S4": ("S4", "S3")})]
        with mock.patch.object(ai_export, "competition_status",
                               lambda season, cid: "進行中" if cid == "SPRING" else "完了"):
            rows = export.year_record_rows(parts)
        self.assertEqual(
            [("夏の甲子園", "第200回", "優勝", "完了", "S2", "一般"), ("夏の甲子園", "第200回", "ベスト8", "完了", "S1", "一般"),
             ("神宮", "第80回", "2回戦敗退", "完了", "S2", "一般"),
             ("選抜", "第150回", "1回戦敗退", "進行中", "S3", "21世紀枠"),
             ("選抜", "第150回", "1回戦敗退", "進行中", "S4", "21世紀枠"),
             ("選抜", "第150回", "", "進行中", "S1", "一般"), ("選抜", "第150回", "", "進行中", "S5", "一般")],
            [(r["大会"], r["回"], r["成績"], r["大会の状況"], r["school_id"], r["出場枠"]) for r in rows])
        self.assertEqual({name for name, _ in ai_export.year_record_table().columns}, set(rows[0]))
        self.assertEqual("S4", rows[3]["team_school_id"])


class CoachRowsTests(unittest.TestCase):
    """監督履歴.csv：監督の画面と同じ在任期間・大会の記録から、1監督×1在任期間の行。"""

    def test_rows_per_tenure(self):
        def record(year, cid, school, category, *, appearance=False, finish=None, depth=0, day="2026-08-10"):
            return {"year": year, "competition_id": cid, "school_id": school, "category": category,
                    "competition_name": f"架空大会{cid}", "appearance": appearance, "personal_finish": finish,
                    "depth": depth, "first_game_date": day, "decision_date": day}

        person = {
            "name": "架空 監督",
            "abilities": [{"label": label, "value": 50 + index}
                          for index, (_, label, _) in enumerate(ai_export.COACH_ABILITY_LABELS)],
            "periods": [
                {"school_id": "S1", "current_school_name": "架空高", "start_date": "2020-04-01",
                 "end_date": "2027-04-01", "last_day": "2027-03-31", "tenure_years": 7, "status": "異動"},
                {"school_id": "S2", "current_school_name": "架空第二", "start_date": "2027-04-01",
                 "end_date": None, "tenure_years": 1, "status": "現任"},
            ],
            "tournament_record": {"records": [
                record(2026, "K1", "S1", "summer_koshien", appearance=True, finish="ベスト4", depth=25),
                record(2026, "K2", "S1", "spring_koshien", appearance=True, finish="ベスト8", depth=12,
                       day="2027-03-25"),
                record(2026, "L1", "S1", "summer_local", finish="優勝", depth=100, day="2026-07-25"),
                record(2027, "K3", "S2", "summer_koshien", appearance=True, day="2027-08-08"),
            ]},
        }
        data = SimpleNamespace(coach_tenures=lambda ids: {"C1": person} if list(ids) == ["C1"] else {})
        rows = ai_export.coach_rows(data, ["C1"])
        self.assertEqual(2, len(rows))
        first, second = rows
        self.assertEqual(("C1", "架空 監督", "S1", "架空高", 2020, 2026, 7, "異動"), tuple(first[k] for k in (
            "coach_id", "監督名", "school_id", "学校名", "着任年度", "退任年度", "在任年数", "状態")))
        self.assertEqual((2, "夏の甲子園 ベスト4", "架空大会L1"), (
            first["在任中の甲子園出場回数"], first["在任中の甲子園の最高成績"], first["在任中の優勝"]))
        # ほかの学校の在任期間の記録は入れない。在任中は退任日・退任年度が空欄
        self.assertEqual((1, "", "", "", None), (
            second["在任中の甲子園出場回数"], second["在任中の甲子園の最高成績"], second["在任中の優勝"],
            second["退任日"], second["退任年度"]))
        label = ai_export.COACH_ABILITY_LABELS[0][1]
        self.assertEqual(50, first[label])
        self.assertEqual({name for name, _ in ai_export.coach_table().columns}, set(first))
        # 書き出した大会が甲子園で初戦の前：今の在任期間の出場回数に足す（同じ大会は2回数えない）
        upcoming = ai_export.coach_rows(data, ["C1"], upcoming={("C1", "S2"): (2027, "K4"), ("C1", "S1"): (2026, "K9")})
        # S1 の在任期間は終わっているので足さない。S2（在任中）は K3 に K4 を足して2
        self.assertEqual([2, 2], [row["在任中の甲子園出場回数"] for row in upcoming])
        self.assertEqual(1, ai_export.coach_rows(data, ["C1"], upcoming={("C1", "S2"): (2027, "K3")})[1][
            "在任中の甲子園出場回数"])
        # 学校の範囲：その学校での在任期間だけ
        self.assertEqual(["S1"], [row["school_id"] for row in ai_export.coach_rows(
            data, ["C1"], school_ok=lambda school: school == "S1")])


class AbilityColumnTests(unittest.TestCase):
    def test_holders_per_item(self):
        """能力の列の説明は項目ごと。投手だけ・捕手だけの能力はその項目にだけ書く（画面の定義から）。"""
        bands = json.loads((ROOT / "config" / "abilities" / "ability_scale_v1.json")
                           .read_text(encoding="utf-8"))["display_bands"]
        columns = dict(ai_export.player_ability_table(bands).columns)
        pitcher = ai_export.PITCHER_LABELS[1][1]
        catcher = ai_export.CATCHER_LABELS[0][1]
        batter = ai_export.BATTER_LABELS[0][1]
        self.assertIn("投手の選手だけ", columns[pitcher])
        self.assertIn("投手の選手だけ", columns[f"{pitcher}_段階"])
        self.assertIn("捕手の選手だけ", columns[catcher])
        self.assertIn("全員", columns[batter])
        self.assertNotIn("だけ", columns[batter] + columns[f"{batter}_段階"])
        self.assertIn("km/h", columns[ai_export.PITCHER_LABELS[0][1]])


class ReadmeTests(unittest.TestCase):
    def test_required_items(self):
        config = json.loads((ROOT / "config" / "screen" / "screen_v1.json").read_text(encoding="utf-8"))
        bands = json.loads((ROOT / "config" / "abilities" / "ability_scale_v1.json")
                           .read_text(encoding="utf-8"))["display_bands"]
        data = SimpleNamespace(
            config=config, _player_bands=lambda: bands,
            state=SimpleNamespace(reputation=SimpleNamespace(rank_labels=[["S", 0.99], ["E", 0.0]])),
            prefectures={"90": "架空県"},
        )
        export = SimpleNamespace(
            repo=None, data=data, name="架空大会", year=2027, cid="C1", today=date(2027, 7, 20), teams=["T1", "T2"],
            competition={"level": "local", "status_label": "開催中"}, notes=["古い年度の能力は出していない"],
            point="大会開始時（2027-07-10）", title="架空大会（2027年度）",
        )
        export.snapshot = {"taken_on": "2027-07-10"}
        export.point_line = lambda: ai_export.CompetitionExport.point_line(export)
        data.competition_display_name = lambda year, cid: f"架空予選{cid}"
        export.feeder_competitions = lambda: [("F1", {"T1"}), ("F2", {"T2"})]
        export.feeder_lines = lambda: ai_export.CompetitionExport.feeder_lines(export)
        export.scope_lines = lambda: ai_export.CompetitionExport.scope_lines(export)
        tables = [ai_export.school_master_table(), ai_export.match_table(), ai_export.school_strength_table()]
        tables[0].rows = [{}]
        # 架空の地区：秋・春に1県だけ
        single = {("R1", "autumn"): "90", ("R1", "spring"): "90"}
        with mock.patch.object(ai_export, "single_prefecture_regions", lambda repo: single):
            text = ai_export.readme_text(export, tables)
        for item in (
            "ゲームの中の世界", "架空", "実在の選手名", "補ったり",                    # 1. 架空であること
            "2026年4月", "第107回", "第98回", "実際の記録＋ゲームの中の回数",         # 2. 実際の記録との境
            "2027-07-20", "架空大会", "C1", "大会開始時（2027-07-10）",              # 3. 時点と範囲
            "### 学校マスター.csv（1行）", "1行＝1校", "| 夏の代表地区 |",            # 4. 1行の単位と列
            "S 90以上", "km/h", "総合力", f"S {config['ability_ranks']['S']}以上", "評判",
            "4月1日〜翌年3月31日", "翌年3月",                                         # 5. 年度の数え方
            "## 出せなかったもの", "古い年度の能力は出していない",                     # 6. 出せなかったもの
            "架空県の春季・秋季の地区大会）は県大会と同じに扱い", "2026年度）の春の地区大会",  # 直前の県大会
            "連合チームは team_school_id",                                            # 連合チームの結び付け
            "まだ決まっていない", "保存していない", "当てはまらない",                    # 空欄の3つの意味
            "大会が始まる日の、その日の試合の前の値です",                               # 大会開始時の値の説明
            "予選の勝ち上がり：出場校がこの大会に出るまでに戦った予選の大会（2大会：架空予選F1、架空予選F2）",
        ):
            self.assertIn(item, text)
        # 書き出した時点の値（大会開始時の値がない今の年度の大会）・値なしは、時点の説明を分ける
        export.point = "書き出した時点（2027-07-20）"
        self.assertIn("今の部員から計算した値です。学校戦力.csv・選手能力.csv の competition_id はこの大会（C1）",
                      ai_export.CompetitionExport.point_line(export))
        # 値なし：理由は年度の違いと名簿がないことで分ける
        export.snapshot = None
        export.no_values_reason = lambda: ai_export.CompetitionExport.no_values_reason(export)
        export.current = False
        self.assertIn("今の年度の大会でもない", ai_export.CompetitionExport.point_line(export))
        export.current = True
        data.state.rosters = None
        line = ai_export.CompetitionExport.point_line(export)
        self.assertIn("選手の名簿がない", line)
        self.assertNotIn("今の年度の大会でもない", line)
        # 能力・強さの見方は、学校戦力・選手能力を出したときだけ
        with mock.patch.object(ai_export, "single_prefecture_regions", lambda repo: single):
            self.assertNotIn("## 能力・強さの見方", ai_export.readme_text(export, tables[:2]))


class CompetitionExportTests(unittest.TestCase):
    """本番のデータで選手なしの進行（速い）。大会を1つ終えてから画面の入口で書き出す。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        repo = DataRepository(ROOT / "data")
        service = LiveGameService(repo, ROOT / "data", save_root=cls.tmp.name, autosave_after_action=False)
        session = service.new_game("ai", rng_seed=20261207, save_initial=False)
        cls.data = GameScreenData(service, session)
        competition = cls.data.active_competitions()[0]
        cls.data.advance("competition_end", competition_id=competition["competition_id"],
                         school_year=competition["school_year"])
        cls.competition = competition

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def export(self, folder):
        api = ScreenApi(self.data, folder_dialog=lambda directory: (str(folder),))
        return api.export_ai("competition", {
            "school_year": self.competition["school_year"],
            "competition_id": self.competition["competition_id"],
        })

    def test_files_link_by_ids(self):
        with tempfile.TemporaryDirectory() as out:
            result = self.export(out)
            self.assertNotIn("error", result)
            folder = Path(result["path"])
            self.assertTrue(folder.name.startswith("AI分析_"))
            self.assertIn("README.md", result["files"])
            for name in ("学校マスター.csv", "大会出場校.csv", "試合結果.csv"):
                self.assertIn(name, result["files"])
            # 行のないファイルは作らない（選手なしの進行では個人成績・能力がない）
            self.assertEqual(sorted(result["files"]), sorted(p.name for p in folder.iterdir()))
            for name in result["files"]:
                if name.endswith(".csv"):
                    self.assertTrue(read_csv(folder / name))
            master = {row["school_id"] for row in read_csv(folder / "学校マスター.csv")}
            entrants = read_csv(folder / "大会出場校.csv")
            matches = read_csv(folder / "試合結果.csv")
            teams = {row["school_id"] for row in entrants}
            self.assertLessEqual(teams, master)
            for row in entrants:
                self.assertEqual(self.competition["competition_id"], row["competition_id"])
                self.assertTrue(row["最終成績"])
                self.assertLessEqual(set(filter(None, row["連合の構成校"].split("／"))), master)
            keys = [(row["year"], row["competition_id"], row["match_id"]) for row in matches]
            self.assertEqual(len(keys), len(set(keys)))
            for row in matches:
                self.assertLessEqual({row["先攻 school_id"], row["後攻 school_id"]}, teams)
                self.assertEqual("終了", row["状態"])
                self.assertIn(row["勝者 school_id"], (row["先攻 school_id"], row["後攻 school_id"]))
                # 得点の記録のない試合（ゲーム開始前に処理した試合など）は印を付ける
                self.assertTrue(row["先攻 得点"].isdigit() or row["詳細"] == "勝敗のみ")
                # 都道府県の大会には予選の大会の行はない
                self.assertEqual("本大会", row["大会の種類"])
            # 勝者の進む試合は同じ大会の試合。決勝は空欄
            following = [row["勝者の進む試合"] for row in matches if row["勝者の進む試合"]]
            self.assertTrue(following)
            self.assertLessEqual(set(following), {match_id for _, _, match_id in keys})
            self.assertEqual({""}, {row["勝者の進む試合"] for row in matches if row["回戦"] == "決勝"})
            if "試合の個人成績.csv" in result["files"]:
                for row in read_csv(folder / "試合の個人成績.csv"):
                    self.assertIn((row["year"], row["competition_id"], row["match_id"]), keys)
            # 「−」で空欄を書かない
            for name in result["files"]:
                if name.endswith(".csv"):
                    self.assertNotIn("−", (folder / name).read_text(encoding="utf-8-sig"))
            readme = (folder / "README.md").read_text(encoding="utf-8-sig")
            for name in result["files"]:
                if name.endswith(".csv"):
                    self.assertIn(f"### {name}", readme)

    def test_coach_history_of_entrants(self):
        """出場校の監督の在任がそろい、大会の記録は監督の画面と同じものを使う。"""
        with tempfile.TemporaryDirectory() as out:
            folder = Path(self.export(out)["path"])
            schools = {row["school_id"] for row in read_csv(folder / "学校マスター.csv")}
            coaches = read_csv(folder / "監督履歴.csv")
        current = {row["school_id"] for row in coaches if row["状態"] == "現任"}
        self.assertLessEqual(schools, current)
        coach_id = coaches[0]["coach_id"]
        self.assertEqual(self.data.coach(coach_id)["tournament_record"],
                         self.data.coach_tenures([coach_id])[coach_id]["tournament_record"])

    def test_school_scope(self):
        """学校の範囲：その学校の行だけ。大会の範囲と同じ列で、試合は学校の画面の試合と同じ数。"""
        cid, year = self.competition["competition_id"], self.competition["school_year"]
        sid = next(school for school, results in self.data._results(year).items()
                   if any(r["competition_id"] == cid and r["finish"] == "優勝" for r in results))
        with tempfile.TemporaryDirectory() as out:
            api = ScreenApi(self.data, folder_dialog=lambda directory: (str(out),))
            result = api.export_ai("school", {"school_id": sid})
            self.assertNotIn("error", result)
            folder = Path(result["path"])
            self.assertEqual([sid], [row["school_id"] for row in read_csv(folder / "学校マスター.csv")])
            self.assertEqual({sid}, {row["school_id"] for row in read_csv(folder / "大会出場校.csv")})
            matches = read_csv(folder / "試合結果.csv")
            self.assertTrue(all(sid in (row["先攻 school_id"], row["後攻 school_id"]) for row in matches))
            self.assertEqual(sum(len(self.data.school_matches(sid, y)["matches"]) for y in self.data._years()),
                             len([row for row in matches if row["状態"] == "終了"]))
            # 個人成績はこの学校の選手だけ（選手成績.csv と同じ範囲。選手なしの進行では個人成績がない）
            if (folder / "試合の個人成績.csv").exists():
                self.assertEqual({sid}, {row["school_id"] for row in read_csv(folder / "試合の個人成績.csv")})
            top = read_csv(folder / "大会別上位記録.csv")
            self.assertIn((cid, "優勝"), {(row["competition_id"], row["成績"]) for row in top})
            coaches = read_csv(folder / "監督履歴.csv")
            self.assertEqual({sid}, {row["school_id"] for row in coaches})
            self.assertIn("現任", {row["状態"] for row in coaches})
            readme = (folder / "README.md").read_text(encoding="utf-8-sig")
            self.assertIn(f"school_id {sid}", readme)
            self.assertIn("### 大会別上位記録.csv", readme)
            self.assertIn("この学校の選手だけ", readme)
            self.assertIn("この学校での在任期間だけ", readme)
            self.assertIn("error", api.export_ai("school", {"school_id": "NO_SUCH"}))

    def test_school_scope_includes_competition_before_its_first_match(self):
        """組み合わせが決まってまだ試合をしていない大会も、学校の範囲の出場校・試合に入る。"""
        year = self.competition["school_year"]
        season = self.data.state.seasons[year]
        results = self.data._results(year)
        found = next(((row.team1_id, cid) for cid, scheduled in season.competitions.items()
                      for row in scheduled.matches.values()
                      if row.team1_id and row.team2_id and row.team1_score is None
                      and not any(r["competition_id"] == cid for r in results.get(row.team1_id, ()))
                      and self.data.union(row.team1_id, cid, year) is None), None)
        if found is None:
            self.skipTest("組み合わせが決まってまだ試合をしていない大会がない")
        sid, cid = found
        with tempfile.TemporaryDirectory() as out:
            api = ScreenApi(self.data, folder_dialog=lambda directory: (str(out),))
            folder = Path(api.export_ai("school", {"school_id": sid})["path"])
            self.assertIn(cid, {row["competition_id"] for row in read_csv(folder / "大会出場校.csv")})
            self.assertIn((cid, "未実施"), {(row["competition_id"], row["状態"])
                                            for row in read_csv(folder / "試合結果.csv")})

    def test_history_scope_without_national_results(self):
        """歴史の範囲：全国大会・地区大会の結果がまだなければ、書き出すものがないと返す（空のフォルダを作らない）。"""
        with tempfile.TemporaryDirectory() as out:
            api = ScreenApi(self.data, folder_dialog=lambda directory: (str(out),))
            self.assertIn("error", api.export_ai("history", {}))
            self.assertEqual([], list(Path(out).iterdir()))

    def test_cancel_and_unknown_scope(self):
        api = ScreenApi(self.data, folder_dialog=lambda directory: None)
        self.assertEqual({"cancelled": True}, api.export_ai("competition", {}))
        with tempfile.TemporaryDirectory() as out:
            api = ScreenApi(self.data, folder_dialog=lambda directory: out)
            self.assertIn("error", api.export_ai("unknown", {}))
            self.assertIn("error", api.export_ai("competition", {
                "school_year": self.competition["school_year"], "competition_id": "NO_SUCH"}))
            self.assertEqual([], list(Path(out).iterdir()))


if __name__ == "__main__":
    unittest.main()
