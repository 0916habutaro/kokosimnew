"""大会が始まるときの戦力・能力（phase2_engine/competition_snapshots.py）。

架空の学校・選手の小さな状態で、残す日・残す学校・セーブで履歴に書いて手放すこと・
都道府県の大会の選手を大会が終わったら絞ること・書き出しが残した値を読むことを確かめる。
"""
from __future__ import annotations

import base64
from datetime import date
import pickle
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from phase2_engine import ai_export, competition_snapshots as snapshots
from phase2_engine.career_state import CareerState
from phase2_engine.historical_match_archive import HistoricalMatchArchive


DAY = date(2026, 7, 10)
# 架空の地区：REG-ONE は秋に1都道府県（コード 90）だけ、REG-MANY は複数
SINGLE_REGIONS = {("REG-ONE", "autumn"): "90"}


def setUpModule():
    patcher = mock.patch.object(snapshots, "single_prefecture_regions", lambda repo: SINGLE_REGIONS)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def match(match_id, day, team1, team2, status="pending"):
    return SimpleNamespace(match_id=match_id, match_date=day, team1_id=team1, team2_id=team2, status=status)


def competition(*matches, entrants=(), listed=()):
    return SimpleNamespace(
        matches={row.match_id: row for row in matches},
        runtime=SimpleNamespace(entrant_school_ids=tuple(listed),
                                main_runtime=SimpleNamespace(entrant_school_ids=tuple(entrants))),
    )


def player(pid, school, grade=3, position="P"):
    return SimpleNamespace(
        player_id=pid, school_id=school, display_name=f"架空 {pid}", academic_year=grade,
        hometown_prefecture_code="13", throws="R", bats="L", primary_position=position,
        entry_year=2027 - grade, roster_no=int(pid[1:]),
    )


class FakeAbilities:
    """画面の SchoolAbilities の代わり（学校の値は部員の人数から）。"""

    def __init__(self):
        self.computed = []

    def today(self):
        return DAY

    def compute(self, members, year, seed):
        self.computed.append((year, seed, sorted(members)))
        return {sid: {"overall": float(len(players)), "batting": 1.0} if players else None
                for sid, players in members.items()}

    def player(self, player, year, seed, *, day=None):
        return SimpleNamespace(pid=player.player_id)


class FakeRosters:
    def pitch_types(self):
        return ["fastball"]

    def injury(self, player, day):
        if player.player_id == "P2":
            return SimpleNamespace(start=date(2026, 7, 1), days=20, severity=2)
        return None

    def prospect_assignments(self, entry_year, school_id):
        return {1}


def career(schools, members, seasons):
    repo = SimpleNamespace(schools=schools, competitions={
        "LOCAL": {"competition_level": "local", "competition_type": "x"},
        "SPRING": {"competition_level": "prefectural", "competition_type": "x"},
        "AUTUMN": {"competition_level": "prefectural", "competition_type": "x"},
        "REGIONAL": {"competition_level": "regional", "competition_type": "x",
                     "region_id": "REG-MANY", "season_segment": "autumn"},
        "ONEPREF": {"competition_level": "regional", "competition_type": "x",
                    "region_id": "REG-ONE", "season_segment": "autumn"},
        "NATIONAL": {"competition_level": "national", "competition_type": "x"},
    })
    provider = SimpleNamespace(members_on=lambda sid, day: members.get(sid, ()))
    for season in seasons.values():
        season.repo = repo
        season.engine = SimpleNamespace(main_match_resolver=SimpleNamespace(member_provider=provider))
        season.current_date = DAY
    state = CareerState(seasons, current_date=DAY, rosters=FakeRosters(),
                        reputation=SimpleNamespace(values={"S1": 3.0, "S2": 1.0, "S3": 2.0},
                                                   rank_labels=[["A", 0.5], ["B", 0.0]]),
                        coaches=SimpleNamespace(for_school=lambda sid, on: SimpleNamespace(
                            coach_id=f"C-{sid}", display_name=f"監督 {sid}")))
    return state, repo


