"""大会が始まるときの学校の戦力・選手の能力を残す（AI分析用の出力が読む。game_definition.md §6）。

- 大会の最初の試合の日、その日の試合をする前に、出場校（連合チームの構成校も）の学校の戦力
  （能力・出場校の中の順位・評判・部員数・監督）と、部員の能力（1項目1バイトを base64 にしたもの）・
  怪我を残す。計算するのはその大会の出場校だけ（全校の順位は出さない。地区大会・全国大会の出力では、
  直前の都道府県の大会の出場校の中の順位を引く）
- 都道府県の大会（夏の地方大会・春季・秋季の県大会。``PREFECTURAL_LEVELS``。地区に属する都道府県が1つだけの
  地区大会も同じに扱う：``is_prefectural``）は、大会が終わったらベスト8に入らなかった学校の選手の行を捨てる
  （学校の戦力は全校分を残す）。地区大会・全国大会は全員分を残す
- 残した値は年度の状態（``CareerState.pending_snapshots``）に置き、セーブのとき試合の履歴
  （``historical_match_archive`` の ``competition_snapshots``）へ書いて手放す

選手で試合をするとき（名簿があるとき）だけ。学校の能力は画面と同じ ``SchoolAbilities`` で出す。
"""
from __future__ import annotations

import base64
from collections import defaultdict
import json
from pathlib import Path
import zlib

# 都道府県の大会の格。夏の地方大会は "local"、春季・秋季の県大会は "prefectural"
PREFECTURAL_LEVELS = frozenset({"local", "prefectural"})
REGIONAL = "regional"
MEMBERSHIPS = "prefecture_region_memberships.csv"
SCREEN_CONFIG = Path("screen") / "screen_v1.json"
_single_regions: dict[str, dict[tuple[str, str], str]] = {}


def single_prefecture_regions_of(rows) -> dict[tuple[str, str], str]:
    """(地区ID, 季節) → 都道府県コード。地区の所属（``prefecture_region_memberships.csv`` の行）のうち、
    属する都道府県が1つだけの地区。同じ都道府県・季節は新しい ``effective_year`` の行を使う。"""
    region_of = {}
    for row in sorted(rows, key=lambda row: row.get("effective_year", "")):
        region_of[(row["prefecture_code"], row["season_segment"])] = row["region_id"]
    members = defaultdict(set)
    for (prefecture, segment), region in region_of.items():
        members[(region, segment)].add(prefecture)
    return {key: next(iter(codes)) for key, codes in members.items() if len(codes) == 1}


def single_prefecture_regions(repo) -> dict[tuple[str, str], str]:
    """``single_prefecture_regions_of`` をデータのフォルダから読む（フォルダごとに1回）。"""
    from .paths import resolve_data_file

    key = str(repo.data_dir)
    if key not in _single_regions:
        _single_regions[key] = single_prefecture_regions_of(repo._read(resolve_data_file(repo.data_dir, MEMBERSHIPS)))
    return _single_regions[key]


def is_prefectural(repo, competition_id: str) -> bool:
    """都道府県の大会として扱うか（大会が終わったら選手をベスト8に絞る・直前の県大会での順位の元にする）。
    夏の地方大会・春季・秋季の県大会と、地区に属する都道府県が1つだけの地区大会（出場校の中の順位がそのまま
    その都道府県の中の順位になる）。大会の格（``competition_level``）そのものは変えない。"""
    row = repo.competitions.get(competition_id, {})
    level = row.get("competition_level")
    if level in PREFECTURAL_LEVELS:
        return True
    return level == REGIONAL and (row.get("region_id"), row.get("season_segment")) in single_prefecture_regions(repo)


def snapshot_key(year: int, competition_id: str) -> str:
    return f"{int(year)}:{competition_id}"


def pack(value) -> bytes:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return zlib.compress(text.encode("utf-8"), 6)


def unpack(blob) -> object:
    return json.loads(zlib.decompress(bytes(blob)).decode("utf-8"))


def decode(row: dict | None) -> dict | None:
    """保存した形（学校・選手は圧縮したまま）→ 学校ID → 学校の値、選手の行の並び。"""
    if row is None:
        return None
    return {**row, "schools": unpack(row["schools"]), "players": unpack(row["players"])}


