from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
import math
from datetime import date
from pathlib import Path
from statistics import NormalDist
from typing import Iterable, Iterator, Mapping, Sequence

from phase2_engine.randomness import gauss_for, rng_for, uniform_for
from phase2_engine.repository import DataRepository

from .abilities import (
    BATTER_ABILITIES,
    CATCHER_ABILITIES,
    PITCHER_ABILITIES,
    FASTBALL,
    PitchAbility,
    PlayerAbilityGenerator,
    PlayerAbilitySnapshot,
    pitch_mix_model,
    validate_ability_snapshot,
)
from .ability_config import ConfigDocument, load_ability_growth_groups, load_and_validate_ability_configs
from .players import Player, PlayerRosterGenerator
from .school_reputation import reputation_for


@dataclass(frozen=True)
class SchoolIntakeProfile:
    school_id: str
    entry_year: int
    generation_seed: int
    intake_config_id: str
    intake_config_revision: int
    intake_config_sha256: str
    program_quality_z: float
    cohort_quality_z: float
    intake_quality_z: float
    coach_id: str | None = None
    coach_reputation: int | None = None
    coach_quality_z: float = 0.0
    # 私立の上乗せ（quality_model.private_component。評判の順位でなだらかに）
    private_quality_z: float = 0.0
    # 甲子園の実績のある公立の上乗せ（quality_model.public_component。直近の出場回数で）
    public_quality_z: float = 0.0
    # 県の強さの項（quality_model.prefecture_component。入学年度の県の強さで、評判の上位校だけに）
    prefecture_quality_z: float = 0.0
    # 評判の順位による調整（quality_model.rank_component。中位を下げ上位を上げる）
    rank_quality_z: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class IntakeAdjustedPlayerAbilitySnapshot(PlayerAbilitySnapshot):
    intake_config_id: str
    intake_config_revision: int
    intake_config_sha256: str
    intake_program_quality_z: float
    intake_cohort_quality_z: float
    intake_quality_z: float
    intake_coach_id: str | None = None
    intake_coach_reputation: int | None = None
    intake_coach_quality_z: float = 0.0
    # 選手ごとの素質・有望な新入生か・型（talent_model・player_types）
    intake_talent: float = 0.0
    intake_prospect: bool = False
    batter_type: str | None = None
    pitcher_type: str | None = None
    # 入学時の頭打ち（entry_soft_cap）で抑えた点（能力ID, 点）。成長で取り戻す（player_growth_v1）
    intake_deferred: tuple = ()


def _clamp_round(value: float, low: int, high: int) -> int:
    return min(high, max(low, int(round(value))))


def soft_cap(value: float, knee: float, cap: float, rate: float = 1.0) -> float:
    """``knee`` までは変えず、それより上は ``cap`` に向かって緩やかに頭打ちにする
    （単調なので順番は変わらない。``knee`` での傾きは ``rate``）。"""
    if value <= knee:
        return value
    room = cap - knee
    return knee + room * (1.0 - math.exp(-(value - knee) * rate / room))


def interpolate(points, x: float) -> float:
    """[[x, y], …]（x の小さい順）の点の間を直線でつなぐ。範囲の外は端の値。"""
    points = [(float(a), float(b)) for a, b in points]
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


_HISTORICAL_KOSHIEN: dict[str, dict[str, tuple[int, ...]]] = {}


def historical_koshien(root) -> dict[str, tuple[int, ...]]:
    """学校 → ゲームより前の甲子園（夏・選抜）の出場の年度（夏はその年、選抜は前の年度）。
    選出後の辞退と21世紀枠の選抜は数えない（``koshien_entrants.csv``・``senbatsu_century_entrants.csv``）。"""
    import csv

    key = str(root)
    if key not in _HISTORICAL_KOSHIEN:
        history = Path(root) / "historical_data"

        def rows(name):
            path = history / name
            if not path.is_file():
                return []
            with path.open(encoding="utf-8-sig", newline="") as handle:
                return list(csv.DictReader(handle))

        century = {(row["school_id"], int(row["year"])) for row in rows("senbatsu_century_entrants.csv")
                   if row["school_id"]}
        out: dict[str, list[int]] = {}
        for row in rows("koshien_entrants.csv"):
            school, year = row["school_id"], int(row["year"])
            if not school or row["status"] == "withdrawn" or row["kind"] not in ("summer", "spring"):
                continue
            if row["kind"] == "spring":
                if (school, year) in century:
                    continue
                year -= 1
            out.setdefault(school, []).append(year)
        _HISTORICAL_KOSHIEN[key] = {school: tuple(sorted(years)) for school, years in out.items()}
    return _HISTORICAL_KOSHIEN[key]