def season(competitions, union_plans=None):
    return SimpleNamespace(year=2026, start_date=date(2026, 4, 1), competitions=competitions,
                           union_plans=union_plans or {})


def packed_abilities(snapshot, pitch_types):
    return bytes([50, 60])


class TakeTests(unittest.TestCase):
    def setUp(self):
        self.schools = {sid: {"prefecture_code": code} for sid, code in
                        (("S1", "13"), ("S2", "13"), ("S3", "27"), ("S4", "13"))}
        self.members = {"S1": (player("P1", "S1"), player("P2", "S1", 2, "SS")),
                        "S2": (player("P3", "S2"),), "S3": (player("P4", "S3"),), "S4": ()}

    def take(self, competitions, union_plans=None):
        state, repo = career(self.schools, self.members, {2026: season(competitions, union_plans)})
        self.abilities = FakeAbilities()
        with mock.patch("game_core.roster_book.pack_abilities", packed_abilities):
            rows = snapshots.take(state, [(2026, cid) for cid in competitions],
                                  abilities=self.abilities, seed=7, repo=repo)
        return {key: snapshots.decode(row) for key, row in rows.items()}

    def test_starts_on_first_match_day_before_any_result(self):
        day = DAY.isoformat()
        self.assertTrue(snapshots.starts_on(competition(match("M1", day, "S1", "S2"),
                                                        match("M2", "2026-07-12", "S3", None)), day))
        self.assertFalse(snapshots.starts_on(competition(match("M1", "2026-07-09", "S1", "S2")), day))
        self.assertFalse(snapshots.starts_on(competition(match("M1", day, "S1", "S2", "completed")), day))
        self.assertFalse(snapshots.starts_on(competition(), day))

    def test_school_values_ranks_and_players(self):
        taken = self.take({"NATIONAL": competition(match("M1", DAY.isoformat(), "S1", "S3"))})
        row = taken[snapshots.snapshot_key(2026, "NATIONAL")]
        self.assertEqual(("2026-07-10", False), (row["taken_on"], row["prune"]))
        self.assertEqual(["S1", "S3"], list(row["schools"]))
        # 計算するのは出場校だけ（全校の能力は出さない）
        self.assertEqual([(2026, 7, ["S1", "S3"])], self.abilities.computed)
        # 予選のブロックの試合があとからできる学校も、出場校の一覧から取る
        later = self.take({"NATIONAL": competition(match("M1", DAY.isoformat(), "S1", "S3"), listed=("S2",))})
        self.assertEqual(["S2", "S1", "S3"], list(later[snapshots.snapshot_key(2026, "NATIONAL")]["schools"]))
        one = row["schools"]["S1"]
        # 順位は出場校の中（S1 2人 > S3 1人）
        self.assertEqual((1, 2, "A", "C-S1", "監督 S1"),
                         (one["rank"], one["members"], one["reputation"], one["coach_id"], one["coach_name"]))
        self.assertEqual(2, row["schools"]["S3"]["rank"])
        self.assertNotIn("national", one)
        players = {p["player_id"]: p for p in row["players"]}
        self.assertEqual(["P1", "P2", "P4"], list(players))
        self.assertEqual((bytes([50, 60]), True, None), (snapshots.ability_bytes(players["P1"]),
                                                         players["P1"]["prospect"], players["P1"]["injury"]))
        self.assertEqual(["2026-07-01", 20, 2], players["P2"]["injury"])

    def test_school_values_of_one_school(self):
        """学校の画面の書き出し（今日の値）：その学校だけを計算し、その学校の選手だけを出す。"""
        state, _ = career(self.schools, self.members, {2026: season({})})
        abilities = FakeAbilities()
        with mock.patch("game_core.roster_book.pack_abilities", packed_abilities):
            schools, players = snapshots.school_values(state, ["S1"], abilities=abilities, seed=7)
        self.assertEqual(["S1"], list(schools))
        self.assertEqual([(2026, 7, ["S1"])], abilities.computed)
        self.assertEqual(["P1", "P2"], [p["player_id"] for p in players])

    def test_local_competition_is_marked_for_pruning_and_unions_add_partners(self):
        plans = {"LOCAL": SimpleNamespace(teams=[SimpleNamespace(lead="S2", schools=("S2", "S4"))])}
        taken = self.take({"LOCAL": competition(match("M1", DAY.isoformat(), "S1", "S2"))}, plans)
        row = taken[snapshots.snapshot_key(2026, "LOCAL")]
        self.assertTrue(row["prune"])
        self.assertEqual(["S1", "S2", "S4"], list(row["schools"]))

    def test_spring_and_autumn_prefectural_competitions_are_pruned_after_they_end(self):
        """春季・秋季の県大会（level が prefectural）も、終わったらベスト8以上の選手だけにする。"""
        day = DAY.isoformat()
        taken = self.take({cid: competition(match(f"M-{cid}", day, "S1", "S2"))
                           for cid in ("SPRING", "AUTUMN", "REGIONAL", "ONEPREF", "NATIONAL")})
        # 1都道府県だけの地区大会も県大会と同じに絞る（ほかの地区大会・全国大会は全員分）
        self.assertEqual({"SPRING": True, "AUTUMN": True, "REGIONAL": False, "ONEPREF": True, "NATIONAL": False},
                         {key.split(":")[1]: row["prune"] for key, row in taken.items()})
        state, repo = career(self.schools, self.members, {2026: season({
            "SPRING": competition(match("M1", day, "S1", "S2")),
            "AUTUMN": competition(match("M2", day, "S1", "S2")),
            "ONEPREF": competition(match("M3", day, "S1", "S2"))})})
        with mock.patch("game_core.roster_book.pack_abilities", packed_abilities):
            pending = snapshots.take(state, [(2026, "SPRING"), (2026, "AUTUMN"), (2026, "ONEPREF")],
                                     abilities=FakeAbilities(), seed=7, repo=repo)
        with tempfile.TemporaryDirectory() as tmp:
            archive = HistoricalMatchArchive(Path(tmp) / "history.sqlite3")
            synced = SimpleNamespace(pending_snapshots=pending, seasons=state.seasons)
            with mock.patch.object(snapshots, "best8_schools", return_value={"S2"}):
                snapshots.sync(archive, synced)
            for cid in ("SPRING", "AUTUMN", "ONEPREF"):
                row = snapshots.decode(archive.competition_snapshot(2026, cid))
                self.assertEqual(["P3"], [p["player_id"] for p in row["players"]])
                self.assertEqual(["S1", "S2"], list(row["schools"]))


