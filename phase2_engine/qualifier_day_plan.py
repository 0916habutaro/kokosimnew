"""予選（支部・地区予選、シード決め）の日割り（game_definition.md §8）。

地区ごとに残りの回戦を下見で数え、その段階の予定日全体に割り付ける。設定は
``config/schedule/qualifier_days_v1.json``。
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from itertools import combinations
from math import ceil, comb
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

from .models import MatchResolution


CONFIG_PATH = Path("schedule") / "qualifier_days_v1.json"
# 総当たりの組の日の選び方を全部調べる上限（超えたら等間隔に選ぶ）
_MAX_CHOICES = 3000
_RESOLVERS = ("match_resolver", "pre_main_match_resolver", "main_match_resolver")


def load_config(data_dir: str | Path) -> dict:
    path = Path(data_dir).resolve().parent / "config" / CONFIG_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("config_id") != "qualifier_days_v1":
        raise ValueError("qualifier day config_id mismatch")
    if data["min_matches_per_day"] < 1 or data["day_load_slack"] < 1:
        raise ValueError("qualifier day config out of range")
    return data


def area_of(group_id: str) -> str:
    """組（``SGR000160-B01`` など）→ 地区。地区ごとに回戦を進める。"""
    return group_id.split("-")[0]


@dataclass(frozen=True)
class Wave:
    """地区の1回分の試合。rounds は必要な日数（総当たりの節の数。トーナメントは1）。"""

    matches: int
    rounds: int


def _teams(row: Mapping[str, object]) -> tuple[str, str]:
    return str(row.get("team1") or ""), str(row.get("team2") or "")


def split_rounds(rows: Sequence[Mapping[str, object]]) -> list[list[list[Mapping[str, object]]]]:
    """対戦のつながりごと（総当たりの組・1試合）に、同じ日に行える節へ分ける。

    総当たりは1節に全校が1試合ずつ（奇数なら1校休み）。"""
    pools: list[tuple[set, list[int]]] = []
    for index, row in enumerate(rows):
        teams = set(_teams(row)) - {""}
        joined = [pool for pool in pools if pool[0] & teams]
        members = sorted([i for pool in joined for i in pool[1]] + [index])
        pools = [pool for pool in pools if pool not in joined]
        pools.append((teams.union(*(pool[0] for pool in joined)), members))
    out = []
    for teams, members in sorted(pools, key=lambda pool: pool[1][0]):
        pairs = {frozenset(_teams(rows[i])): i for i in members}
        count = len(teams)
        if len(members) > 1 and len(pairs) == len(members) == count * (count - 1) // 2:
            circle: list[str | None] = sorted(teams) + ([None] if count % 2 else [])
            rounds = []
            for _ in range(len(circle) - 1):
                rounds.append(sorted(
                    pairs[frozenset((a, b))]
                    for a, b in zip(circle, reversed(circle[len(circle) // 2:]))
                    if a is not None and b is not None
                ))
                circle = [circle[0], circle[-1], *circle[1:-1]]
        else:
            rounds = []
            for i in members:
                teams_i = set(_teams(rows[i]))
                free = next((r for r in rounds if not any(teams_i & set(_teams(rows[j])) for j in r)), None)
                if free is None:
                    rounds.append(free := [])
                free.append(i)
        out.append([[rows[i] for i in members] for members in rounds])
    return out


def wave_of(rows: Sequence[Mapping[str, object]]) -> Wave:
    return Wave(len(rows), max(len(rounds) for rounds in split_rounds(rows)))


def by_area(rows: Iterable[Mapping[str, object]]) -> dict[str, list[Mapping[str, object]]]:
    out: dict[str, list[Mapping[str, object]]] = {}
    for row in rows:
        out.setdefault(area_of(str(row.get("group_id") or "")), []).append(row)
    return out


def _first_team_wins(*, team1: str, team2: str, **_) -> MatchResolution:
    return MatchResolution(winner_id=team1, loser_id=team2, score_source="dry_run")


def area_waves(
    runtime, repo, stage_code: str, frontier: Callable[[list], list],
) -> dict[str, list[Wave]]:
    """この段階の、地区ごとの残りの回戦。写しの上で仮の勝敗を入れて数える（本体は変えない）。"""
    memo = {id(repo): repo}
    for name in _RESOLVERS:
        resolver = getattr(runtime, name, None)
        if resolver is not None:
            memo[id(resolver)] = _first_team_wins
    trial = copy.deepcopy(runtime, memo)
    out: dict[str, list[Wave]] = {}
    while not trial.is_complete:
        rows = [
            row for row in frontier(trial.ready_matches())
            if str(row.get("stage_code") or "") == stage_code
        ]
        if not rows:
            break
        for area, members in by_area(rows).items():
            out.setdefault(area, []).append(wave_of(members))
        for row in rows:
            trial.resolve_match(str(row["match_id"]))
    return out


def days_needed(waves: Sequence[Wave], load: int) -> list[int]:
    """1日 ``load`` 試合までで行うときの、回戦ごとの日数。"""
    return [max(wave.rounds, ceil(wave.matches / load)) for wave in waves]


@lru_cache(maxsize=4096)
def _next_day(value: str) -> str:
    return (date.fromisoformat(value) + timedelta(days=1)).isoformat()


@lru_cache(maxsize=4096)
def _day_before(value: str) -> str:
    return (date.fromisoformat(value) - timedelta(days=1)).isoformat()


def plan_area(
    waves: Sequence[Wave], dates: Sequence[str], *, min_per_day: int, position: float,
) -> list[list[str]]:
    """1つの地区の回戦ごとの試合日。

    1日の試合数は、予定日に収まるいちばん少ない数（下限 ``min_per_day``）。余った日は、
    総当たりの節の間、1日で終わる回戦の前後の休み、の順に使う。残りは地区の始まりを
    ずらすのに使う（``position`` 0＝最初の日から、1＝最後の日に終わる）。
    予定日が足りなければ、足りない回戦は空になる。"""
    load = min_per_day
    most = max(wave.matches for wave in waves)
    while sum(days_needed(waves, load)) > len(dates) and load < most:
        load += 1
    sizes = days_needed(waves, load)
    spare = max(0, len(dates) - sum(sizes))
    for index, wave in enumerate(waves):
        if wave.rounds > 1:
            extra = min(spare, max(0, 2 * wave.rounds - 1 - sizes[index]))
            sizes[index] += extra
            spare -= extra

    def lay_out(start: int, rests: int) -> tuple[list[list[str]], int]:
        out: list[list[str]] = []
        cursor, used = start, 0
        for index, size in enumerate(sizes):
            if (index and used < rests and 1 in (size, sizes[index - 1]) and out[-1]
                    and dates[cursor:cursor + 1] == [_next_day(out[-1][-1])]):
                cursor += 1
                used += 1
            out.append(list(dates[cursor:cursor + size]))
            cursor += size
        return out, used

    _, used = lay_out(0, spare)
    start = round((spare - used) * position)
    return lay_out(start, spare - start)[0]


def plan_areas(
    waves: Mapping[str, Sequence[Wave]], dates: Sequence[str], *, min_per_day: int,
) -> dict[str, list[list[str]]]:
    last = max(1, len(waves) - 1)
    return {
        area: plan_area(items, dates, min_per_day=min_per_day, position=index / last)
        for index, (area, items) in enumerate(sorted(waves.items()))
    }


def _run_around(picked: set[str], team_days: set[str]) -> int:
    """選んだ日を含めて、続けて試合のある日数のいちばん長いもの。"""
    best = 0
    for day in picked:
        if _day_before(day) in picked:
            continue
        run, cursor = 1, _day_before(day)
        while cursor in team_days:
            run, cursor = run + 1, _day_before(cursor)
        cursor = _next_day(day)
        while cursor in picked or cursor in team_days:
            run, cursor = run + 1, _next_day(cursor)
        best = max(best, run)
    return best


def choose_days(
    rounds: Sequence[Sequence[Mapping[str, object]]],
    days: Sequence[str],
    *,
    target: int,
    load: Mapping[str, int],
    limit: int,
    busy: Callable[[str], set],
) -> list[str]:
    """節ごとの試合日を ``days`` から選ぶ。ふさがっている日しかない節は空文字。

    どちらかの学校に試合のある日を避け、1日の試合数を ``limit`` までにし、連戦がいちばん
    短くなる日を選ぶ。同じなら ``days`` の ``target`` 番目に近い日。"""
    count = len(rounds)
    days = [*days, *[""] * (count - len(days))]
    team_days = {
        team: busy(team)
        for members in rounds for row in members for team in _teams(row) if team
    }
    taken = [
        set().union(*(team_days.get(team, set()) for row in members for team in _teams(row)))
        for members in rounds
    ]
    indexes = range(len(days))
    choices: Iterable[tuple[int, ...]] = (
        combinations(indexes, count) if comb(len(days), count) <= _MAX_CHOICES
        else [tuple(round(i * (len(days) - 1) / (count - 1)) for i in range(count))]
    )

    def cost(choice: tuple[int, ...]) -> tuple:
        picked = [days[i] for i in choice]
        blocked = sum(not day or day in taken[no] for no, day in enumerate(picked))
        over = sum(
            max(0, load.get(day, 0) + len(members) - limit)
            for day, members in zip(picked, rounds) if day
        )
        real = {day for day in picked if day}
        run = max((_run_around(real, days_) for days_ in team_days.values()), default=0)
        return (
            blocked, over, run,
            sum(_next_day(day) in real for day in real),
            sum(abs(i - target) for i in choice) if count == 1
            else sum(load.get(day, 0) for day in real),
            choice,
        )

    best = min(choices, key=cost)
    return [
        "" if not days[i] or days[i] in taken[no] else days[i]
        for no, i in enumerate(best)
    ]