def _clamp_float(value: float, low: float, high: float) -> float:
    return min(high, max(low, float(value)))


class SchoolIntakeModel:
    def __init__(self, config_dir: str | Path = "config/abilities"):
        self.configs = load_and_validate_ability_configs(config_dir)
        self.config = self.configs["school_intake_v1"]
        self.params = self.config.payload
        # 学校成分は学校の評判から（game_core/school_reputation.py）。リポジトリ
        # （config・data・historical_data のある所）は config/abilities の2つ上
        self._root = Path(config_dir).resolve().parent.parent
        self.reputation = None
        self.coaches = None
        # 学校 → 設置者（名簿の持ち主が DataRepository.ownership_type を渡す。ゲーム内の編集も反映）。
        # 渡されなければ学校マスターの設置者
        self.ownership = None
        self._master_ownership: dict[str, str] | None = None
        self._master_prefecture: dict[str, str] | None = None
        self._initial_prefecture_rates: dict[str, float] | None = None
        self._prefecture_centers: dict[tuple, float] = {}
        self._public_types: frozenset[str] | None = None

    @staticmethod
    def _config_fields(
        document: ConfigDocument,
    ) -> tuple[str, int, str]:
        return (
            document.config_id,
            document.revision,
            document.canonical_sha256,
        )

    def profile(
        self,
        *,
        school_id: str,
        entry_year: int,
        base_seed: int,
    ) -> SchoolIntakeProfile:
        quality = self.params["quality_model"]
        program = quality["program_component"]
        cohort = quality["cohort_component"]
        namespaces = self.params["rng_namespace_policy"]

        program_namespace = namespaces["program"].format(
            school_id=school_id,
        )
        cohort_namespace = namespaces["cohort"].format(
            school_id=school_id,
            entry_year=entry_year,
        )
        program_z = None
        if program.get("source") == "reputation":
            program_z = (
                self.reputation.program_z(school_id, entry_year)
                if self.reputation is not None
                else reputation_for(str(self._root)).program_z(school_id, base_seed)
            )
        if program_z is None:
            # 評判のない学校（学校マスターにない架空の学校など）は乱数
            program_z = gauss_for(base_seed, program_namespace,
                                  float(program["mean"]), float(program["stddev"]))
        # 学校・入学年度ごとに1つの値（乱数の生成器はつくらない）
        cohort_z = gauss_for(base_seed, cohort_namespace,
                             float(cohort["mean"]), float(cohort["stddev"]))
        if tail := cohort.get("public_upper_tail"):
            threshold = float(tail["threshold_z"])
            if cohort_z > threshold and self._ownership_of(school_id) in self._load_public_types():
                cohort_z = threshold + (cohort_z - threshold) * float(tail["excess_weight"])
        combined = (
            program_z * float(program["weight"])
            + cohort_z * float(cohort["weight"])
        )
        coach_id, coach_reputation, coach_z = (
            self.coaches.intake_for(school_id, entry_year)
            if self.coaches is not None else (None, None, 0.0)
        )
        combined += coach_z
        private_z = self.private_z(school_id, program_z)
        public_z = self.public_z(school_id, entry_year)
        prefecture_z = self.prefecture_z(school_id, entry_year, program_z)
        rank_z = self.rank_z(program_z)
        combined += private_z + public_z + prefecture_z + rank_z
        clip = quality["combined_clip"]
        combined = _clamp_float(
            combined,
            float(clip["min"]),
            float(clip["max"]),
        )

        config_id, revision, config_sha = self._config_fields(self.config)
        return SchoolIntakeProfile(
            school_id=school_id,
            entry_year=entry_year,
            generation_seed=base_seed,
            intake_config_id=config_id,
            intake_config_revision=revision,
            intake_config_sha256=config_sha,
            program_quality_z=round(program_z, 6),
            cohort_quality_z=round(cohort_z, 6),
            intake_quality_z=round(combined, 6),
            coach_id=coach_id,
            coach_reputation=coach_reputation,
            coach_quality_z=coach_z,
            private_quality_z=private_z,
            public_quality_z=public_z,
            prefecture_quality_z=prefecture_z,
            rank_quality_z=rank_z,
        )


    def _ownership_of(self, school_id: str) -> str:
        if self.ownership is not None:
            return self.ownership(school_id) or ""
        if self._master_ownership is None:
            import csv

            path = self._root / "data" / "master" / "schools.csv"
            rows = csv.DictReader(path.open(encoding="utf-8-sig", newline="")) if path.is_file() else ()
            self._master_ownership = {row["school_id"]: row["ownership_type"] for row in rows}
        return self._master_ownership.get(school_id, "")

    def _prefecture_of(self, school_id: str) -> str:
        if self._master_prefecture is None:
            import csv

            path = self._root / "data" / "master" / "schools.csv"
            rows = csv.DictReader(path.open(encoding="utf-8-sig", newline="")) if path.is_file() else ()
            self._master_prefecture = {row["school_id"]: row["prefecture_code"] for row in rows}
        return self._master_prefecture.get(school_id, "")

    def _prefecture_rate(self, code: str, entry_year: int) -> float:
        if hasattr(self.reputation, "prefecture_intake_rate"):
            return self.reputation.prefecture_intake_rate(code, entry_year)
        if self._initial_prefecture_rates is None:
            from .annual_reputation import initial_prefecture_rates

            self._initial_prefecture_rates = initial_prefecture_rates(self._root)
        return self._initial_prefecture_rates.get(code, 0.5)

    def _prefecture_center(self, entry_year: int) -> float:
        """その年度の全校（評判を持つ学校。学校数の重み）の県の強さの平均。"""
        values = getattr(self.reputation, "values", None)
        school_ids = (tuple(values) if isinstance(values, dict)
                      else tuple(reputation_for(str(self._root)).school_ids))
        key = (id(self.reputation), len(school_ids),
               max(int(getattr(self.reputation, "first_year", 0) or 0), entry_year))
        cached = self._prefecture_centers.get(key)
        if cached is None:
            rates = [self._prefecture_rate(code, entry_year)
                     for code in (self._prefecture_of(sid) for sid in school_ids) if code]
            cached = sum(rates) / len(rates) if rates else 0.5
            self._prefecture_centers[key] = cached
        return cached

    def prefecture_z(self, school_id: str, entry_year: int, program_z: float) -> float:
        """県の強さの入部品質の項（``quality_model.prefecture_component``）。

        ``z_per_win_rate`` ×（県の強さ − 全校の平均）× ``weight_by_share``。県の強さはゲームの中で更新される値
        （``AnnualReputation.prefecture_intake_rate``。入学年度の4月の値）。評判を持たないときは開始時の値。
        平均は全校（学校数の重み）の県の強さ（学校の多い県が強くても全国を底上げしない）。
        ``weight_by_share`` は全国の評判の順位（下からの割合）ごとの重み。県の強さは甲子園に出た学校の
        勝率なので、上位の学校だけに効かせ、県の中位・下位の学校は動かさない。
        強い県には良い選手が集まり、弱い県でも甲子園で勝てば県の強さが上がって集まりやすくなる。"""
        rule = self.params["quality_model"].get("prefecture_component")
        if not rule:
            return 0.0
        code = self._prefecture_of(school_id)
        if not code:
            return 0.0
        rate = self._prefecture_rate(code, entry_year)
        weight = interpolate(rule["weight_by_share"], self._program_share(program_z))
        return float(rule["z_per_win_rate"]) * (rate - self._prefecture_center(entry_year)) * weight

    def _program_share(self, program_z: float) -> float:
        """全校の中の評判の順位（下からの割合）。学校成分 z は順位の正規変換なので z から戻す。"""
        program = self.params["quality_model"]["program_component"]
        return NormalDist(float(program["mean"]), float(program["stddev"])).cdf(program_z)

    def rank_z(self, program_z: float) -> float:
        """評判の順位による入部品質の調整（``quality_model.rank_component``）。

        全校の中の評判の順位（下からの割合）で、``z_by_share`` の点の間を直線でつないだ値。
        学校成分は順位の正規変換なので、強豪と県の2番手以下の差が実際より小さい。中位を下げ上位を上げて差を付ける。"""
        rule = self.params["quality_model"].get("rank_component")
        return interpolate(rule["z_by_share"], self._program_share(program_z)) if rule else 0.0

    def _load_public_types(self) -> frozenset[str]:
        if self._public_types is None:
            import json

            selection = json.loads((self._root / "config" / "selection" / "senbatsu_selection_v1.json")
                                   .read_text(encoding="utf-8"))
            self._public_types = frozenset(selection["century"]["public_ownership_types"])
        return self._public_types

    def koshien_count(self, school_id: str, entry_year: int, years: int) -> int:
        """入学年度の前の ``years`` 年度（年度は大会を持つシーズンの年度。選抜は前の年度）の、
        甲子園（夏・選抜）の出場回数。21世紀枠の選抜は数えない。

        ゲームの最初の年度より前は実際の記録（``historical_data``）、そのあとはゲームの記録
        （``AnnualReputation.koshien``）で数える。"""
        first = getattr(self.reputation, "first_year", None) or 2026
        game = getattr(self.reputation, "koshien", None) or {}
        low = entry_year - years
        return (sum(low <= year < min(entry_year, first) for year in historical_koshien(self._root).get(school_id, ()))
                + sum(low <= year < entry_year for year in game.get(school_id, ())))

    def public_z(self, school_id: str, entry_year: int) -> float:
        """甲子園の実績のある公立の入部品質の上乗せ（``quality_model.public_component``）。

        公立（``senbatsu_selection_v1`` の ``public_ownership_types``）だけ。直近の出場回数
        （``koshien_count``）で ``z_by_appearances`` の点の間を直線でつないだ値。出場がなければ0。
        ``game_entrants_only`` なら、ゲームの最初の年度より前に入学した部員には付けない。"""
        rule = self.params["quality_model"].get("public_component")
        if not rule or self._ownership_of(school_id) not in self._load_public_types():
            return 0.0
        # game_entrants_only：ゲームを始めた年度より前に入学した部員（開始時の2・3年生）には付けない
        first = getattr(self.reputation, "first_year", None) or 2026
        if rule.get("game_entrants_only") and entry_year < first:
            return 0.0
        count = self.koshien_count(school_id, entry_year, int(rule["recent_years"]))
        return interpolate(rule["z_by_appearances"], count) if count else 0.0

    def private_z(self, school_id: str, program_z: float) -> float:
        """私立の入部品質の上乗せ（``quality_model.private_component``）。

        公立（21世紀枠の設定 ``senbatsu_selection_v1`` の ``public_ownership_types``）でも国立などでもない
        私立（設置者 ``private``）だけ。全校の中の評判の順位（下からの割合）で、``z_by_share`` の
        点の間を直線でつないだ値（なだらかに変わる）。"""
        rule = self.params["quality_model"].get("private_component")
        if not rule:
            return 0.0
        ownership = self._ownership_of(school_id)
        if ownership != "private" or ownership in self._load_public_types():
            return 0.0
        return interpolate(rule["z_by_share"], self._program_share(program_z))