class PrefecturalRanksTests(unittest.TestCase):
    def test_single_prefecture_regions_from_memberships(self):
        rows = [
            {"prefecture_code": "91", "region_id": "R1", "season_segment": "autumn", "effective_year": "2026"},
            {"prefecture_code": "92", "region_id": "R2", "season_segment": "autumn", "effective_year": "2026"},
            {"prefecture_code": "93", "region_id": "R2", "season_segment": "autumn", "effective_year": "2026"},
            {"prefecture_code": "91", "region_id": "R2", "season_segment": "spring", "effective_year": "2026"},
            {"prefecture_code": "92", "region_id": "R2", "season_segment": "spring", "effective_year": "2026"},
            # 新しい年の所属で 93 が R3 へ移ると、秋の R2 は 92 だけ
            {"prefecture_code": "93", "region_id": "R3", "season_segment": "autumn", "effective_year": "2030"},
        ]
        self.assertEqual({("R1", "autumn"): "91", ("R2", "autumn"): "92", ("R3", "autumn"): "93"},
                         snapshots.single_prefecture_regions_of(rows))

    def test_regional_with_one_prefecture_counts_as_prefectural(self):
        repo = career({}, {}, {2026: season({})})[1]
        self.assertEqual({"LOCAL": True, "SPRING": True, "AUTUMN": True, "ONEPREF": True,
                          "REGIONAL": False, "NATIONAL": False, "NONE": False},
                         {cid: snapshots.is_prefectural(repo, cid) for cid in
                          ("LOCAL", "SPRING", "AUTUMN", "ONEPREF", "REGIONAL", "NATIONAL", "NONE")})

    def test_competition_after_a_single_prefecture_regional_uses_its_rank(self):
        repo = career({}, {}, {2026: season({})})[1]
        rows = [
            (2026, "LOCAL", "2026-07-04", {"S1": {"rank": 2}}),
            (2026, "ONEPREF", "2026-09-12", {"S1": {"rank": 7}}),
            (2026, "REGIONAL", "2026-10-01", {"S1": {"rank": 1}}),
        ]
        self.assertEqual({"S1": (7, 2026, "ONEPREF")},
                         snapshots.latest_prefectural_ranks(rows, repo, ["S1"], "2026-11-13"))

    def test_latest_prefectural_start_before_the_day(self):
        repo = career({}, {}, {2026: season({})})[1]
        rows = [
            (2026, "SPRING", "2026-04-11", {"S1": {"rank": 3}, "S2": {"rank": 1}}),
            (2026, "LOCAL", "2026-07-04", {"S1": {"rank": 2}, "S2": {"rank": None}}),
            (2026, "REGIONAL", "2026-07-05", {"S1": {"rank": 9}}),          # 地区大会の順位は使わない
            (2026, "AUTUMN", "2026-09-12", {"S1": {"rank": 4}, "S2": {"rank": 6}}),
            (2027, "SPRING", "2027-03-20", {"S1": {"rank": 5}}),             # この大会より後に始まった県大会
        ]
        self.assertEqual({"S1": (2, 2026, "LOCAL"), "S2": (1, 2026, "SPRING")},
                         snapshots.latest_prefectural_ranks(rows, repo, ["S1", "S2", "S3"], "2026-08-10"))
        self.assertEqual({"S1": (3, 2026, "SPRING"), "S2": (1, 2026, "SPRING")},
                         snapshots.latest_prefectural_ranks(rows, repo, ["S1", "S2"], "2026-04-12"))
        # 同じ日に始まった県大会は「前」ではない（夏の甲子園と同じ日に始まる秋季県大会）
        self.assertEqual({"S1": (2, 2026, "LOCAL"), "S2": (1, 2026, "SPRING")},
                         snapshots.latest_prefectural_ranks(rows, repo, ["S1", "S2"], "2026-09-12"))
        # 秋季県大会（prefectural）の後の地区大会は、秋季県大会の順位
        self.assertEqual({"S1": (4, 2026, "AUTUMN"), "S2": (6, 2026, "AUTUMN")},
                         snapshots.latest_prefectural_ranks(rows, repo, ["S1", "S2"], "2026-10-20"))


