"""投手を使い切らない継投と、投手がいなくなったあとの野手の登板（pitching_usage の staff_pacing・emergency_fielder）。"""
import copy
import unittest
from dataclasses import replace

from game_core.match_contract import MatchSimulationInput, TeamMatchInput
from game_core.match_simulator import MatchSimulator
from game_core.team_strength import TeamStrengthGenerator
from test_stage13b3_team_strength import make_roster_abilities

BEATEN, STRONG = "FAKE-PACE-A", "FAKE-PACE-B"


class Shelled(MatchSimulator):
    """BEATEN の投手が打たれ続け、BEATEN は点を取れない（接戦にならない）試合。"""

    def _event_weights(self, batter, pitcher, *args, **kwargs):
        weights = super()._event_weights(batter, pitcher, *args, **kwargs)
        if pitcher.school_id == BEATEN:
            weights = {**weights, "single": weights["single"] * 3.0, "home_run": weights["home_run"] * 3.0}
            return weights
        return {event: float(event == "strikeout") for event in weights}


class PitchingStaffPacingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gen = TeamStrengthGenerator()
        cls.teams = []
        for sid in (BEATEN, STRONG):
            abilities = tuple(replace(a, player_id=f"{sid}-{a.player_id}") for a in make_roster_abilities(school_id=sid))
            cls.teams.append(TeamMatchInput(sid, gen.generate(abilities), abilities))
        cls.staff = MatchSimulator()._pitcher_order(cls.teams[0])

    def games(self, pitchers, sim=None, count=6):
        """BEATEN が ``pitchers`` 人しか投げられない試合の、BEATEN の投手の成績（登板順）。"""
        sim = sim or Shelled()
        allowed = {pid: 500 if i < pitchers else 0 for i, pid in enumerate(self.staff)}
        for number in range(count):
            result = sim.simulate(
                MatchSimulationInput(f"PACE-{number}", "FAKE-PACE-CUP", 2026, 20261225 + number, *self.teams,
                                     team_generation_seed=2026100701),
                pitch_allowances=allowed)
            yield [p for p in result.pitcher_stats if p.school_id == BEATEN and p.batters_faced]

    def test_thin_staff_keeps_the_pitcher_until_many_runs_or_heavy_fatigue(self):
        sim = MatchSimulator()
        usage, change = sim.params["pitching_usage"], sim.params["fatigue"]["change"]
        pitcher = self.teams[0].player_abilities[0]

        def changed(thin, runs=0, faced=10, fatigue=0.0):
            return sim._should_change_pitcher(
                pitcher=pitcher, stats={"batters_faced": faced, "runs_allowed": runs}, starter=False,
                has_next=True, fatigue=fatigue, thin_staff=thin)

        hook, limit = usage["runs_allowed_quick_hook"], usage["staff_pacing"]["runs_allowed"]
        self.assertEqual((True, False, True), (changed(False, hook), changed(True, hook), changed(True, limit)))
        self.assertEqual((True, False), (changed(False, faced=30), changed(True, faced=30)))
        tired = change["reliever_points"]
        self.assertEqual((True, False, True), (changed(False, fatigue=tired, faced=5), changed(True, fatigue=tired),
                                               changed(True, fatigue=change["starter_points"])))

    def test_pitchers_are_not_used_up_early_and_nobody_is_left_on_the_mound(self):
        rule = MatchSimulator().params["pitching_usage"]["emergency_fielder"]
        fielders = 0
        for pitchers in (1, 2, 4):
            for rows in self.games(pitchers):
                pros = [p for p in rows if p.player_id in self.staff]
                others = [p for p in rows if p.player_id not in self.staff]
                self.assertLessEqual(len(others), rule["max_fielders"])
                fielders += len(others)
                if others:
                    # 野手が投げるのは、投げられる投手がいなくなってから
                    self.assertEqual(pitchers, len(pros))
                    self.assertEqual(rows, pros + others)
                if len(others) < rule["max_fielders"]:
                    # 大量失点のまま投げ続ける投手はいない（代えるのは次の打者の前。最後の1打席の4点の
                    # うち3点と、残した走者3人の生還までは目安を超える）
                    self.assertLessEqual(max(p.runs_allowed for p in pros), rule["runs_allowed"] + 6)
        self.assertGreater(fielders, 0)

    def test_without_the_fielder_rule_the_last_pitcher_stays(self):
        sim = Shelled()
        sim.params = copy.deepcopy(sim.params)
        sim.params["pitching_usage"]["emergency_fielder"]["max_fielders"] = 0
        for rows in self.games(1, sim, count=2):
            self.assertEqual([self.staff[0]], [p.player_id for p in rows])


if __name__ == "__main__":
    unittest.main()
