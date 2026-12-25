"""夏の地方大会の準々決勝を、決まった日数（summer_quarterfinal_days.csv）に分ける。"""
from __future__ import annotations

from types import SimpleNamespace
import unittest

from phase2_engine.competition_schedule_runtime import ScheduledCompetitionRuntime


DATES = [f"2030-07-{day:02d}" for day in range(1, 13)]


def round_days(plan, dates, quarterfinal_days) -> list[int]:
    """残りの回戦 plan（回戦, 試合数）を dates に入れたときの、回戦ごとの日数。"""
    remaining = list(plan)
    state = ScheduledCompetitionRuntime(
        repo=None, runtime=SimpleNamespace(remaining_rounds=lambda: remaining),
        competition_id="CMPX", competition_name="", calendar_dates=list(dates),
        stage_date_lists={}, calendar_status="", quarterfinal_days=quarterfinal_days,
    )
    out, left = [], list(dates)
    while remaining:
        days = state._round_dates("MAIN", remaining[0][0], left)
        if not days:
            return []
        out.append(len(days))
        left = left[len(days):]
        remaining.pop(0)
    return out


class QuarterfinalDaysTests(unittest.TestCase):
    PLAN = [(1, 20), (2, 16), (3, 8), (4, 4), (5, 2), (6, 1)]

    def test_quarterfinals_take_the_given_days(self):
        self.assertEqual([4, 3, 2, 1, 1, 1], round_days(self.PLAN, DATES, 0))
        self.assertEqual([3, 3, 2, 2, 1, 1], round_days(self.PLAN, DATES, 2))
        # 1日の大会は、日が余っても1日のまま
        self.assertEqual([1, 1, 1], round_days(self.PLAN[3:], DATES[:3], 1))
        spread = round_days(self.PLAN[2:], DATES, 1)
        self.assertEqual(1, spread[1])
        self.assertEqual(len(DATES), sum(spread))

    def test_one_day_when_the_schedule_is_short(self):
        self.assertEqual([1] * 6, round_days(self.PLAN, DATES[:6], 2))
        self.assertEqual([], round_days(self.PLAN, DATES[:5], 2))


if __name__ == "__main__":
    unittest.main()
