"""バランスの物差しの集計（架空の学校・選手の試合記録で確かめる。試合は進めない）。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from phase2_engine.balance_report import (
    BalanceTally, PitcherUsage, ability_distribution, average, format_report, second_year_top8, second_year_top8_by_rank,
    starting_positions,
)

RANKINGS = {
    "batter_qualification": {"minimum_team_games": 1, "plate_appearances_per_team_game": 2.0},
    "pitcher_qualification": {"minimum_team_games": 1, "outs_recorded_per_team_game": 3.0},
}
KINDS = {"LOC": "summer_local_qualifier", "KOS": "national_championship",
         "AUT": "autumn_prefectural", "SPR": "spring_prefectural"}


def match(year, cid, a, b, score_a, score_b, inning, *, complete=True, sb=0, dp=0, wp=0, pb=0, errors=0):
    pitchers = [dict(player_id=f"{a}-P1", school_id=a, batters_faced=30, pitches=120,
                     outs_recorded=27, earned_runs=score_b, wild_pitches=wp),
                dict(player_id=f"{b}-P1", school_id=b, batters_faced=20, pitches=80,
                     outs_recorded=15, earned_runs=score_a)]
    if not complete:
        pitchers.append(dict(player_id=f"{b}-P2", school_id=b, batters_faced=5, pitches=20,
                             outs_recorded=3, earned_runs=0))
    return {
        "reference_year": year, "competition_id": cid,
        "team1_school_id": a, "team2_school_id": b,
        "team1_score": score_a, "team2_score": score_b, "last_inning": inning,
        "team_participation": [dict(school_id=a, starting_pitcher_id=f"{a}-P1"),
                               dict(school_id=b, starting_pitcher_id=f"{b}-P1")],
        "pitcher_stats": pitchers,
        "team_stats": [dict(school_id=a, errors=errors), dict(school_id=b, errors=0)],
        "batter_stats": [dict(player_id=f"{a}-B1", school_id=a, plate_appearances=4, at_bats=4,
                              hits=2, home_runs=1, stolen_bases=sb, grounded_into_double_plays=dp),
                         dict(player_id=f"{b}-B1", school_id=b, plate_appearances=4, at_bats=4,
                              hits=1, home_runs=0, passed_balls=pb)],
    }


class AbilityDistributionTests(unittest.TestCase):
    def test_october_rates_and_csv_use_the_applicable_players_and_exclude_retirees_from_top_nine(self):
        from phase2_engine.balance_export import metric_rows
        from phase2_engine.balance_report import MAIN_BATTER, MAIN_PITCHER

        def player(grade, position, **abilities):
            defaults = dict.fromkeys(MAIN_BATTER + MAIN_PITCHER, 50)
            return SimpleNamespace(**(defaults | abilities), academic_year=grade, primary_position=position,
                                   velocity_kmh=130, pitch_repertoire=())

        roster = [player(1, "SS", contact=90), player(2, "SS", contact=80),
                  player(3, "SS", contact=100, power=100), player(2, "P", control=70)]
        book = SimpleNamespace(schools=lambda year: ["FAKE-A"],
                               roster=lambda year, school: SimpleNamespace(players=roster),
                               base_ability=lambda member: member)
        result = ability_distribution(book, 2029, lambda school: "私立", {"FAKE-A": "A"},
                                      {"technical": ["contact", "control"]},
                                      {"A": 80, "B": 70, "S": 90}, autumn=True)
        self.assertEqual(0, result["players"]["fielder"]["1"]["a_share"])
        self.assertEqual(1, result["players"]["fielder"]["1"]["b_share"])
        self.assertEqual(1, result["abilities"]["contact"]["1"]["s_share"])
        self.assertAlmostEqual(1 / 3, result["autumn_team"]["first_year_top_nine_share"])
        self.assertEqual(0, result["elite_private_a"]["first_vs_second_share"])
        rows = metric_rows({7: {2029: {"ability_distribution": {"10-01": result}}}})
        metric = next(row for row in rows if row["指標"] == "ability_distribution.10-01.players.pitcher.2.b_share")
        self.assertEqual("割合", metric["単位"])
        self.assertEqual(1, float(metric["値"]))


class PitchMixTests(unittest.TestCase):
    def test_holding_breaking_counts_and_fastball_shares_by_hand_and_grade(self):
        from game_core.abilities import PitchAbility
        from phase2_engine.balance_export import metric_rows
        from phase2_engine.balance_report import pitch_mix

        def pitcher(grade, throws, *pitches):
            repertoire = tuple(PitchAbility(t, 40, 40, usage) for t, usage in pitches)
            return SimpleNamespace(academic_year=grade, primary_position="P", throws=throws,
                                   pitch_repertoire=repertoire)

        roster = [
            pitcher(3, "R", ("four_seam", 60), ("slider", 30), ("curve", 10)),
            pitcher(3, "R", ("four_seam", 35), ("fork", 39), ("slider", 13), ("curve", 13)),
            pitcher(3, "L", ("four_seam", 80), ("changeup", 20)),
            pitcher(1, "R", ("four_seam", 75), ("slider", 25)),
            SimpleNamespace(academic_year=3, primary_position="SS", throws="R", pitch_repertoire=()),
        ]
        book = SimpleNamespace(schools=lambda year: ["FAKE-A"],
                               roster=lambda year, school: SimpleNamespace(players=roster),
                               base_ability=lambda member: member,
                               pitch_types=lambda: ["four_seam", "slider", "curve", "fork", "changeup"])
        mix = pitch_mix(book, 2028)
        self.assertEqual(2, mix["pitchers"]["R"]["3"])
        self.assertEqual({"slider": 1.0, "curve": 1.0, "fork": 0.5, "changeup": 0.0}, mix["holding"]["R"]["3"])
        self.assertEqual(1.0, mix["holding"]["L"]["3"]["changeup"])
        self.assertEqual({"1": 0.0, "2": 0.5, "3": 0.5, "4+": 0.0, "mean": 2.5}, mix["breaking_count"]["R"]["3"])
        self.assertEqual(1.0, mix["breaking_count"]["all"]["1"]["1"])
        third = mix["fastball"]["all"]["3"]
        self.assertAlmostEqual((60 + 35 + 80) / 3, third["mean"], places=2)
        self.assertAlmostEqual(1 / 3, third["under_40_share"], places=3)
        self.assertAlmostEqual(1 / 3, third["over_70_share"], places=3)
        # ストレートの割合と一番使う変化球も、投げる腕・学年ごと
        self.assertEqual((47.5, 0.5, 0.0), (mix["fastball"]["R"]["3"]["mean"], mix["fastball"]["R"]["3"]["under_40_share"],
                                             mix["fastball"]["R"]["3"]["over_70_share"]))
        self.assertEqual(80, mix["fastball"]["L"]["3"]["mean"])
        self.assertEqual(75, mix["fastball"]["R"]["1"]["mean"])
        # 一番使う変化球：30/40・39/65・20/20
        main = mix["main_breaking_share"]
        self.assertAlmostEqual((0.75 + 0.6 + 1.0) / 3, main["all"]["all"]["3"], places=3)
        self.assertAlmostEqual((0.75 + 0.6) / 2, main["all"]["R"]["3"], places=3)
        self.assertEqual(1.0, main["all"]["L"]["3"])
        self.assertAlmostEqual((0.75 + 0.6) / 2, main["two_plus"]["R"]["3"], places=3)
        self.assertNotIn("L", main["two_plus"])
        rows = metric_rows({7: {2028: {"pitches": mix}}})
        metric = next(row for row in rows if row["指標"] == "pitches.holding.R.3.fork")
        self.assertEqual(("球種", "割合", 0.5), (metric["区分"], metric["単位"], float(metric["値"])))
        metric = next(row for row in rows if row["指標"] == "pitches.fastball.L.3.mean")
        self.assertEqual(("%", 80.0), (metric["単位"], float(metric["値"])))
        metric = next(row for row in rows if row["指標"] == "pitches.main_breaking_share.all.R.3")
        self.assertEqual("割合", metric["単位"])


class PlayerShapeTests(unittest.TestCase):
    def test_standouts_require_the_other_abilities_to_average_at_most_zero(self):
        from phase2_engine.balance_report import third_year_shapes

        batters = {"FAKE-A": [(45, 95, 45, 45, 45, 45), (70, 95, 70, 70, 70, 70)],
                   "FAKE-B": [(50, 45, 50, 50, 50, 50)] * 8}
        stats = third_year_shapes(batters, {}, {})
        self.assertEqual(10, stats["third_year_fielders"])
        self.assertEqual(0.1, stats["standout"]["power_share"])

    def test_school_means_are_removed_before_computing_correlations(self):
        from phase2_engine.balance_report import within_school_correlations

        groups = [[(1, 4, 3), (3, 2, 3)], [(81, 94, 83), (83, 92, 83)], [(101, 104, 100)]]
        self.assertEqual({"x:y": -1.0, "x:z": None, "y:z": None},
                         within_school_correlations(groups, ("x", "y", "z")))

    def test_rank_means_use_the_main_fielders_and_ace_separately(self):
        from phase2_engine.balance_report import starter_means_by_rank

        scores = {"FAKE-A": (70, 84), "FAKE-B": (74, 80), "FAKE-C": (52, 44)}
        ranks = {"FAKE-A": "A", "FAKE-B": "A", "FAKE-C": "E", "FAKE-D": "S"}
        self.assertEqual({"A": {"schools": 2, "fielder_mean": 72, "ace_mean": 82},
                          "E": {"schools": 1, "fielder_mean": 52, "ace_mean": 44}},
                         starter_means_by_rank(scores, ranks))


class SecondYearTop8Tests(unittest.TestCase):
    def test_averages_the_best_eight_second_year_players_across_four_abilities(self):
        players = [SimpleNamespace(academic_year=2, contact=80, power=70, speed=60, fielding=50)] * 7
        players += [SimpleNamespace(academic_year=2, contact=90, power=80, speed=70, fielding=60)]
        self.assertIsNone(second_year_top8(players[:7]))
        players += [SimpleNamespace(academic_year=2, contact=60, power=60, speed=60, fielding=60),
                    SimpleNamespace(academic_year=3, contact=99, power=99, speed=99, fielding=99)]
        self.assertEqual(second_year_top8(players), 66.25)

    def test_counts_ties_against_the_private_a_median_by_group_and_rank(self):
        scores = {"P-1": 60, "P-2": 80, "P-3": 60, "G-1": 60, "G-2": 59,
                  "G-3": 61, "G-4": 80, "N-1": 98}
        ranks = {"P-1": "A", "P-2": "A", "P-3": "A", "G-1": "B", "G-2": "B",
                 "G-3": "C", "G-4": "D", "G-5": "B", "N-1": "A"}
        group_of = lambda school: {"P": "私立", "G": "公立"}.get(school[0])
        report = second_year_top8_by_rank(scores, ranks, group_of)
        self.assertEqual(report["private_a_median"], 60)
        self.assertEqual(report["by_group"]["公立"]["B"], {"eligible_schools": 2, "at_least_private_a": 1})
        self.assertEqual(report["by_group"]["私立"]["A"], {"eligible_schools": 3, "at_least_private_a": 3})
        self.assertEqual(report["by_group"]["公立"]["E"], {"eligible_schools": 0, "at_least_private_a": 0})
        self.assertIn("B 1／2校", format_report("架空", {2026: {"second_year_top8": report}}))
        missing = second_year_top8_by_rank({"G-1": 60}, ranks, group_of)
        self.assertIsNone(missing["by_group"]["公立"]["B"]["at_least_private_a"])


class BalanceTallyTests(unittest.TestCase):
    def tally(self, history=None):
        return BalanceTally(lambda cid: KINDS[cid[:3]], history or {}, RANKINGS)

    def test_local_metrics_and_per_game_counts(self):
        tally = self.tally()
        tally.add_match("LOC1", match(2026, "LOC1", "FAKE-A", "FAKE-B", 10, 0, 5, sb=2, dp=1, wp=2, pb=1, errors=3))
        tally.add_match("LOC1", match(2026, "LOC1", "FAKE-C", "FAKE-D", 3, 2, 9, complete=False))
        row = tally.summary()[2026]
        self.assertEqual({"games": 2, "runs_per_team": 3.75, "called_share": 0.5,
                          "shutout_share": 0.5, "extra_share": 0.0, "batting_first_win_share": 1.0,
                          "margin": {"0-2": 0.5, "3-5": 0.0, "6-9": 0.0, "10+": 0.5},
                          "blowout": {"20+": 0.0, "30+": 0.0, "max": 10}}, row["local"])
        self.assertEqual({"starts": 4, "complete_games": 3, "pitches_mean": 100.0, "complete_game_share": 0.75},
                         row["starters"])
        self.assertEqual({"games": 2, "home_runs_total": 2, "home_runs": 1.0,
                          "stolen_bases": 1.0, "double_plays": 0.5, "wild_pitches": 1.0,
                          "passed_balls": 0.5, "errors": 1.5, "errors_local": 1.5}, row["per_game"])
        local = row["local_per_game"]
        self.assertEqual(0.375, local["batting_average"])
        self.assertEqual(1, local["home_runs"])
        self.assertEqual(1, local["stolen_bases"])
        self.assertEqual(1.5, local["errors"])
        self.assertEqual(105.0, local["per_team_game"])
        # 球数：420球・105打者・87アウト（2試合。2試合目は救援が1人）
        self.assertEqual({"per_plate_appearance": 4.0, "per_team_game": 105.0, "per_nine_innings": 130.3},
                         row["pitch_counts"])

    def test_first_time_and_repeat_use_real_history_then_earlier_game_years(self):
        tally = self.tally({"FAKE-A": {2020, 2025}})
        tally.add_match("KOS", match(2026, "KOS", "FAKE-A", "FAKE-B", 3, 1, 9))
        tally.add_match("KOS", match(2027, "KOS", "FAKE-B", "FAKE-C", 3, 1, 9))
        summary = tally.summary()
        # FAKE-A は2020年・2025年に出ている（直前10年に2回）、FAKE-B は初めて
        self.assertEqual({"teams": 2, "first_time": 1, "first_time_share": 0.5, "repeat": 1,
                          "prior10": {"0": 0.5, "1": 0.0, "2": 0.5, "3": 0.0}},
                         summary[2026]["koshien"])
        # FAKE-B は2026年に出ているので初出場ではなく、2年続けて
        self.assertEqual({"teams": 2, "first_time": 1, "first_time_share": 0.5, "repeat": 1,
                          "prior10": {"0": 0.5, "1": 0.5, "2": 0.0, "3": 0.0}},
                         summary[2027]["koshien"])
        # 甲子園の1試合あたり（両チーム）と大会の個人成績
        per_game = summary[2026]["koshien_per_game"]
        self.assertEqual((1, 1.0, 0.375), (per_game["games"], per_game["home_runs"], per_game["batting_average"]))
        self.assertIn("koshien_leaders", summary[2026])

    def test_leaders_use_qualification_and_rosters_count_s_and_velocity(self):
        tally = self.tally()
        tally.add_match("LOC1", match(2026, "LOC1", "FAKE-A", "FAKE-B", 2, 1, 9))
        tally.add_rosters(2026, [
            (3, True, {"velocity_kmh": 151, "control": 90, "stamina": 40}),
            (3, True, {"velocity_kmh": 128, "control": 60}),
            (2, True, {"velocity_kmh": 149, "control": 95}),
            (3, False, {"velocity_kmh": None, "contact": 92}),
        ])
        row = tally.summary()[2026]
        leaders = row["leaders"]
        self.assertEqual([0.5, 0.25], [r[0] for r in leaders["batting_average"]])
        self.assertEqual(1, leaders["home_runs"][0][0])
        # 5回（15アウト）の投手は規定（1試合3アウト）に届くが、自責点が多いので2番目
        self.assertEqual([1.0, 3.6], [r[0] for r in leaders["earned_run_average"]])
        rosters = row["rosters"]
        self.assertEqual(2, rosters["third_year_pitchers"])
        self.assertEqual(1, rosters["velocity_bands"]["150〜"])
        self.assertEqual(1, rosters["velocity_bands"]["〜129"])
        self.assertEqual({"contact": 1, "control": 2}, rosters["s_count"])

    def test_rosters_count_a_by_grade_and_koshien_bench_by_grade(self):
        from types import SimpleNamespace

        tally = self.tally()
        tally.add_rosters(2026, [
            (1, False, {"contact": 82, "power": 81, "velocity_kmh": None}),
            (1, False, {"contact": 79, "strikeout_resistance": 95}),  # 主な能力でないものは数えない
            (2, True, {"control": 80, "velocity_kmh": 146}),
            (3, True, {"control": 91, "stuff": 85, "velocity_kmh": 151}),
            (3, False, {"speed": 90}),
        ])
        grades = tally.summary()[2026]["rosters"]["by_grade"]
        self.assertEqual((1, 1), (grades["1"]["a_one"], grades["1"]["a_two"]))
        self.assertEqual((1, 0, 1, 0), (grades["2"]["a_one"], grades["2"]["a_two"],
                                        grades["2"]["kmh145"], grades["2"]["kmh150"]))
        self.assertEqual((2, 1, 1, 151), (grades["3"]["a_one"], grades["3"]["a_two"],
                                          grades["3"]["kmh150"], grades["3"]["fastest"]))
        self.assertEqual({"control": 1, "speed": 1}, tally.summary()[2026]["rosters"]["s_third_main"])

        def player(pid, grade, throws, bats):
            return SimpleNamespace(player_id=pid, academic_year=grade, throws=throws, bats=bats)

        rosters = SimpleNamespace(roster=lambda year, sid: SimpleNamespace(players={
            "FAKE-A": [player("a1", 1, "R", "L"), player("a2", 2, "L", "R"),
                       player("a3", 3, "L", "L"), player("a4", 3, "R", "S")],
            "FAKE-B": [player("b1", 1, "R", "R"), player("b2", 2, "L", "S")],
        }[sid]))
        season = SimpleNamespace(bench_members={
            "KOS1:FAKE-A": ("a1", "a3"),  # ベンチ入りの選手だけ
            "KOS1:FAKE-B": (),            # 全員が入った学校
            "LOC1:FAKE-A": ("a2",),       # 地方大会は数えない
        })
        tally.add_koshien_bench(2026, season, rosters)
        self.assertEqual({"1": 2, "2": 1, "3": 1}, tally.summary()[2026]["koshien_bench"])
        hands = tally.summary()[2026]["koshien_bench_hands"]
        self.assertEqual({"players": 4, "RR_share": 0.25, "RL_share": 0.25, "RS_share": 0,
                          "LR_share": 0, "LL_share": 0.25, "LS_share": 0.25,
                          "bats_left_share": 0.5, "switch_share": 0.25}, hands)
        report = format_report("x", tally.summary())
        self.assertIn("夏の甲子園のベンチ入り: 1年 2人（50.0%）", report)
        self.assertIn("右投左打 25.00%", report)

    def test_starting_positions_include_small_schools_and_count_missing_by_school(self):
        members = {"FAKE-A": ("P", "P", "C"), "FAKE-B": ("1B", "SS"), "FAKE-C": ()}
        book = SimpleNamespace(first_year=2026, school_ids=tuple(members),
                               roster=lambda year, school: SimpleNamespace(
                                   players=[SimpleNamespace(primary_position=p) for p in members[school]]))
        summary = starting_positions(book)
        self.assertEqual((3, 5), (summary["schools"], summary["players"]))
        self.assertEqual({"players": 2, "share": 0.4, "missing_schools": 2}, summary["by_position"]["P"])
        self.assertEqual({"players": 1, "share": 0.2, "missing_schools": 2}, summary["by_position"]["1B"])
        self.assertEqual({"players": 0, "share": 0, "missing_schools": 3}, summary["by_position"]["RF"])

    def test_ace_is_counted_once_and_fielders_must_actually_pitch(self):
        def player(pid, position, throws):
            return SimpleNamespace(player_id=pid, primary_position=position, throws=throws)

        def team(school, players, ace, bench):
            return SimpleNamespace(school_id=school, player_abilities=players,
                                   registered_player_ids=set(range(bench)),
                                   team_strength=SimpleNamespace(pitching_staff=SimpleNamespace(ace_player_id=ace)))

        a = team("FAKE-A", [player("a1", "P", "L"), player("a2", "P", "R"),
                           player("a3", "1B", "L")], "a1", 16)
        b = team("FAKE-B", [player("b1", "P", "R"), player("b2", "SS", "R")], "b1", 20)
        game = SimpleNamespace(reference_year=2026, competition_id="KOS1", team1=a, team2=b)
        result = SimpleNamespace(pitcher_stats=[
            SimpleNamespace(school_id="FAKE-A", player_id="a2", batters_faced=1),
            SimpleNamespace(school_id="FAKE-A", player_id="a3", batters_faced=1),
            SimpleNamespace(school_id="FAKE-B", player_id="b2", batters_faced=0),
        ])
        usage = PitcherUsage()
        usage.add_match(game, result, KINDS["KOS"])
        a.team_strength.pitching_staff.ace_player_id = "a2"
        usage.add_match(game, SimpleNamespace(pitcher_stats=[]), KINDS["KOS"])
        report = usage.summary()[2026]
        self.assertEqual({"aces": 2, "left_aces": 1, "throws_left_share": 0.5}, report["koshien_ace_hands"])
        self.assertEqual({"team_games": 4, "with_fielder_pitching": 1, "share": 0.25},
                         report["fielder_pitching"]["all"])
        self.assertEqual({"team_games": 2, "with_fielder_pitching": 1, "share": 0.5},
                         report["fielder_pitching"]["small_bench"])

    def test_average_weights_left_handed_aces_by_number_of_schools(self):
        def report(aces, left_aces):
            return {2026: {"koshien_ace_hands": {
                "aces": aces, "left_aces": left_aces, "throws_left_share": left_aces / aces,
            }}}

        row = average([report(5, 3), report(15, 1)])[2026]["koshien_ace_hands"]
        self.assertEqual({"aces": 10, "left_aces": 2, "throws_left_share": 0.2}, row)

    def test_average_preserves_rare_fielder_pitching_rates(self):
        def report(games, with_fielder):
            return {2026: {"fielder_pitching": {"all": {
                "team_games": games, "with_fielder_pitching": with_fielder,
                "share": with_fielder / games,
            }}}}

        row = average([report(2000, 1), report(3000, 1)])[2026]["fielder_pitching"]["all"]
        self.assertEqual({"team_games": 2500, "with_fielder_pitching": 1, "share": 0.0004}, row)

    def test_summer_unions_against_five_single_years_and_last_year(self):
        from types import SimpleNamespace

        tally = self.tally()
        # 実際の記録：5年続けて単独 FAKE-A〜D、2025年に連合 FAKE-E・F
        tally.summer_actual = ({"FAKE-A", "FAKE-B", "FAKE-C", "FAKE-D"}, {"FAKE-E", "FAKE-F"})

        def season(*teams):
            run = SimpleNamespace(entrant_school_ids=["FAKE-A"] + [f"FAKE-S{n}" for n in range(9)])
            return SimpleNamespace(union_plans={"LOC1": SimpleNamespace(
                teams=[SimpleNamespace(schools=team) for team in teams], absent=())},
                competitions={"LOC1": SimpleNamespace(to_competition_run=lambda: run)})

        tally.add_unions(2026, season(("FAKE-A", "FAKE-E"), ("FAKE-X", "FAKE-Y")), tally.kind_of)
        tally.add_unions(2027, season(("FAKE-A", "FAKE-Z")), tally.kind_of)
        out = tally.summary()
        self.assertEqual({"five_single": 1, "five_single_total": 4, "five_single_share": 0.25,
                          "previous": 2, "continued": 1, "continued_share": 0.5},
                         out[2026]["summer_union_history"])
        # 2027年は2026年のゲームの連合（4校）から続けて連合になった割合
        self.assertEqual((1, 4), (out[2027]["summer_union_history"]["continued"],
                                  out[2027]["summer_union_history"]["previous"]))
        self.assertIn("夏の連合：5年続けて単独だった学校が連合 1／4校（25.0%）", format_report("x", out))
        # 夏の連合チームの数と、出場チーム（連合は1チーム）のうち連合の割合
        self.assertEqual(10, out[2026]["unions"]["summer_local_qualifier"]["entrants"])
        self.assertIn("夏の地方大会の連合チーム: 2チーム／出場10チーム（20.0%）", format_report("x", out))

    def test_prefectural_entry_against_summer_and_unions(self):
        from types import SimpleNamespace

        def comp(*entrants):
            run = SimpleNamespace(entrant_school_ids=list(entrants))
            return SimpleNamespace(to_competition_run=lambda: run)

        plan = lambda teams=(), absent=(): SimpleNamespace(
            teams=[SimpleNamespace(schools=t) for t in teams], absent=tuple(absent),
            removed=lambda: {s for t in teams for s in t[1:]} | set(absent))
        season = SimpleNamespace(
            competitions={"LOC1": comp("FAKE-A", "FAKE-B", "FAKE-D"),
                          "AUT1": comp("FAKE-A", "FAKE-C"), "SPR1": comp("FAKE-A", "FAKE-B", "FAKE-D")},
            # 夏：FAKE-D と FAKE-E の連合。秋：FAKE-C と FAKE-D の連合、FAKE-E は出ない。FAKE-B は外れた
            union_plans={"LOC1": plan([("FAKE-D", "FAKE-E")]),
                         "AUT1": plan([("FAKE-C", "FAKE-D")], ["FAKE-E"])})
        tally = self.tally()
        scope = {"LOC1": "summer", "AUT1": "autumn", "SPR1": "spring"}
        tally.add_prefectural_entry(2026, season, lambda cid: (scope[cid], "13"))
        out = tally.summary()[2026]["prefectural_entry"]
        self.assertEqual({"teams": 2, "unions_absent": 2, "summer_missing": 3, "summer_missing_other": 1},
                         out["autumn"]["13"])
        self.assertEqual({"teams": 3, "unions_absent": 0, "summer_missing": 1, "summer_missing_other": 1},
                         out["spring"]["13"])
        text = format_report("x", tally.summary())
        self.assertIn("秋季県大会の出場 1大会: 出場2チーム / 連合・不参加で外れた2校 / "
                      "夏に出て単独で出ていない3校（連合・不参加でない1校）", text)
        self.assertIn("連合・不参加でないのに出ていない（都道府県:校数）: 13:1", text)

    def test_leaders_skip_players_whose_team_played_too_few_games(self):
        tally = BalanceTally(lambda cid: KINDS[cid[:3]], {}, RANKINGS, min_team_games=2)
        tally.add_match("LOC1", match(2026, "LOC1", "FAKE-A", "FAKE-B", 2, 1, 9))
        tally.add_match("LOC1", match(2026, "LOC1", "FAKE-A", "FAKE-C", 2, 1, 9))
        leaders = tally.summary()[2026]["leaders"]
        self.assertEqual({"FAKE-A"}, {r[2] for rows in leaders.values() for r in rows})

    def test_top_reputation_turnover(self):
        tally = self.tally()
        for year in range(2026, 2032):
            # 毎年1校ずつ入れ替わる（架空の学校）
            tally.add_top_reputation(year, {f"X{n}": -n for n in range(year - 2026, 60)}, count=3)
        out = tally.summary()
        self.assertNotIn("reputation_top50", out[2026])
        self.assertEqual({"vs_previous": 1, "vs_start": 1}, out[2027]["reputation_top50"])
        self.assertEqual({"vs_previous": 1, "vs_5_years": 3, "vs_start": 3},
                         out[2031]["reputation_top50"])
        self.assertIn("評判の上位50校の入れ替わり: 前の年から 1校 / 5年前から 3校",
                      format_report("x", out))

    def test_average_keeps_shared_numbers_and_drops_leaders(self):
        a, b = self.tally(), self.tally()
        a.add_match("LOC1", match(2026, "LOC1", "FAKE-A", "FAKE-B", 4, 0, 9))
        b.add_match("LOC1", match(2026, "LOC1", "FAKE-A", "FAKE-B", 2, 1, 9))
        merged = average([a.summary(), b.summary()])
        self.assertEqual(1.75, merged[2026]["local"]["runs_per_team"])
        self.assertEqual(0.5, merged[2026]["local"]["shutout_share"])
        self.assertNotIn("leaders", merged[2026])



class PlatoonAndAbilityTableTests(unittest.TestCase):
    def test_platoon_within_the_same_batter(self):
        tally = BalanceTally(lambda cid: KINDS[cid[:3]], {}, RANKINGS)
        detail = match(2026, "LOC1", "FAKE-A", "FAKE-B", 2, 1, 9)
        detail["batter_stats"][0].update(vs_rhp_at_bats=20, vs_rhp_hits=4, vs_lhp_at_bats=20, vs_lhp_hits=8)
        tally.add_match("LOC1", detail, bats_of=lambda school, player, cid: "R")
        # 右打ちが逆の側（左投手）に .400、同じ側に .200
        self.assertEqual({"R": {"weight": 20.0, "opposite_minus_same": 0.2}},
                         tally.summary()[2026]["platoon_within"])

    def test_leadoff_speed_and_cleanup_power_by_lineup_style(self):
        from types import SimpleNamespace

        tally = BalanceTally(lambda cid: KINDS[cid[:3]], {}, RANKINGS)
        detail = match(2026, "LOC1", "FAKE-A", "FAKE-B", 2, 1, 9)
        for part in detail["team_participation"]:
            sid = part["school_id"]
            part["starting_lineup"] = [dict(batting_order=n, player_id=f"{sid}-{n}", defensive_position="LF")
                                       for n in range(1, 10)]
        values = {f"{sid}-{n}": (50, 50) for sid in ("FAKE-A", "FAKE-B") for n in range(1, 10)}
        # A：1番は走力の2番目（上位2人）、4番はパワーが最も高い（同じ値も最上位）
        values.update({"FAKE-A-1": (80, 30), "FAKE-A-7": (85, 40), "FAKE-A-4": (40, 90), "FAKE-A-5": (40, 90)})
        # B：1番より速い打者が2人、4番よりパワーのある打者がいる
        values.update({"FAKE-B-1": (60, 30), "FAKE-B-6": (70, 40), "FAKE-B-8": (65, 40),
                       "FAKE-B-4": (40, 70), "FAKE-B-3": (40, 75)})
        coaches = {"FAKE-A": SimpleNamespace(lineup_style=90), "FAKE-B": SimpleNamespace(lineup_style=10)}
        tally.add_match("LOC1", detail, coaches.get, ability_of=lambda school, player, cid: values.get(player))
        lineup = tally.summary()[2026]["lineup"]
        self.assertEqual({"leadoff_speed": 70.0, "cleanup_power": 80.0, "leadoff_top2_speed": 0.5,
                          "cleanup_top_power": 0.5, "teams": 2}, lineup["all"])
        self.assertEqual({"leadoff_speed": 80.0, "cleanup_power": 90.0, "leadoff_top2_speed": 1.0,
                          "cleanup_top_power": 1.0, "teams": 1}, lineup["by_tendency"]["高"])
        self.assertEqual({"leadoff_speed": 60.0, "cleanup_power": 70.0, "leadoff_top2_speed": 0.0,
                          "cleanup_top_power": 0.0, "teams": 1}, lineup["by_tendency"]["低"])
        text = format_report("x", tally.summary())
        self.assertIn("1番の走力 70.0", text)
        self.assertIn("1番が走力の上位2人 50.0%", text)
        # 先発の能力が1人でも取れないチームは、順位の割合に数えない
        tally = BalanceTally(lambda cid: KINDS[cid[:3]], {}, RANKINGS)
        values.pop("FAKE-B-9")
        tally.add_match("LOC1", detail, coaches.get, ability_of=lambda school, player, cid: values.get(player))
        self.assertEqual(1.0, tally.summary()[2026]["lineup"]["all"]["leadoff_top2_speed"])

    def test_pitcher_shuffles_per_team_game_by_tendency_and_not_counted_as_substitutions(self):
        from types import SimpleNamespace

        tally = BalanceTally(lambda cid: KINDS[cid[:3]], {}, RANKINGS)
        detail = match(2026, "LOC1", "FAKE-A", "FAKE-B", 2, 1, 9)
        a, b = detail["team_participation"]
        a["changes"] = [dict(reason="pitcher_to_field"), dict(reason="pitcher_return"),
                        dict(reason="pinch_hitter")]
        b["changes"] = []
        coaches = {"FAKE-A": SimpleNamespace(pitcher_shuffle=90, substitutions=50),
                   "FAKE-B": SimpleNamespace(pitcher_shuffle=10, substitutions=50)}
        tally.add_match("LOC1", detail, coaches.get)
        row = tally.summary()[2026]
        self.assertEqual({"to_field": 0.5, "returns": 0.5, "team_games": 2}, row["pitcher_shuffle"]["all"])
        self.assertEqual({"to_field": 1.0, "returns": 1.0, "team_games": 1},
                         row["pitcher_shuffle"]["by_tendency"]["高"])
        self.assertEqual({"to_field": 0.0, "returns": 0.0, "team_games": 1},
                         row["pitcher_shuffle"]["by_tendency"]["低"])
        # 交代の数（代打・代走・守備固め）には入れない
        self.assertEqual(0.5, row["substitutions"]["by_tendency"]["中"]["substitutions"])
        self.assertIn("守備に残す 0.5", format_report("x", tally.summary()))

    def test_lineup_changes_from_the_previous_game_by_form_reliance(self):
        from types import SimpleNamespace

        tally = BalanceTally(lambda cid: KINDS[cid[:3]], {}, RANKINGS)
        coaches = {"FAKE-A": SimpleNamespace(form_reliance=90), "FAKE-B": SimpleNamespace(form_reliance=10)}

        def game(a_ids, b_ids):
            detail = match(2026, "LOC1", "FAKE-A", "FAKE-B", 2, 1, 9)
            for part, ids in zip(detail["team_participation"], (a_ids, b_ids)):
                part["starting_lineup"] = [dict(batting_order=n, player_id=pid, defensive_position="LF")
                                           for n, pid in enumerate(ids, start=1)]
            tally.add_match("LOC1", detail, coaches.get)

        first = [f"P{n}" for n in range(9)]
        game(first, first)
        # A は1人入れ替え、B は打順だけ入れ替え
        game(first[:8] + ["P9"], [first[1], first[0], *first[2:]])
        changes = tally.summary()[2026]["lineup_changes"]
        self.assertEqual({"members": 0.5, "order": 1.0, "teams": 2}, changes["all"])
        self.assertEqual({"members": 1.0, "order": 1.0, "teams": 1}, changes["by_tendency"]["高"])
        self.assertEqual({"members": 0.0, "order": 1.0, "teams": 1}, changes["by_tendency"]["低"])
        self.assertIn("先発の顔ぶれ 50.0%", format_report("x", tally.summary()))

    def test_union_member_abilities_come_from_their_own_school(self):
        from types import SimpleNamespace
        from game_core.roster_book import SCALARS
        from phase2_engine.balance_report import HandLookup

        def values(speed, power):
            row = [0] * len(SCALARS)
            row[SCALARS.index("speed")], row[SCALARS.index("power")] = speed, power
            return row

        rosters = {"FAKE-LEAD": [("FAKE-LEAD-1", 70, 40)], "FAKE-PART": [("FAKE-PART-4", 50, 85)]}
        players = {sid: [SimpleNamespace(player_id=pid, bats="L" if sid == "FAKE-PART" else "R",
                                         v=values(sp, pw)) for pid, sp, pw in rows]
                   for sid, rows in rosters.items()}

        def roster(year, sid):
            if year != 2026 or sid not in players:
                raise KeyError(sid)
            return SimpleNamespace(players=players[sid])

        book = SimpleNamespace(roster=roster, state=lambda p: SimpleNamespace(values=p.v))
        union = ("FAKE-LEAD", "FAKE-PART")
        # 構成校の名簿を先に読んでも、代表校から探しても同じ値になる
        for order in (union, union[::-1]):
            lookup = HandLookup()
            for sid in order:
                lookup.lookup(book, 2026, sid, "missing")
            self.assertEqual((50, 85), lookup.abilities(book, 2026, union, "FAKE-PART-4"))
            self.assertEqual((70, 40), lookup.abilities(book, 2026, union, "FAKE-LEAD-1"))
            # 左右別の打率に使う打つ側も、構成校の名簿から取れる
            self.assertEqual("L", lookup.side(book, 2026, union, "FAKE-PART-4"))
        self.assertIsNone(HandLookup().abilities(book, 2026, ("FAKE-LEAD",), "FAKE-PART-4"))
        self.assertIsNone(HandLookup().side(book, 2026, ("FAKE-LEAD",), "FAKE-PART-4"))

    def test_union_abilities_are_looked_up_per_school_year(self):
        from types import SimpleNamespace
        from game_core.roster_book import SCALARS
        from phase2_engine.balance_report import HandLookup

        player = SimpleNamespace(player_id="FAKE-A-1", bats="R")
        speed = {2026: 50, 2027: 70}

        def roster(year, sid):
            if year not in speed:
                raise KeyError(year)
            return SimpleNamespace(players=[player])

        def state(p, year=None):
            row = [0] * len(SCALARS)
            row[SCALARS.index("speed")] = speed[now[0]]
            return SimpleNamespace(values=row)

        now = [2026]
        book = SimpleNamespace(roster=roster, state=state)
        lookup = HandLookup()
        self.assertEqual(50, lookup.abilities(book, 2026, ("FAKE-A",), "FAKE-A-1")[0])
        # 次の年度は名簿を引き直す（前の年度の値を使い回さない）
        now[0] = 2027
        self.assertEqual(70, lookup.abilities(book, 2027, ("FAKE-A",), "FAKE-A-1")[0])
        self.assertEqual(50, lookup.abilities(book, 2026, ("FAKE-A",), "FAKE-A-1")[0])

    def test_lineup_depth_of_the_first_summer_game_by_rank_and_ownership(self):
        from phase2_engine.balance_report import LineupDepth

        tally = BalanceTally(lambda cid: KINDS[cid[:3]], {}, RANKINGS,
                             depth=LineupDepth({"B": 70, "C": 60}))
        # A：ミート・パワー両方C以上が7人（そのうち両方B以上2人）、弱い打者なし
        # B：両方C以上1人、片方でもB以上が8人、弱い打者1人
        values = {}
        for n in range(1, 10):
            values[f"FAKE-A-{n}"] = (72, 75, 60) if n <= 2 else (61, 60, 50) if n <= 7 else (58, 56, 40)
            values[f"FAKE-B-{n}"] = (80, 40, 70) if n <= 4 else (40, 80, 70) if n <= 8 else (65, 72, 60)
        values["FAKE-B-1"] = values["FAKE-B-2"] = (70, 50, 30)
        values["FAKE-B-3"] = (50, 54, 70)
        values["FAKE-B-4"] = (54, 70, 70)

        def game(cid, a, b):
            detail = match(2026, cid, a, b, 2, 1, 9)
            for part in detail["team_participation"]:
                sid = part["school_id"]
                part["starting_lineup"] = [dict(batting_order=n, player_id=f"{sid}-{n}", defensive_position="LF")
                                           for n in range(1, 10)]
            return detail

        def batting_of(school, players, cid):
            return {pid: values[pid] for pid in players if pid in values}

        groups = {"FAKE-A": ("S", "私立"), "FAKE-B": ("C", "公立")}
        tally.add_match("LOC1", game("LOC1", "FAKE-A", "FAKE-B"), batting_of=batting_of, group_of=groups.get)
        # 同じ大会の2試合目は数えない（各校の初戦だけ）
        values["FAKE-A-9"] = (90, 90, 90)
        tally.add_match("LOC1", game("LOC1", "FAKE-A", "FAKE-B"), batting_of=batting_of, group_of=groups.get)
        tally.add_match("KOS1", game("KOS1", "FAKE-A", "FAKE-C"), batting_of=batting_of, group_of=groups.get)
        depth = tally.summary()[2026]["lineup_depth"]
        local = depth["local"]
        self.assertEqual(2, local["all"]["lineups"])
        sa = local["SA"]["私立"]
        self.assertEqual(sa, local["SA"]["all"])
        self.assertEqual((7.0, 1.0, 1.0, 2.0), (sa["both_c_mean"], sa["both_c_7plus_share"],
                                                 sa["both_c_5plus_share"], sa["both_b_mean"]))
        self.assertEqual((0.0, 0.0, 1.0), (sa["either_b_all9_share"], sa["either_b_7plus_share"],
                                           sa["no_weak_share"]))
        self.assertEqual((51.33, 69.0), (sa["weakest_mean"], sa["strongest_mean"]))
        c = local["C"]["公立"]
        self.assertEqual((1, 0.0, 0.0, 1.0, 0.0), (c["both_c_mean"], c["both_c_7plus_share"],
                                                   c["either_b_all9_share"], c["either_b_7plus_share"],
                                                   c["no_weak_share"]))
        # 夏の甲子園は区分のない学校（FAKE-C は名簿がない）を除いて数え、2試合目の値（90）は使わない
        self.assertEqual(1, depth["koshien"]["all"]["lineups"])
        self.assertEqual(51.33, depth["koshien"]["all"]["weakest_mean"])
        self.assertNotIn("D", local)
        text = format_report("x", tally.summary())
        self.assertIn("夏の地方大会 私立S・A（1） 両方C以上 7.00人・7人以上 100.0%", text)

    def test_ability_table_moves_in_the_intended_direction(self):
        from phase2_engine.balance_report import ability_table

        table = ability_table()
        contact = table["打者 contact"]
        self.assertLess(contact[30]["average"], contact[50]["average"])
        self.assertLess(contact[50]["average"], contact[95]["average"])
        self.assertLess(table["打者 power"][30]["home_run"], table["打者 power"][95]["home_run"])
        self.assertGreater(table["投手 strikeout"][95]["strikeout"], table["投手 strikeout"][50]["strikeout"])
        self.assertLess(table["投手 control"][95]["walk"], table["投手 control"][30]["walk"])

    def test_ace_table_uses_one_pitcher_per_school_and_third_year_fielders(self):
        from dataclasses import replace
        from types import SimpleNamespace

        from phase2_engine.balance_report import _ace_matchups, _neutral_player, ace_ability_table

        neutral = _neutral_player()
        schools = {}
        for index, stuff in enumerate((50, 60, 70, 80)):
            school = f"FAKE-{index}"
            players = (
                replace(neutral, player_id=f"{school}-P1", school_id=school, stuff=stuff),
                replace(neutral, player_id=f"{school}-P2", school_id=school, stuff=30),
                replace(neutral, primary_position="1B", academic_year=3, contact=40 + index * 2),
                replace(neutral, primary_position="1B", academic_year=2, contact=90),
            )
            schools[school] = SimpleNamespace(players=players)
        book = SimpleNamespace(first_year=2026, school_ids=tuple(schools),
                               roster=lambda year, school: schools[school],
                               base_ability=lambda player: player)

        batter, samples = _ace_matchups(book)
        self.assertEqual(batter.contact, 43)
        self.assertEqual([60, 70], [player.stuff for player in samples["中央値"]])
        self.assertEqual([80], [player.stuff for player in samples["上位1%の境界"]])
        rates = ace_ability_table(batter, samples)
        self.assertLess(rates["上位1%の境界"]["average"], rates["中央値"]["average"])

    def test_batting_run_values_and_speed_gap(self):
        from phase2_engine.balance_report import ability_run_values, ability_table

        changes = ability_run_values()
        self.assertGreater(changes["打者 power"], 0.0)
        self.assertGreater(changes["投手 control"], changes["投手 stuff"])
        ratio = changes["打者 contact"] / changes["打者 power"]
        self.assertGreaterEqual(ratio, 1.5)
        self.assertLessEqual(ratio, 2.0)
        speed = ability_table()["打者 speed"]
        gap = speed[80]["average"] - speed[30]["average"]
        self.assertGreaterEqual(gap, 0.020)
        self.assertLessEqual(gap, 0.030)

    def test_walks_and_hit_by_pitch_stay_below_the_combined_cap(self):
        from dataclasses import replace

        from phase2_engine.balance_report import _ability_table_simulator, _neutral_player, ability_table

        sim = _ability_table_simulator()
        neutral = _neutral_player()
        batter = replace(neutral, plate_discipline=95)
        pitcher = replace(neutral, control=25)
        weights = sim._event_weights(batter, pitcher, 50)
        self.assertEqual(0.20, ability_table()["打者 plate_discipline"][95]["walk"])
        for outcome in (weights, sim._tactic_weights(weights, "two_strike"),
                        sim._tactic_weights(weights, "hit_and_run")):
            self.assertLessEqual((outcome["walk"] + outcome["hit_by_pitch"]) / sum(outcome.values()),
                                 0.20 + 1e-12)


class SituationCounterTests(unittest.TestCase):
    def test_strength_comparison_uses_the_same_rosters_and_winner_for_both_configs(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from phase2_engine.balance_report import SituationCounter

        old = Mock()
        current = Mock()
        def make_score(points):
            return SimpleNamespace(batting_strength=points)

        old.generate.side_effect = [make_score(points) for points in (50, 55, 55, 55)]
        current.generate.side_effect = [make_score(points) for points in (55, 50, 55, 50)]
        first = SimpleNamespace(school_id="FAKE-A", team_strength=make_score(51), lineup_abilities=("A",))
        second = SimpleNamespace(school_id="FAKE-B", team_strength=make_score(50), lineup_abilities=("B",))
        matchup = SimpleNamespace(reference_year=2026, team1=first, team2=second)
        with patch("game_core.team_strength.TeamStrengthGenerator", side_effect=(old, current)):
            counter = SituationCounter(lambda _: "local", overall_weights={"batting_strength": 1.0},
                                       reference_abilities=Path("old/config/abilities"))
        counter._add_strength_prediction(matchup, "FAKE-A")
        counter._add_strength_prediction(matchup, "FAKE-A")

        summary = counter.play_summary()[2026]["strength_prediction_comparison"]
        self.assertEqual({"games": 2, "predicted": 1, "reference_correct": 0, "correct": 1,
                          "reference_accuracy": 0.0, "accuracy": 1.0}, summary)
        self.assertEqual(old.generate.call_args_list, current.generate.call_args_list)

    def test_strength_predictions_use_pre_game_overall_and_exclude_ties(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from game_core.match_simulator import MatchSimulator
        from phase2_engine.balance_report import SituationCounter

        def side(school, points):
            return SimpleNamespace(school_id=school, team_strength=SimpleNamespace(batting_strength=points),
                                   player_abilities=(), registered_player_ids=None)

        fixtures = ((51, 50, "FAKE-A"), (50, 54, "FAKE-B"), (62, 50, "FAKE-B"),
                    (50, 50, "FAKE-A"), (58, 50, None))
        outcomes = [SimpleNamespace(events=(), winner_id=winner, pitcher_stats=()) for _, _, winner in fixtures]
        counter = SituationCounter(lambda _: "local", overall_weights={"batting_strength": 1.0})
        with patch.object(MatchSimulator, "simulate", side_effect=outcomes), counter.watching():
            sim = MatchSimulator()
            for a, b, _ in fixtures:
                sim.simulate(SimpleNamespace(reference_year=2026, competition_id="FAKE-CUP",
                                             team1=side("FAKE-A", a), team2=side("FAKE-B", b)))

        predictions = counter.play_summary()[2026]["strength_prediction"]
        self.assertEqual({"games": 5, "draws": 1, "equal_strength": 1, "predicted": 3,
                          "correct": 2, "accuracy": 2 / 3}, predictions["all"])
        self.assertEqual((1.0, 1.0, 0.0), tuple(predictions[band]["accuracy"] for band in ("0–2", "2–5", "10+")))
        self.assertIn("66.67%（2／3試合、総合力が同点 1、引分 1）",
                      format_report("x", {2026: {"strength_prediction": predictions}}))

    def test_counts_tactics_by_situation_and_restores_the_simulator(self):
        from game_core.match_simulator import MatchSimulator
        from phase2_engine.balance_report import SituationCounter
        import test_pitcher_run_accounting as accounting

        accounting.PitcherRunAccountingTests.setUpClass()
        fixture = accounting.PitcherRunAccountingTests()
        original = MatchSimulator._choose_tactic
        original_pitches = MatchSimulator._pitches
        original_field = MatchSimulator._field_ball
        counter = SituationCounter(lambda cid: "national_championship")
        with counter.watching():
            for number in range(3):
                MatchSimulator().simulate(fixture.match(number))
        self.assertIs(original, MatchSimulator._choose_tactic)
        summary = counter.summary()[2026]
        first = summary["all"]["無死一塁"]
        self.assertGreater(first["plate_appearances"], 0)
        self.assertTrue(0 <= first["bunt"] <= 1 and 0 <= first["hit_and_run"] <= 1)
        self.assertEqual(summary["all"], summary["koshien"])
        # 度胸の帯ごとの被打率も数え、包んだものは元に戻る
        self.assertIs(original_pitches, MatchSimulator._pitches)
        bands = counter.play_summary()[2026]["composure"]
        self.assertTrue(bands and all(0 <= v["average"] <= 1 for v in bands.values()))
        # 守備位置・守備の値の帯ごとの打球も数える（H2）
        self.assertIs(original_field, MatchSimulator._field_ball)
        fielding = counter.play_summary()[2026]["fielding"]
        self.assertEqual(fielding["all"]["balls"],
                         sum(v["balls"] for k, v in fielding.items() if k.startswith("pos:")))


if __name__ == "__main__":
    unittest.main()
