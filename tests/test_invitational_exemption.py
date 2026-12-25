"""選抜に出た九州の学校は春季県大会を免除され、九州大会から出る。"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from phase2_engine import DataRepository, LiveGameService


ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data"
KYUSHU = {"40", "41", "42", "43", "44", "45", "46", "47"}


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

    def test_invited_schools_enter_only_the_regional_tournament(self):
        invited = {
            s for s in self.season.prior_invitational_entrant_ids if self._prefecture(s) in KYUSHU
        }
        self.assertTrue(invited)
        played = {
            team for scheduled in self._of_type("spring_prefectural").values()
            for match in scheduled.matches.values() for team in (match.team1_id, match.team2_id)
        }
        self.assertFalse(invited & played)
        # ほかの地区の学校は、これまでどおり県大会に出る
        others = set(self.season.prior_invitational_entrant_ids) - invited
        self.assertTrue(others & played)
        regional = [
            set(scheduled.runtime.entrant_school_ids)
            for scheduled in self._of_type("spring_regional").values()
            if {self._prefecture(s) for s in scheduled.runtime.entrant_school_ids} <= KYUSHU
        ]
        self.assertEqual(1, len(regional))
        self.assertLessEqual(invited, regional[0])

    def test_exempt_school_ranks_after_the_champion_for_summer_seeds(self):
        checked = 0
        for cid in self._of_type("summer_local_qualifier"):
            prefecture = self.season._seed_prefecture(cid)
            rankings = self.season._seed_rankings(cid)
            if prefecture not in KYUSHU or not rankings or "spring_prefectural" not in rankings:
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
