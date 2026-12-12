"""投手の配置転換：降りた投手を守備に残し、あとで投手に戻す（段階F5。架空の学校・選手）。"""
from collections import Counter
from dataclasses import replace
import unittest
from unittest.mock import patch

from game_core.coaches import CoachTactics
from game_core.highlights import game_highlights
from game_core.match_contract import MatchSimulationInput, TeamMatchInput, validate_match_simulation_result
from game_core.match_simulator import LineupAdjustment, MatchSimulator
from game_core.team_strength import TeamStrengthGenerator
from phase2_engine.screen.match_summary import pitchers_of_record
from test_stage13b3_team_strength import make_roster_abilities

SEED = 2026100701
SHUFFLER = CoachTactics(shuffle_rate=0.8)


class PitcherShuffleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sim = MatchSimulator()
        generator = TeamStrengthGenerator()
        cls.teams = []
        for sid in ('FAKE-A', 'FAKE-B'):
            players = tuple(replace(p, player_id=f'{sid}-{p.player_id}')
                            for p in make_roster_abilities(school_id=sid, seed=SEED))
            cls.teams.append(TeamMatchInput(sid, generator.generate(players), players))

    @classmethod
    def play(cls, i, tactics=SHUFFLER, **kwargs):
        match = MatchSimulationInput(f'MATCH-{i}', 'FAKE-CUP', 2026, SEED, *cls.teams)
        result = cls.sim.simulate(match, tactics={'FAKE-A': tactics, 'FAKE-B': tactics}, **kwargs)
        validate_match_simulation_result(result, match)
        return match, result

    @staticmethod
    def shuffles(result):
        return [(part.school_id, change) for part in result.team_participation for change in part.changes
                if change.reason in ('pitcher_to_field', 'pitcher_return')]

    def test_a_pitcher_moved_to_the_field_returns_and_his_stats_add_up(self):
        def change_after_first_batter(*, pitcher, stats, starter, has_next, **_):
            return pitcher.school_id == 'FAKE-B' and starter and has_next and stats['batters_faced'] == 1

        # 先発が先頭打者に本塁打を打たれて野手に回り、救援が1人投げたら戻る。
        script = iter(['home_run'])
        with (
            patch.object(self.sim, '_should_change_pitcher', side_effect=change_after_first_batter),
            patch.dict(self.sim.params['pitcher_shuffle']['return'], min_points=0),
            patch.object(self.sim, '_weighted_choice', side_effect=lambda *_: next(script, 'strikeout')),
            patch.object(self.sim, '_choose_tactic', return_value=None),
        ):
            _, result = self.play(0, replace(SHUFFLER, shuffle_rate=1.0))

        shuffles = self.shuffles(result)
        self.assertEqual([('FAKE-B', 'pitcher_to_field'), ('FAKE-B', 'pitcher_return')],
                         [(school, change.reason) for school, change in shuffles])
        (_, to_field), (_, returned) = shuffles
        self.assertLess(to_field.sequence, returned.sequence)
        back = next(c.after_player_id for c in returned.defensive_changes if c.defensive_position == 'P')
        self.assertIn(back, [c.after_player_id for c in to_field.defensive_changes if c.defensive_position != 'P'])
        pitched = [event.pitcher_id for event in result.events if event.defense_school_id == 'FAKE-B']
        self.assertEqual(back, pitched[0])
        self.assertNotEqual(back, pitched[1])
        self.assertEqual(back, pitched[2])
        rows = [row for row in result.pitcher_stats if row.player_id == back]
        self.assertEqual(1, len(rows))
        self.assertEqual(pitched.count(back), rows[0].batters_faced)
        detail = result.to_dict()
        detail['highlights'] = game_highlights(result.events)
        self.assertEqual(('FAKE-B', back), pitchers_of_record(detail)['loss'])

    def test_pitch_allowance_counts_both_outings(self):
        staff = {t.school_id: t.team_strength.pitching_staff.entries[0].player_id for t in self.teams}
        allowances = {pid: 95 for pid in staff.values()}
        # 上限に届いた打者の打撃が終わるまでは投げられる（game_rules_v1 の pitch_limit）ので、
        # 超えるのは最後の打者の1打席の分まで
        rule = self.sim.params['pitch_count']
        one_batter = (max(low + extra for low, extra in rule['by_event'].values())
                      + int(rule['tendency']['max_extra'])
                      + int(self.sim.params['strategy']['two_strike']['extra_pitches']))
        returned = 0
        for i in range(120):
            _, result = self.play(i, pitch_allowances=allowances)
            for row in result.pitcher_stats:
                if row.player_id in allowances:
                    self.assertLess(row.pitches, 95 + one_batter)
            returned += sum(c.reason == 'pitcher_return' for _, c in self.shuffles(result))
        self.assertGreater(returned, 0)

    def test_neutral_or_low_coaches_never_shuffle(self):
        for tactics in (CoachTactics(), CoachTactics(shuffle_rate=0.0, return_misread=0.4)):
            for i in range(60):
                _, result = self.play(i, tactics)
                self.assertEqual([], self.shuffles(result))

    def test_poor_judges_bring_the_pitcher_back_at_worse_times(self):
        def early_share(tactics):
            early = total = 0
            for i in range(200):
                _, result = self.play(i, tactics)
                for _, change in self.shuffles(result):
                    if change.reason == 'pitcher_return':
                        total += 1
                        early += change.moment.inning < 7
            return early / total
        self.assertLess(early_share(SHUFFLER), early_share(replace(SHUFFLER, return_misread=0.4)))

    def test_rules_once_per_inning_and_no_return_after_leaving(self):
        team = self.teams[1]
        lineup = team.team_strength.starting_lineup
        ace, right = lineup.player_for_position('P'), lineup.player_for_position('RF')
        swap = (('P', right), ('RF', ace))
        back = (('P', ace), ('RF', right))
        # 1回表（相手が攻める）の間に、投手と右翼を入れ替えて戻す・もう一度入れ替える
        changes = tuple(LineupAdjustment(n, team.school_id, defensive_changes=d)
                        for n, d in ((2, swap), (3, back), (4, swap)))
        self.play(0, CoachTactics(), lineup_changes=changes)
        # 同じイニングに同じ投手が2度は戻れない
        with self.assertRaisesRegex(ValueError, 'once per inning'):
            self.play(0, CoachTactics(), lineup_changes=changes + (
                LineupAdjustment(5, team.school_id, defensive_changes=back),))
        # 退いた投手は戻れない（控えと代わったあと）
        bench = next(p.player_id for p in team.player_abilities
                     if p.player_id not in set(lineup.starter_ids) and p.primary_position != 'P')
        changes = (LineupAdjustment(2, team.school_id, defensive_changes=swap),
                   LineupAdjustment(3, team.school_id, batting_changes=(
                       (next(e.batting_order for e in lineup.entries if e.player_id == ace), bench),),
                       defensive_changes=(('RF', bench),)),
                   LineupAdjustment(4, team.school_id, defensive_changes=(('P', ace),)))
        with self.assertRaises(ValueError):
            self.play(0, CoachTactics(), lineup_changes=changes)


