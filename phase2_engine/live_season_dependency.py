from __future__ import annotations

from copy import deepcopy
import csv
from pathlib import Path
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Mapping, Sequence

from .competition_schedule_runtime import (
    SCHEDULE_COMPLETED,
    SCHEDULE_PENDING,
    ScheduledCompetitionRuntime,
    _iso_date,
)
from . import commemorative as commemorative_rules
from .models import AnnualCompetitionInput
from .initial_state import fill_by_lot
from .paths import resolve_data_file
from .randomness import shuffled
from .repository import DataRepository
from .regional_draw import (
    ONE_PER_PREFECTURE, DrawRule, apply_host_quotas, draw_slots, entrant_classes, host_of,
    one_per_prefecture,
)
from .seed_draw import (
    chooses_after_prelim, choose_seeds, game_seed_rules, merge_rankings, seed_sources,
)
from .senbatsu_selection import (
    actual_last_koshien_years,
    load_selection_config,
    select_invitational,
    selection_region_ids,
)
from .season_catalog import (
    is_previous_school_year_source,
    rules_year,
)
from .school_year import (
    competition_school_year,
    in_school_year,
    school_year_end,
    school_year_start,
)
from .stage_calendar import (
    stage_date_lists_by_competition,
    validate_competition_stage_calendar,
)


DEPENDENCY_WAITING = "waiting_dependencies"
DEPENDENCY_WAITING_EXTERNAL = "waiting_external_dependency"
DEPENDENCY_ACTIVE = "active"
DEPENDENCY_COMPLETED = "completed"
DEPENDENCY_BLOCKED = "blocked"
DEPENDENCY_BLOCKED_DATE = "blocked_date_dependency"
# 選抜の選考に使う大会のうち、神宮大会の印
JINGU = "jingu"
# 選抜の選考に使う秋の県大会（21世紀枠）の印
PREFECTURAL = "prefectural:"
# 夏の甲子園と、その出場校が予選・シード決めを免除される秋季大会
KOSHIEN_TYPE = "national_championship"
KOSHIEN_EXEMPT_TYPES = ("autumn_prefectural",)
# 春季地区大会の、選抜の出場校の推薦枠（regional_feeder_rules.csv の source_type）
INVITED_SOURCE = "national_invitational_participants"
KOSHIEN_EXEMPT_STAGES = ("SEED_EVENT", "BRANCH_QUALIFIER", "PRELIMINARY_QUALIFIER")


@dataclass(frozen=True)
class LiveAccessDependencyResolution:
    access_rule_id: str
    destination_competition_id: str
    source_competition_id: str
    source_result_selector: str
    action_type: str
    resolved_school_ids: tuple[str, ...]
    expected_count: int
    status: str
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "access_rule_id": self.access_rule_id,
            "destination_competition_id": (
                self.destination_competition_id
            ),
            "source_competition_id": (
                self.source_competition_id
            ),
            "source_result_selector": (
                self.source_result_selector
            ),
            "action_type": self.action_type,
            "resolved_school_ids": list(
                self.resolved_school_ids
            ),
            "expected_count": self.expected_count,
            "status": self.status,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class LiveQualificationDependencyResolution:
    rule_id: str
    source_competition_id: str
    destination_competition_id: str
    source_result: str
    resolved_school_ids: tuple[str, ...]
    expected_count: int
    status: str
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "source_competition_id": self.source_competition_id,
            "destination_competition_id": self.destination_competition_id,
            "source_result": self.source_result,
            "resolved_school_ids": list(self.resolved_school_ids),
            "expected_count": self.expected_count,
            "status": self.status,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class LiveRegionalFeederDependencyResolution:
    feeder_rule_id: str
    destination_competition_id: str
    source_competition_id: str
    source_prefecture_code: str
    selector: str
    qualification_mode: str
    resolved_school_ids: tuple[str, ...]
    expected_count: int
    status: str
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "feeder_rule_id": self.feeder_rule_id,
            "destination_competition_id": self.destination_competition_id,
            "source_competition_id": self.source_competition_id,
            "source_prefecture_code": self.source_prefecture_code,
            "selector": self.selector,
            "qualification_mode": self.qualification_mode,
            "resolved_school_ids": list(self.resolved_school_ids),
            "expected_count": self.expected_count,
            "status": self.status,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class LiveRegionalPlayoffDependencyResolution:
    playoff_id: str
    destination_competition_id: str
    candidate_school_id_a: str
    candidate_school_id_b: str
    winner_school_id: str
    status: str
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "playoff_id": self.playoff_id,
            "destination_competition_id": self.destination_competition_id,
            "candidate_school_id_a": self.candidate_school_id_a,
            "candidate_school_id_b": self.candidate_school_id_b,
            "winner_school_id": self.winner_school_id,
            "status": self.status,
            "notes": self.notes,
        }


