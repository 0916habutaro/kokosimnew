"""学校の評判の初期値（ゲーム開始時点。game_definition.md §10「初期の勢力図」）。

実際の甲子園の出場（``historical_data/koshien_entrants.csv``、1915年〜）・通算
（``koshien_records.csv``）と、直前の結果（2026年選抜・2025年夏・2025年秋）から
学校ごとに点を出す。最近の出場ほど重く（``recency_half_life_years`` 年で半分）。
選抜の21世紀枠の出場（``senbatsu_century_entrants.csv``）は推薦による枠なので点にしない。
夏の地方大会の全試合（``historical_data/summer_local_games.csv``、2021〜2025年）からは、
県の中の強さ（勝ち負けと点差のレーティング）と毎年の勝ち上がり（ベスト8・16など）を
足す。県内で決まる成績は、その県の近年の甲子園勝率に応じて重みを付ける。
最後に全校に小さな乱数。
2025年夏の地方大会に連合チームで出た学校・出なかった学校（``bottom_if_2025_summer``）は、
ほかの点にかかわらず全国の最も下にまとめて置く（その中は点の順）。
直近の夏の代表校には初期評判の下限（``recent_summer_floor``）を適用する。
重みは ``config/abilities/school_reputation_v1.json``。

評判の順位を、入部品質の学校成分（``school_intake_v1`` の ``program_component``）と
同じ平均・広がりの z に変える（``SchoolIntakeModel`` が使う）。学校の強さは選手から
計算する（ADR-001・006）。実際の記録は読むだけで、評判はゲームのデータ。
"""
from __future__ import annotations

import csv
from collections import defaultdict
from functools import lru_cache
from itertools import islice
import json
import math
from pathlib import Path
from statistics import NormalDist

from historical_results.summer_local import (
    finishes,
    participation,
    read_new_schools,
    read_union_members,
    winner_loser,
)
from phase2_engine.randomness import rng_for


CONFIG_NAME = "school_reputation_v1.json"
# 選抜の21世紀枠の出場校（出典付き）。推薦による枠なので初期評判の点にしない
CENTURY_ENTRANTS = "senbatsu_century_entrants.csv"
PRIOR_RESULTS = Path("initial_state") / "2026" / "prior_results.csv"


def _rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def summer_representatives(entrants: list[dict], first_year: int, last_year: int) -> set[str]:
    """指定期間に夏の甲子園へ出場した学校。"""
    return {
        row["school_id"] for row in entrants
        if row["school_id"] and row["kind"] == "summer" and row["status"] == "played"
        and first_year <= int(row["year"]) <= last_year
    }


def koshien_game_records(history: Path, first: int, last: int) -> dict[str, tuple[int, int]]:
    """都道府県 → (勝ち, 試合)。``koshien_games.csv`` の ``first``〜``last`` 年の夏・選抜の試合のうち、
    勝ち負けのついた県どうしの試合だけ（同じ県どうし・引き分け・不戦は数えない）。都道府県は当時の代表の県。"""
    wins: dict[str, int] = defaultdict(int)
    games: dict[str, int] = defaultdict(int)
    for row in _rows(Path(history) / "koshien_games.csv"):
        winner, loser = row["team1_prefecture_code"], row["team2_prefecture_code"]
        if row["result"] != "win" or winner == loser or not first <= int(row["year"]) <= last:
            continue
        wins[winner] += 1
        games[winner] += 1
        games[loser] += 1
    return {code: (wins[code], games[code]) for code in sorted(games)}


