from __future__ import annotations

from collections import defaultdict
from math import ceil, log2
from typing import Dict, Iterable, List, Sequence, Tuple

from .models import CompetitionOutcome, Match, MatchResolution, SeedAssignment, StageExecution
from .randomness import rng_for, shuffled


BYE_LAYOUT_SPREAD = "spread"
BYE_LAYOUT_PAIRED = "paired"
# 不戦勝の置き方（game_definition.md §8）。夏の甲子園は、2回戦から始まる学校
# どうしが2回戦で対戦する形（49校なら1回戦17試合、2回戦16試合）
# 1回戦の勝者どうしが2回戦で当たらないよう、1回戦を2回戦の別々の試合に分ける（神宮大会）
BYE_LAYOUT_SEPARATE = "separate"
BYE_LAYOUTS = {
    "national_championship": BYE_LAYOUT_PAIRED,
    "national_autumn_championship": BYE_LAYOUT_SEPARATE,
}


def bye_layout_for(competition_type: str) -> str:
    return BYE_LAYOUTS.get(competition_type or "", BYE_LAYOUT_SPREAD)


def next_power_of_two(n: int) -> int:
    if n <= 0:
        raise ValueError("entrant count must be positive")
    return 1 if n == 1 else 1 << ceil(log2(n))


def standard_seed_order(bracket_size: int) -> List[int]:
    """Return standard seed numbers by bracket slot for a power-of-two bracket.

    Examples:
      4 -> [1, 4, 3, 2]
      8 -> [1, 8, 5, 4, 3, 6, 7, 2]
    """
    if bracket_size < 1 or bracket_size & (bracket_size - 1):
        raise ValueError("bracket_size must be a positive power of two")
    order = [1]
    size = 1
    while size < bracket_size:
        mirror = size * 2 + 1
        expanded: List[int] = []
        for seed in order:
            expanded.extend([seed, mirror - seed])
        order = expanded
        size *= 2
    return order


def _seed_priority(a: SeedAssignment) -> Tuple[int, int, str, str]:
    tier = (a.seed_tier or "").lower()
    explicit = {
        "seed_rank_1": 1,
        "ordinal_1": 1,
        "seed_rank_2": 2,
        "ordinal_2": 2,
        "seed_rank_3": 3,
        "ordinal_3": 3,
        "seed_rank_4": 4,
        "ordinal_4": 4,
        "best4_seed": 10,
        "best8_seed": 20,
        "best16_seed": 30,
        "protected_seed_pool": 40,
        "other_seed": 50,
    }
    p = explicit.get(tier, 60)
    return (p, int(a.source_rank or 999), a.group_name or "", a.school_id)


def ordered_seed_ids(
    entrants: Sequence[str],
    seed_assignments: Sequence[SeedAssignment],
    annual_seed_order: Sequence[str],
    *,
    base_seed: int,
    namespace: str,
) -> List[str]:
    entrant_set = set(entrants)
    out: List[str] = []
    seen = set()

    for school_id in annual_seed_order:
        if school_id not in entrant_set:
            raise ValueError(f"MAIN seed school is not a MAIN entrant: {school_id}")
        if school_id not in seen:
            seen.add(school_id)
            out.append(school_id)

    remaining = [a for a in seed_assignments if a.school_id in entrant_set and a.school_id not in seen]
    # Stable tier/rank ordering; exact same-tier positions are randomized so simulations
    # do not accidentally encode lexical school_id order as an official seeding rule.
    buckets: Dict[Tuple[int, int, str], List[SeedAssignment]] = defaultdict(list)
    for a in remaining:
        p, rank, group, _ = _seed_priority(a)
        buckets[(p, rank, group)].append(a)
    for key in sorted(buckets):
        bucket = buckets[key]
        ids = [a.school_id for a in bucket]
        ids = shuffled(ids, base_seed, f"{namespace}:seed_bucket:{key}")
        for school_id in ids:
            if school_id not in seen:
                seen.add(school_id)
                out.append(school_id)
    return out


