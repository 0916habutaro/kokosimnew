from __future__ import annotations

import copy
import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from game_core.abilities import (
    BATTER_ABILITIES,
    FIELD_POSITIONS,
    PlayerAbilityGenerator,
    PlayerAbilitySnapshot,
    validate_ability_snapshot,
    write_ability_snapshots_csv,
)
from game_core.ability_audit import audit_ability_snapshots
from game_core.players import Player

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config" / "abilities"


def make_player(
    player_id: str,
    *,
    grade: int,
    position: str,
    roster_no: int = 1,
    throws: str = "R",
) -> Player:
    return Player(
        player_id=player_id,
        school_id="SCH_GOLDEN",
        program_id="PRG_GOLDEN",
        display_name=player_id,
        name_source="test",
        hometown_prefecture_code="13",
        academic_year=grade,
        entry_year=2026 - grade + 1,
        roster_no=roster_no,
        primary_position=position,
        position_group=(
            "pitcher"
            if position == "P"
            else "catcher"
            if position == "C"
            else "infielder"
            if position in {"1B", "2B", "3B", "SS"}
            else "outfielder"
        ),
        bats="R",
        throws=throws,
        roster_status="active_core",
        generation_seed=2026100701,
    )


class Stage13B2PlayerAbilityGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = PlayerAbilityGenerator(CONFIG_DIR)
        cls.seed = 2026100701
        cls.year = 2026

    def test_regular_player_has_all_batter_abilities(self):
        player = make_player("PLYTESTSS000000000001", grade=2, position="SS")
        snapshot = self.generator.generate(player, self.year, self.seed)
        for ability_id in BATTER_ABILITIES:
            value = snapshot.ability(ability_id)
            self.assertIsNotNone(value)
            self.assertGreaterEqual(value, 1)
            self.assertLessEqual(value, 100)

    def test_aptitude_transfers_between_related_positions(self):
        class CenteredDraw:
            def gauss(self, mean, stddev):
                return mean

        rule = self.generator.params["position_aptitude"]
        for primary, rates in rule["transfer"].items():
            player = make_player(f"FAKE-{primary}", grade=2, position=primary)
            values = dict(self.generator._position_aptitudes(player, CenteredDraw()))
            self.assertEqual(88, values[primary])
            for position in set(FIELD_POSITIONS) - {primary}:
                expected = min(83, round(88 * rates[position])) if position in rates else 20
                self.assertEqual(expected, values[position], (primary, position))

    def test_pitcher_has_pitcher_abilities_and_repertoire(self):
        player = make_player("PLYTESTP0000000000001", grade=2, position="P")
        snapshot = self.generator.generate(player, self.year, self.seed)
        self.assertIsNotNone(snapshot.velocity_kmh)
        self.assertGreaterEqual(snapshot.velocity_kmh, 100)
        self.assertLessEqual(snapshot.velocity_kmh, 165)
        self.assertGreaterEqual(len(snapshot.pitch_repertoire), 2)
        self.assertLessEqual(len(snapshot.pitch_repertoire), 6)
        self.assertIn(
            "four_seam",
            {pitch.pitch_type for pitch in snapshot.pitch_repertoire},
        )
        self.assertEqual(
            100,
            sum(pitch.usage for pitch in snapshot.pitch_repertoire),
        )

    def test_entry_repertoire_follows_hand_and_fastball_targets(self):
        """入学時：ストレートが中心で、変化球は質の高い球種を一番使う。左投げはフォーク・ツーシームが少なく
        チェンジアップが多い（3年の夏の目安に向かって在学中に増える）。"""
        holding = {"R": {}, "L": {}}
        fastball = []
        pitchers = {"R": 0, "L": 0}
        for hand in ("R", "L"):
            for index in range(1500):
                player = make_player(f"PLYTESTP{hand}{index:012d}", grade=1, position="P", throws=hand)
                pitches = self.generator.generate(player, self.year, self.seed).pitch_repertoire
                self.assertEqual("four_seam", pitches[0].pitch_type)
                breaking = pitches[1:]
                self.assertTrue(1 <= len(breaking) <= 5)
                main = max(breaking, key=lambda p: p.usage)
                self.assertEqual(max(p.quality for p in breaking), main.quality)
                fastball.append(pitches[0].usage)
                pitchers[hand] += 1
                for pitch in breaking:
                    holding[hand][pitch.pitch_type] = holding[hand].get(pitch.pitch_type, 0) + 1
        share = {hand: {t: n / pitchers[hand] for t, n in counts.items()} for hand, counts in holding.items()}
        self.assertGreater(share["R"]["fork"], share["L"]["fork"] + 0.1)
        self.assertGreater(share["L"]["changeup"], share["R"]["changeup"] + 0.1)
        self.assertLess(share["L"].get("two_seam", 0), 0.03)
        self.assertGreater(share["R"]["slider"], 0.7)
        mean = sum(fastball) / len(fastball)
        self.assertTrue(54 <= mean <= 64, mean)
        self.assertLess(sum(f < 40 for f in fastball) / len(fastball), 0.05)

    def test_selection_weights_reproduce_the_holding_targets(self):
        from game_core.abilities import _subset_inclusion, pitch_mix_model

        settings = self.generator.params["pitch_repertoire"]
        model = pitch_mix_model(settings)
        for hand in ("R", "L"):
            targets = settings["type_targets"]
            shares = {int(k): v for k, v in targets["third_summer_count_shares"][hand].items()}
            inclusion = _subset_inclusion([model.weights[hand][t] for t in model.breaking], shares)
            for pitch_type, value in zip(model.breaking, inclusion):
                self.assertAlmostEqual(targets["holding"][hand][pitch_type], value, delta=0.05)

    def test_a_zero_holding_target_is_never_chosen(self):
        """保有率の目安が0%の球種は、重みの当てはめにも抽選にも入れない（左投げのツーシームの目安は0〜2%）。"""
        import random

        from game_core.abilities import PitchMixModel

        settings = copy.deepcopy(self.generator.params["pitch_repertoire"])
        settings["type_targets"]["holding"]["L"]["two_seam"] = 0
        model = PitchMixModel(settings)
        self.assertEqual(0, model.weights["L"]["two_seam"])
        self.assertGreater(model.weights["R"]["two_seam"], 0)
        rng = random.Random(5)
        for _ in range(300):
            rolls = {t: rng.random() for t in model.breaking}
            self.assertNotIn("two_seam", model.order("L", rolls))
            self.assertNotEqual("two_seam", model.pick("L", {"slider"}, rng.random()))
        held = set(model.breaking) - {"two_seam"}
        self.assertIsNone(model.pick("L", held, 0.5))

    def test_any_single_zero_holding_target_keeps_the_model_working(self):
        """どの球種の目安を0%にしても、重みの当てはめが止まらない（残りの重みは選んでいないものを直接足す）。"""
        from game_core.abilities import PitchMixModel

        base = self.generator.params["pitch_repertoire"]
        for hand in ("R", "L"):
            for pitch_type in base["type_targets"]["holding"][hand]:
                with self.subTest(hand=hand, pitch_type=pitch_type):
                    settings = copy.deepcopy(base)
                    settings["type_targets"]["holding"][hand][pitch_type] = 0
                    model = PitchMixModel(settings)
                    self.assertEqual(0, model.weights[hand][pitch_type])

    def test_zero_holding_targets_that_cannot_meet_the_count_shares_still_fit(self):
        """0%を複数にして、目安と変化球の数の分布が両立しなくても、近い重みで打ち切る（0除算で止まらない）。"""
        from game_core.abilities import PitchMixModel

        base = self.generator.params["pitch_repertoire"]
        for zeros in (("curve", "fork", "changeup"), tuple(t for t in base["type_targets"]["holding"]["L"]
                                                              if t != "slider")):
            with self.subTest(zeros=zeros):
                settings = copy.deepcopy(base)
                for pitch_type in zeros:
                    settings["type_targets"]["holding"]["L"][pitch_type] = 0
                weights = PitchMixModel(settings).weights["L"]
                for pitch_type, weight in weights.items():
                    if pitch_type in zeros:
                        self.assertEqual(0, weight)
                    else:
                        self.assertGreater(weight, 0)

    def test_non_pitcher_has_no_pitcher_only_values(self):
        player = make_player("PLYTESTCF000000000001", grade=2, position="CF")
        snapshot = self.generator.generate(player, self.year, self.seed)
        self.assertIsNone(snapshot.velocity_kmh)
        self.assertIsNone(snapshot.control)
        self.assertEqual((), snapshot.pitch_repertoire)

    def test_catcher_has_catcher_only_values(self):
        catcher = self.generator.generate(
            make_player("PLYTESTC0000000000001", grade=2, position="C"),
            self.year,
            self.seed,
        )
        shortstop = self.generator.generate(
            make_player("PLYTESTSS00000000002", grade=2, position="SS"),
            self.year,
            self.seed,
        )
        self.assertIsNotNone(catcher.catching)
        self.assertIsNotNone(catcher.game_calling)
        self.assertIsNone(shortstop.catching)
        self.assertIsNone(shortstop.game_calling)

    def test_position_aptitude_has_all_positions(self):
        player = make_player("PLYTEST2B000000000001", grade=1, position="2B")
        snapshot = self.generator.generate(player, self.year, self.seed)
        self.assertEqual(
            set(FIELD_POSITIONS),
            set(dict(snapshot.position_aptitude)),
        )
        self.assertGreaterEqual(snapshot.aptitude("2B"), 60)

    def test_generation_is_deterministic(self):
        player = make_player("PLYDETERMINISTIC000001", grade=3, position="3B")
        first = self.generator.generate(player, self.year, self.seed)
        second = self.generator.generate(player, self.year, self.seed)
        self.assertEqual(first, second)

    def test_different_seed_changes_abilities(self):
        player = make_player("PLYSEEDCHANGE00000001", grade=2, position="LF")
        first = self.generator.generate(player, self.year, self.seed)
        second = self.generator.generate(player, self.year, self.seed + 1)
        self.assertNotEqual(first.contact, second.contact)
        self.assertNotEqual(first.position_aptitude, second.position_aptitude)

    def test_config_identity_is_embedded(self):
        player = make_player("PLYCONFIG000000000001", grade=2, position="RF")
        snapshot = self.generator.generate(player, self.year, self.seed)
        self.assertEqual("ability_catalog_v1", snapshot.catalog_config_id)
        self.assertEqual("ability_scale_v1", snapshot.scale_config_id)
        self.assertEqual(
            "player_generation_v1",
            snapshot.generation_config_id,
        )
        self.assertEqual(64, len(snapshot.catalog_sha256))
        self.assertEqual(64, len(snapshot.scale_sha256))
        self.assertEqual(64, len(snapshot.generation_sha256))

    def test_snapshot_validator_accepts_generated_values(self):
        player = make_player("PLYVALID0000000000001", grade=1, position="P")
        snapshot = self.generator.generate(player, self.year, self.seed)
        validate_ability_snapshot(snapshot, max_pitches=self.generator.max_pitches)

    def test_snapshot_validator_rejects_more_pitches_than_the_limit(self):
        """共通の検証も、使っている設定の上限（ストレート＋変化球の上限。今は6種類）を超える球種を受け入れない。"""
        import dataclasses

        from game_core.abilities import PitchAbility

        limit = self.generator.max_pitches
        self.assertEqual(6, limit)
        player = make_player("PLYVALID0000000000002", grade=1, position="P")
        snapshot = self.generator.generate(player, self.year, self.seed)
        types = ["four_seam"] + [t for t in self.generator.params["pitch_repertoire"]["pitch_types"]
                                 if t != "four_seam"]

        def with_pitches(count):
            usages = [100 - (count - 1) * 5] + [5] * (count - 1)
            pitches = tuple(PitchAbility(t, 40, 40, u) for t, u in zip(types[:count], usages))
            return dataclasses.replace(snapshot, pitch_repertoire=pitches)

        validate_ability_snapshot(with_pitches(6), max_pitches=limit)
        with self.assertRaisesRegex(ValueError, "invalid pitch count 7"):
            validate_ability_snapshot(with_pitches(7), max_pitches=limit)

    def test_a_larger_breaking_limit_in_another_config_dir_is_used_for_validation_and_export(self):
        """別の設定で変化球の上限を6にすると、生成・検証・CSV・監査がどれもその上限（7種類）を使う。"""
        with tempfile.TemporaryDirectory() as td:
            temp_config = Path(td) / "abilities"
            shutil.copytree(CONFIG_DIR, temp_config)
            path = temp_config / "player_generation_v1.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            counts = payload["pitch_repertoire"]["breaking_count"]
            counts["max"] = 6
            counts["entry_shares"] = {"R": {"6": 1.0}, "L": {"6": 1.0}}
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            generator = PlayerAbilityGenerator(temp_config)
            self.assertEqual(7, generator.max_pitches)
            snapshots = [generator.generate(make_player(f"PLYWIDE00000000000{i:03d}", grade=1, position="P"),
                                            self.year, self.seed) for i in range(3)]
            self.assertTrue(all(len(s.pitch_repertoire) == 7 for s in snapshots))
            summary = write_ability_snapshots_csv(snapshots, Path(td) / "abilities.csv",
                                                  max_pitches=generator.max_pitches)
            self.assertEqual(3, summary["snapshot_count"])
            rows = audit_ability_snapshots(snapshots, seed=self.seed, max_pitches=generator.max_pitches)
            count = next(r for r in rows if r.dimension == "overall" and r.metric == "pitch_count")
            self.assertEqual((7, 7), (count.maximum, count.upper_bound))

    def test_structured_abilities_are_not_scalar_lookup(self):
        player = make_player("PLYSTRUCT000000000001", grade=2, position="P")
        snapshot = self.generator.generate(player, self.year, self.seed)
        with self.assertRaises(ValueError):
            snapshot.ability("position_aptitude")
        with self.assertRaises(ValueError):
            snapshot.ability("pitch_repertoire")

    def test_csv_export(self):
        players = [
            make_player("PLYCSV000000000000001", grade=1, position="P"),
            make_player("PLYCSV000000000000002", grade=2, position="C"),
            make_player("PLYCSV000000000000003", grade=3, position="SS"),
        ]
        snapshots = [
            self.generator.generate(player, self.year, self.seed)
            for player in players
        ]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "abilities.csv"
            summary = write_ability_snapshots_csv(snapshots, path, max_pitches=self.generator.max_pitches)
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(3, summary["snapshot_count"])
        self.assertEqual(3, len(rows))
        self.assertIn("position_aptitude_json", rows[0])
        self.assertIn("pitch_repertoire_json", rows[0])

    def test_namespace_isolation_when_contact_mean_changes(self):
        player = make_player("PLYISOLATION000000001", grade=2, position="SS")
        original = self.generator.generate(player, self.year, self.seed)

        with tempfile.TemporaryDirectory() as td:
            temp_config = Path(td) / "abilities"
            shutil.copytree(CONFIG_DIR, temp_config)
            generation_path = temp_config / "player_generation_v1.json"
            payload = json.loads(generation_path.read_text(encoding="utf-8"))
            payload["revision"] += 1
            payload["batter_abilities"]["contact"]["mean"] += 10
            generation_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            changed = PlayerAbilityGenerator(temp_config).generate(
                player,
                self.year,
                self.seed,
            )

        self.assertNotEqual(original.contact, changed.contact)
        for ability_id in BATTER_ABILITIES:
            if ability_id == "contact":
                continue
            self.assertEqual(
                original.ability(ability_id),
                changed.ability(ability_id),
                ability_id,
            )
        self.assertEqual(
            original.position_aptitude,
            changed.position_aptitude,
        )

    def test_audit_produces_percentile_rows(self):
        snapshots = [
            self.generator.generate(
                make_player(
                    f"PLYAUDIT{index:014d}",
                    grade=(index % 3) + 1,
                    position=("P", "C", "SS")[index % 3],
                    roster_no=index + 1,
                ),
                self.year,
                self.seed,
            )
            for index in range(30)
        ]
        rows = audit_ability_snapshots(snapshots, seed=self.seed, max_pitches=self.generator.max_pitches)
        contact = next(
            row
            for row in rows
            if row.dimension == "overall"
            and row.metric == "contact"
        )
        self.assertEqual(30, contact.n)
        self.assertLessEqual(contact.p01, contact.p50)
        self.assertLessEqual(contact.p50, contact.p99)


if __name__ == "__main__":
    unittest.main()
