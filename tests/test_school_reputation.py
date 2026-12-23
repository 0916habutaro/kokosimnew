"""学校の評判の初期値（初期の勢力図。game_definition.md §8）。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil
from statistics import mean, pstdev
import tempfile
import unittest

from game_core.school_intake import SchoolIntakeModel
from game_core.school_reputation import SchoolReputation, reputation_for
from historical_results.summer_local import GAME_COLUMNS, NEW_SCHOOL_COLUMNS, UNION_COLUMNS


ROOT = Path(__file__).resolve().parents[1]


class ReputationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reputation = reputation_for(str(ROOT))

    def test_program_z_has_the_intake_distribution(self):
        values = [
            self.reputation.program_z(school_id, 7) for school_id in self.reputation.school_ids
        ]
        self.assertAlmostEqual(0.0, mean(values), delta=0.01)
        self.assertAlmostEqual(1.0, pstdev(values), delta=0.05)
        # 学校マスターにない学校は評判がない（入部品質は乱数）
        self.assertIsNone(self.reputation.program_z("SCHX0001", 7))

    def test_highest_national_reputation_has_s_rank(self):
        top = max(self.reputation.school_ids, key=lambda sid: self.reputation.program_z(sid, 7))
        self.assertEqual("S", self.reputation.rank(top, 7))


    def test_autumn_prefectural_rank_points_preserve_best4_floor(self):
        points = self.reputation.config["recent_points"]
        score = lambda achievement: points[f"autumn_prefectural_{achievement}"]
        self.assertGreater(score("champion"), score("best4"))
        self.assertGreater(score("runner_up"), score("best4"))
        self.assertGreater(score("best4"), score("best8"))

        # 既存の予選免除行をchampion / runner_upに細分化しても評判点が下がらない。
        with (ROOT / "data/initial_state/2026/prior_results.csv").open(
            encoding="utf-8-sig", newline="",
        ) as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            if row["kind"] != "autumn_prefectural" or row["achievement"] not in (
                "champion", "runner_up",
            ):
                continue
            self.assertGreater(
                score(row["achievement"]), score("best4"),
                (row["school_id"], row["achievement"]),
            )

    def test_recent_appearances_weigh_more(self):
        # 同じ点の出場でも、最近の出場ほど点が大きい
        self.assertGreater(self.reputation._decay(2025), self.reputation._decay(2000))
        self.assertAlmostEqual(
            0.5,
            self.reputation._decay(2026 - self.reputation.config["recency_half_life_years"]),
        )

    def test_recent_summer_representation_raises_reputation_within_a_prefecture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config/abilities"
            config.mkdir(parents=True)
            for name in ("school_reputation_v1.json", "school_intake_v1.json"):
                shutil.copy(ROOT / "config/abilities" / name, config / name)
            representative, other = "SCHX1", "SCHX2"
            _write(root / "data/master/schools.csv", ("school_id", "prefecture_code"),
                   [(representative, "99"), (other, "99")])
            _write(root / "historical_data/koshien_entrants.csv", ("school_id", "kind", "year", "status"),
                   [(representative, "summer", 2025, "played")])
            reputation = SchoolReputation(root)

        self.assertGreater(reputation.program_z(representative, None), reputation.program_z(other, None))
        labels = [rank for rank, _ in reputation.config["rank_labels"]]
        self.assertLessEqual(labels.index(reputation.rank(representative, None)),
                             labels.index(reputation.rank(other, None)))

    def test_recent_summer_representatives_have_a_floor_within_the_national_rank_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config/abilities"
            config.mkdir(parents=True)
            for name in ("school_reputation_v1.json", "school_intake_v1.json"):
                shutil.copy(ROOT / "config/abilities" / name, config / name)
            schools = [f"SCHX{n:02}" for n in range(1, 21)]
            _write(root / "data/master/schools.csv", ("school_id", "prefecture_code"),
                   [(school, "99") for school in schools])
            first, second, older, withdrawn, spring, *_, strong = schools
            _write(root / "historical_data/koshien_entrants.csv", ("school_id", "kind", "year", "status"), [
                (first, "summer", 2023, "played"),
                (second, "summer", 2025, "played"),
                (older, "summer", 2022, "played"),
                (withdrawn, "summer", 2024, "withdrawn"),
                (spring, "spring", 2025, "played"),
                (strong, "summer", 2024, "played"),
            ])
            reputation = SchoolReputation(root)

        # 点差を広く取り、順位枠の並べ替えと乱数による入れ替わりを切り分ける。
        reputation.base = {school: 10.0 * index for index, school in enumerate(schools)}
        reputation.bottom[second] = "union"
        for seed in (None, 7):
            with self.subTest(seed=seed):
                order = sorted(schools, key=lambda school: reputation.program_z(school, seed))
                self.assertEqual(schools[2:18] + [second, first, *schools[18:]], order)
                self.assertEqual({"C"}, {reputation.rank(school, seed) for school in (first, second)})
                self.assertEqual("B", reputation.rank(strong, seed))

    def test_career_wins_and_titles_do_not_change_initial_reputation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "koshien_entrants.csv", ("school_id", "kind", "year", "status"),
                   [("SCHX1", "summer", "2025", "played"), ("SCHX2", "summer", "2025", "played")])
            _write(root / "koshien_records.csv",
                   ("school_id", "kind", "appearances", "wins", "championships", "last_appearance_year"),
                   [("SCHX1", "summer", 1, 0, 0, 2025),
                    ("SCHX2", "summer", 1, 5, 1, 2025)])
            points = self.reputation._base_points(root, root)
        self.assertEqual(points["SCHX1"], points["SCHX2"])

    def test_century_selection_gives_no_points(self):
        # 21世紀枠の選抜出場は点にならず、通算の「年ごとの出場にない分」としても戻らない
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "koshien_entrants.csv", ("school_id", "kind", "year", "status"),
                   [("SCHX1", "spring", "2026", "played"), ("SCHX2", "spring", "2026", "played"),
                    ("SCHX1", "spring", "2020", "cancelled")])
            _write(root / "senbatsu_century_entrants.csv",
                   ("year", "prefecture_code", "team_name", "school_id", "source_id"),
                   [("2026", "99", "架空西", "SCHX1", "X"), ("2020", "99", "架空西", "SCHX1", "X")])
            _write(root / "koshien_records.csv",
                   ("school_id", "kind", "appearances", "wins", "championships", "last_appearance_year"),
                   [("SCHX1", "spring", 2, 0, 0, 2026), ("SCHX2", "spring", 1, 0, 0, 2026)])
            points = self.reputation._base_points(root, root)
        self.assertEqual(0.0, points.get("SCHX1", 0.0))
        self.assertGreater(points["SCHX2"], 0.0)

    def test_noise_depends_on_the_seed(self):
        # 点の少ない学校（地方大会の試合がない学校など）は乱数で順位が入れ替わる
        never = sorted(self.reputation.school_ids, key=lambda sid: self.reputation.base[sid])[:300]
        order = lambda seed: sorted(never, key=lambda sid: self.reputation.score(sid, seed))  # noqa: E731
        self.assertNotEqual(order(1)[:20], order(2)[:20])

    def test_intake_uses_the_reputation(self):
        model = SchoolIntakeModel(ROOT / "config" / "abilities")
        school_id = self.reputation.school_ids[0]
        profile = model.profile(school_id=school_id, entry_year=2026, base_seed=7)
        self.assertAlmostEqual(
            self.reputation.program_z(school_id, 7), profile.program_quality_z, places=5,
        )
        # 入学年が違っても学校成分は同じ（年度ごとの当たり外れは cohort）
        other = model.profile(school_id=school_id, entry_year=2024, base_seed=7)
        self.assertEqual(profile.program_quality_z, other.program_quality_z)
        self.assertNotEqual(profile.cohort_quality_z, other.cohort_quality_z)


class SummerLocalTests(unittest.TestCase):
    """夏の地方大会の結果（県の中の強さと勝ち上がり）。"""

    @classmethod
    def setUpClass(cls):
        cls.reputation = reputation_for(str(ROOT))
        with (ROOT / "data" / "master" / "schools.csv").open(encoding="utf-8-sig") as handle:
            cls.prefecture = {
                row["school_id"]: row["prefecture_code"] for row in csv.DictReader(handle)
            }

    def test_best8_regulars_rank_near_the_top_of_their_prefecture(self):
        finishes = self.reputation.local_finishes
        by_prefecture: dict[str, list[str]] = {}
        for school_id in self.reputation.school_ids:
            by_prefecture.setdefault(self.prefecture[school_id], []).append(school_id)
        regulars = inside = 0
        for schools in by_prefecture.values():
            top = sorted(schools, key=lambda sid: -self.reputation.score(sid, 7))[:10]
            for school_id in schools:
                if sum(1 for n in finishes.get(school_id, {}).values() if n <= 8) >= 3:
                    regulars += 1
                    inside += school_id in top
        self.assertGreater(regulars, 200)
        self.assertGreater(inside / regulars, 0.85)

    def test_champions_are_rated_above_the_start(self):
        initial = self.reputation.config["summer_local"]["elo"]["initial"]
        champions = [
            sid for sid, years in self.reputation.local_finishes.items() if years.get(2025) == 1
        ]
        self.assertGreater(len(champions), 40)
        self.assertTrue(all(self.reputation.local_ratings[sid] > initial for sid in champions))

    def test_union_members_and_schools_without_games(self):
        ratings = self.reputation.local_ratings
        config = self.reputation.config["summer_local"]
        self.assertGreater(len(self.reputation.union_rated), 100)
        # 試合のない学校は県の中の下位の値で、県の平均より下
        for school_id in self.reputation.no_data:
            code = self.prefecture[school_id]
            values = sorted(
                v for sid, v in ratings.items()
                if self.prefecture[sid] == code and sid not in self.reputation.no_data
            )
            self.assertLess(ratings[school_id], values[len(values) // 2])
        self.assertLess(config["no_data_rating_quantile"], 0.5)
        # 連合チームで出た学校は、県の中のレーティングで下半分が多い
        below = [
            sid for sid in self.reputation.union_rated
            if ratings[sid] < config["elo"]["initial"]
        ]
        self.assertGreater(len(below) / len(self.reputation.union_rated), 0.8)

    def test_strong_prefecture_does_not_lift_all_of_its_schools(self):
        # 県の強さは甲子園に出た学校の勝率なので、県の真ん中の学校の全国の順位は県の強さに引きずられない
        by_prefecture = {}
        for school_id in self.reputation.school_ids:
            by_prefecture.setdefault(self.prefecture[school_id], []).append(
                self.reputation.program_z(school_id, None))
        middles = [sorted(values)[len(values) // 2] for values in by_prefecture.values()]
        self.assertLess(max(middles) - min(middles), 1.2)


def _write(path: Path, columns, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, columns)
        writer.writeheader()
        writer.writerows(dict(zip(columns, row)) if not isinstance(row, dict) else row for row in rows)


def _game(top, top_id, bottom, bottom_id, top_score, bottom_score, date):
    row = dict.fromkeys(GAME_COLUMNS, "")
    row.update(
        year="2025", prefecture_code="99", tournament="2025年架空大会", game_date=date,
        top_team=top, top_school_id=top_id, bottom_team=bottom, bottom_school_id=bottom_id,
        top_score=str(top_score), bottom_score=str(bottom_score),
        winner="top" if top_score > bottom_score else "bottom", result_type="decided",
    )
    return row


class BottomOf2025SummerTests(unittest.TestCase):
    """2025年夏に連合チームで出た学校・出なかった学校は、評判の最も下にまとめる（架空のデータ）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        for name in ("school_reputation_v1.json", "school_intake_v1.json"):
            (root / "config" / "abilities").mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / "config" / "abilities" / name, root / "config" / "abilities" / name)
        schools = [f"SCHX{n}" for n in range(1, 11)]
        _write(root / "data/master/schools.csv", ("school_id", "prefecture_code"),
               [(sid, "99") for sid in schools])
        # SCHX10 は加盟校の表になく、結び付く校名もない
        _write(root / "data/master/baseball_programs.csv", ("school_id",),
               [(sid,) for sid in schools[:9]])
        history = root / "historical_data"
        _write(history / "summer_local_games.csv", GAME_COLUMNS, [
            _game("架空1", "SCHX1", "架空2", "SCHX2", 5, 1, "2025-07-01"),
            _game("架空3", "SCHX3", "架空・サール", "SCHX6", 2, 3, "2025-07-01"),
            _game("架空4・架空5", "", "架空X", "", 4, 0, "2025-07-01"),
            _game("架空1", "SCHX1", "架空・サール", "SCHX6", 3, 0, "2025-07-05"),
            _game("架空1", "SCHX1", "架空4・架空5", "", 6, 1, "2025-07-08"),
        ])
        _write(history / "summer_local_union_members.csv", UNION_COLUMNS, [
            ("99", "架空4・架空5", "架空4", "SCHX4"),
            ("99", "架空4・架空5", "架空5", "SCHX5"),
        ])
        # SCHX8 は2025年の夏のあとにできた学校
        _write(history / "summer_local_new_schools.csv", NEW_SCHOOL_COLUMNS,
               [("99", "SCHX8", "2026年に開校", "SRC1")])
        # 連合チームの構成校 SCHX4 は甲子園の記録が多くても最も下
        _write(history / "koshien_entrants.csv", ("school_id", "status", "year", "kind"),
               [("SCHX4", "", str(year), "summer") for year in range(2015, 2026)])
        cls.reputation = SchoolReputation(root)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_union_members_and_absent_schools_are_at_the_bottom(self):
        rep = self.reputation
        self.assertEqual(
            {"SCHX4": "union", "SCHX5": "union", "SCHX7": "absent", "SCHX9": "absent"},
            rep.bottom,
        )
        self.assertGreater(rep.base["SCHX4"], max(rep.base.get(sid, 0.0) for sid in ("SCHX1", "SCHX2")))
        for seed in (1, 2, 3):
            order = sorted(rep.school_ids, key=lambda sid: rep.program_z(sid, seed))
            self.assertEqual(set(rep.bottom), set(order[:4]))
            self.assertTrue(all(rep.rank(sid, seed) == "E" for sid in rep.bottom))
            # 最も下の中は今の点の順
            inside = order[:4]
            self.assertEqual(inside, sorted(inside, key=lambda sid: rep.score(sid, seed)))

    def test_single_school_with_middle_dot_and_unlinked_names(self):
        # 「・」を含む単独校（架空・サール）は連合に数えない。結び付かない校名（架空X）は
        # どの学校も不参加にしない。そのあとにできた学校・加盟校の表にない学校も数えない
        for school_id in ("SCHX6", "SCHX8", "SCHX10"):
            self.assertNotIn(school_id, self.reputation.bottom)

    def test_exe_bundles_the_files_for_the_rule(self):
        # EXE（kokosimnew.spec）に、最下位を決めるのに読むファイルが入っている
        from historical_results.summer_local import GAMES_FILE, NEW_SCHOOLS_FILE, UNION_FILE
        spec = (ROOT / "kokosimnew.spec").read_text(encoding="utf-8")
        from game_core.school_reputation import CENTURY_ENTRANTS
        for name in (GAMES_FILE, UNION_FILE, NEW_SCHOOLS_FILE, CENTURY_ENTRANTS):
            self.assertIn(f'"historical_data" / "{name}"', spec, name)
        # baseball_programs.csv は data/ ごと入る
        self.assertIn('(str(ROOT / "data"), "data")', spec)

    def test_rule_is_in_the_config(self):
        self.assertEqual(["union", "absent"], self.reputation.config["bottom_if_2025_summer"])