class TakerTests(unittest.TestCase):
    def test_takes_once_on_the_start_day(self):
        schools = {"S1": {"prefecture_code": "13"}, "S2": {"prefecture_code": "13"}}
        members = {"S1": (player("P1", "S1"),), "S2": (player("P2", "S2"),)}
        today = competition(match("M1", DAY.isoformat(), "S1", "S2"))
        later = competition(match("M2", "2026-07-20", "S1", "S2"))
        state, repo = career(schools, members, {2026: season({"LOCAL": today, "NATIONAL": later})})
        taker = snapshots.SnapshotTaker.__new__(snapshots.SnapshotTaker)
        taker.repo, taker.seed, taker._abilities = repo, 7, FakeAbilities()
        state.snapshot_taker = taker
        with mock.patch("game_core.roster_book.pack_abilities", packed_abilities):
            state._take_snapshots()
            first = dict(state.pending_snapshots)
            state._take_snapshots()
        self.assertEqual(["2026:LOCAL"], list(first))
        self.assertEqual(first, state.pending_snapshots)       # 同じ日にもう一度呼んでも取り直さない
        self.assertEqual(1, len(taker._abilities.computed))

    def test_pending_values_are_saved_but_not_the_taker(self):
        state = CareerState({2026: SimpleNamespace(start_date=date(2026, 4, 1))}, current_date=DAY)
        state.pending_snapshots = {"2026:LOCAL": {"year": 2026}}
        state.snapshot_taker = object()
        loaded = pickle.loads(pickle.dumps(state))
        self.assertEqual({"2026:LOCAL": {"year": 2026}}, loaded.pending_snapshots)
        self.assertIsNone(loaded.snapshot_taker)


