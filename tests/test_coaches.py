"""監督の全国配置、本番保存、表示と、選手・試合の乱数からの分離。"""
from dataclasses import replace
from datetime import date
import json
from pathlib import Path
import random
import statistics
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from game_core.coaches import CoachBook, _draw_coach, _initial_reputation
from game_core.player_names import name_generator
from phase2_engine import DataRepository, LiveGameService, PLAYER_RESOLVER_CONTRACT
from phase2_engine.models import Team
from phase2_engine.screen.data import GameScreenData

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


class CoachGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = DataRepository(DATA)
        cls.teams = [cls.repo.team(sid) for sid in cls.repo.schools]

    def test_national_assignment_unique_ids_and_balanced_distributions(self):
        config = json.loads((ROOT / "config/coaches/coach_generation_v1.json").read_text(encoding="utf-8"))
        for seed in (7, 20261027):
            book = CoachBook.generate(ROOT, self.teams, seed)
            coaches = list(book.coaches.values())
            self.assertEqual(set(self.repo.schools), {c.school_id for c in coaches})
            self.assertEqual(len(self.repo.schools), len(coaches))
            self.assertTrue(set(book.coaches).isdisjoint(self.repo.schools))
            for coach in coaches:
                self.assertEqual(coach, book.for_school(coach.school_id))
                self.assertIn(" ", coach.display_name)
                view = coach.view(date(2026, 4, 1))
                self.assertTrue(config["age"]["min"] <= view["age"] <= config["age"]["max"])
                self.assertTrue(1 <= view["tenure_years"] <= config["tenure"]["max"])
                self.assertGreaterEqual(coach.appointment_year - coach.birth_year,
                                        config["minimum_appointment_age"])
            self.assertTrue(all(1 <= c.reputation <= 100 for c in coaches))
            for field in ("development", "pitching_change", "player_selection",
                          "lineup_style", "form_reliance", "pitcher_shuffle", "player_eye"):
                values = [getattr(c, field) for c in coaches]
                spec = config[field]
                self.assertTrue(all(spec["min"] <= v <= spec["max"] for v in values))
                self.assertAlmostEqual(spec["mean"], statistics.mean(values), delta=2)
                self.assertGreater(statistics.pstdev(values), spec["stddev"] * .8)
                self.assertLess(sum(v < 20 or v > 80 for v in values) / len(values), .15)

    def test_initial_reputation_interpolates_rank_and_tenure(self):
        successor = {"min": 1, "max": 60, "mean": 40, "stddev": 8}
        initial = {"min": 1, "max": 100, "stddev": 8, "full_weight_year": 9}
        anchors = [(0.0, 44), (0.5, 60), (0.8, 80)]
        self.assertEqual(successor, _initial_reputation(1, 1, successor, initial, anchors))
        self.assertEqual(46, _initial_reputation(0.25, 5, successor, initial, anchors)["mean"])
        self.assertEqual(52, _initial_reputation(0.25, 9, successor, initial, anchors)["mean"])
        self.assertEqual(80, _initial_reputation(1, 20, successor, initial, anchors)["mean"])

    def test_successor_draw_uses_its_own_mean_and_cap(self):
        team = Team("FAKE-A", "FAKE-P", "架空高校", "13")
        names = name_generator(str(ROOT))
        config = json.loads((ROOT / "config/coaches/coach_generation_v1.json").read_text(encoding="utf-8"))
        spec = config["successor_reputation"]
        for draw, expected in ((spec["mean"], spec["mean"]), (1000, spec["max"])):
            rng = random.Random(8)
            with patch.object(rng, "gauss", side_effect=[draw] + [50] * 10) as normal:
                coach = _draw_coach(team, 2027, rng, "C-1", names, config, initial=False)
            self.assertEqual((spec["mean"], spec["stddev"]), normal.call_args_list[0].args)
            self.assertEqual(expected, coach.reputation)

    def test_initial_reputation_rejects_a_lower_target_at_a_higher_rank(self):
        config = json.loads((ROOT / "config/coaches/coach_generation_v1.json").read_text(encoding="utf-8"))
        config["initial_reputation"]["rank_targets"] = {"A": 60, "B": 70}
        reputation = SimpleNamespace(rank_labels=[("A", 0.8), ("B", 0.0)])
        with patch("game_core.coaches.load_config", return_value=SimpleNamespace(payload=config)):
            with self.assertRaisesRegex(ValueError, "must not decrease with school rank"):
                CoachBook.generate(ROOT, [], 7, reputation=reputation)

    def test_initial_rookie_uses_the_same_ability_distribution_as_a_successor(self):
        team = Team("FAKE-A", "FAKE-P", "架空高校", "13")
        config_dir = ROOT / "config/coaches"
        config = json.loads((config_dir / "coach_generation_v1.json").read_text(encoding="utf-8"))
        career = json.loads((config_dir / "coach_career_v1.json").read_text(encoding="utf-8"))
        names = name_generator(str(ROOT))
        for age, expected in ((career["initial_experience_reference_age"], career["successor_abilities"]),
                              (60, config)):
            rng = random.Random(8)
            with patch.object(rng, "triangular", side_effect=[age, 1]), \
                    patch.object(rng, "gauss", side_effect=lambda mean, deviation: mean) as gauss:
                _draw_coach(team, 2026, rng, "C-1", names, config, initial=True, career=career)
            for field, index in (("development", 1), ("player_eye", -1)):
                self.assertEqual((expected[field]["mean"], expected[field]["stddev"]),
                                 gauss.call_args_list[index].args)

    def test_seed_reproducibility_order_and_global_random_isolation(self):
        state = random.getstate()
        left = CoachBook.generate(ROOT, self.teams, 7)
        right = CoachBook.generate(ROOT, reversed(self.teams), 7)
        self.assertEqual(left.coaches, right.coaches)
        self.assertNotEqual(left.coaches, CoachBook.generate(ROOT, self.teams, 8).coaches)
        self.assertEqual(state, random.getstate())

    def test_identity_independent_of_assignment_and_names(self):
        teams = [Team("FAKE-A", "FAKE-P", "架空高校", "13")]
        original = CoachBook.generate(ROOT, teams, 8)
        coach = original.for_school("FAKE-A")
        renamed = CoachBook.generate(ROOT, [replace(teams[0], display_name="架空新高校")], 8)
        self.assertEqual(original.coaches, renamed.coaches)
        # 所属を変えても人物IDはそのまま保存できる（異動処理は6-2）。
        reassigned = CoachBook([replace(coach, school_id="FAKE-B")])
        self.assertIsNone(reassigned.for_school("FAKE-A"))
        self.assertEqual(coach.coach_id, reassigned.for_school("FAKE-B").coach_id)
        self.assertIsNone(original.for_school("missing"))
        with self.assertRaises(ValueError):
            CoachBook([coach, coach])
        with self.assertRaises(ValueError):
            CoachBook([coach, replace(coach, coach_id="another")])

    def test_age_and_tenure_follow_school_year_without_regenerating(self):
        coach = CoachBook.generate(ROOT, self.teams[:1], 8).for_school(self.teams[0].school_id)
        initial = coach.view(date(2026, 4, 1))
        self.assertEqual(initial, coach.view(date(2027, 3, 31)))
        following = coach.view(date(2027, 4, 1))
        self.assertEqual(initial["age"] + 1, following["age"])
        self.assertEqual(initial["tenure_years"] + 1, following["tenure_years"])
        self.assertEqual(initial["coach_id"], following["coach_id"])


