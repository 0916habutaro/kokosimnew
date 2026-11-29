from __future__ import annotations

import csv
from dataclasses import replace
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from game_core.abilities import PlayerAbilityGenerator
from game_core.players import Player
from game_core.team_strength import (
    STARTING_POSITIONS,
    TEAM_STRENGTH_METRICS,
    TeamStrengthGenerator,
    validate_team_strength_snapshot,
    write_team_strength_csv,
)
from game_core.team_strength_audit import audit_team_strength_snapshots

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config" / "abilities"

POSITIONS = (
    "P", "P", "P", "P", "P",
    "C", "C",
    "1B",
    "2B", "2B",
    "3B", "3B",
    "SS", "SS",
    "LF", "LF",
    "CF", "CF",
    "RF", "RF",
)


def _position_group(position: str) -> str:
    if position == "P":
        return "pitcher"
    if position == "C":
        return "catcher"
    if position in {"1B", "2B", "3B", "SS"}:
        return "infielder"
    return "outfielder"


def make_roster_abilities(
    *,
    school_id: str = "SCH_TEAM_TEST",
    year: int = 2026,
    seed: int = 2026100701,
):
    generator = PlayerAbilityGenerator(CONFIG_DIR)
    players = []
    grade_slots = [1] * 5 + [2] * 7 + [3] * 8
    for index, position in enumerate(POSITIONS, start=1):
        grade = grade_slots[index - 1]
        player = Player(
            player_id=f"PLYTEAM{index:014d}",
            school_id=school_id,
            program_id="PRG_TEAM_TEST",
            display_name=f"選手{index:02d}",
            name_source="test",
            hometown_prefecture_code="13",
            academic_year=grade,
            entry_year=year - grade + 1,
            roster_no=index,
            primary_position=position,
            position_group=_position_group(position),
            bats="R",
            throws="R",
            roster_status="active_core",
            generation_seed=seed,
        )
        players.append(generator.generate(player, year, seed))
    return players