class ArchiveTests(unittest.TestCase):
    def row(self, cid, prune, players, taken_on="2026-07-10"):
        return {"year": 2026, "competition_id": cid, "taken_on": taken_on, "prune": prune,
                "schools": snapshots.pack({"S1": {"national": 1}, "S2": {"national": 2}}),
                "players": snapshots.pack(players)}

    def test_sync_writes_pending_values_and_prunes_finished_local_competitions(self):
        players = [{"school_id": "S1", "player_id": "P1"}, {"school_id": "S2", "player_id": "P2"}]
        with tempfile.TemporaryDirectory() as tmp:
            archive = HistoricalMatchArchive(Path(tmp) / "history.sqlite3")
            state = SimpleNamespace(
                pending_snapshots={"2026:LOCAL": self.row("LOCAL", True, players),
                                   "2026:NATIONAL": self.row("NATIONAL", False, players)},
                seasons={2026: SimpleNamespace(competitions={"LOCAL": None, "NATIONAL": None})})
            # まだ終わっていない：都道府県の大会も全員分を残す
            with mock.patch.object(snapshots, "best8_schools", return_value=None):
                snapshots.sync(archive, state)
            self.assertEqual({}, state.pending_snapshots)                 # 履歴に書いたら手放す
            local = snapshots.decode(archive.competition_snapshot(2026, "LOCAL"))
            self.assertEqual((2, True), (len(local["players"]), local["prune"]))
            self.assertEqual(["LOCAL"], archive.snapshots_to_prune(2026))
            # 終わった：ベスト8以上の学校の選手だけにする（学校の値は全校分を残す）
            with mock.patch.object(snapshots, "best8_schools", return_value={"S1"}):
                snapshots.sync(archive, state)
            local = snapshots.decode(archive.competition_snapshot(2026, "LOCAL"))
            self.assertEqual(["P1"], [p["player_id"] for p in local["players"]])
            self.assertEqual(["S1", "S2"], list(local["schools"]))
            self.assertFalse(local["prune"])
            self.assertEqual([], archive.snapshots_to_prune(2026))
            national = snapshots.decode(archive.competition_snapshot(2026, "NATIONAL"))
            self.assertEqual(2, len(national["players"]))
            # 読み込み直して進め直したら、新しく取った値で置き換える
            archive.store_competition_snapshots([self.row("NATIONAL", False, [], "2026-07-11")])
            self.assertEqual("2026-07-11", archive.competition_snapshot(2026, "NATIONAL")["taken_on"])
            self.assertIsNone(archive.competition_snapshot(2026, "NONE"))


