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

from phase2_engine import DataRepository, LiveGameService
from phase2_engine import ai_export
from phase2_engine.screen.app import ScreenApi
from phase2_engine.screen.data import GameScreenData


ROOT = Path(__file__).resolve().parents[1]


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def batter(pid, name, order, position, **stats):
    base = {key: 0 for key in (
        "at_bats", "hits", "doubles", "triples", "home_runs", "rbi", "walks", "hit_by_pitch",
        "strikeouts", "stolen_bases", "sacrifice_bunts")}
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
                {"school_id": team, "inning": 8, "half": "表", "reason": None, "incoming": None,
                 "batting_changes": [], "pitcher_change": {
                     "outgoing": {"player_id": "P2"}, "incoming": {"player_id": "P4", "name": "架空 四郎"}}},
            ],
            "batting": {team: [
                batter("P1", "架空 一郎", 1, "遊→二", at_bats=4, hits=2, doubles=1, walks=1, hit_by_pitch=1),
                batter("P2", "架空 二郎", 2, "投"),            # 打席に立たなかった投手
                batter("P3", "架空 三郎", 2, "守備出場なし", at_bats=1, strikeouts=1),
            ]},
            "pitching": {team: [
                pitcher("P2", "架空 二郎", 21, pitches=98, walks=2, hit_batters=1, strikeouts=6,
                        runs_allowed=2, earned_runs=1, batters_faced=28),
                pitcher("P4", "架空 四郎", 6, pitches=25, strikeouts=2, batters_faced=7),
            ]},
        }

    def test_rows_for_starters_substitutes_and_pitchers(self):
        players = {"P1": SimpleNamespace(academic_year=3), "P4": SimpleNamespace(academic_year=1)}
        rows = ai_export.player_match_rows(
            self.view(), "T1", players, {("T1", "P4"): "勝"}, year=2026, competition_id="C1")
        by_id = {row["player_id"]: row for row in rows}
        self.assertEqual(["P1", "P2", "P3", "P4"], [row["player_id"] for row in rows])
        self.assertTrue(all(row["match_id"] == "M1" and row["school_id"] == "T1" for row in rows))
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

    def test_every_row_uses_only_defined_columns(self):
        names = {name for name, _ in ai_export.player_match_table().columns}
        for row in ai_export.player_match_rows(self.view(), "T1", {}, {}, year=2026, competition_id="C1"):
            self.assertLessEqual(set(row), names)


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


class ReadmeTests(unittest.TestCase):
    def test_required_items(self):
        config = json.loads((ROOT / "config" / "screen" / "screen_v1.json").read_text(encoding="utf-8"))
        bands = json.loads((ROOT / "config" / "abilities" / "ability_scale_v1.json")
                           .read_text(encoding="utf-8"))["display_bands"]
        data = SimpleNamespace(
            config=config, _player_bands=lambda: bands,
            state=SimpleNamespace(reputation=SimpleNamespace(rank_labels=[["S", 0.99], ["E", 0.0]])),
        )
        export = SimpleNamespace(
            data=data, name="架空大会", year=2027, cid="C1", today=date(2027, 7, 20), teams=["T1", "T2"],
            competition={"level": "local", "status_label": "開催中"}, notes=["古い年度の能力は出していない"],
        )
        tables = [ai_export.school_master_table(), ai_export.match_table()]
        tables[0].rows = [{}]
        text = ai_export.readme_text(export, tables)
        for item in (
            "ゲームの中の世界", "架空", "実在の選手名", "補ったり",                    # 1. 架空であること
            "2026年4月", "第107回", "第98回", "実際の記録＋ゲームの中の回数",         # 2. 実際の記録との境
            "2027-07-20", "架空大会", "C1",                                          # 3. 時点と範囲
            "### 学校マスター.csv（1行）", "1行＝1校", "| 夏の代表地区 |",            # 4. 1行の単位と列
            "S 90以上", "km/h", "総合力", f"S {config['ability_ranks']['S']}以上", "評判",
            "4月1日〜翌年3月31日", "翌年3月",                                         # 5. 年度の数え方
            "## 出せなかったもの", "古い年度の能力は出していない",                     # 6. 出せなかったもの
        ):
            self.assertIn(item, text)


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
