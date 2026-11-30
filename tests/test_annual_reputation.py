"""年度評判：架空の確定成績、年度境界、入学・保存の再現性。"""
from datetime import date
from pathlib import Path
import pickle
from types import SimpleNamespace
import unittest

from game_core.annual_reputation import AnnualReputation
from game_core.roster_book import RosterBook
from game_core.school_reputation import reputation_for
from phase2_engine.career_state import CareerState
from phase2_engine.models import Team

ROOT = Path(__file__).resolve().parents[1]


def reputation(seed=7):
    book = AnnualReputation(ROOT, seed)
    book.values = {'SCH-A': -1., 'SCH-B': 1., 'SCH-C': 0.}
    book.intake_by_year = {2026: dict(book.values)}
    return book


def season(completed=True, day='2027-03-31', champion='SCH-A', runner_up='SCH-C', best4=('SCH-B',),
           entrants=('SCH-A', 'SCH-B', 'SCH-C')):
    outcome = SimpleNamespace(
        champion_school_id=champion, runner_up_school_id=runner_up,
        semifinalist_school_ids=list(best4), quarterfinalist_school_ids=[],
    )
    run = SimpleNamespace(entrant_school_ids=list(entrants), outcome=outcome)
    tournament = SimpleNamespace(
        is_complete=completed, to_competition_run=lambda: run,
        matches={'final': SimpleNamespace(completed_on=day)},
    )
    return SimpleNamespace(
        competitions={'CUP': tournament},
        repo=SimpleNamespace(competitions={'CUP': {'competition_type': 'summer_local_qualifier'}}),
    )


def spread_book(seed=7, schools=('SCH-1', 'SCH-2', 'SCH-3', 'SCH-4', 'SCH-5', 'SCH-6')):
    """評判がばらばらの学校（SCH-1 がいちばん下）。"""
    book = AnnualReputation(ROOT, seed)
    book.values = {sid: -1.5 + 0.6 * i for i, sid in enumerate(schools)}
    book.intake_by_year = {2026: dict(book.values)}
    return book


