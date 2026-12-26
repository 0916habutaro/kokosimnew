"""選抜に出た九州・四国の学校は春季県大会を免除され、地区大会から出る。"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from phase2_engine import DataRepository, LiveGameService


ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data"
KYUSHU = {"40", "41", "42", "43", "44", "45", "46", "47"}
SHIKOKU = {"36", "37", "38", "39"}
SHIKOKU_REGIONAL = "CMP000011"


class InvitationalExemptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = DataRepository(DATA_ROOT)
        service = LiveGameService(
            cls.repo, DATA_ROOT, save_root=cls.tmp.name, autosave_after_action=False,
        )
        cls.session = service.new_game("invited", rng_seed=11, save_initial=False)
        service.advance_through(cls.session, "2026-05-10")
        cls.season = cls.session.state.seasons[2026]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _prefecture(self, school_id):
        return self.repo.schools[school_id]["prefecture_code"]

    def _of_type(self, kind):
        return {
            cid: scheduled for cid, scheduled in self.season.competitions.items()
            if self.repo.competition(cid).get("competition_type") == kind
        }

    def _invited(self, prefectures):
        return {
            s for s in self.season.prior_invitational_entrant_ids
            if self._prefecture(s) in prefectures
        }

    def test_invited_schools_enter_only_the_regional_tournament(self):
        invited = self._invited(KYUSHU)
        self.assertTrue(invited)
        played = {
            team for scheduled in self._of_type("spring_prefectural").values()
            for match in scheduled.matches.values() for team in (match.team1_id, match.team2_id)
        }
        shikoku = self._invited(SHIKOKU)
        self.assertTrue(shikoku)
        self.assertFalse((invited | shikoku) & played)
        # ほかの地区の学校は、これまでどおり県大会に出る
        others = set(self.season.prior_invitational_entrant_ids) - invited - shikoku
        self.assertTrue(others & played)
        regional = [
            set(scheduled.runtime.entrant_school_ids)
            for scheduled in self._of_type("spring_regional").values()
            if {self._prefecture(s) for s in scheduled.runtime.entrant_school_ids} <= KYUSHU
        ]
        self.assertEqual(1, len(regional))
        self.assertLessEqual(invited, regional[0])

    def test_shikoku_gives_one_of_two_prefectural_places_to_the_invited_school(self):
        regional = self.season.competitions[SHIKOKU_REGIONAL]
        entrants = regional.runtime.entrant_school_ids
        invited = self._invited(SHIKOKU)
        checked = 0
        for rule in self.season.regional_feeder_rules[SHIKOKU_REGIONAL]:
            prefecture = rule.get("source_prefecture_code")
            if not prefecture:
                continue
            outcome = self.season.competitions[
                rule["source_competition_id"]].to_competition_run().outcome
            champion, runner_up = outcome.final_ranking_school_ids[:2]
            guests = [s for s in invited if self._prefecture(s) == prefecture]
            self.assertEqual(
                {champion, *(guests or [runner_up])},
                {s for s in entrants if self._prefecture(s) == prefecture},
            )
            checked += bool(guests)
        self.assertGreater(checked, 0)
        self.assertEqual(8, len(entrants))
        # 1回戦は県1位（優勝校）対他県2位。選抜の出場校は県2位として組む
        classes, prefecture_of = self.season.regional_entrant_classes(SHIKOKU_REGIONAL, entrants)
        self.assertTrue(all("rank2" in classes[s] for s in invited))
        for match in regional.matches.values():
            if match.round_no == 1:
                pair = {match.team1_id, match.team2_id}
                self.assertEqual(1, sum("rank1" in classes[s] for s in pair))
                self.assertEqual(2, len({prefecture_of[s] for s in pair}))

    def test_shikoku_prefecture_with_two_invited_schools(self):
        # 1つの県から2校が選抜に出たとき：地区大会は前年秋の順位が上の1校、県大会は2校とも免除
        rule = next(r for r in self.season.regional_feeder_rules[SHIKOKU_REGIONAL]
                    if r["selector"] == "one_per_prefecture")
        first, second = [s for s, row in self.repo.schools.items()
                         if row["prefecture_code"] == "38"][:2]
        with (
            mock.patch.object(self.season, "prior_invitational_entrant_ids", (first, second)),
            mock.patch.object(self.season, "prior_autumn_rankings", {"38": (second, first)}),
        ):
            self.assertEqual([second], self.season._invited_from_region(rule))
            self.assertEqual({first, second}, set(self.season._exempt_by_invitational("CMP000143")))

    def test_exempt_school_ranks_after_the_champion_for_summer_seeds(self):
        checked = 0
        for cid in self._of_type("summer_local_qualifier"):
            prefecture = self.season._seed_prefecture(cid)
            rankings = self.season._seed_rankings(cid)
            if prefecture not in KYUSHU | SHIKOKU or not rankings or "spring_prefectural" not in rankings:
                continue
            exempt = [s for s in self.season.prior_invitational_entrant_ids
                      if self._prefecture(s) == prefecture]
            if not exempt:
                continue
            ranking = rankings["spring_prefectural"]
            self.assertNotIn(ranking[0], exempt)
            self.assertEqual(exempt, list(ranking[1:1 + len(exempt)]))
            self.assertEqual(len(ranking), len(set(ranking)))
            checked += 1
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
