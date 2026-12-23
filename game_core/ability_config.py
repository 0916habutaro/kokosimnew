from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class ConfigDocument:
    path: Path
    config_id: str
    revision: int
    status: str
    canonical_sha256: str
    payload: dict[str, Any]


def canonical_config_sha256(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def load_config(
    path: str | Path,
    *,
    expected_config_id: str | None = None,
) -> ConfigDocument:
    config_path = Path(path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{config_path}: top level must be an object")

    for key in ("config_id", "revision", "status"):
        if key not in payload:
            raise ValueError(f"{config_path}: missing {key}")

    config_id = str(payload["config_id"])
    if expected_config_id and config_id != expected_config_id:
        raise ValueError(
            f"{config_path}: expected config_id={expected_config_id}, "
            f"got {config_id}"
        )

    revision = payload["revision"]
    if not isinstance(revision, int) or revision < 1:
        raise ValueError(f"{config_path}: revision must be integer >= 1")

    status = str(payload["status"])
    if not status:
        raise ValueError(f"{config_path}: status is required")

    return ConfigDocument(
        path=config_path,
        config_id=config_id,
        revision=revision,
        status=status,
        canonical_sha256=canonical_config_sha256(payload),
        payload=payload,
    )


def _require_number(value: Any, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{label}: numeric value required")
    return float(value)


def _require_probability_weights(
    weights: Mapping[str, Any],
    label: str,
    *,
    tolerance: float = 1e-9,
) -> None:
    if not weights:
        raise ValueError(f"{label}: weights must not be empty")
    values = []
    for key, value in weights.items():
        number = _require_number(value, f"{label}.{key}")
        if number < 0:
            raise ValueError(f"{label}.{key}: must be >= 0")
        values.append(number)
    if abs(sum(values) - 1.0) > tolerance:
        raise ValueError(
            f"{label}: normalized weights must sum to 1.0; got {sum(values)}"
        )


def validate_ability_catalog(document: ConfigDocument) -> None:
    payload = document.payload
    abilities = payload.get("abilities")
    if not isinstance(abilities, list) or not abilities:
        raise ValueError("ability catalog: abilities must be a non-empty list")

    ids: list[str] = []
    value_types = payload.get("value_types")
    if not isinstance(value_types, dict) or not value_types:
        raise ValueError("ability catalog: value_types must be defined")

    for item in abilities:
        if not isinstance(item, dict):
            raise ValueError("ability catalog: each ability must be an object")
        for key in (
            "ability_id",
            "subject",
            "value_type",
            "definition_ja",
            "used_for",
            "not_for",
        ):
            if key not in item:
                raise ValueError(
                    f"ability catalog: missing {key} in {item!r}"
                )
        ability_id = str(item["ability_id"])
        ids.append(ability_id)
        if item["value_type"] not in value_types:
            raise ValueError(
                f"{ability_id}: unknown value_type {item['value_type']}"
            )

    if len(ids) != len(set(ids)):
        raise ValueError("ability catalog: duplicate ability_id")


def validate_ability_scale(document: ConfigDocument) -> None:
    payload = document.payload
    scalar = payload.get("scalar_scale")
    if not isinstance(scalar, dict):
        raise ValueError("ability scale: scalar_scale is required")

    scale_min = int(scalar["min"])
    scale_max = int(scalar["max"])
    if (scale_min, scale_max) != (1, 100):
        raise ValueError("ability scale v1 must use 1..100")

    bands = payload.get("display_bands")
    if not isinstance(bands, list) or not bands:
        raise ValueError("ability scale: display_bands is required")

    covered: dict[int, str] = {}
    for band in bands:
        grade = str(band["grade"])
        low = int(band["min"])
        high = int(band["max"])
        if low > high:
            raise ValueError(f"display band {grade}: min > max")
        for value in range(low, high + 1):
            if value in covered:
                raise ValueError(
                    f"display band overlap at {value}: "
                    f"{covered[value]} / {grade}"
                )
            covered[value] = grade

    expected = set(range(scale_min, scale_max + 1))
    if set(covered) != expected:
        missing = sorted(expected - set(covered))
        extra = sorted(set(covered) - expected)
        raise ValueError(
            f"display bands must cover 1..100; missing={missing}, extra={extra}"
        )


def validate_player_generation(
    document: ConfigDocument,
    *,
    catalog: ConfigDocument,
) -> None:
    payload = document.payload
    catalog_ids = {
        str(item["ability_id"])
        for item in catalog.payload["abilities"]
    }

    grade_adjustment = payload.get("grade_adjustment")
    if set(grade_adjustment or {}) != {"1", "2", "3"}:
        raise ValueError(
            "player generation: grade_adjustment must define 1/2/3"
        )

    sections = (
        "batter_abilities",
        "catcher_only_abilities",
        "pitcher_abilities",
    )
    referenced: set[str] = set()
    for section_name in sections:
        section = payload.get(section_name)
        if not isinstance(section, dict) or not section:
            raise ValueError(
                f"player generation: {section_name} must be non-empty"
            )
        referenced.update(section)
        for ability_id, params in section.items():
            if ability_id not in catalog_ids:
                raise ValueError(
                    f"player generation: unknown ability_id {ability_id}"
                )
            if not isinstance(params, dict):
                raise ValueError(
                    f"player generation: {ability_id} params must be object"
                )
            stddev = _require_number(
                params.get("stddev"),
                f"{section_name}.{ability_id}.stddev",
            )
            if stddev <= 0:
                raise ValueError(
                    f"{section_name}.{ability_id}.stddev must be > 0"
                )

    required = {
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
        "catching",
        "game_calling",
        "velocity_kmh",
        "control",
        "stamina",
        "stuff",
        "strikeout",
        "groundball",
        "composure",
        "quick",
    }
    if not required.issubset(referenced):
        raise ValueError(
            "player generation: required scalar abilities are missing "
            f"{sorted(required - referenced)}"
        )

    aptitude = payload.get("position_aptitude")
    if not isinstance(aptitude, dict):
        raise ValueError("player generation: position_aptitude required")
    if document.revision >= 6 or "transfer" in aptitude:
        from .roster_size import POSITIONS

        transfer = aptitude.get("transfer")
        if not (isinstance(transfer, dict) and set(transfer) == set(POSITIONS)
                and all(isinstance(rates, dict) and set(rates) <= set(POSITIONS) - {position, "P"}
                        and all(type(rate) in (int, float) and 0 < rate <= 1 for rate in rates.values())
                        for position, rates in transfer.items())):
            raise ValueError("player generation: invalid aptitude transfer rates")
        if not (type(aptitude.get("transfer_stddev")) in (int, float)
                and 0 <= aptitude["transfer_stddev"] <= 100
                and type(aptitude.get("below_primary")) is int and 1 <= aptitude["below_primary"] < 60
                and type(aptitude.get("growth_per_game")) is int and 0 <= aptitude["growth_per_game"] <= 100):
            raise ValueError("player generation: invalid aptitude spread or growth")

    repertoire = payload.get("pitch_repertoire")
    if not isinstance(repertoire, dict):
        raise ValueError("player generation: pitch_repertoire required")
    pitch_types = repertoire.get("pitch_types")
    if not isinstance(pitch_types, list) or len(pitch_types) < 2:
        raise ValueError(
            "player generation: at least two pitch types required"
        )

    school_context = payload.get("school_context")
    if school_context.get("direct_match_strength_bonus") is not False:
        raise ValueError(
            "player generation: direct school match bonus must remain false"
        )

    namespaces = payload.get("rng_namespace_policy")
    if not isinstance(namespaces, dict) or not namespaces:
        raise ValueError("player generation: rng_namespace_policy required")
    if set(namespaces) != {"player"}:
        raise ValueError("player generation: rng namespace keys mismatch")
    template = str(namespaces["player"])
    if not re.search(r"_v\d+:", template) or "{player_id}" not in template:
        raise ValueError("player generation: player namespace must be versioned and per player")



def _share_points(rule: Any, component: str, key: str) -> list[float]:
    """``[[全校の中の順位（下からの割合）, 値], …]`` を確かめ、値だけを返す。"""
    points = rule.get(key) if isinstance(rule, dict) else None
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError(f"school intake: {component}.{key} needs 2 or more [share, value] points")
    values, last = [], -1.0
    for index, point in enumerate(points):
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError(f"school intake: {component}.{key} points must be [share, value]")
        share = _require_number(point[0], f"school_intake.{component}.{key}[{index}][0]")
        if not 0.0 <= share <= 1.0 or share <= last:
            raise ValueError(f"school intake: {component} shares must rise within 0〜1")
        values.append(_require_number(point[1], f"school_intake.{component}.{key}[{index}][1]"))
        last = share
    return values


def validate_school_intake(
    document: ConfigDocument,
    *,
    catalog: ConfigDocument,
) -> None:
    payload = document.payload
    quality = payload.get("quality_model")
    if not isinstance(quality, dict):
        raise ValueError("school intake: quality_model required")

    components = ("program_component", "cohort_component")
    squared_weight_sum = 0.0
    for name in components:
        component = quality.get(name)
        if not isinstance(component, dict):
            raise ValueError(f"school intake: {name} required")
        stddev = _require_number(
            component.get("stddev"),
            f"school_intake.{name}.stddev",
        )
        if stddev <= 0:
            raise ValueError(
                f"school intake: {name}.stddev must be > 0"
            )
        weight = _require_number(
            component.get("weight"),
            f"school_intake.{name}.weight",
        )
        if weight < 0:
            raise ValueError(
                f"school intake: {name}.weight must be >= 0"
            )
        squared_weight_sum += weight * weight

    if abs(squared_weight_sum - 1.0) > 1e-9:
        raise ValueError(
            "school intake: component squared weights must sum to 1.0"
        )

    tail = quality["cohort_component"].get("public_upper_tail")
    if tail is not None:
        if not isinstance(tail, dict):
            raise ValueError("school intake: cohort_component.public_upper_tail must be an object")
        label = "school_intake.cohort_component.public_upper_tail"
        threshold = _require_number(tail.get("threshold_z"), f"{label}.threshold_z")
        weight = _require_number(tail.get("excess_weight"), f"{label}.excess_weight")
        if not 0 <= threshold < float("inf"):
            raise ValueError(f"{label}.threshold_z must be finite and >= 0")
        if not 0 <= weight <= 1:
            raise ValueError(f"{label}.excess_weight must be between 0 and 1")

    private = quality.get("private_component")
    if private is not None:
        values = _share_points(private, "private_component", "z_by_share")
        if min(values) < 0:
            raise ValueError("school intake: private_component values must be >= 0")

    public = quality.get("public_component")
    if public is not None:
        if not isinstance(public, dict) or _require_number(
                public.get("recent_years"), "school_intake.public_component.recent_years") < 1:
            raise ValueError("school intake: public_component.recent_years must be >= 1")
        if not isinstance(public.get("game_entrants_only", False), bool):
            raise ValueError("school intake: public_component.game_entrants_only must be true or false")
        points = public.get("z_by_appearances")
        if not isinstance(points, list) or len(points) < 2:
            raise ValueError("school intake: public_component.z_by_appearances needs 2 or more [count, z] points")
        last = -1.0
        for index, point in enumerate(points):
            if not isinstance(point, list) or len(point) != 2:
                raise ValueError("school intake: public_component.z_by_appearances points must be [count, z]")
            count = _require_number(point[0], f"school_intake.public_component.z_by_appearances[{index}][0]")
            value = _require_number(point[1], f"school_intake.public_component.z_by_appearances[{index}][1]")
            if count <= last or value < 0:
                raise ValueError("school intake: public_component counts must rise and values must be >= 0")
            last = count

    prefecture = quality.get("prefecture_component")
    if prefecture is not None:
        if not isinstance(prefecture, dict) or _require_number(
                prefecture.get("z_per_win_rate"), "school_intake.prefecture_component.z_per_win_rate") < 0:
            raise ValueError("school intake: prefecture_component.z_per_win_rate must be >= 0")
        weights = _share_points(prefecture, "prefecture_component", "weight_by_share")
        if min(weights) < 0:
            raise ValueError("school intake: prefecture_component weights must be >= 0")

    rank = quality.get("rank_component")
    if rank is not None:
        _share_points(rank, "rank_component", "z_by_share")

    clip = quality.get("combined_clip")
    if not isinstance(clip, dict):
        raise ValueError("school intake: combined_clip required")
    clip_min = _require_number(
        clip.get("min"),
        "school_intake.combined_clip.min",
    )
    clip_max = _require_number(
        clip.get("max"),
        "school_intake.combined_clip.max",
    )
    if clip_min >= clip_max:
        raise ValueError(
            "school intake: combined_clip min must be < max"
        )

    adjustment = payload.get("ability_per_talent")
    if not isinstance(adjustment, dict):
        raise ValueError(
            "school intake: ability_per_talent required"
        )
    expected = {
        "batter": {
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
        },
        "catcher": {"catching", "game_calling"},
        "pitcher": {
            "velocity_kmh",
            "control",
            "stamina",
            "stuff",
            "strikeout",
            "groundball",
            "composure",
            "quick",
        },
    }
    catalog_ids = {
        str(item["ability_id"])
        for item in catalog.payload["abilities"]
    }
    for section, expected_ids in expected.items():
        values = adjustment.get(section)
        if not isinstance(values, dict):
            raise ValueError(
                f"school intake: adjustment section {section} required"
            )
        if set(values) != expected_ids:
            raise ValueError(
                f"school intake: {section} adjustment keys mismatch"
            )
        if not set(values).issubset(catalog_ids):
            raise ValueError(
                f"school intake: {section} references unknown ability"
            )
        for ability_id, value in values.items():
            if _require_number(
                value,
                f"school_intake.{section}.{ability_id}",
            ) < 0:
                raise ValueError(
                    f"school intake: {section}.{ability_id} must be >= 0"
                )

    for key in (
        "primary_position_aptitude",
        "pitch_quality",
        "pitch_command",
    ):
        if _require_number(
            adjustment.get(key),
            f"school_intake.{key}",
        ) < 0:
            raise ValueError(f"school intake: {key} must be >= 0")

    talent = payload.get("talent_model")
    if not isinstance(talent, dict):
        raise ValueError("school intake: talent_model required")
    for key in ("school_weight", "player_stddev"):
        if _require_number(talent.get(key), f"school_intake.talent_model.{key}") < 0:
            raise ValueError(f"school intake: talent_model.{key} must be >= 0")
    if "fielder_stddev" in talent and _require_number(
        talent["fielder_stddev"], "school_intake.talent_model.fielder_stddev",
    ) < 0:
        raise ValueError("school intake: talent_model.fielder_stddev must be >= 0")
    if (upper := talent.get("non_prospect_upper")) is not None:
        if not isinstance(upper, dict):
            raise ValueError("school intake: talent_model.non_prospect_upper must be an object")
        _require_number(upper.get("knee_z"), "school_intake.talent_model.non_prospect_upper.knee_z")
        if not 0 <= _require_number(upper.get("weight"), "school_intake.talent_model.non_prospect_upper.weight") <= 1:
            raise ValueError("school intake: talent_model.non_prospect_upper.weight must be in [0, 1]")
        if not isinstance(upper.get("fielders_only", False), bool):
            raise ValueError("school intake: talent_model.non_prospect_upper.fielders_only must be a boolean")
        if _require_number(upper.get("prospect_batting_bonus", 0.0),
                           "school_intake.talent_model.non_prospect_upper.prospect_batting_bonus") < 0:
            raise ValueError("school intake: talent_model.non_prospect_upper.prospect_batting_bonus must be >= 0")
        abilities = upper.get("abilities")
        # 補正が効くのは素質から引く能力（打者・捕手・投手の数値）だけ。守備位置の適性・球種は対象外
        scalar_ids = set().union(*expected.values())
        if not isinstance(abilities, list) or not abilities or not set(abilities) <= scalar_ids:
            raise ValueError(
                "school intake: talent_model.non_prospect_upper.abilities must list batter, catcher or pitcher abilities"
            )
    prospects = talent.get("prospects")
    if not isinstance(prospects, dict):
        raise ValueError("school intake: talent_model.prospects required")
    for key in ("base_mean", "per_z", "max_mean", "bonus_mean", "bonus_stddev"):
        if _require_number(prospects.get(key), f"school_intake.prospects.{key}") < 0:
            raise ValueError(f"school intake: prospects.{key} must be >= 0")
    _require_number(prospects.get("pool_alpha"), "school_intake.prospects.pool_alpha")
    known = set(catalog_ids) | {"pitch_quality", "pitch_command"}
    types = payload.get("player_types")
    if not isinstance(types, dict) or set(types) - {"description_ja"} != {"batter", "pitcher"}:
        raise ValueError("school intake: player_types needs batter and pitcher")
    for group in ("batter", "pitcher"):
        shares = 0.0
        for name, rule in types[group].items():
            shares += _require_number(rule.get("share"), f"school_intake.{group}.{name}.share")
            for part in ("load", "tilt", "noise_scale"):
                values = rule.get(part, {}) if part == "noise_scale" else rule.get(part)
                if not isinstance(values, dict) or not set(values) <= known:
                    raise ValueError(f"school intake: {group}.{name}.{part} unknown ability")
                if part == "noise_scale":
                    for ability, value in values.items():
                        key = f"school_intake.{group}.{name}.noise_scale.{ability}"
                        if _require_number(value, key) < 0:
                            raise ValueError(f"{key} must be >= 0")
            if "lower_soft_cap" in rule:
                limits = rule["lower_soft_cap"]
                pitcher_scalars = set(adjustment["pitcher"]) - {"velocity_kmh"}
                if group != "pitcher" or not isinstance(limits, dict) or not set(limits) <= pitcher_scalars:
                    raise ValueError(f"school intake: {group}.{name}.lower_soft_cap unknown pitcher ability")
                for ability, limit in limits.items():
                    key = f"school_intake.{group}.{name}.lower_soft_cap.{ability}"
                    if not isinstance(limit, dict) or set(limit) != {"knee", "floor"}:
                        raise ValueError(f"{key} needs knee and floor")
                    knee = _require_number(limit["knee"], f"{key}.knee")
                    floor = _require_number(limit["floor"], f"{key}.floor")
                    if not 1 <= floor < knee <= 100:
                        raise ValueError(f"{key} needs 1 <= floor < knee <= 100")
        if abs(shares - 1.0) > 1e-9:
            raise ValueError(f"school intake: {group} type shares must sum to 1.0")

    caps = payload.get("upper_soft_cap") or {}
    if "fielder" in caps:
        rule = caps["fielder"]
        if not isinstance(rule, dict):
            raise ValueError("school intake: upper_soft_cap.fielder needs knee and cap")
        knee = _require_number(rule.get("knee"), "school_intake.upper_soft_cap.fielder.knee")
        cap = _require_number(rule.get("cap"), "school_intake.upper_soft_cap.fielder.cap")
        if not 1 <= knee < cap <= 100:
            raise ValueError("school intake: upper_soft_cap.fielder needs 1 <= knee < cap <= 100")

    rules = payload.get("rules")
    if not isinstance(rules, dict):
        raise ValueError("school intake: rules required")
    # 学校成分は学校の評判から（reputation）か乱数（random）
    if quality["program_component"].get("source", "random") not in ("reputation", "random"):
        raise ValueError(
            "school intake: program_component.source must be reputation or random"
        )
    if rules.get("applied_before_team_strength") is not True:
        raise ValueError(
            "school intake: must be applied before team strength"
        )
    if rules.get("direct_team_strength_bonus") is not False:
        raise ValueError(
            "school intake: direct team strength bonus must remain false"
        )
    if rules.get("cohort_key") != "entry_year":
        raise ValueError(
            "school intake: cohort_key must remain entry_year"
        )

    namespaces = payload.get("rng_namespace_policy")
    if not isinstance(namespaces, dict):
        raise ValueError("school intake: rng_namespace_policy required")
    if set(namespaces) != {"program", "cohort", "prospects", "pool", "player", "priority"}:
        raise ValueError(
            "school intake: rng namespace keys mismatch"
        )
    # 選手ごとの乱数は入学年度・学校・部員番号で分ける（入部人数が変わっても
    # 既にいる選手の能力が変わらない）
    traits = payload.get("platoon_traits")
    if not isinstance(traits, dict) or not {"batter", "pitcher"} <= set(traits):
        raise ValueError("school intake: platoon_traits needs batter and pitcher")
    for group in ("batter", "pitcher"):
        shares = traits[group]
        if set(shares) != {"vs_left_good", "vs_left_bad"} or not all(
                isinstance(v, (int, float)) and 0 <= v <= 1 for v in shares.values()) or sum(shares.values()) > 1:
            raise ValueError(f"school intake: invalid platoon_traits.{group}")
    for key in ("player", "priority"):
        if not all(
            part in str(namespaces[key])
            for part in ("{entry_year}", "{school_id}", "{roster_no}")
        ):
            raise ValueError(
                f"school intake: {key} namespace requires entry_year/school_id/roster_no"
            )
    if "{school_id}" not in str(namespaces["program"]):
        raise ValueError(
            "school intake: program namespace requires school_id"
        )
    if (
        "{school_id}" not in str(namespaces["cohort"])
        or "{entry_year}" not in str(namespaces["cohort"])
    ):
        raise ValueError(
            "school intake: cohort namespace requires school_id/entry_year"
        )
    if not all(part in str(namespaces["pool"]) for part in ("{entry_year}", "{candidate_index}")):
        raise ValueError("school intake: pool namespace requires entry_year/candidate_index")
    if not all("_v1:" in str(value) for value in namespaces.values()):
        raise ValueError(
            "school intake: namespaces must be versioned"
        )

def validate_team_strength(
    document: ConfigDocument,
    *,
    catalog: ConfigDocument,
) -> None:
    payload = document.payload
    small_roster = payload.get("small_roster", {})
    backup_target = small_roster.get("backup_aptitude_target")
    backup_floor = small_roster.get("backup_aptitude_floor")
    if document.revision >= 8 or backup_target is not None or backup_floor is not None:
        if not 1 <= _require_number(backup_target, "team_strength.small_roster.backup_aptitude_target") <= 100:
            raise ValueError("team strength: invalid backup aptitude target")
        if not 1 <= _require_number(backup_floor, "team_strength.small_roster.backup_aptitude_floor") <= backup_target:
            raise ValueError("team strength: invalid backup aptitude floor")
    source_contract = payload.get("source_contract")
    if not isinstance(source_contract, dict):
        raise ValueError("team strength: source_contract required")
    if source_contract.get("direct_school_rating_bonus") is not False:
        raise ValueError(
            "team strength: direct_school_rating_bonus must remain false"
        )

    selection = payload.get("selection")
    if not isinstance(selection, dict):
        raise ValueError("team strength: selection required")
    if set(selection.get("position_player_weights", {})) != {
        "batting", "defense", "running"
    }:
        raise ValueError(
            "team strength: position_player_weights keys mismatch"
        )
    if set(selection.get("catcher_weights", {})) != {
        "batting", "defense"
    }:
        raise ValueError(
            "team strength: catcher_weights keys mismatch"
        )
    _require_probability_weights(
        selection["position_player_weights"],
        "team_strength.selection.position_player_weights",
    )
    _require_probability_weights(
        selection["catcher_weights"],
        "team_strength.selection.catcher_weights",
    )
    _require_probability_weights(
        selection["batting_order_weights"],
        "team_strength.selection.batting_order_weights",
    )
    role_order = selection.get("role_batting_order")
    if not isinstance(role_order, dict):
        raise ValueError("team strength: role_batting_order required")
    for key in ("leadoff_weights", "second_weights", "cleanup_weights", "fourth_weights"):
        _require_probability_weights(
            role_order[key], f"team_strength.selection.role_batting_order.{key}",
        )
    reserve = role_order["leadoff_reserve_power_rank"]
    if not isinstance(reserve, int) or isinstance(reserve, bool) or not 0 <= reserve <= 9:
        raise ValueError("team strength: leadoff_reserve_power_rank must be an integer in 0..9")
    if role_order["neutral_style"] != 50:
        raise ValueError("team strength: role batting order neutral must be 50")
    for key in ("role_share_per_point", "mobility_speed_weight_per_point",
                "small_ball_bunt_weight_per_point"):
        if _require_number(role_order[key], f"team_strength.selection.role_batting_order.{key}") < 0:
            raise ValueError(f"team strength: role_batting_order.{key} must be >= 0")

    _require_probability_weights(
        payload["batting"]["lineup_weights"],
        "team_strength.batting.lineup_weights",
    )
    _require_probability_weights(
        payload["batting"]["bench_depth"]["composite_weights"],
        "team_strength.batting.bench_depth.composite_weights",
    )
    _require_probability_weights(
        payload["running"]["weights"],
        "team_strength.running.weights",
    )
    _require_probability_weights(
        payload["defense"]["player_formula_weights"],
        "team_strength.defense.player_formula_weights",
    )
    _require_probability_weights(
        payload["defense"]["catcher_override"]["weights"],
        "team_strength.defense.catcher_override.weights",
    )
    _require_probability_weights(
        payload["pitching"]["pitcher_quality_weights"],
        "team_strength.pitching.pitcher_quality_weights",
    )
    _require_probability_weights(
        payload["pitching"]["staff_weights"],
        "team_strength.pitching.staff_weights",
    )

    for position, value in payload["defense"]["position_importance"].items():
        if _require_number(
            value,
            f"team_strength.defense.position_importance.{position}",
        ) <= 0:
            raise ValueError(
                f"team strength: {position} importance must be > 0"
            )

    catalog_ids = {
        str(item["ability_id"])
        for item in catalog.payload["abilities"]
    }
    referenced = set(payload["batting"]["lineup_weights"]) - {"bench_depth"}
    referenced |= set(payload["selection"]["batting_order_weights"])
    for key in ("leadoff_weights", "second_weights", "cleanup_weights", "fourth_weights"):
        referenced |= set(payload["selection"]["role_batting_order"][key])
    referenced |= set(
        payload["batting"]["bench_depth"]["composite_weights"]
    )
    referenced |= set(payload["running"]["weights"])
    referenced |= set(payload["defense"]["player_formula_weights"])
    referenced |= set(payload["defense"]["catcher_override"]["weights"])
    referenced |= (
        set(payload["pitching"]["pitcher_quality_weights"])
        - {"velocity_component"}
    )
    unknown = referenced - catalog_ids
    if unknown:
        raise ValueError(
            f"team strength: unknown ability references {sorted(unknown)}"
        )

    rules = payload.get("rules")
    if rules.get("team_strength_is_snapshot_not_school_master") is not True:
        raise ValueError(
            "team strength: snapshot rule must remain true"
        )
    if rules.get(
        "match_simulation_should_use_components_not_single_overall"
    ) is not True:
        raise ValueError(
            "team strength: match simulation must use components"
        )


def load_and_validate_ability_configs(
    config_dir: str | Path,
) -> dict[str, ConfigDocument]:
    root = Path(config_dir)
    catalog = load_config(
        root / "ability_catalog_v1.json",
        expected_config_id="ability_catalog_v1",
    )
    scale = load_config(
        root / "ability_scale_v1.json",
        expected_config_id="ability_scale_v1",
    )
    generation = load_config(
        root / "player_generation_v1.json",
        expected_config_id="player_generation_v1",
    )
    intake = load_config(
        root / "school_intake_v1.json",
        expected_config_id="school_intake_v1",
    )
    team = load_config(
        root / "team_strength_v1.json",
        expected_config_id="team_strength_v1",
    )

    validate_ability_catalog(catalog)
    validate_ability_scale(scale)
    validate_player_generation(generation, catalog=catalog)
    validate_school_intake(intake, catalog=catalog)
    validate_team_strength(team, catalog=catalog)

    return {
        document.config_id: document
        for document in (catalog, scale, generation, intake, team)
    }


def load_ability_growth_groups(config_dir: str | Path) -> dict[str, list[str]]:
    """全能力をちょうど1回ずつ分類した成長設定を読み込む。"""
    from .abilities import BATTER_ABILITIES, CATCHER_ABILITIES, PITCHER_ABILITIES

    path = Path(config_dir) / "ability_growth_groups_v1.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    groups = payload.get("groups") if isinstance(payload, dict) else None
    if not isinstance(groups, dict) or set(groups) != {"physical", "power", "technical"}:
        raise ValueError(f"{path}: groups must contain physical, power and technical")
    for group, names in groups.items():
        if not isinstance(names, list) or not names or not all(isinstance(name, str) for name in names):
            raise ValueError(f"{path}: groups.{group} must be a nonempty list of ability IDs")

    expected = set(BATTER_ABILITIES + CATCHER_ABILITIES + PITCHER_ABILITIES)
    expected.update(("pitch_quality", "pitch_command"))
    counts = Counter(name for names in groups.values() for name in names)
    missing = sorted(expected - counts.keys())
    unknown = sorted(counts.keys() - expected)
    duplicates = sorted(name for name, count in counts.items() if count > 1)
    if missing or unknown or duplicates:
        raise ValueError(f"{path}: missing={missing}, unknown={unknown}, duplicates={duplicates}")
    return groups