class AnnualReputationTests(unittest.TestCase):
    def test_schools_without_results_keep_their_order_whatever_the_seed(self):
        # 結果のない学校は同点。同点は前の評判の順なので、乱数の種によらず順位が動かない
        books = [spread_book(seed) for seed in (7, 19, 20261022)]
        for book in books:
            start = dict(book.values)
            for year in range(2027, 2032):
                book.update(date(year, 4, 1))
                order = sorted(book.values, key=book.values.get)
                self.assertEqual(sorted(start, key=start.get), order)
        self.assertEqual(books[0].values, books[1].values)
        self.assertEqual(books[0].values, books[2].values)

    def test_strong_school_without_results_is_not_pulled_to_a_random_place(self):
        # いちばん上の学校（SCH-6）は1年結果がなくても、結果のない学校の中のいちばん上にいる。
        # 勝ち上がった学校（SCH-1）だけがその上に来る
        for seed in (7, 19):
            book = spread_book(seed)
            book.collect({2026: season(champion='SCH-1', runner_up='', best4=(),
                                       entrants=('SCH-1', 'SCH-6'))})
            book.update(date(2027, 4, 1))
            others = sorted((sid for sid in book.values if sid != 'SCH-1'), key=book.values.get)
            self.assertEqual(['SCH-2', 'SCH-3', 'SCH-4', 'SCH-5', 'SCH-6'], others)
            self.assertGreater(book.values['SCH-1'], -1.5)

    def test_results_of_recent_years_count_with_weights(self):
        weights = AnnualReputation(ROOT, 7).config['recent_year_weights']
        self.assertEqual(3, len(weights))
        self.assertTrue(weights[0] > weights[1] > weights[2] > 0)

        def run(recent):
            book = spread_book()
            book.config = dict(book.config, recent_year_weights=recent)
            # SCH-1 は2026年度だけ優勝。その後の2年は結果なし
            book.collect({2026: season(champion='SCH-1', runner_up='', best4=(), entrants=('SCH-1',))})
            values = []
            for year in (2027, 2028, 2029, 2030):
                book.update(date(year, 4, 1))
                values.append(book.values['SCH-1'])
            return book, values

        multi, with_history = run(weights)
        _, one_year = run([1.0])
        # 1年目は同じ。2・3年目は前の年の優勝が重み付きで効き、評判が高いまま
        self.assertAlmostEqual(with_history[0], one_year[0])
        self.assertGreater(with_history[1], one_year[1])
        self.assertGreater(with_history[2], one_year[2])
        # 重みの年数より前の結果は残さない（保存も小さい）
        self.assertEqual({2028, 2029, 2030}, set(multi.yearly_points))
        self.assertEqual({}, multi.yearly_points[2030])


    def test_equal_points_summed_differently_still_tie_on_previous_reputation(self):
        # 0.6＋0.6×0.5 と 0.75＋0.6×0.25 はどちらも0.9点だが、小数では 0.8999… と 0.9 になる。
        # 同点として前の評判の順（SCH-2 の上に SCH-5）に並ぶ
        book = spread_book()
        # 順位がそのまま値に出るよう、前の値はほとんど残さない
        book.config = dict(book.config, recent_year_weights=[1.0, 0.6], carry=0.01, max_annual_change_z=100)
        book.updated_year = 2027
        book.yearly_points = {2027: {'SCH-5': 0.5, 'SCH-2': 0.25}}
        book.pending = {(2027, 'CUP'): ('2028-03-31', {'SCH-5': 0.6, 'SCH-2': 0.75})}
        self.assertNotEqual(0.6 + 0.6 * 0.5, 0.75 + 0.6 * 0.25)
        book.update(date(2028, 4, 1))
        top = sorted(book.values, key=book.values.get)[-2:]
        self.assertEqual(['SCH-2', 'SCH-5'], top)

    def test_initial_values_and_ranks_are_exactly_the_existing_values(self):
        initial = reputation_for(str(ROOT))
        saved = AnnualReputation(ROOT, 7)
        for sid in initial.school_ids:
            self.assertEqual(initial.program_z(sid, 7), saved.program_z(sid, 2026))
            self.assertEqual(initial.program_z(sid, 7), saved.program_z(sid, 2024))
        # ランクの各境界も含む全校を一度に比較する。
        order = sorted(saved.values, key=lambda sid: (saved.values[sid], sid))
        for i, sid in enumerate(order):
            expected = next(label for label, minimum in saved.rank_labels
                            if (i + .5) / len(order) >= minimum)
            self.assertEqual(initial.rank(sid, 7), expected)
            if i % 100 == 0 or i == len(order) - 1:
                self.assertEqual(initial.rank(sid, 7), saved.rank(sid))
        self.assertFalse(saved.update(date(2026, 4, 1)))

    def test_better_results_raise_reputation_more_from_equal_starting_values(self):
        book = reputation()
        book.values = dict.fromkeys(book.values, 0.0)
        book.collect({2026: season()})
        book.update(date(2027, 4, 1))
        self.assertGreater(book.values['SCH-A'], book.values['SCH-C'])
        self.assertGreater(book.values['SCH-C'], book.values['SCH-B'])

    def test_success_improves_reputation_and_several_years_reverse_the_order(self):
        book = reputation()
        start = dict(book.values)
        for year in range(2027, 2037):
            book.collect({year - 1: season(day=f'{year}-03-31')})
            self.assertTrue(book.update(date(year, 4, 1)))
            self.assertLessEqual(max(abs(book.values[s] - start[s]) for s in start),
                                 (year - 2026) * book.config['max_annual_change_z'] + 1e-12)
            if year == 2027:
                self.assertGreater(book.values['SCH-A'] - start['SCH-A'],
                                   book.values['SCH-B'] - start['SCH-B'])
                self.assertLess(book.values['SCH-A'], book.values['SCH-B'])
        self.assertGreater(book.values['SCH-A'], book.values['SCH-B'])

    def test_unfinished_march_cup_waits_until_next_april_and_is_counted_once(self):
        book = reputation()
        cup = season(completed=False)
        book.collect({2027: cup})
        self.assertFalse(book.pending)
        book.update(date(2027, 4, 1))
        self.assertNotIn((2027, 'CUP'), book.counted)
        cup.competitions['CUP'].is_complete = True
        cup.competitions['CUP'].matches['final'].completed_on = '2027-04-04'
        book.collect({2027: cup})
        book.collect({2027: cup})
        self.assertEqual(1, len(book.pending))
        self.assertFalse(book.update(date(2027, 4, 5)))
        saved = pickle.loads(pickle.dumps(book))
        for each in (book, saved):
            each.update(date(2028, 4, 1))
            self.assertFalse(each.pending)
            self.assertEqual({(2027, 'CUP')}, each.counted)
            values = dict(each.values)
            each.collect({2027: cup})
            self.assertFalse(each.update(date(2028, 4, 1)))
            self.assertEqual(values, each.values)
            self.assertFalse(each.pending)
        self.assertEqual(book.__dict__, saved.__dict__)

    def test_april_first_completion_is_excluded_and_year_ids_are_distinct(self):
        book = reputation()
        book.collect({2026: season(day='2027-04-01')})
        book.update(date(2027, 4, 1))
        self.assertEqual(1, len(book.pending))
        book.collect({2027: season(day='2028-03-31')})
        book.update(date(2028, 4, 1))
        self.assertEqual({(2026, 'CUP'), (2027, 'CUP')}, book.counted)

    def test_same_seed_same_actions_and_resume_are_identical(self):
        left, right = reputation(19), reputation(19)
        for year in range(2027, 2032):
            for book in (left, right):
                book.collect({year - 1: season(day=f'{year}-03-31')})
                book.update(date(year, 4, 1))
            right = pickle.loads(pickle.dumps(right))
        self.assertEqual(left.__dict__, right.__dict__)

    def test_update_alone_preserves_players_and_changes_only_new_intake(self):
        teams = {sid: Team(sid, 'P-' + sid, '架空高校' + sid[-1], '13')
                 for sid in ('SCH-A', 'SCH-B', 'SCH-C')}
        rep = reputation()
        rosters = RosterBook(teams.__getitem__, first_year=2026, career_seed=7)
        rosters.reputation = rep
        old = rosters.roster(2026, 'SCH-A')
        abilities = [rosters.ability(p) for p in old.players]
        profile = rosters.ability_generator.intake_model.profile
        before = profile(school_id='SCH-A', entry_year=2026, base_seed=7)
        # 条件をそろえ、同一入学年・同一選手の能力で評判だけを変える比較対象。
        control = pickle.loads(pickle.dumps(rosters))
        control.bind(teams.__getitem__)
        control.reputation.intake_by_year[2027] = dict(rep.values)
        rep.collect({2026: season()})
        rep.update(date(2027, 4, 1))
        self.assertEqual(abilities, [rosters.ability(p) for p in old.players])
        self.assertEqual(before, profile(school_id='SCH-A', entry_year=2026, base_seed=7))
        updated_profile = profile(school_id='SCH-A', entry_year=2027, base_seed=7)
        control_profile = control.ability_generator.intake_model.profile(
            school_id='SCH-A', entry_year=2027, base_seed=7,
        )
        self.assertEqual(updated_profile.cohort_quality_z, control_profile.cohort_quality_z)
        new = rosters.roster(2027, 'SCH-A')
        other = control.roster(2027, 'SCH-A')
        fresh = [p for p in new.players if p.entry_year == 2027]
        self.assertEqual(new, other)
        # 評判の差は小さいので、新入生の能力をまとめて比べる
        self.assertGreater(sum(sum(rosters.state(p).values) for p in fresh),
                           sum(sum(control.state(p).values) for p in fresh))
        returned = [p for p in new.players if p.entry_year < 2027]
        by_id = dict(zip((p.player_id for p in old.players), abilities))
        self.assertTrue(all(rosters.ability(p).contact == by_id[p.player_id].contact for p in returned))

    def test_career_updates_before_growth_can_generate_april_newcomers(self):
        rep = reputation()
        fake = season()
        fake.start_date = fake.current_date = date(2027, 3, 31)
        fake.play_today = lambda: []
        fake.calendar_rows = {}
        fake.annual_templates = {}
        observed = []
        rosters = SimpleNamespace(grow=lambda _: observed.append(rep.updated_year), set_today=lambda _: None)
        state = CareerState({2026: fake}, current_date=fake.current_date, reputation=rep, rosters=rosters)
        state.next_day()
        self.assertEqual([2027], observed)
        self.assertEqual(2027, rep.updated_year)
        self.assertEqual({(2026, 'CUP')}, rep.counted)


