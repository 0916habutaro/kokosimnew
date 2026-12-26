"""画面に出すデータをまとめて返す層（game_definition.md §9、ADR-044）。

画面（JavaScript）はここが返す dict / list だけを読む。値は JSON にできる
形（文字列・数・真偽・リスト・dict）にする。日付を進める処理もここを通す。
"""
from __future__ import annotations

import csv
from datetime import date, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from game_core.joint_teams import JointTeam, team_name, union_teams
from game_core.players import Player
from game_core.school_reputation import reputation_for

from .. import commemorative as commemorative_rules
from ..career_state import CareerState
from ..paths import resolve_data_file
from ..save_slots import SAVE_KIND_MANUAL
from ..school_edits import SchoolEdits
from ..school_year import school_year_end, school_year_of
from .competition_views import (
    POSITION_LABELS,
    bracket_layout,
    competition_list,
    first_match_day,
    has_started,
    main_runtime,
    match_detail,
    other_stage_matches,
)
from .competition_names import CompetitionNames
from .match_summary import called_label
from .match_wording import load_wording
from ..match_facts import actual_match_date
from .coach_views import CoachHistory, official_record, tournament_record
from ..competition_records import competition_records
from ..competition_snapshots import PREFECTURAL_LEVELS
from .koshien_records import (
    KINDS as KOSHIEN_KINDS,
    RECORDS_PATH as KOSHIEN_RECORDS_PATH,
    actual_history,
    combined as koshien_combined,
    count_label,
    load_actual as load_actual_koshien,
    nth_label,
)
from .player_views import (
    ABILITY_NAMES,
    GROWTH_LABELS,
    trait_label,
    aptitude_rows,
    injury_row,
    ability_rows,
    ability_values,
    member_abilities,
    member_stats,
    member_tables,
    rank,
    season_stats,
    snapshot_values,
    trend_keys,
)
from . import ability_rankings, headlines as headline_rules, player_records, rankings, record_filters
from .save_views import next_slot_id, recovery_rows, slot_rows
from .school_names import EditedNames, SchoolNames, prefecture_names
from .school_views import (
    SchoolAbilities,
    team_totals,
    best_result,
    koshien_appearances,
    koshien_summary,
    normalized_rows,
    reputation_ranks,
    round_label,
    year_results,
)
from ..tournament_runtime import THIRD_PLACE_NAME


CONFIG_PATH = Path("screen") / "screen_v1.json"
BASIS_LABELS = {"century": "21世紀枠", "jingu": "神宮枠"}
WEEKDAYS = "月火水木金土日"

ADVANCE_DAY = "day"
ADVANCE_NEXT_MATCH_DAY = "next_match_day"
ADVANCE_COMPETITION_START = "competition_start"
ADVANCE_COMPETITION_END = "competition_end"
ADVANCE_DATE = "date"
ADVANCE_MODES = (
    ADVANCE_DAY, ADVANCE_NEXT_MATCH_DAY, ADVANCE_COMPETITION_START, ADVANCE_COMPETITION_END,
    ADVANCE_DATE,
)

STOP_BIG_SCENE = "big_scene"
STOP_MATCH_DAY = "match_day"
STOP_COMPETITION_START = "competition_start"
STOP_COMPETITION_END = "competition_end"

COMPETITION_START_GROUPS = {
    "summer_local_qualifier": "夏の地方大会",
    "autumn_prefectural": "秋季県大会",
    "spring_prefectural": "春季県大会",
    "autumn_regional": "秋季地区大会",
}
# 画面の色。最初の値が初期値
THEMES = ("day", "night")
SCREEN_SETTINGS_NAME = "screen_settings.json"
NO_UPCOMING_COMPETITIONS = "今年度にこれから始まる大会はありません"

MENU = (
    {"id": "today", "label": "今日"},
    {"id": "competitions", "label": "大会"},
    {"id": "matches", "label": "試合"},
    {"id": "schools", "label": "学校"},
    {"id": "records", "label": "記録"},
    {"id": "ability_rankings", "label": "能力ランキング"},
    {"id": "saves", "label": "セーブ"},
)


def load_screen_config(config_root: str | Path) -> dict:
    path = Path(config_root) / CONFIG_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("config_id") != "screen_v1":
        raise ValueError("screen config_id mismatch")
    return data


def _csv_rows(data_dir, name: str) -> list[dict]:
    with resolve_data_file(data_dir, name).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


PLAYER_FIELDS = tuple(Player.__dataclass_fields__)
TILE_MAP_PATH = Path("screen") / "tile_map_v1.json"
# 甲子園の大会の種類 → 回数を数える単位（夏・春）
KOSHIEN_SERIES = {"national_championship": "summer", "national_invitational": "spring"}


def _prefecture_short(name: str) -> str:
    """都道府県名から「都・府・県」を除く（東京都→東京、京都府→京都）。北海道はそのまま。"""
    return name[:-1] if name.endswith(("都", "府", "県")) else name


def stage_names(repo, config: dict) -> dict[str, str]:
    """ステージID → 画面に出す段階名。「シード決定イベント」などは config の
    stage_display_names（大会の資料の呼び方）で置き換える。"""
    names = {
        stage["stage_id"]: stage.get("stage_name", "")
        for cid in repo.competitions
        for stage in repo.stages(cid)
    }
    names.update({
        stage_id: row["name"]
        for stage_id, row in config.get("stage_display_names", {}).items()
    })
    return names


def date_label(day: date) -> str:
    return f"{day.year}年{day.month}月{day.day}日（{WEEKDAYS[day.weekday()]}）"


def _seasons(state) -> dict[int, object]:
    if isinstance(state, CareerState):
        return state.seasons
    return {state.year: state}


class _LazyNames:
    """(大会ID, 学校ID, 年度) → 試合に出す校名。見出しになる学校の分だけ引く。"""

    def __init__(self, lookup):
        self._lookup = lookup
        self._cache: dict[tuple, str] = {}

    def get(self, key: tuple) -> str:
        if key not in self._cache:
            self._cache[key] = self._lookup(key)
        return self._cache[key]

    def scope(self, competition_id: str, year: int):
        names = self

        class Scoped(dict):
            def __missing__(self, school_id):
                return names.get((competition_id, school_id, year))

        return Scoped()


