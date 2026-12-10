"""選手ごとの素質・有望な新入生・型（school_intake_v1 の talent_model・player_types）。"""
from __future__ import annotations

import statistics
import unittest
from pathlib import Path
from unittest.mock import patch

from game_core.players import Player
from game_core.school_intake import SchoolAwarePlayerAbilityGenerator, SchoolIntakeProfile, uniform_for


ROOT = Path(__file__).resolve().parents[1]
SEED = 20261031


def _player(school_id: str, roster_no: int, position: str = "SS", entry_year: int = 2027) -> Player:
    return Player(
        player_id=f"{school_id}:{entry_year}:{roster_no}", school_id=school_id,
        program_id=f"{school_id}:PRG", display_name=f"選手{roster_no}", name_source="test",
        hometown_prefecture_code="13", academic_year=1, entry_year=entry_year,
        roster_no=roster_no, primary_position=position,
        position_group="pitcher" if position == "P" else "infielder",
        bats="R", throws="R", roster_status="active_core", generation_seed=SEED,
    )


class PlayerTalentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = SchoolAwarePlayerAbilityGenerator(ROOT / "config" / "abilities")
        config = cls.generator.intake_model.config
        cls.common = dict(
            generation_seed=SEED, intake_config_id=config.config_id,
            intake_config_revision=config.revision, intake_config_sha256=config.canonical_sha256,
            program_quality_z=0.0, cohort_quality_z=0.0,
        )

    def _profile(self, school_id: str, z: float, entry_year: int = 2027) -> SchoolIntakeProfile:
        return SchoolIntakeProfile(
            school_id=school_id, entry_year=entry_year, intake_quality_z=z, **self.common,
        )

    def _snapshot(self, school_id, roster_no, z, *, position="SS", cohort=(1, 2, 3, 4, 5, 6, 7)):
        player = _player(school_id, roster_no, position)
        return self.generator._adjust_snapshot(
            base=self.generator.base_generator.generate(player, 2027, SEED),
            player=player, profile=self._profile(school_id, z), cohort=cohort,
        )

    def test_prospect_count_depends_on_school_not_on_cohort_size(self):
        def mean_count(z):
            return statistics.mean(
                self.generator.prospect_count(self._profile(f"FAKE-P{i}", z), SEED)
                for i in range(600)
            )
        strong, middle, weak = mean_count(2.5), mean_count(0.0), mean_count(-1.5)
        # 強豪校は学年に数人、中位校は数年に1人、弱小校はまれ
        self.assertGreater(strong, 2.0)
        self.assertTrue(0.15 < middle < 0.6, middle)
        self.assertLess(weak, 0.1)
        # 人数は学校・年度で決まる（新入生が多くても有望な新入生は増えない）
        for i in range(50):
            profile = self._profile(f"FAKE-C{i}", 1.5)
            small = self.generator.prospects(profile, range(1, 6), SEED)
            large = self.generator.prospects(profile, range(1, 21), SEED)
            self.assertEqual(min(5, len(large)), len(small))

    def test_existing_player_does_not_change_when_cohort_grows(self):
        """選手ごとの乱数は入学年度・学校・部員番号で決まる（部員が増えても変わらない）。"""
        school = "FAKE-STABLE"
        profile = self._profile(school, 0.0)
        small, large = (1, 2, 3, 4, 5), (1, 2, 3, 4, 5, 6, 7, 8, 9)
        for roster_no in small:
            chosen_small = roster_no in self.generator.prospects(profile, small, SEED)
            chosen_large = roster_no in self.generator.prospects(profile, large, SEED)
            if chosen_small != chosen_large:
                continue
            self.assertEqual(
                self._snapshot(school, roster_no, 0.0, cohort=small),
                self._snapshot(school, roster_no, 0.0, cohort=large),
            )

    def test_pool_respects_supply_capacity_and_school_priority(self):
        small, large, empty = (self._profile(name, 1.5) for name in ("A", "B", "C"))
        slots = (9, 8, 7, 6, 5, 4, 3)
        cohorts = {"C": (empty, ()), "B": (large, slots), "A": (small, (2,))}
        allocate = self.generator.allocate_prospect_pool
        self.assertEqual({}, allocate(2027, {}, SEED))
        with patch.object(self.generator, "prospect_count", return_value=0):
            self.assertEqual({}, allocate(2027, cohorts, SEED))
        with patch.object(self.generator, "prospect_count", return_value=9):
            self.assertEqual({}, allocate(2027, {"C": cohorts["C"]}, SEED))
            self.assertEqual(set(range(7)), set(allocate(2027, {"B": cohorts["B"]}, SEED)["B"].values()))
        def first_open(seed, namespace):
            return 0.0 if ":pool:" in namespace else uniform_for(seed, namespace)

        with (
            patch.object(self.generator, "prospect_count", side_effect=lambda profile, _: 0 if profile == small else 9),
            patch("game_core.school_intake.uniform_for", side_effect=first_open),
        ):
            expected = {
                "A": {2: 0},
                "B": dict(zip(self.generator.prospect_slots(large, slots, SEED, 6), range(1, 7))),
            }
            self.assertEqual(expected, allocate(2027, cohorts, SEED))
            self.assertEqual(expected, allocate(2027, dict(reversed(cohorts.items())), SEED))

    def test_explicit_pool_flags_preserve_the_existing_ability_formula(self):
        profile = self._profile("FAKE-POOL", 1.5)
        cohort = tuple(range(1, 12))
        assigned = self.generator.prospects(profile, cohort, SEED)
        self.assertTrue(assigned)
        self.assertLess(len(assigned), len(cohort))
        for roster_no in cohort:
            player = _player(profile.school_id, roster_no)
            expected = self.generator.generate(player, 2027, SEED, cohort=cohort, profile=profile)
            with patch.object(self.generator, "prospects", side_effect=AssertionError("local draw")):
                actual = self.generator.generate(
                    player, 2027, SEED, profile=profile, is_prospect=roster_no in assigned,
                )
            self.assertEqual(expected, actual)

    def test_strong_school_has_weak_and_one_sided_players(self):
        """強豪校でも素質に選手ごとの差があり、型で長所と短所が出る。"""
        snapshots = [
            self._snapshot(f"FAKE-S{i}", roster_no, 2.0)
            for i in range(40) for roster_no in range(1, 8)
        ]
        contact = [s.contact for s in snapshots]
        self.assertTrue(any(value < 45 for value in contact))
        self.assertLess(sum(value >= 80 for value in contact) / len(contact), 0.35)
        by_type = {}
        for snapshot in snapshots:
            by_type.setdefault(snapshot.batter_type, []).append(snapshot)
        speed = by_type["speed"]
        sluggers = by_type["slugger"]
        # 非力な俊足型・守備はうまいが打撃は弱い選手がいる
        self.assertGreater(
            statistics.mean(s.speed - s.power for s in speed),
            statistics.mean(s.speed - s.power for s in sluggers) + 15,
        )
        self.assertTrue(any(s.fielding - s.contact >= 15 for s in by_type["defense"]))
        # 弱い学校より平均は高い
        weak = [self._snapshot(f"FAKE-W{i}", roster_no, -1.5) for i in range(40) for roster_no in range(1, 8)]
        self.assertGreater(statistics.mean(contact), statistics.mean(s.contact for s in weak) + 5)

    def test_school_quality_above_the_knee_goes_to_prospects(self):
        """強豪校の入部品質は有望な新入生の打撃に全部効き、それ以外の野手の打撃には knee_z を超えた分が
        weight 倍だけ効く。打撃以外の能力と、素質そのもの（talent）は変わらない。"""
        upper = self.generator.params["talent_model"]["non_prospect_upper"]
        knee, weight = float(upper["knee_z"]), float(upper["weight"])
        capped = set(upper["abilities"])
        part = self.generator.school_part
        strong = knee + 1.5
        self.assertAlmostEqual(strong, part(strong, prospect=True, pitcher=False))
        self.assertAlmostEqual(knee + weight * 1.5, part(strong, prospect=False, pitcher=False))
        if upper.get("fielders_only"):
            self.assertAlmostEqual(strong, part(strong, prospect=False, pitcher=True))
        # knee_z 以下の学校は変わらない
        for z in (knee - 1.5, knee):
            self.assertAlmostEqual(z, part(z, prospect=False, pitcher=False))

        def talents(z, prospect):
            return [self.generator.talent(_player(f"FAKE-K{i}", 1), self._profile(f"FAKE-K{i}", z), SEED,
                                          prospect=prospect) for i in range(300)]
        strong_talents, knee_talents = talents(strong, False), talents(knee, False)
        gap = statistics.mean(t.capped for t in strong_talents) - statistics.mean(t.capped for t in knee_talents)
        self.assertAlmostEqual(weight * 1.5, gap, delta=0.1)
        self.assertAlmostEqual(1.5, statistics.mean(t.talent for t in strong_talents)
                               - statistics.mean(t.talent for t in knee_talents), delta=0.1)
        bonus = float(upper.get("prospect_batting_bonus", 0.0))
        clip = float(self.generator.params["talent_model"]["clip"]["max"])
        self.assertTrue(all(abs(t.capped - min(clip, t.talent + bonus)) < 1e-5 for t in talents(strong, True)))
        # 能力：強豪校の有望でない野手は、打撃だけが knee_z の学校に近い
        def mean_ability(z, ability):
            values = []
            for i in range(200):
                player = _player(f"FAKE-AB{i}", 1)
                values.append(getattr(self.generator._adjust_snapshot(
                    base=self.generator.base_generator.generate(player, 2027, SEED), player=player,
                    profile=self._profile(player.school_id, z), is_prospect=False), ability))
            return statistics.mean(values)
        batting = next(iter(sorted(capped)))
        self.assertLess(mean_ability(strong, batting) - mean_ability(knee, batting), 3)
        self.assertGreater(mean_ability(strong, "fielding") - mean_ability(knee, "fielding"), 6)

    def test_pitcher_types_split_velocity_and_control(self):
        pitchers = [
            self._snapshot(f"FAKE-PT{i}", roster_no, 0.5, position="P")
            for i in range(80) for roster_no in range(1, 8)
        ]
        by_type = {}
        for snapshot in pitchers:
            by_type.setdefault(snapshot.pitcher_type, []).append(snapshot)
        power, control = by_type["power"], by_type["control"]
        # 速球はあるが制球が悪い投手と、制球のよい投手
        self.assertGreater(
            statistics.mean(s.velocity_kmh for s in power),
            statistics.mean(s.velocity_kmh for s in control) + 4,
        )
        self.assertGreater(
            statistics.mean(s.control for s in control),
            statistics.mean(s.control for s in power) + 12,
        )
        # 入学時（1年の4月）の球速は 120km/h 前後で、145km/h 以上はほとんどいない
        velocity = [s.velocity_kmh for s in pitchers]
        self.assertTrue(112 < statistics.mean(velocity) < 125)
        self.assertLess(sum(v >= 145 for v in velocity), 2)

    def test_pitcher_stamina_noise_leaves_other_abilities_and_draw_order_intact(self):
        generator = self.generator
        profile = self._profile("FAKE-NOISE", 0.5)
        players = (_player(profile.school_id, n, "P") for n in range(1, 30))
        player = next(
            player for player in players
            if generator.generate(player, 2027, SEED, profile=profile,
                                  is_prospect=False).pitcher_type == "control"
        )
        rule = generator.params["player_types"]["pitcher"]["control"]
        with patch.dict(rule, {"noise_scale": {"stamina": 0}}):
            flat = generator.generate(player, 2027, SEED, profile=profile, is_prospect=False)
        with patch.dict(rule, {"noise_scale": {"stamina": 4}}):
            wide = generator.generate(player, 2027, SEED, profile=profile, is_prospect=False)
        self.assertNotEqual(flat.stamina, wide.stamina)
        self.assertEqual((flat.control, flat.stuff, flat.strikeout, flat.platoon_trait),
                         (wide.control, wide.stuff, wide.strikeout, wide.platoon_trait))

    def test_lower_compression_raises_only_the_low_stamina_draws(self):
        generator = self.generator
        profile = self._profile("FAKE-LOW-STAMINA", 0.0)
        rule = generator.params["player_types"]["pitcher"]["control"]
        players = [_player(profile.school_id, n, "P") for n in range(1, 70)]

        def generate(player):
            return generator.generate(player, 2027, SEED, profile=profile, is_prospect=False)

        with patch.dict(rule, {"lower_soft_cap": {}}):
            control = [(player, snapshot) for player in players
                       if (snapshot := generate(player)).pitcher_type == "control"]
        self.assertTrue(any(snapshot.stamina < 29 for _, snapshot in control))
        self.assertTrue(any(snapshot.stamina >= 42 for _, snapshot in control))
        with patch.dict(rule, {"lower_soft_cap": {"stamina": {"knee": 42, "floor": 29}}}):
            for player, before in control:
                after = generate(player)
                self.assertEqual(before.control, after.control)
                self.assertEqual(before.platoon_trait, after.platoon_trait)
                if before.stamina >= 42:
                    self.assertEqual(before.stamina, after.stamina)
                else:
                    self.assertGreaterEqual(after.stamina, max(29, before.stamina))

    def test_each_main_ability_has_its_own_specialist_type(self):
        """主な能力ごとに、それが最も高くなる型がある（Sが一部の能力に偏らない）。"""
        batters = [
            self._snapshot(f"FAKE-M{i}", roster_no, 1.5)
            for i in range(60) for roster_no in range(1, 8)
        ]
        pitchers = [
            self._snapshot(f"FAKE-MP{i}", roster_no, 1.5, position="P")
            for i in range(60) for roster_no in range(1, 8)
        ]
        expected = {
            "contact": ("batter_type", "contact"), "plate_discipline": ("batter_type", "contact"),
            "power": ("batter_type", "slugger"), "speed": ("batter_type", "speed"),
            "fielding": ("batter_type", "defense"), "arm_strength": ("batter_type", "defense"),
            "stuff": ("pitcher_type", "power"), "strikeout": ("pitcher_type", "power"),
            "control": ("pitcher_type", "control"), "stamina": ("pitcher_type", "standard"),
        }
        for ability, (field, best) in expected.items():
            pool = pitchers if field == "pitcher_type" else batters
            groups = {}
            for snapshot in pool:
                groups.setdefault(getattr(snapshot, field), []).append(getattr(snapshot, ability))
            means = {name: statistics.mean(values) for name, values in groups.items()}
            self.assertEqual(best, max(means, key=means.get), (ability, means))


if __name__ == "__main__":
    unittest.main()