def service(save_root, players=False):
    options = {"resolver_contract": PLAYER_RESOLVER_CONTRACT} if players else {}
    return LiveGameService(DataRepository(DATA), DATA, save_root=save_root,
                           autosave_after_action=False, **options)


class CoachPersistenceTests(unittest.TestCase):
    def test_real_save_restart_resume_rename_and_all_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = service(tmp)
            session = game.new_game("coach", rng_seed=7, save_initial=False)
            before = dict(session.state.coaches.coaches)
            sid = next(iter(game.repo.schools))
            initial = GameScreenData(game, session).school(sid)["coach"]
            self.assertEqual(before[initial["coach_id"]].view(session.state.current_date), initial)
            game.edit_school(session, sid, info={"display_name": "架空新高校", "short_name": "架空新"})
            game.save_game(session)
            # 別プロセスで本番のスロットをロード。再生成されれば失敗させる。
            script = '''
import json, sys
from unittest.mock import patch
from phase2_engine import DataRepository, LiveGameService
from phase2_engine.screen.data import GameScreenData
game = LiveGameService(DataRepository(sys.argv[1]), sys.argv[1], save_root=sys.argv[2], autosave_after_action=False)
with patch("game_core.coaches.CoachBook.generate", side_effect=AssertionError("regenerated")):
    session = game.load_game("coach")
print(json.dumps(GameScreenData(game, session).school(sys.argv[3])["coach"], ensure_ascii=False))
'''
            restarted = subprocess.run([sys.executable, "-c", script, str(DATA), tmp, sid],
                                       cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(initial, json.loads(restarted.stdout))
            fresh = service(tmp)
            with patch.object(CoachBook, "generate", side_effect=AssertionError("regenerated")):
                loaded = fresh.load_game("coach")
            self.assertEqual(before, loaded.state.coaches.coaches)
            detail = GameScreenData(fresh, loaded).school(sid)
            self.assertEqual("架空新", detail["name"])
            self.assertEqual(initial, detail["coach"])
            session.state.advance_through("2026-04-04")
            loaded.state.advance_through("2026-04-04")
            self.assertEqual(session.state.completed_results(), loaded.state.completed_results())
            self.assertEqual(before, loaded.state.coaches.coaches)
            fresh.save_game(loaded)
            self.assertEqual(before, service(tmp).load_game("coach").state.coaches.coaches)

    def test_generation_does_not_change_players_abilities_or_matches(self):
        # 監督の作戦の傾向（段階F1）・打順の型（段階F3）・調子の重視（段階F4）・投手の配置転換（段階F5）は
        # 新規開始から試合に効く。それを中立（打順は監督なしと同じ打てる順、調子の加点・配置転換なし）にすれば、監督を作ること自体は選手・能力・試合を変えない
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(CoachBook, "strategy_multipliers", return_value=(1.0, 1.0, 1.0)), \
                patch.object(CoachBook, "batting_order_style", return_value=None), \
                patch.object(CoachBook, "form_reading", return_value=()), \
                patch.object(CoachBook, "shuffle_policy", return_value=(0.0, 0.0)):
            game = service(tmp, players=True)
            with patch.object(CoachBook, "generate", return_value=None):
                control = game.new_game("without", rng_seed=17, save_initial=False)
            actual = game.new_game("with", rng_seed=17, save_initial=False)
            self.assertTrue(actual.state.coaches.coaches)
            # 起動時に行う3月の試合、4月の試合・個人成績・球数まで比較。
            for day in ("2026-04-01", "2026-04-04"):
                control.state.advance_through(day)
                actual.state.advance_through(day)
                self.assertEqual(control.state.completed_results(), actual.state.completed_results())
                self.assertEqual(control.state.pending_match_details, actual.state.pending_match_details)
                self.assertEqual(control.state.primary.pitch_log, actual.state.primary.pitch_log)
                left, right = control.state.rosters, actual.state.rosters
                self.assertEqual(left.schools(2026), right.schools(2026))
                for sid in left.schools(2026):
                    a, b = left.roster(2026, sid), right.roster(2026, sid)
                    self.assertEqual(a, b)
                    self.assertEqual([left.ability(p) for p in a.players],
                                     [right.ability(p) for p in b.players])
            game.save_game(actual)
            loaded = service(tmp, players=True).load_game("with")
            self.assertEqual(actual.state.coaches.coaches, loaded.state.coaches.coaches)
            actual.state.advance_through("2026-04-06")
            loaded.state.advance_through("2026-04-06")
            self.assertEqual(actual.state.completed_results(), loaded.state.completed_results())


if __name__ == "__main__":
    unittest.main()
