"""選手の成長（game_core/player_growth.py）。"""
from __future__ import annotations

from collections import Counter
import random
import unittest

from game_core.abilities import PlayerAbilityGenerator
from game_core.player_growth import PITCH_OFFSET, POTENTIAL_SCALE, SCALARS, TYPES, PlayerGrowth

# 球種の選び方は名簿の生成と同じ設定のもの（PlayerAbilityGenerator.pitch_mix）を渡す
PITCH_MIX = PlayerAbilityGenerator().pitch_mix


CONTACT = SCALARS.index("contact")
VELOCITY = SCALARS.index("velocity_kmh")
MONTHS = (4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3)


def _values(level: int, *, pitcher: bool = False) -> bytearray:
    values = [level] * 11 + [0, 0]
    values += [140, level, level, level, level, level, level, level] if pitcher else [0] * 8
    values += [80] * 9
    if pitcher:
        values += [0, level, level, 100]
    return bytearray(values)


class PlayerGrowthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.growth = PlayerGrowth()

    def _year(self, values, *, grade, type_index=1, potential=POTENTIAL_SCALE,
              games=0, position="SS", seed=1):
        rng = random.Random(seed)
        for month in MONTHS:
            self.growth.grow(
                values, position=position, grade=grade, type_index=type_index,
                potential=potential, games=games, month=month, rng=rng,
            )
        return values

    def _mean_gain(self, level=50, runs=300, **kwargs):
        total = 0
        for seed in range(runs):
            values = self._year(_values(level), seed=seed, **kwargs)
            total += values[CONTACT] - level
        return total / runs

    def test_three_years_of_a_normal_player_add_about_the_configured_total(self):
        total = 0.0
        runs = 200
        for seed in range(runs):
            values = _values(50)
            for grade in (1, 2, 3):
                self._year(values, grade=grade, seed=seed * 3 + grade)
            total += values[CONTACT] - 50
        configured = self.growth.totals[CONTACT]
        self.assertTrue(configured * 0.75 < total / runs < configured, total / runs)

    def test_types_differ_by_grade(self):
        index = {name: i for i, name in enumerate(TYPES)}
        early1 = self._mean_gain(grade=1, type_index=index["early"])
        late1 = self._mean_gain(grade=1, type_index=index["late"])
        early3 = self._mean_gain(grade=3, type_index=index["early"])
        late3 = self._mean_gain(grade=3, type_index=index["late"])
        self.assertGreater(early1, late1 * 2)
        self.assertGreater(late3, early3 * 2)

    def test_practice_timing_varies_by_group_without_changing_total_share(self):
        normal = TYPES.index("normal")
        for group in self.growth.shares.values():
            self.assertAlmostEqual(1.0, sum(value for (index, _, _), value in group.items()
                                            if index == normal))
        physical = self.growth.shares["physical"]
        technical = self.growth.shares["technical"]
        self.assertEqual(physical[normal, 1, 4], physical[normal, 2, 4])
        self.assertLess(technical[normal, 1, 4], technical[normal, 2, 4])

    def test_potential_and_headroom(self):
        normal = self._mean_gain(grade=2)
        high = self._mean_gain(grade=2, potential=2 * POTENTIAL_SCALE)
        self.assertGreater(high, normal * 1.7)
        # 上限に近いほど伸びにくい
        self.assertLess(self._mean_gain(level=90, grade=2), normal * 0.4)
        self.assertGreater(self._mean_gain(level=30, grade=2), normal)

    def test_strong_fielder_can_reach_s_in_contact_and_power(self):
        values = _values(78)
        deferred = bytearray(len(SCALARS))
        power = SCALARS.index("power")
        deferred[CONTACT] = deferred[power] = 10
        rng = random.Random(1)
        for grade in (1, 2, 3):
            for month in MONTHS if grade < 3 else MONTHS[:3]:
                self.growth.grow(
                    values, position="SS", grade=grade, type_index=1,
                    potential=2 * POTENTIAL_SCALE, games=1, month=month,
                    rng=rng, deferred=deferred,
                )
            if grade == 1:
                self.assertLess(values[CONTACT], 90)
                self.assertLess(values[power], 90)
        self.assertGreaterEqual(values[CONTACT], 90)
        self.assertGreaterEqual(values[power], 90)

    def test_games_add_a_little(self):
        bench = self._mean_gain(grade=2)
        regular = self._mean_gain(grade=2, games=2)
        self.assertGreater(regular, bench + 1.5)

    def test_pitchers_grow_velocity_and_pitches_within_limits(self):
        values = _values(60, pitcher=True)
        for grade in (1, 2, 3):
            self._year(values, grade=grade, position="P", potential=2 * POTENTIAL_SCALE, games=5)
        self.assertGreater(values[VELOCITY], 140)
        self.assertLessEqual(values[VELOCITY], 165)
        self.assertGreater(values[-3], 60)  # 変化球の質
        self.assertEqual(100, values[-1])  # 投げる割合は変わらない
        self.assertTrue(all(v <= 165 for v in values))

    def test_draw_types_and_potential(self):
        rng = random.Random(3)
        draws = [self.growth.draw(rng, 0.0) for _ in range(4000)]
        types = Counter(t for t, _, _ in draws)
        self.assertTrue(800 < types[0] < 1200)
        self.assertTrue(1800 < types[1] < 2200)
        mean = sum(p for _, p, _ in draws) / len(draws) / POTENTIAL_SCALE
        self.assertTrue(0.88 < mean < 1.02, mean)
        # まれに大化け（潜在能力が大きい）
        self.assertTrue(any(p > 1.7 * POTENTIAL_SCALE for _, p, _ in draws))
        strong = [self.growth.draw(rng, 2.5)[1] for _ in range(4000)]
        gap = (sum(strong) / len(strong) - sum(p for _, p, _ in draws) / len(draws)) / POTENTIAL_SCALE
        # 評判の高い学校でも潜在能力はほとんど変わらない
        self.assertTrue(-0.03 < gap < 0.1, gap)

    def test_stagnation_appears_regardless_of_school(self):
        """伸び悩み：評判の高い学校にも、潜在能力と球速の伸びしろが小さい選手が一定の割合でいる。"""
        stagnation = self.growth.config["stagnation"]
        limit = 0.6 * POTENTIAL_SCALE
        for program_z in (-2.0, 2.5):
            rng = random.Random(5)
            draws = [self.growth.draw(rng, program_z) for _ in range(4000)]
            both_low = sum(p < limit and v < limit for _, p, v in draws) / len(draws)
            self.assertGreater(both_low, 0.6 * float(stagnation["chance"]), program_z)

    def test_velocity_potential_spreads_widely(self):
        rng = random.Random(7)
        velocity = sorted(v for _, _, v in (self.growth.draw(rng, 0.0) for _ in range(4000)))
        self.assertLess(velocity[len(velocity) // 10], 0.5 * POTENTIAL_SCALE)
        self.assertGreater(velocity[len(velocity) * 9 // 10], 1.5 * POTENTIAL_SCALE)

    def test_velocity_gain_depends_on_velocity_potential(self):
        """球速の伸びの分かれ目：伸びしろの大きい投手は1年の125km/hから3年の夏に140km/h台に届き、
        小さい投手はほとんど伸びない。"""
        def summer_of_third_year(velocity_potential):
            values = _values(50, pitcher=True)
            values[VELOCITY] = 125
            rng = random.Random(11)
            for grade, months in ((1, MONTHS), (2, MONTHS), (3, (4, 5, 6))):
                for month in months:
                    self.growth.grow(
                        values, position="P", grade=grade, type_index=1,
                        potential=POTENTIAL_SCALE, velocity_potential=velocity_potential,
                        games=1, month=month, rng=rng,
                    )
            return values[VELOCITY]

        self.assertGreaterEqual(summer_of_third_year(round(2.4 * POTENTIAL_SCALE)), 142)
        self.assertLessEqual(summer_of_third_year(round(0.2 * POTENTIAL_SCALE)), 129)

    def test_held_back_points_return_evenly_only_in_the_group_window(self):
        start, end = self.growth.deferral_windows[CONTACT]
        self.assertGreaterEqual(start, 12)
        self.assertEqual(start, self.growth.deferral_windows[SCALARS.index("speed")][0])
        values, held = _values(60), bytearray([0] * len(SCALARS))
        held[CONTACT] = 7
        rng = random.Random(1)
        for grade in (1, 2, 3):
            for i, month in enumerate(MONTHS):
                self.growth.grow(values, position="SS", grade=grade, type_index=1, potential=0,
                                 games=0, month=month, rng=rng, deferred=held)
                completed = max(0, min(end - start, (grade - 1) * 12 + i + 1 - start))
                self.assertEqual(60 + 7 * completed // (end - start), values[CONTACT])
        self.assertEqual(0, held[CONTACT])

        # 抑えた点のある選手は、同じ合計の値の選手と同じ速さで伸びる。
        def gain(level, back):
            total = 0
            for seed in range(200):
                values, held = _values(level), bytearray([0] * len(SCALARS))
                held[CONTACT] = back
                self.growth.grow(values, position="SS", grade=1, type_index=1,
                                 potential=POTENTIAL_SCALE, games=0, month=8,
                                 rng=random.Random(seed), deferred=held)
                total += values[CONTACT] - level
            return total / 200
        self.assertAlmostEqual(gain(85, 0), gain(70, 15), delta=0.15)

    def test_bootstrap_matches_monthly_growth(self):
        """新規開始時の3年生は、1年の4月から2年間の成長を進めたものと同じ。"""
        start = _values(50, pitcher=True)
        start[VELOCITY] = 120
        grown, expected = bytearray(start), bytearray(start)
        self.growth.bootstrap(
            grown, position="P", entry_year=2024, first_year=2026, type_index=1,
            potential=POTENTIAL_SCALE, velocity_potential=POTENTIAL_SCALE, rng=random.Random(1),
            pitch_mix=PITCH_MIX,
        )
        rng = random.Random(1)
        games = self.growth.config["bootstrap"]["games_per_month"]
        for grade in (1, 2):
            for month in MONTHS:
                self.growth.grow(
                    expected, position="P", grade=grade, type_index=1,
                    potential=POTENTIAL_SCALE, velocity_potential=POTENTIAL_SCALE,
                    games=int(games[str(month)]), month=month, rng=rng,
                )
                self.growth.learn_pitch(expected, pitch_mix=PITCH_MIX, throws="R", month=month, rng=rng)
        self.assertEqual(expected, grown)
        self.assertGreater(grown[VELOCITY], 125)

    def _pitches(self, values):
        types = PITCH_MIX.types
        return [(types[values[i]], values[i + 1], values[i + 2], values[i + 3])
                for i in range(PITCH_OFFSET, len(values), 4)]

    def test_learning_adds_a_weaker_pitch_and_lowers_the_fastball_share_a_little(self):
        types = PITCH_MIX.types
        learned = 0
        for seed in range(400):
            values = _values(50, pitcher=True)[:PITCH_OFFSET]
            values += bytes((types.index("four_seam"), 50, 50, 60, types.index("slider"), 60, 50, 40))
            rng = random.Random(seed)
            for month in MONTHS:
                if self.growth.learn_pitch(values, pitch_mix=PITCH_MIX, throws="L", month=month, rng=rng):
                    break
            else:
                continue
            learned += 1
            pitches = self._pitches(values)
            self.assertEqual(3, len(pitches))
            new = pitches[-1]
            self.assertNotIn(new[0], ("four_seam", "slider"))
            self.assertLess(new[1], 60)
            self.assertLessEqual(new[2], 50)
            self.assertEqual(100, sum(p[3] for p in pitches))
            # ストレートは少しだけ下がり、一番使う変化球は質の高いスライダーのまま
            self.assertEqual(round(60 - PITCH_MIX.fastball_rule["per_extra_breaking"]), pitches[0][3])
            self.assertGreater(pitches[1][3], new[3])
        self.assertGreater(learned, 20)
        self.assertLess(learned, 200)

    def test_learning_never_raises_the_fastball_share_of_edited_pitchers(self):
        """編集でストレートを入学時の範囲（32〜88%）の外にした投手も、覚えたあとは今の割合から少し下げる。"""
        model = PITCH_MIX
        chance = self.growth.learning_chance, self.growth.learning_max_chance
        self.growth.learning_chance, self.growth.learning_max_chance = dict.fromkeys(range(1, 6), 1.0), 1.0
        try:
            for fastball, expected in ((10, 8), (2, 1), (95, 92)):
                values = _values(50, pitcher=True)[:PITCH_OFFSET]
                values += bytes((model.types.index("four_seam"), 50, 50, fastball,
                                 model.types.index("slider"), 60, 50, 100 - fastball))
                self.assertIsNotNone(self.growth.learn_pitch(values, pitch_mix=PITCH_MIX, throws="R", month=12, rng=random.Random(1)))
                pitches = self._pitches(values)
                self.assertEqual(expected, pitches[0][3])
                self.assertEqual(100, sum(p[3] for p in pitches))
                self.assertTrue(all(p[3] >= 1 for p in pitches))
        finally:
            self.growth.learning_chance, self.growth.learning_max_chance = chance
        # 変化球にそれぞれ1%を残せないときだけ、それより下げる
        self.assertEqual(95, model.after_learning(99, breaking=5))
        self.assertEqual(1, model.after_learning(1, breaking=5))

    def test_learning_chance_follows_the_healthy_days(self):
        """怪我で休まなかった日の割合を覚える確率に掛ける（丸1か月休んだら覚えない）。"""
        model = PITCH_MIX

        def learned(share):
            count = 0
            for seed in range(2000):
                values = _values(50, pitcher=True)[:PITCH_OFFSET]
                values += bytes((model.types.index("four_seam"), 50, 50, 60, model.types.index("slider"), 60, 50, 40))
                count += self.growth.learn_pitch(values, pitch_mix=PITCH_MIX, throws="R", month=12, rng=random.Random(seed),
                                                 healthy_share=share) is not None
            return count

        full, half = learned(1.0), learned(0.5)
        self.assertEqual(0, learned(0.0))
        self.assertGreater(full, 30)
        self.assertAlmostEqual(0.5, half / full, delta=0.15)

    def test_learning_stops_at_the_most_breaking_pitches_and_follows_the_hand(self):
        model = PITCH_MIX
        values = _values(50, pitcher=True)[:PITCH_OFFSET]
        values += bytes((model.types.index("four_seam"), 50, 50, 50))
        for pitch_type in model.breaking[:model.max_breaking]:
            values += bytes((model.types.index(pitch_type), 90, 90, 10))
        values[PITCH_OFFSET + 3] = 100 - 10 * model.max_breaking
        before = bytes(values)
        rng = random.Random(3)
        for _ in range(50):
            self.assertIsNone(self.growth.learn_pitch(values, pitch_mix=PITCH_MIX, throws="R", month=12, rng=rng))
        self.assertEqual(before, bytes(values))
        # 左投げはツーシームをほとんど選ばない（右投げより重みが小さい）
        held = {"slider"}
        picks = {hand: sum(model.pick(hand, held, random.Random(i).random()) == "two_seam" for i in range(2000))
                 for hand in ("R", "L")}
        self.assertGreater(picks["R"], 5 * max(1, picks["L"]))

if __name__ == "__main__":
    unittest.main()
