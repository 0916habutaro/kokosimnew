"""先攻・後攻：組み合わせの上下ではなく試合ごとに決め、記録は先攻を team1 にする（架空の学校・選手）。"""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from game_core.tournament_bridge import AbilityMatchResolver
from phase2_engine.competition_schedule_runtime import ScheduledCompetitionRuntime, ScheduledRuntimeMatch
from phase2_engine.models import MatchResolution
from phase2_engine.screen.competition_views import _later_match


def team(school_id, strength):
    return SimpleNamespace(school_id=school_id, team_strength=SimpleNamespace(
        batting_strength=strength, pitching_strength=strength))


class TossTests(unittest.TestCase):
    def share(self, first, second, *, probability=0.62, sink=True):
        """team2 が先攻になる割合。"""
        resolver = object.__new__(AbilityMatchResolver)
        resolver.game_rules = {"batting_order": {"stronger_bats_second": probability}}
        resolver.detail_sink = {} if sink else None
        picks = [resolver._team2_bats_first(
            match_id=f"M{i}", competition_id="FAKE-CUP", reference_year=2026, generation_seed=7,
            team1=first, team2=second) for i in range(2000)]
        return sum(picks) / len(picks)

    def test_the_stronger_side_bats_second_more_often_wherever_it_is_drawn(self):
        strong, weak = team("FAKE-A", 60), team("FAKE-B", 40)
        self.assertAlmostEqual(0.62, self.share(strong, weak), delta=0.04)
        self.assertAlmostEqual(0.38, self.share(weak, strong), delta=0.04)
        self.assertEqual(1.0, self.share(strong, weak, probability=1))
        self.assertEqual(0.0, self.share(weak, strong, probability=1))

    def test_results_embedded_in_the_bracket_keep_the_bracket_order(self):
        self.assertEqual(0.0, self.share(team("FAKE-A", 60), team("FAKE-B", 40), sink=False))


class RecordTests(unittest.TestCase):
    @staticmethod
    def record():
        return ScheduledRuntimeMatch(
            competition_id="FAKE-CUP", competition_name="架空大会", match_id="M1", match_date="2026-07-10",
            date_source="test", stage_code="MAIN", phase_code="MAIN_BRACKET", round_no=1, round_name="1回戦",
            group_id="", group_name="", team1_id="FAKE-A", team1_name="架空A",
            team2_id="FAKE-B", team2_name="架空B")

    def played(self, batting_first_id):
        record = self.record()
        ScheduledCompetitionRuntime._complete_record(SimpleNamespace(), record, MatchResolution(
            winner_id="FAKE-B", loser_id="FAKE-A", team1_score=2, team2_score=5,
            score_source="ability_model_v1", batting_first_id=batting_first_id))
        return record

    def test_the_record_puts_the_side_batting_first_as_team1(self):
        kept, swapped = self.played("FAKE-A"), self.played("FAKE-B")
        self.assertEqual(("FAKE-A", "架空A", 2, "FAKE-B", "架空B", 5),
                         (kept.team1_id, kept.team1_name, kept.team1_score,
                          kept.team2_id, kept.team2_name, kept.team2_score))
        self.assertEqual(("FAKE-B", "架空B", 5, "FAKE-A", "架空A", 2),
                         (swapped.team1_id, swapped.team1_name, swapped.team1_score,
                          swapped.team2_id, swapped.team2_name, swapped.team2_score))
        self.assertEqual("FAKE-B", swapped.winner_id)
        # 先攻を決めない結果（得点だけの結果など）は組み合わせの並びのまま
        self.assertEqual("FAKE-A", self.played("").team1_id)

    def test_the_bracket_shows_each_score_beside_its_own_school(self):
        bracket = SimpleNamespace(match_id="M1", team1="FAKE-A", team2="FAKE-B", winner="FAKE-B", status="completed")
        for first in ("FAKE-A", "FAKE-B"):
            row = _later_match(bracket, self.played(first))
            self.assertEqual(("FAKE-A", 2, "FAKE-B", 5),
                             (row["team1_id"], row["team1_score"], row["team2_id"], row["team2_score"]))


if __name__ == "__main__":
    unittest.main()
