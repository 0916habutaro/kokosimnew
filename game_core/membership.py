"""部員：年度ごとの名簿、3年生の引退、大会ごとの出場メンバー。

game_definition.md §8：

- 入学は4月1日、卒業は3月31日。年度 ``Y`` の名簿は ``Y`` 年4月1日から
  翌年3月31日までの部員（1〜3年生）
- 3年生は自分の学校の夏の大会が終わった時点で引退する
- 各大会の出場メンバーは、その大会が始まった時点の部員から選び、途中で
  入れ替えない。3月に始まる大会は前の年度の名簿（新入生は入らない）。
  進級のときに退部した選手だけは4月1日から外れる（live_members.py）
- 秋の大会と1〜3月に始まる大会は新チーム（1・2年生）で戦う。甲子園に
  出ている学校の秋の県大会が甲子園の途中で始まっても、3年生は出ない
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Mapping

from phase2_engine.school_year import school_year_of

from .players import Player
from .roster_book import RosterBook


NEW_TEAM_SEGMENTS = frozenset({"autumn"})


@dataclass(frozen=True)
class CompetitionMembers:
    competition_id: str
    school_id: str
    start_date: date
    roster_year: int
    players: tuple[Player, ...]


class SchoolMembers:
    """日付ごとの部員と、大会ごとの出場メンバー。

    ``summer_end(year, school_id)`` は年度 ``year`` に、その学校の夏の大会が
    終わった日（まだなら ``None``）を返す。
    """

    def __init__(
        self,
        rosters: RosterBook,
        summer_end: Callable[[int, str], date | None],
    ):
        self.rosters = rosters
        self.summer_end = summer_end

    def retired(self, year: int, school_id: str, on: date) -> bool:
        end = self.summer_end(year, school_id)
        return end is not None and on > end

    def members_on(self, school_id: str, on: date) -> tuple[Player, ...]:
        year = school_year_of(on)
        players = self.rosters.players(year, school_id)
        retired = self.retired(year, school_id, on)
        return tuple(
            player for player in players
            if not (player.academic_year == 3 and retired)
        )

    def competition_members(
        self,
        competition_id: str,
        school_id: str,
        *,
        start_date: date,
        season_segment: str,
    ) -> CompetitionMembers:
        players = self.members_on(school_id, start_date)
        # 秋の大会と、1〜3月に始まる大会（選抜・新しい年度の春季県大会）は
        # 新チーム。夏が終わった3年生は出ない。
        if (
            season_segment in NEW_TEAM_SEGMENTS
            or start_date.month <= 3
        ):
            players = tuple(p for p in players if p.academic_year != 3)
        return CompetitionMembers(
            competition_id=competition_id,
            school_id=school_id,
            start_date=start_date,
            roster_year=school_year_of(start_date),
            players=players,
        )


def summer_end_dates(
    results: Mapping[str, Mapping[str, object]],
    summer_competition_ids: set[str],
    completed_final_ids: set[str] = frozenset(),
) -> dict[str, date]:
    """夏の大会の試合結果から、学校ごとに夏が終わった日を求める。

    負けた日が夏の終わり。最後まで負けなかった全国大会の優勝校は、その
    大会が終わった（``completed_final_ids`` に入った）とき、最後の試合の日で
    終わる。``results`` は ``completed_results()`` の形。
    """
    ended: dict[str, date] = {}
    last_played: dict[tuple[str, str], date] = {}
    for row in results.values():
        competition_id = str(row.get("competition_id"))
        if competition_id not in summer_competition_ids:
            continue
        played = date.fromisoformat(str(row["match_date"]))
        for key in ("team1_id", "team2_id"):
            school = row.get(key)
            if school:
                slot = (competition_id, str(school))
                last_played[slot] = max(
                    played, last_played.get(slot, played)
                )
        loser = row.get("loser_id")
        if loser:
            ended[str(loser)] = min(played, ended.get(str(loser), played))
    for (competition_id, school), played in last_played.items():
        if competition_id in completed_final_ids and school not in ended:
            ended[school] = played
    return ended