class DHGameShuffleTests(unittest.TestCase):
    """DHを宣言した試合：投手が守備に就くとDHは消え、救援はDHの打順に入る。"""

    @classmethod
    def setUpClass(cls):
        cls.sim = MatchSimulator()
        generator = TeamStrengthGenerator()
        cls.teams = []
        for sid in ('FAKE-A', 'FAKE-B'):
            players = tuple(replace(p, player_id=f'{sid}-{p.player_id}')
                            for p in make_roster_abilities(school_id=sid, seed=SEED))
            cls.teams.append(TeamMatchInput(sid, generator.generate(players, dh_mode='normal'), players))

    def test_shuffle_ends_the_dh_and_the_reliever_bats_in_the_dh_slot(self):
        from game_core.match_state import replay_team_participation

        checked = returned = 0
        # 投手に戻る場面は100試合に数回しかないので、200試合で確かめる
        for i in range(200):
            match = MatchSimulationInput(f'MATCH-{i}', 'FAKE-CUP', 2026, SEED, *self.teams)
            result = self.sim.simulate(match, tactics={'FAKE-A': SHUFFLER, 'FAKE-B': SHUFFLER})
            validate_match_simulation_result(result, match)
            for part in result.team_participation:
                dh = part.starting_designated_hitter_id
                for change in part.changes:
                    returned += change.reason == 'pitcher_return'
                    if change.reason != 'pitcher_to_field' or dh is None:
                        continue
                    record = replace(part, changes=part.changes[:change.sequence], fielding_player_ids=())
                    state = replay_team_participation(record, 2026)
                    reliever = state.current_pitcher_id
                    batters = [s.player_id for s in state.batting_order]
                    moved = next(c.after_player_id for c in change.defensive_changes if c.defensive_position != 'P')
                    self.assertIsNone(state.designated_hitter_id)
                    self.assertIn(moved, batters)
                    self.assertIn(reliever, batters)
                    self.assertIn(dh, state.exited_player_ids)
                    checked += 1
        self.assertGreater(checked, 5)
        self.assertGreater(returned, 0)