class Stage13B3TeamStrengthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = TeamStrengthGenerator(CONFIG_DIR)
        cls.abilities = make_roster_abilities()
        cls.snapshot = cls.generator.generate(cls.abilities)

    def test_starting_lineup_has_nine_unique_positions(self):
        lineup = self.snapshot.starting_lineup
        self.assertEqual(9, len(lineup.entries))
        self.assertEqual(
            set(STARTING_POSITIONS),
            {entry.defensive_position for entry in lineup.entries},
        )
        self.assertEqual(
            list(range(1, 10)),
            sorted(entry.batting_order for entry in lineup.entries),
        )
        self.assertEqual(9, len(set(lineup.starter_ids)))

    def test_pitching_staff_contains_all_five_pitchers(self):
        staff = self.snapshot.pitching_staff
        self.assertEqual(5, len(staff.entries))
        self.assertEqual("ace", staff.entries[0].role)
        self.assertEqual(
            sorted(
                [entry.quality for entry in staff.entries],
                reverse=True,
            ),
            [entry.quality for entry in staff.entries],
        )

    def test_missing_position_prefers_aptitude_among_available_backups(self):
        players = [p for p in self.abilities if p.primary_position != "1B"]
        pool = [p for p in players if p.primary_position == "SS"]
        better, weaker = sorted(pool, key=lambda p: self.generator._selection_score(p, "SS"))

        def aptitude(player, score):
            return replace(player, position_aptitude=tuple(
                (position, score if position == "1B" else value)
                for position, value in player.position_aptitude
            ))

        players = [aptitude(p, 83 if p == better else 1) for p in players]
        lineup = self.generator.select_starting_lineup(players)
        self.assertEqual(weaker.player_id, lineup.player_for_position("SS"))
        self.assertEqual(better.player_id, lineup.player_for_position("1B"))

    def test_missing_position_can_move_a_starter_if_both_placements_improve(self):
        players = [p for p in self.abilities if p.primary_position != "1B"]
        starter_id = self.snapshot.starting_lineup.player_for_position("3B")
        reserve = next(p for p in players if p.primary_position == "3B" and p.player_id != starter_id)
        prepared = []
        for player in players:
            aptitudes = dict(player.position_aptitude)
            aptitudes["1B"] = 80 if player.player_id == starter_id else 20
            if player.player_id != starter_id:
                aptitudes["3B"] = 70 if player.player_id == reserve.player_id else 20
            prepared.append(replace(player, position_aptitude=tuple(aptitudes.items())))

        lineup = self.generator.select_starting_lineup(prepared)
        self.assertEqual(starter_id, lineup.player_for_position("1B"))
        self.assertEqual(reserve.player_id, lineup.player_for_position("3B"))

    def test_missing_position_keeps_starter_if_the_aptitude_sum_would_fall(self):
        original = self.snapshot.starting_lineup
        starter_id = original.player_for_position("3B")
        direct = next(p for p in self.abilities if p.primary_position == "SS" and p.player_id not in original.starter_ids)
        players = []
        for player in self.abilities:
            if player.primary_position == "1B" or (player.primary_position == "3B" and player.player_id != starter_id):
                continue
            aptitudes = dict(player.position_aptitude)
            aptitudes["1B"] = 70 if player.player_id == starter_id else 55 if player == direct else 20
            aptitudes["3B"] = 88 if player.player_id == starter_id else 56 if player == direct else 20
            players.append(replace(player, position_aptitude=tuple(aptitudes.items())))

        lineup = self.generator.select_starting_lineup(players)
        self.assertEqual(starter_id, lineup.player_for_position("3B"))
        self.assertEqual(direct.player_id, lineup.player_for_position("1B"))

    def test_missing_position_compares_selection_scores_after_the_aptitude_floor(self):
        starters = self.snapshot.starting_lineup.starter_ids
        better, weaker = [p for p in self.abilities if p.player_id not in starters and p.primary_position != "P"][:2]
        players = []
        for player in self.abilities:
            if player.primary_position == "1B":
                continue
            aptitudes = dict(player.position_aptitude)
            aptitudes["1B"] = 55 if player == better else 56 if player == weaker else 20
            players.append(replace(player, position_aptitude=tuple(aptitudes.items())))

        original_score = self.generator._selection_score

        def selection_score(player, position):
            if position != "1B":
                return original_score(player, position)
            return 90 if player.player_id == better.player_id else 50

        with patch.object(self.generator, "_selection_score", side_effect=selection_score):
            lineup = self.generator.select_starting_lineup(players)
        self.assertEqual(better.player_id, lineup.player_for_position("1B"))

    def test_lineup_pitcher_is_ace(self):
        self.assertEqual(
            self.snapshot.starting_lineup.player_for_position("P"),
            self.snapshot.pitching_staff.ace_player_id,
        )

    def test_team_strength_metrics_are_in_1_to_100(self):
        for metric in TEAM_STRENGTH_METRICS:
            value = getattr(self.snapshot, metric)
            self.assertGreaterEqual(value, 1.0, metric)
            self.assertLessEqual(value, 100.0, metric)

    def test_generation_is_deterministic(self):
        second = self.generator.generate(make_roster_abilities())
        self.assertEqual(self.snapshot, second)

    def test_config_provenance_is_embedded(self):
        self.assertEqual("team_strength_v1", self.snapshot.team_config_id)
        self.assertEqual(self.generator.team_config.revision, self.snapshot.team_config_revision)
        self.assertEqual(self.generator.team_config.canonical_sha256, self.snapshot.team_config_sha256)
        self.assertEqual(64, len(self.snapshot.player_generation_sha256))

    def test_snapshot_validator_accepts_generated_snapshot(self):
        validate_team_strength_snapshot(self.snapshot)

    def test_school_id_mixing_is_rejected(self):
        mixed = list(self.abilities)
        other = make_roster_abilities(school_id="SCH_OTHER")[0]
        mixed[0] = other
        with self.assertRaises(ValueError):
            self.generator.generate(mixed)

    def test_csv_export_contains_lineup_and_staff_json(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "team_strength.csv"
            summary = write_team_strength_csv([self.snapshot], path)
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(1, summary["team_count"])
        self.assertEqual(1, len(rows))
        lineup = json.loads(rows[0]["starting_lineup_json"])
        staff = json.loads(rows[0]["pitching_staff_json"])
        self.assertEqual(9, len(lineup["entries"]))
        self.assertEqual(5, len(staff["entries"]))

    def test_audit_produces_all_ten_metrics(self):
        snapshots = [
            self.generator.generate(
                make_roster_abilities(
                    school_id=f"SCH_AUDIT_{index:03d}",
                    seed=2026100701 + index,
                )
            )
            for index in range(10)
        ]
        rows = audit_team_strength_snapshots(
            snapshots,
            seed=2026100701,
        )
        self.assertEqual(
            set(TEAM_STRENGTH_METRICS),
            {row.metric for row in rows},
        )
        self.assertTrue(all(row.n == 10 for row in rows))


    def test_cli_exposes_team_strength_outputs(self):
        source = (
            ROOT / "game_core" / "team_strength_cli.py"
        ).read_text(encoding="utf-8")
        self.assertIn("--output", source)
        self.assertIn("--audit-output", source)
        self.assertIn("--school-limit", source)


if __name__ == "__main__":
    unittest.main()