@dataclass
class LiveSeasonDependencyRuntimeState:
    """Activate same-year destination competitions from completed source results.

    Stage 13E-3D-1 intentionally covers machine-resolvable
    competition_access_rules whose source competition is in the same live graph.
    It does not precompute the destination AnnualCompetitionInput result-dependent
    fields. The source competition must finish first; only then are direct-entry or
    seed-bypass school ids injected and the destination runtime constructed.
    """

    engine: object = field(repr=False)
    repo: DataRepository = field(repr=False)
    year: int = 2026
    rng_seed: int = 0
    current_date: date = date(2026, 4, 1)
    start_date: date = date(2026, 4, 1)
    end_date: date = date(2027, 3, 31)
    annual_templates: dict[str, AnnualCompetitionInput] = field(
        default_factory=dict,
        repr=False,
    )
    annual_build_strategies: dict[str, str] = field(
        default_factory=dict,
        repr=False,
    )
    structural_factory: object | None = field(
        default=None,
        repr=False,
    )
    calendar_rows: dict[str, dict] = field(
        default_factory=dict,
        repr=False,
    )
    stage_date_lists: dict[
        str,
        dict[str, list[str]],
    ] = field(default_factory=dict, repr=False)
    # 前の年度の3月の選抜の出場校（ゲーム内では試合をしない）。
    prior_invitational_entrant_ids: tuple[str, ...] = ()
    # 学校 → 最後に甲子園（春夏）に出た年（前の年度までの実際の記録とゲーム内）。
    # 空なら実際の記録（historical_data）から。21世紀枠の重みに使う
    koshien_last_years: dict[str, int] = field(default_factory=dict, repr=False)
    # まだ履歴に保存していない試合の記録（スコア・個人成績）。
    # 「competition_id:match_id」→記録。選手で試合をするときに使う。
    pending_match_details: dict[str, dict] = field(
        default_factory=dict,
        repr=False,
    )
    # 選手 → 試合の日 → 投げた球数（球数制限。直近の日数分だけ残す）。
    # 年度の重なりでは前の年度と共有する
    pitch_log: dict[str, dict[str, int]] = field(default_factory=dict, repr=False)
    # 「competition_id:school_id」→ その大会のベンチ入りの選手ID（最初の試合の日に決めて固定）
    bench_members: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)
    # 大会 → 連合チームと出ない学校（game_core/joint_teams.py の UnionPlan）
    union_plans: dict[str, object] = field(default_factory=dict, repr=False)
    # 部員の名簿がまだなく、連合を組まずにつくった大会（4月1日に組み直す）
    union_pending: set[str] = field(default_factory=set, repr=False)
    # 前の年度の秋季県大会の順位（都道府県 → 順位の並び。prior_season.py）。
    # 夏の地方大会のシードを秋＋春の成績で選ぶ大会に使う。最初の年度は空
    prior_autumn_rankings: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)
    # 最初の年度：前年秋の順位は実際の結果の分かっている上位だけ。残りはシードを選ぶときに
    # その都道府県のほかの学校を抽選で並べる（initial_state.fill_by_lot）
    prior_autumn_fill: bool = False
    # シードを選ぶ元の大会（春季県大会）がまだ終わらず、シードなしでつくった
    # 夏の地方大会（元の大会が終わったら組み直す）
    seed_pending: set[str] = field(default_factory=set, repr=False)
    # 学校ごとの試合の日。全大会で共有し、年度の重なりでは前の年度と共有する。
    school_days: dict[str, set] = field(
        default_factory=dict,
        repr=False,
    )
    # 夏の甲子園に出ている学校 → この日まで秋季大会の試合を入れない
    # （敗退した日。勝ち残っている間は甲子園の最後の試合の日）
    school_holds: dict[str, str] = field(
        default_factory=dict,
        repr=False,
    )
    # 大会をつくったときの入力（甲子園の出場校が決まったときに作り直すため）
    activated_annuals: dict[str, AnnualCompetitionInput] = field(
        default_factory=dict,
        repr=False,
    )
    dependency_rules: dict[str, list[dict]] = field(
        default_factory=dict,
        repr=False,
    )
    qualification_rules: dict[str, list[dict]] = field(
        default_factory=dict,
        repr=False,
    )
    regional_feeder_rules: dict[str, list[dict]] = field(
        default_factory=dict,
        repr=False,
    )
    regional_playoffs: dict[str, list[dict]] = field(
        default_factory=dict,
        repr=False,
    )
    # 地区大会の開催県（大会 → 都道府県。regional_draw.py）と組み合わせの決まり
    regional_hosts: dict[str, str] = field(default_factory=dict, repr=False)
    regional_draw_rules: dict[str, dict] = field(default_factory=dict, repr=False)
    # 選抜の選考の枠（selection_rules.csv）。選考は秋季地区大会の結果から行う。
    selection_rules: dict[str, list[dict]] = field(
        default_factory=dict,
        repr=False,
    )
    competitions: dict[
        str,
        ScheduledCompetitionRuntime,
    ] = field(default_factory=dict)
    status_by_competition: dict[str, str] = field(
        default_factory=dict
    )
    activated_on: dict[str, str] = field(
        default_factory=dict
    )
    resolutions: list[
        LiveAccessDependencyResolution
    ] = field(default_factory=list)
    qualification_resolutions: list[
        LiveQualificationDependencyResolution
    ] = field(default_factory=list)
    regional_feeder_resolutions: list[
        LiveRegionalFeederDependencyResolution
    ] = field(default_factory=list)
    regional_playoff_resolutions: list[
        LiveRegionalPlayoffDependencyResolution
    ] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)

    @staticmethod
    def _read_csv(
        data_dir,
        name: str,
    ) -> list[dict]:
        path = resolve_data_file(
            data_dir,
            name,
        )
        if not path.exists():
            return []
        with path.open(
            "r",
            encoding="utf-8-sig",
            newline="",
        ) as f:
            # 記念大会の年の区分の大会の行を足す（commemorative.py）
            return commemorative_rules.expand_rows(
                name, csv.DictReader(f), data_dir,
            )

    @classmethod
    def from_annual_templates(
        cls,
        *,
        engine,
        repo: DataRepository,
        annual_templates: Sequence[AnnualCompetitionInput],
        calendar_rows: Sequence[Mapping[str, str]],
        rng_seed: int,
        annual_build_strategies: (
            Mapping[str, str] | None
        ) = None,
        structural_factory: object | None = None,
        start_date: str | date | None = None,
        open_before_school_year: bool = False,
        school_days: dict[str, set] | None = None,
        stage_calendar_rows: (
            Sequence[Mapping[str, str]] | None
        ) = None,
        stage_date_lists_by_competition_override: (
            Mapping[
                str,
                Mapping[str, Sequence[str]],
            ]
            | None
        ) = None,
        prior_invitational_entrant_ids: (
            Sequence[str]
        ) = (),
        on_created: Callable[["LiveSeasonDependencyRuntimeState"], None] | None = None,
        prior_autumn_rankings: Mapping[str, Sequence[str]] | None = None,
        prior_autumn_fill: bool = False,
    ) -> "LiveSeasonDependencyRuntimeState":
        """``on_created``：状態をつくった直後（開始前の試合をする前）に呼ぶ
        （選手で試合をする部品を状態につなぐ。球数制限・コールドの判断に使う）。"""
        if not annual_templates:
            raise ValueError(
                "annual_templates is required"
            )
        years = {
            annual.year
            for annual in annual_templates
        }
        if len(years) != 1:
            raise ValueError(
                "all annual templates must use one year"
            )
        year = next(iter(years))
        templates = {}
        for annual in annual_templates:
            if annual.competition_id in templates:
                raise ValueError(
                    "duplicate annual template: "
                    f"{annual.competition_id}"
                )
            templates[annual.competition_id] = (
                deepcopy(annual)
            )

        calendar_by_comp = {
            row.get("competition_id", ""): dict(row)
            for row in calendar_rows
            if row.get("competition_id")
        }
        missing_calendar = sorted(
            set(templates) - set(calendar_by_comp)
        )
        if missing_calendar:
            raise ValueError(
                "missing calendar rows: "
                f"{missing_calendar}"
            )

        stage_dates: dict[
            str,
            dict[str, list[str]],
        ] = {}
        if stage_calendar_rows is not None:
            validate_competition_stage_calendar(
                repo,
                stage_calendar_rows,
                year=rules_year(year),
            )
            stage_dates = (
                stage_date_lists_by_competition(
                    stage_calendar_rows,
                    include_pending=True,
                )
            )

        for cid, mapping in dict(
            stage_date_lists_by_competition_override
            or {}
        ).items():
            stage_dates.setdefault(cid, {})
            for stage_code, values in mapping.items():
                normalized = [
                    _iso_date(
                        value,
                        f"{cid}/{stage_code}",
                    )
                    for value in values
                ]
                if normalized != sorted(normalized):
                    raise ValueError(
                        f"{cid}/{stage_code}: "
                        "stage dates must be sorted"
                    )
                if len(normalized) != len(
                    set(normalized)
                ):
                    raise ValueError(
                        f"{cid}/{stage_code}: "
                        "duplicate stage dates"
                    )
                stage_dates[cid][
                    stage_code
                ] = normalized

        initial = (
            start_date
            if isinstance(start_date, date)
            else (
                date.fromisoformat(
                    _iso_date(
                        start_date,
                        "start_date",
                    )
                )
                if start_date is not None
                else school_year_start(year)
            )
        )
        # 翌年度の大会表は前の年度の秋の大会の後に作る（年度の重なり）。
        # そのときは年度が始まる前の日から進める。
        early = (
            open_before_school_year
            and school_year_start(year - 1) <= initial
            < school_year_start(year)
        )
        if not early and not in_school_year(year, initial):
            raise ValueError(
                "start_date must be inside school year"
            )

        rules: dict[str, list[dict]] = {}
        for destination in templates:
            selected = []
            # 記念大会の年は、もとの大会からの決まりを区分の大会ごとの決まりにする
            for rule in commemorative_rules.alias_access_rules(
                repo.access_rules(destination), templates, repo.data_dir,
            ):
                if not cls._rule_effective(
                    rule,
                    rules_year(year),
                ):
                    continue
                if int(
                    rule.get("source_year_offset")
                    or 0
                ) != 0:
                    continue
                source = rule.get(
                    "source_competition_id_2026",
                    "",
                )
                if not source:
                    continue
                # 記念大会の年はもとの大会、ほかの年は区分の大会からの決まりを使わない
                if commemorative_rules.unused_source(source, templates, repo.competitions):
                    continue
                # 前の年度の大会（3月の選抜）からのルールは、計画の段階で
                # 前の年度の結果として解決済み。
                if is_previous_school_year_source(
                    repo.competitions,
                    source,
                    destination,
                ):
                    continue
                selected.append(dict(rule))
            selected.sort(
                key=lambda row: (
                    -int(row.get("priority") or 0),
                    row["access_rule_id"],
                )
            )
            rules[destination] = selected

        qualification_rows = cls._read_csv(
            repo.data_dir,
            "qualification_rules.csv",
        )
        qualification_rules: dict[str, list[dict]] = {
            cid: []
            for cid in templates
        }
        for row in qualification_rows:
            destination = row.get(
                "destination_competition_id",
                "",
            )
            if (
                destination not in templates
                or row.get("effective_year")
                != str(rules_year(year))
                or commemorative_rules.unused_source(
                    row.get("source_competition_id", ""), templates, repo.competitions,
                )
            ):
                continue
            qualification_rules[
                destination
            ].append(dict(row))
        for rows in qualification_rules.values():
            rows.sort(
                key=lambda row: row["rule_id"]
            )

        feeder_rows = cls._read_csv(
            repo.data_dir,
            "regional_feeder_rules.csv",
        )
        regional_feeder_rules: dict[
            str,
            list[dict],
        ] = {
            cid: []
            for cid in templates
        }
        for row in feeder_rows:
            destination = row.get(
                "destination_competition_id",
                "",
            )
            if (
                destination not in templates
                or row.get("effective_year")
                != str(rules_year(year))
            ):
                continue
            regional_feeder_rules[
                destination
            ].append(dict(row))
        # 開催県（2027年以降はゲームの仮の順番）と、その年の開催県の追加枠
        host_rows = {
            row["competition_id"]: row
            for row in cls._read_csv(repo.data_dir, "regional_hosts.csv")
            if row.get("competition_id") in templates
        }
        for destination, host_row in host_rows.items():
            regional_feeder_rules[destination] = apply_host_quotas(
                regional_feeder_rules.get(destination, []), host_row, year,
            )
        regional_hosts = {cid: host_of(row, year) for cid, row in host_rows.items()}
        regional_draw_rules = {
            row["competition_id"]: dict(row)
            for row in cls._read_csv(repo.data_dir, "regional_draw_rules.csv")
            if row.get("competition_id") in templates
        }
        for rows in regional_feeder_rules.values():
            rows.sort(
                key=lambda row: (
                    int(row.get("priority") or 0),
                    row["feeder_rule_id"],
                )
            )

        playoff_rows = cls._read_csv(
            repo.data_dir,
            "regional_qualification_playoffs.csv",
        )
        regional_playoffs: dict[
            str,
            list[dict],
        ] = {
            cid: []
            for cid in templates
        }
        for row in playoff_rows:
            destination = row.get(
                "destination_competition_id",
                "",
            )
            if (
                destination not in templates
                or row.get("effective_year")
                != str(rules_year(year))
            ):
                continue
            regional_playoffs[
                destination
            ].append(dict(row))
        for rows in regional_playoffs.values():
            rows.sort(
                key=lambda row: row["playoff_id"]
            )

        selection_rules: dict[str, list[dict]] = {}
        for row in cls._read_csv(
            repo.data_dir,
            "selection_rules.csv",
        ):
            destination = row.get(
                "destination_competition_id",
                "",
            )
            if destination in templates:
                selection_rules.setdefault(
                    destination,
                    [],
                ).append(dict(row))
        for rows in selection_rules.values():
            rows.sort(
                key=lambda row: row["selection_rule_id"]
            )

        all_dates = []
        for cid, row in calendar_by_comp.items():
            if cid not in templates:
                continue
            all_dates.extend(
                value.strip()
                for value in (
                    row.get("game_date_list")
                    or ""
                ).split(";")
                if value.strip()
            )
        for mapping in stage_dates.values():
            for values in mapping.values():
                all_dates.extend(values)
        scheduled_dates = [
            date.fromisoformat(value)
            for value in all_dates
        ]
        end = max(
            [school_year_end(year)]
            + scheduled_dates
        )
        # Games scheduled before the start date (e.g. March games before an
        # April start) are processed as pre-start games when the runtime is
        # built, so the clock begins at the earliest scheduled date.
        clock_start = min(
            [initial] + scheduled_dates
        )

        state = cls(
            engine=engine,
            repo=repo,
            year=year,
            rng_seed=rng_seed,
            current_date=clock_start,
            start_date=initial,
            end_date=end,
            annual_templates=templates,
            annual_build_strategies=dict(
                annual_build_strategies or {}
            ),
            structural_factory=structural_factory,
            calendar_rows=calendar_by_comp,
            stage_date_lists=stage_dates,
            prior_invitational_entrant_ids=tuple(
                prior_invitational_entrant_ids
            ),
            school_days=(
                school_days if school_days is not None else {}
            ),
            dependency_rules=rules,
            qualification_rules=qualification_rules,
            regional_feeder_rules=regional_feeder_rules,
            regional_playoffs=regional_playoffs,
            regional_hosts=regional_hosts,
            regional_draw_rules=regional_draw_rules,
            selection_rules=selection_rules,
            prior_autumn_rankings={
                pcode: tuple(ids)
                for pcode, ids in (prior_autumn_rankings or {}).items()
            },
            prior_autumn_fill=prior_autumn_fill,
        )
        if on_created is not None:
            on_created(state)
        state._initialize_statuses()
        state._activate_roots()
        state._activate_ready_destinations(
            activation_date=(
                clock_start - timedelta(days=1)
            ).isoformat()
        )
        while state.current_date < initial:
            state._play_current_date(
                action="play_prestart"
            )
            state.current_date += timedelta(days=1)
        return state

    @staticmethod
    def _rule_effective(
        rule: Mapping[str, str],
        year: int,
    ) -> bool:
        start = int(
            rule.get("effective_from_year")
            or year
        )
        end_value = rule.get(
            "effective_to_year",
            "",
        )
        end = int(end_value) if end_value else year
        return start <= year <= end

    def _source_ids_for_destination(
        self,
        competition_id: str,
    ) -> list[str]:
        sources: list[str] = []
        sources.extend(
            rule["source_competition_id_2026"]
            for rule in self.dependency_rules.get(
                competition_id,
                [],
            )
            if rule.get("source_competition_id_2026")
        )
        sources.extend(
            rule["source_competition_id"]
            for rule in self.qualification_rules.get(
                competition_id,
                [],
            )
            if rule.get("source_competition_id")
        )
        sources.extend(
            rule["source_competition_id"]
            for rule in self.regional_feeder_rules.get(
                competition_id,
                [],
            )
            if rule.get("source_competition_id")
            and not is_previous_school_year_source(
                self.repo.competitions,
                rule["source_competition_id"],
                competition_id,
            )
        )
        sources.extend(
            self._selection_sources(competition_id).values()
        )
        return list(dict.fromkeys(sources))

    def _selection_sources(
        self,
        competition_id: str,
    ) -> dict[str, str]:
        """選抜の選考に使う地区 → その地区の秋季地区大会。"""
        rules = self.selection_rules.get(competition_id)
        if not rules:
            return {}
        regionals = {
            row.get("region_id"): cid
            for cid, row in self.repo.competitions.items()
            if row.get("competition_type") == "autumn_regional"
            and cid in self.annual_templates
        }
        sources = {
            region: regionals.get(region, "")
            for region in selection_region_ids(rules)
        }
        # 神宮枠はその年の神宮大会の優勝校の地区に付ける
        sources[JINGU] = next(
            (
                cid
                for cid, row in self.repo.competitions.items()
                if row.get("competition_type")
                == "national_autumn_championship"
                and cid in self.annual_templates
            ),
            "",
        )
        # 21世紀枠は秋の県大会の順位から推薦する
        for cid, row in self.repo.competitions.items():
            if (
                row.get("competition_type") == "autumn_prefectural"
                and cid in self.annual_templates
            ):
                sources[PREFECTURAL + cid] = cid
        return sources

    def _dependency_family_count(
        self,
        competition_id: str,
    ) -> int:
        return sum([
            bool(self.dependency_rules.get(competition_id)),
            bool(self.qualification_rules.get(competition_id)),
            bool(self.regional_feeder_rules.get(competition_id)),
            bool(self.selection_rules.get(competition_id)),
        ])

    def _region_prefecture_codes(
        self,
        region_id: str,
    ) -> set[str]:
        rows = self._read_csv(
            self.repo.data_dir,
            "prefecture_region_memberships.csv",
        )
        return {
            row["prefecture_code"]
            for row in rows
            if (
                row.get("region_id") == region_id
                and row.get("season_segment")
                == "autumn"
                and row.get("effective_year")
                == str(rules_year(self.year))
            )
        }

    def last_koshien_years(self) -> dict[str, int]:
        """学校 → 最後に甲子園（春夏）に出た年。前の年度までの分に、この年度の
        3月の選抜（前の年度の大会）と夏の甲子園の出場校を足す。"""
        out = dict(
            self.koshien_last_years
            or actual_last_koshien_years(Path(self.repo.data_dir).parent / "historical_data")
        )
        for school_id in self.prior_invitational_entrant_ids:
            out[school_id] = max(out.get(school_id, 0), self.year)
        koshien = self._koshien()
        if koshien is not None:
            for school_id in koshien.runtime.entrant_school_ids:
                out[school_id] = max(out.get(school_id, 0), self.year)
        return out

    def _public_school_ids(self, century: Mapping) -> frozenset[str]:
        types = set(century["public_ownership_types"])
        return frozenset(
            school_id
            for school_id in self.repo.schools
            if self.repo.ownership_type(school_id) in types
        )

    def _autumn_strength_of(self, sources: Mapping[str, str]):
        """学校 → 秋の県大会の出場メンバーでのチームの強さ。

        選手で試合をしないとき（試合の決め方が選手を使わない）は None。"""
        resolver = getattr(self.engine, "main_match_resolver", None)
        if getattr(resolver, "member_provider", None) is None:
            return None
        components = self._selection_config()["century"][
            "strength_components"
        ]

        def strength_of(school_id: str) -> float:
            team = resolver.team_input(
                school_id=school_id,
                reference_year=self.year,
                generation_seed=self.rng_seed,
                competition_id=sources[school_id],
            ).team_strength
            return sum(
                getattr(team, name) * float(weight)
                for name, weight in components.items()
            )

        return strength_of

    def _expected_team_count(self, competition_id: str) -> int:
        """出場校の数（記念大会の年は決まりの数。甲子園は56校）。"""
        competition = self.repo.competition(competition_id)
        offset = self.year - competition_school_year(competition)
        special = commemorative_rules.team_count(
            commemorative_rules.config_for_data(self.repo.data_dir), competition, offset,
        )
        return special or int(competition.get("team_count") or 0)

    def _commemorative_invitational(self, competition_id: str) -> dict | None:
        """その年度の選抜が記念大会なら増枠の決まり（commemorative.py）。"""
        competition = self.repo.competition(competition_id)
        offset = self.year - competition_school_year(competition)
        return commemorative_rules.invitational_extra(
            commemorative_rules.config_for_data(self.repo.data_dir), competition, offset,
        )

    def _selection_config(self) -> dict:
        return load_selection_config(
            Path(self.repo.data_dir).parent / "config"
        )

    def _autumn_region_of(self, school_id: str) -> str:
        pcode = self.repo.schools[school_id].get("prefecture_code", "")
        return next(
            row["region_id"]
            for row in self._read_csv(
                self.repo.data_dir,
                "prefecture_region_memberships.csv",
            )
            if row.get("prefecture_code") == pcode
            and row.get("season_segment") == "autumn"
            and row.get("effective_year")
            == str(rules_year(self.year))
        )

    def _initialize_statuses(self) -> None:
        for cid in self.annual_templates:
            family_count = (
                self._dependency_family_count(cid)
            )
            if family_count == 0:
                self.status_by_competition[
                    cid
                ] = DEPENDENCY_ACTIVE
                continue
            if family_count > 1:
                self.status_by_competition[
                    cid
                ] = DEPENDENCY_BLOCKED
                self.history.append({
                    "action": "block_dependency_family_overlap",
                    "competition_id": cid,
                    "dependency_family_count": family_count,
                })
                continue
            sources = self._source_ids_for_destination(
                cid
            )
            missing_sources = {
                source
                for source in sources
                if source not in self.annual_templates
            }
            self.status_by_competition[cid] = (
                DEPENDENCY_WAITING_EXTERNAL
                if missing_sources
                else DEPENDENCY_WAITING
            )

    def _activate_roots(self) -> None:
        roots = [
            cid
            for cid, status
            in self.status_by_competition.items()
            if status == DEPENDENCY_ACTIVE
        ]
        for cid in sorted(roots):
            self._activate_competition(
                cid,
                deepcopy(
                    self.annual_templates[cid]
                ),
                activation_date="",
            )

    # ---- 夏の甲子園に出ている学校の秋季大会（game_definition.md §8） ----

    def _koshien(self) -> ScheduledCompetitionRuntime | None:
        for cid, scheduled in self.competitions.items():
            if self.repo.competition(cid).get("competition_type") == KOSHIEN_TYPE:
                return scheduled
        return None

    def _with_koshien_exemption(
        self, competition_id: str, annual: AnnualCompetitionInput,
    ) -> AnnualCompetitionInput:
        """甲子園の間に始まる予選・シード決めを、甲子園に出ている学校は免除する。"""
        competition = self.repo.competition(competition_id)
        koshien = self._koshien()
        if (
            koshien is None
            or competition.get("competition_type") not in KOSHIEN_EXEMPT_TYPES
        ):
            return annual
        # 甲子園の連合チームのほかの構成校も、甲子園に出ている学校として扱う
        at_koshien = set(koshien._schools(koshien.runtime.entrant_school_ids))
        teams = [
            school_id for school_id in annual.entrant_school_ids
            if school_id in at_koshien
        ]
        last_day = max(koshien.calendar_dates) if koshien.calendar_dates else ""
        calendar = self.calendar_rows[competition_id]
        stage_dates = self.stage_date_lists.get(competition_id) or {}
        codes = []
        for stage in self.repo.stages(competition_id):
            code = stage["stage_code"]
            if code not in KOSHIEN_EXEMPT_STAGES:
                continue
            dates = stage_dates.get(code) or (
                (calendar.get("game_date_list") or "").split(";")[:1]
            )
            if dates and dates[0] and dates[0] <= last_day:
                codes.append(code)
        if not teams or not codes:
            return annual
        annual = deepcopy(annual)
        annual.koshien_exempt_school_ids = teams
        annual.koshien_exempt_stage_codes = codes
        # 免除する段階の組の出場校（入力で決めてある組）からも外す。
        # 夏の優勝校のシードのように、すでに免除の扱いがある学校はそのまま
        skip = set(teams) - set(annual.seed_event_bypass_school_ids)
        for stage in self.repo.stages(competition_id):
            if stage["stage_code"] not in codes:
                continue
            for group in self.repo.groups_by_stage.get(stage["stage_id"], []):
                gid = group["stage_group_id"]
                if gid in annual.group_entrant_school_ids:
                    annual.group_entrant_school_ids[gid] = [
                        school_id
                        for school_id in annual.group_entrant_school_ids[gid]
                        if school_id not in skip
                    ]
        return annual

    # ---- 選抜に出た学校の春季県大会の免除（game_definition.md §8） ----

    def _invited_from_region(
        self, rule: Mapping[str, str], *, exempt: bool = False,
    ) -> list[str]:
        """選抜の推薦枠で春季地区大会に出る学校。前の年度の3月の選抜の出場校から。

        九州は全校、四国は県ごとに1校。四国の1つの県から2校以上が選抜に出たときは、前年秋の
        県大会の順位が上の学校にする（実際は出場決定戦。ゲームの仮の決まり）。
        ``exempt`` は、県大会を免除する学校（四国は地区大会に出られない学校も含む）。"""
        prefectures = self._region_prefecture_codes(rule.get("source_region_filter", ""))
        prefecture_of = {
            school_id: self.repo.schools.get(school_id, {}).get("prefecture_code", "")
            for school_id in self.prior_invitational_entrant_ids
        }
        ids = [sid for sid, prefecture in prefecture_of.items() if prefecture in prefectures]
        if rule.get("selector") == ONE_PER_PREFECTURE:
            def autumn_rank(school_id: str) -> int:
                ranking = self.prior_autumn_rankings.get(prefecture_of[school_id], ())
                return ranking.index(school_id) if school_id in ranking else len(ranking)

            ids.sort(key=autumn_rank)
            if exempt:
                return ids
            ids = one_per_prefecture(ids, prefecture_of)
        return ids[: int(rule.get("quota") or 0)]

    def _exempt_by_invitational(self, competition_id: str) -> list[str]:
        """この春季県大会に出ない学校。地区大会に選抜の推薦枠がある地区（九州・四国）の県大会は、
        選抜に出た学校を免除する。"""
        prefecture = self._seed_prefecture(competition_id)
        for rules in self.regional_feeder_rules.values():
            if not any(rule.get("source_competition_id") == competition_id for rule in rules):
                continue
            return [
                school_id
                for rule in rules if rule.get("source_type") == INVITED_SOURCE
                for school_id in self._invited_from_region(rule, exempt=True)
                if self.repo.schools[school_id].get("prefecture_code") == prefecture
            ]
        return []

    def _refresh_koshien_holds(self) -> None:
        """甲子園の結果から、秋季大会に試合を入れない日を決め直す。"""
        koshien = self._koshien()
        self.school_holds.clear()
        if koshien is None:
            return
        last_day = max(
            [day for day in koshien.calendar_dates]
            + [m.match_date for m in koshien.matches.values() if m.match_date]
        )
        alive = set(koshien.runtime.entrant_school_ids)
        for match in koshien.matches.values():
            if match.status == SCHEDULE_COMPLETED and match.loser_id:
                # 連合チームなら構成校それぞれ
                for school_id in koshien._schools([match.loser_id]):
                    self.school_holds[school_id] = match.completed_on or match.match_date
                alive.discard(match.loser_id)
        for school_id in koshien._schools(sorted(alive)):
            # 優勝・準優勝の学校と、まだ勝ち残っている学校は甲子園の最後の日まで
            self.school_holds[school_id] = last_day

    def _rebuild_for_koshien(self, today: str) -> None:
        """甲子園の出場校が決まったら、まだ始まっていない秋季大会を免除つきで作り直す。"""
        for cid, scheduled in sorted(self.competitions.items()):
            annual = self.activated_annuals.get(cid)
            if annual is None or scheduled.is_complete:
                continue
            if any(
                match.status != SCHEDULE_PENDING or match.match_date <= today
                for match in scheduled.matches.values()
            ):
                continue
            exempt = self._with_koshien_exemption(cid, annual)
            # 免除がなくても、甲子園の出場校の試合を甲子園の間に組んであれば組み直す
            clashes = scheduled.respect_holds and any(
                match.match_date <= self.school_holds.get(school, "")
                for match in scheduled.matches.values()
                for school in scheduled._schools((match.team1_id, match.team2_id))
            )
            if exempt is annual and not clashes:
                continue
            # 組んであった最初の試合の日を学校の予定から外してから作り直す
            for match in scheduled.matches.values():
                for school in scheduled._schools((match.team1_id, match.team2_id)):
                    self.school_days.get(school, set()).discard(match.match_date)
            del self.competitions[cid]
            self._activate_competition(cid, exempt, activation_date=today)

    # ---- 連合チーム（game_definition.md §3.8） ----

    def _union_planner(self):
        resolver = getattr(self.engine, "main_match_resolver", None)
        provider = getattr(resolver, "member_provider", None)
        return provider if hasattr(provider, "plan_unions") else None

    def _with_unions(
        self, competition_id: str, annual: AnnualCompetitionInput,
    ) -> AnnualCompetitionInput:
        """部員の足りない学校の連合チームを組み、代表校以外と出ない学校を出場校から外す。
        予選の組をチーム数から組む大会（東京の秋）は、外したあとのチーム数で組み直す。
        部員の名簿がまだつくれない大会は、そのままつくって4月1日に組み直す。"""
        planner = self._union_planner()
        if planner is None:
            return annual
        from game_core.joint_teams import apply_to_annual

        plan = planner.plan_unions(competition_id, annual)
        if plan is None:
            self.union_pending.add(competition_id)
            self.union_plans.pop(competition_id, None)
            return annual
        self.union_pending.discard(competition_id)
        if plan.teams or plan.absent:
            self.union_plans[competition_id] = plan
        else:
            self.union_plans.pop(competition_id, None)
        annual = apply_to_annual(annual, plan)
        arrange = getattr(self.structural_factory, "arrange_groups", None)
        return arrange(annual) if arrange is not None and plan.removed() else annual

    def _team_members(self, competition_id: str, annual: AnnualCompetitionInput) -> dict:
        """この大会の連合チーム：代表校 → 構成校（連合を組んだ大会と、そこから進んだ大会）。"""
        planner = self._union_planner()
        if planner is None:
            return {}
        out = {}
        for school_id in annual.entrant_school_ids:
            team = planner.union_for(competition_id, school_id)
            if team is not None:
                out[school_id] = team.schools
        return out

    def rebuild_pending_unions(self, today: str) -> list[str]:
        """名簿ができたら（4月1日）、連合を組まずにつくってあった大会を組み直す。
        まだ試合をしていない大会だけ。組み直した大会を返す。"""
        rebuilt = []
        for cid in sorted(self.union_pending):
            scheduled = self.competitions.get(cid)
            annual = self.activated_annuals.get(cid)
            if scheduled is None or annual is None or scheduled.is_complete:
                continue
            if any(match.status != SCHEDULE_PENDING or match.match_date < today
                   for match in scheduled.matches.values()):
                continue
            for match in scheduled.matches.values():
                for school in scheduled._schools((match.team1_id, match.team2_id)):
                    self.school_days.get(school, set()).discard(match.match_date)
            del self.competitions[cid]
            self._activate_competition(cid, annual, activation_date="")
            rebuilt.append(cid)
        return rebuilt

    # ---- 成績シード（game_definition.md §8「夏の地方大会のシード」「秋季・春季の県大会のシード」） ----

    def _seed_prefecture(self, competition_id: str) -> str:
        """大会の都道府県。北海道・東京の秋季大会のように地区の大会でも1都道府県なら、その都道府県。"""
        competition = self.repo.competition(competition_id)
        if competition.get("prefecture_code"):
            return competition["prefecture_code"]
        region = competition.get("region_id", "")
        prefectures = {
            row["prefecture_code"]
            for row in self._read_csv(self.repo.data_dir, "prefecture_region_memberships.csv")
            if row.get("region_id") == region
            and row.get("season_segment") == competition.get("season_segment")
        }
        return next(iter(prefectures)) if len(prefectures) == 1 else ""

    def _seed_rankings(self, competition_id: str) -> dict | None:
        """シードを選ぶ元の大会の順位（大会の種類 → 順位の並び）。
        当年の元の大会がまだ終わっていなければ None。前年の秋の結果がなければ使わない。
        同じ種類の大会が2つある都道府県（北・南北海道、東・西東京の夏）は2つを合わせる。"""
        rules = game_seed_rules(self.repo, competition_id)
        prefecture = self._seed_prefecture(competition_id)
        rankings: dict[str, tuple[str, ...]] = {}
        for kind, offset in seed_sources(rules):
            if offset < 0:
                ranking = self.prior_autumn_rankings.get(prefecture)
                if ranking and getattr(self, "prior_autumn_fill", False):
                    ranking = fill_by_lot(
                        ranking,
                        (sid for sid, row in self.repo.schools.items()
                         if row.get("prefecture_code") == prefecture),
                        base_seed=self.rng_seed,
                        namespace=f"initial_autumn_ranking:{self.year}:{prefecture}",
                    )
                if ranking:
                    rankings[kind] = tuple(ranking)
                continue
            sources = [
                cid for cid in self.annual_templates
                if cid != competition_id
                and self.repo.competition(cid).get("competition_type") == kind
                and self._seed_prefecture(cid) == prefecture
            ]
            found = []
            for cid in sorted(sources):
                scheduled = self.competitions.get(cid)
                if scheduled is None or not scheduled.is_complete:
                    return None
                outcome = scheduled.to_competition_run().outcome
                ranking = tuple(outcome.final_ranking_school_ids if outcome else ())
                # 選抜に出て県大会を免除された学校は、優勝校の次の順位として扱う（ゲームの仮の決まり）
                found.append((*ranking[:1], *self._exempt_by_invitational(cid), *ranking[1:]))
            if found:
                rankings[kind] = found[0] if len(found) == 1 else tuple(merge_rankings(found))
        return rankings

    def _with_result_seeds(
        self, competition_id: str, annual: AnnualCompetitionInput, *, refresh: bool = False,
    ) -> AnnualCompetitionInput:
        """前の大会の結果から、その年のシード校を選ぶ（夏：春季県大会と前年の秋季県大会、
        秋：夏の地方大会、春：前年の秋季県大会）。元の大会が終わっていなければシードなしで
        つくり、終わったら組み直す（seed_pending）。支部・地区予選のある大会は、予選が終わって
        本大会を組むときに選ぶ（元の大会の順位だけここで入れる）。
        連合チームは代表校の枠でシードになる（前の大会に連合で出た代表校も同じ）。"""
        rules = game_seed_rules(self.repo, competition_id)
        if not rules or annual.main_bracket_slots:
            return annual
        if annual.main_seed_school_ids and not refresh:
            return annual  # 入力で決めてあるシード
        rankings = self._seed_rankings(competition_id)
        if rankings is None:
            self.seed_pending.add(competition_id)
            rankings = {}
        else:
            self.seed_pending.discard(competition_id)
        annual = deepcopy(annual)
        if chooses_after_prelim(self.repo, competition_id, rules):
            annual.main_seed_after_prelim = True
            annual.main_seed_rankings = {kind: list(ids) for kind, ids in rankings.items()}
            return annual
        if competition_id in self.seed_pending:
            return annual
        annual.main_seed_school_ids = choose_seeds(
            rules, rankings, annual.entrant_school_ids,
            base_seed=annual.rng_seed, namespace=competition_id,
        )
        return annual

    def rebuild_pending_seeds(self, today: str) -> list[str]:
        """シードを選ぶ元の大会が終わったら、まだ試合をしていない大会をシードつきで組み直す。
        予選のある大会は、本大会をまだ組んでいなければ元の大会の順位を入れる。組み直した大会を返す。"""
        rebuilt = []
        for cid in sorted(self.seed_pending):
            scheduled = self.competitions.get(cid)
            annual = self.activated_annuals.get(cid)
            if scheduled is None or annual is None or scheduled.is_complete:
                self.seed_pending.discard(cid)
                continue
            rankings = self._seed_rankings(cid)
            if rankings is None:
                continue
            runtime = scheduled.runtime
            if getattr(getattr(runtime, "annual", None), "main_seed_after_prelim", False):
                self.seed_pending.discard(cid)
                if getattr(runtime, "main_runtime", None) is None:
                    runtime.annual.main_seed_rankings = {
                        kind: list(ids) for kind, ids in rankings.items()
                    }
                else:
                    self.history.append({
                        "action": "seed_source_late", "competition_id": cid, "date": today,
                    })
                continue
            if any(match.status != SCHEDULE_PENDING or match.match_date <= today
                   for match in scheduled.matches.values()):
                # 元の大会が大会の始まりまでに終わらなかった：シードなしのまま
                self.seed_pending.discard(cid)
                self.history.append({
                    "action": "seed_source_late",
                    "competition_id": cid,
                    "date": today,
                })
                continue
            for match in scheduled.matches.values():
                for school in scheduled._schools((match.team1_id, match.team2_id)):
                    self.school_days.get(school, set()).discard(match.match_date)
            del self.competitions[cid]
            self._activate_competition(cid, annual, activation_date="")
            rebuilt.append(cid)
        return rebuilt

    # ---- 地区大会の組み合わせ（game_definition.md §8「地区大会の開催県と組み合わせ」） ----

    def regional_entrant_classes(
        self, competition_id: str, entrants: Sequence[str],
    ) -> tuple[dict[str, set[str]], dict[str, str]]:
        """地区大会の出場校の種類（県大会の順位・開催県・選抜の推薦校）と都道府県。"""
        rankings: dict[str, list[str]] = {}
        invited: set[str] = set()
        shared: list[str] = []
        for rule in self.regional_feeder_rules.get(competition_id, []):
            if rule.get("selector") == ONE_PER_PREFECTURE:
                shared = self._invited_from_region(rule)
                continue
            if rule.get("source_type") == "national_invitational_participants":
                invited |= set(self.prior_invitational_entrant_ids)
                source = self.competitions.get(rule.get("source_competition_id", ""))
                if source is not None and source.is_complete:
                    invited |= set(source.to_competition_run().entrant_school_ids)
                continue
            source = self.competitions.get(rule.get("source_competition_id", ""))
            if source is None or not source.is_complete:
                continue
            outcome = source.to_competition_run().outcome
            pcode = rule.get("source_prefecture_code", "")
            if outcome and pcode:
                rankings.setdefault(pcode, list(outcome.final_ranking_school_ids))
        prefecture_of = {
            school_id: self.repo.schools.get(school_id, {}).get("prefecture_code", "")
            for school_id in entrants
        }
        # 県の枠の1つで出る選抜の出場校は、県大会の優勝校の次（県2位）として抽選する
        for school_id in shared:
            rankings.setdefault(prefecture_of.get(school_id, ""), []).insert(1, school_id)
        classes = entrant_classes(
            entrants, prefecture_of, rankings,
            host=self.regional_hosts.get(competition_id, ""),
            invited=invited & set(entrants),
        )
        return classes, prefecture_of

    def _with_regional_draw(
        self, competition_id: str, annual: AnnualCompetitionInput,
    ) -> AnnualCompetitionInput:
        """地区大会の組み合わせを決まり（regional_draw_rules.csv）どおりに抽選する。"""
        row = self.regional_draw_rules.get(competition_id)
        if not row or annual.main_bracket_slots or len(annual.entrant_school_ids) < 2:
            return annual
        entrants = list(dict.fromkeys(annual.entrant_school_ids))
        classes, prefecture_of = self.regional_entrant_classes(competition_id, entrants)
        slots, relaxed = draw_slots(
            entrants, classes, prefecture_of, DrawRule.from_row(row),
            base_seed=annual.rng_seed, namespace=competition_id,
        )
        annual = deepcopy(annual)
        annual.main_bracket_slots = slots
        self.history.append({
            "action": "regional_draw",
            "competition_id": competition_id,
            "host_prefecture_code": self.regional_hosts.get(competition_id, ""),
            "relaxed": relaxed,
        })
        return annual

    def _activate_competition(
        self,
        competition_id: str,
        annual: AnnualCompetitionInput,
        *,
        activation_date: str,
    ) -> bool:
        from game_core.joint_teams import without_schools

        annual = without_schools(annual, set(self._exempt_by_invitational(competition_id)))
        base_annual = deepcopy(annual)
        annual = self._with_koshien_exemption(competition_id, annual)
        annual = self._with_result_seeds(competition_id, annual)
        seeded = annual
        annual = self._with_unions(competition_id, annual)
        if annual is not seeded and seeded.main_seed_school_ids:
            # 連合の代表校でなくなった・出ない学校の代わりに、次の順位の学校を繰り上げる
            annual = self._with_result_seeds(competition_id, annual, refresh=True)
        annual = self._with_regional_draw(competition_id, annual)
        self._refresh_koshien_holds()
        scheduled = (
            self.engine
            .prepare_scheduled_competition_runtime(
                annual,
                self.calendar_rows[
                    competition_id
                ],
                stage_date_lists=(
                    self.stage_date_lists.get(
                        competition_id
                    )
                ),
                school_days=self.school_days,
                school_holds=self.school_holds,
                team_members=self._team_members(competition_id, annual),
            )
        )
        next_date = scheduled.next_scheduled_date()
        if (
            activation_date
            and next_date
            and next_date <= activation_date
        ):
            self.status_by_competition[
                competition_id
            ] = DEPENDENCY_BLOCKED_DATE
            self.history.append({
                "action": "block_activation",
                "competition_id": competition_id,
                "activation_date": activation_date,
                "first_scheduled_date": next_date,
                "reason": "source completes too late",
            })
            return False

        self.competitions[
            competition_id
        ] = scheduled
        self.activated_annuals[competition_id] = base_annual
        self.status_by_competition[
            competition_id
        ] = (
            DEPENDENCY_COMPLETED
            if scheduled.is_complete
            else DEPENDENCY_ACTIVE
        )
        if self.repo.competition(competition_id).get("competition_type") == KOSHIEN_TYPE:
            self._refresh_koshien_holds()
            self._rebuild_for_koshien(activation_date or self.current_date.isoformat())
        self.activated_on[
            competition_id
        ] = activation_date
        self.history.append({
            "action": "activate_competition",
            "competition_id": competition_id,
            "activation_date": activation_date,
            "direct_main_entry_school_ids": list(
                annual.direct_main_entry_school_ids
            ),
            "seed_event_bypass_school_ids": list(
                annual.seed_event_bypass_school_ids
            ),
            "main_seed_school_ids": list(annual.main_seed_school_ids),
        })
        return True

    def _competition_completion_date(
        self,
        competition_id: str,
    ) -> str:
        scheduled = self.competitions[
            competition_id
        ]
        # Dependency results must not be released earlier than the official
        # competition calendar's last game date. A generic wave scheduler can
        # finish an internal bracket earlier when the calendar has multiple
        # dates within one round, but the real champion is not available to a
        # downstream tournament until the source event's final date.
        if scheduled.calendar_dates:
            return max(scheduled.calendar_dates)
        values = [
            match.completed_on
            for match in scheduled.matches.values()
            if match.completed_on
        ]
        return max(values) if values else ""

    def _resolve_rule(
        self,
        rule: Mapping[str, str],
    ) -> LiveAccessDependencyResolution:
        source_id = rule[
            "source_competition_id_2026"
        ]
        scheduled = self.competitions.get(
            source_id
        )
        selector = rule.get(
            "source_result_selector",
            "",
        )
        participant_selector = selector in {
            "participant_from_destination_prefecture",
            "participants_from_destination_prefecture",
        }
        if (
            scheduled is None
            or (
                not scheduled.is_complete
                and not participant_selector
            )
        ):
            return LiveAccessDependencyResolution(
                access_rule_id=rule[
                    "access_rule_id"
                ],
                destination_competition_id=rule[
                    "destination_competition_id"
                ],
                source_competition_id=source_id,
                source_result_selector=rule.get(
                    "source_result_selector",
                    "",
                ),
                action_type=rule.get(
                    "action_type",
                    "",
                ),
                resolved_school_ids=(),
                expected_count=int(
                    rule.get("observed_2026_count")
                    or rule.get("quota")
                    or 0
                ),
                status="WAITING",
                notes="source competition not complete",
            )

        run = (
            scheduled.to_competition_run()
            if scheduled.is_complete
            else None
        )
        selector = rule.get(
            "source_result_selector",
            "",
        )
        ids: list[str]
        if selector == "winner":
            ids = (
                [run.outcome.champion_school_id]
                if run.outcome
                and run.outcome.champion_school_id
                else []
            )
        elif selector in {
            "participant_from_destination_prefecture",
            "participants_from_destination_prefecture",
        }:
            pcode = rule.get(
                "destination_prefecture_code",
                "",
            )
            ids = [
                school_id
                for school_id
                in (
                    run.entrant_school_ids
                    if run is not None
                    else self.annual_templates[
                        source_id
                    ].entrant_school_ids
                )
                if self.repo.schools.get(
                    school_id,
                    {},
                ).get("prefecture_code")
                == pcode
            ]
        else:
            return LiveAccessDependencyResolution(
                access_rule_id=rule[
                    "access_rule_id"
                ],
                destination_competition_id=rule[
                    "destination_competition_id"
                ],
                source_competition_id=source_id,
                source_result_selector=selector,
                action_type=rule.get(
                    "action_type",
                    "",
                ),
                resolved_school_ids=(),
                expected_count=int(
                    rule.get("observed_2026_count")
                    or rule.get("quota")
                    or 0
                ),
                status="UNSUPPORTED",
                notes=(
                    "Stage 13E-3D-1 supports winner "
                    "and destination-prefecture "
                    "participant selectors"
                ),
            )

        ids = list(dict.fromkeys(ids))
        expected = int(
            rule.get("observed_2026_count")
            or rule.get("quota")
            or 0
        )
        # observed_2026_count records the actual 2026 field, not a
        # fixed quota imposed on simulated entrants.  For all_matches
        # selectors, every qualifying source entrant receives the access
        # benefit; its count naturally varies with the simulation seed.
        variable_count = (
            rule.get("quota_mode") == "all_matches"
        )
        if variable_count:
            expected = len(ids)
        status = (
            "PASS"
            if variable_count
            or not expected
            or len(ids) == expected
            else "FAIL"
        )
        return LiveAccessDependencyResolution(
            access_rule_id=rule[
                "access_rule_id"
            ],
            destination_competition_id=rule[
                "destination_competition_id"
            ],
            source_competition_id=source_id,
            source_result_selector=selector,
            action_type=rule.get(
                "action_type",
                "",
            ),
            resolved_school_ids=tuple(ids),
            expected_count=expected,
            status=status,
            notes="",
        )

    def _build_access_destination_annual(
        self,
        competition_id: str,
    ) -> tuple[
        AnnualCompetitionInput | None,
        list[LiveAccessDependencyResolution],
    ]:
        rules = self.dependency_rules.get(
            competition_id,
            [],
        )
        resolutions = [
            self._resolve_rule(rule)
            for rule in rules
        ]
        if any(
            row.status != "PASS"
            for row in resolutions
        ):
            return None, resolutions

        annual = deepcopy(
            self.annual_templates[
                competition_id
            ]
        )
        entrants = list(
            dict.fromkeys(
                annual.entrant_school_ids
            )
        )
        direct = list(
            dict.fromkeys(
                annual.direct_main_entry_school_ids
            )
        )
        bypass = list(
            dict.fromkeys(
                annual.seed_event_bypass_school_ids
            )
        )

        rule_by_id = {
            rule["access_rule_id"]: rule
            for rule in rules
        }
        for resolution in resolutions:
            rule = rule_by_id[
                resolution.access_rule_id
            ]
            ids = list(
                resolution.resolved_school_ids
            )
            for school_id in ids:
                if school_id not in entrants:
                    entrants.append(school_id)
            if rule.get("grants_main_entry") == "yes":
                direct.extend(ids)
            elif (
                rule.get("action_type")
                == "bypass_branch_seed_event_assign_seed"
            ):
                bypass.extend(ids)
            else:
                return None, [
                    LiveAccessDependencyResolution(
                        access_rule_id=(
                            resolution.access_rule_id
                        ),
                        destination_competition_id=(
                            competition_id
                        ),
                        source_competition_id=(
                            resolution.source_competition_id
                        ),
                        source_result_selector=(
                            resolution.source_result_selector
                        ),
                        action_type=rule.get(
                            "action_type",
                            "",
                        ),
                        resolved_school_ids=(
                            resolution.resolved_school_ids
                        ),
                        expected_count=(
                            resolution.expected_count
                        ),
                        status="UNSUPPORTED",
                        notes=(
                            "unsupported live access action"
                        ),
                    )
                ]

        direct = list(dict.fromkeys(direct))
        bypass = list(dict.fromkeys(bypass))
        if (
            self.annual_build_strategies.get(
                competition_id
            )
            == "deferred_structural"
        ):
            if self.structural_factory is None:
                raise ValueError(
                    f"{competition_id}: deferred structural "
                    "template requires structural_factory"
                )
            annual = (
                self.structural_factory
                .build_prefectural(
                    competition_id,
                    self.year,
                    direct_main_entry_school_ids=direct,
                    seed_event_bypass_school_ids=bypass,
                    rng_seed=annual.rng_seed,
                )
            )
            return annual, resolutions

        annual.entrant_school_ids = list(
            dict.fromkeys(entrants)
        )
        annual.direct_main_entry_school_ids = direct
        annual.seed_event_bypass_school_ids = bypass
        return annual, resolutions

    def _resolve_qualification_rule(
        self,
        rule: Mapping[str, str],
    ) -> LiveQualificationDependencyResolution:
        source_id = rule["source_competition_id"]
        scheduled = self.competitions.get(source_id)
        ids: list[str] = []
        notes = ""
        if scheduled is None or not scheduled.is_complete:
            notes = "source competition not complete"
        elif rule.get("source_result") == "winner":
            run = scheduled.to_competition_run()
            if run.outcome and run.outcome.champion_school_id:
                ids = [run.outcome.champion_school_id]
        else:
            notes = (
                "unsupported qualification source_result="
                f"{rule.get('source_result', '')}"
            )

        expected = int(rule.get("quota") or 0)
        status = (
            "PASS"
            if len(ids) == expected and not notes
            else "BLOCKED"
        )
        return LiveQualificationDependencyResolution(
            rule_id=rule["rule_id"],
            source_competition_id=source_id,
            destination_competition_id=rule[
                "destination_competition_id"
            ],
            source_result=rule.get("source_result", ""),
            resolved_school_ids=tuple(ids),
            expected_count=expected,
            status=status,
            notes=notes,
        )

    def _build_qualification_destination_annual(
        self,
        competition_id: str,
    ) -> tuple[
        AnnualCompetitionInput | None,
        list[LiveQualificationDependencyResolution],
    ]:
        resolutions = [
            self._resolve_qualification_rule(rule)
            for rule in self.qualification_rules.get(
                competition_id,
                [],
            )
        ]
        if any(
            row.status != "PASS"
            for row in resolutions
        ):
            return None, resolutions

        entrants = list(dict.fromkeys(
            school_id
            for row in resolutions
            for school_id in row.resolved_school_ids
        ))
        expected = self._expected_team_count(competition_id)
        if expected and len(entrants) != expected:
            return None, [
                LiveQualificationDependencyResolution(
                    rule_id=row.rule_id,
                    source_competition_id=(
                        row.source_competition_id
                    ),
                    destination_competition_id=(
                        row.destination_competition_id
                    ),
                    source_result=row.source_result,
                    resolved_school_ids=(
                        row.resolved_school_ids
                    ),
                    expected_count=row.expected_count,
                    status="BLOCKED",
                    notes=(
                        "destination entrant total "
                        f"{len(entrants)} != expected "
                        f"{expected}"
                    ),
                )
                for row in resolutions
            ]

        annual = deepcopy(
            self.annual_templates[competition_id]
        )
        annual.entrant_school_ids = entrants
        annual.direct_main_entry_school_ids = []
        annual.seed_event_bypass_school_ids = []
        return annual, resolutions

    def _resolve_regional_feeder_destination(
        self,
        competition_id: str,
    ) -> tuple[
        list[str],
        list[LiveRegionalFeederDependencyResolution],
        list[LiveRegionalPlayoffDependencyResolution],
    ]:
        shared: set[str] = set()
        selected: list[str] = []
        selected_set: set[str] = set()
        candidate_by_rule: dict[str, str] = {}
        resolutions: list[
            LiveRegionalFeederDependencyResolution
        ] = []

        for rule in self.regional_feeder_rules.get(
            competition_id,
            [],
        ):
            quota = int(rule.get("quota") or 0)
            source_id = rule.get(
                "source_competition_id",
                "",
            )
            source_type = rule.get(
                "source_type",
                "",
            )
            selector = rule.get("selector", "")
            ids: list[str] = []
            notes = ""
            up_to_quota = False

            scheduled = self.competitions.get(source_id)
            prior_year_source = is_previous_school_year_source(
                self.repo.competitions,
                source_id,
                competition_id,
            )
            if (
                prior_year_source
                and source_type == INVITED_SOURCE
                and selector in {"participants_from_region", ONE_PER_PREFECTURE}
            ):
                ids = self._invited_from_region(rule)
                if selector == ONE_PER_PREFECTURE:
                    # 選抜の出場校がいない県は、2校とも県大会から出る（全体の校数は変わらない）
                    shared.update(ids)
                    quota = len(ids)
                up_to_quota = True
                notes = (
                    "prior school year invitational "
                    "entrants filtered by regional membership"
                )
            elif scheduled is None or not scheduled.is_complete:
                notes = "source competition not complete"
            elif (
                source_type
                == "national_invitational_participants"
                and selector
                == "participants_from_region"
            ):
                region = rule.get(
                    "source_region_filter",
                    "",
                )
                pref_codes = (
                    self._region_prefecture_codes(
                        region
                    )
                )
                run = scheduled.to_competition_run()
                ids = [
                    school_id
                    for school_id
                    in run.entrant_school_ids
                    if self.repo.schools.get(
                        school_id,
                        {},
                    ).get("prefecture_code")
                    in pref_codes
                ][:quota]
                up_to_quota = True
                notes = (
                    "completed invitational entrants "
                    "filtered by regional membership"
                )
            elif selector == "rank_range":
                # 県の枠を選抜の出場校に渡した分、県大会から出る校数を減らす（四国）
                quota -= sum(
                    self.repo.schools[school_id].get("prefecture_code")
                    == rule.get("source_prefecture_code")
                    for school_id in shared
                )
                run = scheduled.to_competition_run()
                if run.outcome is None:
                    notes = "source outcome missing"
                else:
                    ranking = list(
                        run.outcome.final_ranking_school_ids
                    )
                    lo = max(
                        int(rule.get("rank_from") or 1),
                        1,
                    )
                    hi = max(
                        int(rule.get("rank_to") or lo),
                        lo,
                    )
                    if (
                        rule.get("fill_to_quota")
                        == "yes"
                    ):
                        pool = ranking[lo - 1:]
                    else:
                        pool = ranking[lo - 1:hi]
                    if (
                        rule.get(
                            "exclude_already_selected"
                        )
                        == "yes"
                    ):
                        pool = [
                            school_id
                            for school_id in pool
                            if school_id
                            not in selected_set
                        ]
                    ids = pool[:quota]
            else:
                notes = (
                    "unsupported feeder source/selector: "
                    f"{source_type}/{selector}"
                )

            mode = rule.get(
                "qualification_mode",
                "direct",
            )
            # 選抜の出場校は選考の結果で地区ごとの校数が変わるので、
            # 枠より少なくてもよい（その分、大会の出場校が少なくなる）
            status = (
                "PASS"
                if len(ids) == quota
                or (up_to_quota and len(ids) < quota)
                else "BLOCKED"
            )
            if status == "PASS":
                if mode == "direct":
                    for school_id in ids:
                        if school_id not in selected_set:
                            selected.append(school_id)
                            selected_set.add(school_id)
                elif mode == "playoff_candidate":
                    if len(ids) == 1:
                        candidate_by_rule[
                            rule["feeder_rule_id"]
                        ] = ids[0]
                    else:
                        status = "BLOCKED"
                        notes = (
                            "playoff candidate rule must "
                            "resolve exactly one school"
                        )
                else:
                    status = "BLOCKED"
                    notes = (
                        "unsupported qualification_mode="
                        f"{mode}"
                    )

            resolutions.append(
                LiveRegionalFeederDependencyResolution(
                    feeder_rule_id=rule[
                        "feeder_rule_id"
                    ],
                    destination_competition_id=(
                        competition_id
                    ),
                    source_competition_id=source_id,
                    source_prefecture_code=rule.get(
                        "source_prefecture_code",
                        "",
                    ),
                    selector=selector,
                    qualification_mode=mode,
                    resolved_school_ids=tuple(ids),
                    expected_count=quota,
                    status=status,
                    notes=notes,
                )
            )

        playoff_resolutions: list[
            LiveRegionalPlayoffDependencyResolution
        ] = []
        for playoff in self.regional_playoffs.get(
            competition_id,
            [],
        ):
            a = candidate_by_rule.get(
                playoff["candidate_rule_id_a"],
                "",
            )
            b = candidate_by_rule.get(
                playoff["candidate_rule_id_b"],
                "",
            )
            if a and b:
                winner = shuffled(
                    [a, b],
                    self.rng_seed,
                    (
                        "regional_playoff:"
                        f"{playoff['playoff_id']}:"
                        f"{a}:{b}"
                    ),
                )[0]
                if winner not in selected_set:
                    selected.append(winner)
                    selected_set.add(winner)
                status = "PASS"
                notes = (
                    "deterministic structural playoff; "
                    "official annual result may override"
                )
            else:
                winner = ""
                status = "BLOCKED"
                notes = "playoff candidate missing"
            playoff_resolutions.append(
                LiveRegionalPlayoffDependencyResolution(
                    playoff_id=playoff[
                        "playoff_id"
                    ],
                    destination_competition_id=(
                        competition_id
                    ),
                    candidate_school_id_a=a,
                    candidate_school_id_b=b,
                    winner_school_id=winner,
                    status=status,
                    notes=notes,
                )
            )

        return (
            selected,
            resolutions,
            playoff_resolutions,
        )

    def _build_regional_destination_annual(
        self,
        competition_id: str,
    ) -> tuple[
        AnnualCompetitionInput | None,
        list[LiveRegionalFeederDependencyResolution],
        list[LiveRegionalPlayoffDependencyResolution],
    ]:
        (
            entrants,
            resolutions,
            playoff_resolutions,
        ) = self._resolve_regional_feeder_destination(
            competition_id
        )
        expected = int(
            self.repo.competition(
                competition_id
            ).get("team_count") or 0
        )
        if expected:
            # 選抜の出場校が枠より少ない地区は、その分だけ出場校が少ない
            expected -= sum(
                row.expected_count - len(row.resolved_school_ids)
                for row in resolutions
                if row.status == "PASS"
            )
        valid = (
            all(
                row.status == "PASS"
                for row in resolutions
            )
            and all(
                row.status == "PASS"
                for row in playoff_resolutions
            )
            and (
                not expected
                or len(entrants) == expected
            )
        )
        if not valid:
            return (
                None,
                resolutions,
                playoff_resolutions,
            )

        annual = deepcopy(
            self.annual_templates[competition_id]
        )
        annual.entrant_school_ids = list(entrants)
        annual.direct_main_entry_school_ids = []
        annual.seed_event_bypass_school_ids = []
        return (
            annual,
            resolutions,
            playoff_resolutions,
        )

    def _build_selection_destination_annual(
        self,
        competition_id: str,
    ) -> AnnualCompetitionInput:
        rankings = {
            region: list(
                self.competitions[source]
                .to_competition_run()
                .outcome.final_ranking_school_ids
            )
            for region, source in self._selection_sources(
                competition_id
            ).items()
        }
        jingu_champion = rankings.pop(JINGU)[0]
        jingu_region = self._autumn_region_of(jingu_champion)
        sources = self._selection_sources(competition_id)
        # 21世紀枠：地区 → 秋の県大会の順位。学校 → 強さを見る大会
        prefectural: dict[str, list[list[str]]] = {}
        prefectural_sources: dict[str, str] = {}
        for key in [k for k in rankings if k.startswith(PREFECTURAL)]:
            ranking = rankings.pop(key)
            prefectural.setdefault(
                self._autumn_region_of(ranking[0]), []
            ).append(ranking)
            prefectural_sources.update(
                dict.fromkeys(ranking, sources[key])
            )
        # 東京・北海道は秋季地区大会が都道府県の大会を兼ねる
        for region, ranking in rankings.items():
            if region not in prefectural:
                prefectural[region] = [ranking]
                prefectural_sources.update(
                    dict.fromkeys(ranking, sources[region])
                )
        century = self._selection_config()["century"]
        annual = deepcopy(
            self.annual_templates[competition_id]
        )
        basis: dict[str, str] = {}
        last_years = self.last_koshien_years()
        annual.entrant_school_ids = select_invitational(
            self.selection_rules[competition_id],
            rankings,
            jingu_region=jingu_region,
            prefectural_rankings=prefectural,
            public_school_ids=self._public_school_ids(century),
            strength_of=self._autumn_strength_of(prefectural_sources),
            century_config=century,
            rng_seed=annual.rng_seed,
            basis=basis,
            last_koshien_year=last_years,
            year=self.year,
            commemorative=self._commemorative_invitational(competition_id),
        )
        self.history.append({
            "action": "select_invitational",
            "competition_id": competition_id,
            "jingu_champion_school_id": jingu_champion,
            "jingu_region_id": jingu_region,
            "entrant_school_ids": list(
                annual.entrant_school_ids
            ),
            # 学校 → 選ばれた枠（jingu 神宮枠・century 21世紀枠）
            "selection_basis": basis,
        })
        return annual

    def _build_destination_annual(
        self,
        competition_id: str,
    ) -> tuple[
        AnnualCompetitionInput | None,
        list[object],
        list[LiveRegionalPlayoffDependencyResolution],
    ]:
        if self.dependency_rules.get(
            competition_id
        ):
            annual, resolutions = (
                self._build_access_destination_annual(
                    competition_id
                )
            )
            return annual, list(resolutions), []
        if self.qualification_rules.get(
            competition_id
        ):
            annual, resolutions = (
                self._build_qualification_destination_annual(
                    competition_id
                )
            )
            return annual, list(resolutions), []
        if self.regional_feeder_rules.get(
            competition_id
        ):
            return (
                self._build_regional_destination_annual(
                    competition_id
                )
            )
        if self.selection_rules.get(competition_id):
            return (
                self._build_selection_destination_annual(
                    competition_id
                ),
                [],
                [],
            )
        return (
            deepcopy(
                self.annual_templates[
                    competition_id
                ]
            ),
            [],
            [],
        )

    def _activate_ready_destinations(
        self,
        *,
        activation_date: str,
    ) -> None:
        progress = True
        while progress:
            progress = False
            for cid in sorted(
                self.annual_templates
            ):
                if (
                    self.status_by_competition.get(
                        cid
                    )
                    != DEPENDENCY_WAITING
                ):
                    continue
                source_ids = set(
                    self._source_ids_for_destination(
                        cid
                    )
                )
                participant_sources = {
                    rule["source_competition_id_2026"]
                    for rule in self.dependency_rules.get(
                        cid, []
                    )
                    if rule.get("source_result_selector") in {
                        "participant_from_destination_prefecture",
                        "participants_from_destination_prefecture",
                    }
                }
                if not all(
                    source in self.competitions
                    and (
                        source in participant_sources
                        or (
                            self.competitions[source].is_complete
                            and (
                                not self._competition_completion_date(source)
                                or activation_date >= self._competition_completion_date(source)
                            )
                        )
                    )
                    for source in source_ids
                ):
                    continue

                (
                    annual,
                    resolutions,
                    playoff_resolutions,
                ) = self._build_destination_annual(
                    cid
                )
                if self.dependency_rules.get(cid):
                    self.resolutions.extend(
                        resolution
                        for resolution in resolutions
                        if isinstance(
                            resolution,
                            LiveAccessDependencyResolution,
                        )
                    )
                elif self.qualification_rules.get(cid):
                    self.qualification_resolutions.extend(
                        resolution
                        for resolution in resolutions
                        if isinstance(
                            resolution,
                            LiveQualificationDependencyResolution,
                        )
                    )
                elif self.regional_feeder_rules.get(cid):
                    self.regional_feeder_resolutions.extend(
                        resolution
                        for resolution in resolutions
                        if isinstance(
                            resolution,
                            LiveRegionalFeederDependencyResolution,
                        )
                    )
                    self.regional_playoff_resolutions.extend(
                        playoff_resolutions
                    )
                if annual is None:
                    self.status_by_competition[
                        cid
                    ] = DEPENDENCY_BLOCKED
                    progress = True
                    continue

                source_completion_dates = [
                    self._competition_completion_date(
                        source
                    )
                    for source in source_ids
                    if source not in participant_sources
                ]
                source_completion_dates = [
                    value
                    for value in source_completion_dates
                    if value
                ]
                effective_activation = max(
                    [activation_date]
                    + source_completion_dates
                )
                activated = (
                    self._activate_competition(
                        cid,
                        annual,
                        activation_date=(
                            effective_activation
                        ),
                    )
                )
                progress = progress or activated

    def register_ranking_sidecar(
        self, competition_id: str, sidecar
    ) -> None:
        """Opt-in placement event after its group qualification is locked.

        The sidecar is never part of qualification dependencies or normal
        play_today() completion. Explicit annual dates must be supplied.
        """
        scheduled = self.competitions.get(competition_id)
        if scheduled is None:
            raise ValueError("ranking competition has not been activated")
        if sidecar.event.competition_id != competition_id:
            raise ValueError("ranking sidecar competition mismatch")
        scheduled.attach_ranking_sidecar(sidecar)

    def play_today_rankings(
        self,
        winners_by_competition: Mapping[
            str, Mapping[str, Mapping[str, str]]
        ],
    ) -> list[dict]:
        """Resolve explicitly supplied ranking winners; do not touch MAIN."""
        target = self.current_date.isoformat()
        active = {
            cid: scheduled for cid, scheduled in self.competitions.items()
            if any(row["status"] == "pending"
                   for row in scheduled.ranking_matches_for_date(target))
        }
        if set(winners_by_competition) != set(active):
            raise ValueError("ranking winners must cover active competitions")
        rows = []
        for cid, scheduled in sorted(active.items()):
            rows.extend(scheduled.resolve_ranking_date(
                target,
                winners_by_group=winners_by_competition[cid],
            ))
        self.history.append({
            "action": "play_today_rankings",
            "date": target,
            "match_count": len(rows),
        })
        return rows

    def today_matches(self) -> list[dict]:
        target = self.current_date.isoformat()
        rows = [
            {
                **row,
                "competition_id": cid,
            }
            for cid, scheduled
            in self.competitions.items()
            for row in scheduled.matches_for_date(
                target
            )
        ]
        return sorted(
            rows,
            key=lambda row: (
                row["competition_name"],
                row["stage_code"],
                row["round_no"],
                row["match_id"],
            ),
        )

    def play_today(self) -> list[dict]:
        return self._play_current_date(
            action="play_today"
        )

    def _play_current_date(
        self,
        *,
        action: str,
    ) -> list[dict]:
        target = self.current_date.isoformat()
        # 全大会の全試合を毎日辞書に直さない。終わった試合のキーだけを比べ、
        # 辞書に直すのはその日に終わった試合だけ
        before = self._completed_keys()
        for cid, scheduled in sorted(
            self.competitions.items()
        ):
            if scheduled.is_complete:
                self.status_by_competition[
                    cid
                ] = DEPENDENCY_COMPLETED
                continue
            scheduled.play_date(target)
            if self.repo.competition(cid).get("competition_type") == KOSHIEN_TYPE:
                # 甲子園の結果で、秋季大会に試合を入れない日が変わる
                self._refresh_koshien_holds()
            if scheduled.is_complete:
                self.status_by_competition[
                    cid
                ] = DEPENDENCY_COMPLETED

        self._activate_ready_destinations(
            activation_date=target
        )
        if self.seed_pending:
            self.rebuild_pending_seeds(target)
        new_keys = sorted(
            self._completed_keys() - before
        )
        self.history.append({
            "action": action,
            "date": target,
            "match_keys": new_keys,
            "match_count": len(new_keys),
        })
        results = []
        for key in new_keys:
            cid, match_id = key.split(":", 1)
            results.append(
                self.competitions[cid].matches[match_id].public_dict()
            )
        return results

    def _completed_keys(self) -> set[str]:
        """終わった試合のキー（``completed_results`` のキーと同じ）。"""
        return {
            f"{cid}:{match_id}"
            for cid, scheduled in self.competitions.items()
            for match_id, match in scheduled.matches.items()
            if match.status == SCHEDULE_COMPLETED
        }

    def next_day(self) -> dict:
        if self.current_date >= school_year_end(
            self.year
        ):
            raise ValueError(
                "season runtime cannot advance beyond school year"
            )
        results = self.play_today()
        previous = self.current_date
        self.current_date = (
            previous + timedelta(days=1)
        )
        return {
            "from_date": previous.isoformat(),
            "to_date": self.current_date.isoformat(),
            "played_match_count": len(results),
        }

    def advance_to(
        self,
        target: str | date,
    ) -> dict:
        target_date = (
            target
            if isinstance(target, date)
            else date.fromisoformat(
                _iso_date(
                    target,
                    "target_date",
                )
            )
        )
        # 年度が始まる前に開いた年度（年度の重なり）は開いた日から進める。
        if (
            target_date > school_year_end(self.year)
            or target_date < min(
                self.start_date,
                school_year_start(self.year),
            )
        ):
            raise ValueError(
                "target_date must be inside school year"
            )
        if target_date < self.current_date:
            raise ValueError(
                "season runtime cannot move backward"
            )
        days = 0
        played = 0
        while self.current_date < target_date:
            result = self.next_day()
            days += 1
            played += int(
                result["played_match_count"]
            )
        return {
            "current_date": self.current_date.isoformat(),
            "advanced_days": days,
            "played_match_count": played,
        }

    def advance_through(
        self,
        target: str | date,
    ) -> dict:
        result = self.advance_to(target)
        result["played_match_count"] += len(
            self.play_today()
        )
        result["processed_through"] = (
            self.current_date.isoformat()
        )
        return result

    def completed_results(self) -> dict[str, dict]:
        return {
            f"{cid}:{match_id}": row
            for cid, scheduled
            in sorted(self.competitions.items())
            for match_id, row
            in scheduled.completed_results().items()
        }

    def completed_runs(self) -> dict[str, object]:
        return {
            cid: scheduled.to_competition_run()
            for cid, scheduled
            in sorted(self.competitions.items())
            if scheduled.is_complete
        }

    def dependency_state(
        self,
        competition_id: str,
    ) -> dict:
        if competition_id not in self.annual_templates:
            raise KeyError(
                f"unknown competition_id: {competition_id}"
            )
        sources = (
            self._source_ids_for_destination(
                competition_id
            )
        )
        family = (
            "access"
            if self.dependency_rules.get(
                competition_id
            )
            else (
                "qualification"
                if self.qualification_rules.get(
                    competition_id
                )
                else (
                    "regional_feeder"
                    if self.regional_feeder_rules.get(
                        competition_id
                    )
                    else (
                        "selection"
                        if self.selection_rules.get(
                            competition_id
                        )
                        else "root"
                    )
                )
            )
        )
        scheduled = self.competitions.get(
            competition_id
        )
        return {
            "competition_id": competition_id,
            "status": self.status_by_competition[
                competition_id
            ],
            "dependency_family": family,
            "dependency_source_competition_ids": (
                list(dict.fromkeys(sources))
            ),
            "activated_on": self.activated_on.get(
                competition_id,
                "",
            ),
            "is_active": scheduled is not None,
            "is_complete": (
                bool(scheduled and scheduled.is_complete)
            ),
            "calendar_gap_count": (
                scheduled.summary()[
                    "calendar_gap_count"
                ]
                if scheduled is not None
                else 0
            ),
        }

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for status in self.status_by_competition.values():
            counts[status] = (
                counts.get(status, 0) + 1
            )
        return {
            "year": self.year,
            "rng_seed": self.rng_seed,
            "current_date": self.current_date.isoformat(),
            "template_competition_count": len(
                self.annual_templates
            ),
            "active_runtime_count": len(
                self.competitions
            ),
            "completed_runtime_count": sum(
                scheduled.is_complete
                for scheduled
                in self.competitions.values()
            ),
            "status_counts": dict(
                sorted(counts.items())
            ),
            "resolution_count": len(
                self.resolutions
            ),
            "qualification_resolution_count": len(
                self.qualification_resolutions
            ),
            "regional_feeder_resolution_count": len(
                self.regional_feeder_resolutions
            ),
            "regional_playoff_resolution_count": len(
                self.regional_playoff_resolutions
            ),
        }

    def public_snapshot(self) -> dict:
        return {
            "summary": self.summary(),
            "dependencies": {
                cid: self.dependency_state(cid)
                for cid in sorted(
                    self.annual_templates
                )
            },
            "active_competitions": {
                cid: scheduled.public_snapshot()
                for cid, scheduled
                in sorted(self.competitions.items())
            },
            "resolutions": [
                row.to_dict()
                for row in self.resolutions
            ],
            "qualification_resolutions": [
                row.to_dict()
                for row in self.qualification_resolutions
            ],
            "regional_feeder_resolutions": [
                row.to_dict()
                for row in self.regional_feeder_resolutions
            ],
            "regional_playoff_resolutions": [
                row.to_dict()
                for row in self.regional_playoff_resolutions
            ],
        }