def generate_main_slots(
    entrants: Sequence[str],
    *,
    seed_ids: Sequence[str],
    base_seed: int,
    namespace: str,
    slot_override: Sequence[str] | None = None,
    bye_layout: str = BYE_LAYOUT_SPREAD,
    separation: dict | None = None,
    seed_bye_count: int | None = None,
) -> Tuple[List[str], Dict[str, int]]:
    """Build a fixed power-of-two bracket.

    Empty string denotes a first-round bye. When no exact annual slot override is
    provided, seeds are spread using standard seed positions; byes preferentially sit
    opposite seeded teams, and all remaining teams are reproducibly shuffled.

    ``bye_layout=BYE_LAYOUT_PAIRED``（夏の甲子園）：2回戦から始まる学校どうしが
    2回戦で対戦するよう不戦勝を2つずつ組にし、奇数なら1校だけ1回戦の勝者と
    当たる。組と学校の位置は抽選（乱数）で決める。

    ``bye_layout=BYE_LAYOUT_SEPARATE``（神宮大会）：1回戦の勝者は、2回戦から
    始まる学校と当たる（1回戦の試合を2回戦の別々の試合に分ける）。

    ``separation``（選抜）：同じ都道府県・同じ地区の学校を組み合わせ表の別の
    ゾーン・ブロックに振り分けてから抽選する（``separated_slots``）。

    ``seed_bye_count``：不戦勝を先に付けるのは上位何校のシードまでか（None＝全シード）。
    それより下のシードは、できるだけ1回戦から出す（1回戦免除はシードと別の決まり。
    ``bracket_generation_policies.csv`` の ``seed_bye_count``）。
    """
    teams = list(dict.fromkeys(entrants))
    if len(teams) != len(entrants):
        raise ValueError("duplicate MAIN entrant")
    bracket_size = next_power_of_two(len(teams))
    if (
        separation
        and not (slot_override is not None and len(slot_override))
        and not seed_ids
        and len(teams) == bracket_size
    ):
        slots = separated_slots(teams, base_seed=base_seed, namespace=namespace, **separation)
        if slots is not None:
            return slots, {}
    if (
        bye_layout == BYE_LAYOUT_PAIRED
        and not (slot_override is not None and len(slot_override))
        and not seed_ids
        and bracket_size >= 4
    ):
        return _paired_bye_slots(teams, bracket_size, base_seed, namespace), {}
    if slot_override is not None and len(slot_override):
        slots = list(slot_override)
        if len(slots) != bracket_size:
            raise ValueError(
                f"main_bracket_slots length={len(slots)}; expected bracket_size={bracket_size}"
            )
        nonempty = [x for x in slots if x]
        if len(nonempty) != len(set(nonempty)):
            raise ValueError("main_bracket_slots contains duplicate teams")
        if set(nonempty) != set(teams):
            missing = sorted(set(teams) - set(nonempty))
            extra = sorted(set(nonempty) - set(teams))
            raise ValueError(f"main_bracket_slots entrant mismatch missing={missing} extra={extra}")
        for i in range(0, bracket_size, 2):
            if not slots[i] and not slots[i + 1]:
                raise ValueError("main_bracket_slots cannot contain an empty first-round pair")
        seed_slots = {sid: slots.index(sid) + 1 for sid in seed_ids if sid in nonempty}
        return slots, seed_slots

    slots = [""] * bracket_size
    seed_ids = [x for x in dict.fromkeys(seed_ids) if x in set(teams)]
    seed_order = standard_seed_order(bracket_size)
    seed_no_to_slot = {seed_no: idx for idx, seed_no in enumerate(seed_order, start=1)}
    seed_slots: Dict[str, int] = {}
    for seed_no, school_id in enumerate(seed_ids, start=1):
        if seed_no > bracket_size:
            break
        slot_no = seed_no_to_slot[seed_no]
        slots[slot_no - 1] = school_id
        seed_slots[school_id] = slot_no

    bye_count = bracket_size - len(teams)
    bye_slots = set()

    # Give byes to the strongest available seeds first, without creating empty-empty pairs.
    bye_seeds = seed_ids if seed_bye_count is None else seed_ids[:max(0, seed_bye_count)]
    no_bye_seed_slots = {seed_slots[s] - 1 for s in seed_ids if s not in set(bye_seeds)}
    for school_id in bye_seeds:
        if len(bye_slots) >= bye_count:
            break
        seed_slot_idx = seed_slots[school_id] - 1
        opponent_idx = seed_slot_idx + 1 if seed_slot_idx % 2 == 0 else seed_slot_idx - 1
        if slots[opponent_idx] == "":
            bye_slots.add(opponent_idx)

    # Remaining byes: reserve one slot in an otherwise empty pair. The paired slot will
    # receive a team below, so every first-round pair has at least one participant.
    if len(bye_slots) < bye_count:
        pair_order = list(range(0, bracket_size, 2))
        pair_order = shuffled(pair_order, base_seed, f"{namespace}:bye_pair_order")
        if bye_layout == BYE_LAYOUT_SEPARATE:
            # 後ろの組ほど1回戦の試合になる。2回戦の同じ試合に2つ入らないように選ぶ
            games: dict[int, int] = {}
            for left in reversed(pair_order):
                if len(games) < len(teams) - bracket_size // 2:
                    games.setdefault(left // 4, left)
            pair_order = [p for p in pair_order if p not in games.values()] + list(games.values())
        # 1回戦から出すシードの相手は、ほかに置き場がないときだけ不戦勝にする
        for allow_seed_pairs in (False, True):
            for left in pair_order:
                if len(bye_slots) >= bye_count:
                    break
                right = left + 1
                if left in bye_slots or right in bye_slots:
                    continue
                if not allow_seed_pairs and {left, right} & no_bye_seed_slots:
                    continue
                if slots[left] or slots[right]:
                    # If exactly one side is already occupied, the empty side is safe as a bye.
                    if bool(slots[left]) ^ bool(slots[right]):
                        bye_slots.add(right if slots[left] else left)
                    continue
                bye_slots.add(left)

    if len(bye_slots) != bye_count:
        raise AssertionError(f"could not allocate all byes: {len(bye_slots)}/{bye_count}")

    remaining_teams = [x for x in teams if x not in set(seed_ids)]
    remaining_teams = shuffled(remaining_teams, base_seed, f"{namespace}:unseeded_draw")
    fill_positions = [i for i in range(bracket_size) if not slots[i] and i not in bye_slots]
    if len(fill_positions) != len(remaining_teams):
        raise AssertionError("slot accounting mismatch")
    for i, school_id in zip(fill_positions, remaining_teams):
        slots[i] = school_id

    for i in range(0, bracket_size, 2):
        if not slots[i] and not slots[i + 1]:
            raise AssertionError("generated an empty first-round pair")
    return slots, seed_slots


def _paired_bye_slots(
    teams: Sequence[str], bracket_size: int, base_seed: int, namespace: str,
) -> List[str]:
    """2回戦の組（1回戦2試合分＝4枠）ごとに形を決める。
    BB：不戦勝どうし（2回戦から始まる2校が対戦）、BT：不戦勝の1校と1回戦の勝者、
    TT：1回戦の勝者どうし。

    組み合わせ表の並びは実際の夏の甲子園と同じく、上に BB をまとめ、次に BT
    （2回戦から始まる学校が上、その下に相手の1回戦）、その下に TT。学校の位置は
    抽選（乱数）。"""
    byes = bracket_size - len(teams)
    blocks = bracket_size // 4
    kinds = ["BB"] * (byes // 2) + ["BT"] * (byes % 2)
    kinds += ["TT"] * (blocks - len(kinds))
    layout: List[bool] = []  # True＝学校が入る枠
    for kind in kinds:
        if kind == "BB":
            layout += [True, False, True, False]
        elif kind == "BT":
            layout += [True, False, True, True]
        else:
            layout += [True, True, True, True]
    drawn = iter(shuffled(list(teams), base_seed, f"{namespace}:unseeded_draw"))
    return [next(drawn) if filled else "" for filled in layout]


def separated_slots(
    teams: Sequence[str],
    *,
    keys: Dict[str, Tuple[str, str]],
    prefecture_block: int,
    region_block: int,
    base_seed: int,
    namespace: str,
    attempts: int = 50,
) -> List[str] | None:
    """同じ都道府県の学校は ``prefecture_block`` 枠ごとの別のブロックへ、同じ地区の
    学校は ``region_block`` 枠ごとの別のブロックへ振り分けて抽選する（選抜）。

    ``keys`` は学校ID →（都道府県, 地区）。学校の多い地区から順に、組み合わせ表を
    上下に分け、その地区の学校が少ない側へ入れていく（同数なら抽選）。そのため
    同じ地区の学校は上下・4分の1・8分の1に均等に分かれる（試行の前半は均等を
    必ず守り、後半は守れなければ偏りを許す）。ブロックの中の
    位置は抽選。振り分けられなければ None。"""
    size = len(teams)
    leaf = min(prefecture_block, region_block)
    if size < 2 or size % leaf or leaf < 1:
        return None
    by_region: Dict[str, List[str]] = defaultdict(list)
    for school_id in teams:
        by_region[keys.get(school_id, ("", school_id))[1]].append(school_id)
    for attempt in range(attempts):
        ns = f"{namespace}:separated:{attempt}"
        regions = shuffled(sorted(by_region), base_seed, f"{ns}:regions")
        regions.sort(key=lambda region: -len(by_region[region]))
        leaves: List[List[str]] = [[] for _ in range(size // leaf)]
        placed = True
        for region in regions:
            for school_id in shuffled(by_region[region], base_seed, f"{ns}:{region}"):
                prefecture = keys.get(school_id, (school_id, ""))[0]
                start, width = 0, len(leaves)
                while width > 1:
                    width //= 2
                    options = []
                    for child in (start, start + width):
                        inside = [sid for part in leaves[child:child + width] for sid in part]
                        if len(inside) >= width * leaf:
                            continue
                        slots_wide = width * leaf
                        if slots_wide <= prefecture_block and any(
                            keys.get(sid, (sid, ""))[0] == prefecture for sid in inside
                        ):
                            continue
                        same = sum(keys.get(sid, ("", sid))[1] == region for sid in inside)
                        if slots_wide <= region_block and same:
                            continue
                        # 前半の試行は均等（地区の校数に比例した数まで）を必ず守る
                        even = -(-len(by_region[region]) * slots_wide // size)
                        if attempt < attempts // 2 and same >= even:
                            continue
                        options.append((same, child))
                    if not options:
                        placed = False
                        break
                    options = shuffled(options, base_seed, f"{ns}:{school_id}:{start}:{width}")
                    start = min(options, key=lambda option: option[0])[1]
                if not placed:
                    break
                leaves[start].append(school_id)
            if not placed:
                break
        if placed:
            out: List[str] = []
            for index, part in enumerate(leaves):
                out += shuffled(part, base_seed, f"{ns}:leaf:{index}")
            return out
    return None


def redraw_order(
    winners: Sequence[str], groups: int, base_seed: int, namespace: str, round_no: int,
) -> List[str]:
    """前の回戦が終わったあとに抽選する回戦（夏の甲子園の準々決勝・準決勝）。

    前の回戦の勝者を、組み合わせ表の上から ``groups`` 組に分け、組ごとに抽選して
    並べ直す。並べ直した順に2校ずつがその回戦の対戦になる。"""
    size = len(winners) // max(1, groups)
    out: List[str] = []
    for index in range(groups):
        chunk = list(winners[index * size:(index + 1) * size])
        out += shuffled(chunk, base_seed, f"{namespace}:redraw:R{round_no}:G{index + 1}")
    return out


def _round_name(round_no: int, total_rounds: int) -> str:
    rounds_left = total_rounds - round_no
    if rounds_left == 0:
        return "決勝"
    if rounds_left == 1:
        return "準決勝"
    if rounds_left == 2:
        return "準々決勝"
    return f"{round_no}回戦"


def run_main_single_elimination(
    entrants: Sequence[str],
    *,
    competition_id: str,
    stage_id: str,
    base_seed: int,
    winner_resolver,
    seed_assignments: Sequence[SeedAssignment] = (),
    annual_seed_order: Sequence[str] = (),
    slot_override: Sequence[str] | None = None,
    winner_overrides: Dict[str, str] | None = None,
    match_resolver=None,
    resolved_match_sink: Dict[str, dict] | None = None,
    reference_year: int | None = None,
    bye_layout: str = BYE_LAYOUT_SPREAD,
    redraw: Dict[int, int] | None = None,
    separation: dict | None = None,
    seed_bye_count: int | None = None,
    third_place: bool = False,
) -> Tuple[StageExecution, CompetitionOutcome]:
    """``third_place`` なら準決勝で負けた2校で3位決定戦をする（勝った方が3位）。"""
    entrants = list(dict.fromkeys(entrants))
    if not entrants:
        raise ValueError("MAIN entrants cannot be empty")
    winner_overrides = dict(winner_overrides or {})

    seed_ids = ordered_seed_ids(
        entrants,
        seed_assignments,
        annual_seed_order,
        base_seed=base_seed,
        namespace=f"{competition_id}:{stage_id}:MAIN",
    )
    slots, seed_slots = generate_main_slots(
        entrants,
        seed_ids=seed_ids,
        base_seed=base_seed,
        namespace=f"{competition_id}:{stage_id}:MAIN",
        slot_override=slot_override,
        bye_layout=bye_layout,
        separation=separation,
        seed_bye_count=seed_bye_count,
    )
    bracket_size = len(slots)
    total_rounds = 0 if bracket_size == 1 else int(log2(bracket_size))

    if bracket_size == 1:
        champion = entrants[0]
        execution = StageExecution(
            stage_id=stage_id,
            stage_code="MAIN",
            format_model_id="MAIN_SINGLE_ELIMINATION",
            entrant_school_ids=list(entrants),
            output_school_ids=[champion],
            matches=[],
            metadata={
                "bracket_size": 1,
                "bye_count": 0,
                "seed_count": len(seed_ids),
                "seed_slots": seed_slots,
                "draw_source": "annual_override" if slot_override else "deterministic_standard",
                "initial_slots": slots,
            },
        )
        outcome = CompetitionOutcome(
            champion_school_id=champion,
            runner_up_school_id="",
            semifinalist_school_ids=[],
            quarterfinalist_school_ids=[],
            final_ranking_school_ids=[champion],
            eliminated_by_round={},
            match_count=0,
            bye_count=0,
            bracket_size=1,
        )
        return execution, outcome

    def resolve(match_id: str, t1: str, t2: str, round_no: int, match_no: int):
        """1試合の勝敗（年度の指定 → 試合の計算 → 乱数の順）。"""
        resolution: MatchResolution | None = None
        if match_id in winner_overrides:
            winner = winner_overrides[match_id]
            if winner not in {t1, t2}:
                raise ValueError(f"winner override for {match_id} is not a participant")
            loser = t2 if winner == t1 else t1
        elif match_resolver is not None:
            if reference_year is None:
                raise ValueError("reference_year is required when match_resolver is used")
            resolution = match_resolver(
                match_id=match_id,
                competition_id=competition_id,
                reference_year=reference_year,
                generation_seed=base_seed,
                team1=t1,
                team2=t2,
            )
            if not isinstance(resolution, MatchResolution):
                raise TypeError("match_resolver must return MatchResolution")
            if resolution.winner_id not in {t1, t2}:
                raise ValueError("match_resolver winner is not a participant")
            expected_loser = t2 if resolution.winner_id == t1 else t1
            if resolution.loser_id != expected_loser:
                raise ValueError("match_resolver loser is inconsistent with winner")
            if (resolution.team1_score is None) != (resolution.team2_score is None):
                raise ValueError("match_resolver scores must be both present or both absent")
            if resolution.team1_score is not None:
                if (
                    isinstance(resolution.team1_score, bool)
                    or isinstance(resolution.team2_score, bool)
                    or not isinstance(resolution.team1_score, int)
                    or not isinstance(resolution.team2_score, int)
                ):
                    raise ValueError("match_resolver scores must be integers")
                if resolution.team1_score < 0 or resolution.team2_score < 0:
                    raise ValueError("match_resolver scores must be non-negative")
                if resolution.team1_score == resolution.team2_score:
                    raise ValueError("match_resolver cannot return a tied score")
                expected_winner = (
                    t1
                    if resolution.team1_score > resolution.team2_score
                    else t2
                )
                if resolution.winner_id != expected_winner:
                    raise ValueError("match_resolver score winner mismatch")
            winner = resolution.winner_id
            loser = resolution.loser_id
            if resolved_match_sink is not None:
                if match_id in resolved_match_sink:
                    raise ValueError(f"duplicate resolved match id: {match_id}")
                detail = dict(resolution.detail)
                detail.setdefault("match_id", match_id)
                detail.setdefault("competition_id", competition_id)
                detail.setdefault("reference_year", reference_year)
                detail.setdefault("generation_seed", base_seed)
                detail.setdefault("team1_school_id", t1)
                detail.setdefault("team2_school_id", t2)
                detail.setdefault("team1_score", resolution.team1_score)
                detail.setdefault("team2_score", resolution.team2_score)
                detail.setdefault("winner_id", resolution.winner_id)
                detail.setdefault("loser_id", resolution.loser_id)
                detail.setdefault("score_source", resolution.score_source)
                resolved_match_sink[match_id] = detail
        else:
            namespace = f"{competition_id}:{stage_id}:MAIN:R{round_no}:M{match_no}:{t1}:{t2}"
            winner = winner_resolver(t1, t2, namespace)
            if winner not in {t1, t2}:
                raise ValueError("winner_resolver returned a team not in the match")
            loser = t2 if winner == t1 else t1
        return winner, loser, resolution

    matches: List[Match] = []
    eliminated_by_round: Dict[int, List[str]] = defaultdict(list)
    current = list(slots)
    match_ids_by_round: Dict[int, List[str]] = {}

    for round_no in range(1, total_rounds + 1):
        if redraw and round_no in redraw:
            current = redraw_order(
                current, redraw[round_no], base_seed,
                f"{competition_id}:{stage_id}:MAIN", round_no,
            )
        round_matches: List[str] = []
        nxt: List[str] = []
        match_count = len(current) // 2
        for match_no in range(1, match_count + 1):
            t1 = current[(match_no - 1) * 2]
            t2 = current[(match_no - 1) * 2 + 1]
            match_id = f"{stage_id}-MAIN-R{round_no:02d}-M{match_no:03d}"
            next_match_id = (
                f"{stage_id}-MAIN-R{round_no + 1:02d}-M{((match_no - 1) // 2) + 1:03d}"
                if round_no < total_rounds else ""
            )
            next_side = "team1" if match_no % 2 == 1 else "team2"
            round_name = _round_name(round_no, total_rounds)

            if not t1 and not t2:
                raise AssertionError("empty match after round 1")
            if not t1 or not t2:
                # 不戦勝は他の方式と同じく team1 に出場校、team2 を空にする。
                # 抽選上の位置は execution.metadata["initial_slots"] に残る。
                winner = t1 or t2
                match = Match(
                    match_id=match_id,
                    competition_id=competition_id,
                    stage_id=stage_id,
                    stage_code="MAIN",
                    phase_code="MAIN_BRACKET",
                    round_no=round_no,
                    team1=winner,
                    team2="",
                    winner=winner,
                    is_bye=True,
                    metadata={
                        "round_name": round_name,
                        "bracket_size": bracket_size,
                        "match_no_in_round": match_no,
                        "next_match_id": next_match_id,
                        "next_match_side": next_side,
                    },
                )
                nxt.append(winner)
                matches.append(match)
                round_matches.append(match_id)
                continue

            winner, loser, resolution = resolve(match_id, t1, t2, round_no, match_no)
            eliminated_by_round[round_no].append(loser)
            metadata = {
                "round_name": round_name,
                "bracket_size": bracket_size,
                "match_no_in_round": match_no,
                "next_match_id": next_match_id,
                "next_match_side": next_side,
                "winner_source": (
                    "annual_override"
                    if match_id in winner_overrides
                    else (
                        resolution.score_source
                        if resolution is not None and resolution.score_source
                        else "resolver"
                    )
                ),
            }
            if resolution is not None and resolution.team1_score is not None:
                metadata["score_source"] = resolution.score_source
                metadata["team1_score"] = resolution.team1_score
                metadata["team2_score"] = resolution.team2_score
            match = Match(
                match_id=match_id,
                competition_id=competition_id,
                stage_id=stage_id,
                stage_code="MAIN",
                phase_code="MAIN_BRACKET",
                round_no=round_no,
                team1=t1,
                team2=t2,
                winner=winner,
                loser=loser,
                metadata=metadata,
            )
            nxt.append(winner)
            matches.append(match)
            round_matches.append(match_id)
        current = nxt
        match_ids_by_round[round_no] = round_matches

    third = None
    semifinal = list(eliminated_by_round.get(total_rounds - 1, [])) if total_rounds >= 2 else []
    if third_place and len(semifinal) == 2:
        # 3位決定戦（組み合わせの上の準決勝の負けが team1）。到達（eliminated_by_round）は変えない
        t1, t2 = semifinal
        match_id = f"{stage_id}-MAIN-3RD"
        winner, loser, resolution = resolve(match_id, t1, t2, total_rounds, 2)
        # 試合ごとに進めるとき（tournament_runtime）と同じ中身
        metadata = {"third_place": True, "round_name": "3位決定戦", "bracket_size": bracket_size,
                    "match_no_in_round": 2, "next_match_id": "", "next_match_side": "",
                    "winner_source": (
                        "annual_override" if match_id in winner_overrides
                        else (resolution.score_source if resolution is not None and resolution.score_source
                              else "resolver"))}
        if resolution is not None and resolution.team1_score is not None:
            metadata.update(score_source=resolution.score_source,
                            team1_score=resolution.team1_score, team2_score=resolution.team2_score)
        third = Match(
            match_id=match_id, competition_id=competition_id, stage_id=stage_id,
            stage_code="MAIN", phase_code="MAIN_THIRD_PLACE", round_no=total_rounds,
            team1=t1, team2=t2, winner=winner, loser=loser, metadata=metadata,
        )
        matches.append(third)
        match_ids_by_round[total_rounds].append(match_id)

    champion = current[0]
    final_losers = eliminated_by_round.get(total_rounds, [])
    runner_up = final_losers[0] if final_losers else ""
    semifinalists = list(eliminated_by_round.get(total_rounds - 1, [])) if total_rounds >= 2 else []
    quarterfinalists = list(eliminated_by_round.get(total_rounds - 2, [])) if total_rounds >= 3 else []

    final_ranking = [champion]
    for rno in range(total_rounds, 0, -1):
        cohort = list(eliminated_by_round.get(rno, []))
        if rno == total_rounds and runner_up:
            cohort = [runner_up]
        elif rno == total_rounds - 1 and third is not None:
            cohort = [third.winner, third.loser]
        elif len(cohort) > 1:
            cohort = shuffled(cohort, base_seed, f"{competition_id}:{stage_id}:MAIN:ranking:{rno}")
        final_ranking.extend(cohort)

    execution = StageExecution(
        stage_id=stage_id,
        stage_code="MAIN",
        format_model_id="MAIN_SINGLE_ELIMINATION",
        entrant_school_ids=list(entrants),
        output_school_ids=[champion],
        matches=matches,
        metadata={
            "bracket_size": bracket_size,
            "bye_count": bracket_size - len(entrants),
            "seed_count": len(seed_ids),
            "seed_order_school_ids": seed_ids,
            "seed_slots": seed_slots,
            "draw_source": "annual_override" if slot_override else "deterministic_standard",
            "initial_slots": slots,
            "total_rounds": total_rounds,
            "match_ids_by_round": match_ids_by_round,
        },
    )
    outcome = CompetitionOutcome(
        champion_school_id=champion,
        runner_up_school_id=runner_up,
        semifinalist_school_ids=semifinalists,
        quarterfinalist_school_ids=quarterfinalists,
        final_ranking_school_ids=final_ranking,
        eliminated_by_round={str(k): list(v) for k, v in eliminated_by_round.items()},
        match_count=sum(1 for m in matches if not m.is_bye and m is not third),
        bye_count=sum(1 for m in matches if m.is_bye),
        bracket_size=bracket_size,
    )
    return execution, outcome