class SchoolReputation:
    """学校ID → 評判の点・入部品質の z・ランク。"""

    def __init__(self, root: str | Path):
        root = Path(root)
        self.config = json.loads(
            (root / "config" / "abilities" / CONFIG_NAME).read_text(encoding="utf-8")
        )
        intake = json.loads(
            (root / "config" / "abilities" / "school_intake_v1.json").read_text(encoding="utf-8")
        )
        program = intake["quality_model"]["program_component"]
        self._mean = float(program["mean"])
        self._stddev = float(program["stddev"])
        prefecture_of = {
            row["school_id"]: row["prefecture_code"]
            for row in _rows(root / "data" / "master" / "schools.csv")
        }
        self.school_ids = sorted(prefecture_of)
        win_rates = self._prefecture_win_rates(root / "historical_data")
        strength = self.config["prefecture_strength"]
        factors = {
            code: max(float(strength["min_factor"]), 1.0 + float(strength["scale"]) * (rate - 0.5))
            for code, rate in win_rates.items()
        }
        self._school_factors = {
            school_id: factors.get(code, 1.0) for school_id, code in prefecture_of.items()
        }
        self.base = self._base_points(root / "historical_data", root / "data")
        self.prefecture_offsets: dict[str, float] = {}
        self.local_ratings: dict[str, float] = {}
        # 連合チームのレーティングを当てた学校・地方大会の試合のない学校（県の下位の値）
        self.union_rated: set[str] = set()
        self.no_data: set[str] = set()
        self.local_finishes: dict[str, dict[int, int]] = {}
        self._add_summer_local(root / "historical_data", prefecture_of, win_rates)
        # 学校ID → 最も下に置く理由（"union" 連合チーム、"absent" 出なかった）
        self.bottom = self._bottom_schools(root)
        self._minimum_share = 0.0
        self._protected_schools: set[str] = set()
        if floor := self.config.get("recent_summer_floor"):
            year = int(self.config["reference_year"])
            self._minimum_share = float(dict(self.config["rank_labels"])[floor["rank"]])
            self._protected_schools = summer_representatives(
                _rows(root / "historical_data" / "koshien_entrants.csv"),
                year - int(floor["years"]), year - 1,
            ).intersection(self.school_ids)
        self._by_seed: dict[int | None, tuple[dict[str, float], dict[str, float]]] = {}

    def _decay(self, year: int) -> float:
        age = int(self.config["reference_year"]) - int(year)
        return 0.5 ** (max(0, age) / float(self.config["recency_half_life_years"]))

    def _base_points(self, history: Path, data: Path) -> dict[str, float]:
        config = self.config
        kind_points = config["appearance_points"]
        weighted_kinds = config["prefecture_strength"]["weighted_appearance_kinds"]
        recent = config["recent_points"]
        career = config["career"]
        points: dict[str, float] = defaultdict(float)
        counted: dict[tuple[str, str], int] = defaultdict(int)
        century = {
            (row["school_id"], int(row["year"]))
            for row in _rows(history / CENTURY_ENTRANTS) if row["school_id"]
        }
        for row in _rows(history / "koshien_entrants.csv"):
            school_id = row["school_id"]
            if not school_id or row["status"] == "withdrawn":
                continue
            year = int(row["year"])
            # 21世紀枠の出場は点にしないが、通算の「年ごとの出場にない分」で点が
            # 戻らないよう数には入れる
            counted[(school_id, row["kind"])] += 1
            if row["kind"] == "spring" and (school_id, year) in century:
                continue
            factor = self._school_factors.get(school_id, 1.0)
            appearance_factor = factor if row["kind"] in weighted_kinds else 1.0
            points[school_id] += float(kind_points[row["kind"]]) * self._decay(year) * appearance_factor
            if (row["kind"], year) == ("spring", 2026):
                points[school_id] += float(recent["senbatsu_2026"])
            elif (row["kind"], year) == ("summer", 2025):
                points[school_id] += float(recent["summer_2025"]) * factor
        for row in _rows(history / "koshien_records.csv"):
            school_id, kind = row["school_id"], row["kind"]
            last = int(row["last_appearance_year"] or config["reference_year"])
            # 年ごとの出場にない分（1959年以前・照合できなかった出場）
            uncounted = int(row["appearances"] or 0) - counted[(school_id, kind)]
            if uncounted > 0:
                year = last if counted[(school_id, kind)] == 0 else 1959
                points[school_id] += (
                    uncounted * float(career["uncounted_appearance_points"])
                    * float(kind_points[kind]) * self._decay(year)
                    * self._school_factors.get(school_id, 1.0)
                )
        for row in _rows(history / "autumn_regional_entrants_2025.csv"):
            if row["school_id"]:
                points[row["school_id"]] += float(recent["autumn_regional_2025"])
        for row in _rows(data / PRIOR_RESULTS):
            if (row["kind"] == "autumn_prefectural" and row["school_id"]
                    and row["achievement"] in ("champion", "runner_up", "best4", "best8")):
                school_id = row["school_id"]
                points[school_id] += float(
                    recent[f"autumn_prefectural_{row['achievement']}"]
                ) * self._school_factors.get(school_id, 1.0)
        return dict(points)

    def _bottom_schools(self, root: Path) -> dict[str, str]:
        """2025年夏の地方大会に連合チームで出た学校・出なかった学校。

        出なかった学校は、加盟校（``baseball_programs.csv``）のうち2025年の試合が単独でも
        連合チームでもない学校。そのあとにできた学校（``summer_local_new_schools.csv``）と、
        学校に結び付かない校名は数えない。"""
        kinds = set(self.config.get("bottom_if_2025_summer", []))
        history = root / "historical_data"
        games = _rows(history / "summer_local_games.csv")
        if not kinds or not games:
            return {}
        played = participation(games, read_union_members(history), 2025)
        out = {sid: kind for sid, kind in played.items() if kind in kinds}
        if "absent" in kinds:
            new = read_new_schools(history)
            for row in _rows(root / "data" / "master" / "baseball_programs.csv"):
                school_id = row["school_id"]
                if school_id not in played and school_id not in new:
                    out[school_id] = "absent"
        known = set(self.school_ids)
        return {sid: kind for sid, kind in out.items() if sid in known}

    def _add_summer_local(self, history: Path, prefecture_of: dict[str, str],
                          win_rate: dict[str, float]) -> None:
        """夏の地方大会の結果（県の中の強さと毎年の勝ち上がり）を点に足す。"""
        config = self.config.get("summer_local")
        games = _rows(history / "summer_local_games.csv")
        if not config or not games:
            return
        strength = self.config["prefecture_strength"]
        elo = config["elo"]
        initial = float(elo["initial"])
        # 県どうしの差：甲子園の勝率（直近の年。5割に寄せた値）が5割より高い県の学校ほど、レーティングを上げる
        self.prefecture_offsets = {
            code: float(strength["elo_offset_per_win_rate"]) * (rate - 0.5)
            for code, rate in win_rate.items()
        }
        quantile = float(config["no_data_rating_quantile"])
        # 連合チームは、単独で出た学校の県の下位（no_data_rating_quantile）から始める
        first = self._elo(games, elo)
        low = self._prefecture_low(
            {key: value for key, value in first.items() if ":" not in key}, prefecture_of, quantile,
        )
        self.local_ratings = self._school_ratings(
            games, self._elo(games, elo, low), read_union_members(history), prefecture_of, quantile,
        )
        points: dict[str, float] = defaultdict(float)
        for school_id, rating in self.local_ratings.items():
            offset = self.prefecture_offsets.get(prefecture_of.get(school_id, ""), 0.0)
            points[school_id] += (
                float(config["rating_points_per_400"]) * (rating - initial + offset) / 400.0
            )
        finish_points = {int(n): float(v) for n, v in config["finish_points"].items()}
        half_life = float(config["finish_half_life_years"])
        last_year = max(int(game["year"]) for game in games)
        school_of = {
            (game["tournament"], game[f"{side}_team"]): game[f"{side}_school_id"]
            for game in games for side in ("top", "bottom")
            if game[f"{side}_school_id"]
        }
        for (tournament, team), reached in finishes(games).items():
            school_id = school_of.get((tournament, team))
            if not school_id:
                continue
            year = int(tournament[:4])
            self.local_finishes.setdefault(school_id, {})[year] = reached
            points[school_id] += (
                finish_points.get(reached, 0.0) * self._school_factors.get(school_id, 1.0)
                * 0.5 ** ((last_year - year) / half_life)
            )
        for school_id, value in points.items():
            self.base[school_id] = self.base.get(school_id, 0.0) + value

    def _school_ratings(
        self,
        games: list[dict],
        ratings: dict[str, float],
        unions: list[dict],
        prefecture_of: dict[str, str],
        no_data_quantile: float,
    ) -> dict[str, float]:
        """学校ID → レーティング。単独で出ていない学校は、構成校として出た連合チームの
        レーティング（いちばん最近の年）。それでも試合のない学校は、県の中で下から
        ``no_data_quantile`` の位置の値（県の平均ではなく下位とみなす）。"""
        out = {key: value for key, value in ratings.items() if ":" not in key}
        last_year: dict[tuple[str, str], int] = {}
        for game in games:
            for side in ("top", "bottom"):
                key = (game["prefecture_code"], game[f"{side}_team"])
                last_year[key] = max(last_year.get(key, 0), int(game["year"]))
        from_union: dict[str, tuple[int, float]] = {}
        for row in unions:
            school_id = row["school_id"]
            team = f"{row['prefecture_code']}:{row['team_name']}"
            if not school_id or school_id in out or team not in ratings:
                continue
            year = last_year.get((row["prefecture_code"], row["team_name"]), 0)
            if school_id not in from_union or year > from_union[school_id][0]:
                from_union[school_id] = (year, ratings[team])
        out.update({school_id: rating for school_id, (_, rating) in from_union.items()})
        self.union_rated = set(from_union)
        low = self._prefecture_low(out, prefecture_of, no_data_quantile)
        self.no_data = {
            school_id for school_id in self.school_ids
            if school_id not in out and prefecture_of.get(school_id) in low
        }
        out.update({school_id: low[prefecture_of[school_id]] for school_id in self.no_data})
        return out

    @staticmethod
    def _prefecture_low(
        ratings: dict[str, float], prefecture_of: dict[str, str], quantile: float,
    ) -> dict[str, float]:
        """都道府県 → 県の中で下から ``quantile`` の位置のレーティング。"""
        by_prefecture: dict[str, list[float]] = defaultdict(list)
        for school_id, rating in ratings.items():
            by_prefecture[prefecture_of.get(school_id, "")].append(rating)
        return {
            code: sorted(values)[int(quantile * (len(values) - 1))]
            for code, values in by_prefecture.items()
        }

    def _prefecture_win_rates(self, history: Path) -> dict[str, float]:
        """都道府県 → 甲子園（春夏）の勝率（``koshien_games.csv`` の県どうしの試合、``years`` の年）。

        試合の少ない県のぶれを抑えるため5割に寄せる：(勝ち + k×0.5) / (試合 + k)（k は ``shrink_games``）。"""
        strength = self.config["prefecture_strength"]
        first, last = (int(y) for y in strength["years"])
        k = float(strength["shrink_games"])
        records = koshien_game_records(history, first, last)
        return {code: (wins + k * 0.5) / (games + k) for code, (wins, games) in records.items()}

    @staticmethod
    def _elo(
        games: list[dict], config: dict, union_start: dict[str, float] | None = None,
    ) -> dict[str, float]:
        """学校ID → 夏の地方大会のレーティング（県の中の強さ。最後の年度のあと）。

        日付の順に、勝ち負けと点差で更新する。年度が変わるたびに初期値へ
        ``year_carry`` の割合だけ戻し、最近の結果ほど重くする。連合チーム・照合できない
        学校は「都道府県コード:校名」で返す。連合チーム（校名に「・」）は ``union_start``
        （都道府県 → 初めの値）から始める。"""
        initial = float(config["initial"])
        k = float(config["k"])
        carry = float(config["year_carry"])
        ratings: dict[str, float] = {}
        year = None
        for game in sorted(games, key=lambda g: (g["game_date"], g["tournament"])):
            if game["result_type"] != "decided":
                continue
            if game["year"] != year:
                year = game["year"]
                ratings = {key: initial + carry * (r - initial) for key, r in ratings.items()}
            result = winner_loser(game)
            winner_side = game["winner"]
            loser_side = "bottom" if winner_side == "top" else "top"
            keys = [
                game[f"{side}_school_id"] or f"{game['prefecture_code']}:{team}"
                for side, team in ((winner_side, result[0]), (loser_side, result[1]))
            ]
            for key in keys:
                if key not in ratings:
                    code, _, team = key.partition(":")
                    ratings[key] = (
                        (union_start or {}).get(code, initial) if "・" in team else initial
                    )
            high, low = (ratings[key] for key in keys)
            expected = 1.0 / (1.0 + 10 ** ((low - high) / 400.0))
            margin = abs(int(game["top_score"]) - int(game["bottom_score"]))
            # 点差が大きいほど大きく動かす（格上が大差で勝っても動きすぎないように割る）
            multiplier = math.log(margin + 1) * 2.2 / ((high - low) * 0.001 + 2.2)
            change = k * multiplier * (1.0 - expected)
            ratings[keys[0]] = high + change
            ratings[keys[1]] = low - change
        return ratings

    def _for_seed(self, base_seed: int | None) -> tuple[dict[str, float], dict[str, float]]:
        if base_seed not in self._by_seed:
            scores = {school_id: self.base.get(school_id, 0.0) for school_id in self.school_ids}
            if base_seed is not None:
                noise = float(self.config["noise"]["max"])
                namespace = self.config["rng_namespace"]
                for school_id in scores:
                    scores[school_id] += rng_for(
                        base_seed, namespace.format(school_id=school_id),
                    ).uniform(0.0, noise)
            # 連合チーム・出なかった学校は最も下にまとめる（その中は点の順）
            order = sorted(scores, key=lambda school_id: (
                school_id not in self.bottom, scores[school_id], school_id,
            ))
            count = len(order)
            if self._protected_schools:
                limit = math.ceil(self._minimum_share * count - 0.5)
                # C未満の枠を対象外の学校で埋め、その上下で元の順位を保つ。
                unprotected = (sid for sid in order if sid not in self._protected_schools)
                below = set(islice(unprotected, limit))
                order.sort(key=lambda sid: sid not in below)
            # 順位（下から）の割合 → 正規分布の z
            share = {school_id: (index + 0.5) / count for index, school_id in enumerate(order)}
            self._by_seed[base_seed] = (scores, share)
        return self._by_seed[base_seed]

    def score(self, school_id: str, base_seed: int) -> float | None:
        return self._for_seed(base_seed)[0].get(school_id)

    def program_z(self, school_id: str, base_seed: int | None) -> float | None:
        """入部品質の学校成分。学校マスターにない学校は None。base_seed が None なら乱数加点前の順位を使う。"""
        share = self._for_seed(base_seed)[1].get(school_id)
        if share is None:
            return None
        return self._mean + self._stddev * NormalDist().inv_cdf(share)

    def rank(self, school_id: str, base_seed: int | None) -> str:
        """評判のランク（S〜E）。None は比較用の乱数加点前のランク。"""
        share = self._for_seed(base_seed)[1].get(school_id)
        if share is None:
            return ""
        return next(
            label for label, minimum in self.config["rank_labels"] if share >= float(minimum)
        )


@lru_cache(maxsize=4)
def reputation_for(root: str) -> SchoolReputation:
    return SchoolReputation(root)