def starts_on(scheduled, day: str) -> bool:
    """大会の最初の試合の日が ``day`` で、まだ1試合も終わっていない。"""
    matches = list(scheduled.matches.values())
    dates = [row.match_date for row in matches if row.match_date]
    return bool(dates) and min(dates) == day and all(row.status != "completed" for row in matches)


def entrant_schools(season, competition_id: str) -> list[str]:
    """大会に出る学校（大会の出場校の一覧・本大会の出場校・組み合わせに入ったチーム。連合チームは
    構成校すべて）。予選のブロックの試合があとからできる大会でも、出場校の一覧には初めから入っている。"""
    from game_core.joint_teams import union_teams

    from .competition_records import main_runtime

    scheduled = season.competitions[competition_id]
    main = main_runtime(scheduled)
    teams = dict.fromkeys(getattr(scheduled.runtime, "entrant_school_ids", None) or ())
    teams.update((team, None) for team in (main.entrant_school_ids if main is not None else ()))
    for row in scheduled.matches.values():
        teams.update((team, None) for team in (row.team1_id, row.team2_id) if team)
    unions = {team.lead: team.schools for team in union_teams(season, competition_id)}
    out = dict.fromkeys(school for team in teams for school in unions.get(team, (team,)))
    return list(out)


def best8_schools(season, competition_id: str) -> set[str] | None:
    """終わった大会のベスト8以上の学校（連合チームは構成校も）。終わっていなければ None。"""
    from game_core.joint_teams import union_teams

    from .competition_history import best8_record

    record = best8_record(season, competition_id)
    if record["status"] != "完了":
        return None
    leads = {row["school_id"] for rows in record["groups"].values() for row in rows}
    out = set(leads)
    for team in union_teams(season, competition_id):
        if team.lead in leads:
            out.update(team.schools)
    return out


def kept_players(blob: bytes, schools: set[str]) -> bytes:
    """選手の行のうち ``schools`` の学校の分だけ。"""
    return pack([row for row in unpack(blob) if row["school_id"] in schools])


def sync(archive, career) -> None:
    """セーブのとき：残した値を履歴に書いて手放し、終わった都道府県の大会の選手の行を絞る。"""
    pending = career.pending_snapshots
    if pending:
        archive.store_competition_snapshots(pending.values())
        career.pending_snapshots = {}
    for year, season in career.seasons.items():
        for cid in archive.snapshots_to_prune(year):
            keep = best8_schools(season, cid) if cid in season.competitions else None
            if keep is None:
                continue
            row = archive.competition_snapshot(year, cid)
            archive.prune_competition_snapshot(year, cid, kept_players(row["players"], keep))


def member_provider(season):
    resolver = getattr(getattr(season, "engine", None), "main_match_resolver", None)
    return getattr(resolver, "member_provider", None)


def take(career, due, *, abilities, seed: int, repo) -> dict[str, dict]:
    """``due``（(年度, 大会ID) の並び）の今日の値。キー（``snapshot_key``）→ 保存する形。

    ``abilities`` は画面と同じ ``SchoolAbilities``（名簿につないだもの。部員が変わらない学校は前の
    結果を使う）。計算するのは出場校だけで、順位は出場校の中の順位。"""
    provider = member_provider(career.primary)
    if career.rosters is None or provider is None or not due:
        return {}
    out = {}
    for season_year, cid in due:
        schools, players = school_values(career, entrant_schools(career.seasons[season_year], cid),
                                         abilities=abilities, seed=seed, provider=provider)
        out[snapshot_key(season_year, cid)] = {
            "year": season_year, "competition_id": cid, "taken_on": career.current_date.isoformat(),
            "prune": is_prefectural(repo, cid), "schools": pack(schools), "players": pack(players),
        }
    return out