class GameScreenData:
    """遊んでいるセーブ（``LiveGameService`` のセッション）を画面用に読む。"""

    def __init__(self, service, session=None, *, config: dict | None = None):
        self.service = service
        self.session = session
        config_root = Path(service.data_dir).parent / "config"
        self.config_root = config_root
        self.config = config or load_screen_config(config_root)
        self.names = EditedNames(
            SchoolNames(service.repo, config_root), self._load_edits(),
        )
        self.competition_names = CompetitionNames(config_root)
        # ゲーム開始前の甲子園の実際の記録（ゲームの記録とは混ぜずに並べる）
        self.actual_koshien = load_actual_koshien(
            config_root.parent / KOSHIEN_RECORDS_PATH
        )
        self.prefectures = prefecture_names(service.repo.data_dir)
        # 地区大会の校名に添える「石川1位」（都道府県大会の順位から）
        self._feeder_rules: dict[str, list[dict]] = {}
        for row in _csv_rows(service.repo.data_dir, "regional_feeder_rules.csv"):
            if row.get("source_type") == "prefectural_result":
                self._feeder_rules.setdefault(row["destination_competition_id"], []).append(row)
        self._entry_tags: dict[tuple, dict[str, str]] = {}
        # 都道府県 → 地区（秋の地区割り。出場校一覧の札の色）
        self._regions = {
            row["prefecture_code"]: row["region_id"]
            for row in sorted(
                _csv_rows(service.repo.data_dir, "prefecture_region_memberships.csv"),
                key=lambda row: row.get("effective_year", ""),
            )
            if row.get("season_segment") == "autumn"
        }
        self.abilities = self._new_abilities()
        self._closed_years: dict[int, dict] = {}
        self._closed_union_cache: dict[int, dict] = {}
        # 年度 → 個人の記録の集計（player_records.PlayerTally）
        self._tallies: dict[int, player_records.PlayerTally] = {}
        # 進行中の年度として足している集計（閉じたら履歴の集計に入れ替える）
        self._live_tallies: set[int] = set()
        self._records_players_memo: dict[tuple, dict] = {}
        # 閉じた年度 → ランキングの集計（rankings.year_tally）
        self._ranking_years: dict[int, dict] = {}
        # 閉じた年度 → 甲子園の試合（rankings.koshien_games。都道府県別の対戦成績）
        self._koshien_game_years: dict[int, list[dict]] = {}
        self._coach_history = None
        # コールドの規則（[回, 点差]）。試合の行に「7回コールド」を付けるのに使う
        self._mercy = json.loads(
            (config_root / "match" / "game_rules_v1.json").read_text(encoding="utf-8")
        )["mercy_rule"]["thresholds"]
        self._stage_names = stage_names(service.repo, self.config)
        self.headline_config = headline_rules.load_config(config_root)
        # 試合の画面の経過・交代の文言（config/screen/match_wording_v1.json）
        self.match_wording = load_wording(config_root)
        self._headline_lookups: dict[int, player_records.RosterLookup] = {}

    @property
    def state(self):
        return self.session.state

    # ---- 上の帯・メニュー ----

    def shell(self) -> dict:
        """メニューと上の帯。セーブを選ぶ前は上の帯がない（None）。"""
        header = self.header() if self.session is not None else None
        return {
            "menu": list(MENU), "header": header,
            "ability_ranks": dict(self.config["ability_ranks"]),
            "tile_map": self.tile_map(), "theme": self.theme(),
        }

    def _screen_settings_path(self) -> Path:
        return Path(self.service.slots.root_dir) / SCREEN_SETTINGS_NAME

    def theme(self) -> str:
        """画面の色（day＝昼、night＝ナイター）。セーブごとではなく、セーブのフォルダに1つ。
        pywebview はブラウザの保存（localStorage）を閉じると消すので、ファイルに持つ。"""
        try:
            value = json.loads(self._screen_settings_path().read_text(encoding="utf-8"))["theme"]
        except (OSError, ValueError, KeyError, TypeError):
            return THEMES[0]
        return value if value in THEMES else THEMES[0]

    def set_theme(self, theme: str) -> dict:
        if theme not in THEMES:
            raise ValueError(f"画面の色は {'・'.join(THEMES)} のどれかです")
        path = self._screen_settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"theme": theme}), encoding="utf-8")
        return {"theme": theme}

    def _competition_prefectures(self) -> dict[str, list[str]]:
        if getattr(self, "_competition_prefs", None) is None:
            from .competition_views import _level
            catalog = record_filters.build_catalog(
                self.service.repo.competitions,
                _csv_rows(self.service.repo.data_dir, "prefecture_region_memberships.csv"),
                _level, lambda cid, name: name, held=lambda c: True)
            self._competition_prefs = {c["competition_id"]: c["prefectures"] for c in catalog}
        return self._competition_prefs

    def _tile_config(self) -> dict:
        return json.loads((self.config_root / TILE_MAP_PATH).read_text(encoding="utf-8"))

    def tile_map(self) -> dict:
        """都道府県のタイル地図（49マス）：マスの位置・短い名前・地域（秋の地区）と、地域の並び。
        北海道・東京は夏の代表区分で2マスずつ。"""
        return record_filters.tile_map(
            self._tile_config(),
            _csv_rows(self.service.repo.data_dir, "prefecture_region_memberships.csv"),
            {r["region_id"]: r["region_name"]
             for r in _csv_rows(self.service.repo.data_dir, "baseball_regions.csv")},
            self.prefectures,
            _csv_rows(self.service.repo.data_dir, "competition_areas.csv"),
        )

    def _school_tiles(self):
        """学校ID → 地図のマスのID を返す関数と、マス（[ID, 名前]、地図の並び）。

        北海道・東京の学校は夏の代表区分（``school_area_memberships.csv``）のマス。区分の分からない
        学校は都道府県コードのまま（どのマスにも入らない）。"""
        if getattr(self, "_tiles_cache", None) is None:
            config = self._tile_config()
            splits = record_filters.split_areas(
                config, _csv_rows(self.service.repo.data_dir, "competition_areas.csv"))
            tile_of_area = {split["area_id"]: code for code, split in splits.items()}
            repo = self.service.repo
            by_school = {}
            for (_, scheme), schools in repo.school_areas_by_scheme.items():
                if scheme not in config.get("split_schemes", {}).values():
                    continue
                for school_id, area_ids in schools.items():
                    tiles = sorted(tile_of_area[a] for a in area_ids if a in tile_of_area)
                    if tiles:
                        by_school[school_id] = tiles[0]
            tiles = [[t["code"], t["full_name"]] for t in self.tile_map()["tiles"]]
            self._tiles_cache = (by_school, tiles)
        by_school, tiles = self._tiles_cache
        schools = self.service.repo.schools

        def tile_of(school_id):
            return by_school.get(school_id) or schools.get(school_id, {}).get("prefecture_code", "")
        return tile_of, tiles

    def header(self) -> dict:
        today = self.state.current_date
        return {
            "slot_id": self.session.slot_id,
            "date": today.isoformat(),
            "date_label": date_label(today),
            "school_year": self.state.school_year
            if isinstance(self.state, CareerState) else self.state.year,
            "today_match_count": len(self.today_matches()),
            "active_competitions": self.active_competitions(),
            "upcoming_competitions": self.upcoming_competitions(),
        }

    # ---- 今日の試合 ----

    def today_matches(self) -> list[dict]:
        today = self.state.current_date
        return [
            {**row, "school_year": year}
            for year, season in _seasons(self.state).items()
            if season.current_date == today
            for row in season.today_matches()
        ]

    def big_scene_matches(self) -> list[dict]:
        rule = self.config["big_scene"]
        competitions = self.service.repo.competitions
        return [
            row for row in self.today_matches()
            if row.get("stage_code") in rule["stage_codes"]
            and row.get("round_name") in rule["round_names"]
            and competitions.get(row["competition_id"], {}).get(
                "competition_type"
            ) in rule["competition_types"]
        ]

    def active_competitions(self) -> list[dict]:
        """始まっていて、まだ終わっていない大会（「大会が終わるまで」の候補）。"""
        rows = []
        for year, season in _seasons(self.state).items():
            today = season.current_date.isoformat()
            for cid, scheduled in season.competitions.items():
                if scheduled.is_complete or not has_started(scheduled, today):
                    continue
                name = self._competition_name(
                    season, cid, scheduled.competition_name,
                )
                rows.append({
                    "school_year": year,
                    "competition_id": cid,
                    "name": name,
                    "short_name": self.competition_names(cid, name),
                    "next_date": scheduled.next_scheduled_date() or "",
                })
        return sorted(
            rows, key=lambda row: (row["next_date"] or "9", row["name"])
        )

    def upcoming_competitions(self) -> dict:
        """今年度の未開催大会と、3月に開幕する翌年度の春季県大会。"""
        today = self.state.current_date
        year = school_year_of(today)
        seasons = _seasons(self.state)
        years = (year, year + 1) if today.month == 3 else (year,)
        today_iso = today.isoformat()
        year_end = school_year_end(year).isoformat()
        individual = []
        competitions = self.service.repo.competitions
        prefectures = self._competition_prefectures()
        for candidate_year in years:
            season = seasons.get(candidate_year)
            if season is None:
                continue
            for cid in season.annual_templates:
                scheduled = season.competitions.get(cid)
                start_date = first_match_day(season, cid)
                if not start_date or start_date <= today_iso or (
                    scheduled is not None
                    and (scheduled.is_complete or has_started(scheduled, today_iso))
                ):
                    continue
                competition = competitions.get(cid, {})
                if candidate_year != year and (
                    competition.get("competition_type") != "spring_prefectural"
                    or start_date > year_end
                ):
                    continue
                fallback = competition.get("competition_name", cid)
                name = self._competition_name(season, cid, fallback)
                individual.append({
                    "school_year": candidate_year,
                    "competition_id": cid, "name": name, "start_date": start_date,
                    "prefectures": prefectures.get(cid, []),
                })

        individual.sort(key=lambda row: (row["start_date"], row["name"]))
        groups = {}
        for row in individual:
            cid = row["competition_id"]
            kind = competitions.get(cid, {}).get("competition_type")
            if kind in COMPETITION_START_GROUPS:
                group = groups.setdefault(kind, {
                    "competition_group": kind, "name": COMPETITION_START_GROUPS[kind],
                    "start_date": row["start_date"], "members": [],
                })
                group["members"].append((row["school_year"], cid))
        group_options = sorted(groups.values(), key=lambda row: (row["start_date"], row["name"]))
        codes = sorted({code for row in individual for code in row["prefectures"]})
        return {
            "school_year": year,
            "groups": group_options,
            "individual": individual,
            "prefectures": [[code, self.prefectures.get(code, code)] for code in codes],
        }

    # ---- 日付を進める ----

    def advance(
        self,
        mode: str,
        *,
        target_date: str = "",
        competition_id: str = "",
        competition_group: str = "",
        school_year: int | None = None,
        stop_at_big_scene: bool = False,
        on_day: Callable[[dict], None] | None = None,
    ) -> dict:
        """日付を進めて、進めた結果と新しい上の帯を返す。

        ``mode`` は 1日（day）／次の試合日まで（next_match_day）／大会が
        始まるまで（competition_start）／終わるまで（competition_end）／
        指定日まで（date）。まとめて進めるとき
        ``stop_at_big_scene`` なら、大きな場面（決勝・代表決定）の日の前で止まる。
        """
        if mode not in ADVANCE_MODES:
            raise ValueError(f"unknown advance mode: {mode}")
        start = self.state.current_date
        if mode == ADVANCE_DAY:
            result = self.service.next_day(self.session)
            if on_day is not None:
                on_day(result)
            return self._advanced(start, result, "")

        checks: list[Callable[[object], str]] = []
        if mode == ADVANCE_DATE:
            target = date.fromisoformat(target_date)
            if target <= start:
                raise ValueError("指定日は今日より後にしてください")
        else:
            target = start + timedelta(
                days=int(self.config["advance"]["max_days"])
            )
        if mode == ADVANCE_NEXT_MATCH_DAY:
            checks.append(
                lambda _: STOP_MATCH_DAY if self.today_matches() else ""
            )
        if mode == ADVANCE_COMPETITION_START:
            upcoming = self.upcoming_competitions()
            if not upcoming["individual"]:
                raise ValueError(NO_UPCOMING_COMPETITIONS)
            key = "competition_group" if competition_group else "competition_id"
            options = upcoming["groups"] if competition_group else upcoming["individual"]
            option_year = int(school_year) if school_year is not None else None
            selected = next(
                (row for row in options
                 if row[key] == (competition_group or competition_id)
                 and (option_year is None or row.get("school_year", upcoming["school_year"]) == option_year)),
                None,
            )
            if selected is None:
                raise ValueError("候補から、まだ始まっていない大会を選んでください")
            members = selected["members"] if competition_group else [(selected["school_year"], competition_id)]
            seasons = _seasons(self.state)
            competitions = [(seasons[year], cid) for year, cid in members]
            previous_day = self.config["advance"].get("competition_start_previous_day", False)
            offset = timedelta(days=int(previous_day))
            if not isinstance(self.state, CareerState):
                target = min(target, school_year_end(self.state.year))
            stop_message = ""

            def check_competition_start(state) -> str:
                nonlocal stop_message
                dates = (first_match_day(season, cid) for season, cid in competitions)
                first_day = min(filter(None, dates), default="")
                if not first_day or first_day > (state.current_date + offset).isoformat():
                    return ""
                today_iso = state.current_date.isoformat()
                if first_day < today_iso:
                    stop_message = f'{selected["name"]}はすでに始まっています'
                else:
                    opening = "今日" if first_day == today_iso else "明日"
                    stop_message = f'{selected["name"]}が{opening}から始まります'
                return STOP_COMPETITION_START

            if check_competition_start(self.state):
                return self._advanced(start, {}, STOP_COMPETITION_START, stop_message)
            checks.append(check_competition_start)
        if mode == ADVANCE_COMPETITION_END:
            season = _seasons(self.state).get(
                int(school_year) if school_year is not None
                else self.header()["school_year"]
            )
            if season is None or competition_id not in season.competitions:
                raise ValueError("その大会は進行中ではありません")
            checks.append(
                lambda _: STOP_COMPETITION_END
                if season.competitions[competition_id].is_complete else ""
            )
        if stop_at_big_scene:
            checks.append(
                lambda _: STOP_BIG_SCENE if self.big_scene_matches() else ""
            )

        def stop_before(state) -> str:
            for check in checks:
                reason = check(state)
                if reason:
                    return reason
            return ""

        result = self.service.advance_to(
            self.session,
            target.isoformat(),
            stop_before=stop_before if checks else None,
            on_day=on_day,
        )
        stopped = result.get("stopped_reason", "")
        if mode == ADVANCE_COMPETITION_START:
            # 上限日には advance_to のループが入らないため、到着時にも確認する。
            stopped = stopped or check_competition_start(self.state)
            if stopped == STOP_COMPETITION_START:
                return self._advanced(start, result, stopped, stop_message)
        return self._advanced(start, result, stopped)

    def _advanced(self, start: date, result: dict, stopped: str, stop_message: str = "") -> dict:
        header = self.header()
        return {
            "from_date": start.isoformat(),
            "to_date": header["date"],
            "played_match_count": int(result.get("played_match_count", 0)),
            "stopped_reason": stopped,
            "stop_message": stop_message,
            "big_scene_matches": (
                self.big_scene_matches()
                if stopped == STOP_BIG_SCENE else []
            ),
            "header": header,
        }

    # ---- 大会・トーナメント表・試合 ----

    def _plans(self) -> dict:
        plans = getattr(self.state, "plans", None)
        if isinstance(self.state, CareerState) and plans:
            return plans
        return {self.session.plan.year: self.session.plan}

    def _season(self, school_year) -> object:
        season = self._season_of(int(school_year))
        if season is None:
            raise ValueError("その年度の大会の記録はありません")
        return season

    def _season_of(self, year: int):
        """進行中の年度の状態、なければ閉じた年度の状態（見るだけ）。どちらもなければ None。"""
        season = _seasons(self.state).get(year)
        if season is not None:
            return season
        closed = self.service.closed_season(
            self.session.slot_id, year, self.session.plan.rng_seed,
        )
        return closed[0] if closed is not None else None

    def _plan_of(self, year: int):
        """その年度の大会の表示名（閉じた年度は閉じたときに残した名前）。"""
        plan = self._plans().get(year)
        if plan is not None:
            return plan
        closed = self.service.closed_season(
            self.session.slot_id, year, self.session.plan.rng_seed,
        )
        names = closed[1] if closed is not None else {}
        return SimpleNamespace(entries={
            cid: SimpleNamespace(display_name=name) for cid, name in names.items()
        })

    def competitions(self, school_year=None) -> dict:
        """その年度（省くと今の年度）の大会。閉じた年度は見るだけ。"""
        year = int(school_year) if school_year else self._current_year()
        season = self._season_of(year)
        rows = competition_list(
            {year: season}, {year: self._plan_of(year)}, self.service.repo,
            self.names, self.competition_names,
            union_name=lambda sid, cid: self.union_name(sid, cid, year),
        ) if season is not None else []
        # 都道府県で絞るときの、その大会に出られる都道府県（都道府県の大会はその都道府県、
        # 地区大会は地区の都道府県、全国大会は空。記録の画面の絞り込みと同じ）
        prefectures = self._competition_prefectures()
        rows = [{**row, "prefectures": prefectures.get(row["competition_id"], [])} for row in rows]
        return {
            "school_year": year,
            "competitions": rows,
            "school_years": self._years(),
        }

    def bracket(self, school_year, competition_id: str) -> dict:
        season = self._season(school_year)
        names = self.names
        listing = {
            row["competition_id"]: row
            for row in competition_list(
                {int(school_year): season}, {int(school_year): self._plan_of(int(school_year))},
                self.service.repo, names, self.competition_names,
                union_name=lambda sid, cid: self.union_name(sid, cid, int(school_year)),
            )
        }
        if competition_id not in listing:
            raise ValueError("その大会はありません")
        out = {"competition": listing[competition_id]}
        scheduled = season.competitions.get(competition_id)
        if scheduled is None:
            return {**out, "main": None, "entrants": [], "other_matches": [], "names": {},
                    "basis_labels": {}}
        main = main_runtime(scheduled)
        layout = (
            bracket_layout(main, scheduled) if main is not None else None
        )
        others = [
            {**row, "round_name": self.stage_label(row["match_id"], row["group_name"])}
            for row in other_stage_matches(scheduled)
        ]
        ids = {
            team
            for match in others for team in (match["team1_id"], match["team2_id"])
        }
        if layout is not None:
            ids |= {row["school_id"] for row in layout["rows"]}
        first_day = min(
            (m.match_date for m in scheduled.matches.values() if m.match_date),
            default="",
        )
        return {
            **out,
            "main": layout,
            # 選抜の21世紀枠・神宮枠（校名の横の札）
            "basis_labels": self._basis_labels(int(school_year), competition_id),
            "entrants": self._national_entrants(
                int(school_year), competition_id, main,
            ),
            "other_matches": others,
            # 大会の最初の試合の日の名前
            "names": {
                school_id: self.team_name(
                    school_id, competition_id, first_day, int(school_year),
                )
                for school_id in ids if school_id
            },
        }

    def match(self, school_year, competition_id: str, match_id: str) -> dict:
        if int(school_year) not in _seasons(self.state):
            return self._closed_match(int(school_year), competition_id, match_id)
        season = self._season(school_year)
        scheduled = season.competitions.get(competition_id)
        row = (
            scheduled.matches.get(match_id) if scheduled is not None else None
        )
        if row is None:
            raise ValueError("その試合はありません")
        data = row.public_dict()
        data["competition_id"] = competition_id
        detail = None
        if data.get("status") == "completed":
            detail = season.pending_match_details.get(
                f"{competition_id}:{match_id}"
            )
            if detail is None:
                try:
                    detail = self.service.historical_match(
                        self.session.slot_id, int(school_year),
                        competition_id, match_id,
                    )
                except (KeyError, ValueError, OSError):
                    detail = None
        out = match_detail(
            data, detail,
            lambda school_id: self.team_name(
                school_id, competition_id, data.get("match_date", ""), int(school_year),
            ),
            lambda school_id: self._players(season, competition_id, school_id),
            school_year=int(school_year), mercy=self._mercy, wording=getattr(self, "match_wording", None),
        )
        out["school_year"] = int(school_year)
        out["competition_name"] = self._competition_name(
            season, competition_id, out.get("competition_name") or "",
        )
        return out

    def matches_on(self, day: str = "") -> dict:
        """その日の全国の試合（試合の画面の一覧）。日を省くと直近の試合日。"""
        rows = []
        for year, season in _seasons(self.state).items():
            for cid, scheduled in season.competitions.items():
                for row in scheduled.matches.values():
                    if row.match_date and row.team1_id and row.team2_id:
                        rows.append((year, cid, row))
        played = sorted({
            row.match_date for _, _, row in rows if row.status == "completed"
        })
        target = day or (played[-1] if played else self.state.current_date.isoformat())
        names = self.names
        # コールドの試合（年度ごとにまとめて読む）
        called = {}
        for year in {year for year, _, row in rows if row.match_date == target}:
            done = [(cid, row.match_id) for y, cid, row in rows
                    if y == year and row.match_date == target and row.status == "completed"]
            called.update({(year, *key): label for key, label in self._called_many(year, done).items()})
        items = [
            {
                "school_year": year,
                "competition_id": cid,
                "competition_name": self.competition_names(
                    cid,
                    self._competition_name(
                        _seasons(self.state)[year], cid, row.competition_name,
                    ),
                ),
                **{key: value for key, value in _match_fields(row).items()},
                "round_name": row.round_name if row.stage_code == "MAIN"
                else self.stage_label(row.match_id, row.group_name),
                "team1_name": self.team_name(row.team1_id, cid, row.match_date, year),
                "team2_name": self.team_name(row.team2_id, cid, row.match_date, year),
                "called": called.get((year, cid, row.match_id), ""),
            }
            for year, cid, row in rows
            if row.match_date == target
        ]
        items.sort(key=lambda m: (m["competition_name"], m["match_id"]))
        # 前後の試合日（見ている日が試合日でなくても、その前後の日）
        return {
            "date": target,
            "prev_date": next((d for d in reversed(played) if d < target), ""),
            "next_date": next((d for d in played if d > target), ""),
            "matches": items,
        }

    def _national_entrants(self, year: int, competition_id: str, main) -> list[dict]:
        """全国大会の出場校。夏・春は甲子園の通算〇回目つき。並びは ``_entrant_order``。"""
        competition = self.service.repo.competitions.get(competition_id, {})
        if competition.get("competition_level") != "national" or main is None:
            return []
        kind = KOSHIEN_SERIES.get(competition.get("competition_type"))
        history = self._appearance_history(competition_id, main.entrant_school_ids, year)
        areas = self._summer_areas(year) if kind == "summer" else {}
        basis = self._selection_basis(year, competition_id)
        schools = self.service.repo.schools
        rows = []
        for school_id in main.entrant_school_ids:
            row = {
                "school_id": school_id,
                "name": self.union_name(school_id, competition_id, year) or self.names(school_id),
                "prefecture": self.prefectures.get(
                    schools.get(school_id, {}).get("prefecture_code"), ""
                ),
                "prefecture_code": schools.get(school_id, {}).get("prefecture_code", ""),
                # 地区名：夏は代表の大会（北北海道・東東京など）、ほかは都道府県
                "area": areas.get(school_id) or self.prefecture_short(school_id),
                # 地区名の札の色（地方ごと）
                "region_id": self._regions.get(
                    schools.get(school_id, {}).get("prefecture_code"), ""
                ),
                # 選抜の21世紀枠・神宮枠
                "basis_label": BASIS_LABELS.get(basis.get(school_id, ""), ""),
                # 「2年連続15回目」。明治神宮大会はゲームの中の回数だけ（「ゲームで3回目」）
                "appearance_label": self.entry_label(competition_id, year, school_id, history),
            }
            rows.append(row)
        order = self._entrant_order(year, kind, basis)
        return sorted(rows, key=lambda row: (*order(row["school_id"], row["prefecture_code"]), row["name"]))

    def _entrant_order(self, year: int, kind: str | None, basis: dict[str, str]):
        """出場校一覧の並びの鍵（学校ID, 都道府県コード → 並べる値）。config の ``entrant_order``。

        - 夏の甲子園：都道府県コード → 区分（北北海道・南北海道、東東京・西東京、記念大会の北大阪・南大阪…）
        - 選抜：地区（関東の次に東京、中国の次に四国）→ 秋季地区大会の到達点 → 都道府県コード。
          21世紀枠は最後にまとめて都道府県コード順。地区大会の結果がなければ地区 → 都道府県コード
        - ほか：都道府県コード"""
        config = self.config.get("entrant_order", {})
        if kind == "summer":
            competitions = self.service.repo.competitions
            local = self._summer_area_competitions(year)
            area_codes = {
                row["area_id"]: row.get("area_code", "")
                for row in _csv_rows(self.service.repo.data_dir, "competition_areas.csv")
            }
            area_order = list(config.get("summer_area_order", ()))
            districts = commemorative_rules.rule_for(
                commemorative_rules.config_for_data(self.service.repo.data_dir), "national_championship",
            ) or {}

            def area_rank(school_id):
                competition = competitions.get(local.get(school_id, ""), {})
                district = competition.get(commemorative_rules.DISTRICT_KEY)
                if district:
                    names = districts.get("split_prefectures", {}).get(competition.get("prefecture_code", ""), [])
                    return names.index(district) if district in names else len(names)
                code = area_codes.get(competition.get("qualifying_area_id", ""), "")
                return area_order.index(code) if code in area_order else len(area_order)

            return lambda school_id, prefecture: (prefecture, area_rank(school_id))
        if kind == "spring":
            regions = list(config.get("invitational_regions", ()))
            finish = self._autumn_regional_finishes(year)

            def key(school_id, prefecture):
                if basis.get(school_id) == "century":
                    return (len(regions) + 1, 0, prefecture)
                region, depth = finish.get(school_id, (self._regions.get(prefecture, ""), 99))
                return (regions.index(region) if region in regions else len(regions), depth, prefecture)

            return key
        return lambda school_id, prefecture: (prefecture,)

    def _autumn_regional_finishes(self, year: int) -> dict[str, tuple[str, int]]:
        """学校 → (秋季地区大会の地区, 到達点：優勝1・準優勝2・ベスト4は4…)。その年度の秋季地区大会
        （東京は東京都秋季大会）の順位から。選抜の選考に使った並びと同じ。結果がなければ空。"""
        from ..seed_draw import best_of

        season = self._season_of(year)
        out: dict[str, tuple[str, int]] = {}
        for cid, scheduled in (season.competitions.items() if season is not None else ()):
            competition = self.service.repo.competitions.get(cid, {})
            if competition.get("competition_type") != "autumn_regional" or not scheduled.is_complete:
                continue
            outcome = scheduled.to_competition_run().outcome
            for index, school_id in enumerate(outcome.final_ranking_school_ids if outcome else ()):
                out.setdefault(school_id, (competition.get("region_id", ""), best_of(index)))
        return out

    def _selection_basis(self, year: int, competition_id: str) -> dict[str, str]:
        """選抜の出場校 → 選ばれた枠（jingu・century）。

        進行中の年度は選考の記録から、閉じた年度は閉じたときに残した小さな索引から
        引く（年度のスナップショットは戻さない）。"""
        season = _seasons(self.state).get(year)
        if season is None:
            archive = self.service._history_archive(self.session.slot_id)
            return archive.selection_basis(competition_id, year)
        for entry in getattr(season, "history", None) or ():
            if (
                entry.get("action") == "select_invitational"
                and entry.get("competition_id") == competition_id
            ):
                return dict(entry.get("selection_basis") or {})
        return {}

    def _basis_labels(self, year: int, competition_id: str) -> dict[str, str]:
        """選抜の出場校 → 枠の札（「21世紀枠」「神宮枠」）。一般の選考の学校は入れない。

        選抜でない大会と、選考の記録のない年度（ゲーム開始より前）は空。"""
        if self._kind(competition_id) != "spring":
            return {}
        return {
            school_id: BASIS_LABELS[basis]
            for school_id, basis in self._selection_basis(year, competition_id).items()
            if basis in BASIS_LABELS
        }

    def entrant(self, school_year, competition_id: str, school_id: str) -> dict:
        """出場校一覧の右の詳細：総合ランク・レーダー・予選の成績と勝ち上がり。

        予選は、夏の甲子園なら夏の地方大会、選抜・神宮なら秋の都道府県大会と地区大会。
        都道府県の大会は、夏の地方大会（local）も春季・秋季の県大会（prefectural）も入れる。"""
        year = int(school_year)
        competition = self.service.repo.competitions.get(competition_id, {})
        segment = (
            "summer" if competition.get("competition_type") == "national_championship"
            else "autumn"
        )
        results = sorted(
            (
                r for r in self._results(year).get(school_id, [])
                if r["segment"] == segment and (r["level"] in PREFECTURAL_LEVELS or r["level"] == "regional")
            ),
            key=lambda r: r["first_date"],
        )
        return self._school_side(year, school_id, results)

    def school_side(self, school_id: str) -> dict:
        """学校一覧の右の欄：出場校一覧の右の欄と同じ形で、今年度の全大会の勝ち上がり。"""
        if school_id not in self.service.repo.schools:
            raise ValueError("その学校はありません")
        year = self._current_year()
        results = sorted(
            self._results(year).get(school_id, []), key=lambda r: r["first_date"],
        )
        return self._school_side(year, school_id, results)

    def _school_side(self, year: int, school_id: str, results: list[dict]) -> dict:
        """右の欄（総合ランク・レーダー・チーム打率など・大会ごとの勝ち上がり）。

        チームの成績は ``results`` の大会の試合の個人成績の合計。"""
        ids = {r["competition_id"] for r in results}
        games = [
            m for m in self.school_matches(school_id, year)["matches"]
            if m["competition_id"] in ids
        ]
        totals = team_totals(
            school_id,
            (self._match_record(year, m["competition_id"], m["match_id"]) for m in games),
        )
        school = self.service.repo.schools.get(school_id, {})
        return {
            "school_id": school_id,
            "school_year": year,
            "name": self.names(school_id),
            "official_name": self._official_name(school_id),
            "prefecture": self.prefectures.get(school.get("prefecture_code"), ""),
            "ownership": self._ownership(school_id),
            "abilities": self._entrant_abilities(year, [school_id]).get(school_id),
            "stats": totals,
            "results": [
                {
                    "competition_name": r["competition_name"],
                    "finish": r["finish"],
                    "wins": r["wins"],
                    "losses": r["losses"],
                    # 連合チームで出た大会の相手の学校（「連合（相手）」の印）
                    "union": r.get("union", []),
                    "games": [
                        {key: m[key] for key in (
                            "match_id", "match_date", "round_name", "won",
                            "score", "opponent_score", "opponent_name",
                        )} | {"competition_id": m["competition_id"]}
                        for m in games if m["competition_id"] == r["competition_id"]
                    ],
                }
                for r in results
            ],
        }

    def _called(self, year: int, competition_id: str, match_id: str, status: str) -> str:
        """終わった試合がコールドなら「7回コールド」。保存済みの記録から。"""
        if status != "completed":
            return ""
        return self._called_many(year, [(competition_id, match_id)]).get((competition_id, match_id), "")

    def _called_many(self, year: int, keys) -> dict[tuple, str]:
        """(大会ID, 試合ID) → 「7回コールド」（コールドの試合だけ）。

        まだ書き出していない試合はセーブの中の記録、書き出した試合は履歴から、
        点と半イニングの記録だけをまとめて読む。"""
        season = _seasons(self.state).get(year)
        pending = getattr(season, "pending_match_details", None) or {}
        records, rest = {}, []
        for cid, mid in keys:
            detail = pending.get(f"{cid}:{mid}")
            if detail is not None:
                records[cid, mid] = detail
            else:
                rest.append((cid, mid))
        if rest and self.session is not None:
            try:
                records.update(self.service.historical_match_scores(self.session.slot_id, year, rest))
            except (OSError, ValueError):
                pass
        out = {}
        for key, detail in records.items():
            label = called_label(detail, self._mercy)
            if label:
                out[key] = label
        return out

    def _match_record(self, year: int, competition_id: str, match_id: str) -> dict | None:
        """試合の個人成績（終わった試合）。まだ書き出していない試合はセーブの中から。"""
        season = _seasons(self.state).get(year)
        if season is not None:
            detail = season.pending_match_details.get(f"{competition_id}:{match_id}")
            if detail is not None:
                return detail
        try:
            return self.service.historical_match(
                self.session.slot_id, year, competition_id, match_id,
            )
        except (KeyError, ValueError, OSError):
            return None

    def _entrant_abilities(self, year: int, school_ids) -> dict:
        """出場校の能力。能力は今の部員から出すので、前の年度の大会には出さない。"""
        members = self._today_members()
        if year != self._current_year() or members is None:
            return {}
        chosen = {sid: members[sid] for sid in school_ids if sid in members}
        self.abilities.compute(chosen, year, self.session.plan.rng_seed)
        return self.abilities.get(chosen, year)[0]

    def _summer_area_competitions(self, year: int) -> dict[str, str]:
        """夏の代表校 → 代表になった夏の地方大会の大会ID。"""
        season = self._season_of(year)
        if season is None:
            return {}
        out = {}
        for cid, scheduled in season.competitions.items():
            competition = self.service.repo.competitions.get(cid, {})
            if competition.get("competition_type") != "summer_local_qualifier":
                continue
            main = main_runtime(scheduled)
            if main is None or not main.champion_school_id:
                continue
            out[main.champion_school_id] = cid
        return out

    def _summer_areas(self, year: int) -> dict[str, str]:
        """夏の代表校 → 代表になった大会の地区名（北北海道・東東京・青森…）。"""
        competitions = self.service.repo.competitions
        return {
            school_id: self.competition_names(
                cid, competitions.get(cid, {}).get("competition_name", cid),
            ).replace("夏・", "").removesuffix("大会")
            for school_id, cid in self._summer_area_competitions(year).items()
        }

    def team_name(
        self, school_id: str, competition_id: str, day: str = "", year: int | None = None,
    ) -> str:
        """試合に出す校名。全国大会・地区大会では都道府県を添える（横浜（神奈川））。
        夏の甲子園は代表の地区名（東東京など）、地区大会は都道府県大会の順位
        （金沢商（石川1位））。日を渡すと、その日の名前（学校の編集で名前を変える前の
        試合は当時の名前）。``year`` は大会の年度（省くと今の年度）。"""
        name = self.union_name(school_id, competition_id, year, day) or self.names(school_id, day)
        level = self.service.repo.competitions.get(competition_id, {}).get(
            "competition_level", ""
        )
        if not name or level not in ("national", "regional"):
            return name
        tag = self.entry_tags(competition_id, year).get(school_id)
        return f"{name}（{tag or self.prefecture_short(school_id)}）"

    def union(self, school_id: str, competition_id: str, year: int | None = None):
        """その大会で ``school_id`` が代表校の連合チーム（なければ None）。"""
        if not school_id:
            return None
        return next((team for team in self._union_teams(year or self._current_year(), competition_id)
                     if team.lead == school_id), None)

    def _union_teams(self, year: int, competition_id: str) -> tuple:
        """その年度・大会の連合チーム。進行中の年度は年度の状態から、閉じた年度は
        閉じたときに履歴に書いた連合の索引から引く（年度の状態は戻さない）。"""
        season = _seasons(self.state).get(year)
        if season is not None:
            return union_teams(season, competition_id)
        return self._closed_unions(year).get(competition_id, ())

    def _closed_unions(self, year: int) -> dict[str, tuple]:
        """閉じた年度の大会 → 連合チームの並び（セーブを切り替えるまで覚えておく）。"""
        if year not in self._closed_union_cache:
            self._closed_union_cache[year] = {
                cid: tuple(JointTeam(schools[0], tuple(schools)) for schools in teams)
                for cid, teams in self.service.closed_unions(self.session.slot_id, year).items()
            }
        return self._closed_union_cache[year]

    def union_name(
        self, school_id: str, competition_id: str, year: int | None = None, day: str = "",
    ) -> str:
        """連合チームの名前（「代表校・ほかの学校」）。連合でなければ空。"""
        team = self.union(school_id, competition_id, year)
        return team_name(team, lambda sid: self.names(sid, day)) if team is not None else ""

    def entry_tags(self, competition_id: str, year: int | None = None) -> dict[str, str]:
        """学校 → 校名に添える札（夏の甲子園の地区名・地区大会の都道府県の順位）。"""
        year = year or self._current_year()
        key = (year, competition_id, self.state.current_date)
        if key not in self._entry_tags:
            competition = self.service.repo.competitions.get(competition_id, {})
            if competition.get("competition_type") == "national_championship":
                tags = self._summer_areas(year)
            elif competition.get("competition_level") == "regional":
                tags = self._feeder_ranks(year, competition_id)
            else:
                tags = {}
            self._entry_tags = {
                k: v for k, v in self._entry_tags.items() if k[2] == key[2]
            }
            self._entry_tags[key] = tags
        return self._entry_tags[key]

    def _feeder_ranks(self, year: int, competition_id: str) -> dict[str, str]:
        """地区大会に出た学校 → 「石川1位」（その都道府県大会の順位）。"""
        season = self._season_of(year)
        if season is None:
            return {}
        out: dict[str, str] = {}
        # その年度の開催県の追加枠を足したルール（regional_draw.apply_host_quotas）
        # 都道府県大会の順位のルールだけ（選抜の推薦のルールは順位にしない）
        rules = [
            rule for rule in (getattr(season, "regional_feeder_rules", None) or {}).get(competition_id, ())
            if rule.get("source_type") == "prefectural_result"
        ]
        for rule in rules or self._feeder_rules.get(competition_id, ()):
            scheduled = season.competitions.get(rule["source_competition_id"])
            if scheduled is None or not scheduled.is_complete:
                continue
            outcome = scheduled.to_competition_run().outcome
            if outcome is None:
                continue
            limit = max(int(rule.get("rank_to") or 0), int(rule.get("quota") or 0))
            prefecture = _prefecture_short(
                self.prefectures.get(rule.get("source_prefecture_code"), "")
            )
            for index, school_id in enumerate(outcome.final_ranking_school_ids[:limit]):
                out.setdefault(school_id, f"{prefecture}{index + 1}位")
        return out

    def prefecture_short(self, school_id: str) -> str:
        """「神奈川」「東京」「京都」「北海道」（都・府・県を除く）。"""
        code = self.service.repo.schools.get(school_id, {}).get("prefecture_code")
        return _prefecture_short(self.prefectures.get(code, ""))

    def stage_label(self, match_id: str, group_name: str = "") -> str:
        """MAIN 以外の試合の段階（「地区予選　川崎・横浜北地区」など）。"""
        stage = self._stage_names.get(match_id.split("-", 1)[0], "") or "予選"
        return f"{stage}　{group_name}" if group_name else stage

    def _competition_name(self, season, competition_id: str, fallback: str) -> str:
        plan = self._plan_of(season.year)
        entry = plan.entries.get(competition_id) if plan is not None else None
        return (entry.display_name if entry is not None else "") or fallback

    @staticmethod
    def _players(season, competition_id: str, school_id: str) -> dict:
        """その大会の出場メンバー（選手で試合をしているとき）。"""
        resolver = getattr(season.engine, "main_match_resolver", None)
        provider = getattr(resolver, "member_provider", None)
        if provider is None:
            return {}
        members = provider(competition_id, school_id)
        return {player.player_id: player for player in members.players}


    def _roster_players(self, year: int, school_id: str) -> dict:
        """閉じた年度の試合の選手名。名簿（年度ごと、選手IDは変わらない）から。
        3月の大会もあるので前後の年度の名簿も見る。閉じた年度の名簿は試合の履歴に
        書き出してある。選手で試合をしないときは空。"""
        rosters = getattr(self.state, "rosters", None)
        if rosters is None:
            return {}
        players = {}
        # 前後年度は補助に使い、当該年度の記録があればそちらを優先する。
        for roster_year in (year - 1, year + 1, year):
            if roster_year <= rosters.closed_through:
                rows = self.service.closed_roster(
                    self.session.slot_id, roster_year, school_id,
                ) or []
                players.update({
                    row["player_id"]: Player(**{key: row[key] for key in PLAYER_FIELDS})
                    for row in rows
                })
                continue
            try:
                roster = rosters.roster(roster_year, school_id)
            except ValueError:
                continue
            players.update({player.player_id: player for player in roster.players})
        return players

    def _closed_match(self, year: int, competition_id: str, match_id: str) -> dict:
        """閉じた年度の試合（試合の履歴から）。"""
        detail = self.service.historical_match(
            self.session.slot_id, year, competition_id, match_id,
        )
        if detail is None:
            raise ValueError("その試合はありません")
        row = {**detail, "status": "completed"}
        out = match_detail(
            row, detail,
            lambda school_id: self.team_name(
                school_id, competition_id, row.get("match_date", ""), year,
            ),
            lambda school_id: self._union_roster_players(year, competition_id, school_id),
            school_year=year, mercy=self._mercy, wording=getattr(self, "match_wording", None),
        )
        out["school_year"] = year
        out["competition_name"] = self.competition_names(
            competition_id, detail.get("competition_name") or competition_id,
        )
        return out

    def _union_roster_players(self, year: int, competition_id: str, school_id: str) -> dict:
        """閉じた年度の試合の選手名。連合チームなら構成校すべての名簿から（試合の記録の
        学校は代表校）。"""
        team = self.union(school_id, competition_id, year)
        players = {}
        for member in (team.schools if team is not None else (school_id,)):
            players.update(self._roster_players(year, member))
        return players

    # ---- 今日 ----

    def today(self) -> dict:
        """今日の画面：今日の見出し、今日の試合数、注目の試合、前の試合日の結果、直近の大きな結果。"""
        abilities = self._today_abilities()
        previous = self._previous_day_rows()
        return {
            "header": self.header(),
            "featured": self.featured_matches(abilities),
            "previous_day": self.previous_day_results(abilities, previous),
            "headlines": self.headlines(previous),
            "recent_results": self.recent_results(),
        }

    def _today_abilities(self) -> dict:
        """学校ID → 能力（計算済みの学校だけ）。注目の試合の点に使う。"""
        if self.abilities is None:
            return {}
        members = self._today_members()
        if members is None:
            return {}
        return self.abilities.get(members, self._current_year())[0]

    def _competition_type(self, competition_id: str) -> str:
        return self.service.repo.competitions.get(competition_id, {}).get(
            "competition_type", ""
        )

    def _is_national(self, competition_id: str) -> bool:
        return self._competition_type(competition_id) in self.config[
            "national_competition_types"
        ]

    def _featured_score(self, row: dict, abilities: dict) -> float:
        """注目の試合の点：大会の点＋回戦の点＋両校の総合の平均×ability_weight。"""
        rule = self.config["featured_match"]
        points = rule["competition_points"].get(
            self._competition_type(row["competition_id"]),
            rule["other_competition_points"],
        )
        if row.get("stage_code") == "MAIN":
            points += rule["round_points"].get(row.get("round_name", ""), 0)
        overall = [
            abilities[team]["overall"]
            for team in (row["team1_id"], row["team2_id"])
            if abilities.get(team)
        ]
        if len(overall) == 2:
            points += sum(overall) / 2 * float(rule["ability_weight"])
        return points

    def _top_matches(self, rows: list[dict], abilities: dict, count: int) -> list[dict]:
        """点の高い順に count 試合。1つの大会からは max_per_competition 試合まで。"""
        limit = int(self.config["featured_match"]["max_per_competition"])
        scored = sorted(
            (row for row in rows if row.get("team1_id") and row.get("team2_id")),
            key=lambda row: -self._featured_score(row, abilities),
        )
        picked, per_competition = [], {}
        for row in scored:
            if len(picked) >= count:
                break
            key = (row.get("school_year"), row["competition_id"])
            if per_competition.get(key, 0) >= limit:
                continue
            per_competition[key] = per_competition.get(key, 0) + 1
            picked.append(row)
        return picked

    def featured_matches(self, abilities: dict | None = None) -> list[dict]:
        """注目の試合。全国大会の試合は大会ごとの上限なしで先に並べ、残りを点の順に。"""
        if abilities is None:
            abilities = self._today_abilities()
        rows = [
            row for row in self.today_matches()
            if row.get("team1_id") and row.get("team2_id")
        ]
        national = sorted(
            (row for row in rows if self._is_national(row["competition_id"])),
            key=lambda row: -self._featured_score(row, abilities),
        )
        others = [row for row in rows if not self._is_national(row["competition_id"])]
        count = int(self.config["featured_match"]["count"])
        picked = national + self._top_matches(
            others, abilities, max(0, count - len(national)),
        )
        return [self._match_summary(row) for row in picked]

    def _completed_rows(self) -> list[dict]:
        """今の大会の進行にある、終わった試合（両校がそろったもの）。"""
        return [
            {**row.public_dict(), "competition_id": cid, "school_year": year}
            for year, season in _seasons(self.state).items()
            for cid, scheduled in season.competitions.items()
            for row in scheduled.matches.values()
            if row.status == "completed" and row.team1_id and row.team2_id
            and row.match_date
        ]

    def _previous_day_rows(self) -> tuple[str, list[dict]]:
        """前の試合日（今日より前で最後に試合があった日）と、その日の終わった試合。"""
        today = self.state.current_date.isoformat()
        rows = [row for row in self._completed_rows() if row["match_date"] < today]
        if not rows:
            return "", []
        day = max(row["match_date"] for row in rows)
        return day, [row for row in rows if row["match_date"] == day]

    def previous_day_results(self, abilities: dict | None = None, previous=None) -> dict:
        """前の試合日（今日より前で最後に試合があった日）の結果。

        全国大会と地区大会の本大会（config の show_all_*）はその日の全試合、
        それ以外は注目の試合と同じ点の順に other_count 試合まで。
        """
        rule = self.config["previous_day_results"]
        day, rows = previous if previous is not None else self._previous_day_rows()
        if not rows:
            return {"date": "", "date_label": "", "matches": []}
        if abilities is None:
            abilities = self._today_abilities()

        def show_all(row) -> bool:
            return (
                self._competition_type(row["competition_id"])
                in rule["show_all_competition_types"]
                and row.get("stage_code") in rule["show_all_stage_codes"]
            )

        whole = [row for row in rows if show_all(row)]
        whole.sort(key=lambda row: (
            not self._is_national(row["competition_id"]),
            row["competition_id"], row.get("round_no", 0), row["match_id"],
        ))
        others = self._top_matches(
            [row for row in rows if not show_all(row)], abilities,
            int(rule["other_count"]),
        )
        return {
            "date": day,
            "date_label": date_label(date.fromisoformat(day)),
            "matches": [self._match_summary(row) for row in whole + others],
        }

    def recent_results(self) -> list[dict]:
        """直近の大きな結果。

        - 大きな場面（big_scene）の条件に合う決勝のうち、days 日以内のもの
        - 全国大会の national_round_names（準々決勝以降）は、その大会が終わるまで
        - hold_until_national の大会（夏の地方大会）の決勝（代表決定）は、
          同じ年度の対応する全国大会（夏の甲子園）が終わるまで
        全国大会の結果を先に、それぞれ新しい順に count 試合まで。
        夏の地方大会の決勝には qualifier_final を付ける（画面で1行にまとめる）。
        """
        rule = self.config["recent_results"]
        big = self.config["big_scene"]
        since = (
            self.state.current_date - timedelta(days=int(rule["days"]))
        ).isoformat()
        # 年度・全国大会の種類 → 終わっていないか
        national_open = {}
        for year, season in _seasons(self.state).items():
            for cid, scheduled in season.competitions.items():
                ctype = self._competition_type(cid)
                if ctype in self.config["national_competition_types"]:
                    national_open[(year, ctype)] = not scheduled.is_complete
        hold = rule["hold_until_national"]

        def shown(row) -> bool:
            ctype = self._competition_type(row["competition_id"])
            year = row["school_year"]
            if row.get("stage_code") not in big["stage_codes"]:
                return False
            round_name = row.get("round_name", "")
            if (
                ctype in big["competition_types"]
                and round_name in big["round_names"]
                and row["match_date"] >= since
            ):
                return True
            if (
                ctype in self.config["national_competition_types"]
                and round_name in rule["national_round_names"]
                and national_open.get((year, ctype))
            ):
                return True
            return (
                ctype in hold
                and round_name in rule["qualifier_round_names"]
                and bool(national_open.get((year, hold[ctype])))
            )

        def is_qualifier_final(row) -> bool:
            return (
                self._competition_type(row["competition_id"]) in hold
                and row.get("round_name", "") in rule["qualifier_round_names"]
            )

        rows = [row for row in self._completed_rows() if shown(row)]
        rows.sort(key=lambda r: (r["match_date"], r["competition_id"], r["match_id"]),
                  reverse=True)
        rows.sort(key=lambda r: not self._is_national(r["competition_id"]))
        # 夏の地方大会の決勝（代表決定）は、画面で1行にまとめて押すと開く
        return [
            {**self._match_summary(row), "qualifier_final": is_qualifier_final(row)}
            for row in rows[: int(rule["count"])]
        ]

    # ---- 今日の見出し ----

    def headlines(self, previous=None) -> dict:
        """前の試合日の出来事を、新聞の見出しのように大事な順に並べる（headlines.py）。

        その日の試合の記録は1回だけまとめて読み、評判のランクも1回だけ引く。学校の名前・
        選手の名前・過去の出場は、見出しになる学校の分だけ引く。"""
        cfg = self.headline_config
        day, rows = previous if previous is not None else self._previous_day_rows()
        rows = [row for row in rows if row.get("winner_id")]
        if not rows:
            return {"date": "", "items": [], "shown": 0}
        matches = [self._headline_match(row) for row in rows]
        details = self._day_details(rows)
        names = _LazyNames(lambda key: self.team_name(key[1], key[0], day, key[2]))
        ranks = self._reputation_ranks()
        order = self._reputation_labels()
        items = []
        for match in matches:
            key = (match["competition_id"], match["match_id"])
            team_names = names.scope(match["competition_id"], match["school_year"])
            items += headline_rules.match_headlines(
                cfg, match, details.get(key), team_names, ranks, order,
                self._headline_player(match),
            )
        items += self._competition_headlines(matches, day, names, ranks)
        items += self._coach_headlines(matches, day, names)
        out = headline_rules.arrange(cfg, items)
        return {"date": day, **out}

    def _headline_match(self, row: dict) -> dict:
        cid = row["competition_id"]
        year = row["school_year"]
        competition = self.service.repo.competitions.get(cid, {})
        season = _seasons(self.state).get(year)
        name = (
            self._competition_name(season, cid, row.get("competition_name", ""))
            if season is not None else row.get("competition_name", "")
        )
        main = row.get("stage_code") == "MAIN"
        level = competition.get("competition_level", "")
        if not main and level == "regional":
            # 地区大会の予選（北海道の支部予選など）は都道府県大会と同じ格に扱う
            level = "prefectural"
        return {
            "school_year": year, "competition_id": cid, "match_id": row["match_id"],
            "match_date": row["match_date"], "stage_code": row.get("stage_code", ""),
            "round_name": row.get("round_name", "") if main
            else self.stage_label(row["match_id"], row.get("group_name", "")),
            "competition_name": self.competition_names(cid, name),
            "level": level,
            "ctype": competition.get("competition_type", ""),
            "team1_id": row["team1_id"], "team2_id": row["team2_id"],
            "team1_score": row.get("team1_score"), "team2_score": row.get("team2_score"),
            "winner_id": row.get("winner_id", ""),
        }

    def _day_details(self, rows: list[dict]) -> dict[tuple, dict]:
        """(大会ID, 試合ID) → 試合の記録。保存前はセーブの中、保存したものは履歴から年度ごとに1回で読む。"""
        out, rest = {}, {}
        live = _seasons(self.state)
        for row in rows:
            key = (row["competition_id"], row["match_id"])
            season = live.get(row["school_year"])
            detail = season.pending_match_details.get(f"{key[0]}:{key[1]}") if season is not None else None
            if detail is not None:
                out[key] = detail
            else:
                rest.setdefault(row["school_year"], []).append(key)
        for year, keys in rest.items():
            try:
                out.update(self.service.historical_day_match_stats(
                    self.session.slot_id, year, rows[0]["match_date"], keys))
            except (OSError, ValueError):
                pass
        return out

    def _headline_player(self, match: dict):
        """見出しの選手の（名前, 学年）。名簿は必要になった学校の分だけ引く。"""
        season = _seasons(self.state).get(match["school_year"])
        roster_year = player_records._school_year(match["match_date"])
        cid = match["competition_id"]

        def player(school_id: str, player_id: str):
            lookup = self._headline_lookups.get(match["school_year"])
            if lookup is None:
                lookup = self._headline_lookups[match["school_year"]] = self._roster_lookup(season)
            found = lookup.member(roster_year, school_id, player_id, cid)
            if not found:
                return None
            return lookup.name(roster_year, found[0], player_id), found[1]

        return player

    def _competition_headlines(self, matches: list[dict], day: str, names, ranks: dict) -> list[dict]:
        """優勝・夏の甲子園の出場決定・連続出場が途切れた・強豪の早い敗退。"""
        cfg = self.headline_config
        out = []
        finals = [m for m in matches if m["stage_code"] == "MAIN" and m["round_name"] == "決勝"]
        for m in finals:
            team_names = names.scope(m["competition_id"], m["school_year"])
            if m["level"] in ("national", "regional"):
                out.append(headline_rules.champion_headline(
                    cfg, m, team_names, national=m["level"] == "national",
                    nth=self._champion_nth(m),
                ))
        summer = [m for m in matches if m["ctype"] == "summer_local_qualifier"]
        if not summer:
            return out
        summer_cid = next((cid for cid, c in self.service.repo.competitions.items()
                           if c.get("competition_type") == "national_championship"), "")
        year = summer[0]["school_year"]
        alive = self._still_playing({m["competition_id"] for m in summer}, year)
        losers = {}
        for m in summer:
            loser = m["team2_id"] if m["winner_id"] == m["team1_id"] else m["team1_id"]
            if loser not in alive.get(m["competition_id"], set()):
                losers[loser] = m
        champions = {m["winner_id"]: m for m in summer
                     if m["stage_code"] == "MAIN" and m["round_name"] == "決勝"}
        history = self._appearance_history(summer_cid, set(losers) | set(champions), year) if summer_cid else {}

        def koshien(school_id):
            count, years, uncertain = actual_history(
                self.actual_koshien.get(school_id, {}).get("summer"), "summer")
            game = {y for y in history.get(school_id, {}).get("appear", ()) if y < year}
            return count + len(game), years | game, uncertain

        for school_id, m in champions.items():
            count, years, uncertain = koshien(school_id)
            kind, n = headline_rules.qualify_kind(cfg, count, years, year, uncertain)
            out.append(headline_rules.qualify_headline(
                cfg, m, names.scope(m["competition_id"], year), school_id, kind, n,
                self.entry_label(summer_cid, year, school_id, history),
            ))
        early = cfg["early_exit"]
        games = None
        for school_id, m in losers.items():
            team_names = names.scope(m["competition_id"], year)
            _, years, uncertain = koshien(school_id)
            streak = headline_rules.koshien_streak(years, year, uncertain)
            if streak and streak >= int(cfg["koshien"]["broken_streak_years"]):
                out.append(headline_rules.streak_broken_headline(cfg, m, team_names, school_id, streak))
                continue
            if m["ctype"] not in early["competition_types"] or ranks.get(school_id) not in early["ranks"]:
                continue
            if games is None:
                games = self._games_played({x["competition_id"] for x in summer}, year, day)
            if games.get((m["competition_id"], school_id), 0) <= int(early["max_games"]):
                out.append(headline_rules.early_exit_headline(cfg, m, team_names, school_id, ranks[school_id]))
        return out

    def _champion_nth(self, match: dict) -> str:
        """全国大会・地区大会の優勝に添える「初優勝」「2年連続3回目の優勝」。

        甲子園は実際の記録＋ゲームの中で数える。ほかの大会はゲームの中の記録しかないので、
        連続・◯年ぶりのときだけ添える（「初優勝」はゲームを始める前を知らないので言わない）。"""
        cid, year, winner = match["competition_id"], match["school_year"], match["winner_id"]
        history = self._appearance_history(cid, [winner], year)
        label = self.entry_label(cid, year, winner, history, champion=True)
        if self._kind(cid):
            return label
        if "連続" in label or "ぶり" in label:
            return label
        return ""

    def _still_playing(self, competition_ids, year: int) -> dict[str, set]:
        """大会 → まだ試合が残っている学校（負けても次がある予選の組など）。"""
        season = _seasons(self.state).get(year)
        out = {}
        for cid in competition_ids:
            scheduled = season.competitions.get(cid) if season is not None else None
            out[cid] = {
                team for row in (scheduled.matches.values() if scheduled is not None else ())
                if row.status != "completed" for team in (row.team1_id, row.team2_id) if team
            }
        return out

    def _games_played(self, competition_ids, year: int, day: str) -> dict[tuple, int]:
        """(大会, 学校) → その日までに終わった試合の数。"""
        season = _seasons(self.state).get(year)
        out: dict[tuple, int] = {}
        for cid in competition_ids:
            scheduled = season.competitions.get(cid) if season is not None else None
            for row in (scheduled.matches.values() if scheduled is not None else ()):
                if row.status == "completed" and row.match_date and row.match_date <= day:
                    for team in (row.team1_id, row.team2_id):
                        out[cid, team] = out.get((cid, team), 0) + 1
        return out

    def _coach_headlines(self, matches: list[dict], day: str, names) -> list[dict]:
        """監督の甲子園の勝利・公式戦の通算勝利の区切り（ゲームを始めてからの試合だけ）。"""
        book = getattr(self.state, "coaches", None)
        if book is None:
            return []
        cfg = self.headline_config["coach"]
        on = date.fromisoformat(day)
        winners = {}
        for m in matches:
            coach = book.for_school(m["winner_id"], on=on)
            if coach is not None:
                winners[coach.coach_id] = (m, coach.display_name)
        if not winners:
            return []
        index = self._coach_index()
        schools = {p["school_id"] for cid in winners for p in index.by_coach.get(cid, [])}
        live = _seasons(self.state)
        archive = self.service._history_archive(self.session.slot_id)
        first = f"{book.first_year}-04-01"
        facts = {}
        # 進行中の年度はセーブの中から数えるので、履歴は閉じた年度だけ読む
        closed_until = (f"{min(live)}-03-31" if live else day)
        for row in archive.schools_match_facts(schools, first, min(day, closed_until)):
            if row["year"] not in live:
                facts[row["year"], row["competition_id"], row["match_id"]] = row
        for year, season in live.items():
            for cid, scheduled in season.competitions.items():
                for row in scheduled.matches.values():
                    # 監督の記録はゲームを始めた年度の4月1日から（監督の画面と同じ。3月の試合は数えない）
                    if (row.status == "completed" and row.match_date and first <= row.match_date <= day
                            and (row.team1_id in schools or row.team2_id in schools)):
                        facts[year, cid, row.match_id] = row.public_dict()
        wins, koshien = {}, {}
        for (_, cid, _), row in facts.items():
            played = actual_match_date(row)
            if played is None or not first <= played.isoformat() <= day:
                continue
            school = row["team1_id"] if row["team1_score"] > row["team2_score"] else row["team2_id"]
            coach = book.for_school(school, on=played)
            if coach is None or coach.coach_id not in winners:
                continue
            wins[coach.coach_id] = wins.get(coach.coach_id, 0) + 1
            if self._kind(cid):
                koshien[coach.coach_id] = koshien.get(coach.coach_id, 0) + 1
        out = []
        for coach_id, (m, coach_name) in winners.items():
            team_names = names.scope(m["competition_id"], m["school_year"])
            count = koshien.get(coach_id, 0)
            if self._kind(m["competition_id"]) and count and count % int(cfg["koshien_win_step"]) == 0:
                out.append(headline_rules.coach_headline(
                    self.headline_config, m, team_names, m["winner_id"], coach_name, koshien=True, wins=count))
            count = wins.get(coach_id, 0)
            if count and count % int(cfg["win_step"]) == 0:
                out.append(headline_rules.coach_headline(
                    self.headline_config, m, team_names, m["winner_id"], coach_name, koshien=False, wins=count))
        return out

    def _match_summary(self, row: dict) -> dict:
        cid = row["competition_id"]
        year = row.get("school_year") or self._current_year()
        season = _seasons(self.state).get(year)
        name = (
            self._competition_name(season, cid, row.get("competition_name", ""))
            if season is not None else row.get("competition_name", "")
        )
        return {
            "school_year": year,
            "competition_id": cid,
            "competition_name": self.competition_names(cid, name),
            "match_id": row["match_id"],
            "match_date": row.get("match_date", ""),
            "round_name": row.get("round_name", "") if row.get("stage_code") == "MAIN"
            else self.stage_label(row["match_id"], row.get("group_name", "")),
            "team1_id": row["team1_id"], "team2_id": row["team2_id"],
            "team1_name": self.team_name(row["team1_id"], cid, row.get("match_date", ""), year),
            "team2_name": self.team_name(row["team2_id"], cid, row.get("match_date", ""), year),
            "team1_score": row.get("team1_score"),
            "team2_score": row.get("team2_score"),
            "winner_id": row.get("winner_id", ""),
            "status": row.get("status", ""),
            "called": self._called(year, cid, row["match_id"], row.get("status", "")),
        }

    # ---- 記録 ----

    def records_entrants(self, filters=None) -> dict:
        return self._records_history(filters, entrants=True)

    def _record_catalog(self, years=None) -> tuple[list[dict], dict]:
        """記録の画面の大会の一覧（季節・区分・地域・都道府県）と地域の名前。

        ``years`` は記録のある年度。記念大会の年だけの区分の大会（北大阪など）は、その中に
        記念大会の年があるときだけ入れる（省くとゲームの記録のある年度すべて）。"""
        from .competition_views import _level

        memberships = _csv_rows(self.service.repo.data_dir, 'prefecture_region_memberships.csv')
        region_names = {r['region_id']: r['region_name']
                        for r in _csv_rows(self.service.repo.data_dir, 'baseball_regions.csv')}
        years = list(years) if years is not None else self._record_years()
        held = self._held_in(years)
        catalog = record_filters.build_catalog(
            self.service.repo.competitions, memberships, _level, self.competition_names,
            held=lambda c: not c.get(commemorative_rules.PARENT_KEY) or held(c))
        return catalog, region_names

    def _record_years(self) -> list[int]:
        """ゲームの記録のある年度（進行中の年度と閉じた年度）。"""
        years = list(_seasons(self.state)) if self.session is not None else []
        bounds = self.service._history_archive(self.session.slot_id).best8_bounds() if self.session else None
        if bounds:
            years += list(range(bounds[0], bounds[1] + 1))
        return sorted(set(years))

    def _held_in(self, years):
        """大会の行 → ``years`` のどれかで開かれるか（記念大会の区分の大会・もとの大会。commemorative.py）。"""
        config = commemorative_rules.config_for_data(self.service.repo.data_dir)
        parents = commemorative_rules.split_parents(self.service.repo.data_dir)
        return lambda competition: commemorative_rules.held_in(config, competition, years, parents)

    @staticmethod
    def _map_picked(catalog, filters) -> dict:
        """地図でマスを押したとき（``map_pick``: {prefecture, area}）は、その絞り込みに直す。"""
        f = dict(filters or {})
        picked = f.pop('map_pick', None)
        if isinstance(picked, dict):
            f = record_filters.map_pick(catalog, f, str(picked.get('prefecture') or ''),
                                        str(picked.get('area') or ''))
        return f

    def records_filter_options(self, filters=None) -> dict:
        """地図の画面で季節・区分を変えたときの、選べる地域・都道府県・大会（``cascade_filters``）。
        表の行は読まない。"""
        catalog, region_names = self._record_catalog()
        f, options, eligible = record_filters.cascade_filters(
            catalog, self._map_picked(catalog, filters), region_names, self.prefectures)
        return {'filters': f, 'options': options, 'competitions': eligible}

    def records_best8(self, filters=None) -> dict:
        return self._records_history(filters)

    def _records_history(self, filters=None, *, entrants=False) -> dict:
        """大会別の複数年度一覧。現在のランタイムと封印時の小さな索引だけを読む。"""
        from ..competition_history import FINISHES, best8_record, entrants_record
        from .competition_views import _level

        f = dict(filters or {})
        archive = self.service._history_archive(self.session.slot_id)
        bounds = archive.best8_bounds()
        live = _seasons(self.state)
        years = list(live) + (list(bounds) if bounds else [])
        earliest, latest = min(years), max(years)
        count = int(f.get('count') or 10)
        if count not in (5, 10, 20):
            raise ValueError('表示年数は5・10・20年から選んでください')
        last = int(f.get('end') or latest)
        # 既定の範囲はゲーム開始の年度（記録のある最も古い年度）から
        first = int(f.get('start') or max(earliest, last - count + 1))
        if first < 1 or last > latest or first > last:
            raise ValueError('開始年度・終了年度を確認してください')
        competitions = self.service.repo.competitions
        catalog, region_names = self._record_catalog(range(earliest, latest + 1))
        f = self._map_picked(catalog, f)
        f, options, eligible = record_filters.cascade_filters(catalog, f, region_names, self.prefectures)
        cid = f['competition_id']
        show_upcoming = bool(f.get('show_upcoming'))
        only_entered = bool(f.get('only_entered'))
        f.update(count=count, show_upcoming=show_upcoming, only_entered=only_entered)
        reader = archive.competition_entrants if entrants else archive.competition_best8
        stored = {r['school_year']: r for r in reader(cid, first, last)} if cid else {}
        rows = []
        hidden_upcoming = 0
        labelled = []
        # ゲーム開始より前の年度は「記録なし」で並べず、範囲だけを返す（画面で1行にする）
        before_start = (
            {'start': first, 'end': min(last, earliest - 1)} if first < earliest else None
        )
        for year in range(last, max(first, earliest) - 1, -1) if cid else ():
            season = live.get(year)
            if season is not None and cid in season.annual_templates:
                plan = self._plans().get(year)
                entry = plan.entries.get(cid) if plan is not None else None
                row = (entrants_record(season, cid, self.service.repo, entry.display_name if entry else '')
                       if entrants else best8_record(season, cid, entry.display_name if entry else ''))
            else:
                row = stored.get(year, {'school_year': year, 'competition_id': cid,
                    'competition_name': '', 'status': '記録なし',
                    'groups': {finish: [] for finish in FINISHES}})
            # まだ行われていない年度は既定で隠す（切り替えで出す）。出場校が決まっていれば出場校の表には出す
            if row['status'] == '未開催' and not show_upcoming and not row.get('entrants'):
                hidden_upcoming += 1
                continue
            # 「2年連続15回目」（出場）と、優勝校の「2年ぶり5回目の優勝」
            if entrants:
                row = {**row, 'entrants': [{**school,
                    'name': self.names(school['school_id'], school['date'])}
                    for school in row.get('entrants', [])]}
            else:
                row = {**row, 'groups': {finish: [
                    {**school, 'name': self.names(school['school_id'], school['date']),
                     'prefecture': self.prefectures.get(self.service.repo.schools.get(
                         school['school_id'], {}).get('prefecture_code'), ''),
                     'finish': finish}
                    for school in row['groups'][finish]] for finish in FINISHES}}
            row['edition'] = record_filters.edition(row.get('competition_name', ''))
            labelled.append(row)
            row['can_open'] = (season is not None and cid in season.annual_templates) or year in stored
            rows.append(row)
        # 「2年連続15回目」（出場）と、優勝校の「2年ぶり5回目の優勝」。表に出す学校だけ、索引から1回で引く
        def schools_of(row):
            return row.get('entrants') or [s for group in row.get('groups', {}).values() for s in group]
        if labelled:
            history = self._appearance_history(
                cid, {s['school_id'] for row in labelled for s in schools_of(row)},
                max(row['school_year'] for row in labelled))
            for row in labelled:
                for school in schools_of(row):
                    school['count_label'] = self.entry_label(cid, row['school_year'], school['school_id'], history)
                    if school.get('finish') == '優勝':
                        school['champion_label'] = self.entry_label(
                            cid, row['school_year'], school['school_id'], history, champion=True)
        # 選抜の21世紀枠・神宮枠。選考の記録を年度ごとに1回だけ引く
        if labelled and self._kind(cid) == 'spring':
            for row in labelled:
                labels = self._basis_labels(row['school_year'], cid)
                for school in schools_of(row):
                    school['basis_label'] = labels.get(school['school_id'], '')
        # 「8強以上3回目」：ゲーム開始からその年度までのベスト8以上の回数（実際の記録は足さない）
        if labelled and not entrants:
            top = max(row['school_year'] for row in labelled)
            years_of = record_filters.best8_years(
                [best8_record(season, cid) for year, season in live.items()
                 if year <= top and cid in season.annual_templates],
                archive.competition_best8_years(cid, top))
            for row in labelled:
                for school in schools_of(row):
                    school['best8_label'] = record_filters.best8_label(
                        years_of.get(school['school_id'], ()), row['school_year'])
        competition = competitions.get(cid, {})
        summer = competition.get('competition_type') == 'national_championship'
        # 夏の代表地区は、表に出す年度（まだ行われていないので隠した年度は除く）に開かれた
        # 地方大会（記念大会の年は北大阪・南大阪など）
        held = self._held_in([row['school_year'] for row in rows])
        summer_areas = sorted(
            ([c['competition_id'], c['name'].replace('夏・', '')] for c in catalog
             if competitions[c['competition_id']].get('competition_type') == 'summer_local_qualifier'
             and held(competitions[c['competition_id']])),
            key=lambda area: (competitions[area[0]].get('prefecture_code', ''), area[0]))
        matrix = competition.get('competition_level') in ('national', 'regional')
        axes = None
        if entrants and matrix:
            entry = next((c for c in catalog if c['competition_id'] == cid), None)
            axes = record_filters.place_entrants(
                rows, record_filters.entrant_axes(entry, _level(competition), summer, summer_areas,
                                                  self.prefectures),
                summer, only_entered)
        return {'filters': f, 'start': first, 'end': last, 'earliest': earliest, 'latest': latest,
                'years': list(range(latest, earliest - 1, -1)),
                'before_start': before_start, 'hidden_upcoming': hidden_upcoming,
                'catalog': catalog, 'competitions': eligible, 'options': options, 'rows': rows,
                'prefectures': sorted(self.prefectures.items()),
                'competition_name': next((c['name'] for c in eligible if c['competition_id'] == cid), ''),
                'summer': summer, 'matrix': matrix, 'axes': axes,
                'empty_hint': record_filters.empty_hint(
                    rows=len(rows), hidden_upcoming=hidden_upcoming, before_start=before_start,
                    earliest=earliest, axes=None if axes is None else len(axes),
                    only_entered=only_entered)}

    # ---- 記録：個人の記録 ----

    def _roster_lookup(self, season=None) -> player_records.RosterLookup:
        """名簿から名前・学年を引く。``season`` を渡すと、その年度の連合チームの構成校からも引く。"""
        return player_records.RosterLookup(
            getattr(self.state, "rosters", None),
            lambda year, school_id: self.service.closed_roster(self.session.slot_id, year, school_id),
            player_records.union_partners(season) if season is not None else None,
        )

    def player_tallies(self) -> dict[int, player_records.PlayerTally]:
        """年度 → 個人の記録の集計。

        閉じた年度は年度を閉じるときに履歴に残した集計を読む（なければ試合の記録から一度だけ
        つくって残す）。進行中の年度は、前に開いたときから増えた試合だけを足す。"""
        archive = self.service._history_archive(self.session.slot_id)
        live = _seasons(self.state)
        for year in self._years():
            # 進行中に足していた年度が閉じたら、年度を閉じるときに残した最終の集計に入れ替える
            if year in live or (year in self._tallies and year not in self._live_tallies):
                continue
            self._live_tallies.discard(year)
            blob = archive.player_records(year)
            try:
                tally = player_records.PlayerTally.from_blob(blob) if blob is not None else None
            except ValueError:
                tally = None  # 集計の形が古い（作り直す）
            if tally is not None:
                self._tallies[year] = tally
            else:
                lookup = self._roster_lookup(self._season_of(year))
                tally = player_records.build_tally(year, archive.year_matches(year), lookup.member)
                archive.store_player_records(year, tally.to_blob())
                self._tallies[year] = tally
        for year, season in live.items():
            self._live_tallies.add(year)
            lookup = self._roster_lookup(season)
            tally = self._tallies.setdefault(year, player_records.PlayerTally(year=year))
            missing = {
                (cid, row.match_id): row.match_date
                for cid, scheduled in season.competitions.items()
                for row in scheduled.matches.values()
                if row.status == "completed" and f"{cid}|{row.match_id}" not in tally.seen
            }
            if not missing:
                continue
            pending = season.pending_match_details
            rest = {}
            for (cid, match_id), day in missing.items():
                detail = pending.get(f"{cid}:{match_id}")
                if detail:
                    tally.add(cid, match_id, {**detail, "match_date": detail.get("match_date") or day},
                              lookup.member)
                else:
                    rest[cid, match_id] = day
            if len(rest) > 50:
                # 初めて開いたときは、履歴の試合を1つの接続でまとめて読む
                skip = {tuple(key.split("|")) for key in tally.seen}
                for cid, match_id, detail in archive.year_matches(year, skip):
                    tally.add(cid, match_id, detail, lookup.member)
            else:
                for (cid, match_id), day in rest.items():
                    detail = self.service.historical_match(self.session.slot_id, year, cid, match_id)
                    if detail:
                        tally.add(cid, match_id, detail, lookup.member)
        return self._tallies

    def records_players(self, filters=None) -> dict:
        """記録の画面の「個人の記録」：部門ごとの上位と達成の記録。

        絞り込みは年度（1年度・通算）・大会（1つ・その年度の公式戦すべて）・地域・都道府県・学年。
        打率・防御率は規定（チームの試合数×係数と最低の数。``config/screen/screen_v1.json`` の
        ``player_records``）を満たす選手だけ。"""
        from .competition_views import _level

        rule = self.config["player_records"]
        limit = int(rule["leaders"])
        f = dict(filters or {})
        tallies = self.player_tallies()
        # 同じ絞り込みは、試合が増えていなければ前に出したものを使う（戻る・切り替え）
        memo = (json.dumps(f, sort_keys=True, default=str), tuple((y, id(t), len(t.seen), len(t.teams))
                                                                 for y, t in sorted(tallies.items())))
        if memo in self._records_players_memo:
            return self._records_players_memo[memo]
        years = sorted((y for y, t in tallies.items() if t.seen or t.teams), reverse=True)
        current = self._current_year()
        default_year = current if current in years else (years[0] if years else current)
        year = f.get("year") or default_year
        if year != "all":
            year = int(year)
            if year not in tallies:
                raise ValueError("その年度の記録はありません")
        f["year"] = year
        chosen = None if year == "all" else {year}
        # 地域・都道府県（学校の所在地。地域は秋の地区割り＝地図の色分け）
        region_names = {r["region_id"]: r["region_name"]
                        for r in _csv_rows(self.service.repo.data_dir, "baseball_regions.csv")}
        regions = sorted(set(self._regions.values()))
        if f.get("region") not in regions:
            f["region"] = ""
        prefectures = sorted(code for code, region in self._regions.items()
                             if not f["region"] or region == f["region"])
        if f.get("prefecture") not in prefectures:
            f["prefecture"] = ""
        schools = self.service.repo.schools

        def school_ok(school_id):
            pref = schools.get(school_id, {}).get("prefecture_code", "")
            if f["prefecture"]:
                return pref == f["prefecture"]
            return not f["region"] or self._regions.get(pref) == f["region"]

        place = school_ok if f["prefecture"] or f["region"] else None
        grade = int(f["grade"]) if str(f.get("grade") or "") in ("1", "2", "3") else None
        f["grade"] = grade or ""
        # 大会：選んだ年度に記録のある大会（地域・都道府県を選んだら、そこの学校が出られる大会）
        memberships = _csv_rows(self.service.repo.data_dir, "prefecture_region_memberships.csv")
        competitions = self.service.repo.competitions
        # 記念大会の年だけの区分の大会も入れる（記録のない大会は下で外す）
        catalog = {c["competition_id"]: c for c in record_filters.build_catalog(
            competitions, memberships, _level, self.competition_names, held=lambda c: True)}
        # 大会の並び：全国 → 地区 → 都道府県（都道府県コード順）、同じところは春・夏・秋
        levels = {"national": 0, "regional": 1, "local": 2}
        segments = {"spring": 0, "summer": 1, "autumn": 2}
        order = {
            c: (levels.get(entry["level"], 3), entry["prefecture"] or (entry["prefectures"] or [""])[0],
                segments.get(entry["segment"], 3), c)
            for c, entry in catalog.items()
        }
        played = {
            key.split("|")[1] for y, tally in tallies.items() if chosen is None or y in chosen
            for key in tally.teams
        }

        def reachable(entry):
            if entry["level"] == "national":
                return True
            if f["prefecture"]:
                return f["prefecture"] in entry["prefectures"]
            if f["region"]:
                return f["region"] in entry["regions"] or any(
                    self._regions.get(p) == f["region"] for p in entry["prefectures"])
            return True

        options = [
            {"competition_id": cid, "name": catalog[cid]["name"], "level": catalog[cid]["level"]}
            for cid in sorted(competitions, key=lambda c: order.get(c, (9,)))
            if cid in played and cid in catalog and reachable(catalog[cid])
        ]
        if f.get("competition_id") not in {c["competition_id"] for c in options}:
            f["competition_id"] = ""
        cid = f["competition_id"]
        rule = player_records.rule_for(rule, cid)
        scope = {"years": chosen, "competition_id": cid, "school_ok": place, "grade": grade}
        merged = player_records.merge(tallies.values(), **scope)
        lookup = self._roster_lookup()

        def person(school_id, player_id, years_of):
            last = max(years_of) if years_of else default_year
            tally = tallies.get(last)
            # 3月に始まる大会だけに出た年度は、まだその年度の名簿がない（前の年度の名簿で引く）
            roster_year = next((y for y in (last, last - 1) if lookup.name(y, school_id, player_id)), last)
            return {
                "school_id": school_id, "player_id": player_id, "player_year": roster_year,
                "name": lookup.name(roster_year, school_id, player_id) or "（名簿なし）",
                "school_name": self.names(school_id),
                "prefecture": _prefecture_short(self.prefectures.get(
                    schools.get(school_id, {}).get("prefecture_code", ""), "")),
                "grade": tally.grades.get(f"{last}|{player_id}", "") if tally else "",
            }

        categories = []
        for key, label, kind, needs_rule, lower in player_records.CATEGORIES:
            rows = merged["batters" if kind == "batting" else "pitchers"]
            eligible = (lambda ident, total, kind=kind: player_records.qualifies(total, kind, rule)) \
                if needs_rule else None
            out = []
            for item in player_records.leaders(rows, key, lower_first=lower, limit=limit, eligible=eligible):
                total = item["total"]
                ident = (item["school_id"], item["player_id"])
                value = item["value"]
                if key == "average":
                    shown, note = player_records.average_label(value), f"{total['at_bats']}打数{total['hits']}安打"
                elif key == "era":
                    shown, note = player_records.era_label(value), \
                        f"{player_records.innings_label(total['outs_recorded'])}回"
                else:
                    shown, note = str(value), f"{total['games']}試合"
                out.append({**person(*ident, merged["years_of"][ident]), "rank": item["rank"],
                            "value": shown, "note": note, "rest": item.get("rest", 0)})
            categories.append({"key": key, "label": label, "kind": kind, "qualified": needs_rule, "rows": out})

        def competition_label(competition_id):
            return catalog.get(competition_id, {}).get("name", competition_id)

        def holder(row, school_year):
            return {**person(row["school_id"], row["player_id"], {school_year}),
                    **({"match_id": row["match_id"], "match_date": row["match_date"],
                        "season_year": row.get("season_year", school_year),
                        "opponent_id": row.get("opponent_id", ""),
                        "opponent_name": self.names(row["opponent_id"]) if row.get("opponent_id") else ""}
                       if "match_id" in row else {})}

        feats = [
            {**holder(feat, feat["school_year"]), "school_year": feat["school_year"], "kind": feat["kind"],
             "label": player_records.FEAT_LABELS[feat["kind"]],
             "competition_id": feat["competition_id"],
             "competition_name": competition_label(feat["competition_id"]),
             "detail": player_records.feat_detail(feat)}
            for feat in player_records.feats(tallies.values(), **scope)
        ]
        bests = []
        for kind, rows in (("strikeouts", player_records.most_strikeouts(tallies.values(), **scope)),
                           ("home_runs", player_records.most_home_runs(tallies.values(), **scope))):
            for row in rows:
                bests.append({
                    "kind": kind, "school_year": row["school_year"], "season_year": row["season_year"],
                    "competition_id": row["competition_id"],
                    "competition_name": competition_label(row["competition_id"]),
                    "value": row["value"],
                    "holders": [holder(h, row["school_year"]) for h in row["holders"]],
                })
        bests.sort(key=lambda r: (-r["school_year"], order.get(r["competition_id"], (9,))))
        result = {
            "filters": f,
            "years": [["all", "通算"]] + [[y, f"{y}年度"] for y in years],
            "competitions": options,
            "regions": [[r, region_names.get(r, r)] for r in regions],
            "prefectures": [[p, self.prefectures.get(p, p)] for p in prefectures],
            "map_prefectures": sorted(self._regions),
            "rule": {"plate_appearances": rule["plate_appearances_per_team_game"],
                     "innings": rule["innings_per_team_game"], "leaders": limit,
                     "minimum": rule["minimum"]},
            "categories": categories,
            "feats": feats,
            "strikeouts": [r for r in bests if r["kind"] == "strikeouts"],
            "home_runs": [r for r in bests if r["kind"] == "home_runs"],
            "undecided": sum(t.undecided for y, t in tallies.items() if chosen is None or y in chosen),
        }
        if len(self._records_players_memo) >= 8:
            self._records_players_memo.pop(next(iter(self._records_players_memo)))
        self._records_players_memo[memo] = result
        return result

    # ---- 記録：ランキング ----

    RANKING_PERIODS = rankings.PERIODS

    def ranking_tallies(self) -> dict[int, dict]:
        """年度 → ランキングの集計（ゲームの記録だけ）。

        閉じた年度は試合の履歴に残した集計を読む（なければ年度の成績から一度だけ作って残す）。
        進行中の年度は、終わった大会だけを毎回数える（その年度の成績は読み直さない）。"""
        archive = self.service._history_archive(self.session.slot_id)
        live = _seasons(self.state)
        closed = [y for y in self._years() if y not in live and y not in self._ranking_years]
        stored = archive.school_rankings(closed) if closed else {}
        for year in closed:
            try:
                tally = rankings.from_blob(stored[year]) if year in stored else None
            except ValueError:
                tally = None  # 集計の形が古い（作り直す）
            if tally is None:
                tally = rankings.year_tally(self._results(year))
                archive.store_school_rankings(year, rankings.to_blob(tally))
            self._ranking_years[year] = tally
        out = {y: t for y, t in self._ranking_years.items() if y not in live}
        for year, season in live.items():
            out[year] = rankings.year_tally(
                self._results(year),
                lambda cid, season=season: cid in season.competitions and season.competitions[cid].is_complete,
            )
        return out

    def koshien_game_years(self) -> dict[int, list[dict]]:
        """年度 → 甲子園（夏・選抜）の試合（ゲームの記録だけ）。

        閉じた年度は試合の要約の索引から一度だけ読んで覚えておく。進行中の年度は、終わった大会の
        試合だけを毎回読む（ランキングの ``ranking_tallies`` と同じ）。"""
        competitions = self.service.repo.competitions
        live = _seasons(self.state)
        for year in self._years():
            if year in live or year in self._koshien_game_years:
                continue
            self._koshien_game_years[year] = rankings.koshien_games(self._year_rows(year)[0], competitions)
        out = {y: g for y, g in self._koshien_game_years.items() if y not in live}
        for year, season in live.items():
            out[year] = rankings.koshien_games(
                self._year_rows(year)[0], competitions,
                lambda cid, season=season: cid in season.competitions and season.competitions[cid].is_complete,
            )
        return out

    def _matchups(self, f: dict, years, tile_of, tiles) -> dict:
        """都道府県別の対戦成績（49の地域。北海道・東京は夏の代表区分）。

        地域を選んでいなければ地域ごとの通算といちばん勝ち越し・負け越している相手、選んでいれば
        相手の地域ごとの勝敗と試合の一覧。"""
        games = self.koshien_game_years()
        names = dict(tiles)
        order = {code: i for i, (code, _) in enumerate(tiles)}
        table = rankings.matchups(games, years, f["kind"], tile_of)

        def opponent(found):
            return None if found is None else {**found, "name": names.get(found["area"], "")}

        rows = []
        for code, name in tiles:
            entry = table.get(code, {"wins": 0, "losses": 0, "rate": None, "opponents": {}})
            best, worst = rankings.best_and_worst(entry["opponents"], order)
            rows.append({"area": code, "name": name, "order": order[code], "wins": entry["wins"],
                         "losses": entry["losses"], "rate": entry["rate"],
                         "best": opponent(best), "worst": opponent(worst)})
        out = {"rows": rows, "selected": None, "years": sorted(games)}
        area = f.get("area")
        if area in table or area in names:
            entry = table.get(area, {"wins": 0, "losses": 0, "rate": None, "opponents": {}})
            opponents = sorted(
                ({"area": code, "name": names.get(code, code), "wins": w, "losses": l,
                  "rate": w / (w + l), "same": code == area}
                 for code, (w, l) in entry["opponents"].items()),
                key=lambda r: (-(r["wins"] + r["losses"]), -(r["wins"] - r["losses"]), order.get(r["area"], 99)))
            listed = []
            for game in rankings.area_games(games, years, f["kind"], tile_of, area):
                cid, year, day = game["competition_id"], game["school_year"], game["match_date"]
                competition = self.service.repo.competitions.get(cid, {})
                mine = game["side"]
                listed.append({
                    "school_year": year, "competition_id": cid, "match_id": game["match_id"],
                    "match_date": day, "round_name": game["round_name"],
                    "competition_name": self.competition_names(cid, competition.get("competition_name", cid)),
                    "school_id": game[f"team{mine}_id"],
                    "school_name": self.union_name(game[f"team{mine}_id"], cid, year, day) or self.names(game[f"team{mine}_id"], day),
                    "opponent_id": game[f"team{3 - mine}_id"],
                    "opponent_name": (self.union_name(game[f"team{3 - mine}_id"], cid, year, day)
                                      or self.names(game[f"team{3 - mine}_id"], day)),
                    "opponent_area": names.get(game[f"team{3 - mine}_area"], ""),
                    "same_area": game["team1_area"] == game["team2_area"],
                    "score": game[f"team{mine}_score"], "opponent_score": game[f"team{3 - mine}_score"],
                    "won": game["winner_id"] == game[f"team{mine}_id"],
                })
            out["selected"] = {"area": area, "name": names.get(area, ""), "wins": entry["wins"],
                               "losses": entry["losses"], "rate": entry["rate"],
                               "opponents": opponents, "games": listed}
        else:
            f["area"] = ""
        return out

    def records_rankings(self, filters=None) -> dict:
        """記録の画面の「ランキング」：学校別と都道府県別の回数。

        期間「通算（実際＋ゲーム）」は甲子園の実際の記録を表示のときだけ足す。「ゲーム開始後の通算」と
        直近◯年はゲームの記録だけ。学校別は、並べ替えの項目（``sort_key``）と甲子園の種類で
        記録のある学校だけを出す（``rankings.has_record``）。"""
        f = dict(filters or {})
        current = self._current_year()
        f["view"] = f.get("view") if f.get("view") in ("schools", "prefectures") else "schools"
        # 都道府県別の「対戦成績」は、1試合ずつの結果があるゲームの記録だけ（期間に「通算（実際＋ゲーム）」はない）
        f["pref_view"] = f.get("pref_view") if f.get("pref_view") in ("totals", "matchups") else "totals"
        matchup_view = f["view"] == "prefectures" and f["pref_view"] == "matchups"
        period_list = rankings.MATCHUP_PERIODS if matchup_view else self.RANKING_PERIODS
        periods = [key for key, _ in period_list]
        if str(f.get("period")) not in periods:
            f["period"] = periods[0]
        f["period"] = str(f["period"])
        # 対戦成績は学校ごとの回数を使わないので、ランキングの集計は読まない
        tallies = {} if matchup_view else self.ranking_tallies()
        years, use_actual = rankings.period_years(f["period"], current)
        f.pop("actual", None)
        if f.get("owner") not in ("", "private", "public"):
            f["owner"] = ""
        regions = sorted(set(self._regions.values()))
        if f.get("region") not in regions:
            f["region"] = ""
        # 都道府県は地図の49マス（北海道・東京は夏の代表区分で2つずつ）
        tile_of, tiles = self._school_tiles()
        pref_of_tile = {code: code for code in self.prefectures}
        pref_of_tile.update({t["code"]: t["prefecture"] for t in self.tile_map()["tiles"]})
        prefectures = [[code, name] for code, name in tiles
                       if not f["region"] or self._regions.get(pref_of_tile.get(code)) == f["region"]]
        if f.get("prefecture") not in {code for code, _ in prefectures}:
            f["prefecture"] = ""
        kinds = ("koshien", "summer", "spring")
        if f.get("kind") not in kinds:
            f["kind"] = "koshien"
        metrics = ("appearances", "wins", "rate", "championships")
        if f.get("metric") not in metrics:
            f["metric"] = "appearances"
        basis = rankings.basis(f.get("sort_key"))
        schools = self.service.repo.schools

        def prefecture_of(school_id):
            return schools.get(school_id, {}).get("prefecture_code", "")

        totals = rankings.school_totals(tallies, years, self.actual_koshien if use_actual else None)
        # 学校別：地域・都道府県・私立／公立で絞る（都道府県別は全国の47都道府県）
        rows = []
        for school_id, total in totals.items():
            if not rankings.has_record(total, f["kind"], basis):
                continue
            pref = prefecture_of(school_id)
            if f["prefecture"] and tile_of(school_id) != f["prefecture"]:
                continue
            if f["region"] and self._regions.get(pref) != f["region"]:
                continue
            owner = self._ownership(school_id)
            if f["owner"] and (owner == "私立") != (f["owner"] == "private"):
                continue
            rows.append({"school_id": school_id, "name": self.names(school_id),
                         "prefecture_code": pref, "prefecture": self.prefectures.get(pref, ""),
                         "ownership": owner, **total})
        # 都道府県別は49マス（北海道・東京は学校の夏の代表区分で分ける）
        by_prefecture = rankings.prefecture_totals(totals, tile_of)
        prefecture_rows = [
            {"prefecture_code": code, "prefecture": name, "order": order,
             **by_prefecture.get(code, rankings.finish(rankings.empty()))}
            for order, (code, name) in enumerate(tiles)
        ]
        value = {row["prefecture_code"]: row[f["kind"]][f["metric"]] for row in prefecture_rows}
        steps = rankings.color_steps(value)
        region_names = {r["region_id"]: r["region_name"]
                        for r in _csv_rows(self.service.repo.data_dir, "baseball_regions.csv")}
        matchups = self._matchups(f, years, tile_of, tiles) if matchup_view else None
        game_years = sorted(matchups["years"] if matchup_view else tallies)
        return {
            "filters": f,
            "use_actual": use_actual,
            "basis": basis,
            "basis_note": rankings.basis_note(f["kind"], basis),
            "periods": [list(p) for p in period_list],
            "matchups": matchups,
            "years": [min(years), max(years)] if years else ([game_years[0], game_years[-1]] if game_years else []),
            "regions": [[r, region_names.get(r, r)] for r in regions],
            "prefectures": prefectures,
            "schools": rows,
            "prefecture_rows": prefecture_rows,
            "map": {"values": value, "classes": steps["classes"], "bounds": steps["bounds"],
                    "integer": steps["integer"]},
        }

    def records(self, school_year=None) -> dict:
        """年度ごとの甲子園・選抜・神宮の上位校と、都道府県の代表校。"""
        from ..competition_history import competition_status, result_main

        years = self._years()
        year = int(school_year) if school_year else self._current_year()
        if year not in years:
            raise ValueError("その年度の記録はありません")
        results = self._results(year)
        by_competition: dict[str, list[tuple[str, dict]]] = {}
        for school_id, rows in results.items():
            for row in rows:
                # 連合チームは代表校の行だけ（ほかの構成校の同じ成績の行は数えない）
                if row.get("union_lead", school_id) != school_id:
                    continue
                by_competition.setdefault(row["competition_id"], []).append(
                    (school_id, row)
                )
        competitions = self.service.repo.competitions
        season = _seasons(self.state).get(year)
        invitational = [cid for cid, c in competitions.items()
                        if c.get("competition_type") == "national_invitational"]
        # 選抜の21世紀枠・神宮枠（選抜の大会ID → 学校ID → 札）
        basis = {cid: self._basis_labels(year, cid) for cid in invitational}

        def entry(school_id, row):
            return {
                "school_id": school_id,
                "name": (self.union_name(school_id, row["competition_id"], year)
                         or self.names(school_id)),
                "prefecture": self.prefectures.get(
                    self.service.repo.schools.get(school_id, {}).get("prefecture_code"), ""
                ),
                "finish": row["finish"],
                "wins": row["wins"], "losses": row["losses"],
                "basis_label": basis.get(row["competition_id"], {}).get(school_id, ""),
            }

        nationals = []
        for ctype, label in NATIONAL_TYPES:
            cids = [cid for cid, c in competitions.items() if c.get("competition_type") == ctype]
            rows = [item for cid in cids for item in by_competition.get(cid, [])]
            groups = {
                finish: [entry(sid, row) for sid, row in rows if row["finish"] == finish]
                for finish in FINISH_GROUPS
            }
            # 出場校が決まっていても、開幕するまでは「開催中」にしない
            started = bool(rows) or season is not None and any(
                competition_status(season, cid) != "未開催" for cid in cids)
            nationals.append({
                "type": ctype, "label": label,
                "competition_name": rows[0][1]["competition_name"] if rows else label,
                "played": bool(rows),
                "started": started,
                "finished": bool(groups["優勝"]),
                "entrants": len(rows),
                "groups": groups,
            })
        koshien = {
            sid: row["finish"]
            for cid, items in by_competition.items()
            if competitions.get(cid, {}).get("competition_type") == "national_championship"
            for sid, row in items
        }
        senbatsu = {
            sid: (row["finish"], basis.get(cid, {}).get(sid, ""))
            for cid, items in by_competition.items()
            if cid in invitational
            for sid, row in items
        }
        # 選ばれてまだ試合をしていない学校も、成績を空にして出す
        for cid in invitational:
            main = result_main(season.competitions[cid]) if season is not None and cid in season.competitions else None
            for sid in main.entrant_school_ids if main is not None else ():
                senbatsu.setdefault(sid, ("", basis[cid].get(sid, "")))
        counts = self._koshien_counts(year)

        def koshien_count(school_id: str, kind: str, key: str = "appearances") -> dict:
            actual = self.actual_koshien.get(school_id, {}).get(kind, {})
            return count_label(actual.get(key, 0), counts[kind][key].get(school_id, 0))

        for national in nationals:
            kind = {"national_championship": "summer",
                    "national_invitational": "spring"}.get(national["type"])
            if kind:
                for champion in national["groups"]["優勝"]:
                    champion["championship_count"] = koshien_count(
                        champion["school_id"], kind, "championships"
                    )
        representatives = []
        held = self._held_in([year])
        for cid, competition in sorted(
            competitions.items(),
            key=lambda item: (item[1].get("prefecture_code", ""), item[0]),
        ):
            if competition.get("competition_type") != "summer_local_qualifier":
                continue
            # 記念大会の年はもとの大会、ほかの年は区分の大会が開かれない（commemorative.py）
            if not held(competition):
                continue
            champion = next(
                (sid for sid, row in by_competition.get(cid, []) if row["finish"] == "優勝"),
                "",
            )
            representatives.append({
                "competition_id": cid,
                "area": self.competition_names(
                    cid, competition.get("competition_name", cid)
                ).replace("夏・", ""),
                "prefecture": self.prefectures.get(competition.get("prefecture_code"), ""),
                "school_id": champion,
                "name": self.names(champion) if champion else "",
                "koshien": koshien.get(champion, "") if champion else "",
                "appearance": koshien_count(champion, "summer") if champion else None,
            })
        schools = self.service.repo.schools
        senbatsu_rows = sorted(
            (
                {
                    "school_id": sid, "name": self.names(sid),
                    "prefecture": self.prefectures.get(
                        schools.get(sid, {}).get("prefecture_code"), ""
                    ),
                    "prefecture_code": schools.get(sid, {}).get("prefecture_code", ""),
                    "finish": finish,
                    "basis_label": label,
                    "appearance": koshien_count(sid, "spring"),
                }
                for sid, (finish, label) in senbatsu.items()
            ),
            key=lambda row: (row["prefecture_code"], row["name"]),
        )
        return {
            "school_year": year,
            "years": sorted(years, reverse=True),
            "nationals": nationals,
            "representatives": representatives,
            "senbatsu": senbatsu_rows,
        }

    def _kind(self, competition_id: str) -> str:
        """甲子園なら夏・春（summer・spring）、ほかの大会は空。"""
        ctype = self.service.repo.competitions.get(competition_id, {}).get("competition_type")
        return KOSHIEN_SERIES.get(ctype, "")

    def _series_year(self, competition_id: str, school_year: int) -> int:
        """回数を数える年：選抜は暦の年（年度の翌年の3月。実際の記録と同じ）、ほかは年度。"""
        return school_year + 1 if self._kind(competition_id) == "spring" else school_year

    def _appearance_history(self, competition_id: str, school_ids, before: int) -> dict:
        """ゲームの中で、その大会に本大会で出た年と優勝した年（年度 ``before`` より前）。
        学校ID → {"appear", "champion"}（年は ``_series_year``）。

        閉じた年度は出場の最小索引（``competition_appearances``）を大会・学校で引き、
        進行中の年度は大会の状態から読む。全年度の試合や大会の状態は読まない。
        実際の記録とは混ぜない（表示のときに ``entry_label`` で足す）。"""
        from ..competition_history import entrants_record

        school_ids = set(school_ids)
        archive = self.service._history_archive(self.session.slot_id)
        stored = archive.competition_appearances(competition_id, school_ids, before)
        out: dict[str, dict[str, set]] = {}

        def add(school_id, school_year, champion):
            entry = out.setdefault(school_id, {"appear": set(), "champion": set()})
            year = self._series_year(competition_id, school_year)
            entry["appear"].add(year)
            if champion:
                entry["champion"].add(year)

        for school_id, entry in stored.items():
            for year in entry["appear"]:
                add(school_id, year, year in entry["champion"])
        for year, season in _seasons(self.state).items():
            if year >= before or competition_id not in season.annual_templates:
                continue
            for school in entrants_record(season, competition_id, self.service.repo)["entrants"]:
                if school["school_id"] in school_ids:
                    add(school["school_id"], year, school["finish"] == "優勝")
        return out

    def entry_label(self, competition_id: str, school_year: int, school_id: str,
                    history: dict, *, champion: bool = False) -> str:
        """その年度のその大会の「2年連続15回目」「2年ぶり5回目の優勝」。

        ``history`` は ``_appearance_history`` の結果（この大会の分）。甲子園（夏・選抜）は
        実際の記録（historical_data）＋ゲームの中、ほかの大会はゲームの中だけ（「ゲームで3回目」）。"""
        kind = self._kind(competition_id)
        this_year = self._series_year(competition_id, school_year)
        game = history.get(school_id, {})
        game_years = {y for y in game.get("champion" if champion else "appear", ()) if y < this_year}
        if kind:
            count, years, uncertain = actual_history(
                self.actual_koshien.get(school_id, {}).get(kind), kind, champion=champion)
            return nth_label(count + len(game_years), years | game_years, this_year,
                             uncertain_until=uncertain, champion=champion)
        return nth_label(len(game_years), game_years, this_year, game_only=True, champion=champion)

    def _koshien_counts(self, year: int, current: dict | None = None) -> dict:
        """その年度までのゲーム内の甲子園（夏・春）の出場・優勝の回数。

        ``current`` はその年度の成績（読んであれば渡す。読み直さない）。"""
        counts = {
            kind: {"appearances": {}, "championships": {}, "years": {}}
            for kind in KOSHIEN_KINDS
        }
        kinds = {"national_championship": "summer", "national_invitational": "spring"}
        for each in self._years():
            if each > year:
                continue
            results = current if current is not None and each == year else self._results(each)
            for school_id, rows in results.items():
                for row in rows:
                    kind = kinds.get(row["type"])
                    if not kind:
                        continue
                    # 出場した年（暦の年。選抜は年度の翌年の3月）
                    counts[kind]["years"].setdefault(school_id, set()).add(
                        int(row["first_date"][:4])
                    )
                    for key, hit in (("appearances", True),
                                     ("championships", row["finish"] == "優勝")):
                        if hit:
                            bucket = counts[kind][key]
                            bucket[school_id] = bucket.get(school_id, 0) + 1
        return counts

    # ---- 学校 ----

    def _today_members(self) -> dict | None:
        """学校ID → 今日の部員（選手で試合をしているとき）。"""
        season = self.state.primary if isinstance(self.state, CareerState) else self.state
        resolver = getattr(season.engine, "main_match_resolver", None)
        provider = getattr(resolver, "member_provider", None)
        if provider is None:
            return None
        today = self.state.current_date
        return {
            school_id: provider.members_on(school_id, today)
            for school_id in self.service.repo.schools
        }

    def compute_abilities(self) -> bool:
        """学校の能力を計算しておく。"""
        job = self.ability_job()
        if job is None:
            return False
        job()
        return True

    def ability_job(self) -> Callable[[], None] | None:
        """今のセーブの能力を計算する処理（別のスレッドで呼ぶ）。

        部員・年度・乱数の種はここで読んでおくので、計算の途中で日付が進んだり
        セーブが切り替わったりしても、読んだ時点のセーブの分だけを計算する。
        """
        if self.session is None:
            return None
        members = self._today_members()
        if members is None:
            return None
        abilities, year = self.abilities, self._current_year()
        seed = self.session.plan.rng_seed
        return lambda: abilities.compute(members, year, seed)

    def _current_year(self) -> int:
        return (
            self.state.school_year if isinstance(self.state, CareerState)
            else self.state.year
        )

    def _year_rows(self, year: int) -> tuple[list[dict], dict]:
        """その年度の試合の要約と、大会ごとの MAIN の回戦数。"""
        seasons = _seasons(self.state)
        if year in seasons:
            season = seasons[year]
            rows = []
            rounds = {}
            for cid, scheduled in season.competitions.items():
                rows.extend(
                    {**row.public_dict(), "competition_id": cid}
                    for row in scheduled.matches.values()
                )
                main = main_runtime(scheduled)
                if main is not None:
                    rounds[cid] = main.total_rounds
            return normalized_rows(rows), rounds
        return normalized_rows(
            self.service.historical_match_index(self.session.slot_id, year)
        ), {}

    def _results(self, year: int) -> dict[str, list[dict]]:
        if year in self._closed_years and year not in _seasons(self.state):
            return self._closed_years[year]
        rows, rounds = self._year_rows(year)
        # 進行中の年度は、終わっていない大会の勝ち残りを「〇回戦進出（勝ち残り）」に
        season = _seasons(self.state).get(year)
        unfinished = {
            cid for cid, scheduled in season.competitions.items()
            if not scheduled.is_complete
        } if season is not None else set()
        results = year_results(
            rows, self.service.repo.competitions, rounds,
            self.competition_names, unfinished,
        )
        self._add_union_results(year, results)
        if year not in _seasons(self.state):
            self._closed_years[year] = results
        return results

    def _add_union_results(self, year: int, results: dict[str, list[dict]]) -> None:
        """連合チームの成績：代表校の行に「連合」の印を付け、ほかの構成校にも同じ成績の行を
        「連合として」足す（勝敗・最高成績は構成校それぞれに付く）。"""
        extra: dict[str, list[dict]] = {}
        for school_id, rows in results.items():
            for row in rows:
                team = next((t for t in self._union_teams(year, row["competition_id"])
                             if t.lead == school_id), None)
                if team is None:
                    continue
                for member in team.schools:
                    partners = [s for s in team.schools if s != member]
                    tagged = {**row, "union_lead": team.lead, "union": [
                        {"school_id": s, "name": self.names(s)} for s in partners
                    ]}
                    if member == school_id:
                        row.update(tagged)
                    else:
                        extra.setdefault(member, []).append(tagged)
        for school_id, rows in extra.items():
            results[school_id] = sorted(results.get(school_id, []) + rows,
                                        key=lambda r: r["first_date"])

    def _years(self) -> list[int]:
        archived = {
            int(row["year"])
            for row in self.service.career_history_years(self.session.slot_id)
        }
        return sorted(archived | set(_seasons(self.state)))

    def _ownership(self, school_id: str) -> str:
        return self._ownership_label(
            self.service.repo.ownership_type(school_id),
            self.service.repo.schools.get(school_id, {}),
        )

    # ---- 学校の編集 ----

    OWNERSHIP_TYPES = (
        "prefectural", "municipal", "national", "public_university_corporation", "private",
    )

    def _edit_form(self, school_id: str) -> dict:
        """学校の編集の画面に出す今の値・選べる値・変更の記録。"""
        edits = self.names.edits
        school = self.service.repo.schools.get(school_id, {})
        history = [
            {"date": entry["date"], "kind": "info",
             "changes": {k: v for k, v in entry.items() if k != "date"}}
            for entry in edits.info_history(school_id)
        ]
        state = self.state
        book = getattr(state, "rosters", None)
        rep = state.reputation if isinstance(state, CareerState) else None
        reputation = None
        if rep is not None and school_id in rep.values:
            setting = rep.edits.get(school_id)
            limits = self.service._ability_editor().config["reputation"]
            reputation = {"current": rep.values[school_id], "rank": rep.rank(school_id),
                          "setting": dict(setting) if setting else None,
                          "minimum": limits["minimum_z"], "maximum": limits["maximum_z"]}
        return {
            "display_name": self._official_name(school_id),
            "short_name": self.names(school_id),
            "ownership_type": self.service.repo.ownership_type(school_id),
            "ownership_options": [
                {"value": kind, "label": self._ownership_label(kind, school)}
                for kind in self.OWNERSHIP_TYPES
            ],
            "team_editable": book is not None,
            "team_ranks": list(self.config["ability_ranks"]) + ["G"],
            "team_history": [row for row in (book.team_edits if book else [])
                             if row["school_id"] == school_id],
            "reputation": reputation,
            "history": sorted(history, key=lambda row: row["date"]),
        }

    def edit_school(self, school_id: str, payload: dict) -> dict:
        """学校の情報を変える（そのセーブの中だけ。data/master は変えない）。"""
        if self.session is None:
            raise ValueError("遊ぶセーブを選んでください")
        if not isinstance(payload, dict):
            raise ValueError("編集内容が不正です")
        # 校名・選手名が変わるかもしれないので、個人の記録の出したものは捨てる
        self._records_players_memo = {}
        operation = payload.get("operation", "info")
        if operation == "team":
            result = self.service.edit_team(self.session, school_id, payload.get("target"))
            if not result["reached"]:
                return {"error": result["reason"], "result": result}
            self.abilities = self._new_abilities()
            return {"school": self.school(school_id), "result": result}
        if operation == "reputation":
            self.service.edit_reputation(self.session, school_id, payload.get("value"), payload.get("mode"))
            return {"school": self.school(school_id)}
        if operation != "info":
            raise ValueError("編集方法が不正です")
        info = {}
        for key in ("display_name", "short_name"):
            value = str(payload.get(key, "")).strip()
            if not value:
                raise ValueError("名前を入れてください")
            info[key] = value
        ownership = str(payload.get("ownership_type", ""))
        if ownership not in self.OWNERSHIP_TYPES:
            raise ValueError("設置者を選んでください")
        info["ownership_type"] = ownership
        # 元と同じ値は変更として残さない
        school = self.service.repo.schools.get(school_id, {})
        base = {
            "display_name": school.get("official_name") or school.get("display_name", ""),
            "short_name": self.names._base(school_id),
            "ownership_type": school.get("ownership_type", ""),
        }
        current = self.names.edits.info_on(school_id)
        info = {
            key: value for key, value in info.items()
            if value != current.get(key, base[key])
        }
        self.service.edit_school(
            self.session, school_id, info=info,
        )
        self.names.edits = self._load_edits()
        self.abilities = self._new_abilities()
        return self.school(school_id)

    def preview_team(self, school_id, target):
        return self.service.edit_team(self.session, school_id, target, preview=True)

    def edit_player(self, school_id, player_id, payload):
        self.service.edit_player(self.session, school_id, player_id, payload)
        self.abilities = self._new_abilities()
        self._records_players_memo = {}
        return self.player(school_id, player_id)

    def _player_edit_form(self, rosters, player):
        from .player_views import BATTER_LABELS, CATCHER_LABELS, PITCHER_LABELS, PITCH_LABELS
        from game_core.abilities import FIELD_POSITIONS

        snapshot = rosters.base_ability(player)
        return {
            "fields": [{"key": key, "label": label, "value": getattr(snapshot, key),
                        "minimum": 100 if key == "velocity_kmh" else 1,
                        "maximum": 165 if key == "velocity_kmh" else 100}
                       for key, label in BATTER_LABELS + CATCHER_LABELS + PITCHER_LABELS
                       if getattr(snapshot, key) is not None],
            "aptitudes": [{"key": key, "label": POSITION_LABELS.get(key, key),
                           "value": snapshot.aptitude(key),
                           "minimum": 60 if key == player.primary_position else 1, "maximum": 100}
                          for key in FIELD_POSITIONS],
            "pitches": [pitch.to_dict() for pitch in snapshot.pitch_repertoire],
            "pitch_types": [{"key": key, "label": PITCH_LABELS.get(key, key)} for key in rosters.pitch_types()],
            "max_pitches": self.service._ability_editor().max_pitches,
            "trait": snapshot.platoon_trait,
            "trait_options": [{"key": key, "label": trait_label(key, player.primary_position) or "なし"}
                              for key in ("", "vs_left_good", "vs_left_bad")],
            "history": rosters.ability_edits.get(player.player_id, []),
        }

    def _ownership_label(self, kind: str, school: dict) -> str:
        if kind == "prefectural":
            prefecture = self.prefectures.get(school.get("prefecture_code"), "")
            return (prefecture[-1:] or "県") + "立"
        return {
            "municipal": "市立", "private": "私立", "national": "国立",
            "public_university_corporation": "公立大学法人",
        }.get(kind, "不明")

    def _official_name(self, school_id: str) -> str:
        """学校の詳細に出す名前（編集した表示名を優先）。"""
        school = self.service.repo.schools.get(school_id, {})
        return (
            self.names.edits.info_on(school_id).get("display_name")
            or school.get("official_name") or school.get("display_name", "")
        )

    def schools(self) -> dict:
        """学校の一覧（全校）。能力の計算が終わっていない学校は能力が空。"""
        year = self._current_year()
        members = self._today_members()
        if members is None:
            abilities, status = {}, "unavailable"
        else:
            abilities, ready = self.abilities.get(members, year)
            status = "ready" if ready else "computing"
        results = self._results(year)
        reputation = self._reputation_ranks()
        koshien = self._koshien_counts(year, current=results)
        rows = []
        for school_id, school in self.service.repo.schools.items():
            mine = results.get(school_id, [])
            best = best_result(mine)
            rows.append({
                "school_id": school_id,
                "name": self.names(school_id),
                "official_name": self._official_name(school_id),
                "prefecture_code": school.get("prefecture_code", ""),
                "prefecture": self.prefectures.get(school.get("prefecture_code"), ""),
                "ownership": self._ownership(school_id),
                "abilities": abilities.get(school_id),
                # 今の部員の数（引退した3年生を除く）
                "members": len(members[school_id]) if members is not None else None,
                "wins": sum(r["wins"] for r in mine),
                "losses": sum(r["losses"] for r in mine),
                "best": best["label"] if best else "",
                "best_score": best["score"] if best else 0,
                "reputation": reputation.get(school_id, ""),
                # 甲子園の出場回数：実際の記録＋ゲーム内の記録の合計
                **{
                    f"koshien_{kind}": count
                    for kind, count in koshien_appearances(
                        self.actual_koshien.get(school_id), koshien, school_id,
                    ).items()
                },
            })
        return {
            "school_year": year, "abilities_status": status, "schools": rows,
            "reputation_ranks": self._reputation_labels(),
        }

    # ---- 能力ランキング ----

    ABILITY_TEAM_VIEWS = ("overall", "gap", "strength", "competition")

    def ability_rankings(self, filters=None) -> dict:
        """能力ランキングの画面：今日の学校の能力を並べる（保存はしない）。

        ``team_view`` は総合（地区・都道府県で絞れる）・評判と実力の差・都道府県の強さ・大会の
        出場校。学校の能力の計算が終わっていなければ ``status`` が ``computing`` で行はない。"""
        config = self._ability_ranking_config()
        f = dict(filters or {})
        f["view"] = f.get("view") if f.get("view") in ("teams", "players") else "teams"
        if f.get("team_view") not in self.ABILITY_TEAM_VIEWS:
            f["team_view"] = "overall"
        if f.get("sort_key") not in ability_rankings.TEAM_SORT_KEYS:
            f["sort_key"] = "overall"
        page = int(config["page_size"])
        try:
            f["limit"] = max(page, int(f.get("limit") or page))
        except (TypeError, ValueError):
            f["limit"] = page
        region_names = {r["region_id"]: r["region_name"]
                        for r in _csv_rows(self.service.repo.data_dir, "baseball_regions.csv")}
        regions = sorted(set(self._regions.values()))
        if f.get("region") not in regions:
            f["region"] = ""
        prefectures = sorted(
            (code for code in self.prefectures
             if not f["region"] or self._regions.get(code) == f["region"]))
        if f.get("prefecture") not in prefectures:
            f["prefecture"] = ""
        out = {
            "filters": f, "page_size": page, "status": "ready", "rows": [], "total": 0,
            "regions": [[r, region_names.get(r, r)] for r in regions],
            "prefectures": [[code, self.prefectures[code]] for code in prefectures],
            "reputation_ranks": self._reputation_labels(),
        }
        members = self._today_members()
        if members is None:
            return {**out, "status": "unavailable"}
        abilities, ready = self.abilities.get(members, self._current_year())
        if not ready:
            return {**out, "status": "computing"}
        if f["view"] == "players":
            return self._player_rankings(out, f, config, members)
        abilities = {sid: values for sid, values in abilities.items() if values}
        schools = self.service.repo.schools

        def prefecture_of(school_id):
            return schools.get(school_id, {}).get("prefecture_code", "")

        def area_ok(school_id):
            code = prefecture_of(school_id)
            return ((not f["prefecture"] or code == f["prefecture"])
                    and (not f["region"] or self._regions.get(code) == f["region"]))

        overall = {sid: values["overall"] for sid, values in abilities.items()}
        reputation = self._reputation_ranks()
        national = ability_rankings.places(
            {sid: values[f["sort_key"]] for sid, values in abilities.items()})

        def school(school_id):
            code = prefecture_of(school_id)
            return {"school_id": school_id, "name": self.names(school_id),
                    "prefecture_code": code, "prefecture": self.prefectures.get(code, ""),
                    "reputation": reputation.get(school_id, "")}

        def team(rows):
            out["total"] = len(rows)
            return [{**school(r["school_id"]), "place": place, "national_place": national[r["school_id"]],
                     "abilities": r["abilities"]}
                    for place, r in enumerate(rows[:f["limit"]], start=1)]

        view = f["team_view"]
        if view == "overall":
            rows = [r for r in ability_rankings.team_rows(abilities, sort_key=f["sort_key"])
                    if area_ok(r["school_id"])]
            out["rows"] = team(rows)
        elif view == "gap":
            values = self._reputation_values()
            out["has_reputation"] = bool(values)
            gap = ability_rankings.reputation_gap(
                values, overall, min_places=int(config["reputation_gap"]["min_places"]))
            out["min_places"] = int(config["reputation_gap"]["min_places"])
            for key, rows in gap.items():
                rows = [r for r in rows if area_ok(r["school_id"])]
                out[key] = {"total": len(rows), "rows": [
                    {**school(r["school_id"]), **r, "overall": overall[r["school_id"]]}
                    for r in rows[:f["limit"]]]}
        elif view == "strength":
            strength = ability_rankings.prefecture_strength(
                overall, prefecture_of, top_n=int(config["prefecture_top_n"]))
            out["top_n"] = int(config["prefecture_top_n"])
            out["strength"] = [
                {**row, "prefecture": self.prefectures.get(row["prefecture_code"], ""),
                 "top_school_name": self.names(row["top_school_id"])}
                for row in strength]
            average = {row["prefecture_code"]: row["average"] for row in strength}
            # 地図は49マス（北海道・東京の2マスはどちらも都道府県の値）
            tiles = {t["code"]: average.get(t["prefecture"]) for t in self.tile_map()["tiles"]}
            steps = rankings.color_steps(tiles)
            out["map"] = {"values": tiles, "classes": steps["classes"], "bounds": steps["bounds"],
                          "integer": steps["integer"]}
        else:
            choices = self._ranking_competitions()
            out["competitions"] = choices
            ids = [c["competition_id"] for c in choices]
            if f.get("competition_id") not in ids:
                decided = [c for c in choices if c["decided"]]
                f["competition_id"] = (decided or choices or [{"competition_id": ""}])[0]["competition_id"]
            entrants = next((c["entrants"] for c in choices
                             if c["competition_id"] == f["competition_id"]), [])
            out["decided"] = bool(entrants)
            picked = {sid: abilities[sid] for sid in entrants if sid in abilities}
            out["rows"] = team(ability_rankings.team_rows(picked, sort_key=f["sort_key"]))
            for choice in choices:
                choice.pop("entrants")
        return out

    def _player_rankings(self, out: dict, f: dict, config: dict, members: dict) -> dict:
        """選手のランキング：総合（野手・投手）・守備位置ごと・プロ注目。学年で絞る。"""
        if f.get("player_view") not in ability_rankings.PLAYER_VIEWS:
            f["player_view"] = "overall"
        if f.get("kind") not in ("batter", "pitcher"):
            f["kind"] = "batter"
        if f.get("position") not in ability_rankings.POSITIONS:
            f["position"] = "C"
        try:
            f["grade"] = int(f.get("grade") or 0)
        except (TypeError, ValueError):
            f["grade"] = 0
        if f["grade"] not in (0, 1, 2, 3):
            f["grade"] = 0
        players = self._ranking_players(config, members)
        overall = config["player_overall"]
        view = f["player_view"]
        if view == "overall":
            rows = ability_rankings.player_rows(players, kind=f["kind"], grade=f["grade"])
        elif view == "position":
            rows = ability_rankings.player_rows(
                players, position=f["position"], grade=f["grade"],
                weights=ability_rankings.position_weights(overall, f["position"]))
        else:
            rows = ability_rankings.player_rows(players, grade=f["grade"], featured=True)
        bands = self._player_bands()
        grade = config["featured_grade"]
        out.update({
            "total": len(rows),
            "has_players": bool(players),
            # 夏の大会のあと、引退した3年生は今日の部員に入らない
            "third_years": any(p["grade"] == 3 for p in players),
            "positions": [[p, POSITION_LABELS[p]] for p in ability_rankings.POSITIONS],
            "main_abilities": {kind: [[key, ABILITY_NAMES.get(key, key)] for key in keys]
                               for kind, keys in config["main_abilities"].items()},
            "ability_names": ABILITY_NAMES,
            "rows": [{**row, "school_name": self.names(row["school_id"]),
                      "prefecture": self.prefectures.get(row["prefecture_code"], ""),
                      "reason_labels": ["有望" if r == "prospect" else f"{grade}：{ABILITY_NAMES.get(r, r)}"
                                        for r in row["reasons"]],
                      "values": {key: {"value": row["values"].get(key),
                                              "rank": "" if key == "velocity_kmh"
                                              else rank(row["values"].get(key), bands)}
                                        for key in row["values"]}}
                     for row in rows[:f["limit"]]],
        })
        return out

    def _ranking_players(self, config: dict, members: dict) -> list[dict]:
        """今日の全部員の能力（総合・主な能力・プロ注目の理由）。同じ日・同じ名簿の能力なら前の結果。"""
        rosters = getattr(self.state, "rosters", None)
        year = self._current_year()
        key = (id(self.session), self.session.slot_id, str(self.state.current_date), year,
               getattr(rosters, "version", None))
        cached = getattr(self, "_ranking_players_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        overall = config["player_overall"]
        keys = {kind: list(dict.fromkeys([*config["main_abilities"][kind], *overall[kind]]))
                for kind in ("batter", "pitcher")}
        for position in ability_rankings.POSITIONS:
            kind = ability_rankings.kind_of(position)
            keys[kind] = list(dict.fromkeys(
                [*keys[kind], *ability_rankings.position_weights(overall, position)]))
        bands = self._player_bands()
        seed = self.session.plan.rng_seed
        # 全部員を同じ日の能力で出す（途中で日付が進んでも混ぜない）
        day = self.abilities.today()
        schools = self.service.repo.schools
        prospect = ability_rankings.prospect_lookup(rosters)
        out = []
        for school_id, players in members.items():
            code = schools.get(school_id, {}).get("prefecture_code", "")
            for player in players:
                snapshot = self.abilities.player(player, year, seed, day=day)
                kind = ability_rankings.kind_of(player.primary_position)
                values = {k: getattr(snapshot, k, None) for k in keys[kind]}
                overall_value, reasons = ability_rankings.player_summary(
                    values, player.primary_position, prospect(player), config, lambda v: rank(v, bands))
                out.append({
                    "player_id": player.player_id, "school_id": school_id,
                    "name": player.display_name, "grade": player.academic_year,
                    "position": player.primary_position,
                    "position_label": POSITION_LABELS.get(player.primary_position, ""),
                    "prefecture_code": code,
                    "overall": overall_value,
                    "values": values,
                    "reasons": reasons,
                })
        self._ranking_players_cache = (key, out)
        return out

    def _ability_ranking_config(self) -> dict:
        if getattr(self, "_ability_rankings_config", None) is None:
            self._ability_rankings_config = ability_rankings.load_config(self.config_root)
        return self._ability_rankings_config

    def _ranking_competitions(self) -> list[dict]:
        """今年度の全国大会（夏の甲子園・選抜・神宮の順）と出場校（決まっていなければ空）。

        大会の一覧と同じく年度の予定（``annual_templates``）から並べるので、予選の結果を
        待っていてまだ進行の状態がない大会も「出場校未定」として出す。"""
        year = self._current_year()
        season = self._season_of(year)
        order = {ctype: index for index, (ctype, _) in enumerate(NATIONAL_TYPES)}
        repo = self.service.repo
        out = []
        for cid in (season.annual_templates if season is not None else ()):
            competition = repo.competitions.get(cid, {})
            if competition.get("competition_type") not in order:
                continue
            scheduled = season.competitions.get(cid)
            main = main_runtime(scheduled) if scheduled is not None else None
            entrants = list(main.entrant_school_ids) if main is not None else []
            out.append({
                "competition_id": cid,
                "name": self.competition_names(cid, competition.get("competition_name", cid)),
                "order": order[competition["competition_type"]],
                "decided": bool(entrants), "entrants": entrants,
            })
        out.sort(key=lambda c: (c["order"], c["competition_id"]))
        return out

    def _reputation_values(self) -> dict[str, float]:
        """学校ID → 評判の値（順位を出すのに使う）。取れなければ空。"""
        rep = self.state.reputation if isinstance(self.state, CareerState) else None
        if rep is not None:
            return dict(rep.values)
        initial = reputation_for(str(self.config_root.parent))
        seed = self.session.plan.rng_seed
        values = {sid: initial.score(sid, seed) for sid in self.service.repo.schools}
        return {sid: value for sid, value in values.items() if value is not None}

    def _reputation_ranks(self) -> dict[str, str]:
        """学校ID → 評判のランク（全校をまとめて出す）。"""
        rep = self.state.reputation if isinstance(self.state, CareerState) else None
        if rep is not None:
            return reputation_ranks(rep.values, rep.rank_labels)
        initial = reputation_for(str(self.config_root.parent))
        seed = self.session.plan.rng_seed
        return {sid: initial.rank(sid, seed) for sid in self.service.repo.schools}

    def _reputation_labels(self) -> list[str]:
        """評判のランクの並び（高い順。並べ替えに使う）。"""
        rep = self.state.reputation if isinstance(self.state, CareerState) else None
        labels = rep.rank_labels if rep is not None else reputation_for(
            str(self.config_root.parent)
        ).config["rank_labels"]
        return [label for label, _ in labels]

    def school(self, school_id: str) -> dict:
        repo = self.service.repo
        if school_id not in repo.schools:
            raise ValueError("その学校はありません")
        school = repo.schools[school_id]
        year = self._current_year()
        members = self._today_members()
        abilities = None
        roster = []
        if members is not None:
            self.abilities.compute({school_id: members[school_id]}, year,
                                   self.session.plan.rng_seed)
            abilities = self.abilities.get(
                {school_id: members[school_id]}, year,
            )[0].get(school_id)
            roster = self._member_rows(school_id, members[school_id], year)
        by_year = {}
        for each in self._years():
            results = self._results(each).get(school_id, [])
            by_year[each] = results
        yearly = []
        for each, results in sorted(by_year.items(), reverse=True):
            row = {
                "school_year": each,
                "wins": sum(r["wins"] for r in results),
                "losses": sum(r["losses"] for r in results),
            }
            for segment in ("spring", "summer", "autumn"):
                part = [r for r in results if r["segment"] == segment]
                best = best_result(part)
                row[segment] = {
                    "best": best["label"] if best else "",
                    "wins": sum(r["wins"] for r in part),
                    "losses": sum(r["losses"] for r in part),
                }
            yearly.append(row)
        game_koshien = koshien_summary(by_year)
        # ゲームの中の甲子園の出場ごとの「2年連続15回目」（新しい順）
        history: dict = {}  # 大会ID → {学校ID: 出場・優勝の年}
        for each, results in by_year.items():
            for r in results:
                if r["finish"] == "予選敗退":
                    continue
                entry = history.setdefault(r["competition_id"], {}).setdefault(
                    school_id, {"appear": set(), "champion": set()})
                entry["appear"].add(self._series_year(r["competition_id"], each))
                if r["finish"] == "優勝":
                    entry["champion"].add(self._series_year(r["competition_id"], each))
        koshien_entries = {kind: [] for kind in KOSHIEN_KINDS}
        basis: dict[tuple, dict] = {}  # (年度, 大会ID) → 選抜の枠の札（年度ごとに1回だけ引く）
        for each, results in sorted(by_year.items(), reverse=True):
            for r in results:
                kind = KOSHIEN_SERIES.get(r["type"])
                if not kind:
                    continue
                key = (each, r["competition_id"])
                if key not in basis:
                    basis[key] = self._basis_labels(*key)
                koshien_entries[kind].append({
                    "school_year": each, "year": self._series_year(r["competition_id"], each),
                    "competition_id": r["competition_id"], "finish": r["finish"],
                    # 選抜の21世紀枠・神宮枠
                    "basis_label": basis[key].get(school_id, ""),
                    "label": self.entry_label(r["competition_id"], each, school_id,
                                              history.get(r["competition_id"], {})),
                    "champion_label": self.entry_label(
                        r["competition_id"], each, school_id, history.get(r["competition_id"], {}),
                        champion=True) if r["finish"] == "優勝" else "",
                })
        coaches = self.state.coaches if isinstance(self.state, CareerState) else None
        coach = coaches.for_school(school_id, on=self.state.current_date) if coaches is not None else None
        return {
            "school_id": school_id,
            "coach": coach.view(self.state.current_date) if coach else None,
            "name": self.names(school_id),
            "official_name": self._official_name(school_id),
            "prefecture": self.prefectures.get(school.get("prefecture_code"), ""),
            "ownership": self._ownership(school_id),
            # 学校の評判は進行中のセーブに保存した最新値。
            "reputation_rank": (
                self.state.reputation.rank(school_id)
                if isinstance(self.state, CareerState) and self.state.reputation is not None
                else reputation_for(str(self.config_root.parent)).rank(
                    school_id, self.session.plan.rng_seed,
                )
            ),
            "school_year": year,
            "abilities": abilities,
            "edit": self._edit_form(school_id),
            "this_year": by_year.get(year, []),
            "yearly": yearly,
            # 甲子園：ゲーム開始前の実際の記録（historical_data）とゲーム内の
            # 記録を混ぜずに持ち、合計と内訳を並べる。実際の記録がない学校は None
            "koshien": {
                kind: {**koshien_combined(
                    self.actual_koshien.get(school_id, {}).get(kind),
                    game_koshien[kind],
                ), "entries": koshien_entries[kind]}
                for kind in KOSHIEN_KINDS
            },
            "members": roster,
            "bench": self._bench_info(school_id, roster),
            "years": sorted(by_year, reverse=True),
        }

    def _bench_info(self, school_id: str, rows: list[dict]) -> dict | None:
        """いちばん最近始まった大会のベンチ入り。部員の行に ``bench`` の印を付け、大会の
        名前を返す。

        印はその大会の出場メンバー（大会開始日の部員から決めて固定したもの。部員が20人
        以下なら全員）から付ける。今日の部員ではない（3月に始まった大会のあとに入った
        新入生は入らない）。名簿と開始日・保存したベンチ入りから決まるので、保存して
        読み込み直しても同じ。"""
        seasons = (self.state.seasons.values() if isinstance(self.state, CareerState)
                   else (self.state,))
        latest = None
        for season in seasons:
            saved = getattr(season, "bench_members", None) or {}
            resolver = getattr(season.engine, "main_match_resolver", None)
            provider = getattr(resolver, "member_provider", None)
            starts = getattr(provider, "starts", {})
            for slot in saved:
                competition_id, _, school = slot.rpartition(":")
                start = starts.get(competition_id)
                if school != school_id or start is None or start > self.state.current_date:
                    continue
                if latest is None or start > latest[0]:
                    latest = (start, season, provider, competition_id)
        if latest is None:
            return None
        _, season, provider, competition_id = latest
        ids = {p.player_id for p in provider(competition_id, school_id).players}
        current = {row["player_id"] for row in rows}
        for row in rows:
            row["bench"] = row["player_id"] in ids
        return {
            "competition": self._competition_name(season, competition_id, competition_id),
            "count": len(ids & current),
            "all": current <= ids,
        }

    # ---- 監督（読み取り専用） ----

    def _coach_index(self):
        book = getattr(self.state, 'coaches', None)
        if book is None:
            raise ValueError('このセーブには監督の記録がありません')
        cached = self._coach_history
        if cached is None or cached.book is not book or cached.event_count != len(book.events):
            self._coach_history = CoachHistory(book)
        return self._coach_history

    def school_coaches(self, school_id: str) -> dict:
        if school_id not in self.service.repo.schools:
            raise ValueError('その学校はありません')
        index = self._coach_index()
        return {'school_id': school_id, 'name': self.names(school_id, self.state.current_date.isoformat()),
                'as_of': self.state.current_date.isoformat(),
                'simulation_start': f'{index.book.first_year}-04-01',
                'coaches': index.school(school_id, self.state.current_date, self.names)}

    def coach(self, coach_id: str) -> dict:
        index = self._coach_index()
        today = self.state.current_date
        result = index.coach(coach_id, today, self.names)
        first = result['simulation_start']
        # 特定の学校の索引だけを読み、全年度の大会スナップショットは開かない。
        schools = {p['school_id'] for p in result['periods']}
        archive = self.service._history_archive(self.session.slot_id)
        facts = {}
        for sid in schools:
            for row in archive.school_match_facts(sid, first, today.isoformat()):
                facts[(row['year'], row['competition_id'], row['match_id'])] = row
        # 進行中の試合は保存前の状態を優先する。履歴との二重計上を避ける。
        for year, season in _seasons(self.state).items():
            for cid, scheduled in season.competitions.items():
                for mid, match in scheduled.matches.items():
                    if not schools.intersection((match.team1_id, match.team2_id)):
                        continue
                    key = (year, cid, mid)
                    facts.pop(key, None)
                    if match.status == 'completed':
                        facts[key] = match.public_dict()
        result['official_record'] = official_record(facts.values(), index.book, coach_id, today)
        records = self._school_tournament_records(schools, today, archive)
        result['tournament_record'] = tournament_record(records, index.book, coach_id, today,
                                                        result['periods'], self.names)
        return result

    def coach_tenures(self, coach_ids) -> dict[str, dict]:
        """監督ID → 監督の画面と同じ人物・在任期間・大会の記録（``coach`` の ``tournament_record``）。
        AI分析用の出力が使う。大会の記録は監督が何人でも1回だけ集める（公式戦の勝敗は出さない）。
        今日の時点で在任の記録がない監督は入れない。"""
        index = self._coach_index()
        today = self.state.current_date
        people = {}
        for coach_id in dict.fromkeys(coach_ids):
            try:
                people[coach_id] = index.coach(coach_id, today, self.names)
            except ValueError:
                continue
        schools = {p['school_id'] for person in people.values() for p in person['periods']}
        archive = self.service._history_archive(self.session.slot_id)
        by_school: dict[str, list] = {}
        for row in self._school_tournament_records(schools, today, archive):
            by_school.setdefault(row['school_id'], []).append(row)
        for coach_id, person in people.items():
            mine = [row for sid in {p['school_id'] for p in person['periods']} for row in by_school.get(sid, ())]
            person['tournament_record'] = tournament_record(mine, index.book, coach_id, today,
                                                            person['periods'], self.names)
        return people

    def _school_tournament_records(self, schools, today, archive) -> list[dict]:
        """学校の本大会の出場・成績の記録（閉じた年度は履歴、進行中の年度は今の状態から）。"""
        live = _seasons(self.state)
        records = {(r['year'], r['competition_id'], r['school_id']): r
                   for sid in schools for r in archive.school_competition_records(sid)
                   if r['year'] not in live}
        competitions = getattr(self.service.repo, 'competitions', {})
        for year, season in live.items():
            plan = getattr(self.state, 'plans', {}).get(year)
            entries = plan.entries if plan is not None else {}
            for cid, scheduled in season.competitions.items():
                for row in competition_records(year, cid, scheduled, competitions.get(cid, {}),
                        getattr(season, 'calendar_rows', {}).get(cid, {}),
                        name=entries[cid].display_name if cid in entries else '',
                        confirmed_on=today.isoformat(), school_ids=schools):
                    if row['school_id'] in schools:
                        records[(year, cid, row['school_id'])] = row
        return list(records.values())

    # ---- 選手 ----

    def player(self, school_id: str, player_id: str, reference_year=None) -> dict:
        """選手の画面：名前・出身・学年・成長の型、今の能力、学年ごとの能力の推移
        （年度末の能力。閉じた年度は試合履歴の名簿から）、年度ごとの成績。"""
        rosters = getattr(self.state, "rosters", None) if self.session else None
        if rosters is None:
            raise ValueError("選手は選手で試合をしているときに出ます")
        bands = self._player_bands()
        pitch_types = rosters.pitch_types()
        current = self._current_year()
        if reference_year is None:
            years = range(current - 3, current + 1)
        else:
            reference_year = int(reference_year)
            if not 1 <= reference_year <= current:
                raise ValueError("その年度の選手記録はありません")
            # 試合年度の前後2年で、当時の1〜3年生の在籍期間を読む。
            years = range(max(1, reference_year - 2), min(current, reference_year + 2) + 1)
        entries = []  # (年度, 選手, 年度末の能力の並び or None, 成長の型)
        for year in years:
            row = None
            if year < current:
                for item in self.service.closed_roster(self.session.slot_id, year, school_id) or ():
                    if item["player_id"] == player_id:
                        row = item
            if row is None and year > rosters.closed_through:
                try:
                    roster = rosters.roster(year, school_id)
                except ValueError:
                    roster = None
                found = next(
                    (p for p in (roster.players if roster else ()) if p.player_id == player_id),
                    None,
                )
                if found is not None:
                    row = {**found.to_dict(), "abilities": None, "growth_type": None}
            if row is not None:
                entries.append((year, row))
        if not entries:
            raise ValueError("その選手はいません")
        last_year, last = entries[-1]
        player = Player(**{key: last[key] for key in PLAYER_FIELDS})
        enrolled = last_year == current
        now = None
        growth_type = next(
            (row["growth_type"] for _, row in reversed(entries) if row["growth_type"]), None,
        )
        injuries = [
            injury_row(i["start"], i["days"], i["severity"])
            for i in next((row.get("injuries") or [] for _, row in reversed(entries)
                           if row.get("injuries")), [])
        ]
        trait = next((row.get("platoon_trait") for _, row in reversed(entries)
                      if row.get("abilities")), None)
        if enrolled:
            state = rosters.state(player)
            from game_core.player_growth import TYPES

            growth_type = TYPES[state.growth_type]
            snapshot = rosters.ability(player)
            trait = snapshot.platoon_trait
            now = snapshot_values(snapshot)
            injuries = [
                injury_row(i.start.isoformat(), i.days, i.severity) for i in state.injuries
            ]
        trend = [
            {
                "school_year": year, "grade": row["academic_year"], "label": "年度末",
                "values": ability_values(row["abilities"], pitch_types),
            }
            for year, row in entries if row["abilities"]
        ]
        if now is not None:
            trend.append({
                "school_year": current, "grade": player.academic_year, "label": "今",
                "values": now,
            })
        position = player.primary_position
        return {
            "edit": self._player_edit_form(rosters, player) if enrolled else None,
            "player_id": player.player_id,
            "school_id": school_id,
            "school_name": self.names(school_id),
            "name": player.display_name,
            "hometown": self.prefectures.get(player.hometown_prefecture_code, ""),
            "grade": player.academic_year,
            "status": "在学" if enrolled else "卒業",
            "entry_year": player.entry_year,
            "position": POSITION_LABELS.get(position, ""),
            "bats": player.bats, "throws": player.throws,
            "trait": trait_label(trait, position),
            "growth_type": GROWTH_LABELS.get(growth_type or "", ""),
            "injury": self._injury_now(player) if enrolled else None,
            "fatigue": self._fatigue_now(player, snapshot) if enrolled else "",
            # 怪我の履歴（新しい順）
            "injuries": list(reversed(injuries)),
            "abilities": ability_rows(now, position, bands) if now else [],
            "pitches": now["pitches"] if now else [],
            # 守備位置の適性（各守備位置の値とランク）
            "aptitudes": aptitude_rows(now["position_aptitude"], POSITION_LABELS, bands)
            if now else [],
            "trend_keys": [
                {"key": key, "label": label} for key, label in trend_keys(position)
            ],
            "trend": [
                {
                    **item,
                    "values": {
                        key: {
                            "value": item["values"].get(key),
                            "rank": "" if key == "velocity_kmh" else rank(item["values"].get(key), bands),
                        }
                        for key, _ in trend_keys(position)
                    },
                }
                for item in trend
            ],
            "seasons": [
                {"school_year": year, "grade": row["academic_year"],
                 **season_stats(self._school_details(school_id, year), player.player_id)}
                for year, row in entries
            ],
        }

    def _player_bands(self) -> list[dict]:
        """選手の能力のランクの境目（config/abilities/ability_scale_v1.json）。"""
        if not hasattr(self, "_bands"):
            self._bands = json.loads(
                (self.config_root / "abilities" / "ability_scale_v1.json").read_text(encoding="utf-8")
            )["display_bands"]
        return self._bands

    def _member_rows(self, school_id: str, players, year: int) -> list[dict]:
        """学校の詳細の部員：能力（投手と野手で別の項目）と今年度の公式戦成績。"""
        rosters = getattr(self.state, "rosters", None)
        bands = self._player_bands()
        details = list(self._school_details(school_id, year))
        rows = []
        for player in sorted(players, key=lambda p: (-p.academic_year, p.roster_no)):
            snapshot = rosters.ability(player) if rosters is not None else None
            values = snapshot_values(snapshot) if snapshot is not None else None
            stats = member_stats(season_stats(details, player.player_id))
            rows.append({
                "player_id": player.player_id,
                "name": player.display_name,
                "hometown": self.prefectures.get(player.hometown_prefecture_code, ""),
                "grade": player.academic_year,
                "position": POSITION_LABELS.get(player.primary_position, ""),
                "bats": player.bats, "throws": player.throws,
                "trait": trait_label(snapshot.platoon_trait if snapshot is not None else None,
                                     player.primary_position),
                "injury": self._injury_now(player),
                "fatigue": self._fatigue_now(player, snapshot),
                "abilities": member_abilities(values, player.primary_position, bands),
                "stats": stats,
                "tables": member_tables(player.primary_position, stats),
            })
        return rows

    def _fatigue_now(self, player, snapshot) -> str:
        """連投の疲れが残っている投手の印（今日の始まりの疲れ。game_core/fatigue.py）。"""
        if snapshot is None or snapshot.stamina is None or self.session is None:
            return ""
        log = getattr(self.state, "pitch_log", None) or {}
        days = log.get(player.player_id)
        if not days:
            return ""
        from game_core import fatigue

        rule = fatigue.default_rule()
        carry = fatigue.carry_fatigue(
            fatigue.history_from_log(days, self.state.current_date), snapshot.stamina, rule)
        return fatigue.label_of(fatigue.stage_of(carry, rule), rule)

    def _injury_now(self, player) -> dict | None:
        """今日、怪我で休んでいれば重さと復帰の見込みの日。"""
        rosters = getattr(self.state, "rosters", None)
        injury = rosters.injury(player, self.state.current_date) if rosters is not None else None
        if injury is None:
            return None
        return injury_row(injury.start.isoformat(), injury.days, injury.severity)

    def _school_details(self, school_id: str, year: int) -> list[dict]:
        """その学校の、その学校年度（4月〜翌3月）の試合の記録（個人成績つき）。"""
        from ..school_year import school_year_of

        seasons = _seasons(self.state)
        details = []
        for season_year in (year, year + 1):
            # 連合チームで出た大会は代表校の枠の試合（この学校の選手も出ている）
            leads = self._union_leads(school_id, season_year)

            def ours(cid, team1, team2):
                return school_id in (team1, team2) or leads.get(cid) in (team1, team2)

            if season_year in seasons:
                season = seasons[season_year]
                rows = [
                    (cid, row.match_id, row.match_date)
                    for cid, scheduled in season.competitions.items()
                    for row in scheduled.matches.values()
                    if row.status == "completed" and ours(cid, row.team1_id, row.team2_id)
                ]
            else:
                season = None
                rows = [
                    (row["competition_id"], row["match_id"], row["match_date"])
                    for row in self.service.historical_match_index(self.session.slot_id, season_year)
                    if ours(row["competition_id"], row["team1_id"], row["team2_id"])
                ]
            for cid, match_id, day in rows:
                if not day or school_year_of(date.fromisoformat(day)) != year:
                    continue
                detail = (
                    season.pending_match_details.get(f"{cid}:{match_id}")
                    if season is not None else None
                )
                if detail is None:
                    try:
                        detail = self.service.historical_match(
                            self.session.slot_id, season_year, cid, match_id,
                        )
                    except (KeyError, ValueError, OSError):
                        detail = None
                if detail:
                    details.append(detail)
        return details

    def _union_leads(self, school_id: str, year: int) -> dict[str, str]:
        """大会 → 連合の代表校（その大会に ``school_id`` が代表校以外の構成校として出たとき）。"""
        season = _seasons(self.state).get(year)
        if season is not None:
            cids = season.competitions if getattr(season, "union_plans", None) else ()
        elif year in self._years():
            cids = self._closed_unions(year)
        else:
            cids = ()
        out = {}
        for cid in cids:
            for team in self._union_teams(year, cid):
                if school_id in team.partners:
                    out[cid] = team.lead
        return out

    def school_matches(self, school_id: str, school_year) -> dict:
        year = int(school_year)
        seasons = _seasons(self.state)
        # 連合チームで出た大会は、代表校の枠の試合をこの学校の試合として出す
        leads = self._union_leads(school_id, year)

        def mine_in(cid, team1, team2):
            return school_id in (team1, team2) or leads.get(cid) in (team1, team2)

        if year in seasons:
            rows = [
                {**row.public_dict(), "competition_id": cid}
                for cid, scheduled in seasons[year].competitions.items()
                for row in scheduled.matches.values()
                if mine_in(cid, row.team1_id, row.team2_id)
            ]
        else:
            rows = self.service.historical_match_index(self.session.slot_id, year)
            rows = [
                row for row in rows
                if mine_in(row["competition_id"], row["team1_id"], row["team2_id"])
            ]
        all_rows, rounds = self._year_rows(year)
        for row in all_rows:
            if row["main"]:
                cid = row["competition_id"]
                rounds.setdefault(cid, 0)
                if year not in seasons:
                    rounds[cid] = max(rounds[cid], row["round_no"])
        out = []
        for row in normalized_rows(rows):
            me = (school_id if school_id in (row["team1_id"], row["team2_id"])
                  else leads.get(row["competition_id"], school_id))
            mine = 1 if row["team1_id"] == me else 2
            other = row["team2_id"] if mine == 1 else row["team1_id"]
            competition = self.service.repo.competitions.get(row["competition_id"], {})
            original = next(
                (r for r in rows if r["match_id"] == row["match_id"]
                 and r["competition_id"] == row["competition_id"]), {},
            )
            out.append({
                "school_year": year,
                "competition_id": row["competition_id"],
                "competition_name": self.competition_names(
                    row["competition_id"],
                    competition.get("competition_name", row["competition_id"]),
                ),
                "match_id": row["match_id"],
                "match_date": row["match_date"],
                "round_name": THIRD_PLACE_NAME if row.get("third_place") else (
                    original.get("round_name") or round_label(
                        row["round_no"], rounds.get(row["competition_id"], 0),
                    )
                ) if row["main"] else self.stage_label(
                    row["match_id"], original.get("group_name", ""),
                ),
                "opponent_id": other,
                "opponent_name": (self.union_name(other, row["competition_id"], year, row["match_date"])
                                  or self.names(other, row["match_date"])),
                "won": row["winner_id"] == me,
                # 連合チームで出た試合なら、連合の名前
                "union_name": self.union_name(me, row["competition_id"], year, row["match_date"]),
                "score": row[f"team{mine}_score"],
                "opponent_score": row[f"team{3 - mine}_score"],
                "called": self._called(year, row["competition_id"], row["match_id"], "completed"),
            })
        out.sort(key=lambda m: (m["match_date"], m["match_id"]))
        return {"school_id": school_id, "school_year": year, "matches": out}

    # ---- AI分析用に出力 ----

    def export_ai(self, scope: str, params: dict, directory: str) -> dict:
        """AI分析用のデータを ``directory`` の中のフォルダに書く（``phase2_engine/ai_export.py``）。"""
        from .. import ai_export

        try:
            return ai_export.export(self, scope, params, directory)
        except OSError as exc:
            return {"error": f"書き出せませんでした（{exc.strerror or exc}）"}

    def competition_snapshot(self, year: int, competition_id: str) -> dict | None:
        """大会が始まるときの学校の戦力・選手の能力（``competition_snapshots.decode`` の形）。
        セーブ前で履歴に書いていなければ状態から。残していなければ None。"""
        from .. import competition_snapshots

        key = competition_snapshots.snapshot_key(year, competition_id)
        row = (getattr(self.state, "pending_snapshots", None) or {}).get(key)
        if row is None:
            row = self.service.competition_snapshot(self.session.slot_id, year, competition_id)
        return competition_snapshots.decode(row)

    def prefectural_ranks(self, years, school_ids, day: str) -> dict[str, tuple[int, str]]:
        """学校ID → (順位, 大会名)。``day`` までに始まった最後の都道府県の大会の、始まったときの出場校の中の
        順位（``competition_snapshots.latest_prefectural_ranks``。セーブ前の値は状態から）。"""
        from .. import competition_snapshots

        rows = [(year, cid, taken_on, competition_snapshots.unpack(schools))
                for year, cid, taken_on, schools in self.service.competition_snapshot_schools(
                    self.session.slot_id, years)]
        for row in (getattr(self.state, "pending_snapshots", None) or {}).values():
            if row["year"] in years:
                rows.append((row["year"], row["competition_id"], row["taken_on"],
                             competition_snapshots.unpack(row["schools"])))
        found = competition_snapshots.latest_prefectural_ranks(rows, self.service.repo, school_ids, day)
        return {sid: (rank, self.competition_display_name(year, cid)) for sid, (rank, year, cid) in found.items()}

    def competition_display_name(self, year: int, competition_id: str) -> str:
        """その年度の大会の表示名（年度の計画・閉じた年度の名前。なければ大会の一覧の名前）。"""
        entry = self._plan_of(year).entries.get(competition_id)
        return (getattr(entry, "display_name", "") if entry is not None else "") or \
            self.service.repo.competitions.get(competition_id, {}).get("competition_name", competition_id)

    def snapshot_now(self, year: int, competition_id: str) -> dict | None:
        """今日の値で同じ形をつくる（大会開始時の値を残していない今の年度の大会。保存しない）。"""
        from .. import competition_snapshots

        if not isinstance(self.state, CareerState) or year not in self.state.seasons:
            return None
        rows = competition_snapshots.take(
            self.state, [(year, competition_id)], abilities=self.abilities,
            seed=self.session.plan.rng_seed, repo=self.service.repo)
        return competition_snapshots.decode(rows.get(competition_snapshots.snapshot_key(year, competition_id)))

    def school_now(self, school_id: str) -> dict | None:
        """学校の今日の値（``snapshot_now`` と同じ形。順位はなし。保存しない）。名簿がなければ None。"""
        from .. import competition_snapshots

        if not isinstance(self.state, CareerState) or self.state.rosters is None:
            return None
        schools, players = competition_snapshots.school_values(
            self.state, [school_id], abilities=self.abilities, seed=self.session.plan.rng_seed)
        if not schools:
            return None
        schools[school_id]["rank"] = None
        return {"taken_on": self.state.current_date.isoformat(), "prune": False,
                "schools": schools, "players": players}

    # ---- セーブ ----

    def use_session(self, session) -> None:
        """別のセーブに切り替える。前のセーブの集計は捨てる。"""
        self.session = session
        self._closed_years = {}
        self._closed_union_cache = {}
        self._tallies = {}
        self._live_tallies = set()
        self._records_players_memo = {}
        self._ranking_years = {}
        self._koshien_game_years = {}
        self._coach_history = None
        self._headline_lookups = {}
        self._ranking_players_cache = None
        self.service.forget_closed_seasons()
        self.names.edits = self._load_edits()
        self.abilities = self._new_abilities()

    def _load_edits(self) -> SchoolEdits:
        if self.session is None:
            return SchoolEdits()
        return self.service.school_edits(self.session)

    def _new_abilities(self) -> SchoolAbilities:
        rosters = getattr(self.state, "rosters", None) if self.session else None
        taker = getattr(self.state, "snapshot_taker", None) if self.session else None
        if (rosters is not None and taker is not None
                and taker.weights == self.config["school_overall_weights"]):
            # 大会開始時の値を取るのと同じ計算を使い回す（同じ日の学校の能力を2回計算しない）
            return taker.abilities(rosters, fresh=True)
        return SchoolAbilities(
            self.config_root, self.config["school_overall_weights"],
            # 選手の能力はセーブに入った名簿から
            rosters=rosters,
        )

    def saves(self) -> dict:
        current = self.session.slot_id if self.session is not None else ""
        return {
            "current_slot": current,
            "slots": slot_rows(self.service.list_games(), current),
            "injury": self.injury_levels(),
        }

    def save_now(self) -> dict:
        self.service.save_game(self.session, kind=SAVE_KIND_MANUAL)
        return self.saves()

    def save_on_close(self) -> dict | None:
        """画面を閉じるとき：最後の保存のあとに進めた日があれば自動セーブする。"""
        if self.session is None:
            return None
        return self.service.save_if_unsaved(self.session)

    def rename_save(self, slot_id: str, title: str) -> dict:
        title = str(title).strip()
        if not title:
            raise ValueError("名前を入れてください")
        self.service.rename_game(slot_id, title)
        return self.saves()

    def delete_save(self, slot_id: str) -> dict:
        if self.session is not None and slot_id == self.session.slot_id:
            raise ValueError("遊んでいるセーブは削除できません")
        self.service.delete_game(slot_id)
        return self.saves()

    def recovery(self, slot_id: str) -> dict:
        return {
            "slot_id": slot_id,
            "sources": recovery_rows(self.service.recovery_sources(slot_id)),
        }

    def open_save(self, slot_id: str, source: str = "latest") -> dict:
        """セーブを読み込んで遊ぶセーブにする。古いセーブからは手動セーブに戻す。"""
        if source == "latest":
            session = self.service.load_game(slot_id)
        else:
            session = self.service.recover_game(slot_id, source=source)
        self.use_session(session)
        return {**self.saves(), "header": self.header()}

    def injury_levels(self) -> dict:
        """怪我の頻度の選択肢と、遊んでいるセーブの設定。"""
        from game_core.injuries import injury_model

        model = injury_model()
        rosters = getattr(self.state, "rosters", None) if self.session else None
        return {
            "levels": [
                {"id": key, "label": value["label_ja"]} for key, value in model.levels.items()
            ],
            "default": model.config["default_level"],
            "current": rosters.injury_level if rosters is not None else "",
        }

    def set_injury_level(self, level: str) -> dict:
        """遊んでいるセーブの怪我の頻度を変える（セーブの中だけに残す）。"""
        from game_core.injuries import injury_model

        rosters = getattr(self.state, "rosters", None) if self.session else None
        if rosters is None:
            raise ValueError("選手で試合をしているセーブだけ変えられます")
        if level not in injury_model().levels:
            raise ValueError("その設定はありません")
        rosters.injury_level = level
        self.service.save_game(self.session, kind=SAVE_KIND_MANUAL)
        return {**self.saves(), "injury": self.injury_levels()}

    def new_save(self, title: str, rng_seed: int, slot_id: str = "",
                 injury_level: str = "") -> dict:
        """新しく始める。スロット名が空なら ``slot01`` の形で空いているものにする。"""
        title = str(title).strip()
        if not title:
            raise ValueError("名前を入れてください")
        root = self.service.slots.root_dir
        used = [path.name for path in root.iterdir()] if root.exists() else []
        slot_id = str(slot_id).strip() or next_slot_id(used)
        try:
            self.service.slots.validate_slot_id(slot_id)
        except ValueError:
            raise ValueError(
                "スロット名は半角の英数字・「-」・「_」で入れてください"
            ) from None
        if slot_id in used:
            raise ValueError("そのスロット名はもう使われています")
        session = self.service.new_game(
            slot_id, rng_seed=int(rng_seed), title=title,
            injury_level=str(injury_level) or None,
        )
        self.use_session(session)
        return {**self.saves(), "header": self.header()}


NATIONAL_TYPES = (
    ("national_championship", "夏の甲子園"),
    ("national_invitational", "選抜"),
    ("national_autumn_championship", "明治神宮大会"),
)
FINISH_GROUPS = ("優勝", "準優勝", "ベスト4", "ベスト8")


def _match_fields(row) -> dict:
    return {
        key: getattr(row, key)
        for key in (
            "match_id", "match_date", "stage_code", "round_name",
            "group_name", "team1_id", "team2_id", "team1_score",
            "team2_score", "winner_id", "status",
        )
    }
