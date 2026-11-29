from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from statistics import fmean
from typing import Iterable, Iterator, Mapping

from phase2_engine.repository import DataRepository

from .abilities import PlayerAbilityGenerator, PlayerAbilitySnapshot
from .ability_config import ConfigDocument, load_and_validate_ability_configs
from .players import PlayerRosterGenerator

STARTING_POSITIONS = ("P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
TEAM_STRENGTH_METRICS = (
    "batting_strength",
    "contact_strength",
    "power_strength",
    "discipline_strength",
    "running_strength",
    "defense_strength",
    "ace_strength",
    "pitching_depth_strength",
    "bullpen_strength",
    "pitching_strength",
)


@dataclass(frozen=True)
class LineupEntry:
    batting_order: int
    defensive_position: str
    player_id: str
    selection_score: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class DefensiveAssignment:
    defensive_position: str
    player_id: str


@dataclass(frozen=True)
class StartingLineup:
    school_id: str
    reference_year: int
    entries: tuple[LineupEntry, ...]
    defense: tuple[DefensiveAssignment, ...] = ()
    designated_hitter_id: str | None = None

    def __post_init__(self):
        object.__setattr__(self, 'entries', tuple(self.entries))
        object.__setattr__(self, 'defense', tuple(self.defense))

    @property
    def starter_ids(self) -> tuple[str, ...]:
        batters = tuple(entry.player_id for entry in self.entries)
        return batters + tuple(a.player_id for a in self.defense if a.player_id not in batters)

    def player_for_position(self, position: str) -> str:
        for entry in self.defense or self.entries:
            if entry.defensive_position == position:
                return entry.player_id
        raise KeyError(position)

    def to_dict(self) -> dict:
        out = {
            "school_id": self.school_id,
            "reference_year": self.reference_year,
            "entries": [entry.to_dict() for entry in self.entries],
        }
        if self.defense or self.designated_hitter_id is not None:
            out["defense"] = [asdict(a) for a in self.defense]
            out["designated_hitter_id"] = self.designated_hitter_id
        return out


@dataclass(frozen=True)
class PitchingStaffEntry:
    order: int
    role: str
    player_id: str
    quality: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class PitchingStaff:
    school_id: str
    reference_year: int
    entries: tuple[PitchingStaffEntry, ...]

    @property
    def ace_player_id(self) -> str:
        return self.entries[0].player_id

    def to_dict(self) -> dict:
        return {
            "school_id": self.school_id,
            "reference_year": self.reference_year,
            "entries": [entry.to_dict() for entry in self.entries],
        }


@dataclass(frozen=True)
class DHSelection:
    """試合前の比較結果。共有キャッシュや試合の永久記録には入れない。"""
    mode: str
    reason: str
    normal_gain: float = 0.0
    pitcher_gain: float = 0.0
    normal_candidate_id: str | None = None
    normal_role_cost: float = 0.0
    normal_dh_end_probability: float = 0.0


@dataclass(frozen=True, slots=True)
class PitcherForecast:
    """当日の継投順における打撃機会の比率と登板到達確率。永続化しない。"""
    player_id: str
    batting_share: float
    appearance_probability: float


@dataclass(frozen=True)
class TeamStrengthSnapshot:
    school_id: str
    reference_year: int
    generation_seed: int
    roster_size: int

    team_config_id: str
    team_config_revision: int
    team_config_sha256: str
    player_generation_sha256: str

    starting_lineup: StartingLineup
    pitching_staff: PitchingStaff

    batting_strength: float
    contact_strength: float
    power_strength: float
    discipline_strength: float
    running_strength: float
    defense_strength: float
    ace_strength: float
    pitching_depth_strength: float
    bullpen_strength: float
    pitching_strength: float

    school_intake_config_id: str | None = None
    school_intake_config_revision: int | None = None
    school_intake_config_sha256: str | None = None

    def to_dict(self) -> dict:
        out = asdict(self)
        out["starting_lineup"] = self.starting_lineup.to_dict()
        out["pitching_staff"] = self.pitching_staff.to_dict()
        return out


def _round_strength(value: float) -> float:
    return round(min(100.0, max(1.0, float(value))), 2)


def _weighted(values: dict[str, float], weights: dict[str, float]) -> float:
    return sum(float(values[key]) * float(weight) for key, weight in weights.items())


@dataclass(frozen=True)
class BattingOrderStyle:
    """打順の組み方に使う監督の傾向（1〜100、50が中立）。

    ``lineup_style`` が低いほど打てる順、高いほど役割で組む。小技・機動力は
    役割で組むときの2番・1番の重みに上乗せする。"""
    lineup_style: int = 50
    small_ball: int = 50
    mobility: int = 50


class TeamStrengthGenerator:
    def __init__(self, config_dir: str | Path = "config/abilities"):
        self.config_dir = Path(config_dir)
        self.configs = load_and_validate_ability_configs(self.config_dir)
        self.team_config = self.configs["team_strength_v1"]
        self.params = self.team_config.payload

    @staticmethod
    def _config_fields(document: ConfigDocument) -> tuple[str, int, str]:
        return (
            document.config_id,
            document.revision,
            document.canonical_sha256,
        )

    def _batting_composite(self, player: PlayerAbilitySnapshot) -> float:
        weights = dict(self.params["batting"]["lineup_weights"])
        weights.pop("bench_depth", None)
        denominator = sum(float(value) for value in weights.values())
        if denominator <= 0:
            raise ValueError("batting lineup weights must have positive player weight")
        values = {
            ability_id: float(player.ability(ability_id))
            for ability_id in weights
        }
        return _weighted(values, weights) / denominator

    def _running_composite(self, player: PlayerAbilitySnapshot) -> float:
        weights = self.params["running"]["weights"]
        values = {
            ability_id: float(player.ability(ability_id))
            for ability_id in weights
        }
        return _weighted(values, weights)

    def _defense_composite(
        self,
        player: PlayerAbilitySnapshot,
        position: str,
    ) -> float:
        if (
            position == "C"
            and self.params["defense"]["catcher_override"]["enabled"]
        ):
            weights = self.params["defense"]["catcher_override"]["weights"]
        else:
            weights = self.params["defense"]["player_formula_weights"]

        values: dict[str, float] = {}
        for ability_id in weights:
            if ability_id == "position_aptitude":
                values[ability_id] = float(player.aptitude(position))
            else:
                value = player.ability(ability_id)
                if value is None:
                    if player.primary_position == position:
                        raise ValueError(
                            f"{player.player_id}: {ability_id} required for {position}"
                        )
                    # 部員が少なく本職でない守備位置に回った選手
                    value = self.params["small_roster"][
                        "untrained_ability_value"
                    ]
                values[ability_id] = float(value)
        return _weighted(values, weights)

    @staticmethod
    def _velocity_component(velocity_kmh: int | None) -> float:
        if velocity_kmh is None:
            raise ValueError("pitcher velocity is required")
        return min(
            100.0,
            max(1.0, 1.0 + (float(velocity_kmh) - 100.0) * 99.0 / 65.0),
        )

    def _pitcher_quality(self, player: PlayerAbilitySnapshot) -> float:
        if player.primary_position != "P":
            # 投手がいないときに投げる野手。
            return float(
                self.params["small_roster"]["emergency_pitcher_quality"]
            )
        weights = self.params["pitching"]["pitcher_quality_weights"]
        values: dict[str, float] = {
            "velocity_component": self._velocity_component(player.velocity_kmh)
        }
        for ability_id in weights:
            if ability_id == "velocity_component":
                continue
            value = player.ability(ability_id)
            if value is None:
                raise ValueError(
                    f"{player.player_id}: pitcher ability {ability_id} is required"
                )
            values[ability_id] = float(value)
        return _weighted(values, weights)

    def defense_for_alignment(
        self,
        players: Mapping[str, PlayerAbilitySnapshot],
        alignment: Iterable[tuple[str, str]],
    ) -> float:
        """本職ではなく実配置から、先発評価と同じ重み・適性・丸めで守備値を得る。"""
        assignments = tuple(alignment)
        if (len(assignments) != 9
                or {pos for pos, _ in assignments} != set(STARTING_POSITIONS)
                or len({pid for _, pid in assignments}) != 9):
            raise ValueError("defense requires nine unique positions and players")
        importance = self.params["defense"]["position_importance"]
        defense_numerator = 0.0
        defense_denominator = 0.0
        for position, player_id in assignments:
            if position == "P":
                continue
            player = players[player_id]
            weight = float(importance[position])
            defense_numerator += (
                self._defense_composite(player, position) * weight
            )
            defense_denominator += weight
        if defense_denominator <= 0:
            raise ValueError(
                "defense position importance must be positive"
            )
        return _round_strength(defense_numerator / defense_denominator)

    def _selection_score(
        self,
        player: PlayerAbilitySnapshot,
        position: str,
    ) -> float:
        if position == "P":
            return self._pitcher_quality(player)

        batting = self._batting_composite(player)
        defense = self._defense_composite(player, position)
        if position == "C":
            weights = self.params["selection"]["catcher_weights"]
            return (
                batting * float(weights["batting"])
                + defense * float(weights["defense"])
            )

        running = self._running_composite(player)
        weights = self.params["selection"]["position_player_weights"]
        return (
            batting * float(weights["batting"])
            + defense * float(weights["defense"])
            + running * float(weights["running"])
        )

    def _batting_order_score(self, player: PlayerAbilitySnapshot) -> float:
        weights = self.params["selection"]["batting_order_weights"]
        values = {
            ability_id: float(player.ability(ability_id))
            for ability_id in weights
        }
        return _weighted(values, weights)

    def _role_order(self, players, style: BattingOrderStyle, bonus=None) -> list:
        """役割で組む並べ方。4番 → 3・5番 → 1番 → 2番 → 6番以下（打てる順）の順に決める。"""
        rule = self.params["selection"]["role_batting_order"]
        neutral = float(rule["neutral_style"])

        bonus = bonus or {}

        def score(player, weights):
            return (_weighted({k: float(player.ability(k)) for k in weights}, weights)
                    + bonus.get(player.player_id, 0.0))

        def top(pool, weights):
            return min(pool, key=lambda p: (-score(p, weights), p.player_id))

        leadoff = dict(rule["leadoff_weights"])
        leadoff["speed"] = max(0.0, leadoff.get("speed", 0.0) + (style.mobility - neutral)
                               * float(rule["mobility_speed_weight_per_point"]))
        second = dict(rule["second_weights"])
        second["bunt"] = max(0.0, second.get("bunt", 0.0) + (style.small_ball - neutral)
                             * float(rule["small_ball_bunt_weight_per_point"]))
        pool = list(players)
        # チームで最も足の速い打者は、長打が上位（leadoff_reserve_power_rank 人以内）でなければ
        # 中軸に取らず、1番の候補として残す
        fastest = min(pool, key=lambda p: (-p.speed, -p.baserunning, p.player_id))
        stronger = sum(p.power > fastest.power for p in pool)
        reserved = fastest if stronger >= int(rule["leadoff_reserve_power_rank"]) else None
        middle = [p for p in pool if p is not reserved]
        fourth = top(middle, rule["fourth_weights"])
        third, fifth = (sorted((p for p in middle if p is not fourth),
                               key=lambda p: (-score(p, rule["cleanup_weights"]), p.player_id))
                        + [None, None])[:2]
        cleanup = {id(p) for p in (third, fourth, fifth) if p is not None}
        pool = [p for p in pool if id(p) not in cleanup]
        first = top(pool, leadoff) if pool else None
        pool = [p for p in pool if p is not first]
        two = top(pool, second) if pool else None
        pool = [p for p in pool if p is not two]
        rest = sorted(pool, key=lambda p: (-self._batting_order_score(p) - bonus.get(p.player_id, 0.0),
                                           p.player_id))
        return [p for p in (first, two, third, fourth, fifth, *rest) if p is not None]

    def _batting_order(self, players, style: BattingOrderStyle | None, bonus=None) -> list:
        """打てる順と役割の順を、監督の打順の型で混ぜる（各選手の2つの打順の加重平均の順）。

        ``bonus`` は監督が見た調子の加点（選手ID → 点。調子の重視が高い監督だけ）。"""
        bonus = bonus or {}
        power = sorted(players, key=lambda p: (-self._batting_order_score(p) - bonus.get(p.player_id, 0.0),
                                               p.player_id))
        if style is None:
            return power
        rule = self.params["selection"]["role_batting_order"]
        share = min(1.0, max(0.0, 0.5 + (style.lineup_style - float(rule["neutral_style"]))
                                   * float(rule["role_share_per_point"])))
        power_rank = {p.player_id: i for i, p in enumerate(power)}
        role_rank = {p.player_id: i for i, p in enumerate(self._role_order(players, style, bonus))}
        # 同じ値なら、寄っている側の並べ方を優先する（ちょうど半分なら役割の順）
        lead, other = (role_rank, power_rank) if share >= 0.5 else (power_rank, role_rank)
        return sorted(players, key=lambda p: (
            round((1 - share) * power_rank[p.player_id] + share * role_rank[p.player_id], 9),
            lead[p.player_id], other[p.player_id]))

    def select_dh_mode(self, snapshots: Iterable[PlayerAbilitySnapshot], *,
                       starting_pitcher_id: str, replacement_batter_id: str,
                       starter_share: float, selection_grade_bias: float = 0.0,
                       minimum_batting_gain: float = 0.0,
                       two_way_requires_lineup_bat: bool = True,
                       baseline_batter_ids: Iterable[str] | None = None,
                       candidate_lineup: StartingLineup | None = None,
                       baseline_lineup: StartingLineup | None = None,
                       pitching_forecast: tuple[PitcherForecast, ...] | None = None,
                       form_bonus: Mapping[str, float] | None = None) -> DHSelection:
        """同じ実先発で、打順9枠の予想打撃合成値を比較する。

        DHなしは継投後の打者へ移る。兼任は先発の打撃を残せるが、
        より打てる救援への打順引継ぎを失う。通常DHには10人が必要。
        """
        players = tuple(snapshots)
        self._validate_source(list(players))
        by_id = {p.player_id: p for p in players}
        pitcher = by_id[starting_pitcher_id]
        if pitcher.primary_position != 'P':
            return DHSelection('none', 'emergency_pitcher')
        if not 0 <= starter_share <= 1:
            raise ValueError('starter batting share must be within 0..1')
        batting = self._batting_composite
        own = batting(pitcher)
        lineup = candidate_lineup or self.select_starting_lineup(players, dh_mode='pitcher',
            starting_pitcher_id=starting_pitcher_id, selection_grade_bias=selection_grade_bias,
            form_bonus=form_bonus)
        validate_starting_lineup(lineup)
        if lineup.player_for_position('P') != starting_pitcher_id:
            raise ValueError('DH comparison lineup has another starting pitcher')
        alignment = lineup.defense or lineup.entries
        fielders = [by_id[a.player_id] for a in alignment if a.defensive_position != 'P']
        baseline_ids = tuple(baseline_batter_ids) if baseline_batter_ids is not None else tuple(
            [p.player_id for p in fielders] + [starting_pitcher_id])
        if len(set(baseline_ids)) != 9 or starting_pitcher_id not in baseline_ids:
            raise ValueError('DH comparison requires nine actual no-DH batters including starter')
        values = {p.player_id: batting(p) for p in players}
        if pitching_forecast is None:
            pitching_forecast = (PitcherForecast(starting_pitcher_id, 1.0, 1.0),)
            if replacement_batter_id != starting_pitcher_id and starter_share < 1:
                pitching_forecast = (PitcherForecast(starting_pitcher_id, starter_share, 1.0),
                    PitcherForecast(replacement_batter_id, 1-starter_share, 1.0))
        if (not pitching_forecast or pitching_forecast[0].player_id != starting_pitcher_id
                or len({p.player_id for p in pitching_forecast}) != len(pitching_forecast)
                or any(p.player_id not in by_id or not 0 <= p.batting_share <= 1
                       or not 0 <= p.appearance_probability <= 1 for p in pitching_forecast)
                or abs(sum(p.batting_share for p in pitching_forecast)-1) > 1e-9):
            raise ValueError('invalid pitching forecast')
        if baseline_lineup is None:
            positions = {a.player_id: a.defensive_position for a in alignment}
            baseline_lineup = StartingLineup(school_id=lineup.school_id, reference_year=lineup.reference_year,
                entries=tuple(replace(e, defensive_position=positions[e.player_id]) for e in lineup.entries))
        baseline, _ = self._forecast_batting(baseline_lineup, pitching_forecast, values)
        dual = self._forecast_dh_lineup(lineup, starting_pitcher_id, starting_pitcher_id, values)
        dual_value, _ = self._forecast_batting(dual, pitching_forecast, values)
        pitcher_gain = round(dual_value-baseline, 10)
        normal_gain, normal_id, role_cost, end_probability = 0.0, None, 0.0, 0.0
        two_way = not two_way_requires_lineup_bat or own >= fmean(batting(p) for p in fielders)
        if len(players) >= 10:
            used = {a.player_id for a in alignment}
            active_pitchers = {p.player_id for p in pitching_forecast if p.batting_share > 0}
            candidates = [p for p in players if p.player_id not in used and p.player_id in active_pitchers]
            permanent = [p for p in players if p.player_id not in used and p.player_id not in active_pitchers]
            if permanent:
                candidates.append(self._normal_designated_hitter(permanent, set(), selection_grade_bias))
            ranked = []
            for dh in candidates:
                declared = self._forecast_dh_lineup(lineup, starting_pitcher_id, dh.player_id, values)
                value, probability = self._forecast_batting(declared, pitching_forecast, values)
                initial_value = sum(values[e.player_id] for e in declared.entries)
                ranked.append((value + selection_grade_bias*(2-dh.academic_year),
                    -probability, dh.player_id, value, initial_value-value))
            if ranked:
                _, negative_probability, normal_id, value, role_cost = min(ranked, key=lambda r: (-r[0], -r[1], r[2]))
                normal_gain = round(value-baseline, 10)
                end_probability = -negative_probability
        scores = dict(normal_gain=normal_gain, pitcher_gain=pitcher_gain, normal_candidate_id=normal_id,
                      normal_role_cost=role_cost, normal_dh_end_probability=end_probability)
        # 同点はDHなし、通常DHと兼任の改善量が同じなら通常DHを優先する。
        if normal_gain > minimum_batting_gain and (not two_way or normal_gain >= pitcher_gain):
            return DHSelection('normal', 'projected_lineup_improvement', **scores)
        if two_way and pitcher_gain > minimum_batting_gain:
            return DHSelection('pitcher', 'retain_starter_bat', **scores)
        return DHSelection('none', 'insufficient_players' if len(players) < 10 else
                           'not_two_way_bat' if not two_way and pitcher_gain > minimum_batting_gain else
                           'marginal_batting_gain' if max(normal_gain, pitcher_gain if two_way else 0) > 0 else 'no_batting_gain',
                           **scores)

    @staticmethod
    def _forecast_dh_lineup(lineup, pitcher_id, dh_id, values):
        defense = tuple(DefensiveAssignment(a.defensive_position, a.player_id)
                        for a in lineup.defense or lineup.entries)
        entries = tuple(replace(e, player_id=dh_id, defensive_position='DH', selection_score=values[dh_id])
                        if e.player_id == pitcher_id else e for e in lineup.entries)
        return StartingLineup(lineup.school_id, lineup.reference_year, entries, defense, dh_id)

    @staticmethod
    def _forecast_batting(lineup, forecast, values):
        # 配置の遷移は能力値・学校IDから独立。同じ役割構造だけを再利用し、
        # 各試合の選手ID・能力・球数・選択結果をキャッシュへ入れない。
        identities = {a.defensive_position: a.player_id for a in lineup.defense or lineup.entries}
        roles = {pid: pos for pos, pid in identities.items()}
        active = [forecast[0]] + [p for p in forecast[1:] if p.batting_share > 0]
        for index, pitching in enumerate(active):
            roles.setdefault(pitching.player_id, f'relief_{index}')
        dh = lineup.designated_hitter_id
        if dh is not None:
            roles.setdefault(dh, 'designated_hitter')
        batting_path, ended = _forecast_batting_roles(
            lineup.reference_year, roles.get(dh), tuple(roles[p.player_id] for p in active))
        role_values = {role: values[pid] for pid, role in roles.items()}
        expected = sum(p.batting_share * sum(role_values[role] for role in bats)
                       for p, bats in zip(active, batting_path))
        return expected, active[ended].appearance_probability if ended is not None else 0.0


    def _normal_designated_hitter(self, players, used, selection_grade_bias):
        return min((p for p in players if p.player_id not in used), key=lambda p: (
            -(self._batting_composite(p) + selection_grade_bias * (2-p.academic_year)), p.player_id))

    def select_starting_lineup(
        self,
        snapshots: Iterable[PlayerAbilitySnapshot],
        *,
        selection_grade_bias: float = 0.0,
        dh_mode: str = "none",
        starting_pitcher_id: str | None = None,
        designated_hitter_id: str | None = None,
        order_style: BattingOrderStyle | None = None,
        form_bonus: Mapping[str, float] | None = None,
    ) -> StartingLineup:
        """``order_style`` は監督の打順の型（None なら打てる順）。``form_bonus`` は監督が見た
        調子の加点（選手ID → 点）。投手以外の先発の選考と打順に足す。"""
        players = list(snapshots)
        form_bonus = form_bonus or {}
        school_id, reference_year, *_ = self._validate_source(players)
        if dh_mode not in ('none', 'normal', 'pitcher'):
            raise ValueError('unknown DH mode')
        if designated_hitter_id is not None and dh_mode != 'normal':
            raise ValueError('explicit DH candidate requires normal mode')
        if dh_mode == 'none' and starting_pitcher_id is not None:
            raise ValueError('explicit starter selection is for DH modes; no-DH uses existing staff selection')
        if starting_pitcher_id is not None and starting_pitcher_id not in {p.player_id for p in players}:
            raise ValueError('starting pitcher is not available')
        if dh_mode == 'normal' and len(players) < 10:
            raise ValueError('normal DH requires ten available players')
        if dh_mode == 'pitcher' and starting_pitcher_id is None:
            pitchers = [p for p in players if p.primary_position == 'P']
            if not pitchers:
                raise ValueError('pitcher/DH selection requires a pitcher')
            # 両能力の低い側を優先して比べ、片方だけ優れた選手へ偏らせない。
            # 既存の合成値を使う明示選考であり、兼任の使用率は決めない。
            starting_pitcher_id = min(pitchers, key=lambda p: (
                -min(self._batting_composite(p), self._pitcher_quality(p)),
                -self._pitcher_quality(p), -self._batting_composite(p), p.player_id)).player_id

        picked = self._starting_picks(players, school_id, selection_grade_bias, form_bonus,
                                      starting_pitcher_id)
        used = {player.player_id for player in picked.values()}
        chosen: list[tuple[str, PlayerAbilitySnapshot, float]] = [
            (
                position,
                picked[position],
                self._selection_score(picked[position], position),
            )
            for position in STARTING_POSITIONS
        ]
        defense = ()
        dh_id = None
        if dh_mode != 'none':
            defense = tuple(DefensiveAssignment(pos, picked[pos].player_id) for pos in STARTING_POSITIONS)
            if designated_hitter_id is not None:
                pool = [p for p in players if p.player_id == designated_hitter_id and p.player_id not in used]
                if len(pool) != 1:
                    raise ValueError('explicit DH candidate must be available and outside defense')
                dh = pool[0]
            else:
                dh = (picked['P'] if dh_mode == 'pitcher' else
                      self._normal_designated_hitter(players, used, selection_grade_bias))
            dh_id = dh.player_id
            chosen[0] = ('DH', dh, self._batting_composite(dh))

        batting_order = {
            player.player_id: index
            for index, player in enumerate(
                self._batting_order([player for _, player, _ in chosen], order_style, form_bonus), start=1)
        }
        entries = tuple(
            LineupEntry(
                batting_order=batting_order[player.player_id],
                defensive_position=position,
                player_id=player.player_id,
                selection_score=round(score, 4),
            )
            for position, player, score in chosen
        )
        lineup = StartingLineup(
            school_id=school_id,
            reference_year=reference_year,
            entries=entries,
            defense=defense,
            designated_hitter_id=dh_id,
        )
        validate_starting_lineup(lineup)
        return lineup

    def _starting_picks(self, players, school_id, selection_grade_bias, form_bonus,
                        starting_pitcher_id) -> dict[str, PlayerAbilitySnapshot]:
        """守備位置ごとの先発（打順・DHの前の部分）。同じ選手・同じ条件なら覚えておいた選び方を
        使い回す（1試合の中で、DHの比較・DHの先発・試合の開始で何度も選ばないため）。

        先発投手を指定しなくても、本職の投手から選んだ先発は、その投手を指定したときと同じ。"""
        memo = self.__dict__.setdefault("_picks_memo", {})
        memo_key = (tuple(map(id, players)), selection_grade_bias,
                    tuple(sorted(form_bonus.items())), starting_pitcher_id)
        held = memo.get(memo_key)
        # 選手そのものも持つので、捨てられた選手の番号が別の選手に使われても取り違えない
        if held is not None and all(a is b for a, b in zip(held[0], players)):
            return dict(held[1])

        def best(position, pool, *, prefer_aptitude=False):
            def key(player):
                score = self._selection_score(player, position)
                bias = selection_grade_bias * (2 - player.academic_year)
                # 投手陣は実能力順という既存契約を維持し、同点時だけ学年で選ぶ。
                if position == "P":
                    return (-score, -bias, player.player_id)
                aptitude = -player.aptitude(position) if prefer_aptitude else 0
                return (aptitude, -(score + bias + form_bonus.get(player.player_id, 0.0)), player.player_id)
            return min(
                pool,
                key=key,
            )

        # 本職の選手がいる守備位置から決め、いない位置は残りの選手から
        # 適性で回す（部員が少ないとき）。投手がいなければ肩の強い野手が投げる。
        picked: dict[str, PlayerAbilitySnapshot] = {}
        used: set[str] = set()
        backup_target = self.params["small_roster"].get("backup_aptitude_target")
        backup_floor = self.params["small_roster"].get("backup_aptitude_floor")
        importance = self.params["defense"]["position_importance"]

        def defense_at(player, position):
            return self._defense_composite(player, position) * float(importance[position])

        if starting_pitcher_id is not None:
            picked['P'] = next(p for p in players if p.player_id == starting_pitcher_id)
            used.add(starting_pitcher_id)
        for position in STARTING_POSITIONS:
            if position in picked:
                continue
            pool = [
                player for player in players
                if player.primary_position == position and player.player_id not in used
            ]
            if pool:
                player = best(position, pool)
                picked[position] = player
                used.add(player.player_id)
        for position in STARTING_POSITIONS:
            if position in picked:
                continue
            pool = [
                player for player in players
                if player.player_id not in used
            ]
            if not pool:
                raise ValueError(
                    f"{school_id}: not enough players for {position}"
                )
            if position == "P":
                player = min(
                    pool,
                    key=lambda p: (-p.arm_strength, p.player_id),
                )
            else:
                nonpitchers = [
                    p for p in pool if p.primary_position != "P"
                ]
                eligible = nonpitchers or pool
                trained = [p for p in eligible if p.aptitude(position) >= backup_floor] if backup_floor else []
                player = best(position, trained or eligible, prefer_aptitude=backup_target is not None and not trained)
                if position != "C" and backup_target is not None and player.aptitude(position) < backup_target:
                    # 直接の代役より両方の適性が高く、適性合計とチーム守備力も保てる場合だけ入れ替える。
                    weakest = player.aptitude(position)
                    direct_defense = defense_at(player, position)
                    options = (
                        (min(starter.aptitude(position), reserve.aptitude(other)),
                         starter.aptitude(position) + reserve.aptitude(other), other, reserve)
                        for other, starter in picked.items() if other not in ("P", "C")
                        for reserve in eligible
                        if starter.aptitude(position) > weakest and reserve.aptitude(other) > weakest
                        and starter.aptitude(position) + reserve.aptitude(other) >= starter.aptitude(other) + weakest
                        and defense_at(starter, position) + defense_at(reserve, other)
                        >= defense_at(starter, other) + direct_defense
                    )
                    swap = max(options, key=lambda x: (x[0], x[1], x[2], x[3].player_id), default=None)
                    if swap is not None:
                        _, _, other, reserve = swap
                        player, picked[other] = picked[other], reserve
                        used.add(reserve.player_id)
            picked[position] = player
            used.add(player.player_id)
        if len(memo) >= 256:
            memo.clear()
        memo[memo_key] = (tuple(players), dict(picked))
        if starting_pitcher_id is None and picked["P"].primary_position == "P":
            memo[memo_key[:3] + (picked["P"].player_id,)] = memo[memo_key]
        return picked

    def select_pitching_staff(
        self,
        snapshots: Iterable[PlayerAbilitySnapshot],
        *,
        selection_grade_bias: float = 0.0,
        form_bonus: Mapping[str, float] | None = None,
    ) -> PitchingStaff:
        """``form_bonus`` は先発の選考と同じもの。投手がいないとき、先発で投げる野手を
        先発の選考と同じ条件で決める（調子の加点で野手の先発が変わると、余って投げる選手も変わる）。"""
        players = list(snapshots)
        school_id, reference_year, *_ = self._validate_source(players)
        pitchers = [
            player for player in players if player.primary_position == "P"
        ]
        if not pitchers:
            # 投手がいなければ、先発で投げる野手だけで投手陣をつくる。
            lineup = self.select_starting_lineup(
                players, selection_grade_bias=selection_grade_bias, form_bonus=form_bonus)
            by_id = {player.player_id: player for player in players}
            pitchers = [by_id[lineup.player_for_position("P")]]

        ranked = sorted(
            pitchers,
            key=lambda player: (
                -self._pitcher_quality(player),
                -selection_grade_bias * (2 - player.academic_year),
                player.player_id,
            ),
        )
        role_names = ("ace", "second", "third")
        entries: list[PitchingStaffEntry] = []
        for index, player in enumerate(ranked, start=1):
            role = (
                role_names[index - 1]
                if index <= len(role_names)
                else f"depth_{index - len(role_names)}"
            )
            entries.append(
                PitchingStaffEntry(
                    order=index,
                    role=role,
                    player_id=player.player_id,
                    quality=round(self._pitcher_quality(player), 4),
                )
            )

        staff = PitchingStaff(
            school_id=school_id,
            reference_year=reference_year,
            entries=tuple(entries),
        )
        validate_pitching_staff(staff)
        return staff

    def generate(
        self,
        snapshots: Iterable[PlayerAbilitySnapshot],
        *,
        selection_grade_bias: float = 0.0,
        dh_mode: str = "none",
        starting_pitcher_id: str | None = None,
        designated_hitter_id: str | None = None,
        order_style: BattingOrderStyle | None = None,
        form_bonus: Mapping[str, float] | None = None,
    ) -> TeamStrengthSnapshot:
        players = list(snapshots)
        (
            school_id,
            reference_year,
            generation_seed,
            generation_sha,
            intake_config_id,
            intake_config_revision,
            intake_config_sha,
        ) = self._validate_source(players)
        lineup = self.select_starting_lineup(
            players, selection_grade_bias=selection_grade_bias,
            dh_mode=dh_mode, starting_pitcher_id=starting_pitcher_id, designated_hitter_id=designated_hitter_id,
            order_style=order_style, form_bonus=form_bonus)
        staff = self.select_pitching_staff(
            players, selection_grade_bias=selection_grade_bias, form_bonus=form_bonus)
        by_id = {player.player_id: player for player in players}
        starters = [by_id[entry.player_id] for entry in lineup.entries]

        contact_strength = fmean(
            float(player.contact) for player in starters
        )
        power_strength = fmean(
            float(player.power) for player in starters
        )
        plate_discipline = fmean(
            float(player.plate_discipline) for player in starters
        )
        strikeout_resistance = fmean(
            float(player.strikeout_resistance) for player in starters
        )
        speed_strength = fmean(
            float(player.speed) for player in starters
        )

        starter_ids = set(lineup.starter_ids)
        nonstarters = [
            player
            for player in players
            if player.player_id not in starter_ids
        ]
        bench_weights = self.params["batting"]["bench_depth"][
            "composite_weights"
        ]
        bench_ranked = sorted(
            nonstarters,
            key=lambda player: (
                -_weighted(
                    {
                        ability_id: float(player.ability(ability_id))
                        for ability_id in bench_weights
                    },
                    bench_weights,
                ),
                player.player_id,
            ),
        )
        # 控えが3人に満たない分は最低値として数える。
        bench_values = [
            _weighted(
                {
                    ability_id: float(player.ability(ability_id))
                    for ability_id in bench_weights
                },
                bench_weights,
            )
            for player in bench_ranked[:3]
        ]
        bench_values += [
            float(self.params["small_roster"]["missing_bench_value"])
        ] * (3 - len(bench_values))
        bench_depth = fmean(bench_values)

        batting_values = {
            "contact": contact_strength,
            "power": power_strength,
            "plate_discipline": plate_discipline,
            "strikeout_resistance": strikeout_resistance,
            "speed": speed_strength,
            "bench_depth": bench_depth,
        }
        batting_strength = _weighted(
            batting_values,
            self.params["batting"]["lineup_weights"],
        )

        discipline_strength = (
            plate_discipline + strikeout_resistance
        ) / 2.0
        running_strength = fmean(
            self._running_composite(player) for player in starters
        )

        defense_strength = self.defense_for_alignment(
            by_id, ((e.defensive_position, e.player_id) for e in lineup.defense or lineup.entries),
        )

        qualities = [entry.quality for entry in staff.entries]
        # 投手が3人に満たない分は、野手が投げるものとして扱う。
        emergency = float(
            self.params["small_roster"]["emergency_pitcher_quality"]
        )
        qualities += [emergency] * max(0, 3 - len(qualities))
        remaining_depth = (
            fmean(qualities[3:])
            if len(qualities) > 3
            else qualities[-1]
        )
        staff_values = {
            "ace": qualities[0],
            "second": qualities[1],
            "third": qualities[2],
            "remaining_depth": remaining_depth,
        }
        pitching_strength = _weighted(
            staff_values,
            self.params["pitching"]["staff_weights"],
        )
        non_ace_weight = sum(
            float(weight)
            for role, weight in self.params["pitching"][
                "staff_weights"
            ].items()
            if role != "ace"
        )
        if non_ace_weight <= 0:
            raise ValueError(
                "pitching non-ace staff weight must be positive"
            )
        pitching_depth_strength = (
            sum(
                staff_values[role] * float(weight)
                for role, weight in self.params["pitching"][
                    "staff_weights"
                ].items()
                if role != "ace"
            )
            / non_ace_weight
        )
        bullpen_strength = fmean(qualities[2:])

        config_id, config_revision, config_sha = self._config_fields(
            self.team_config
        )
        snapshot = TeamStrengthSnapshot(
            school_id=school_id,
            reference_year=reference_year,
            generation_seed=generation_seed,
            roster_size=len(players),
            team_config_id=config_id,
            team_config_revision=config_revision,
            team_config_sha256=config_sha,
            player_generation_sha256=generation_sha,
            starting_lineup=lineup,
            pitching_staff=staff,
            batting_strength=_round_strength(batting_strength),
            contact_strength=_round_strength(contact_strength),
            power_strength=_round_strength(power_strength),
            discipline_strength=_round_strength(discipline_strength),
            running_strength=_round_strength(running_strength),
            defense_strength=_round_strength(defense_strength),
            ace_strength=_round_strength(qualities[0]),
            pitching_depth_strength=_round_strength(
                pitching_depth_strength
            ),
            bullpen_strength=_round_strength(bullpen_strength),
            pitching_strength=_round_strength(pitching_strength),
            school_intake_config_id=intake_config_id,
            school_intake_config_revision=intake_config_revision,
            school_intake_config_sha256=intake_config_sha,
        )
        validate_team_strength_snapshot(snapshot)
        return snapshot

    @staticmethod
    def _validate_source(
        players: list[PlayerAbilitySnapshot],
    ) -> tuple[
        str,
        int,
        int,
        str,
        str | None,
        int | None,
        str | None,
    ]:
        if len(players) < 9:
            raise ValueError(
                "team strength requires at least 9 player snapshots"
            )
        school_ids = {player.school_id for player in players}
        years = {player.reference_year for player in players}
        seeds = {player.generation_seed for player in players}
        generation_shas = {
            player.generation_sha256 for player in players
        }
        intake_ids = {
            getattr(player, "intake_config_id", None)
            for player in players
        }
        intake_revisions = {
            getattr(player, "intake_config_revision", None)
            for player in players
        }
        intake_shas = {
            getattr(player, "intake_config_sha256", None)
            for player in players
        }
        player_ids = [player.player_id for player in players]
        if len(school_ids) != 1:
            raise ValueError(
                "player snapshots must belong to one school"
            )
        if len(years) != 1:
            raise ValueError(
                "player snapshots must share reference_year"
            )
        if len(seeds) != 1:
            raise ValueError(
                "player snapshots must share generation_seed"
            )
        if len(generation_shas) != 1:
            raise ValueError(
                "player snapshots must share generation config"
            )
        if (
            len(intake_ids) != 1
            or len(intake_revisions) != 1
            or len(intake_shas) != 1
        ):
            raise ValueError(
                "player snapshots must share school intake config"
            )
        if len(player_ids) != len(set(player_ids)):
            raise ValueError(
                "duplicate player_id in team strength input"
            )
        return (
            next(iter(school_ids)),
            next(iter(years)),
            next(iter(seeds)),
            next(iter(generation_shas)),
            next(iter(intake_ids)),
            next(iter(intake_revisions)),
            next(iter(intake_shas)),
        )

    def iter_all_schools(
        self,
        repo: DataRepository,
        reference_year: int,
        base_seed: int,
        *,
        roster_generator: PlayerRosterGenerator | None = None,
        ability_generator: PlayerAbilityGenerator | None = None,
    ) -> Iterator[TeamStrengthSnapshot]:
        roster_generator = (
            roster_generator or PlayerRosterGenerator()
        )
        if ability_generator is None:
            from .school_intake import SchoolAwarePlayerAbilityGenerator

            ability_generator = SchoolAwarePlayerAbilityGenerator(
                self.config_dir
            )
        for roster in roster_generator.iter_all_rosters(
            repo,
            reference_year,
            base_seed,
        ):
            abilities = list(
                ability_generator.iter_roster(
                    roster.players,
                    reference_year,
                    base_seed,
                )
            )
            yield self.generate(abilities)


def validate_starting_lineup(lineup: StartingLineup) -> None:
    if len(lineup.entries) != 9:
        raise ValueError(
            f"{lineup.school_id}: starting lineup must contain 9 players"
        )
    positions = [entry.defensive_position for entry in lineup.entries]
    if lineup.designated_hitter_id is None:
        if set(positions) != set(STARTING_POSITIONS):
            raise ValueError(f"{lineup.school_id}: starting positions mismatch")
    else:
        if set(positions) != (set(STARTING_POSITIONS) - {"P"}) | {"DH"}:
            raise ValueError("DH batting lineup must contain eight fielders and DH")
        dh = next(e.player_id for e in lineup.entries if e.defensive_position == "DH")
        if dh != lineup.designated_hitter_id or not lineup.defense:
            raise ValueError("DH declaration and independent defense are required")
    if lineup.defense:
        defense = {a.defensive_position: a.player_id for a in lineup.defense}
        if len(lineup.defense) != 9 or set(defense) != set(STARTING_POSITIONS):
            raise ValueError("starting defense must contain nine positions")
        if len(set(defense.values())) != 9:
            raise ValueError("duplicate starting defender")
        for e in lineup.entries:
            if e.defensive_position != "DH" and defense.get(e.defensive_position) != e.player_id:
                raise ValueError("starting batting role differs from defense")
        if lineup.designated_hitter_id in defense.values() and defense['P'] != lineup.designated_hitter_id:
            raise ValueError("only the starting pitcher may also be DH")
    if any(not isinstance(pid, str) or not pid.strip() for pid in lineup.starter_ids):
        raise ValueError("starter IDs must be nonempty strings")
    player_ids = [entry.player_id for entry in lineup.entries]
    if len(player_ids) != len(set(player_ids)):
        raise ValueError(
            f"{lineup.school_id}: duplicate starter"
        )
    if any(type(entry.batting_order) is not int for entry in lineup.entries):
        raise ValueError('batting order must be integer 1..9')
    orders = sorted(
        entry.batting_order for entry in lineup.entries
    )
    if orders != list(range(1, 10)):
        raise ValueError(
            f"{lineup.school_id}: batting order must be 1..9"
        )


def validate_pitching_staff(staff: PitchingStaff) -> None:
    if not staff.entries:
        raise ValueError(
            f"{staff.school_id}: pitching staff requires a pitcher"
        )
    orders = [entry.order for entry in staff.entries]
    if orders != list(range(1, len(staff.entries) + 1)):
        raise ValueError(
            f"{staff.school_id}: pitching staff order mismatch"
        )
    player_ids = [entry.player_id for entry in staff.entries]
    if len(player_ids) != len(set(player_ids)):
        raise ValueError(
            f"{staff.school_id}: duplicate pitcher"
        )
    qualities = [entry.quality for entry in staff.entries]
    if any(
        not 1.0 <= value <= 100.0
        for value in qualities
    ):
        raise ValueError(
            f"{staff.school_id}: pitching quality out of range"
        )
    if qualities != sorted(qualities, reverse=True):
        raise ValueError(
            f"{staff.school_id}: pitching staff must be quality ordered"
        )
    if staff.entries[0].role != "ace":
        raise ValueError(
            f"{staff.school_id}: first pitcher must be ace"
        )


def validate_team_strength_snapshot(
    snapshot: TeamStrengthSnapshot,
) -> None:
    if snapshot.roster_size < 9:
        raise ValueError(
            f"{snapshot.school_id}: roster_size too small"
        )
    validate_starting_lineup(snapshot.starting_lineup)
    validate_pitching_staff(snapshot.pitching_staff)
    if snapshot.starting_lineup.school_id != snapshot.school_id:
        raise ValueError(
            "starting lineup school_id mismatch"
        )
    if snapshot.pitching_staff.school_id != snapshot.school_id:
        raise ValueError(
            "pitching staff school_id mismatch"
        )
    lineup_pitcher = snapshot.starting_lineup.player_for_position(
        "P"
    )
    # DHを明示した試合は打撃適性や実先発指定も選考へ使う。投手陣の能力順は維持する。
    if (snapshot.starting_lineup.designated_hitter_id is None
            and lineup_pitcher != snapshot.pitching_staff.ace_player_id):
        raise ValueError(
            f"{snapshot.school_id}: lineup pitcher must match pitching staff ace"
        )
    for metric in TEAM_STRENGTH_METRICS:
        value = getattr(snapshot, metric)
        if not 1.0 <= value <= 100.0:
            raise ValueError(
                f"{snapshot.school_id}: invalid {metric}={value}"
            )


def write_team_strength_csv(
    snapshots: Iterable[TeamStrengthSnapshot],
    path: str | Path,
) -> dict:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "school_id",
        "reference_year",
        "generation_seed",
        "roster_size",
        "team_config_id",
        "team_config_revision",
        "team_config_sha256",
        "player_generation_sha256",
        "school_intake_config_id",
        "school_intake_config_revision",
        "school_intake_config_sha256",
        *TEAM_STRENGTH_METRICS,
        "starting_lineup_json",
        "pitching_staff_json",
    ]
    count = 0
    with output.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
        )
        writer.writeheader()
        for snapshot in snapshots:
            validate_team_strength_snapshot(snapshot)
            row = {
                key: getattr(snapshot, key)
                for key in fieldnames
                if hasattr(snapshot, key)
            }
            row["starting_lineup_json"] = json.dumps(
                snapshot.starting_lineup.to_dict(),
                ensure_ascii=False,
                sort_keys=True,
            )
            row["pitching_staff_json"] = json.dumps(
                snapshot.pitching_staff.to_dict(),
                ensure_ascii=False,
                sort_keys=True,
            )
            writer.writerow(row)
            count += 1
    return {
        "team_count": count,
        "output": str(output),
    }