if __name__ == '__main__':
    unittest.main()


def prefecture_season(competition_type, matches=(), champion='SCH-S', runner_up='SCH-W'):
    """SCH-S は県98（強い県）、SCH-W・SCH-W2 は県99（弱い県）。"""
    outcome = SimpleNamespace(champion_school_id=champion, runner_up_school_id=runner_up,
                              semifinalist_school_ids=[], quarterfinalist_school_ids=[])
    run = SimpleNamespace(entrant_school_ids=['SCH-S', 'SCH-W', 'SCH-W2'], outcome=outcome)
    played = {f'M{i}': SimpleNamespace(completed_on='2026-08-20', winner_id=w, loser_id=l)
              for i, (w, l) in enumerate(matches)} or {'F': SimpleNamespace(completed_on='2026-08-20',
                                                                             winner_id='', loser_id='')}
    tournament = SimpleNamespace(is_complete=True, to_competition_run=lambda: run, matches=played)
    prefectures = {'SCH-S': '98', 'SCH-W': '99', 'SCH-W2': '99'}
    return SimpleNamespace(
        competitions={'CUP': tournament}, history=[],
        repo=SimpleNamespace(competitions={'CUP': {'competition_type': competition_type}},
                             team=lambda sid: SimpleNamespace(prefecture_code=prefectures[sid])))


