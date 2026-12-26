"""本大会の残りの回戦は、大会の進行の作り（予選・シード決めの有無）によらず数えられる。"""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from phase2_engine.competition_schedule_runtime import ScheduledCompetitionRuntime


class MainRoundPlanTests(unittest.TestCase):
    def test_rounds_are_counted_for_every_stage_layout(self):
        rounds = [(1, 8), (2, 4), (3, 2), (4, 1)]
        main = SimpleNamespace(remaining_rounds=lambda: rounds)
        qualifier = SimpleNamespace(main_runtime=main)
        layouts = {
            "本大会だけ": main,
            "予選から": qualifier,
            "シード決めと予選から": SimpleNamespace(main_runtime=None, qualifier_runtime=qualifier),
            "シード決めから": SimpleNamespace(main_runtime=main, qualifier_runtime=None),
        }
        for name, runtime in layouts.items():
            state = ScheduledCompetitionRuntime(
                repo=None, runtime=runtime, competition_id="CMPX", competition_name="",
                calendar_dates=[], stage_date_lists={}, calendar_status="",
            )
            self.assertEqual(rounds, state._round_plan("MAIN"), name)
            self.assertEqual([], state._round_plan("BRANCH_QUALIFIER"), name)


if __name__ == "__main__":
    unittest.main()