@lru_cache(maxsize=256)
def _forecast_batting_roles(reference_year, dh_role, pitching_roles):
    """既存の交代操作で役割だけを再生する。個別試合の状態は共有しない。"""
    from .match_state import TeamMatchState
    defense = tuple(DefensiveAssignment(pos, pos) for pos in STARTING_POSITIONS)
    entries = tuple(LineupEntry(index, 'DH' if pos == 'P' and dh_role is not None else pos,
                               dh_role if pos == 'P' and dh_role is not None else pos, 0)
                    for index, pos in enumerate(STARTING_POSITIONS, 1))
    lineup = StartingLineup('__dh_forecast__', reference_year, entries,
                            defense if dh_role is not None else (), dh_role)
    available = set(STARTING_POSITIONS) | set(pitching_roles) | ({dh_role} if dh_role else set())
    state = TeamMatchState(lineup, available, available_player_ids=available, actual_pitcher_id='P')
    path, disappearance = [], None
    for index, pitcher in enumerate(pitching_roles):
        old_dh = state.designated_hitter_id
        if index:
            state.relieve_pitcher(pitcher)
        if old_dh is not None and state.designated_hitter_id is None:
            disappearance = index
        path.append(tuple(s.player_id for s in state.batting_order))
    return tuple(path), disappearance