if __name__ == "__main__":
    unittest.main()


class PrefectureWinRateTests(unittest.TestCase):
    """県どうしの差：koshien_games.csv の県どうしの試合の勝率を5割に寄せる。"""

    COLUMNS = ["kind", "year", "edition", "round", "replay", "team1_name", "team1_school_id",
               "team1_prefecture_code", "score1", "team2_name", "team2_school_id",
               "team2_prefecture_code", "score2", "result", "source_id"]

    def _row(self, year, winner, loser, result="win"):
        return {"kind": "summer", "year": str(year), "team1_name": "架空東", "team1_prefecture_code": winner,
                "team2_name": "架空西", "team2_prefecture_code": loser, "result": result, "source_id": "X"}

    def test_initial_prefecture_factor_only_weights_selected_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config/abilities"
            config.mkdir(parents=True)
            for name in ("school_reputation_v1.json", "school_intake_v1.json"):
                shutil.copy(ROOT / "config/abilities" / name, config / name)
            schools = {"SCHX1": "98", "SCHX2": "99", "SCHX3": "97"}
            _write(root / "data/master/schools.csv", ("school_id", "prefecture_code"),
                   [*schools.items(), ("SCHX4", "99")])
            history = root / "historical_data"
            _write(history / "koshien_games.csv", self.COLUMNS, [self._row(2025, "98", "99")] * 64)
            _write(history / "koshien_entrants.csv", ("school_id", "kind", "year", "status"),
                   [(school, kind, year, "played") for school in schools
                    for kind, year in (("summer", 2025), ("spring", 2026), ("jingu", 2025))])
            _write(history / "koshien_records.csv", ("school_id", "kind", "appearances", "last_appearance_year"),
                   [(school, "summer", 2, 2025) for school in schools])
            _write(history / "autumn_regional_entrants_2025.csv", ("school_id",),
                   [(school,) for school in schools])
            _write(root / "data/initial_state/2026/prior_results.csv", ("school_id", "kind", "achievement"),
                   [(school, "autumn_prefectural", "champion") for school in schools])
            reputation = SchoolReputation(root)

        rule = reputation.config["prefecture_strength"]
        points = reputation.config["appearance_points"]
        recent = reputation.config["recent_points"]
        weighted = ((points["summer"] + points["jingu"]) * reputation._decay(2025)
                    + reputation.config["career"]["uncounted_appearance_points"] * points["summer"]
                    * reputation._decay(1959) + points["spring"]
                    + recent["summer_2025"] + recent["autumn_prefectural_champion"])
        independent = recent["senbatsu_2026"] + recent["autumn_regional_2025"]
        delta = rule["scale"] * (32 / (64 + rule["shrink_games"]))
        for school, factor in (("SCHX1", 1 + delta), ("SCHX2", rule["min_factor"]), ("SCHX3", 1.0)):
            with self.subTest(school=school):
                self.assertAlmostEqual(independent + factor * weighted, reputation.base[school])
        self.assertGreater(reputation.program_z("SCHX2", 7), reputation.program_z("SCHX4", 7))

    def test_factor_applies_only_to_ratings_above_the_average(self):
        # 強い県98・弱い県99で、同じ試合の結果。平均より上の学校の点だけが県の重みで変わる
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config/abilities"
            config.mkdir(parents=True)
            shutil.copy(ROOT / "config/abilities/school_intake_v1.json", config)
            payload = json.loads((ROOT / "config/abilities/school_reputation_v1.json").read_text(encoding="utf-8"))
            payload["summer_local"]["finish_points"] = {"1": 0.0}
            (config / "school_reputation_v1.json").write_text(json.dumps(payload), encoding="utf-8")
            _write(root / "data/master/schools.csv", ("school_id", "prefecture_code"),
                   [(f"SCH{side}{code}", code) for code in ("98", "99") for side in "WL"])
            history = root / "historical_data"
            _write(history / "koshien_games.csv", self.COLUMNS, [self._row(2025, "98", "99")] * 64)
            games = []
            for code in ("98", "99"):
                game = _game("勝", f"SCHW{code}", "負", f"SCHL{code}", 8, 0, "2025-07-10")
                games.append({**game, "prefecture_code": code, "tournament": f"2025年架空{code}大会", "round_label": "決勝"})
            _write(history / "summer_local_games.csv", GAME_COLUMNS, games)
            reputation = SchoolReputation(root)
        self.assertGreater(reputation.base["SCHW98"], reputation.base["SCHW99"])
        self.assertGreater(reputation.base["SCHW99"], 0)
        self.assertLess(reputation.base["SCHL98"], 0)
        self.assertAlmostEqual(reputation.base["SCHL98"], reputation.base["SCHL99"])

    def test_counts_only_decided_games_between_prefectures_and_shrinks_to_half(self):
        from types import SimpleNamespace
        from game_core.school_reputation import koshien_game_records

        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp) / "koshien_games.csv", self.COLUMNS, [
                self._row(2010, "98", "99"), self._row(2011, "98", "99"), self._row(2012, "99", "98"),
                self._row(2013, "98", "98"),                  # 同じ県どうし
                self._row(2014, "98", "99", "draw"),          # 引き分け
                self._row(2015, "99", "98", "forfeit"),       # 不戦
                self._row(2005, "99", "98"),                  # 年の範囲の外
            ])
            self.assertEqual({"98": (2, 3), "99": (1, 3)}, koshien_game_records(Path(tmp), 2006, 2025))
            owner = SimpleNamespace(config={"prefecture_strength": {"years": [2006, 2025], "shrink_games": 4}})
            rates = SchoolReputation._prefecture_win_rates(owner, Path(tmp))
        self.assertAlmostEqual((2 + 4 * 0.5) / (3 + 4), rates["98"])
        self.assertAlmostEqual((1 + 4 * 0.5) / (3 + 4), rates["99"])