class PrefectureStrengthTests(unittest.TestCase):
    def book(self):
        book = AnnualReputation(ROOT, 7)
        book.config = {**book.config, 'prefecture_strength': {
            'weighted_competition_types': ['summer_local_qualifier'], 'scale': 2.0, 'decay': 0.5, 'shrink_games': 0}}
        book.prefecture_wins, book.prefecture_games = {'98': 6.0, '99': 2.0}, {'98': 8.0, '99': 8.0}
        return book

    def test_prefectural_points_are_weighted_by_prefecture_strength(self):
        book = self.book()
        book.collect({2026: prefecture_season('summer_local_qualifier')})
        _, points = book.pending[(2026, 'CUP')]
        champion, runner_up = book.config['finish_points']['champion'], book.config['finish_points']['runner_up']
        self.assertAlmostEqual(champion * (1 + 2.0 * (0.75 - 0.5)), points['SCH-S'])
        self.assertAlmostEqual(runner_up * (1 + 2.0 * (0.25 - 0.5)), points['SCH-W'])

    def test_results_across_prefectures_are_not_weighted(self):
        book = self.book()
        book.collect({2026: prefecture_season('autumn_regional')})
        _, points = book.pending[(2026, 'CUP')]
        weight = book.config['competition_weights']['autumn_regional']
        self.assertAlmostEqual(book.config['finish_points']['champion'] * weight, points['SCH-S'])

    def test_prefectural_points_can_be_weighted_by_hardball_member_count(self):
        book = self.book()
        book.config['prefecture_strength']['member_count_power'] = 0.5
        members = {**dict.fromkeys(('SCH-S', 'SCH-S2'), '98'),
                   **{f'SCH-W{i}': '99' for i in range(8)}, 'SCH-UNKNOWN': ''}
        local = prefecture_season('summer_local_qualifier')
        local.repo.hardball_school_prefectures = lambda: members
        book.collect({2026: local})
        _, points = book.pending[(2026, 'CUP')]
        self.assertAlmostEqual(1.5 * (2 / 5) ** 0.5, points['SCH-S'])
        self.assertAlmostEqual(0.6 * 0.5 * (8 / 5) ** 0.5, points['SCH-W'])

        book.collect({2027: prefecture_season('autumn_regional')})
        _, regional_points = book.pending[(2027, 'CUP')]
        self.assertAlmostEqual(book.config['competition_weights']['autumn_regional'], regional_points['SCH-S'])

    def test_koshien_games_update_strength_without_same_prefecture_games(self):
        book = self.book()
        book.collect({2026: prefecture_season('national_championship', matches=[
            ('SCH-W', 'SCH-S'), ('SCH-W', 'SCH-W2')])})       # 県99が県98に勝つ。県99どうしは数えない
        book.update(date(2027, 4, 1))
        self.assertEqual({'98': 3.0, '99': 2.0}, book.prefecture_wins)       # 6×0.5、2×0.5＋1
        self.assertEqual({'98': 5.0, '99': 5.0}, book.prefecture_games)      # 8×0.5＋1
        self.assertAlmostEqual(0.4, book.prefecture_rate('99'))
        # 入部品質に使う県の強さは年度ごとに固定（開始の年度は史実の値のまま）
        self.assertAlmostEqual(0.4, book.prefecture_intake_rate('99', 2027))
        self.assertNotAlmostEqual(0.4, book.prefecture_intake_rate('99', 2026))
        with self.assertRaises(ValueError):
            book.prefecture_intake_rate('99', 2028)

    def test_weight_does_not_go_below_the_floor(self):
        book = self.book()
        book.config['prefecture_strength'] = {**book.config['prefecture_strength'], 'scale': 10.0, 'min_factor': 0.2}
        self.assertAlmostEqual(0.2, book.prefecture_factor('99'))            # 1＋10×(0.25−0.5) は負
        self.assertAlmostEqual(3.5, book.prefecture_factor('98'))
        self.assertEqual(1, book.prefecture_floor_count(('98', '99', '')))