def school_values(career, school_ids, *, abilities, seed: int, provider=None) -> tuple[dict, list]:
    """``school_ids`` の学校の今日の値：(学校ID → 学校の値, 選手の行の並び)。順位は ``school_ids`` の中の順位。
    名簿がなければ ({}, [])。"""
    from .screen.ability_rankings import places, prospect_lookup
    from .screen.school_views import reputation_ranks
    from game_core.roster_book import pack_abilities

    rosters = career.rosters
    provider = provider or member_provider(career.primary)
    if rosters is None or provider is None:
        return {}, []
    day = career.current_date
    year = career.school_year
    reputation = career.reputation
    reputations = reputation_ranks(reputation.values, reputation.rank_labels) if reputation is not None else {}
    coaches = career.coaches
    prospect = prospect_lookup(rosters)
    pitch_types = rosters.pitch_types()
    ability_day = abilities.today()
    members = {sid: provider.members_on(sid, day) for sid in school_ids}
    values = abilities.compute(members, year, seed)
    ranks = places({sid: value["overall"] for sid, value in values.items() if value})
    schools, players = {}, []
    for sid in members:
        coach = coaches.for_school(sid, on=day) if coaches is not None else None
        schools[sid] = {
            "values": values.get(sid), "rank": ranks.get(sid),
            "reputation": reputations.get(sid, ""), "members": len(members.get(sid, ())),
            "coach_id": coach.coach_id if coach is not None else "",
            "coach_name": coach.display_name if coach is not None else "",
        }
        for player in members.get(sid, ()):
            snapshot = abilities.player(player, year, seed, day=ability_day)
            injury = rosters.injury(player, day)
            players.append({
                "school_id": sid, "player_id": player.player_id, "name": player.display_name,
                "grade": player.academic_year, "hometown": player.hometown_prefecture_code,
                "throws": player.throws, "bats": player.bats, "position": player.primary_position,
                "abilities": base64.b64encode(pack_abilities(snapshot, pitch_types)).decode("ascii"),
                "prospect": prospect(player),
                "injury": [injury.start.isoformat(), injury.days, injury.severity] if injury else None,
            })
    return schools, players


class SnapshotTaker:
    """毎日、試合をする前に呼ぶ（``CareerState.next_day``・``play_today``）。その日に始まる大会の値を
    ``career.pending_snapshots`` に置く。セーブに書かない（読込のときにつなぎ直す）。"""

    def __init__(self, repo, config_root: str | Path, seed: int):
        self.repo = repo
        self.config_root = Path(config_root)
        self.seed = int(seed)
        screen = json.loads((self.config_root / SCREEN_CONFIG).read_text(encoding="utf-8"))
        self.weights = screen["school_overall_weights"]
        self._abilities = None

    def abilities(self, rosters, *, fresh: bool = False):
        """学校の能力の計算（画面も同じものを使う。``fresh`` なら前の結果を捨てる：能力の編集のあと）。"""
        from .screen.school_views import SchoolAbilities

        if self._abilities is None or fresh:
            self._abilities = SchoolAbilities(self.config_root, self.weights, rosters=rosters)
        return self._abilities

    def due(self, career) -> list[tuple[int, str]]:
        day = career.current_date.isoformat()
        return [
            (year, cid)
            for year, season in career.seasons.items()
            if season.current_date == career.current_date
            for cid, scheduled in season.competitions.items()
            if snapshot_key(year, cid) not in career.pending_snapshots and starts_on(scheduled, day)
        ]

    def __call__(self, career) -> None:
        if career.rosters is None:
            return
        due = self.due(career)
        if due:
            career.pending_snapshots.update(take(
                career, due, abilities=self.abilities(career.rosters), seed=self.seed, repo=self.repo))


def ability_bytes(player: dict) -> bytes:
    """選手の行の能力（``pack_abilities`` の並び）。"""
    return base64.b64decode(player["abilities"])


def latest_prefectural_ranks(rows, repo, school_ids, day: str) -> dict[str, tuple[int, int, str]]:
    """学校ID → (順位, 年度, 大会ID)。その学校が出た都道府県の大会のうち、``day`` より前に始まった最後のものの、
    始まったときの出場校の中の順位（同じ日に始まった大会は使わない：夏の甲子園と同じ日に始まる秋季県大会など）。
    ``rows`` は (年度, 大会ID, 取った日, 学校の値) の並び。"""
    wanted = set(school_ids)
    latest: dict[str, tuple[str, tuple[int, int, str]]] = {}
    for year, cid, taken_on, schools in rows:
        if taken_on >= day or not is_prefectural(repo, cid):
            continue
        for sid, school in schools.items():
            if sid in wanted and school.get("rank") and taken_on >= latest.get(sid, ("", None))[0]:
                latest[sid] = (taken_on, (school["rank"], year, cid))
    return {sid: found for sid, (_, found) in latest.items()}