class ExportRowsTests(unittest.TestCase):
    """書き出しは残した値（学校・選手）とベンチ入りの記録から行をつくる。"""

    def test_rows_from_snapshot(self):
        import json

        root = Path(__file__).resolve().parents[1] / "config"
        bands = json.loads((root / "abilities" / "ability_scale_v1.json").read_text(encoding="utf-8"))["display_bands"]
        from phase2_engine.screen import ability_rankings
        from phase2_engine.screen.data import load_screen_config

        from game_core.roster_book import POSITIONS, SCALARS

        pitch_types = ["fastball"]
        values = bytes([90] * (len(SCALARS) + len(POSITIONS)))
        data = SimpleNamespace(
            names=lambda sid, *rest: f"架空{sid}", config=load_screen_config(root),
            prefectures={"13": "東京", "27": "大阪"},
            state=SimpleNamespace(rosters=SimpleNamespace(pitch_types=lambda: pitch_types)),
            _ability_ranking_config=lambda: ability_rankings.load_config(root),
            prefectural_ranks=lambda years, schools, day:
                {"S1": (2, "架空県秋季大会")} if (years, day) == ((2026, 2027), "2026-07-10") else {},
        )
        snapshot = {
            "taken_on": "2026-07-10", "prune": False,
            "schools": {"S1": {"values": {"overall": 60.0, "batting": 55.0}, "rank": 3,
                               "reputation": "A", "members": 20, "coach_id": "C1", "coach_name": "監督"}},
            "players": [
                {"school_id": "S1", "player_id": "P1", "name": "架空 一郎", "grade": 3, "hometown": "27",
                 "throws": "R", "bats": "L", "position": "SS", "abilities": base64.b64encode(values).decode(), "prospect": True,
                 "injury": ["2026-07-01", 20, 2]},
                {"school_id": "S1", "player_id": "P2", "name": "架空 二郎", "grade": 2, "hometown": "13",
                 "throws": "L", "bats": "L", "position": "CF", "abilities": base64.b64encode(values).decode(), "prospect": False,
                 "injury": None},
            ],
        }
        export = ai_export.CompetitionExport.__new__(ai_export.CompetitionExport)
        export.__dict__.update(
            data=data, year=2026, cid="C1", snapshot=snapshot, point="大会開始時（2026-07-10）", focus="",
            competition={"level": "national", "name": "架空大会"},
            teams=["S1"], season=SimpleNamespace(bench_members={"C1:S1": ("P1",)}),
            repo=SimpleNamespace(schools={"S1": {"prefecture_code": "13"}}, competitions={
                "C1": {"competition_level": "national"}, "C2": {"competition_level": "local"},
                "C3": {"competition_level": "regional", "region_id": "REG-ONE", "season_segment": "autumn"}}),
        )
        export.members_of = lambda team: (team,)
        export.schools = lambda: ["S1"]
        with mock.patch.object(ai_export, "_intake_quality", return_value=0.5):
            strength = export.strength_rows()
        self.assertEqual(1, len(strength))
        # 全国大会は、直前の県大会が始まったときの順位と、その大会の名前
        self.assertEqual(("大会開始時（2026-07-10）", 60.0, 55.0, 3, 2, "架空県秋季大会", "A", 20, "C1"),
                         tuple(strength[0][k] for k in ("時点", "総合力", "打撃", "出場校の中の順位",
                                                        "直前の県大会での順位", "直前の県大会",
                                                        "評判", "部員数", "監督 coach_id")))
        self.assertEqual({"S1": 3}, export.entrant_ranks())
        # 都道府県の大会と、1都道府県だけの地区大会は、この大会の出場校の中の順位
        for cid, level, name in (("C2", "local", "架空県夏の大会"), ("C3", "regional", "架空県秋季大会")):
            export.cid, export.competition = cid, {"level": level, "name": name}
            with mock.patch.object(ai_export, "_intake_quality", return_value=0.5):
                row = export.strength_rows()[0]
            self.assertEqual((3, name), (row["直前の県大会での順位"], row["直前の県大会"]))
        export.cid = "C1"
        rows = {row["player_id"]: row for row in export.player_ability_rows(bands)}
        one, two = rows["P1"], rows["P2"]
        self.assertEqual(("有", "無"), (one["この大会のベンチ入り"], two["この大会のベンチ入り"]))
        self.assertEqual((True, False), (one["県外出身"], two["県外出身"]))
        self.assertEqual("2026-07-21", one["復帰予定日"])
        self.assertTrue(one["怪我"])
        self.assertTrue(one["プロ注目"])
        self.assertIn("入学時の有望選手", one["プロ注目の理由"])
        self.assertEqual(90, one["ミート"])
        self.assertTrue(one["選手の総合"])
        names = {name for name, _ in ai_export.player_ability_table(bands).columns}
        for row in rows.values():
            self.assertLessEqual(set(row), names)
        names = {name for name, _ in ai_export.school_strength_table().columns}
        self.assertLessEqual(set(strength[0]), names)
        # ベンチ入りがまだ決まっていない学校は空欄、全員がベンチ入りの大会は「有」
        export.season = SimpleNamespace(bench_members={})
        self.assertEqual({""}, {row["この大会のベンチ入り"] for row in export.player_ability_rows(bands)})
        export.season = SimpleNamespace(bench_members={"C1:S1": ()})
        self.assertEqual({"有"}, {row["この大会のベンチ入り"] for row in export.player_ability_rows(bands)})


if __name__ == "__main__":
    unittest.main()