class ReturnResponsibilityTests(unittest.TestCase):
    """同じ回に投手A → B → A（再登板）と代わったときの走者の責任と自責点（9.16(g)(i)）。"""

    def test_runner_put_on_by_the_reliever_is_charged_to_the_reliever(self):
        from game_core.match_simulator import _EarnedRunTracker, _RunnerResponsibilityTracker

        responsibility, earned = _RunnerResponsibilityTracker(), _EarnedRunTracker()
        plays = [  # (投手, 打者, 結果, 前の塁, 後の塁, 生還, アウト)
            ('A', 'X1', 'strikeout', [None, None, None], [None, None, None], [], 1),
            ('B', 'X2', 'triple', [None, None, None], [None, None, 'X2'], [], 0),
            ('A', 'X3', 'single', [None, None, 'X2'], ['X3', None, None], ['X2'], 0),
        ]
        outs = 0
        charged = []
        for no, (pitcher, batter, event, before, after, scored, made) in enumerate(plays, start=1):
            runners = responsibility.record_play(
                bases_before=before, bases_after=after, scored_runner_ids=scored, batter_id=batter,
                pitcher_id=pitcher, event_type=event, plate_appearance_no=no)
            earned.record_play(bases_before=before, bases_after=after, scored_runners=runners,
                               batter_id=batter, pitcher_id=pitcher, event_type=event,
                               plate_appearance_no=no, outs_before=outs, outs_on_play=made)
            charged += [r.responsible_pitcher_id for r in runners]
            outs += made
        self.assertEqual(['B'], charged)
        self.assertEqual(Counter({'B': 1}), earned.earned_runs())


class ReturnDecisionThroughAGameTests(unittest.TestCase):
    """生成した試合から勝敗判定まで：A が二塁打 → B が四球 → A が再登板して三塁打 → 2対0。"""

    def test_runner_left_by_the_returning_pitcher_decides_the_loss(self):
        generator = TeamStrengthGenerator()
        teams = []
        for sid in ('FAKE-A', 'FAKE-B'):
            players = tuple(replace(p, player_id=f'{sid}-{p.player_id}')
                            for p in make_roster_abilities(school_id=sid, seed=SEED))
            teams.append(TeamMatchInput(sid, generator.generate(players), players))
        defense = teams[1]
        lineup = defense.team_strength.starting_lineup
        ace, right = lineup.player_for_position('P'), lineup.player_for_position('RF')
        reliever = next(e.player_id for e in defense.team_strength.pitching_staff.entries
                        if e.player_id not in lineup.starter_ids)
        slot = next(e.batting_order for e in lineup.entries if e.player_id == right)
        changes = (
            # 2人目の前に A を右翼へ、B が投手（右翼手の打順）。3人目の前に A が投手に戻る
            LineupAdjustment(2, 'FAKE-B', batting_changes=((slot, reliever),),
                             defensive_changes=(('P', reliever), ('RF', ace))),
            LineupAdjustment(3, 'FAKE-B', defensive_changes=(('P', ace), ('RF', reliever))),
        )
        script = iter(['double', 'walk', 'triple'])
        sim = MatchSimulator()
        match = MatchSimulationInput('MATCH-RETURN', 'FAKE-CUP', 2026, SEED, *teams)
        with patch.object(MatchSimulator, '_weighted_choice',
                          staticmethod(lambda rng, weights: next(script, 'strikeout'))), \
                patch.object(MatchSimulator, '_field_ball', lambda self, e, **k: (e, None)), \
                patch.object(MatchSimulator, '_choose_tactic', return_value=None), \
                patch.object(MatchSimulator, '_wild_pitch_or_passed_ball', return_value=None), \
                patch.object(MatchSimulator, '_attempt_steal', return_value=None):
            result = sim.simulate(match, lineup_changes=changes)
        validate_match_simulation_result(result, match)
        self.assertEqual((2, 0), (result.team1_score, result.team2_score))
        runs = {r.player_id: r.runs_allowed for r in result.pitcher_stats if r.school_id == 'FAKE-B'}
        self.assertEqual(1, runs[ace])
        self.assertEqual(1, runs[reliever])
        detail = result.to_dict()
        detail['highlights'] = game_highlights(result.events)
        # 先に本塁を踏んだのは A の走者（二塁走者）。決勝点なので敗戦は A
        self.assertEqual(('FAKE-B', ace), pitchers_of_record(detail)['loss'])


class CoachShufflePolicyTests(unittest.TestCase):
    def test_rate_from_pitcher_shuffle_and_misread_from_pitching_change(self):
        from test_coach_intake import books

        book = books(50)[1]
        coach = book.coaches['C-FAKE-A']
        self.assertEqual((0.112, round(0.4 * 50 / 99, 6)), book.shuffle_policy(coach))
        for low in (1, 30, 40, 43):
            self.assertEqual(0.0, book.shuffle_policy(replace(coach, pitcher_shuffle=low))[0])
        self.assertEqual(0.9, book.shuffle_policy(replace(coach, pitcher_shuffle=100))[0])
        self.assertEqual(0.0, book.shuffle_policy(replace(coach, pitching_change=100))[1])
        self.assertEqual(0.4, book.shuffle_policy(replace(coach, pitching_change=1))[1])


if __name__ == '__main__':
    unittest.main()
