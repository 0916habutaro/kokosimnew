"""神宮大会（10校）の日割り。1回戦を勝った学校は、中1日で準々決勝を戦う。"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import unittest

from phase2_engine.main_tournament import bye_layout_for
from phase2_engine.national_day_plan import load_plans, match_dates
from phase2_engine.tournament_runtime import MainTournamentRuntimeState


DATA_ROOT = Path(__file__).resolve().parents[1] / "data"
DATES = ["2030-11-19", "2030-11-20", "2030-11-21", "2030-11-22", "2030-11-24"]


class AutumnChampionshipDayTests(unittest.TestCase):
    def test_first_round_winners_rest_before_the_quarterfinals(self):
        plan = load_plans(DATA_ROOT)["national_autumn_championship"]
        for seed in range(40):
            runtime = MainTournamentRuntimeState.create(
                competition_id="CMPX", reference_year=2030, generation_seed=seed,
                stage_id="STGX", entrants=[f"SCHX{i:02d}" for i in range(10)],
                bye_layout=bye_layout_for("national_autumn_championship"),
            )
            planned = match_dates(plan, runtime, DATES)
            per_day = Counter(planned.values())
            self.assertEqual([2, 2, 2, 2, 1], [per_day[day] for day in DATES])
            first = runtime.match_ids_by_round[1]
            for index, match_id in enumerate(runtime.match_ids_by_round[2]):
                after_first_round = bool(set(first[2 * index:2 * index + 2]) & set(planned))
                self.assertEqual(DATES[2] if after_first_round else DATES[1], planned[match_id])
        # 出場校の数や日数が合わなければ使わない
        self.assertEqual({}, match_dates(plan, runtime, DATES[:4]))


if __name__ == "__main__":
    unittest.main()
