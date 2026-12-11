"""セーブに入る名簿（game_core/roster_book.py）。架空の学校で確かめる。"""
from __future__ import annotations

from dataclasses import replace
from datetime import date
import pickle
import unittest
from unittest.mock import patch

from game_core.roster_book import RosterBook
from phase2_engine.models import Team


TEAMS = {
    "SCH-A": Team("SCH-A", "PRG-A", "架空第一高校", "13"),
    "SCH-B": Team("SCH-B", "PRG-B", "架空第二高校", "47"),
}


class _NoGeneration:
    """読み込んだ名簿で能力をつくり直していないことを確かめる。"""

    def generate(self, *args):
        raise AssertionError("abilities must come from the save")

    @property
    def intake_model(self):
        raise AssertionError("growth state must come from the save")

    def __getattr__(self, name):
        if name == "base_generator":
            from game_core.abilities import PlayerAbilityGenerator

            return PlayerAbilityGenerator()
        raise AttributeError(name)


def _book():
    return RosterBook(TEAMS.__getitem__, first_year=2026, career_seed=7)


class RosterBookTests(unittest.TestCase):
    def test_intake_school_component_is_reused_only_from_fresh_generated_snapshot(self):
        book = _book()
        generator = book.ability_generator
        with patch.object(generator.intake_model, 'profile', wraps=generator.intake_model.profile) as profile:
            roster = book.roster(2026, 'SCH-A')
        # 能力は選手ごと、部員の人数は入学年度ごと（3学年）に1回
        self.assertEqual(len(roster.players) + 3, profile.call_count)
        for player in roster.players:
            program = generator.intake_model.profile(
                school_id=player.school_id, entry_year=player.entry_year,
                base_seed=book.career_seed).program_quality_z
            # 成長の型は、能力を引いた選手ごとの乱数の続きから引く
            cohort = tuple(p.roster_no for p in roster.players if p.entry_year == player.entry_year)
            rng = generator.player_rng(player, book.career_seed)
            generator.generate(player, 2026, book.career_seed, cohort=cohort, rng=rng)
            expected = book.growth.draw(rng, program)
            state = book.state(player)
            self.assertEqual(expected, (state.growth_type, state.potential, state.velocity_potential))
        # 翌年度の新入生もその生成結果から取得し、前の年度の値を保持しない。
        with patch.object(generator.intake_model, 'profile', wraps=generator.intake_model.profile) as profile:
            advanced = book.roster(2027, 'SCH-A')
        self.assertEqual(sum(p.entry_year == 2027 for p in advanced.players) + 1, profile.call_count)

    def test_two_random_generators_per_new_player(self):
        """選手1人につき、名簿（投打・名前）に1個、能力（能力・素質・成長の型）に1個。"""
        import random

        created = []
        original = random.Random.__init__

        def counted(rng, *args, **kwargs):
            created.append(rng)
            return original(rng, *args, **kwargs)

        book = _book()
        with patch.object(random.Random, '__init__', counted):
            roster = book.roster(2026, 'SCH-A')
        # ほかは学年ごと（新入部員の人数・有望な新入生の人数）と学校ごと（集まりやすさ）だけ
        self.assertLessEqual(len(created), 2 * len(roster.players) + 8)
        self.assertGreaterEqual(len(created), 2 * len(roster.players))

    def test_same_seed_builds_the_same_players_in_any_order(self):
        first, second = _book(), _book()
        a = [first.roster(2026, sid) for sid in ("SCH-A", "SCH-B")]
        b = [second.roster(2026, sid) for sid in ("SCH-B", "SCH-A")][::-1]
        for left, right in zip(a, b):
            self.assertEqual(left.players, right.players)
            for player in left.players:
                one, two = first.state(player), second.state(player)
                self.assertEqual((bytes(one.values), one.growth_type, one.potential, one.trait),
                                 (bytes(two.values), two.growth_type, two.potential, two.trait))

    @classmethod
    def setUpClass(cls):
        cls.book = _book()
        for school_id in TEAMS:
            cls.book.roster(2027, school_id)

    def _loaded(self, book):
        loaded = pickle.loads(pickle.dumps(book))
        loaded.bind(TEAMS.__getitem__, ability_generator=_NoGeneration())
        return loaded

    def test_saved_rosters_and_abilities_are_restored_without_regeneration(self):
        loaded = self._loaded(self.book)
        for year in (2026, 2027):
            for school_id in TEAMS:
                roster = self.book.roster(year, school_id)
                again = loaded.roster(year, school_id)
                self.assertEqual(roster.to_dict(), again.to_dict())
                for player, other in zip(roster.players, again.players):
                    self.assertEqual(self.book.ability(player), loaded.ability(other))

    def test_promotion_keeps_identity_and_abilities(self):
        before = {p.player_id: p for p in self.book.roster(2026, "SCH-A").players}
        after = self.book.roster(2027, "SCH-A").players
        returning = [p for p in after if p.player_id in before]
        newcomers = [p for p in after if p.player_id not in before]
        self.assertEqual(sum(p.academic_year > 1 for p in after), len(returning))
        self.assertLessEqual(len(returning), sum(p.academic_year < 3 for p in before.values()))
        self.assertGreaterEqual(len(newcomers), 1)
        self.assertTrue(all(p.academic_year == 1 for p in newcomers))
        names = [p.display_name for p in after]
        self.assertEqual(len(names), len(set(names)))
        for player in returning:
            old = before[player.player_id]
            self.assertEqual(
                (old.display_name, old.hometown_prefecture_code),
                (player.display_name, player.hometown_prefecture_code),
            )
            # 能力は選手ごとに1つ（成長しなければ変わらない）
            then, now = self.book.ability(old), self.book.ability(player)
            self.assertEqual(then.contact, now.contact)
            self.assertEqual(player.academic_year, now.academic_year)

    def test_march_before_the_first_year_uses_the_first_abilities(self):
        first = {p.player_id: p for p in self.book.roster(2026, "SCH-B").players}
        before = self.book.roster(2025, "SCH-B")
        self.assertEqual(sum(p.academic_year >= 2 for p in first.values()), len(before.players))
        for player in before.players:
            self.assertEqual(
                self.book.ability(first[player.player_id]).contact,
                self.book.ability(player).contact,
            )

    def test_growth_raises_abilities_and_is_saved(self):
        book = _book()
        players = book.roster(2026, "SCH-A").players
        start = {p.player_id: book.ability(p) for p in players}
        state = book.state(players[0])
        type_and_potential = (state.growth_type, state.potential)
        book.record_games("SCH-A", players[:9])
        self.assertEqual(1, book.state(players[0]).games)
        for month in (4, 5, 6, 8, 12):
            book.grow(date(2026, month, 28))
        self.assertEqual(5, book.version)
        self.assertEqual(0, book.state(players[0]).games)
        self.assertEqual(type_and_potential, (state.growth_type, state.potential))
        gains = [
            book.ability(p).contact - start[p.player_id].contact for p in players
        ]
        self.assertTrue(all(gain >= 0 for gain in gains))
        self.assertGreater(sum(gains) / len(gains), 1.0)
        loaded = self._loaded(book)
        for player in players:
            self.assertEqual(book.ability(player), loaded.ability(player))
            self.assertEqual(
                (book.state(player).growth_type, book.state(player).potential),
                (loaded.state(player).growth_type, loaded.state(player).potential),
            )

    def test_learned_pitches_are_saved_and_shown_on_the_player_page(self):
        """在学中に覚えた変化球は、保存・読み込みと、選手の画面の能力・年度末の記録に残る。"""
        from game_core.roster_book import decode_closed_record
        from phase2_engine.screen.player_views import ability_values, snapshot_values

        book = _book()
        pitchers = [p for school in TEAMS for p in book.roster(2026, school).players
                    if p.primary_position == "P"]
        before = {p.player_id: book.ability(p).pitch_repertoire for p in pitchers}
        # どの投手も毎月必ず覚えるようにする（覚え方の確率は test_player_growth で確かめる）
        book.growth.learning_chance = dict.fromkeys(range(1, 6), 1.0)
        book.growth.learning_max_chance = 1.0
        book.grow(date(2026, 12, 31))
        learned = [p for p in pitchers if len(book.ability(p).pitch_repertoire) > len(before[p.player_id])]
        self.assertTrue(learned)
        for player in learned:
            old, new = before[player.player_id], book.ability(player).pitch_repertoire
            self.assertEqual([q.pitch_type for q in old], [q.pitch_type for q in new[:len(old)]])
            self.assertEqual(100, sum(q.usage for q in new))
        loaded = self._loaded(book)
        for player in pitchers:
            self.assertEqual(book.ability(player), loaded.ability(player))
        player = learned[0]
        shown = snapshot_values(loaded.ability(player))["pitches"]
        self.assertEqual(len(before[player.player_id]) + 1, len(shown))
        self.assertEqual(loaded.ability(player).pitch_repertoire[-1].pitch_type, shown[-1]["pitch_type"])
        for month in (1, 2, 3):
            loaded.grow(date(2027, month, 28))
        row = next(r for r in decode_closed_record(loaded.closed_record(2026, player.school_id))
                   if r["player_id"] == player.player_id)
        values = ability_values(row["abilities"], loaded.pitch_types())["pitches"]
        self.assertEqual([q.pitch_type for q in loaded.ability(player).pitch_repertoire],
                         [q["pitch_type"] for q in values])

    def test_a_pitcher_out_injured_all_month_learns_no_pitch(self):
        """覚える確率にも、ほかの能力の伸びと同じく怪我で休まなかった日の割合を掛ける。"""
        from game_core.injuries import Injury

        book = _book()
        pitchers = [p for school in TEAMS for p in book.roster(2026, school).players
                    if p.primary_position == "P"]
        before = {p.player_id: len(book.ability(p).pitch_repertoire) for p in pitchers}
        book.growth.learning_chance = dict.fromkeys(range(1, 6), 1.0)
        book.growth.learning_max_chance = 1.0
        injured, healthy = pitchers[::2], pitchers[1::2]
        for player in injured:
            book.state(player).injuries.append(Injury(date(2026, 12, 1), 31, 3))
        book.grow(date(2026, 12, 31))
        for player in injured:
            self.assertEqual(before[player.player_id], len(book.ability(player).pitch_repertoire))
        self.assertTrue(any(len(book.ability(p).pitch_repertoire) > before[p.player_id] for p in healthy))

    def test_learned_pitches_follow_the_limit_of_the_roster_config(self):
        """覚える球種の上限は、名簿の生成・検証と同じ設定（--config-dir など）に従う。変化球の上限を2にした
        設定では、新規開始の上級生（開始前の月まで覚える）も、毎月の成長でも、ストレート＋変化球2つを超えない。"""
        import json
        from pathlib import Path
        import shutil
        import tempfile

        from game_core.school_intake import SchoolAwarePlayerAbilityGenerator

        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shutil.copytree(repo / "config", root / "config")
            for name in ("data", "historical_data"):
                (root / name).symlink_to(repo / name, target_is_directory=True)
            path = root / "config" / "abilities" / "player_generation_v1.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            counts = payload["pitch_repertoire"]["breaking_count"]
            counts["max"] = 2
            counts["entry_shares"] = {"R": {"1": 0.5, "2": 0.5}, "L": {"1": 0.5, "2": 0.5}}
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            generator = SchoolAwarePlayerAbilityGenerator(root / "config" / "abilities")
            self.assertEqual(3, generator.max_pitches)
            book = RosterBook(TEAMS.__getitem__, first_year=2026, career_seed=7, ability_generator=generator)
            pitchers = [p for school in TEAMS for p in book.roster(2026, school).players
                        if p.primary_position == "P"]
            before = {p.player_id: len(book.ability(p).pitch_repertoire) for p in pitchers}
            self.assertTrue(all(n <= 3 for n in before.values()))
            # 新規開始の並列処理（子のプロセスが --config-dir から読み直す生成器）でも同じ上限
            from game_core import roster_parallel
            from game_core.player_growth import PITCH_FIELDS, PITCH_OFFSET

            players = book.roster(2026, "SCH-A").players
            saved = roster_parallel._worker
            try:
                roster_parallel._init(str(root / "config" / "abilities"), 2026, 7)
                states = roster_parallel._school((2026, book._intake_inputs(players)))
            finally:
                roster_parallel._worker = saved
            counts = [(len(state.values) - PITCH_OFFSET) // PITCH_FIELDS
                      for player, state in zip(players, states, strict=True) if player.primary_position == "P"]
            self.assertTrue(counts)
            self.assertTrue(all(2 <= n <= 3 for n in counts))
            book.growth.learning_chance = dict.fromkeys(range(1, 6), 1.0)
            book.growth.learning_max_chance = 1.0
            book.grow(date(2026, 12, 31))
            after = {p.player_id: len(book.ability(p).pitch_repertoire) for p in pitchers}
            self.assertTrue(all(n <= 3 for n in after.values()))
            self.assertTrue(any(after[pid] > n for pid, n in before.items()))

    def test_closed_record_keeps_names_and_year_end_abilities(self):
        from game_core.roster_book import decode_closed_record

        book = _book()
        roster = book.roster(2026, "SCH-A")
        book.grow(date(2027, 3, 15))
        rows = decode_closed_record(book.closed_record(2026, "SCH-A"))
        self.assertEqual(
            [p.to_dict() for p in roster.players],
            [{k: v for k, v in row.items() if k not in ("abilities", "growth_type", "potential", "velocity_potential", "platoon_trait", "injuries")}
             for row in rows],
        )
        for player, row in zip(roster.players, rows):
            self.assertEqual(list(book.state(player).values), row["abilities"])
            self.assertIn(row["growth_type"], ("early", "normal", "late"))
        # 年度末の能力は履歴に書き出したらセーブから手放す。開始前の年度は名前だけ
        book.drop_year_end(2026)
        self.assertIsNone(decode_closed_record(book.closed_record(2026, "SCH-A"))[0]["abilities"])
        before = decode_closed_record(book.closed_record(2025, "SCH-A"))
        self.assertEqual(sum(p.academic_year >= 2 for p in roster.players), len(before))
        self.assertTrue(all(row["abilities"] is None for row in before))

    def test_forgetting_a_closed_year_keeps_the_next_year(self):
        book = _book()
        book.roster(2026, "SCH-A")
        book.roster(2026, "SCH-B")
        kept = book.roster(2027, "SCH-A").to_dict()
        book.forget(2026)
        self.assertEqual([2027], book.years())
        self.assertEqual(kept, book.roster(2027, "SCH-A").to_dict())
        # 翌年度の名簿は手放す前に全校分つくってある
        self.assertEqual(["SCH-A", "SCH-B"], book.schools(2027))
        for year in (2025, 2026):
            with self.assertRaisesRegex(ValueError, "closed|before"):
                book.roster(year, "SCH-A")
        loaded = self._loaded(book)
        self.assertEqual(kept, loaded.roster(2027, "SCH-A").to_dict())

    def test_held_back_points_are_saved_with_the_player(self):
        from game_core.roster_book import PlayerState, _pack_states, _unpack_states

        from game_core.roster_book import SCALARS

        held = bytearray(len(SCALARS))
        held[3], held[12], held[20] = 7, 15, 2
        states = {
            (2026, 1): PlayerState(bytearray([60, 61]), 1, 80, trait=2, deferred=held),
            (2026, 2): PlayerState(bytearray([50, 51]), 0, 80, trait=1),
            # 全部戻した選手は抑えた点を持たない
            (2026, 3): PlayerState(bytearray([40, 41]), 0, 80, deferred=bytearray(len(SCALARS))),
        }
        packed = _pack_states(2026, states)
        self.assertEqual(3 * (10 + 2) + 4, len(packed))
        back = _unpack_states(2026, packed)
        self.assertEqual(held, back[(2026, 1)].deferred)
        self.assertEqual((2, 1), (back[(2026, 1)].trait, back[(2026, 2)].trait))
        self.assertEqual(bytearray(), back[(2026, 2)].deferred)
        self.assertFalse(any(back[(2026, 3)].deferred))
        self.assertEqual(bytearray([50, 51]), back[(2026, 2)].values)

    def test_same_seed_gives_the_same_book(self):
        other = _book()
        for school_id in TEAMS:
            roster = other.roster(2027, school_id)
            self.assertEqual(self.book.roster(2027, school_id).to_dict(), roster.to_dict())
            player = roster.players[0]
            self.assertEqual(
                self.book.ability(player),
                other.ability(replace(player)),
            )


if __name__ == "__main__":
    unittest.main()
