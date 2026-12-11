from __future__ import annotations

import csv
from functools import lru_cache
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import NormalDist
from typing import Iterable, Iterator, Sequence

from phase2_engine.randomness import rng_for

from .ability_config import ConfigDocument, load_and_validate_ability_configs
from .players import Player, PlayerRosterGenerator
from phase2_engine.repository import DataRepository


FIELD_POSITIONS = ("P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
BATTER_ABILITIES = (
    "contact",
    "power",
    "plate_discipline",
    "strikeout_resistance",
    "bunt",
    "speed",
    "baserunning",
    "stealing",
    "arm_strength",
    "fielding",
    "throwing",
)
CATCHER_ABILITIES = ("catching", "game_calling")
PITCHER_ABILITIES = (
    "velocity_kmh",
    "control",
    "stamina",
    "stuff",
    "strikeout",
    "groundball",
    "composure",
    "quick",
)


PLATOON_TRAITS = ("vs_left_good", "vs_left_bad")


@dataclass(frozen=True)
class PitchAbility:
    pitch_type: str
    quality: int
    command: int
    usage: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class PlayerAbilitySnapshot:
    player_id: str
    school_id: str
    reference_year: int
    academic_year: int
    primary_position: str
    generation_seed: int

    catalog_config_id: str
    catalog_revision: int
    catalog_sha256: str
    scale_config_id: str
    scale_revision: int
    scale_sha256: str
    generation_config_id: str
    generation_revision: int
    generation_sha256: str

    contact: int
    power: int
    plate_discipline: int
    strikeout_resistance: int
    bunt: int
    speed: int
    baserunning: int
    stealing: int
    arm_strength: int
    fielding: int
    throwing: int

    catching: int | None
    game_calling: int | None

    velocity_kmh: int | None
    control: int | None
    stamina: int | None
    stuff: int | None
    strikeout: int | None
    groundball: int | None
    composure: int | None
    # クイック（牽制とクイックをまとめたもの。盗塁の成否・牽制死）
    quick: int | None

    position_aptitude: tuple[tuple[str, int], ...]
    pitch_repertoire: tuple[PitchAbility, ...]
    # 投打の左右（Player と同じ。打は R・L・S（両打ち））と、一部の選手だけの左右の
    # 得意・不得意（野手は対左投手、投手は対左打者。PLATOON_TRAITS）
    bats: str = field(default="R", kw_only=True)
    throws: str = field(default="R", kw_only=True)
    platoon_trait: str | None = field(default=None, kw_only=True)

    def to_dict(self) -> dict:
        out = asdict(self)
        out["position_aptitude"] = dict(self.position_aptitude)
        out["pitch_repertoire"] = [
            pitch.to_dict() for pitch in self.pitch_repertoire
        ]
        return out

    def ability(self, ability_id: str) -> int | None:
        if ability_id == "position_aptitude":
            raise ValueError(
                "position_aptitude is position-specific; use aptitude(position)"
            )
        if ability_id == "pitch_repertoire":
            raise ValueError(
                "pitch_repertoire is structured; use pitch_repertoire"
            )
        if not hasattr(self, ability_id):
            raise KeyError(ability_id)
        return getattr(self, ability_id)

    def aptitude(self, position: str) -> int:
        values = dict(self.position_aptitude)
        if position not in values:
            raise KeyError(position)
        return values[position]


def _clamp_round(value: float, low: int, high: int) -> int:
    return min(high, max(low, int(round(value))))


def _apportion(total: int, weights: Sequence[float]) -> list[int]:
    """``total`` を重みの比で整数に分ける（どれも1以上。端数は大きい順に1ずつ足す）。"""
    count = len(weights)
    if total < count:
        raise ValueError("pitch usage: too few points to share")
    weight_sum = sum(weights)
    exact = [(total - count) * w / weight_sum for w in weights]
    out = [1 + math.floor(value) for value in exact]
    order = sorted(range(count), key=lambda i: (-(exact[i] - math.floor(exact[i])), i))
    for index in order[:total - sum(out)]:
        out[index] += 1
    return out


FASTBALL = "four_seam"
HANDS = ("R", "L")


def _subset_inclusion(weights: Sequence[float], count_shares: dict[int, float]) -> list[float]:
    """重みの比で1つずつ選んでいく（選んだものは除く）とき、変化球の数が ``count_shares`` の分布なら、
    それぞれが選ばれている確率。選んだ組み合わせごとの確率を数の小さい順に足していく。"""
    n = len(weights)
    reach = {0: 1.0}
    out = [0.0] * n
    largest = max(count_shares)
    for size in range(largest + 1):
        share = count_shares.get(size, 0.0)
        following = {}
        for mask, probability in reach.items():
            members = [i for i in range(n) if mask >> i & 1]
            if share:
                for i in members:
                    out[i] += share * probability
            if size == largest:
                continue
            rest = [i for i in range(n) if not mask >> i & 1]
            left = sum(weights[i] for i in rest)  # 「全体−選んだ分」だと丸めで0になることがある
            for i in rest:
                key = mask | 1 << i
                following[key] = following.get(key, 0.0) + probability * weights[i] / left
        reach = following
    return out


WEIGHT_FLOOR = 1e-9  # 当てはめで重みが丸めで0にならないようにする下限（抽選にはほぼ効かない）


def fit_selection_weights(types: Sequence[str], holding: dict, count_shares: dict) -> dict[str, float]:
    """球種ごとの「持っている投手の割合」の目安に合う、選ぶ重み。変化球の数の分布は ``count_shares``。
    目安が0の球種は重み0（当てはめにも抽選にも入れない）。選べる球種より多い数は、選べる数に寄せる。
    目安と数の分布が両立しない（例：選べる球種が少なく、どれも必ず選ばれる）ときは、目安に近い重みで
    打ち切る（重みは ``WEIGHT_FLOOR`` より小さくしない）。"""
    chosen = [t for t in types if float(holding[t]) > 0]
    out = dict.fromkeys(types, 0.0)
    if not chosen:
        return out
    target = [float(holding[t]) for t in chosen]
    shares = {}
    for k, v in count_shares.items():
        size = min(int(k), len(chosen))
        shares[size] = shares.get(size, 0.0) + float(v)
    weights = list(target)
    for _ in range(300):
        inclusion = _subset_inclusion(weights, shares)
        if max(abs(a - b) for a, b in zip(inclusion, target)) < 1e-6:
            break
        weights = [w * t / p if p > 0 else w for w, t, p in zip(weights, target, inclusion)]
        scale = sum(weights)
        weights = [max(WEIGHT_FLOOR, w / scale) for w in weights]
    out.update(zip(chosen, weights))
    return out


class PitchMixModel:
    """球種の選ばれ方（投げる腕ごと）・入学時の変化球の数・投げる割合（``player_generation_v1`` の
    ``pitch_repertoire``）。試合では球種の名前による違いを付けない（変化球を投げる割合と、球種ごとの
    質・制球だけが効く）。"""

    def __init__(self, settings: dict):
        self.types = tuple(settings["pitch_types"])
        self.breaking = tuple(t for t in self.types if t != FASTBALL)
        counts = settings["breaking_count"]
        self.max_breaking = int(counts["max"])
        self.max_pitches = self.max_breaking + 1  # 持てる球種の数の上限（ストレート＋変化球）
        self.entry_shares = {
            hand: [float(counts["entry_shares"][hand].get(str(k), 0.0)) for k in range(1, self.max_breaking + 1)]
            for hand in HANDS
        }
        targets = settings["type_targets"]
        self.weights = {
            hand: fit_selection_weights(self.breaking, targets["holding"][hand],
                                        targets["third_summer_count_shares"][hand])
            for hand in HANDS
        }
        usage = settings["usage"]
        rule = usage["fastball"]
        self.fastball_rule = {key: float(rule[key]) for key in
                              ("center", "per_extra_breaking", "per_quality_point", "quality_pivot",
                               "stddev_below", "stddev_above", "min", "max")}
        self.breaking_ratio = float(usage["breaking_ratio"])

    def entry_count(self, hand: str, roll: float) -> int:
        """入学時の変化球の数。"""
        for count, share in enumerate(self.entry_shares[hand], start=1):
            if roll < share:
                return count
            roll -= share
        return len(self.entry_shares[hand])

    def order(self, hand: str, rolls: dict[str, float]) -> list[str]:
        """変化球を覚える順（重みの比で1つずつ選ぶのと同じ。球種ごとに乱数を1つ使う）。重み0の球種は入れない。"""
        weights = self.weights[hand]
        return sorted((t for t in self.breaking if weights[t] > 0),
                      key=lambda t: (-math.log(max(rolls[t], 1e-12)) / weights[t], t))

    def pick(self, hand: str, held, roll: float) -> str | None:
        """まだ持っていない変化球から、重みの比で1つ選ぶ（重み0の球種は選ばない）。"""
        weights = self.weights[hand]
        left = [t for t in self.breaking if t not in held and weights[t] > 0]
        if not left:
            return None
        point = roll * sum(weights[t] for t in left)
        for pitch_type in left:
            point -= weights[pitch_type]
            if point < 0:
                return pitch_type
        return left[-1]

    def _clamp_fastball(self, value: float, breaking: int) -> int:
        rule = self.fastball_rule
        return min(int(rule["max"]), 100 - breaking, max(int(rule["min"]), int(round(value))))

    def fastball(self, breaking: int, main_quality: float, roll: float) -> int:
        """ストレートの割合。変化球が多いほど、一番良い変化球の質が高いほど下がる。"""
        rule = self.fastball_rule
        noise = NormalDist().inv_cdf(min(1 - 1e-9, max(1e-9, roll)))
        noise *= rule["stddev_above"] if noise > 0 else rule["stddev_below"]
        return self._clamp_fastball(
            rule["center"] - rule["per_extra_breaking"] * (breaking - 1)
            - rule["per_quality_point"] * (main_quality - rule["quality_pivot"]) + noise,
            breaking,
        )

    def shift_fastball(self, fastball: int, *, quality_change: float, breaking: int) -> int:
        """入学時（学校ごとの生成）：一番良い変化球の質が変わった分だけずらす（入学時の範囲に収める）。"""
        rule = self.fastball_rule
        return self._clamp_fastball(fastball - rule["per_quality_point"] * quality_change, breaking)

    def after_learning(self, fastball: int, *, breaking: int) -> int:
        """変化球を覚えたあと：今の割合から ``per_extra_breaking`` だけ下げる。入学時の範囲には収めず
        （編集した値などから急に変わらないように）、1以上で、変化球（``breaking`` 個）にそれぞれ
        1以上を残せる範囲にする。上がることはない。"""
        lowered = int(round(fastball - self.fastball_rule["per_extra_breaking"]))
        return max(1, min(fastball, lowered, 100 - breaking))

    def usages(self, pitches: Sequence[tuple[str, int]], fastball: int) -> list[int]:
        """(球種, 質) の並びに対する投げる割合（合計100）。ストレートは ``fastball``、変化球は質の高い順に
        ``breaking_ratio`` ずつ小さい重みで分ける（同じ質なら並びの先）。"""
        breaking = [i for i, (t, _) in enumerate(pitches) if t != FASTBALL]
        if not breaking:
            return [100]
        ranked = sorted(breaking, key=lambda i: (-pitches[i][1], i))
        shares = _apportion(100 - fastball, [self.breaking_ratio ** rank for rank in range(len(ranked))])
        out = [fastball] * len(pitches)
        for index, share in zip(ranked, shares):
            out[index] = share
        return out


@lru_cache(maxsize=8)
def _pitch_mix_model(encoded: str) -> PitchMixModel:
    return PitchMixModel(json.loads(encoded))


def pitch_mix_model(settings: dict) -> PitchMixModel:
    """``pitch_repertoire`` の設定ごとに1つ（重みの当てはめを毎回しない）。"""
    return _pitch_mix_model(json.dumps(settings, sort_keys=True))


class PlayerAbilityGenerator:
    def __init__(self, config_dir: str | Path = "config/abilities"):
        self.configs = load_and_validate_ability_configs(config_dir)
        self.catalog = self.configs["ability_catalog_v1"]
        self.scale = self.configs["ability_scale_v1"]
        self.generation = self.configs["player_generation_v1"]
        self.params = self.generation.payload
        # 球種の選び方・上限。名簿の生成・検証・在学中に覚える球種で同じものを使う
        self.pitch_mix = pitch_mix_model(self.params["pitch_repertoire"])
        self.max_pitches = self.pitch_mix.max_pitches

    @staticmethod
    def _config_fields(
        document: ConfigDocument,
    ) -> tuple[str, int, str]:
        return (
            document.config_id,
            document.revision,
            document.canonical_sha256,
        )

    def player_rng(self, player: Player, reference_year: int, base_seed: int):
        """選手ごとの乱数（1人に1個）。能力はこの列から決まった順に引く。"""
        return rng_for(base_seed, self.params["rng_namespace_policy"]["player"].format(
            reference_year=reference_year, player_id=player.player_id,
        ))

    def _scalar(
        self,
        player: Player,
        rng,
        params: dict,
        *,
        grade_adjustment: dict | None = None,
    ) -> int:
        """``rng`` が None なら乱数を引かず平均（学校ごとの生成で上書きする値）。"""
        defaults = self.params["scalar_defaults"]
        mean = float(params.get("mean", defaults["mean"]))
        stddev = float(params.get("stddev", defaults["stddev"]))
        low = int(params.get("min", defaults["min"]))
        high = int(params.get("max", defaults["max"]))

        grade_map = (
            grade_adjustment
            if grade_adjustment is not None
            else self.params["grade_adjustment"]
        )
        mean += float(grade_map[str(player.academic_year)])
        value = rng.gauss(mean, stddev) if rng is not None else mean
        return _clamp_round(value, low, high)

    def _position_aptitudes(self, player: Player, rng) -> tuple[tuple[str, int], ...]:
        settings = self.params["position_aptitude"]
        primary = player.primary_position
        rule = settings["primary"]
        noise = {position: rng.gauss(0.0, 1.0) for position in FIELD_POSITIONS}
        main = _clamp_round(rule["mean"] + noise[primary] * rule["stddev"], rule["min"], rule["max"])
        transfer, fallback = settings.get("transfer", {}).get(primary, {}), settings["untrained"]
        out = []
        for position in FIELD_POSITIONS:
            if position == primary:
                value = main
            elif position in transfer:
                value = _clamp_round(main * transfer[position] + noise[position] * settings["transfer_stddev"],
                                     1, main - settings["below_primary"])
            else:
                value = _clamp_round(fallback["mean"] + noise[position] * fallback["stddev"],
                                     fallback["min"], fallback["max"])
            out.append((position, value))
        return tuple(out)

    def _pitch_repertoire(self, player: Player, rng, *, draw_quality: bool = True,
                          ) -> tuple[PitchAbility, ...]:
        """球種。投手でなくても、どの選手も同じ数だけ乱数を引く（守備位置が変わっても、
        このあとに同じ列から引く値が変わらない）。持ち球はストレートと、入学時の数の変化球
        （投げる腕ごとの重みの比で選ぶ。``PitchMixModel``）。"""
        settings = self.params["pitch_repertoire"]
        model = pitch_mix_model(settings)
        field_params = settings["per_pitch_fields"]

        count_roll = rng.random()
        order_roll = {pitch_type: rng.random() for pitch_type in model.breaking}
        fastball_roll = rng.random()
        drawn = {}
        for pitch_type in model.types:
            values = []
            for name in ("quality", "command"):
                rule = field_params[name]
                value = (rng.gauss(float(rule["mean"]), float(rule["stddev"]))
                         if draw_quality else float(rule["mean"]))
                values.append(_clamp_round(value, int(rule["min"]), int(rule["max"])))
            drawn[pitch_type] = values
        if player.primary_position != "P":
            return ()

        count = model.entry_count(player.throws, count_roll)
        selected = [FASTBALL, *model.order(player.throws, order_roll)[:count]]
        if len(selected) < 2:
            raise ValueError("pitch_repertoire: no breaking pitch can be chosen")
        main_quality = max(drawn[t][0] for t in selected[1:])
        fastball = model.fastball(len(selected) - 1, main_quality, fastball_roll)
        usages = model.usages([(t, drawn[t][0]) for t in selected], fastball)
        return tuple(
            PitchAbility(pitch_type=pitch_type, quality=drawn[pitch_type][0],
                         command=drawn[pitch_type][1], usage=usage)
            for pitch_type, usage in zip(selected, usages)
        )

    def generate(
        self,
        player: Player,
        reference_year: int,
        base_seed: int,
        *,
        rng=None,
        draw_scalars: bool = True,
    ) -> PlayerAbilitySnapshot:
        """``rng`` は選手ごとの乱数（省くと ``player_rng``）。``draw_scalars=False`` なら
        能力の値（打撃・捕手・投手・球種の質と制球）は乱数を引かず平均にする（学校ごとの
        生成が同じ乱数の続きで上書きする）。守備位置の適性・球種と割合は乱数で決める。"""
        rng = rng if rng is not None else self.player_rng(player, reference_year, base_seed)
        scalar_rng = rng if draw_scalars else None
        batter = {
            ability_id: self._scalar(
                player, scalar_rng, self.params["batter_abilities"][ability_id],
            )
            for ability_id in BATTER_ABILITIES
        }

        # 捕手・投手の能力は、その守備位置でなくても引いて捨てる（どの選手も同じ数だけ引く）
        catcher_drawn = {
            ability_id: self._scalar(
                player, scalar_rng, self.params["catcher_only_abilities"][ability_id],
            )
            for ability_id in CATCHER_ABILITIES
        }
        pitcher_drawn = {}
        for ability_id in PITCHER_ABILITIES:
            params = self.params["pitcher_abilities"][ability_id]
            pitcher_drawn[ability_id] = self._scalar(
                player, scalar_rng, params, grade_adjustment=params.get("grade_adjustment"),
            )
        catcher: dict[str, int | None] = (
            catcher_drawn if player.primary_position == "C"
            else {ability_id: None for ability_id in CATCHER_ABILITIES})
        pitcher: dict[str, int | None] = (
            pitcher_drawn if player.primary_position == "P"
            else {ability_id: None for ability_id in PITCHER_ABILITIES})

        # 打撃 → 捕手 → 投手 → 守備位置の適性 → 球種 の順に同じ列から引く
        aptitudes = self._position_aptitudes(player, rng)
        repertoire = self._pitch_repertoire(player, rng, draw_quality=draw_scalars)

        catalog_id, catalog_rev, catalog_sha = self._config_fields(
            self.catalog
        )
        scale_id, scale_rev, scale_sha = self._config_fields(self.scale)
        generation_id, generation_rev, generation_sha = self._config_fields(
            self.generation
        )

        snapshot = PlayerAbilitySnapshot(
            player_id=player.player_id,
            school_id=player.school_id,
            reference_year=reference_year,
            academic_year=player.academic_year,
            primary_position=player.primary_position,
            generation_seed=base_seed,
            catalog_config_id=catalog_id,
            catalog_revision=catalog_rev,
            catalog_sha256=catalog_sha,
            scale_config_id=scale_id,
            scale_revision=scale_rev,
            scale_sha256=scale_sha,
            generation_config_id=generation_id,
            generation_revision=generation_rev,
            generation_sha256=generation_sha,
            **batter,
            **catcher,
            **pitcher,
            bats=player.bats,
            throws=player.throws,
            position_aptitude=aptitudes,
            pitch_repertoire=repertoire,
        )
        validate_ability_snapshot(snapshot, max_pitches=self.max_pitches)
        return snapshot

    def iter_roster(
        self,
        players: Iterable[Player],
        reference_year: int,
        base_seed: int,
    ) -> Iterator[PlayerAbilitySnapshot]:
        for player in players:
            yield self.generate(player, reference_year, base_seed)

    def iter_all_schools(
        self,
        repo: DataRepository,
        reference_year: int,
        base_seed: int,
        *,
        roster_generator: PlayerRosterGenerator | None = None,
    ) -> Iterator[PlayerAbilitySnapshot]:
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


def validate_ability_snapshot(snapshot: PlayerAbilitySnapshot, *, max_pitches: int) -> None:
    """``max_pitches`` は持てる球種の数の上限。使っている設定の ``PitchMixModel.max_pitches`` を渡す
    （生成・編集・出力で同じ上限を使う）。"""
    if snapshot.bats not in ("R", "L", "S") or snapshot.throws not in ("R", "L"):
        raise ValueError(f"{snapshot.player_id}: invalid bats/throws")
    if snapshot.platoon_trait is not None and snapshot.platoon_trait not in PLATOON_TRAITS:
        raise ValueError(f"{snapshot.player_id}: invalid platoon trait")
    for ability_id in BATTER_ABILITIES:
        value = snapshot.ability(ability_id)
        if value is None or not 1 <= value <= 100:
            raise ValueError(
                f"{snapshot.player_id}: invalid {ability_id}={value}"
            )

    is_catcher = snapshot.primary_position == "C"
    for ability_id in CATCHER_ABILITIES:
        value = snapshot.ability(ability_id)
        if is_catcher:
            if value is None or not 1 <= value <= 100:
                raise ValueError(
                    f"{snapshot.player_id}: invalid {ability_id}={value}"
                )
        elif value is not None:
            raise ValueError(
                f"{snapshot.player_id}: non-catcher has {ability_id}"
            )

    is_pitcher = snapshot.primary_position == "P"
    for ability_id in PITCHER_ABILITIES:
        value = snapshot.ability(ability_id)
        if is_pitcher:
            low, high = (100, 165) if ability_id == "velocity_kmh" else (1, 100)
            if value is None or not low <= value <= high:
                raise ValueError(
                    f"{snapshot.player_id}: invalid {ability_id}={value}"
                )
        elif value is not None:
            raise ValueError(
                f"{snapshot.player_id}: non-pitcher has {ability_id}"
            )

    aptitudes = dict(snapshot.position_aptitude)
    if set(aptitudes) != set(FIELD_POSITIONS):
        raise ValueError(
            f"{snapshot.player_id}: position aptitude keys mismatch"
        )
    if not all(1 <= value <= 100 for value in aptitudes.values()):
        raise ValueError(
            f"{snapshot.player_id}: invalid position aptitude"
        )
    if aptitudes[snapshot.primary_position] < 60:
        raise ValueError(
            f"{snapshot.player_id}: primary aptitude below 60"
        )

    repertoire = snapshot.pitch_repertoire
    if is_pitcher:
        if not 2 <= len(repertoire) <= max_pitches:
            raise ValueError(
                f"{snapshot.player_id}: invalid pitch count {len(repertoire)}"
            )
        if "four_seam" not in {pitch.pitch_type for pitch in repertoire}:
            raise ValueError(
                f"{snapshot.player_id}: four_seam is required"
            )
        if sum(pitch.usage for pitch in repertoire) != 100:
            raise ValueError(
                f"{snapshot.player_id}: pitch usage must sum to 100"
            )
        if len({pitch.pitch_type for pitch in repertoire}) != len(repertoire):
            raise ValueError(
                f"{snapshot.player_id}: duplicate pitch type"
            )
        for pitch in repertoire:
            if not 1 <= pitch.quality <= 100:
                raise ValueError(
                    f"{snapshot.player_id}: invalid pitch quality"
                )
            if not 1 <= pitch.command <= 100:
                raise ValueError(
                    f"{snapshot.player_id}: invalid pitch command"
                )
            if not 1 <= pitch.usage <= 100:
                raise ValueError(
                    f"{snapshot.player_id}: invalid pitch usage"
                )
    elif repertoire:
        raise ValueError(
            f"{snapshot.player_id}: non-pitcher has pitch repertoire"
        )


def write_ability_snapshots_csv(
    snapshots: Iterable[PlayerAbilitySnapshot],
    path: str | Path,
    *,
    max_pitches: int,
) -> dict:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)

    scalar_fields = [
        *BATTER_ABILITIES,
        *CATCHER_ABILITIES,
        *PITCHER_ABILITIES,
    ]
    fieldnames = [
        "player_id",
        "school_id",
        "reference_year",
        "academic_year",
        "primary_position",
        "generation_seed",
        "catalog_config_id",
        "catalog_revision",
        "catalog_sha256",
        "scale_config_id",
        "scale_revision",
        "scale_sha256",
        "generation_config_id",
        "generation_revision",
        "generation_sha256",
        "intake_config_id",
        "intake_config_revision",
        "intake_config_sha256",
        "intake_program_quality_z",
        "intake_cohort_quality_z",
        "intake_quality_z",
        *scalar_fields,
        "position_aptitude_json",
        "pitch_repertoire_json",
    ]

    count = 0
    with output.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for snapshot in snapshots:
            validate_ability_snapshot(snapshot, max_pitches=max_pitches)
            row = {
                key: getattr(snapshot, key)
                for key in fieldnames
                if hasattr(snapshot, key)
            }
            row["position_aptitude_json"] = json.dumps(
                dict(snapshot.position_aptitude),
                ensure_ascii=False,
                sort_keys=True,
            )
            row["pitch_repertoire_json"] = json.dumps(
                [pitch.to_dict() for pitch in snapshot.pitch_repertoire],
                ensure_ascii=False,
                sort_keys=True,
            )
            writer.writerow(row)
            count += 1

    return {"snapshot_count": count, "output": str(output)}