@dataclass(frozen=True)
class PlayerTalent:
    """選手ごとの素質と型（入学のときに決まる。§3.1）。"""

    talent: float
    prospect: bool
    batter_type: str
    pitcher_type: str | None
    # ``non_prospect_upper`` の能力（打撃）に使う素質。学校・年度の分を抑えたもの（なければ talent）
    capped: float | None = None


def poisson(rng, mean: float) -> int:
    """平均 ``mean`` の Poisson 乱数（小さい平均だけを使う）。"""
    if mean <= 0:
        return 0
    limit = math.exp(-mean)
    count, product = 0, rng.random()
    while product > limit:
        count += 1
        product *= rng.random()
    return count


def _pick_type(types: dict, roll: float) -> str:
    names = list(types)
    for name in names:
        share = float(types[name]["share"])
        if roll < share:
            return name
        roll -= share
    return names[-1]


class SchoolAwarePlayerAbilityGenerator:
    def __init__(self, config_dir: str | Path = "config/abilities"):
        self.config_dir = Path(config_dir)
        self.base_generator = PlayerAbilityGenerator(self.config_dir)
        self.intake_model = SchoolIntakeModel(self.config_dir)
        self.params = self.intake_model.params
        self.max_pitches = self.base_generator.max_pitches
        self.growth_group_of = {
            name: group for group, names in load_ability_growth_groups(self.config_dir).items()
            for name in names
        }
        # セーブに入った名簿（game_core/roster_book.py）。つなぐと能力をつくらずに
        # 名簿に保存された現在の能力を使う
        self.source = None

    def _soft_cap(self, value: float, kind: str) -> float:
        """入学時の能力の上の方を頭打ちにする（``upper_soft_cap``）。"""
        caps = self.params.get("upper_soft_cap")
        if not caps:
            return value
        rule = caps.get("fielder", caps["scalar"]) if kind == "fielder" else caps[kind]
        return soft_cap(
            value, float(rule["knee"]), float(rule["cap"]), float(rule.get("rate", 1.0)),
        )

    def _entry_rule(self, ability_id: str) -> dict:
        rules = self.params.get("entry_soft_cap", {})
        group = self.growth_group_of[ability_id]
        return rules.get("overrides", {}).get(ability_id, rules.get(group, {}))

    # ---- 素質 ----

    def _namespace(self, key: str, *, school_id: str, entry_year: int, roster_no: int = 0) -> str:
        return self.params["rng_namespace_policy"][key].format(
            school_id=school_id, entry_year=entry_year, roster_no=roster_no,
        )

    def prospect_mean(self, profile: SchoolIntakeProfile) -> float:
        rule = self.params["talent_model"]["prospects"]
        return min(
            float(rule["max_mean"]),
            float(rule["base_mean"]) * math.exp(float(rule["per_z"]) * profile.intake_quality_z),
        )

    def prospect_count(self, profile: SchoolIntakeProfile, base_seed: int) -> int:
        """その学校・年度の旧方式の抽選人数。全国プールの供給数にも使う。"""
        rng = rng_for(base_seed, self._namespace(
            "prospects", school_id=profile.school_id, entry_year=profile.entry_year,
        ))
        return poisson(rng, self.prospect_mean(profile))

    def prospect_slots(self, profile: SchoolIntakeProfile, cohort: Iterable[int],
                       base_seed: int, count: int) -> list[int]:
        if not count:
            return []
        return sorted(cohort, key=lambda roster_no: (
            uniform_for(base_seed, self._namespace(
                "priority", school_id=profile.school_id, entry_year=profile.entry_year,
                roster_no=roster_no,
            )),
            roster_no,
        ))[:count]

    def allocate_prospect_pool(
        self, entry_year: int, cohorts: Mapping[str, tuple[SchoolIntakeProfile, Sequence[int]]], base_seed: int,
    ) -> dict[str, dict[int, int]]:
        """同じ年の学校・部員番号へ候補番号を割り当てる。候補IDは (種, 入学年, 候補番号)。"""
        schools = sorted(cohorts)
        capacities = [len(cohorts[school][1]) for school in schools]
        rule = self.params["talent_model"]["prospects"]
        alpha = float(rule["pool_alpha"])
        leaves = 1 << (max(1, len(schools)) - 1).bit_length()
        weights = [0.0] * (2 * leaves)
        supply = 0
        for i, school in enumerate(schools):
            profile, slots = cohorts[school]
            capacity = capacities[i]
            supply += min(self.prospect_count(profile, base_seed), capacity)
            # E[min(P, N)] = Pr(P >= 1) + … + Pr(P >= N)。
            mean = self.prospect_mean(profile)
            mass = math.exp(-mean)
            tail = -math.expm1(-mean)
            expected = 0.0
            for k in range(1, capacity + 1):
                expected += tail
                mass *= mean / k
                tail = max(0.0, tail - mass)
            weights[leaves + i] = expected * math.exp(alpha * profile.intake_quality_z)
        for node in range(leaves - 1, 0, -1):
            weights[node] = weights[2 * node] + weights[2 * node + 1]

        allocated: dict[str, list[int]] = {}
        namespace = self.params["rng_namespace_policy"]["pool"]
        for candidate in range(supply):
            if weights[1] <= 0:
                raise ValueError(f"{entry_year}: no open prospect slots")
            draw = uniform_for(base_seed, namespace.format(entry_year=entry_year, candidate_index=candidate))
            ticket = min(draw * weights[1], math.nextafter(weights[1], 0.0))
            node = 1
            while node < leaves:
                node *= 2
                if ticket >= weights[node]:
                    ticket = min(ticket - weights[node], math.nextafter(weights[node + 1], 0.0))
                    node += 1
            school_index = node - leaves
            allocated.setdefault(schools[school_index], []).append(candidate)
            capacities[school_index] -= 1
            if capacities[school_index] == 0:
                # 満員校の葉だけを消し、根までの重みを更新する。
                weights[node] = 0.0
                while node > 1:
                    node //= 2
                    weights[node] = weights[2 * node] + weights[2 * node + 1]
        result = {}
        for school, candidates in allocated.items():
            profile, cohort = cohorts[school]
            slots = self.prospect_slots(profile, cohort, base_seed, len(candidates))
            result[school] = dict(zip(slots, candidates, strict=True))
        return result

    def prospects(
        self, profile: SchoolIntakeProfile, cohort: Iterable[int], base_seed: int,
    ) -> set[int]:
        """有望な新入生の部員番号：人数を引き、その年の新入生のうち選手ごとの順番の
        小さい順に割り当てる（部員の人数が変わっても1人あたりの確率にならない）。

        学校・入学年度・学年の顔ぶれごとに1回だけ決める（学年の全員で同じ答え）。"""
        cohort = tuple(cohort)
        memo = self.__dict__.setdefault("_prospects_memo", {})
        key = (base_seed, profile.school_id, profile.entry_year, profile.intake_quality_z, cohort)
        held = memo.get(key)
        if held is not None:
            return set(held)
        count = self.prospect_count(profile, base_seed)
        chosen = frozenset(self.prospect_slots(profile, cohort, base_seed, count))
        if len(memo) >= 4096:
            memo.clear()
        memo[key] = chosen
        return set(chosen)

    def school_part(self, quality_z: float, *, prospect: bool, pitcher: bool) -> float:
        """``non_prospect_upper`` の能力に使う、素質のうち学校・年度の分（入部品質 z × school_weight）。
        有望な新入生でない部員は knee_z を超えた分を weight 倍にする（強豪校の打線の強さを上の選手の層で出す）。"""
        model = self.params["talent_model"]
        z = float(quality_z)
        upper = model.get("non_prospect_upper")
        if upper and not prospect and not (pitcher and upper.get("fielders_only")):
            knee = float(upper["knee_z"])
            if z > knee:
                z = knee + float(upper["weight"]) * (z - knee)
        return z * float(model["school_weight"])

    def capped_abilities(self) -> frozenset[str] | None:
        """学校・年度の分を抑えた素質を使う能力（None なら抑えない）。"""
        upper = self.params["talent_model"].get("non_prospect_upper")
        return frozenset(upper["abilities"]) if upper else None

    def talent(
        self, player: Player, profile: SchoolIntakeProfile, base_seed: int,
        *, prospect: bool, rng=None,
    ) -> PlayerTalent:
        model = self.params["talent_model"]
        rng = rng or self.player_rng(player, base_seed)
        personal_stddev = model["player_stddev"]
        if player.primary_position != "P":
            personal_stddev = model.get("fielder_stddev", personal_stddev)
        school = profile.intake_quality_z * float(model["school_weight"])
        value = school + rng.gauss(0.0, float(personal_stddev))
        bonus = rng.gauss(
            float(model["prospects"]["bonus_mean"]), float(model["prospects"]["bonus_stddev"]),
        )
        if prospect:
            value += max(0.0, bonus)
        capped = value - school + self.school_part(
            profile.intake_quality_z, prospect=prospect, pitcher=player.primary_position == "P")
        if prospect and (upper := model.get("non_prospect_upper")):
            capped += float(upper.get("prospect_batting_bonus", 0.0))
        clip = model["clip"]
        value = _clamp_float(value, float(clip["min"]), float(clip["max"]))
        capped = _clamp_float(capped, float(clip["min"]), float(clip["max"]))
        types = self.params["player_types"]
        batter_type = _pick_type(types["batter"], rng.random())
        pitcher_roll = rng.random()
        pitcher_type = (
            _pick_type(types["pitcher"], pitcher_roll)
            if player.primary_position == "P" else None
        )
        return PlayerTalent(round(value, 6), prospect, batter_type, pitcher_type, round(capped, 6))

    def platoon_trait(self, player: Player, rng) -> str | None:
        """一部の選手だけの左右の得意・不得意（野手は対左投手、投手は対左打者）。
        ``rng`` は選手ごとの乱数（能力のあとに引く）。"""
        shares = self.params["platoon_traits"]["pitcher" if player.primary_position == "P" else "batter"]
        roll = rng.random()
        for trait in ("vs_left_good", "vs_left_bad"):
            if roll < float(shares[trait]):
                return trait
            roll -= float(shares[trait])
        return None

    def player_rng(self, player: Player, base_seed: int):
        """選手ごとの乱数（1人に1個）。守備位置の適性・球種 → 素質 → 能力 → 左右の特性の順に
        引き、名簿では続けて成長の型・開始前の成長に使う（roster_book.py）。"""
        return rng_for(base_seed, self._namespace(
            "player", school_id=player.school_id, entry_year=player.entry_year,
            roster_no=player.roster_no,
        ))

    def _shape(self, talent: PlayerTalent, ability_id: str) -> tuple[float, float, float]:
        """(素質の倍率, 型の点, 能力ごとの乱数の広がりの倍率)。"""
        load, tilt, noise_scale = 1.0, 0.0, 1.0
        types = self.params["player_types"]
        for group, name in (("batter", talent.batter_type), ("pitcher", talent.pitcher_type)):
            if name is None:
                continue
            rule = types[group][name]
            load *= float(rule["load"].get(ability_id, 1.0))
            tilt += float(rule["tilt"].get(ability_id, 0.0))
            noise_scale *= float(rule.get("noise_scale", {}).get(ability_id, 1.0))
        return load, tilt, noise_scale

    # ---- 能力 ----

    def _adjust_snapshot(
        self,
        *,
        base: PlayerAbilitySnapshot,
        player: Player,
        profile: SchoolIntakeProfile,
        cohort: Iterable[int] | None = None,
        is_prospect: bool | None = None,
        rng=None,
    ) -> IntakeAdjustedPlayerAbilitySnapshot:
        """入学（1年の4月）の能力：平均 ＋ 素質 × 重み × 型の倍率 ＋ 型の点 ＋ 乱数。

        能力ごとの乱数は選手ごとの乱数（入学年度・学校・部員番号）から決まった順に引く。
        守備位置の並び・球種は ``base``（基準の生成。同じ乱数の先に引いたもの）のものを使う。"""
        if is_prospect is None:
            slots = cohort if cohort is not None else (player.roster_no,)
            is_prospect = player.roster_no in self.prospects(profile, slots, profile.generation_seed)
        rng = rng if rng is not None else self.player_rng(player, base_seed=profile.generation_seed)
        talent = self.talent(
            player, profile, profile.generation_seed,
            prospect=is_prospect,
            rng=rng,
        )
        generation = self.base_generator.params
        per_talent = self.params["ability_per_talent"]
        payload = {
            field.name: getattr(base, field.name)
            for field in fields(PlayerAbilitySnapshot)
        }

        deferred: dict[str, int] = {}
        scalar_kind = "scalar" if player.primary_position == "P" else "fielder"
        capped_ids = self.capped_abilities() or frozenset()
        pitcher_type = self.params["player_types"]["pitcher"].get(talent.pitcher_type, {})
        lower_caps = pitcher_type.get("lower_soft_cap", {})

        def value(ability_id: str, params: dict, weight: float, kind: str = "scalar",
                  low: int = 1, high: int = 100, defer: bool = False) -> int:
            noise = rng.gauss(0.0, 1.0)
            defaults = generation["scalar_defaults"]
            load, tilt, noise_scale = self._shape(talent, ability_id)
            base_talent = talent.capped if ability_id in capped_ids and talent.capped is not None else talent.talent
            raw = (
                float(params.get("mean", defaults["mean"]))
                + weight * load * base_talent + tilt
                + float(params.get("stddev", defaults["stddev"])) * noise_scale * noise
            )
            if lower := lower_caps.get(ability_id):
                raw = -soft_cap(-raw, -float(lower["knee"]), -float(lower["floor"]))
            capped = self._soft_cap(raw, scalar_kind if kind == "scalar" else kind)
            full = _clamp_round(capped, low, high)
            rule = self._entry_rule(ability_id)
            if not rule:
                return full
            limited = soft_cap(capped, float(rule["knee"]), float(rule["cap"]), float(rule.get("rate", 1.0)))
            entry = min(full, _clamp_round(limited, low, high))
            held = round((full - entry) * float(rule.get("recover_fraction", 0)))
            if defer and held:
                deferred[ability_id] = held
            return entry

        for ability_id in BATTER_ABILITIES:
            payload[ability_id] = value(
                ability_id, generation["batter_abilities"][ability_id],
                float(per_talent["batter"][ability_id]), defer=True,
            )
        for ability_id in CATCHER_ABILITIES:
            drawn = value(
                ability_id, generation["catcher_only_abilities"][ability_id],
                float(per_talent["catcher"][ability_id]), defer=player.primary_position == "C",
            )
            payload[ability_id] = drawn if player.primary_position == "C" else None
        for ability_id in PITCHER_ABILITIES:
            velocity = ability_id == "velocity_kmh"
            params = generation["pitcher_abilities"][ability_id]
            drawn = value(
                ability_id, params, float(per_talent["pitcher"][ability_id]),
                kind="velocity_kmh" if velocity else "scalar",
                low=int(params.get("min", 1)), high=int(params.get("max", 100)),
                defer=not velocity and player.primary_position == "P",
            )
            payload[ability_id] = drawn if player.primary_position == "P" else None

        aptitudes = dict(base.position_aptitude)
        primary = player.primary_position
        original_aptitude = aptitudes[primary]
        aptitudes[primary] = _clamp_round(
            float(original_aptitude)
            + float(per_talent["primary_position_aptitude"]) * talent.talent,
            60,
            100,
        )
        rule = generation["position_aptitude"]
        delta = aptitudes[primary] - original_aptitude
        for position, ratio in rule.get("transfer", {}).get(primary, {}).items():
            aptitudes[position] = _clamp_round(
                aptitudes[position] + ratio * delta, 1, aptitudes[primary] - rule["below_primary"],
            )
        payload["position_aptitude"] = tuple(
            (position, aptitudes[position])
            for position, _ in base.position_aptitude
        )

        # 球種の質・制球は、投手でなくても全部の球種の分を引く（どの選手も同じ数だけ引くので、
        # 守備位置が変わってもこのあとに引く左右の特性・成長の型が変わらない）
        fields_params = generation["pitch_repertoire"]["per_pitch_fields"]
        pitch_values = {
            pitch_type: (
                value("pitch_quality", fields_params["quality"], float(per_talent["pitch_quality"])),
                value("pitch_command", fields_params["command"], float(per_talent["pitch_command"])),
            )
            for pitch_type in generation["pitch_repertoire"]["pitch_types"]
        }
        if player.primary_position == "P":
            # 質が変わった分だけストレートの割合をずらし、一番使う変化球を質の高い球種に決め直す
            model = pitch_mix_model(generation["pitch_repertoire"])
            pitches = [(pitch.pitch_type, pitch_values[pitch.pitch_type][0]) for pitch in base.pitch_repertoire]
            breaking = [pitch for pitch in base.pitch_repertoire if pitch.pitch_type != FASTBALL]
            fastball = model.shift_fastball(
                next(p.usage for p in base.pitch_repertoire if p.pitch_type == FASTBALL),
                quality_change=(max(pitch_values[p.pitch_type][0] for p in breaking)
                                - max(p.quality for p in breaking)),
                breaking=len(breaking),
            )
            payload["pitch_repertoire"] = tuple(
                PitchAbility(
                    pitch_type=pitch.pitch_type,
                    quality=pitch_values[pitch.pitch_type][0],
                    command=pitch_values[pitch.pitch_type][1],
                    usage=usage,
                )
                for pitch, usage in zip(base.pitch_repertoire, model.usages(pitches, fastball))
            )

        payload["platoon_trait"] = self.platoon_trait(player, rng)
        snapshot = IntakeAdjustedPlayerAbilitySnapshot(
            **payload,
            intake_config_id=profile.intake_config_id,
            intake_config_revision=profile.intake_config_revision,
            intake_config_sha256=profile.intake_config_sha256,
            intake_program_quality_z=profile.program_quality_z,
            intake_cohort_quality_z=profile.cohort_quality_z,
            intake_quality_z=profile.intake_quality_z,
            intake_coach_id=profile.coach_id,
            intake_coach_reputation=profile.coach_reputation,
            intake_coach_quality_z=profile.coach_quality_z,
            intake_talent=talent.talent,
            intake_prospect=talent.prospect,
            batter_type=talent.batter_type,
            pitcher_type=talent.pitcher_type,
            intake_deferred=tuple(sorted(deferred.items())),
        )
        validate_ability_snapshot(snapshot, max_pitches=self.max_pitches)
        return snapshot

    def generate(
        self,
        player: Player,
        reference_year: int,
        base_seed: int,
        *,
        cohort: Iterable[int] | None = None,
        day: date | None = None,
        rng=None,
        profile: SchoolIntakeProfile | None = None,
        is_prospect: bool | None = None,
    ) -> PlayerAbilitySnapshot:
        """``cohort`` は同じ学校・入学年度の部員番号（有望な新入生を割り当てる）。
        全国プールで確定済みなら ``is_prospect`` を渡し、学校ごとの抽選を省く。
        どちらも省けばその選手1人の学年として扱う。``day`` は名簿の能力を見る日
        （試合の日。省くと名簿の今日）。``rng`` は選手ごとの乱数（省くと ``player_rng``。
        名簿は続けて成長の型に使うので渡す）。``profile`` はその学校・入学年度の入部品質
        （省くと ``intake_model.profile``。名簿を並列でつくるとき、親のプロセスで求めて渡す）。"""
        if self.source is not None:
            snapshot = (self.source.ability(player, day) if day is not None
                        else self.source.ability(player))
            # 3月に始まる大会は前の年度の名簿の能力で、大会の年度として戦う
            if snapshot.reference_year != reference_year:
                snapshot = replace(snapshot, reference_year=reference_year)
        else:
            rng = rng if rng is not None else self.player_rng(player, base_seed)
            snapshot = self._adjust_snapshot(
                base=self.base_generator.generate(
                    player, reference_year, base_seed, rng=rng, draw_scalars=False,
                ),
                player=player,
                profile=profile if profile is not None else self.intake_model.profile(
                    school_id=player.school_id,
                    entry_year=player.entry_year,
                    base_seed=base_seed,
                ),
                cohort=cohort,
                is_prospect=is_prospect,
                rng=rng,
            )
        return snapshot

    def iter_roster(
        self,
        players: Iterable[Player],
        reference_year: int,
        base_seed: int,
    ) -> Iterator[IntakeAdjustedPlayerAbilitySnapshot]:
        players = list(players)
        cohorts: dict[tuple[str, int], list[int]] = {}
        for player in players:
            cohorts.setdefault((player.school_id, player.entry_year), []).append(player.roster_no)
        for player in players:
            yield self.generate(
                player, reference_year, base_seed,
                cohort=cohorts[(player.school_id, player.entry_year)],
            )

    def iter_all_schools(
        self,
        repo: DataRepository,
        reference_year: int,
        base_seed: int,
        *,
        roster_generator: PlayerRosterGenerator | None = None,
    ) -> Iterator[IntakeAdjustedPlayerAbilitySnapshot]:
        roster_generator = roster_generator or PlayerRosterGenerator()
        for roster in roster_generator.iter_all_rosters(
            repo,
            reference_year,
            base_seed,
        ):
            yield from self.iter_roster(
                roster.players,
                reference_year,
                base_seed,
            )
