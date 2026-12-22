"""バランスの物差し：新しく始めて指定した日まで進め、試合と選手の指標を出す。

試合の中身を変えるPRと最後の調整で使う集計（CIには入れない。結果のファイルはリポジトリに置かない）。

    python -m phase2_engine.balance_report --seeds 20261022,20261026 --until 2027-08-31

出す指標（年度ごと・シードごと。シードが2つ以上なら平均も）

- §11：地方大会の1チーム1試合の得点・コールドの割合・完封の割合・大差（20点・30点以上）の割合、
  夏の甲子園の初出場の学校の数（割合）・2年続けて出る学校の数
- 先発の平均球数・完投の割合、全試合の本塁打・盗塁・併殺の1試合あたりの数（両チームの合計）
- 個人成績の上位（打率・本塁打・防御率。規定は ``config/stats/player_rankings_v1.json``。
  少ない試合の選手で埋まらないよう、チームの試合数が ``--min-team-games`` 以上の選手だけ）
- 3年の投手の球速の分布、能力ごとのSの人数（7月1日の名簿。7月1日がなければ最後の日）。
- 投手の球種（``pitches``。7月1日の名簿だけで、7月1日まで進めていない年度は出さない）：球種ごとに持っている投手の割合と変化球の数の分布（投げる腕・学年ごと）、
  ストレートの割合の分布（平均・下位10%・上位10%・40%未満と70%超の割合）、一番使う変化球が変化球に占める割合
- 7月1日の県ごとの評判S〜Bの校数と割合、その割合と県の強さの順位相関、ランク別の主力の強さ。
  学年ごとに、主な能力（野手はミート・長打・選球・走力・守備・肩、投手は制球・スタミナ・球威・奪三振）の
  A以上（80以上）を1つ以上・2つ以上持つ人数、3年のSの人数、投手の球速 145・150km/h以上の人数と最速
- 3年の野手の能力の尖り、学校内の能力の相関、3年の投手の型ごとのSの人数、評判ランク別の野手上位8人・エースの平均
- 夏の甲子園のベンチ入りの学年・投打（8月31日。大会ごとに固定したベンチ入りから）と、
  各校の初戦のエースの左投げの割合
- 新規開始の部員の本職の割合・本職のいない学校数と、野手が登板したチーム試合の割合
- 作戦（犠打・スクイズ・エンドラン）の1試合あたりの数と犠打の成功率。試合の要点の作戦の記録
  （``game_core/highlights.py`` の ``T``）と打者の犠打から数え、監督の小技・機動力の傾向
  （低い〜40・中・61〜高い）ごとの1チーム1試合あたりの数も出す
- 場面ごとの作戦の試み（無死一塁・無死二塁・無死一二塁・一死一塁で、送りバント・エンドランを
  試みた打席の割合。全試合と夏の甲子園）。試合の計算の作戦の判断（``_choose_tactic``）を数える
- 大差の場面（``match_simulation_v1`` の ``blowout.thresholds``。勝っている側が手を緩める）：勝っている側の打席の数と
  そのうちの作戦（スクイズ・送りバント・エンドラン）・盗塁の試みの数（0のはず）、休ませた先発と代わった控えの
  1試合あたりの数（交代の理由 ``blowout_rest``。代打・代走・守備固めの数には入れない）と、控えを出したチーム試合の数
- 交代（段階F2）：代打・代走・守備固めの1試合あたりの数（交代の記録の理由から）、代打の打率、
  監督の交代の積極性（低い〜40・中・61〜高い）ごとの1チーム1試合あたりの交代の数
- 打順（段階F3）：先発の1番打者の走力・4番打者のパワーの平均（能力は試合の翌日の名簿の値）、
  1番が先発9人の中で走力の上位2人に入る割合・4番が先発9人の中でパワーが最も高い割合（同じ値は上位に数える）と、
  監督の打順の型（低い〜40・中・61〜高い）ごとの同じ値
- 調子（段階F4）：同じ学校の前の試合（同じ年度）から、先発の顔ぶれ・打順（9人の並び）が変わった割合を、
  監督の調子の重視（低い〜40・中・61〜高い）ごとに
- 投手の配置転換（段階F5）：1チーム1試合あたりの、降りた投手を守備に残した数・守備から投手に戻した数を、
  監督の投手の配置転換（低い〜40・中・61〜高い）ごとに（交代の数には含めない）
- 左右別の打率（打者の左右は名簿から）：同じ側どうし・逆の側、右対右・左対左・両打ち
- 暴投・捕逸・重盗・本盗の1試合あたりの数、1打席・1チーム1試合（9回あたり）の球数（段階H1）
- 度胸（段階G）：投手の度胸の帯（〜44・45〜59・60〜）ごとの、ピンチ・終盤の接戦とそれ以外の被打率
- 守備（段階H2）：失策の1試合あたりの数（地方大会・夏の甲子園）、守備位置ごとの打球・失策の割合、
  守った選手の守備の値の帯（〜44・45〜54・55〜）ごとの単打・失策の割合、本職で守った場合と本職以外で守った場合の割合
- §11 の調整：地方大会の点差（0〜2・3〜5・6〜9・10以上）と延長の割合、夏の甲子園の直前10年の夏の出場回数
  （0・1・2・3回以上。実在の出場とゲームの年度）、夏の甲子園の1試合あたり（両チーム）の本塁打・盗塁・犠打・
  失策・四死球・三振とチーム打率・出塁率、甲子園の先発の球数・完投、甲子園の大会の個人成績の上位、
  同じ打者の対右・対左の打率の差（起用の偏りを除く）
- 部員の人数（4月1日の名簿）：全国の1校あたりの学年ごとの人数、1校の部員数の分布、私立・公立と
  評判の帯（z）ごとの平均、新入部員を最低人数まで増やした学校の数、退部した人数
- 新入生の配分（4月1日の名簿）：新入生数、旧方式の抽選数、全国プールの候補者数と実割当数、獲得校数
- 評判の上位50校（4月1日の年度の評判の更新のあと）：前の年・5年前・始めの年の上位50校から入れ替わった学校の数
- 連合チーム（11月1日の年度の状態）：大会の種類ごとの連合チームの数・構成校の数・出なかった学校の数。
  夏の地方大会で、2021〜2025年に5年続けて単独で出た学校（実際）のうち連合になった数・割合と、
  前の年に夏の連合だった学校（最初の年は実際の2025年の連合）が続けて連合になった割合
- 成績シード（夏の地方大会と春季県大会は8月31日、秋季県大会は12月1日の年度の状態）：大会の種類ごとに、
  シードのある大会の数・シード校の数、シード校どうしが準々決勝より前に当たった数（16校・32校のシードは
  ベスト16・32で当たるので、ブロックを分けた回戦より前に当たった数も）、シード校のベスト8・ベスト4に
  残った割合。シードを入れていない版で比べるときは、同じ決まり（``competition_seed_rules.csv``）で
  選んだはずの学校を数える（``applied``＝0）
- 春季・秋季県大会の出場（12月1日）：都道府県ごとの出場チーム、連合・不参加で外れた学校、夏の地方大会に
  出たのにその大会に単独で出ていない学校と、そのうち連合・不参加でない学校（0のはず）
- 選抜の選考（12月1日）：秋季地区大会の出場校と選抜の出場校の数、そのうち秋季県大会のシード校
  （入れていない版では選んだはずの学校）だった割合。地区ごとの選ばれた学校の秋季地区大会の到達点
  （優勝・準優勝・ベスト4・8…。地区大会に出ていない学校は「外」）
- 地区大会（春は8月31日、秋は12月1日）：地区ごとの開催県・出場校数・都道府県ごとの校数、
  同じ県どうしの初戦・県1位どうしの初戦（``regional_draw_rules.csv`` で当てない地区の数も）・
  1回戦免除の校数・決まりをゆるめた地区の数（``regional_draw.py``）
- 通し（年をまたぐ指標。``balance_power.py``。実際の値は ``historical_data`` から同じ物差しで並べる）：
  評判のランクの差ごとの上のランクの勝率（県大会・地区大会・甲子園）、夏の甲子園の連続出場・出場回数の分布と
  都道府県ごとの出場校の数、都道府県ごとの甲子園の勝率の散らばり、夏・選抜の優勝校の評判のランクと連覇・初優勝、
  先発の1試合の球数の分布、準決勝・決勝でのエースの登板の間隔、7日間の球数の上限に届いた投手の数、
  監督の在任年数・勇退の年齢、甲子園で勝った監督が去ったあとの学校の評判の変化
- 試合前の総合力の高い側が勝つ割合（シミュレーターで行った全試合と総合力の差の帯ごと）。
  学校画面と同じ計算式を試合用の編成に当てる。総合力が同点の試合と引分は件数を別に出す。
  ``--reference-abilities`` に比較元の設定フォルダ（``config/abilities``）を渡すと、
  同じ出場可能な選手・勝敗に対して現行と比較元の設定で編成し、その的中率を比べる。
  比較用の編成は監督の打順の型、調子の加点、DH、実際の先発投手を指定せずに作る。
- 表計算で開ける形（``balance_export.py``。出力先の既定は ``out/``。UTF-8（BOM付き））：
  ``--csv``（1行1指標の metrics.csv と、種・期間・コミット・config の revision・日時の conditions.csv）、
  ``--matches-csv``（1行1試合。``--matches-kinds``・``--matches-years`` で絞れる）、
  ``--schools-csv``（1行＝1校の1年度。名簿・学校の強さ・監督・評判は7月1日、到達点はその年度のシーズンの大会。3月に始まる春季県大会はその年の4月からの年度、選抜は前の年度）、
  ``--compare 前.json 後.json``（試合は進めず、指標ごとの前・後・差・実際を Markdown の表で出す。
  ``--csv`` で compare.csv、``--only`` で区分を絞る）
- ``--ability-table``：打者・守備・投手が全部50の相手に、能力を30・80・95にしたときの三振・四球・打率・長打率・本塁打
  と、新規開始時の名簿を使ったエースの成績（どちらも打席の結果の重みから計算する）
- ``--initial-reputation``：直近3年の夏の代表校の評判分布と、実績の少ない学校の最上位を下回る代表校数（乱数加点前）
- 速さ・容量：年度（4月1日〜翌3月31日）を進めた秒数と、大会開始時の戦力・能力（``competition_snapshots.py``）を
  取った秒数・大会の数・履歴に書く大きさ（学校、選手の取ったとき・都道府県の大会を絞ったあと）と、
  セーブまで持つ値のいちばん大きいとき（毎日セーブしても残る、絞る前の都道府県の大会の分）
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
from datetime import date, timedelta
from itertools import combinations
import json
import math
from pathlib import Path
import statistics
import sys
import tempfile
import time

from game_core.ability_config import load_ability_growth_groups
from game_core.players import POSITIONS

from . import balance_export
from .balance_power import (REPUTATION_RANKS, PowerTally, actual_metrics, actual_prefecture_rates, format_power,
                            format_prefecture_reputation, merge_seeds, prefecture_reputation,
                            prefecture_top_strength_gap, public_ownership_types, rank_map,
                            rounds_left, school_group, total_rounds)

ROOT = Path(__file__).resolve().parents[1]
LOCAL = "summer_local_qualifier"
KOSHIEN = "national_championship"
VELOCITY_BANDS = ((0, "〜129"), (130, "130〜134"), (135, "135〜139"),
                  (140, "140〜144"), (145, "145〜149"), (150, "150〜"))
TOP = 5
POWER_KEY = "通し"
TENDENCY_BANDS = ((0, "低"), (41, "中"), (61, "高"))
COMPOSURE_BANDS = ((0, "〜44"), (45, "45〜59"), (60, "60〜"))
FIELDING_BANDS = ((0, "〜44"), (45, "45〜54"), (55, "55〜"))
FIELDING_POSITIONS = ("P", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
HITS = ("single", "double", "triple", "home_run")
MAIN_BATTER = ("contact", "power", "plate_discipline", "speed", "fielding", "arm_strength")
MAIN_PITCHER = ("control", "stamina", "stuff", "strikeout")
PITCHER_SHAPE = (*MAIN_PITCHER, "velocity_kmh")
BALANCED_BATTER = ("contact", "power", "speed", "fielding", "arm_strength")
# 打線の厚み：打撃の値は3つの平均。弱い打者はミートもパワーもこの値未満
DEPTH_ABILITIES = ("contact", "power", "plate_discipline")
DEPTH_WEAK = 55


def tendency_band(value) -> str | None:
    if value is None:
        return None
    return next(label for low, label in reversed(TENDENCY_BANDS) if value >= low)


def actual_summer_participation() -> tuple[set[str], set[str]]:
    """実際の夏の地方大会（2021〜2025年）：5年続けて単独で出た学校と、2025年に連合だった学校。"""
    from historical_results.summer_local import read_games, read_union_members, participation

    games, unions = read_games(), read_union_members()
    years = {year: participation(games, unions, year) for year in range(2021, 2026)}
    five = {s for s in years[2025] if all(years[y].get(s) == "single" for y in years)}
    return five, {s for s, kind in years[2025].items() if kind == "union"}


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def summer_history(path: Path = ROOT / "historical_data" / "koshien_entrants.csv") -> dict[str, set[int]]:
    """実在の夏の甲子園の出場年（学校ID → 年）。初出場・2年続けての判定に使う。"""
    out: dict[str, set[int]] = defaultdict(set)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["kind"] == "summer" and row["school_id"]:
                out[row["school_id"]].add(int(row["year"]))
    return out


def initial_summer_reputation(root: Path = ROOT) -> dict:
    """直近3年の夏の甲子園代表校を、乱数加点前の評判で集計する。"""
    from game_core.school_reputation import PRIOR_RESULTS, _rows, reputation_for, summer_representatives

    reputation = reputation_for(str(root))
    last_year = int(reputation.config["reference_year"]) - 1
    first_year = last_year - 2
    history = root / "historical_data"
    entrants = _rows(history / "koshien_entrants.csv")
    representatives = summer_representatives(entrants, first_year, last_year).intersection(reputation.school_ids)
    ever = {row["school_id"] for row in entrants}
    ever.update(row["school_id"] for row in _rows(history / "koshien_records.csv"))
    autumn_top = {
        row["school_id"] for row in _rows(root / "data" / PRIOR_RESULTS)
        if row["kind"] == "autumn_prefectural" and row["achievement"] in ("champion", "runner_up", "best4", "best8")
    }
    initial_elo = reputation.config["summer_local"]["elo"]["initial"]
    highest_weak_z = max(
        (reputation.program_z(school, None) for school in reputation.school_ids
         if school not in ever and school not in autumn_top
         and reputation.local_ratings.get(school, initial_elo) < initial_elo
         and not any(n <= 16 for n in reputation.local_finishes.get(school, {}).values())),
        default=None,
    )
    ranks = Counter(reputation.rank(school, None) for school in representatives)
    return {
        "first_year": first_year, "last_year": last_year, "representatives": len(representatives),
        "by_rank": {rank: ranks[rank] for rank in RANK_ORDER},
        "below_weak_school": (
            sum(reputation.program_z(school, None) < highest_weak_z for school in representatives)
            if highest_weak_z is not None else None
        ),
    }


class BalanceTally:
    """1つのシードの試合と名簿を集める（年度ごと）。"""

    def __init__(self, kind_of, history: dict[str, set[int]], rankings: dict,
                 min_team_games: int = 1, depth: "LineupDepth | None" = None):
        self.kind_of = kind_of
        self.depth = depth                      # 打線の厚み（夏の地方大会・夏の甲子園の初戦の先発9人）
        self.min_team_games = min_team_games
        self.history = history
        self.rankings = rankings
        self.games = defaultdict(list)          # (年度, 大会の種類) → (得点1, 得点2, 最終回)
        self.starts = defaultdict(lambda: [0, 0, 0])  # 年度 → [先発数, 球数の合計, 完投]
        self.running = defaultdict(Counter)      # 年度 → 試合・盗塁・併殺・暴投・捕逸・球数・打者・アウト
        self.koshien = defaultdict(set)          # 年度 → 夏の甲子園に出た学校
        self.summer_play = defaultdict(Counter)  # (年度, 大会の種類) → 夏の試合の合計
        self.koshien_starts = defaultdict(lambda: [0, 0, 0])  # 年度 → 甲子園の [先発数, 球数, 完投]
        self.koshien_batters = defaultdict(lambda: defaultdict(Counter))  # 年度 → 選手 → 甲子園の成績
        self.koshien_pitchers = defaultdict(lambda: defaultdict(Counter))
        self.platoon = defaultdict(lambda: defaultdict(Counter))  # 年度 → (学校, 選手) → 対右・対左
        self.platoon_side = defaultdict(dict)    # 年度 → (学校, 選手) → 打つ側
        self.batters = defaultdict(lambda: defaultdict(Counter))   # 年度 → 選手 → 成績
        self.pitchers = defaultdict(lambda: defaultdict(Counter))
        self.team_games = defaultdict(Counter)   # 年度 → 学校 → 試合数
        self.rosters = {}                        # 年度 → 名簿の集計
        self.koshien_bench = {}                  # 年度 → 夏の甲子園のベンチ入りの学年ごとの人数
        self.koshien_bench_hands = {}            # 年度 → 夏の甲子園のベンチ入りの投打
        self.sizes = {}                          # 年度 → 部員の人数の集計（4月1日）
        self.top_reputation = {}                 # 年度 → 評判の上位50校（4月1日）
        self.unions = {}                         # 年度 → 大会の種類 → 連合チームの集計
        self.entry = {}                          # 年度 → 春・秋 → 都道府県 → 県大会の出場の集計
        self.summer_unions = {}                  # 年度 → 夏の地方大会で連合の構成校だった学校
        self.summer_actual = None                # （5年続けて単独の学校, 2025年の連合の学校）。実際の記録
        self.seeds = defaultdict(dict)           # 季節 → 年度 → 成績シードの集計
        self.selection = {}                      # 年度 → 選抜の選考の顔ぶれ
        self.regionals = defaultdict(dict)       # 季節 → 年度 → 地区大会の集計
        self.tactics = defaultdict(Counter)      # 年度 → 作戦の数（全試合）
        self.tactics_koshien = defaultdict(Counter)  # 年度 → 作戦の数（夏の甲子園）
        self.substitutions = defaultdict(Counter)   # 年度 → 交代の数・代打の成績
        self.substitutions_by_band = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # 年度 → 帯 → [チーム試合, 交代]
        # 年度 → 帯（全体は "all"） → [チーム試合, 守備に残した, 投手に戻した]
        self.shuffles = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
        self.splits = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # 年度 → 組み合わせ → [打数, 安打]
        # 年度 → 打順の型の帯（全体は "all"） → [1番の数, 1番の走力の合計, 4番の数, 4番のパワーの合計,
        #   9人そろったチーム試合, 1番が走力の上位2人, 4番がパワーの最上位]
        self.lineup_slots = defaultdict(lambda: defaultdict(lambda: [0] * 7))
        # 年度 → 調子の重視の帯（全体は "all"） → [前の試合のあるチーム試合, 顔ぶれが変わった, 打順が変わった]
        self.lineup_changes = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
        self.previous_lineup = {}               # (年度, 学校) → 前の試合の打順（選手IDの並び）
        # 年度 → (小技／機動力, 傾向の帯) → [チーム試合, 犠打の試み, スクイズ, エンドラン, 盗塁の試み]
        self.by_tendency = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0, 0]))

    def add_match(self, competition_id: str, detail: dict, coach_of=None, bats_of=None,
                  ability_of=None, batting_of=None, group_of=None) -> None:
        """``coach_of(学校ID)`` はその試合の監督（小技・機動力・交代の傾向を見る。なければ None）。
        ``bats_of(学校ID, 選手ID, 大会ID)`` は打者の打つ側（R・L・S。左右別の打率に使う）。
        ``ability_of(学校ID, 選手ID, 大会ID)`` は (走力, パワー)（打順の指標に使う。なければ None）。
        ``batting_of`` と ``group_of`` は打線の厚み（``LineupDepth``）に使う。
        学校IDは試合に出たチーム（連合なら代表校）。選手は本来の所属校の名簿から引く。"""
        year = int(detail["reference_year"])
        kind = self.kind_of(competition_id)
        if batting_of is not None and self.depth is not None and kind in (LOCAL, KOSHIEN):
            self.depth.add(year, kind, competition_id, detail, batting_of, group_of)
        self.games[(year, kind)].append(
            (int(detail["team1_score"]), int(detail["team2_score"]), int(detail["last_inning"])))
        if kind == KOSHIEN:
            self.koshien[year].update((detail["team1_school_id"], detail["team2_school_id"]))
        for school in (detail["team1_school_id"], detail["team2_school_id"]):
            self.team_games[year][school] += 1
        pitchers = detail.get("pitcher_stats") or []
        for part in detail.get("team_participation") or []:
            mine = [p for p in pitchers if p["school_id"] == part["school_id"] and p["batters_faced"] > 0]
            starter = next((p for p in mine if p["player_id"] == part["starting_pitcher_id"]), None)
            if starter is None:
                continue
            for row in (self.starts[year], *((self.koshien_starts[year],) if kind == KOSHIEN else ())):
                row[0] += 1
                row[1] += int(starter["pitches"])
                row[2] += len(mine) == 1
        batters = detail.get("batter_stats") or []
        run = self.running[year]
        run["games"] += 1
        run["stolen_bases"] += sum(int(b.get("stolen_bases", 0)) for b in batters)
        run["double_plays"] += sum(int(b.get("grounded_into_double_plays", 0)) for b in batters)
        run["passed_balls"] += sum(int(b.get("passed_balls", 0)) for b in batters)
        errors = sum(int(t.get("errors", 0)) for t in detail.get("team_stats") or ())
        run["errors"] += errors
        if kind in (LOCAL, KOSHIEN):
            run[f"games_{kind}"] += 1
            run[f"errors_{kind}"] += errors
        for key in ("wild_pitches", "pitches", "batters_faced", "outs_recorded"):
            run[key] += sum(int(p.get(key, 0)) for p in pitchers)
        for b in batters:
            self.batters[year][(b["school_id"], b["player_id"])].update(
                {k: int(b.get(k, 0)) for k in ("plate_appearances", "at_bats", "hits", "home_runs")})
            self.platoon[year][(b["school_id"], b["player_id"])].update(
                {k: int(b.get(k, 0)) for k in ("vs_rhp_at_bats", "vs_rhp_hits", "vs_lhp_at_bats", "vs_lhp_hits")})
        if kind in (LOCAL, KOSHIEN):
            play = self.summer_play[year, kind]
            play["games"] += 1
            play["errors"] += errors
            play["pitches"] += sum(int(p.get("pitches", 0)) for p in pitchers)
            for batter in batters:
                for key in ("at_bats", "hits", "home_runs", "walks", "hit_by_pitch", "strikeouts",
                            "stolen_bases", "sacrifice_bunts", "sacrifice_flies"):
                    play[key] += int(batter.get(key, 0))
        if kind == KOSHIEN:
            for b in batters:
                self.koshien_batters[year][(b["school_id"], b["player_id"])].update(
                    {k: int(b.get(k, 0)) for k in ("plate_appearances", "at_bats", "hits", "home_runs")})
            for p in pitchers:
                self.koshien_pitchers[year][(p["school_id"], p["player_id"])].update(
                    {k: int(p.get(k, 0)) for k in ("outs_recorded", "earned_runs")})
        for p in pitchers:
            self.pitchers[year][(p["school_id"], p["player_id"])].update(
                {k: int(p.get(k, 0)) for k in ("outs_recorded", "earned_runs")})
        self._add_tactics(year, detail, batters, coach_of, kind == KOSHIEN)
        self._add_substitutions(year, detail, batters, coach_of)
        self._add_lineup_changes(year, detail, coach_of)
        if ability_of is not None:
            self._add_lineup_slots(year, competition_id, detail, coach_of, ability_of)
        if bats_of is not None:
            self._add_splits(year, competition_id, batters, bats_of)
            for b in batters:
                key = (b["school_id"], b["player_id"])
                if key not in self.platoon_side[year]:
                    self.platoon_side[year][key] = bats_of(*key, competition_id)

    def _add_substitutions(self, year, detail, batters, coach_of) -> None:
        tally = self.substitutions[year]
        tally["games"] += 1
        for b in batters:
            tally["pinch_hit_at_bats"] += int(b.get("pinch_hit_at_bats", 0))
            tally["pinch_hit_hits"] += int(b.get("pinch_hit_hits", 0))
        for part in detail.get("team_participation") or []:
            reasons = Counter(c.get("reason") for c in part.get("changes") or () if c.get("reason"))
            shuffled = {key: reasons.pop(key, 0) for key in ("pitcher_to_field", "pitcher_return")}
            # 大差で休ませた先発と代わった控え（代打・代走・守備固めの数には入れない）
            rested = reasons.pop("blowout_rest", 0)
            tally["blowout_rest"] += rested
            tally["blowout_rest_team_games"] += rested > 0
            tally.update(reasons)
            coach = coach_of(part["school_id"]) if coach_of else None
            shuffle_band = tendency_band(getattr(coach, "pitcher_shuffle", None)) if coach is not None else None
            for key in ("all", *((shuffle_band,) if shuffle_band else ())):
                cell = self.shuffles[year][key]
                cell[0] += 1
                cell[1] += shuffled["pitcher_to_field"]
                cell[2] += shuffled["pitcher_return"]
            band = tendency_band(getattr(coach, "substitutions", None)) if coach is not None else None
            if band is not None:
                cell = self.substitutions_by_band[year][band]
                cell[0] += 1
                cell[1] += sum(reasons.values())

    def _add_lineup_changes(self, year, detail, coach_of) -> None:
        for part in detail.get("team_participation") or []:
            school = part["school_id"]
            order = tuple(slot["player_id"] for slot in sorted(
                part.get("starting_lineup") or (), key=lambda slot: slot["batting_order"]))
            if not order:
                continue
            before = self.previous_lineup.get((year, school))
            self.previous_lineup[(year, school)] = order
            if before is None:
                continue
            coach = coach_of(school) if coach_of else None
            band = tendency_band(getattr(coach, "form_reliance", None)) if coach is not None else None
            for key in ("all", *((band,) if band else ())):
                cell = self.lineup_changes[year][key]
                cell[0] += 1
                cell[1] += set(order) != set(before)
                cell[2] += order != before

    def _lineup_change_summary(self, year) -> dict:
        rows = self.lineup_changes.get(year) or {}
        if not rows.get("all", [0])[0]:
            return {}

        def shares(cell):
            return {"members": round(cell[1] / cell[0], 3), "order": round(cell[2] / cell[0], 3),
                    "teams": cell[0]}
        return {"all": shares(rows["all"]),
                "by_tendency": {band: shares(cell) for band, cell in sorted(rows.items()) if band != "all"}}

    def _add_lineup_slots(self, year, competition_id, detail, coach_of, ability_of) -> None:
        for part in detail.get("team_participation") or []:
            school = part["school_id"]
            coach = coach_of(school) if coach_of else None
            band = tendency_band(getattr(coach, "lineup_style", None)) if coach is not None else None
            cells = [self.lineup_slots[year]["all"]] + ([self.lineup_slots[year][band]] if band else [])
            values = {slot["batting_order"]: ability_of(school, slot["player_id"], competition_id)
                      for slot in part.get("starting_lineup") or ()}
            one, four = values.get(1), values.get(4)
            complete = len(values) == 9 and None not in values.values()
            for cell in cells:
                if one is not None:
                    cell[0] += 1
                    cell[1] += one[0]
                if four is not None:
                    cell[2] += 1
                    cell[3] += four[1]
                if complete:
                    cell[4] += 1
                    cell[5] += sum(v[0] > one[0] for v in values.values()) < 2
                    cell[6] += not any(v[1] > four[1] for v in values.values())

    def _lineup_summary(self, year) -> dict:
        def means(cell):
            return {"leadoff_speed": round(cell[1] / cell[0], 1) if cell[0] else None,
                    "cleanup_power": round(cell[3] / cell[2], 1) if cell[2] else None,
                    "leadoff_top2_speed": round(cell[5] / cell[4], 3) if cell[4] else None,
                    "cleanup_top_power": round(cell[6] / cell[4], 3) if cell[4] else None,
                    "teams": cell[0]}
        rows = self.lineup_slots.get(year) or {}
        if not rows.get("all", [0])[0]:
            return {}
        return {"all": means(rows["all"]),
                "by_tendency": {band: means(cell) for band, cell in sorted(rows.items()) if band != "all"}}

    def _add_splits(self, year, competition_id, batters, bats_of) -> None:
        cells = self.splits[year]
        for b in batters:
            bats = bats_of(b["school_id"], b["player_id"], competition_id)
            if bats is None:
                continue
            for hand in ("R", "L"):
                at_bats = int(b.get(f"vs_{hand.lower()}hp_at_bats", 0))
                hits = int(b.get(f"vs_{hand.lower()}hp_hits", 0))
                if not at_bats:
                    continue
                kind = "switch" if bats == "S" else ("same" if bats == hand else "opposite")
                for key in (kind, f"{bats}v{hand}"):
                    cells[key][0] += at_bats
                    cells[key][1] += hits

    def _shuffle_summary(self, year) -> dict:
        rows = self.shuffles.get(year) or {}
        if not rows.get("all", [0])[0]:
            return {}

        def per_game(cell):
            return {"to_field": round(cell[1] / cell[0], 4), "returns": round(cell[2] / cell[0], 4),
                    "team_games": cell[0]}
        return {"all": per_game(rows["all"]),
                "by_tendency": {band: per_game(cell) for band, cell in sorted(rows.items()) if band != "all"}}

    def _substitution_summary(self, year) -> dict:
        t = self.substitutions.get(year)
        if not t or not t["games"]:
            return {}
        games = t["games"]
        return {
            "games": games,
            "pinch_hitters": round(t["pinch_hitter"] / games, 3),
            "pinch_runners": round(t["pinch_runner"] / games, 3),
            "defensive_replacements": round(t["defensive_replacement"] / games, 3),
            "pinch_hit_average": (round(t["pinch_hit_hits"] / t["pinch_hit_at_bats"], 3)
                                  if t["pinch_hit_at_bats"] else None),
            "pinch_hit_at_bats": t["pinch_hit_at_bats"],
            "blowout_rest": round(t["blowout_rest"] / games, 3),
            "blowout_rest_team_games": t["blowout_rest_team_games"],
            "by_tendency": {band: {"team_games": cell[0], "substitutions": round(cell[1] / cell[0], 3)}
                            for band, cell in sorted(self.substitutions_by_band.get(year, {}).items())
                            if cell[0]},
        }

    def _add_tactics(self, year, detail, batters, coach_of, koshien=False) -> None:
        offense = {"t": detail["team1_school_id"], "b": detail["team2_school_id"]}
        per_team = defaultdict(Counter)
        for b in batters:
            per_team[b["school_id"]]["sacrifice_bunts"] += int(b.get("sacrifice_bunts", 0))
            per_team[b["school_id"]]["steal_attempts"] += (
                int(b.get("stolen_bases", 0)) + int(b.get("caught_stealing", 0)))
        for item in detail.get("highlights") or []:
            if item[0] != "T":
                continue
            _, _, half, _, tactic, outcome = item
            per_team[offense[half]][f"{tactic}:{outcome}"] += 1
            per_team[offense[half]][tactic] += 1
        tallies = [self.tactics[year]] + ([self.tactics_koshien[year]] if koshien else [])
        for tally in tallies:
            tally["games"] += 1
        for school in offense.values():
            row = per_team[school]
            for tally in tallies:
                tally.update(row)
            coach = coach_of(school) if coach_of else None
            if coach is None:
                continue
            squeezes = row["squeeze"]
            bunts = row["sacrifice_bunts"] - row["squeeze:ok"] + row["bunt"]
            for field, index_values in (("small_ball", (1, 2)), ("mobility", (3, 4))):
                band = tendency_band(getattr(coach, field, None))
                if band is None:
                    continue
                cell = self.by_tendency[year][(field, band)]
                cell[0] += 1
                if field == "small_ball":
                    cell[1] += bunts
                    cell[2] += squeezes
                else:
                    cell[3] += row["hit_and_run"]
                    cell[4] += row["steal_attempts"]

    def _tactics_summary(self, year, source=None) -> dict:
        t = (source if source is not None else self.tactics).get(year)
        if not t or not t["games"]:
            return {}
        games = t["games"]
        bunt_ok = t["sacrifice_bunts"] - t["squeeze:ok"]
        bunt_tries = bunt_ok + t["bunt"]
        out = {
            "games": games,
            "sacrifice_bunts": round(t["sacrifice_bunts"] / games, 2),
            "bunt_attempts": round(bunt_tries / games, 2),
            "bunt_success": round(bunt_ok / bunt_tries, 3) if bunt_tries else None,
            "bunt_failures": {k.split(":")[1]: t[k] for k in sorted(t) if k.startswith("bunt:")},
            "squeezes": round(t["squeeze"] / games, 3),
            "squeeze_success": round(t["squeeze:ok"] / t["squeeze"], 3) if t["squeeze"] else None,
            "hit_and_runs": round(t["hit_and_run"] / games, 3),
            "steal_attempts": round(t["steal_attempts"] / games, 2),
        }
        if source is not None:
            return out
        bands = self.by_tendency.get(year, {})
        out["by_tendency"] = {
            f"{field}:{band}": {
                "team_games": cell[0],
                **({"bunt_attempts": round(cell[1] / cell[0], 3), "squeezes": round(cell[2] / cell[0], 3)}
                   if field == "small_ball" else
                   {"hit_and_runs": round(cell[3] / cell[0], 3), "steal_attempts": round(cell[4] / cell[0], 3)}),
            }
            for (field, band), cell in sorted(bands.items()) if cell[0]
        }
        return out

    def add_rosters(self, year: int, players) -> None:
        """``players`` は (学年, 投手か, {能力: 値}) の並び。"""
        velocity = Counter()
        speeds = []
        s_count = Counter()
        s_third = Counter()
        s_third_players = 0
        a_one, a_two, fast145, fast150, fastest = Counter(), Counter(), Counter(), Counter(), {}
        total = 0
        for grade, pitcher, values in players:
            total += 1
            for name, value in values.items():
                if name != "velocity_kmh" and value and value >= 90:
                    s_count[name] += 1
            main = [values.get(name) or 0 for name in (MAIN_PITCHER if pitcher else MAIN_BATTER)]
            high = sum(1 for value in main if value >= 80)
            a_one[grade] += high >= 1
            a_two[grade] += high >= 2
            if grade == 3:
                s_third_players += any(value is not None and value >= 90
                                       for name, value in values.items() if name != "velocity_kmh")
                for name in (MAIN_PITCHER if pitcher else MAIN_BATTER):
                    if (values.get(name) or 0) >= 90:
                        s_third[name] += 1
            speed = values.get("velocity_kmh")
            if pitcher and speed:
                fast145[grade] += speed >= 145
                fast150[grade] += speed >= 150
                fastest[grade] = max(fastest.get(grade, 0), speed)
            if grade == 3 and pitcher and speed:
                speeds.append(speed)
                velocity[next(label for low, label in reversed(VELOCITY_BANDS) if speed >= low)] += 1
        self.rosters[year] = {
            "players": total,
            "third_year_pitchers": len(speeds),
            "velocity_mean": round(statistics.mean(speeds), 1) if speeds else None,
            "velocity_max": max(speeds) if speeds else None,
            "velocity_bands": {label: velocity[label] for _, label in VELOCITY_BANDS},
            "s_count": dict(sorted(s_count.items())),
            "by_grade": {
                str(g): {"a_one": a_one[g], "a_two": a_two[g], "kmh145": fast145[g],
                         "kmh150": fast150[g], "fastest": fastest.get(g)}
                for g in (1, 2, 3)
            },
            "s_third_main": dict(sorted(s_third.items())),
            "s_third_players": s_third_players,
        }

    def add_koshien_bench(self, year: int, season, rosters) -> None:
        """夏の甲子園のベンチ入り（大会ごとに固定した選手ID。全員が入る学校は名簿の全員）の学年と投打。"""
        from .screen.player_records import union_partners

        grades = Counter()
        hands = Counter()
        partners = union_partners(season)
        for slot, ids in (getattr(season, "bench_members", None) or {}).items():
            cid, school_id = slot.split(":", 1)
            if self.kind_of(cid) != KOSHIEN:
                continue
            keep = set(ids)
            for school in (school_id, *partners(cid, school_id)):
                try:
                    players = rosters.roster(year, school).players
                except (KeyError, ValueError):
                    continue
                for player in players:
                    if not keep or player.player_id in keep:
                        grades[player.academic_year] += 1
                        hands[player.throws + player.bats] += 1
        if grades:
            self.koshien_bench[year] = {str(g): grades[g] for g in (1, 2, 3)}
            total = hands.total()
            self.koshien_bench_hands[year] = {
                "players": total,
                **{f"{pair}_share": hands[pair] / total
                   for pair in ("RR", "RL", "RS", "LR", "LL", "LS")},
                "bats_left_share": (hands["RL"] + hands["LL"]) / total,
                "switch_share": (hands["RS"] + hands["LS"]) / total,
            }

    def add_unions(self, year: int, season, kind_of) -> None:
        """その年度の連合チーム（大会の種類ごとに合計）。"""
        out = defaultdict(Counter)
        for cid, plan in (getattr(season, "union_plans", None) or {}).items():
            row = out[kind_of(cid)]
            row["teams"] += len(plan.teams)
            row["schools"] += sum(len(team.schools) for team in plan.teams)
            row["absent"] += len(plan.absent)
            if kind_of(cid) == LOCAL:
                self.summer_unions.setdefault(year, set()).update(
                    school for team in plan.teams for school in team.schools)
        # 夏の地方大会に出たチームの数（連合は1チーム）。連合の割合の分母
        entrants = 0
        for cid, scheduled in (getattr(season, "competitions", None) or {}).items():
            if kind_of(cid) != LOCAL:
                continue
            try:
                entrants += len(scheduled.to_competition_run().entrant_school_ids)
            except (AttributeError, ValueError):
                continue
        if entrants and LOCAL in out:
            out[LOCAL]["entrants"] = entrants
        self.unions[year] = {kind: dict(row) for kind, row in sorted(out.items())}

    def add_prefectural_entry(self, year: int, season, entry_scope) -> None:
        """春季・秋季県大会の出場（都道府県ごと）：出場チーム、連合の代表校以外・出ない学校、
        夏の地方大会に出た（連合の構成校を含む）のにその大会に単独で出ていない学校と、
        そのうち連合・不参加でない学校（乱数で外れた学校。0のはず）。"""
        plans = getattr(season, "union_plans", None) or {}
        played = defaultdict(lambda: defaultdict(set))   # summer・spring・autumn → 都道府県 → 学校
        removed = defaultdict(lambda: defaultdict(set))
        for cid, scheduled in (getattr(season, "competitions", None) or {}).items():
            label, pref = entry_scope(cid)
            if label is None:
                continue
            try:
                entrants = scheduled.to_competition_run().entrant_school_ids
            except (AttributeError, ValueError):
                continue
            played[label][pref].update(entrants)
            plan = plans.get(cid)
            if plan is not None:
                removed[label][pref].update(plan.removed())
                if label == "summer":
                    played[label][pref].update(s for team in plan.teams for s in team.schools)
        out = {}
        for label in ("spring", "autumn"):
            rows = {}
            for pref, teams in sorted(played[label].items()):
                missing = played["summer"].get(pref, set()) - teams
                rows[pref] = {"teams": len(teams), "unions_absent": len(removed[label][pref]),
                              "summer_missing": len(missing),
                              "summer_missing_other": len(missing - removed[label][pref])}
            if rows:
                out[label] = rows
        if out:
            self.entry[year] = out

    def _summer_union_history(self, year: int) -> dict | None:
        """夏の連合：5年続けて単独だった学校が連合になった数・割合、前の年の連合が続けて連合になった割合。"""
        if year not in self.summer_unions:
            return None
        if self.summer_actual is None:
            self.summer_actual = actual_summer_participation()
        five, actual_union = self.summer_actual
        now = self.summer_unions[year]
        previous = self.summer_unions.get(year - 1, actual_union if year - 1 == 2025 else None)
        out = {"five_single": len(now & five), "five_single_total": len(five),
               "five_single_share": round(len(now & five) / len(five), 4) if five else None}
        if previous is not None:
            out.update(previous=len(previous), continued=len(now & previous),
                       continued_share=round(len(now & previous) / len(previous), 4) if previous else None)
        return out

    def add_seeds(self, year: int, season, segment: str) -> list[dict]:
        """その年度の成績シードの大会のシード校と勝ち上がり（``seed_rows``）。"""
        rows = seed_rows(season, SEED_KINDS[segment])
        if not rows:
            return rows
        seeds = sum(r["seeds"] for r in rows)
        out = {
            "competitions": len(rows),
            "applied": sum(r["applied"] for r in rows),
            "seeded_competitions": sum(1 for r in rows if r["seeds"]),
            "seed_schools": seeds,
            "seed_meetings_before_qf": sum(r["meetings_before_qf"] for r in rows),
            "seed_meetings_inside_blocks": sum(r["meetings_inside_blocks"] for r in rows),
        }
        if seeds:
            out["best8_share"] = round(sum(r["best8"] for r in rows) / seeds, 3)
            out["best4_share"] = round(sum(r["best4"] for r in rows) / seeds, 3)
        self.seeds[segment][year] = out
        return rows

    def add_selection(self, year: int, season, autumn_rows: list[dict]) -> None:
        """秋季地区大会の出場校と選抜の出場校のうち、秋季県大会のシード校だった割合。"""
        from .prior_season import invitational_entrants

        seeded = {school_id for row in autumn_rows for school_id in row["seed_ids"]}
        regional = set()
        for cid, scheduled in season.competitions.items():
            kind = season.repo.competitions.get(cid, {}).get("competition_type")
            if kind == "autumn_regional" and cid not in {r["competition_id"] for r in autumn_rows}:
                regional |= set(scheduled.to_competition_run().entrant_school_ids)
        senbatsu = set(invitational_entrants(season))
        out = {"regional_entrants": len(regional), "senbatsu_entrants": len(senbatsu)}
        out["by_region"] = selection_by_region(season, senbatsu)
        if regional:
            out["regional_seed_share"] = round(len(regional & seeded) / len(regional), 3)
        if senbatsu:
            out["senbatsu_seed_share"] = round(len(senbatsu & seeded) / len(senbatsu), 3)
        self.selection[year] = out

    def add_regionals(self, year: int, season, segment: str) -> None:
        """その年度の地区大会の開催県・出場校・組み合わせ（``regional_rows``）。"""
        rows = regional_rows(season, f"{segment}_regional")
        if not rows:
            return
        forbid = [r for r in rows if r["forbids_rank1"]]
        self.regionals[segment][year] = {
            "hosts": {r["region"]: r["host"] for r in rows},
            "entrants": {r["region"]: r["entrants"] for r in rows},
            "by_prefecture": {r["region"]: r["by_prefecture"] for r in rows},
            "same_prefecture_first_games": sum(r["same_prefecture_first_games"] for r in rows),
            "rank1_first_games": sum(r["rank1_first_games"] for r in rows),
            "rank1_first_games_where_forbidden": sum(r["rank1_first_games"] for r in forbid),
            "byes": sum(r["byes"] for r in rows),
            "relaxed_regions": sum(1 for r in rows if r["relaxed"]),
        }

    def add_top_reputation(self, year: int, values: dict[str, float], count: int = 50) -> None:
        """その年度の4月1日の評判（学校ID → 評判の値）の上位 ``count`` 校。"""
        self.top_reputation[year] = set(sorted(values, key=lambda s: (-values[s], s))[:count])

    def _top_turnover(self, year: int) -> dict:
        top = self.top_reputation[year]
        out = {}
        for key, other in (("vs_previous", year - 1), ("vs_5_years", year - 5),
                           ("vs_start", min(self.top_reputation))):
            if other != year and other in self.top_reputation:
                out[key] = len(top - self.top_reputation[other])
        return out

    def add_sizes(self, year: int, schools, floor_hits: int = 0) -> None:
        """``schools`` は (設置者, 評判のランク S〜E, 学年ごとの人数 {1: 人, 2: 人, 3: 人}) の並び。"""
        totals, grades = [], Counter()
        groups = defaultdict(list)
        by_rank = defaultdict(list)
        for ownership, rank, counts in schools:
            total = sum(counts.values())
            totals.append(total)
            grades.update(counts)
            owner = "私立" if ownership == "private" else "公立"
            groups[owner].append(total)
            if rank:
                by_rank[f"{owner}{rank}"].append(total)
        if not totals:
            return
        n = len(totals)
        q = statistics.quantiles(totals, n=20)
        self.sizes[year] = {
            "schools": n,
            "per_school": {str(g): round(grades[g] / n, 2) for g in (1, 2, 3)},
            "total_mean": round(statistics.mean(totals), 1),
            "total_quantiles": {"p5": q[0], "p25": q[4], "p50": q[9], "p75": q[14], "p95": q[18],
                                "max": max(totals)},
            "group_mean": {k: round(statistics.mean(v), 1) for k, v in sorted(groups.items())},
            # 私立・公立 × 評判のランクごとの部員数（平均・10%点・90%点・学校の数）
            "by_rank": {k: _spread(v) for k, v in sorted(by_rank.items(), key=lambda kv: _rank_key(kv[0]))},
            # 評判Sの私立で部員が50人に届かない学校
            "private_s_under_50": sum(total < 50 for total in by_rank.get("私立S", ())),
            "floor_hits": floor_hits,
            "grade_totals": {str(g): grades[g] for g in (1, 2, 3)},
        }
        before = self.sizes.get(year - 1)
        if before:
            # 前の年度の1・2年生のうち、進級しなかった（退部した）人数
            stayed = grades[2] + grades[3]
            moved = before["grade_totals"]["1"] + before["grade_totals"]["2"]
            self.sizes[year]["withdrawn_share"] = round(1 - stayed / moved, 4) if moved else None

    def _leaders(self, year: int) -> dict:
        games = self.team_games[year]
        bq = self.rankings["batter_qualification"]
        pq = self.rankings["pitcher_qualification"]
        avg, hr, era = [], [], []
        enough = max(self.min_team_games, int(bq["minimum_team_games"]))
        for (school, pid), row in self.batters[year].items():
            g = games[school]
            if g < self.min_team_games:
                continue
            hr.append((row["home_runs"], pid, school))
            if g >= enough and row["plate_appearances"] >= math.ceil(
                    g * float(bq["plate_appearances_per_team_game"])) and row["at_bats"]:
                avg.append((round(row["hits"] / row["at_bats"], 3), pid, school, row["at_bats"]))
        for (school, pid), row in self.pitchers[year].items():
            g = games[school]
            if g >= max(self.min_team_games, int(pq["minimum_team_games"])) and row["outs_recorded"] >= math.ceil(
                    g * float(pq["outs_recorded_per_team_game"])) and row["outs_recorded"]:
                era.append((round(row["earned_runs"] * 27 / row["outs_recorded"], 2), pid, school,
                            row["outs_recorded"]))
        return {
            "batting_average": sorted(avg, key=lambda r: (-r[0], -r[3], r[1]))[:TOP],
            "home_runs": sorted(hr, key=lambda r: (-r[0], r[1]))[:TOP],
            "earned_run_average": sorted(era, key=lambda r: (r[0], -r[3], r[1]))[:TOP],
        }

    def _previous_koshien(self, year: int) -> set[str]:
        if year - 1 in self.koshien:
            return self.koshien[year - 1]
        return {sid for sid, years in self.history.items() if year - 1 in years}

    def _appearances(self, school: str, year: int) -> int:
        """直前10年（year−10〜year−1）の夏の甲子園の出場回数（ゲームの年度はゲームの出場、それ以前は実在）。"""
        return sum((school in self.koshien[y]) if y in self.koshien else (y in self.history.get(school, ()))
                   for y in range(year - 10, year))

    def _koshien_leaders(self, year: int) -> dict:
        """夏の甲子園の大会の個人成績の上位（打率は10打席以上、防御率は9回以上）。"""
        avg = sorted(((round(r["hits"] / r["at_bats"], 3), r["at_bats"]) for r in self.koshien_batters[year].values()
                      if r["plate_appearances"] >= 10 and r["at_bats"]), key=lambda x: (-x[0], -x[1]))[:TOP]
        hr = sorted((r["home_runs"] for r in self.koshien_batters[year].values()), reverse=True)[:TOP]
        era = sorted((round(r["earned_runs"] * 27 / r["outs_recorded"], 2), r["outs_recorded"])
                     for r in self.koshien_pitchers[year].values() if r["outs_recorded"] >= 27)[:TOP]
        return {"batting_average": avg, "home_runs": hr, "earned_run_average": era}

    def _platoon_within(self, year: int) -> dict:
        """同じ打者の、逆の側の投手と同じ側の投手に対する打率の差（右打ち・左打ちごと。起用の偏りを除く）。

        両方の投手に10打数以上の打者だけ。打者ごとの差を、2つの打数の調和平均で重み付けして平均する。"""
        out = {}
        for side in ("R", "L"):
            num = den = 0.0
            for key, row in self.platoon[year].items():
                if self.platoon_side[year].get(key) != side:
                    continue
                same, opposite = ("rhp", "lhp") if side == "R" else ("lhp", "rhp")
                s_ab, o_ab = row[f"vs_{same}_at_bats"], row[f"vs_{opposite}_at_bats"]
                if s_ab < 10 or o_ab < 10:
                    continue
                weight = 2 * s_ab * o_ab / (s_ab + o_ab)
                num += weight * (row[f"vs_{opposite}_hits"] / o_ab - row[f"vs_{same}_hits"] / s_ab)
                den += weight
            if den:
                out[side] = {"weight": round(den, 1), "opposite_minus_same": round(num / den, 4)}
        return out

    def summary(self) -> dict:
        years = sorted({y for y, _ in self.games} | set(self.rosters) | set(self.sizes) | set(self.top_reputation)
                       | set(self.unions) | set(self.entry) | {y for by in self.seeds.values() for y in by}
                       | {y for by in self.regionals.values() for y in by})
        out = {}
        for year in years:
            local = self.games.get((year, LOCAL), [])
            row = {"local": _game_metrics(local)}
            teams = self.koshien.get(year, set())
            if teams:
                first = {t for t in teams
                         if not any(y < year for y in self.history.get(t, ()))
                         and not any(t in self.koshien[y] for y in self.koshien if y < year)}
                prior = Counter(min(3, self._appearances(t, year)) for t in teams)
                row["koshien"] = {
                    "teams": len(teams),
                    "first_time": len(first),
                    "first_time_share": round(len(first) / len(teams), 3),
                    "repeat": len(teams & self._previous_koshien(year)),
                    "prior10": {str(n): round(prior[n] / len(teams), 3) for n in range(4)},
                }
            for kind, scope in ((LOCAL, "local_per_game"), (KOSHIEN, "koshien_per_game")):
                if play := self.summer_play.get((year, kind)):
                    row[scope] = _summer_play_metrics(play)
            if "koshien_per_game" in row:
                ks = self.koshien_starts[year]
                if ks[0]:
                    row["koshien_starters"] = {"starts": ks[0], "pitches_mean": round(ks[1] / ks[0], 1),
                                               "complete_game_share": round(ks[2] / ks[0], 3)}
                row["koshien_leaders"] = self._koshien_leaders(year)
            platoon = self._platoon_within(year)
            if platoon:
                row["platoon_within"] = platoon
            starts = self.starts.get(year)
            if starts and starts[0]:
                row["starters"] = {"starts": starts[0], "complete_games": starts[2],
                                   "pitches_mean": round(starts[1] / starts[0], 1),
                                   "complete_game_share": round(starts[2] / starts[0], 3)}
            run = self.running.get(year)
            if run and run["games"]:
                games = run["games"]
                home_runs = sum(batter["home_runs"] for batter in self.batters[year].values())
                row["per_game"] = {
                    "games": games, "home_runs_total": home_runs, "home_runs": round(home_runs / games, 4),
                    **{key: round(run[key] / games, 3) for key in
                       ("stolen_bases", "double_plays", "wild_pitches", "passed_balls", "errors")},
                }
                for kind, label in ((LOCAL, "errors_local"), (KOSHIEN, "errors_koshien")):
                    if run[f"games_{kind}"]:
                        row["per_game"][label] = round(run[f"errors_{kind}"] / run[f"games_{kind}"], 3)
                if run["batters_faced"] and run["outs_recorded"]:
                    row["pitch_counts"] = {
                        "per_plate_appearance": round(run["pitches"] / run["batters_faced"], 2),
                        "per_team_game": round(run["pitches"] / (2 * games), 1),
                        "per_nine_innings": round(run["pitches"] * 27 / run["outs_recorded"], 1),
                    }
            tactics = self._tactics_summary(year)
            if tactics:
                row["tactics"] = tactics
                koshien_tactics = self._tactics_summary(year, self.tactics_koshien)
                if koshien_tactics:
                    row["tactics_koshien"] = koshien_tactics
            subs = self._substitution_summary(year)
            if subs:
                row["substitutions"] = subs
            shuffles = self._shuffle_summary(year)
            if shuffles:
                row["pitcher_shuffle"] = shuffles
            changes = self._lineup_change_summary(year)
            if changes:
                row["lineup_changes"] = changes
            lineup = self._lineup_summary(year)
            if lineup:
                row["lineup"] = lineup
            depth = self.depth.summary(year) if self.depth is not None else {}
            if depth:
                row["lineup_depth"] = depth
            splits = self.splits.get(year)
            if splits:
                row["splits"] = {key: {"at_bats": ab, "average": round(h / ab, 3)}
                                 for key, (ab, h) in sorted(splits.items()) if ab}
            row["leaders"] = self._leaders(year)
            if year in self.rosters:
                row["rosters"] = self.rosters[year]
            if year in self.koshien_bench:
                row["koshien_bench"] = self.koshien_bench[year]
                row["koshien_bench_hands"] = self.koshien_bench_hands[year]
            if year in self.sizes:
                row["sizes"] = self.sizes[year]
            if year in self.top_reputation and self._top_turnover(year):
                row["reputation_top50"] = self._top_turnover(year)
            if year in self.unions:
                row["unions"] = self.unions[year]
            if year in self.entry:
                row["prefectural_entry"] = self.entry[year]
            history = self._summer_union_history(year)
            if history:
                row["summer_union_history"] = history
            for segment, by_year in sorted(self.seeds.items()):
                if year in by_year:
                    row[f"{segment}_seeds"] = by_year[year]
            if year in self.selection:
                row["selection"] = self.selection[year]
            for segment, by_year in sorted(self.regionals.items()):
                if year in by_year:
                    row[f"{segment}_regionals"] = by_year[year]
            out[year] = row
        return out


def _summer_play_metrics(play) -> dict:
    games = play["games"]
    on_base_chances = play["at_bats"] + play["walks"] + play["hit_by_pitch"] + play["sacrifice_flies"]
    return {
        "games": games,
        **{key: round(play[key] / games, 3) for key in
           ("home_runs", "stolen_bases", "sacrifice_bunts", "errors", "strikeouts", "walks")},
        "walks_hbp": round((play["walks"] + play["hit_by_pitch"]) / games, 3),
        "batting_average": round(play["hits"] / play["at_bats"], 3) if play["at_bats"] else None,
        "on_base": round((play["hits"] + play["walks"] + play["hit_by_pitch"]) / on_base_chances, 3)
        if play["at_bats"] else None,
        "per_team_game": round(play["pitches"] / (2 * games), 1),
    }


def _game_metrics(games) -> dict:
    if not games:
        return {}
    runs = [x for a, b, _ in games for x in (a, b)]
    margins = [abs(a - b) for a, b, _ in games]
    return {
        "games": len(games),
        "runs_per_team": round(statistics.mean(runs), 2),
        "called_share": round(sum(inning < 9 for *_, inning in games) / len(games), 3),
        "shutout_share": round(sum(min(a, b) == 0 for a, b, _ in games) / len(games), 3),
        "extra_share": round(sum(inning >= 10 for *_, inning in games) / len(games), 3),
        # 試合の記録は先攻が team1（game_rules_v1 の batting_order）
        "batting_first_win_share": round(sum(a > b for a, b, _ in games) / len(games), 3),
        "margin": {label: round(sum(low <= m <= high for m in margins) / len(games), 3)
                   for label, low, high in (("0-2", 0, 2), ("3-5", 3, 5), ("6-9", 6, 9), ("10+", 10, 999))},
        # 大差の試合（部員の少ない学校が大量点を取られる試合）。10以上の帯では見えない
        "blowout": {"20+": round(sum(m >= 20 for m in margins) / len(games), 4),
                    "30+": round(sum(m >= 30 for m in margins) / len(games), 4), "max": max(margins)},
    }


SEED_KINDS = {
    "summer": (LOCAL,),
    "spring": ("spring_prefectural", "spring_regional"),
    "autumn": ("autumn_prefectural", "autumn_regional"),
}
SEED_LABELS = {"summer": "夏の地方大会", "spring": "春季県大会", "autumn": "秋季県大会"}


def seed_rows(season, kinds) -> list[dict]:
    """成績シードのある大会ごとのシード校と勝ち上がり。シードを入れていない大会は、
    ``competition_seed_rules.csv`` の決まりで選んだはずの学校を数える（比べるため）。"""
    from copy import deepcopy

    from .seed_draw import chooses_after_prelim, choose_seeds, game_seed_rules, main_seeds_after_prelim

    repo = season.repo
    out = []
    for cid, scheduled in sorted(season.competitions.items()):
        competition = repo.competitions.get(cid, {})
        rules = game_seed_rules(repo, cid)
        if competition.get("competition_type") not in kinds or not rules or not scheduled.is_complete:
            continue
        outer = scheduled.runtime
        runtime = getattr(outer, "main_runtime", None) or outer
        seeds = list(getattr(runtime, "annual_seed_order", ()) or ())
        applied = bool(seeds)
        if not seeds:
            rankings = season._seed_rankings(cid) or {}
            if chooses_after_prelim(repo, cid, rules) and hasattr(outer, "qualifier_groups"):
                annual = deepcopy(outer.annual)
                annual.main_seed_rankings = {k: list(v) for k, v in rankings.items()}
                seeds = main_seeds_after_prelim(
                    repo, annual, outer.main_entrant_school_ids,
                    [m for group in outer.qualifier_groups for m in group.to_matches()],
                )
            else:
                seeds = choose_seeds(rules, rankings, runtime.entrant_school_ids,
                                     base_seed=season.rng_seed, namespace=cid)
        seed_set = set(seeds)
        total = runtime.total_rounds
        # シード校が別々のブロックにいる回戦（それより前に当たれば決まりに反する）。
        # 途中で抽選し直す回戦からは数えない
        separated = total - (len(seeds) - 1).bit_length() + 1 if seeds else 0
        redraw = getattr(runtime, "redraw_rounds", {}) or {}
        if redraw:
            separated = min(separated, min(redraw))
        reached = defaultdict(set)
        meetings = inside = 0
        for match in runtime.matches.values():
            teams = {match.team1, match.team2} - {""}
            reached[match.round_no] |= teams
            if len(teams & seed_set) == 2:
                meetings += match.round_no < total - 2
                inside += match.round_no < separated
        out.append({
            "competition_id": cid,
            "applied": applied,
            "seeds": len(seeds),
            "seed_ids": list(seeds),
            "meetings_before_qf": meetings,
            "meetings_inside_blocks": inside,
            "best8": len(seed_set & reached.get(total - 2, set())),
            "best4": len(seed_set & reached.get(total - 1, set())),
        })
    return out


REGION_NAMES = {"REG01": "北海道", "REG02": "東北", "REG03": "関東", "REG04": "東京", "REG05": "北信越",
                "REG06": "東海", "REG07": "近畿", "REG08": "中国", "REG09": "四国", "REG10": "九州"}


def regional_rows(season, kind: str) -> list[dict]:
    """地区大会ごとの開催県・出場校・組み合わせ。北海道・東京（県大会と同じ大会）は除く。"""
    from .regional_draw import draw_report

    repo = season.repo
    hosts = getattr(season, "regional_hosts", {}) or {}
    rules = getattr(season, "regional_draw_rules", {}) or {}
    relaxed = {item["competition_id"]: item.get("relaxed", 0) for item in season.history
               if item.get("action") == "regional_draw"}
    from .paths import resolve_data_file

    names = {r["prefecture_code"]: r["prefecture_name"]
             for r in repo._read(resolve_data_file(repo.data_dir, "prefectures.csv"))}
    out = []
    for cid, scheduled in sorted(season.competitions.items()):
        competition = repo.competitions.get(cid, {})
        if competition.get("competition_type") != kind or not scheduled.is_complete:
            continue
        if not season.regional_feeder_rules.get(cid):
            continue
        runtime = getattr(scheduled.runtime, "main_runtime", None) or scheduled.runtime
        slots = list(getattr(runtime, "initial_slots", ()) or ())
        entrants = list(runtime.entrant_school_ids)
        classes, prefecture_of = season.regional_entrant_classes(cid, entrants)
        report = draw_report(slots, classes, prefecture_of)
        counts = Counter(names.get(prefecture_of[s], prefecture_of[s]) for s in entrants)
        host = hosts.get(cid, "")
        out.append({
            "competition_id": cid,
            "region": REGION_NAMES.get(competition.get("region_id"), cid),
            "host": names.get(host, host),
            "entrants": len(entrants),
            "by_prefecture": dict(sorted(counts.items())),
            "forbids_rank1": "rank1-rank1" in (rules.get(cid, {}).get("first_game_forbid") or ""),
            "relaxed": relaxed.get(cid, 0),
            **report,
        })
    return out


FINISH_LABELS = {1: "優勝", 2: "準優勝", 4: "4強", 8: "8強", 16: "16強"}


def selection_by_region(season, senbatsu) -> dict[str, dict[str, int]]:
    """選抜の出場校の秋季地区大会の到達点（地区 → 到達点 → 校数）。出ていない学校は「外」。"""
    from .seed_draw import best_of

    repo = season.repo
    finish, region_of = {}, {}
    for cid, scheduled in season.competitions.items():
        competition = repo.competitions.get(cid, {})
        if competition.get("competition_type") != "autumn_regional" or not scheduled.is_complete:
            continue
        run = scheduled.to_competition_run()
        ranking = run.outcome.final_ranking_school_ids if run.outcome else []
        region = REGION_NAMES.get(competition.get("region_id"), cid)
        main = set(getattr(scheduled.runtime, "main_entrant_school_ids", ()) or run.entrant_school_ids)
        for position, school_id in enumerate(ranking):
            if school_id in main:
                finish.setdefault(school_id, best_of(position))
                region_of.setdefault(school_id, region)
    out: dict[str, Counter] = defaultdict(Counter)
    for school_id in senbatsu:
        label = FINISH_LABELS.get(finish.get(school_id), "外") if school_id in finish else "外"
        out[region_of.get(school_id, "外")][label] += 1
    return {region: dict(counts) for region, counts in sorted(out.items())}


def competition_kinds(repo):
    """大会IDから大会の種類（年度の付いたIDは元の大会の種類）。"""
    types = {cid: c.get("competition_type") for cid, c in repo.competitions.items()}
    cache = {}

    def kind_of(cid: str) -> str:
        if cid not in cache:
            cache[cid] = types.get(cid) or next(
                (t for key, t in types.items() if cid.startswith(key)), "?")
        return cache[cid]
    return kind_of


def prefectural_entry_scope(repo):
    """大会ID → （summer・spring・autumn, 都道府県）。県大会は ``prefectural_competition_index_2026.csv``
    （東京の秋・北海道の春秋は地区大会の大会を県大会として使う）、夏は地方大会の都道府県。
    ほかの大会は (None, "")。年度の付いたIDは元の大会で引く。"""
    from .paths import resolve_data_file

    scopes = {cid: ("summer", c.get("prefecture_code", ""))
              for cid, c in repo.competitions.items() if c.get("competition_type") == LOCAL}
    with resolve_data_file(repo.data_dir, "prefectural_competition_index_2026.csv").open(
            encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            scopes[row["competition_id"]] = (row["season_segment"], row["prefecture_code"])
    cache = {}

    def entry_scope(cid: str):
        if cid not in cache:
            cache[cid] = scopes.get(cid) or next(
                (v for key, v in scopes.items() if cid.startswith(key)), (None, ""))
        return cache[cid]
    return entry_scope


def roster_rows(book, year: int):
    from game_core.roster_book import SCALARS

    for school in book.schools(year):
        for player in book.roster(year, school).players:
            values = book.state(player).values
            yield (player.academic_year, player.primary_position == "P",
                   {name: values[i] for i, name in enumerate(SCALARS)})


def ability_distribution(book, year, group_of, ranks, groups, bands, *, autumn=False) -> dict:
    """入学年度が異なる学年の基礎能力を同じ日に比較する。球速はランク集計から除く。"""
    from game_core.roster_size import bench_score, roster_size_model

    abilities = defaultdict(Counter)
    players = defaultdict(Counter)
    top_nine = Counter()
    best = Counter()
    private_a = Counter()
    bench = {**roster_size_model().config["bench"], "grade_bonus": 0}
    for school in book.schools(year):
        scores = []
        elite = group_of(school) == "私立" and ranks.get(school) in ("S", "A")
        for player in book.roster(year, school).players:
            snapshot = book.base_ability(player)
            grade = player.academic_year
            pitcher = player.primary_position == "P"
            main = MAIN_PITCHER if pitcher else MAIN_BATTER
            values_main = [getattr(snapshot, name) for name in main]
            has_a = any(bands["A"] <= value < bands["S"] for value in values_main)
            has_b = max(values_main) >= bands["B"]
            for age in ("all", str(grade)):
                count = players[(age, "pitcher" if pitcher else "fielder")]
                count["players"] += 1
                count["a"] += has_a
                count["b"] += has_b
            if elite and grade in (1, 2):
                private_a[grade] += has_a
            if autumn and grade in (1, 2):
                scores.append((bench_score(snapshot, {"bench": bench}), grade))
            for names in groups.values():
                for name in names:
                    if name in ("pitch_quality", "pitch_command"):
                        field = name.removeprefix("pitch_")
                        values = (getattr(pitch, field) for pitch in snapshot.pitch_repertoire)
                    else:
                        values = (getattr(snapshot, name),)
                    for value in values:
                        if value is None:
                            continue
                        for age in ("all", str(grade)):
                            count = abilities[(age, name)]
                            count["samples"] += 1
                            count["total"] += value
                            if name != "velocity_kmh":
                                count["a"] += bands["A"] <= value < bands["S"]
                                count["b"] += value >= bands["B"]
                                count["s"] += value >= bands["S"]
        if scores:
            # 能力が同点なら上級生を先に数える。
            best[max(scores)[1]] += 1
            top_nine.update(grade for _, grade in sorted(scores, reverse=True)[:9])

    out = {"abilities": {}, "players": {}, "first_to_third_growth": {}}
    means = {}
    for (age, name), count in abilities.items():
        samples = count["samples"]
        means[age, name] = count["total"] / samples
        row = {"samples": samples, "mean": means[age, name]}
        if name != "velocity_kmh":
            row.update({f"{key}_share": count[key] / samples for key in ("a", "b", "s")})
        out["abilities"].setdefault(name, {})[age] = row
    for group, names in groups.items():
        # km/h は能力値の増分と単位が異なるため、種類別の点数の平均から除く。
        gains = [means["3", name] - means["1", name] for name in names
                 if name != "velocity_kmh" and ("3", name) in means and ("1", name) in means]
        if gains:
            out["first_to_third_growth"][group] = statistics.mean(gains)
    for (age, role), count in players.items():
        total = count["players"]
        out["players"].setdefault(role, {})[age] = {
            "players": total, "a_share": count["a"] / total, "b_share": count["b"] / total,
        }
    out["elite_private_a"] = {"1": private_a[1], "2": private_a[2],
                             "first_vs_second_share": private_a[1] / private_a[2] if private_a[2] else None}
    if autumn and best:
        out["autumn_team"] = {"first_year_top_nine_share": top_nine[1] / top_nine.total(),
                              "first_year_best_share": best[1] / best.total()}
    return out


def third_year_shapes(batters_by_school, pitchers_by_school, pitcher_types) -> dict:
    """3年の能力の形。尖りは全国で標準化し、相関は学校の平均との差から求める。"""
    batters = [values for school in batters_by_school.values() for values in school]
    columns = list(zip(*batters))
    means = [statistics.mean(column) for column in columns]
    scales = [statistics.pstdev(column) for column in columns]
    standout = Counter()
    batter_index = {name: MAIN_BATTER.index(name) for name in ("power", "speed", "fielding")}
    balanced_indices = tuple(MAIN_BATTER.index(name) for name in BALANCED_BATTER)
    for values in batters:
        z = [(v - m) / sd if sd else 0.0 for v, m, sd in zip(values, means, scales)]
        total_z = sum(z)
        for name, index in batter_index.items():
            standout[name] += z[index] > 1.3 and total_z - z[index] <= 0
        standout["balanced"] += statistics.pstdev(z[i] for i in balanced_indices) < 0.4
    return {
        "third_year_fielders": len(batters),
        "standout": {f"{name}_share": standout[name] / len(batters) if batters else None
                     for name in (*batter_index, "balanced")},
        "batter_correlations": within_school_correlations(batters_by_school.values(), MAIN_BATTER),
        "pitcher_correlations": within_school_correlations(pitchers_by_school.values(), PITCHER_SHAPE),
        "pitcher_types": pitcher_types,
    }


def within_school_correlations(schools, names) -> dict:
    """学校内で中心化した能力をまとめて Pearson の相関を出す。"""
    pairs = tuple(combinations(range(len(names)), 2))
    variances = [0.0] * len(names)
    covariance = Counter()
    for players in schools:
        if len(players) < 2:
            continue
        columns = []
        for i, column in enumerate(zip(*players)):
            mean = statistics.mean(column)
            centered = [v - mean for v in column]
            columns.append(centered)
            variances[i] += sum(v * v for v in centered)
        for i, j in pairs:
            covariance[i, j] += sum(x * y for x, y in zip(columns[i], columns[j]))
    return {f"{names[i]}:{names[j]}": covariance[i, j] / math.sqrt(variances[i] * variances[j])
            if variances[i] and variances[j] else None for i, j in pairs}


def roster_shapes(book, year: int) -> dict:
    from game_core.roster_book import SCALARS

    generator = book.ability_generator
    batter_offsets = [SCALARS.index(name) for name in MAIN_BATTER]
    pitcher_offsets = [SCALARS.index(name) for name in PITCHER_SHAPE]
    batters, pitchers = defaultdict(list), defaultdict(list)
    types = {kind: dict.fromkeys(("players", *MAIN_PITCHER), 0)
             for kind in generator.params["player_types"]["pitcher"]}
    for school in book.schools(year):
        for player in book.roster(year, school).players:
            if player.academic_year != 3:
                continue
            values = book.state(player).values
            if player.primary_position == "P":
                abilities = tuple(values[i] for i in pitcher_offsets)
                pitchers[school].append(abilities)
                # 入学時と同じ乱数列で型を引き直す。名簿に保存した成長後の値を集計する。
                kind = generator.generate(player, year, book.career_seed, is_prospect=False).pitcher_type
                cell = types[kind]
                cell["players"] += 1
                for name, value in zip(MAIN_PITCHER, abilities):
                    cell[name] += value >= 90
            else:
                batters[school].append(tuple(values[i] for i in batter_offsets))
    return third_year_shapes(batters, pitchers, types)


BREAKING_COUNT_BANDS = ("0", "1", "2", "3", "4+")


def _breaking_band(count: int) -> str:
    return BREAKING_COUNT_BANDS[min(count, len(BREAKING_COUNT_BANDS) - 1)]


def pitch_mix(book, year: int) -> dict:
    """投手の球種（7月1日の名簿）：投げる腕（R・L・all）・学年（1〜3・all）ごとに、球種ごとに持っている
    投手の割合、変化球の数の分布、ストレートの割合の分布、一番使う変化球が変化球に占める割合（変化球が
    1つ以上の投手 ``all`` と2つ以上の投手 ``two_plus``）。"""
    holders = defaultdict(Counter)
    counts = defaultdict(Counter)
    pitchers = Counter()
    fastball = defaultdict(list)
    main_share = defaultdict(list)
    for school in book.schools(year):
        for player in book.roster(year, school).players:
            if player.primary_position != "P":
                continue
            pitches = book.base_ability(player).pitch_repertoire
            breaking = [p for p in pitches if p.pitch_type != "four_seam"]
            four_seam = sum(p.usage for p in pitches if p.pitch_type == "four_seam")
            breaking_usage = sum(p.usage for p in breaking)
            main = max((p.usage for p in breaking), default=0) / breaking_usage if breaking_usage else None
            for hand in (player.throws, "all"):
                for grade in (str(player.academic_year), "all"):
                    key = (hand, grade)
                    pitchers[key] += 1
                    holders[key].update(p.pitch_type for p in breaking)
                    counts[key][_breaking_band(len(breaking))] += 1
                    fastball[key].append(four_seam)
                    if main is not None:
                        main_share[key + ("all",)].append(main)
                        if len(breaking) >= 2:
                            main_share[key + ("two_plus",)].append(main)
    types = [t for t in book.pitch_types() if t != "four_seam"]
    out = {"pitchers": {}, "holding": {}, "breaking_count": {}, "fastball": {}, "main_breaking_share": {}}
    for (hand, grade), total in sorted(pitchers.items()):
        out["pitchers"].setdefault(hand, {})[grade] = total
        out["holding"].setdefault(hand, {})[grade] = {t: round(holders[hand, grade][t] / total, 4) for t in types}
        cell = {band: round(counts[hand, grade][band] / total, 4) for band in BREAKING_COUNT_BANDS[1:]}
        cell["mean"] = round(sum(holders[hand, grade].values()) / total, 3)
        out["breaking_count"].setdefault(hand, {})[grade] = cell
    for (hand, grade), values in sorted(fastball.items()):
        ordered = sorted(values)
        out["fastball"].setdefault(hand, {})[grade] = {
            "mean": round(statistics.mean(ordered), 2),
            "p10": ordered[int(0.1 * len(ordered))], "p90": ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))],
            "under_40_share": round(sum(v < 40 for v in ordered) / len(ordered), 4),
            "over_70_share": round(sum(v > 70 for v in ordered) / len(ordered), 4),
        }
    for (hand, grade, scope), values in sorted(main_share.items()):
        out["main_breaking_share"].setdefault(scope, {}).setdefault(hand, {})[grade] = round(statistics.mean(values), 4)
    return out


def format_pitch_mix(mix: dict) -> list[str]:
    from .screen.player_views import PITCH_LABELS

    lines = []
    for hand, label in (("R", "右投げ"), ("L", "左投げ")):
        holding = mix["holding"].get(hand, {}).get("3")
        count = mix["breaking_count"].get(hand, {}).get("3")
        if not holding or not count:
            continue
        lines.append(f"  3年の投手の球種（{label} {mix['pitchers'][hand]['3']}人）: " + " / ".join(
            f"{PITCH_LABELS.get(t, t)} {v:.0%}" for t, v in holding.items()))
        lines.append("    変化球の数 " + " / ".join(f"{band}:{count[band]:.0%}" for band in BREAKING_COUNT_BANDS[1:])
                     + f"（平均 {count['mean']}）")
    for hand, label in (("all", "全体"), ("R", "右投げ"), ("L", "左投げ")):
        third = mix["fastball"].get(hand, {}).get("3")
        if not third:
            continue
        main = mix["main_breaking_share"].get("all", {}).get(hand, {}).get("3")
        lines.append(f"  3年の投手のストレートの割合（{label}）: 平均 {third['mean']}% / 下位10% {third['p10']}% / "
                     f"上位10% {third['p90']}% / 40%未満 {third['under_40_share']:.1%} / 70%超 {third['over_70_share']:.1%}"
                     + (f" / 一番使う変化球が変化球に占める割合 {main:.0%}" if main is not None else ""))
    return lines


RANK_ORDER = "SABCDE"


def _rank_key(label: str):
    return (label[:2], RANK_ORDER.index(label[2:]) if label[2:] in RANK_ORDER else 9)


def _spread(values, *, digits=1) -> dict:
    ordered = sorted(values)

    def at(share):
        return ordered[min(len(ordered) - 1, int(share * len(ordered)))]

    return {"n": len(ordered), "mean": round(statistics.mean(ordered), digits),
            "p10": at(0.1), "p90": at(0.9)}


def coach_reputation_distribution(values) -> dict:
    return {**_spread(values), "min": min(values), "max": max(values),
            "above_60": sum(value > 60 for value in values),
            "at_least_70_share": round(sum(value >= 70 for value in values) / len(values), 4)}


def initial_coach_reputation(book, reputation) -> dict:
    shares = reputation.percentile_shares()
    ranks, tenures = defaultdict(list), defaultdict(list)
    for school, cid in book.active_by_school.items():
        coach = book.coaches[cid]
        rank = reputation.rank_for_share(shares[school]) if school in shares else "ランクなし"
        ranks[rank].append(coach.reputation)
        tenure = book.first_year - coach.appointment_year + 1
        band = "1〜3年" if tenure <= 3 else "4〜9年" if tenure < 10 else "10年以上"
        tenures[band].append(coach.reputation)
    return {
        "all": coach_reputation_distribution([value for values in ranks.values() for value in values]),
        "by_rank": {key: coach_reputation_distribution(values) for key, values in ranks.items()},
        "by_tenure": {key: coach_reputation_distribution(values) for key, values in tenures.items()},
    }


def coach_career_distribution(book, year) -> dict:
    active = [book.coaches[cid] for cid in book.active_by_school.values()]
    by_age, by_career_years = defaultdict(list), defaultdict(list)
    for coach in active:
        age = year - coach.birth_year
        career_years = book.career_years(coach, year)
        by_age["70歳以上" if age >= 70 else "65〜69歳" if age >= 65 else "64歳以下"].append(coach)
        by_career_years["1〜10年" if career_years <= 10 else "11年以上"].append(coach)

    def abilities(coaches):
        return {field: _spread((getattr(coach, field) for coach in coaches), digits=2)
                for field in ("development", "player_eye")}

    return {"all": abilities(active), "by_age": {band: abilities(coaches) for band, coaches in by_age.items()},
            "by_career_years": {band: abilities(coaches) for band, coaches in by_career_years.items()}}


def run_coach_personnel(seed: int, until: date) -> dict:
    """試合・選手生成を省き、4月1日の能力更新と監督人事を進める。"""
    from game_core.annual_reputation import AnnualReputation
    from game_core.coaches import CoachBook
    from .repository import DataRepository

    repo = DataRepository(ROOT / "data")
    reputation = AnnualReputation(ROOT, seed)
    book = CoachBook.generate(ROOT, (repo.team(sid) for sid in repo.schools), seed, reputation=reputation)
    report = {"initial_reputation": initial_coach_reputation(book, reputation), "successors": {}}
    report["career"] = {book.first_year: coach_career_distribution(book, book.first_year)}
    successors = []
    for year in range(book.first_year + 1, until.year + 1):
        day = date(year, 4, 1)
        if day > until:
            break
        start = len(book.events)
        book.update_career(day)
        book.update(day, repo)
        report["career"][year] = coach_career_distribution(book, year)
        values = [book.coaches[event.coach_id].reputation for event in book.events[start:]
                  if event.kind == "appointment"]
        if values:
            report["successors"][year] = coach_reputation_distribution(values)
            successors.extend(values)
    if successors:
        report["all_successors"] = coach_reputation_distribution(successors)
    return report


def size_rows(book, year: int, repo):
    """4月1日の全校の (設置者, 評判のランク, 学年ごとの人数)。ランクはその日の評判（画面と同じ）。"""
    reputation = getattr(book, "reputation", None)
    for school in book.school_ids:
        counts = Counter(p.academic_year for p in book.roster(year, school).players)
        rank = reputation.rank(school) if reputation is not None else ""
        yield (repo.ownership_type(school), rank, {g: counts.get(g, 0) for g in (1, 2, 3)})


def intake_rows(book, year: int) -> dict[str, tuple]:
    """学校 → (その年度の新入生の入部品質 z, 有望な新入生の人数, 新入生の主な能力の平均)。
    主な能力は野手が MAIN_BATTER、投手が MAIN_PITCHER（名簿の 1〜100 の能力）。"""
    from game_core.roster_book import SCALARS

    generator = book.ability_generator
    out = {}
    for school in book.school_ids:
        profile = generator.intake_model.profile(school_id=school, entry_year=year, base_seed=book.career_seed)
        values = []
        for player in book.roster(year, school).players:
            if player.entry_year != year:
                continue
            state = book.state(player).values
            names = MAIN_PITCHER if player.primary_position == "P" else MAIN_BATTER
            values.append(statistics.mean(state[SCALARS.index(name)] or 0 for name in names))
        out[school] = (profile.intake_quality_z, len(book.prospect_assignments(year, school)),
                       round(statistics.mean(values), 2) if values else None)
    return out


def recruitment_summary(book, year: int) -> dict:
    """4月1日の新入生と、旧抽選から得た供給数、確定済みの全国割当。"""
    generator = book.ability_generator
    totals = Counter()
    for school in book.school_ids:
        roster = book.roster(year, school)
        capacity = sum(player.entry_year == year for player in roster.players)
        profile = generator.intake_model.profile(school_id=school, entry_year=year, base_seed=book.career_seed)
        drawn = generator.prospect_count(profile, book.career_seed)
        assigned = len(book.prospect_assignments(year, school))
        totals.update({"freshmen": capacity, "prospect_drawn": drawn,
                       "prospect_supply": min(drawn, capacity), "prospect_assigned": assigned,
                       "schools_with_prospects": int(assigned > 0)})
    return dict(totals)


SITUATIONS = {
    (0, "first"): "無死一塁", (0, "second"): "無死二塁", (0, "first_second"): "無死一二塁",
    (1, "first"): "一死一塁",
}


def composure_band(value) -> str:
    value = 50 if value is None else value
    return next(label for low, label in reversed(COMPOSURE_BANDS) if value >= low)


class SnapshotSizes:
    """大会開始時の値の大きさと取った時間（このコマンドは保存しないので、セーブのときと同じく
    状態から手放し、都道府県の大会は終わったら選手の行を絞った大きさを数える）。"""

    def __init__(self):
        self.seconds: dict[int, float] = defaultdict(float)
        self.years: dict[int, dict] = {}
        self.held: dict[str, dict] = {}

    def wrap(self, state) -> None:
        taker = state.snapshot_taker
        if taker is None:
            return

        def timed(career):
            from .school_year import school_year_of

            started = time.perf_counter()
            taker(career)
            self.seconds[school_year_of(career.current_date)] += time.perf_counter() - started

        state.snapshot_taker = timed

    def collect(self, state) -> None:
        from .competition_snapshots import best8_schools, kept_players

        for row in state.pending_snapshots.values():
            year = self.years.setdefault(row["year"], {
                "competitions": 0, "school_bytes": 0, "player_bytes_taken": 0, "player_bytes_kept": 0,
                "peak_held_bytes": 0})
            year["competitions"] += 1
            year["school_bytes"] += len(row["schools"])
            year["player_bytes_taken"] += len(row["players"])
            if row["prune"]:
                self.held[f"{row['year']}:{row['competition_id']}"] = row
            else:
                year["player_bytes_kept"] += len(row["players"])
        state.pending_snapshots = {}
        for key, row in list(self.held.items()):
            season = state.seasons.get(row["year"])
            keep = best8_schools(season, row["competition_id"]) if season is not None else None
            if keep is not None:
                self.years[row["year"]]["player_bytes_kept"] += len(kept_players(row["players"], keep))
                del self.held[key]
        held = sum(len(row["players"]) for row in self.held.values())
        for row in self.held.values():
            year = self.years[row["year"]]
            year["peak_held_bytes"] = max(year["peak_held_bytes"], held)

    def summary(self) -> dict[int, dict]:
        return {year: {**row, "seconds": round(self.seconds.get(year, 0.0), 1)} for year, row in self.years.items()}


class PitcherUsage:
    """初戦の投手陣でのエースと、実際に野手が投げたチーム試合数。"""

    def __init__(self):
        self.aces = {}
        self.team_games = defaultdict(Counter)
        self.fielder_games = defaultdict(Counter)

    def add_match(self, match_input, result, kind):
        year = match_input.reference_year
        pitched = {(p.school_id, p.player_id) for p in result.pitcher_stats if p.batters_faced}
        for team in (match_input.team1, match_input.team2):
            players = team.player_abilities
            registered = team.registered_player_ids
            size = len(registered) if registered is not None else len(players)
            fielder_pitched = any(p.primary_position != "P" and (team.school_id, p.player_id) in pitched
                                  for p in players)
            for scope in ("all", "small_bench") if size <= 17 else ("all",):
                self.team_games[year][scope] += 1
                self.fielder_games[year][scope] += fielder_pitched
            key = (year, match_input.competition_id, team.school_id)
            if kind == KOSHIEN and key not in self.aces:
                ace_id = team.team_strength.pitching_staff.ace_player_id
                self.aces[key] = next((p.throws for p in players
                                       if p.player_id == ace_id and p.primary_position == "P"), None)

    def summary(self):
        aces = defaultdict(Counter)
        for (year, _, _school), side in self.aces.items():
            if side is not None:
                aces[year][side] += 1
        return {
            year: {
                "fielder_pitching": {
                    scope: {"team_games": n, "with_fielder_pitching": self.fielder_games[year][scope],
                            "share": self.fielder_games[year][scope] / n}
                    for scope, n in games.items()
                },
                **({"koshien_ace_hands": {"aces": aces[year].total(), "left_aces": aces[year]["L"],
                                         "throws_left_share": aces[year]["L"] / aces[year].total()}}
                   if aces[year] else {}),
            }
            for year, games in self.team_games.items()
        }


class SituationCounter:
    """作戦の判断を場面ごとに数える（このコマンドの中だけで試合の計算を包む）。

    あわせて、重盗・本盗の数（盗塁の判断の結果から）と、投手の度胸の帯ごとのピンチ・終盤の接戦と
    それ以外の被打率（打席の場面の判断と、打席の結果の球数の計算から）を数える。"""

    def __init__(self, kind_of, overall_weights=None, reference_abilities: Path | None = None):
        self.kind_of = kind_of
        self.pitcher_usage = PitcherUsage()
        self.year = None
        self.kind = None
        self.counts = defaultdict(Counter)   # (年度, 全試合／夏の甲子園, 場面) → 打席・作戦
        self.steals = defaultdict(Counter)   # 年度 → 重盗・本盗（試み・成功）
        self.pressure = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # 年度 → (場面, 帯) → [打数, 安打]
        self.pressed = False
        self.fielding = defaultdict(Counter)  # 年度 → 守備位置・帯ごとの打球・単打・失策
        self.hits = defaultdict(Counter)  # 年度・大会区分 → 安打と内野安打
        self.overall_weights = overall_weights
        self.strength_predictions = defaultdict(lambda: defaultdict(Counter))
        self.strength_comparisons = defaultdict(Counter)
        self.strength_evaluators = ()
        if reference_abilities is not None:
            from game_core.team_strength import TeamStrengthGenerator

            self.strength_evaluators = (
                TeamStrengthGenerator(reference_abilities),
                TeamStrengthGenerator(ROOT / "config" / "abilities"),
            )
        self.blowout = defaultdict(Counter)   # 年度 → 大差で勝っている側の打席・作戦・盗塁の試み

    def _add_strength_prediction(self, match_input, winner_id):
        from .screen.school_views import school_overall

        first, second = match_input.team1, match_input.team2
        gap = round(school_overall(first.team_strength, self.overall_weights)
                    - school_overall(second.team_strength, self.overall_weights), 1)
        rows = self.strength_predictions[match_input.reference_year]
        rows["all"]["games"] += 1
        if not winner_id:
            rows["all"]["draws"] += 1
        elif gap == 0:
            rows["all"]["equal_strength"] += 1
        else:
            difference = abs(gap)
            band = "0–2" if difference < 2 else "2–5" if difference < 5 else "5–10" if difference < 10 else "10+"
            correct = winner_id == (first.school_id if gap > 0 else second.school_id)
            for name in ("all", band):
                rows[name]["predicted"] += 1
                rows[name]["correct"] += correct

        if self.strength_evaluators:
            paired = self.strength_comparisons[match_input.reference_year]
            paired["games"] += 1
            if winner_id:
                forecast = []
                for evaluator in self.strength_evaluators:
                    a = school_overall(evaluator.generate(first.lineup_abilities), self.overall_weights)
                    b = school_overall(evaluator.generate(second.lineup_abilities), self.overall_weights)
                    forecast.append(first.school_id if a > b else second.school_id if a < b else None)
                if all(forecast):
                    paired["predicted"] += 1
                    paired["reference_correct"] += forecast[0] == winner_id
                    paired["correct"] += forecast[1] == winner_id

    @contextmanager
    def watching(self):
        from game_core.match_simulator import MatchSimulator

        simulate, choose = MatchSimulator.simulate, MatchSimulator._choose_tactic
        attempt, under, pitches = (MatchSimulator._attempt_steal,
                                   getattr(MatchSimulator, "_under_pressure", None), MatchSimulator._pitches)
        field = getattr(MatchSimulator, "_field_ball", None)
        counter = self

        def easing(sim, kwargs):
            check = getattr(sim, "_easing_off", None)
            return check is not None and check(kwargs.get("inning", 0), kwargs.get("margin", 0))

        def watched_attempt(sim, *, bases, **kwargs):
            result = attempt(sim, bases=bases, **kwargs)
            if result and easing(sim, kwargs):
                counter.blowout[counter.year]["steal_attempts"] += 1
            if result:
                row = counter.steals[counter.year]
                lead = result[0]
                kind = ("home_steal" if lead[1] == 2 else
                        "double_steal" if lead[1] == 1 and bases[0] is not None else None)
                if kind is not None:
                    row[kind] += 1
                    row[f"{kind}_success"] += lead[2] == "sb"
            return result

        def watched_under(sim, bases, inning, margin):
            counter.pressed = under(sim, bases, inning, margin)
            return counter.pressed

        def watched_pitches(sim, event_type, rng, pitcher=None, batter=None):
            if pitcher is not None and bool(sim.event_catalog[event_type]["counts_as_at_bat"]):
                cell = counter.pressure[counter.year][
                    ("pressure" if counter.pressed else "other", composure_band(pitcher.composure))]
                cell[0] += 1
                cell[1] += event_type in HITS
            return pitches(sim, event_type, rng, pitcher, batter)

        def watched_simulate(sim, match_input, *args, **kwargs):
            counter.year = match_input.reference_year
            counter.kind = counter.kind_of(match_input.competition_id)
            result = simulate(sim, match_input, *args, **kwargs)
            counter.pitcher_usage.add_match(match_input, result, counter.kind)
            if counter.overall_weights is not None:
                counter._add_strength_prediction(match_input, result.winner_id)
            hits = 0
            infield_hits = 0
            for event in result.events:
                if event.event_type in HITS:
                    hits += 1
                    infield_hits += any(key == "infield_hit" for key, _ in event.metadata)
            for scope in ("all", "koshien") if counter.kind == KOSHIEN else ("all",):
                row = counter.hits[(counter.year, scope)]
                row["hits"] += hits
                row["infield_hits"] += infield_hits
            return result

        def watched_choose(sim, *, bases, outs, **kwargs):
            tactic = choose(sim, bases=bases, outs=outs, **kwargs)
            if easing(sim, kwargs):
                counter.blowout[counter.year]["plate_appearances"] += 1
                counter.blowout[counter.year]["tactics"] += tactic is not None
            name = SITUATIONS.get((outs, MatchSimulator._runner_shape(bases))) if bases[2] is None else None
            if name is not None:
                for scope in ("all", "koshien") if counter.kind == KOSHIEN else ("all",):
                    row = counter.counts[(counter.year, scope, name)]
                    row["plate_appearances"] += 1
                    row[tactic or "none"] += 1
            return tactic

        MatchSimulator.simulate, MatchSimulator._choose_tactic = watched_simulate, watched_choose
        def watched_field(sim, event_type, **kwargs):
            result, fielded = field(sim, event_type, **kwargs)
            if fielded is not None and result in ("single", "field_out", "reached_on_error"):
                row = counter.fielding[counter.year]
                band = next(label for low, label in reversed(FIELDING_BANDS) if fielded.skill >= low)
                primary = "primary" if fielded.primary_position else "out_of_position"
                for key in (f"pos:{fielded.position}", f"band:{band}", f"apt:{primary}", "all"):
                    row[f"{key}:balls"] += 1
                    row[f"{key}:single"] += result == "single"
                    row[f"{key}:error"] += result == "reached_on_error"
            return result, fielded

        # 変更の前の版（度胸・重盗・守備のない版）と比べるときは、ないものを包まない
        h1 = under is not None
        if h1:
            MatchSimulator._attempt_steal, MatchSimulator._under_pressure = watched_attempt, watched_under
            MatchSimulator._pitches = watched_pitches
        if field is not None:
            MatchSimulator._field_ball = watched_field
        try:
            yield self
        finally:
            MatchSimulator.simulate, MatchSimulator._choose_tactic = simulate, choose
            if field is not None:
                MatchSimulator._field_ball = field
            if h1:
                MatchSimulator._attempt_steal, MatchSimulator._under_pressure = attempt, under
                MatchSimulator._pitches = pitches

    def play_summary(self) -> dict:
        """年度 → 重盗・本盗の数と、度胸の帯ごとの被打率。"""
        out = defaultdict(dict)
        for year, bands in self.strength_predictions.items():
            out[year]["strength_prediction"] = {
                name: {"games": row.get("games", row["predicted"]), "draws": row["draws"],
                       "equal_strength": row["equal_strength"], "predicted": row["predicted"],
                       "correct": row["correct"], "accuracy": row["correct"] / row["predicted"] if row["predicted"] else None}
                for name, row in bands.items()
            }
        for year, row in self.strength_comparisons.items():
            predicted = row["predicted"]
            out[year]["strength_prediction_comparison"] = {
                "games": row["games"], "predicted": predicted,
                "reference_correct": row["reference_correct"], "correct": row["correct"],
                "reference_accuracy": row["reference_correct"] / predicted if predicted else None,
                "accuracy": row["correct"] / predicted if predicted else None,
            }
        for year, row in self.steals.items():
            out[year]["steals"] = dict(sorted(row.items()))
        for (year, scope), row in self.hits.items():
            out[year].setdefault("infield_hits", {})[scope] = {
                **row, "share": round(row["infield_hits"] / row["hits"], 4) if row["hits"] else 0.0,
            }
        for year, row in self.fielding.items():
            total_errors = row["all:error"]
            out[year]["fielding"] = {
                key: {"balls": row[f"{key}:balls"],
                      "single_rate": round(row[f"{key}:single"] / row[f"{key}:balls"], 4),
                      "error_rate": round(row[f"{key}:error"] / row[f"{key}:balls"], 4),
                      **({"error_share": round(row[f"{key}:error"] / total_errors, 3)}
                         if key.startswith("pos:") and total_errors else {})}
                for key in ([f"pos:{p}" for p in FIELDING_POSITIONS]
                            + [f"band:{label}" for _, label in FIELDING_BANDS]
                            + ["apt:primary", "apt:out_of_position", "all"])
                if row[f"{key}:balls"]
            }
        for year, row in self.blowout.items():
            out[year]["blowout"] = {key: row[key] for key in ("plate_appearances", "tactics", "steal_attempts")}
        for year, cells in self.pressure.items():
            out[year]["composure"] = {f"{scene}:{band}": {"at_bats": ab, "average": round(h / ab, 3)}
                                      for (scene, band), (ab, h) in sorted(cells.items()) if ab}
        return dict(out)

    def summary(self) -> dict:
        out = defaultdict(dict)
        for (year, scope, name), row in sorted(self.counts.items()):
            n = row["plate_appearances"]
            out[year].setdefault(scope, {})[name] = {
                "plate_appearances": n,
                "bunt": round(row["bunt"] / n, 3),
                "hit_and_run": round(row["hit_and_run"] / n, 3),
            }
        return dict(out)


class HandLookup:
    """選手ID → 打つ側と打撃の能力（名簿から。学校・年度ごとに1回だけ引く。能力は年度ごとに、その年度で
    最初に引いた日の値）。"""

    def __init__(self):
        self.bats: dict[str, str] = {}
        self.batting: dict[tuple[int, str], tuple[int, int]] = {}   # (年度, 選手ID) → (走力, パワー)
        self.loaded: set[tuple[int, int, str]] = set()               # (年度, 名簿の年度, 学校)

    def abilities(self, book, year: int, school_ids, player_id: str) -> tuple[int, int] | None:
        """(走力, パワー)。``school_ids`` は探す学校の順（連合チームは代表校と構成校）。"""
        for school_id in school_ids:
            if (year, player_id) in self.batting:
                break
            self.lookup(book, year, school_id, player_id)
        return self.batting.get((year, player_id))

    def side(self, book, year: int, school_ids, player_id: str) -> str | None:
        """打つ側。``school_ids`` は探す学校の順（連合チームは代表校と構成校）。"""
        for school_id in school_ids:
            if player_id in self.bats:
                break
            self.lookup(book, year, school_id, player_id)
        return self.bats.get(player_id)

    def lookup(self, book, year: int, school_id: str, player_id: str) -> str | None:
        from game_core.roster_book import SCALARS

        speed, power = SCALARS.index("speed"), SCALARS.index("power")
        for each in (year, year - 1):
            if (year, player_id) in self.batting:
                break
            if (year, each, school_id) in self.loaded:
                continue
            self.loaded.add((year, each, school_id))
            try:
                players = book.roster(each, school_id).players
            except (KeyError, ValueError):
                continue
            for p in players:
                self.bats.setdefault(p.player_id, p.bats)
                values = book.state(p).values
                self.batting.setdefault((year, p.player_id), (values[speed], values[power]))
        return self.bats.get(player_id)


def current_batting(book, year: int, school_ids, player_ids) -> dict[str, tuple[int, int, int]]:
    """選手ID → (ミート, パワー, 選球眼)。名簿の今の値（試合の翌日）。``school_ids`` は探す学校の順
    （連合チームは代表校と構成校）。その年度の名簿になければ前の年度の名簿（3月の大会）。"""
    from game_core.roster_book import SCALARS

    index = [SCALARS.index(key) for key in DEPTH_ABILITIES]
    wanted, out = set(player_ids), {}
    for school_id in school_ids:
        for each in (year, year - 1):
            if wanted <= out.keys():
                return out
            try:
                players = book.roster(each, school_id).players
            except (KeyError, ValueError):
                continue
            for p in players:
                if p.player_id in wanted and p.player_id not in out:
                    values = book.state(p).values
                    out[p.player_id] = tuple(values[i] for i in index)
    return out


class LineupDepth:
    """打線の厚み：夏の地方大会・夏の甲子園の各校の初戦の先発9人の、ミート・パワー・選球眼。

    学校の区分（評判のランク。S・Aは1つ。公立・私立）は ``group_of(学校ID)`` → (ランク, 公立・私立・None)。
    能力は ``batting_of(学校ID, 選手IDの並び, 大会ID)`` → 選手ID → (ミート, パワー, 選球眼)（試合の年度の値）。"""

    def __init__(self, bands: dict[str, int], weak: int = DEPTH_WEAK):
        self.c, self.b, self.weak = int(bands["C"]), int(bands["B"]), weak
        self.seen: set[tuple[int, str, str]] = set()          # (年度, 大会の種類, 学校)
        self.lineups = defaultdict(list)                      # (年度, 大会の種類, 区分の鍵) → 打線ごとの値

    def add(self, year: int, kind: str, competition_id: str, detail: dict, batting_of, group_of) -> None:
        for part in detail.get("team_participation") or []:
            school = part["school_id"]
            if (year, kind, school) in self.seen:
                continue
            self.seen.add((year, kind, school))
            order = [slot["player_id"] for slot in part.get("starting_lineup") or ()]
            if len(order) != 9:
                continue
            values = batting_of(school, order, competition_id)
            if len(values) != 9:
                continue
            row = self.lineup(values.values())
            rank, ownership = group_of(school) if group_of else (None, None)
            band = "SA" if rank in ("S", "A") else rank
            keys = [("all",)]
            if band:
                keys += [(band, "all")] + ([(band, ownership)] if ownership else [])
            for key in keys:
                self.lineups[(year, kind, key)].append(row)

    def lineup(self, values) -> tuple:
        """(両方C以上, 両方B以上, 片方でもB以上, 一番弱い打者, 一番強い打者, 弱い打者の数)。"""
        values = list(values)
        bats = [sum(v) / len(v) for v in values]
        return (sum(c >= self.c and p >= self.c for c, p, _ in values),
                sum(c >= self.b and p >= self.b for c, p, _ in values),
                sum(c >= self.b or p >= self.b for c, p, _ in values),
                min(bats), max(bats),
                sum(c < self.weak and p < self.weak for c, p, _ in values))

    @staticmethod
    def stats(rows) -> dict:
        n = len(rows)
        both_c, both_b, either_b, low, high, weak = zip(*rows)
        return {
            "lineups": n,
            "both_c_mean": round(statistics.mean(both_c), 3),
            "both_c_7plus_share": round(sum(v >= 7 for v in both_c) / n, 4),
            "both_c_5plus_share": round(sum(v >= 5 for v in both_c) / n, 4),
            "both_b_mean": round(statistics.mean(both_b), 3),
            "either_b_all9_share": round(sum(v == 9 for v in either_b) / n, 4),
            "either_b_7plus_share": round(sum(v >= 7 for v in either_b) / n, 4),
            "weakest_mean": round(statistics.mean(low), 2),
            "strongest_mean": round(statistics.mean(high), 2),
            "no_weak_share": round(sum(v == 0 for v in weak) / n, 4),
        }

    def summary(self, year: int) -> dict:
        out: dict = {}
        for (each, kind, key), rows in sorted(self.lineups.items()):
            if each != year or not rows:
                continue
            node = out.setdefault("local" if kind == LOCAL else "koshien", {})
            for part in key[:-1]:
                node = node.setdefault(part, {})
            node[key[-1]] = self.stats(rows)
        return out


class _ExportWriters:
    """試合ごと・学校×年度の CSV を書く（``balance_export.py``）。何も指定がなければ何もしない。"""

    def __init__(self, seed: int, repo, exports: dict):
        self.repo = repo
        self.seed = seed
        self.competition_of = balance_export.competition_lookup(repo)
        rules = _load_json(ROOT / "config" / "match" / "game_rules_v1.json").get("mercy_rule") or {}
        self.thresholds = [tuple(int(v) for v in pair) for pair in rules.get("thresholds", ())]
        self.matches = (balance_export.MatchWriter(Path(exports["matches"]) / f"matches_{seed}.csv", seed,
                                                   kinds=exports.get("match_kinds"), years=exports.get("match_years"))
                        if exports.get("matches") else None)
        self.schools = (balance_export.SchoolYearWriter(Path(exports["schools"]) / f"schools_{seed}.csv", seed,
                                                        self.competition_of)
                        if exports.get("schools") else None)
        self.abilities = None
        self.prefectures = balance_export.prefecture_names(ROOT) if self.schools else {}
        personnel = _load_json(ROOT / "config" / "coaches" / "coach_personnel_v1.json")
        self.public_types = set(personnel.get("public_ownership_types", ()))

    def __enter__(self):
        return self

    def ranks_of(self, state) -> dict:
        reputation = getattr(state, "reputation", None)
        if reputation is None or (self.matches is None and self.schools is None):
            return {}
        if getattr(self, "_ranks", None) is None:
            self._ranks = rank_map(reputation)
        return self._ranks

    def __exit__(self, *exc):
        for writer in (self.matches, self.schools):
            if writer is not None:
                writer.close()
        return False

    def add_match(self, year: int, season, competition_id: str, detail: dict, played_on: date, ranks,
                  partners) -> None:
        """``year`` は大会を持つシーズンの年度（3月に始まる春季県大会はその年の4月からの年度、選抜は前の年度）。"""
        if self.matches is None and self.schools is None:
            return
        total = total_rounds(season, competition_id)

        def union(school_id, cid=competition_id):
            return partners(cid, school_id)

        competition = self.competition_of(competition_id)
        kind = competition.get("competition_type", "")
        if self.matches is not None and self.matches.wants(year, kind):
            self.matches.add(detail, year=year, played_on=played_on,
                             competition_name=competition.get("competition_name", competition_id), kind=kind,
                             total_rounds=total, ranks=ranks, partners=union, thresholds=self.thresholds)
        if self.schools is not None:
            self.schools.table.add_match(year, detail, played_on, total, union)

    def snapshot(self, state, year: int, today: date, ranks) -> None:
        if self.schools is None or year in self.schools.table.attributes or year in self.schools.written:
            return
        if self.abilities is None:
            from .screen.school_views import SchoolAbilities

            weights = _load_json(ROOT / "config" / "screen" / "screen_v1.json")["school_overall_weights"]
            self.abilities = SchoolAbilities(ROOT / "config", weights, rosters=state.rosters)
        self.schools.table.set_attributes(year, balance_export.school_attributes(
            state, self.repo, year=year, today=today, ranks=dict(ranks), abilities=self.abilities,
            seed=self.seed, public_types=self.public_types, prefectures=self.prefectures))

    def close_year(self, state, year: int) -> None:
        if self.schools is not None and year in self.schools.table.attributes:
            # 終わっていない大会は画面と同じく「勝ち残り」で書く
            season = state.seasons.get(year)
            unfinished = {cid for cid, scheduled in season.competitions.items()
                          if not scheduled.is_complete} if season is not None else set()
            self.schools.write_year(year, list(self.schools.table.attributes[year]), unfinished)

    def finish(self, state, year: int, today: date, ranks) -> None:
        """最後の年度（7月1日まで進めていなければ最後の日の名簿など）を書く。"""
        if self.schools is None:
            return
        self.snapshot(state, year, today, ranks)
        for past in sorted(self.schools.table.attributes):
            self.close_year(state, past)


def starter_strength(players, ace_id: str) -> tuple[float, float] | None:
    """主な能力の平均で野手上位8人とエースを測る。"""
    batters = sorted((sum(getattr(p, name) for name in MAIN_BATTER) / len(MAIN_BATTER)
                      for p in players if p.primary_position != "P"), reverse=True)
    ace = next((p for p in players if p.player_id == ace_id and p.primary_position == "P"), None)
    if len(batters) < 8 or ace is None:
        return None
    pitching = sum(getattr(ace, name) for name in MAIN_PITCHER) / len(MAIN_PITCHER)
    return sum(batters[:8]) / 8, pitching


def second_year_top8(players):
    """2年生を部員一覧の野手4項目の平均で並べ、上位8人の平均を取る。"""
    from .screen.player_views import MEMBER_BATTER

    scores = sorted((sum(getattr(player, key) for key, _ in MEMBER_BATTER) / len(MEMBER_BATTER)
                     for player in players if player.academic_year == 2), reverse=True)
    return statistics.mean(scores[:8]) if len(scores) >= 8 else None


def second_year_top8_by_rank(scores, ranks, group_of):
    """私立Aの中央値と、公私・評判別の対象校数および中央値以上の校数。"""
    groups = {"公立": {rank: [] for rank in REPUTATION_RANKS},
              "私立": {rank: [] for rank in REPUTATION_RANKS}}
    for school, score in scores.items():
        group = groups.get(group_of(school), {})
        rank = ranks.get(school)
        if rank in group:
            group[rank].append(score)
    private_a = groups["私立"]["A"]
    median = statistics.median(private_a) if private_a else None
    return {
        "private_a_median": median,
        "by_group": {
            group: {rank: {"eligible_schools": len(values),
                           "at_least_private_a": (sum(score >= median for score in values)
                                                  if median is not None else None)}
                    for rank, values in bands.items()}
            for group, bands in groups.items()
        },
    }


def team_strengths(state):
    """(年度, 種) → 学校ごとの画面の総合、主力および2年生上位8人の強さ。"""
    from .screen.school_views import SchoolAbilities

    weights = _load_json(ROOT / "config" / "screen" / "screen_v1.json")["school_overall_weights"]
    abilities = SchoolAbilities(ROOT / "config", weights, rosters=state.rosters)

    def strengths(year: int, seed: int) -> tuple[dict, dict, dict, dict]:
        book = state.rosters
        overall, starters, top8, components = {}, {}, {}, {}
        for school in book.school_ids:
            roster = book.roster(year, school).players
            made = abilities.team(roster, year, seed)
            if made is not None:
                team, players = made
                overall[school] = abilities.values(team)["overall"]
                if (value := starter_strength(players, team.pitching_staff.ace_player_id)) is not None:
                    batting, pitching = value
                    starters[school] = 0.6 * batting + 0.4 * pitching
                    components[school] = value
            elif len(roster) == 8:
                players = [abilities.player(player, year, seed) for player in roster]
            else:
                continue
            if (value := second_year_top8(players)) is not None:
                top8[school] = value
        return overall, starters, top8, components
    return strengths


def starter_means_by_rank(components, ranks) -> dict:
    rows = defaultdict(list)
    for school, scores in components.items():
        if rank := ranks.get(school):
            rows[rank].append(scores)
    means = {}
    for rank in REPUTATION_RANKS:
        if rows[rank]:
            batting, pitching = zip(*rows[rank])
            means[rank] = {"schools": len(rows[rank]), "fielder_mean": statistics.mean(batting),
                           "ace_mean": statistics.mean(pitching)}
    return means


def starting_positions(book) -> dict:
    """新規開始時の全校の本職。連合の構成校も個別に数える。"""
    players = Counter()
    schools_with_position = Counter()
    for school in book.school_ids:
        members = book.roster(book.first_year, school).players
        positions = Counter(p.primary_position for p in members)
        players.update(positions)
        schools_with_position.update(positions.keys())
    total = players.total()
    schools = len(book.school_ids)
    return {
        "players": total,
        "schools": schools,
        "by_position": {
            position: {"players": players[position],
                       "share": players[position] / total if total else None,
                       "missing_schools": schools - schools_with_position[position]}
            for position in POSITIONS
        },
    }


def starting_position_coverage(book) -> dict:
    """新規開始時、単独で先発を組める学校の守備位置ごとの本職と適性。"""
    from game_core.team_strength import STARTING_POSITIONS, TeamStrengthGenerator

    generator = TeamStrengthGenerator()
    year = book.first_year
    counts = {position: Counter() for position in STARTING_POSITIONS}
    for school in book.school_ids:
        members = book.roster(year, school).players
        if len(members) < 9:
            continue
        abilities = {p.player_id: book.ability(p) for p in members}
        lineup = generator.select_starting_lineup(abilities.values())
        for entry in lineup.entries:
            position = entry.defensive_position
            player = abilities[entry.player_id]
            cell = counts[position]
            cell["starts"] += 1
            if player.primary_position != position:
                cell["off_position"] += 1
                cell["aptitude_sum"] += player.aptitude(position)
    return {
        position: {"starts": cell["starts"], "off_position": cell["off_position"],
                   "off_position_share": cell["off_position"] / cell["starts"],
                   "off_position_aptitude": cell["aptitude_sum"] / cell["off_position"]
                   if cell["off_position"] else None}
        for position, cell in counts.items() if cell["starts"]
    }


def run_seed(seed: int, until: date, *, min_team_games: int = 1, progress=None, exports: dict | None = None,
             reference_abilities: Path | None = None) -> dict:
    """1つの種を進めて指標を集める。``exports`` があれば試合ごと・学校×年度の CSV も書く
    （``{"matches": 出力先, "schools": 出力先, "match_kinds": 大会の種類, "match_years": 年度}``）。"""
    from .live_game_service import LiveGameService
    from .live_season_save import PLAYER_RESOLVER_CONTRACT
    from .repository import DataRepository
    from .school_year import school_year_of
    from .screen.player_records import union_partners

    repo = DataRepository(ROOT / "data")
    members = repo.hardball_school_prefectures()
    group_of = school_group(repo, public_ownership_types())
    historical_rates = actual_prefecture_rates()
    scale = _load_json(ROOT / "config" / "abilities" / "ability_scale_v1.json")["display_bands"]
    tally = BalanceTally(competition_kinds(repo), summer_history(),
                         _load_json(ROOT / "config" / "stats" / "player_rankings_v1.json"),
                         min_team_games, LineupDepth({row["grade"]: row["min"] for row in scale}))
    overall_weights = _load_json(ROOT / "config" / "screen" / "screen_v1.json")["school_overall_weights"]
    situations = SituationCounter(tally.kind_of, overall_weights=overall_weights,
                                  reference_abilities=reference_abilities)
    limit = _load_json(ROOT / "config" / "match" / "game_rules_v1.json").get("pitch_limit")
    power = PowerTally(repo, tally.kind_of, (int(limit["pitches"]), int(limit["days"])) if limit else None)
    entry_scope = prefectural_entry_scope(repo)
    hands = HandLookup()
    writers = _ExportWriters(seed, repo, exports or {})
    recruitment = {}
    reputation_reports = {}
    second_year_reports = {}
    shape_reports = {}
    pitch_reports = {}
    distribution_reports = defaultdict(dict)
    group_path = ROOT / "config" / "abilities"
    ability_groups = load_ability_growth_groups(group_path)
    bands = {row["grade"]: row["min"]
             for row in _load_json(group_path / "ability_scale_v1.json")["display_bands"]}
    starter_reports = {}
    intake_quality = {}
    coach_reputation_means = {}
    year_seconds = {}
    with tempfile.TemporaryDirectory() as saves, situations.watching(), writers:
        service = LiveGameService(repo, ROOT / "data", save_root=saves,
                                  resolver_contract=PLAYER_RESOLVER_CONTRACT,
                                  autosave_after_action=False)
        session = service.new_game("balance", rng_seed=seed, save_initial=False)
        state = session.state
        snapshot_sizes = SnapshotSizes()
        snapshot_sizes.wrap(state)
        year_started = time.perf_counter()
        # 新規開始前に処理した3月の試合は、野手登板の前後比較から外す。
        situations.pitcher_usage = PitcherUsage()
        position_coverage = starting_position_coverage(state.rosters)
        positions = starting_positions(state.rosters)
        last_snapshot = None
        strengths = None
        while True:
            # 試合の記録は保存の前に状態に置かれる。集めたら手放す（このコマンドは保存しない）
            today = state.current_date
            played_on = max(today - timedelta(days=1), date(state.rosters.first_year, 4, 1))
            coaches = getattr(state, "coaches", None)

            def coach_of(school_id, on=played_on):
                return coaches.for_school(school_id, on=on) if coaches is not None else None

            for season_year, season in state.seasons.items():
                pending = season.pending_match_details
                partners = union_partners(season)

                # 監督の傾向は代表校、選手の能力・打つ側は本来の所属校（連合の構成校）から
                def ability_of(school_id, player_id, competition_id, on=played_on, partners=partners):
                    schools = (school_id, *partners(competition_id, school_id))
                    return hands.abilities(state.rosters, school_year_of(on), schools, player_id)

                def bats_of(school_id, player_id, competition_id, on=played_on, partners=partners):
                    schools = (school_id, *partners(competition_id, school_id))
                    return hands.side(state.rosters, school_year_of(on), schools, player_id)

                def batting_of(school_id, player_ids, competition_id, on=played_on, partners=partners):
                    schools = (school_id, *partners(competition_id, school_id))
                    return current_batting(state.rosters, school_year_of(on), schools, player_ids)

                for key in list(pending):
                    competition_id, match_id = key.split(":", 1)
                    detail = pending.pop(key)
                    tally.add_match(competition_id, detail, coach_of, bats_of, ability_of, batting_of,
                                    lambda school: (power.ranks.get(school), group_of(school)))
                    power.add_match(competition_id, detail, played_on,
                                    rounds_left(season, competition_id, match_id), coach_of)
                    # 最初の日の試合は4月1日の集計（power.ranks）より前に来るので、評判から引く
                    writers.add_match(season_year, season, competition_id, detail, played_on,
                                      power.ranks or writers.ranks_of(state), partners)
            if (today.month, today.day) == (4, 1):
                if today.year > state.rosters.first_year:
                    year_seconds[today.year - 1] = round(time.perf_counter() - year_started, 1)
                year_started = time.perf_counter()
                writers.close_year(state, today.year - 1)
                sizes = list(size_rows(state.rosters, today.year, repo))
                if coaches is not None and coaches.active_by_school:
                    coach_reputation_means[today.year] = round(statistics.mean(
                        coaches.coaches[cid].reputation for cid in coaches.active_by_school.values()), 3)
                tally.add_sizes(today.year, sizes, state.rosters.floor_hits.get(today.year, 0))
                recruitment[today.year] = recruitment_summary(state.rosters, today.year)
                if getattr(state, "reputation", None) is not None:
                    tally.add_top_reputation(today.year, state.reputation.values)
                    power.set_reputation(today.year, state.reputation)
                    rows = intake_rows(state.rosters, today.year)
                    power.add_intake(today.year, state.reputation.values, rows)
                    intake_quality[today.year] = round(statistics.mean(row[0] for row in rows.values()), 4)
            if (today.month, today.day) == (11, 1) and today.year in state.seasons:
                tally.add_unions(today.year, state.seasons[today.year], tally.kind_of)
            if (today.month, today.day) == (8, 31):
                # 春季県大会は4月からの年度（8月31日には前の年度の状態が残っていない年もある）
                for year, segment in ((today.year, "summer"), (today.year, "spring")):
                    if year in state.seasons:
                        tally.add_seeds(year, state.seasons[year], segment)
                if today.year in state.seasons:
                    tally.add_regionals(today.year, state.seasons[today.year], "spring")
                    tally.add_koshien_bench(today.year, state.seasons[today.year], state.rosters)
            if (today.month, today.day) == (12, 1) and today.year in state.seasons:
                season = state.seasons[today.year]
                tally.add_selection(today.year, season, tally.add_seeds(today.year, season, "autumn"))
                tally.add_regionals(today.year, season, "autumn")
                tally.add_prefectural_entry(today.year, season, entry_scope)
            if today.day == 1:
                # 選抜の21世紀枠（選考の記録。選考は前の年度のシーズンにある）
                for season_year, season in state.seasons.items():
                    for entry in getattr(season, "history", None) or ():
                        if entry.get("action") == "select_invitational":
                            power.add_century(season_year + 1, entry.get("selection_basis"))
            if (today.month, today.day) in ((7, 1), (10, 1)):
                distribution_reports[today.year][today.strftime("%m-%d")] = ability_distribution(
                    state.rosters, today.year, group_of, rank_map(state.reputation), ability_groups,
                    bands, autumn=today.month == 10,
                )
            if (today.month, today.day) == (7, 1):
                tally.add_rosters(today.year, roster_rows(state.rosters, today.year))
                shape_reports[today.year] = roster_shapes(state.rosters, today.year)
                pitch_reports[today.year] = pitch_mix(state.rosters, today.year)
                if getattr(state, "reputation", None) is not None:
                    if strengths is None:
                        strengths = team_strengths(state)
                    overall, starters, top8, components = strengths(today.year, seed)
                    starter_reports[today.year] = starter_means_by_rank(components, power.ranks)
                    power.add_strength(today.year, state.reputation.values, overall)
                    second_year_reports[today.year] = second_year_top8_by_rank(top8, power.ranks, group_of)
                    prefectures = prefecture_reputation(power.ranks, members,
                                                        state.reputation.prefecture_rates(), starters)
                    prefectures["prefecture_floor_count"] = state.reputation.prefecture_floor_count(
                        prefectures["prefectures"])
                    if today.year == state.rosters.first_year:
                        prefectures["historical_top_strength_gap"] = prefecture_top_strength_gap(
                            overall, members, historical_rates)
                        top_schools = defaultdict(list)
                        ranked_members = members.keys() & state.reputation.values.keys()
                        for school in sorted(ranked_members, key=lambda sid: (-state.reputation.values[sid], sid)):
                            top = top_schools[members[school]]
                            if len(top) < TOP:
                                top.append({"school_id": school, "rank": power.ranks[school]})
                        prefectures["top_schools"] = dict(top_schools)
                    reputation_reports[today.year] = prefectures
                last_snapshot = today.year
                writers.snapshot(state, today.year, today, power.ranks)
            if today >= until:
                break
            service.next_day(session, autosave=False)
            snapshot_sizes.collect(state)
            if progress and today.day == 1:
                progress(seed, today)
        from .school_year import school_year_of

        year = school_year_of(state.current_date)
        if last_snapshot is None or last_snapshot < year:
            tally.add_rosters(year, roster_rows(state.rosters, year))
            shape_reports[year] = roster_shapes(state.rosters, year)
        writers.finish(state, year, state.current_date, power.ranks)
        power_summary = power.summary(getattr(state, "coaches", None))
    report = tally.summary()
    report.setdefault(state.rosters.first_year, {}).update(
        starting_position_coverage=position_coverage, starting_positions=positions)
    for year, metrics in situations.pitcher_usage.summary().items():
        report.setdefault(year, {}).update(metrics)
    for year, totals in recruitment.items():
        report.setdefault(year, {})["recruitment"] = totals
    for year, value in intake_quality.items():
        report[year]["intake_quality_z_mean"] = value
    for year, value in coach_reputation_means.items():
        report.setdefault(year, {})["active_coach_reputation_mean"] = value
    for year, value in year_seconds.items():
        report.setdefault(year, {})["year_seconds"] = value
    for year, value in snapshot_sizes.summary().items():
        report.setdefault(year, {})["competition_snapshots"] = value
    for year, prefectures in reputation_reports.items():
        report[year]["prefecture_reputation"] = prefectures
        report[year]["second_year_top8"] = second_year_reports[year]
    for year, snapshots in distribution_reports.items():
        report.setdefault(year, {})["ability_distribution"] = snapshots
    for year, bench_grades in tally.koshien_bench.items():
        report[year]["first_year_koshien_bench_share"] = bench_grades["1"] / sum(bench_grades.values())
    for year, shape in shape_reports.items():
        report.setdefault(year, {})["player_shape"] = shape
    for year, mix in pitch_reports.items():
        report.setdefault(year, {})["pitches"] = mix
    for year, starters in starter_reports.items():
        report.setdefault(year, {})["starters_by_rank"] = starters
    report[POWER_KEY] = power_summary
    for year, scopes in situations.summary().items():
        if year in report:
            report[year]["situations"] = scopes
    for year, extra in situations.play_summary().items():
        if year in report:
            if "steals" in extra and report[year].get("per_game"):
                games = report[year]["per_game"]["games"]
                report[year]["per_game"].update({
                    key: round(extra["steals"].get(key, 0) / games, 4)
                    for key in ("double_steal", "home_steal")})
                report[year]["steal_kinds"] = extra["steals"]
            if "composure" in extra:
                report[year]["composure"] = extra["composure"]
            if "fielding" in extra:
                report[year]["fielding"] = extra["fielding"]
            if "infield_hits" in extra:
                report[year]["infield_hits"] = extra["infield_hits"]
            if "strength_prediction" in extra:
                report[year]["strength_prediction"] = extra["strength_prediction"]
            if "strength_prediction_comparison" in extra:
                report[year]["strength_prediction_comparison"] = extra["strength_prediction_comparison"]
            if "blowout" in extra:
                report[year]["blowout"] = extra["blowout"]
    return report


def average(reports: list[dict]) -> dict:
    """シードごとの数値の平均（年度・項目がそろっているものだけ。上位の選手は出さない）。"""
    def merge(values):
        if all(isinstance(v, dict) for v in values):
            keys = set.intersection(*(set(v) for v in values))
            return {k: merge([v[k] for v in values]) for k in sorted(keys)
                    if k not in ("leaders", "koshien_leaders", "top_schools")}
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
            return round(statistics.mean(values), 3)
        return None
    years = set.intersection(*(set(r) for r in reports)) - {POWER_KEY}
    out = {year: merge([r[year] for r in reports]) for year in sorted(years)}
    for row in out.values():
        if aces := row.get("koshien_ace_hands"):
            aces["throws_left_share"] = aces["left_aces"] / aces["aces"]
        for cell in row.get("fielder_pitching", {}).values():
            cell["share"] = cell["with_fielder_pitching"] / cell["team_games"]
        for cell in row.get("strength_prediction", {}).values():
            cell["accuracy"] = cell["correct"] / cell["predicted"] if cell["predicted"] else None
        if paired := row.get("strength_prediction_comparison"):
            predicted = paired["predicted"]
            paired["reference_accuracy"] = paired["reference_correct"] / predicted if predicted else None
            paired["accuracy"] = paired["correct"] / predicted if predicted else None
    powers = [r[POWER_KEY] for r in reports if r.get(POWER_KEY)]
    if powers:
        out[POWER_KEY] = merge(powers)
        pooled = merge_seeds(powers)
        if "turnover" in pooled:
            out[POWER_KEY].setdefault("turnover", {}).update(pooled.pop("turnover"))
        out[POWER_KEY].update(pooled)
    return out


def format_player_shape(shape: dict) -> list[str]:
    labels = {"power_share": "長打のみ", "speed_share": "走力のみ", "fielding_share": "守備のみ",
              "balanced_share": "能力がそろう"}
    lines = ["  3年野手の能力の形 " + " / ".join(
        f"{labels[key]} {value:.2%}" for key, value in shape["standout"].items() if value is not None)]
    for group, label in (("batter_correlations", "野手"), ("pitcher_correlations", "投手")):
        values = shape[group]
        lines.append(f"  同じ学校内の相関（{label}） " + " / ".join(
            f"{pair} {value:.3f}" for pair, value in values.items() if value is not None))
    for kind, values in shape["pitcher_types"].items():
        lines.append(f"  3年投手の型別S {kind}（{values['players']:g}人） " + " / ".join(
            f"{key} {values[key]:g}" for key in MAIN_PITCHER))
    return lines


def format_lineup_depth(depth: dict) -> list[str]:
    """打線の厚み（夏の初戦の先発9人）の行。"""
    def cell(name, c):
        return (f"{name}（{c['lineups']:g}） 両方C以上 {c['both_c_mean']:.2f}人・7人以上 {c['both_c_7plus_share']:.1%}"
                f"・5人以上 {c['both_c_5plus_share']:.1%} / 両方B以上 {c['both_b_mean']:.2f}人"
                f" / 片方でもB以上 9人 {c['either_b_all9_share']:.1%}・7人以上 {c['either_b_7plus_share']:.1%}"
                f" / 打撃 最弱 {c['weakest_mean']:.1f}・最強 {c['strongest_mean']:.1f}"
                f" / 弱い打者なし {c['no_weak_share']:.1%}")
    lines = ["  打線の厚み（夏の初戦の先発9人。ミート・パワー。打撃はミート・パワー・選球眼の平均。"
             f"弱い打者はミートもパワーも{DEPTH_WEAK}未満）"]
    for scope, title in (("koshien", "夏の甲子園"), ("local", "夏の地方大会")):
        groups = depth.get(scope) or {}
        if "all" in groups:
            lines.append("    " + cell(title, groups["all"]))
        for band in ("SA", "B", "C", "D", "E"):
            for key, name in (("all", ""), ("私立", "私立"), ("公立", "公立")):
                if c := (groups.get(band) or {}).get(key):
                    label = "S・A" if band == "SA" else band
                    lines.append("      " + cell(f"{title} {name}{label}", c))
    return lines


def format_report(seed_label: str, report: dict, actual: dict | None = None) -> str:
    lines = [f"== {seed_label}"]
    years = sorted(y for y in report if y != POWER_KEY)
    for year in years:
        row = report[year]
        lines.append(f"-- {year}年度")
        if positions := row.get("starting_positions"):
            lines.append(f"  新規開始の本職（{positions['schools']:g}校、{positions['players']:g}人）")
            for position, cell in positions["by_position"].items():
                share = cell["share"]
                if share is not None:
                    lines.append(f"    {position} {share:.2%} / 本職不在 {cell['missing_schools']:g}校")
        if coverage := row.get("starting_position_coverage"):
            parts = []
            for position, cell in coverage.items():
                aptitude = cell["off_position_aptitude"]
                score = f"{aptitude:.1f}点" if aptitude is not None else "―"
                parts.append(f"{position} {cell['off_position_share']:.1%}・{score}")
            lines.append("  新規開始の先発で本職以外が守る割合と平均適性 " + " / ".join(parts))
        if shape := row.get("player_shape"):
            lines.extend(format_player_shape(shape))
        if starters := row.get("starters_by_rank"):
            lines.append("  評判別の主力野手・エースの平均 " + " / ".join(
                f"{rank} {starters[rank]['fielder_mean']:.2f}・{starters[rank]['ace_mean']:.2f}"
                f"（{starters[rank]['schools']:g}校）" for rank in REPUTATION_RANKS if rank in starters))
        recruitment = row.get("recruitment")
        if recruitment:
            lines.append(f"  4月1日の新入生 {recruitment['freshmen']}人 / 有望選手の全国プール "
                         f"{recruitment['prospect_supply']}人中{recruitment['prospect_assigned']}人を"
                         f"{recruitment['schools_with_prospects']}校へ配分")
        local = row.get("local") or {}
        if local:
            lines.append(f"  地方大会 {local['games']}試合: 得点 {local['runs_per_team']} / "
                         f"コールド {local['called_share']:.1%} / 完封 {local['shutout_share']:.1%}")
            if local.get("margin"):
                lines.append(f"  地方大会 点差 0〜2／3〜5／6〜9／10以上: " + "／".join(
                    f"{local['margin'][k]:.1%}" for k in ("0-2", "3-5", "6-9", "10+"))
                    + f" / 延長 {local['extra_share']:.1%}"
                    + (f" / 先攻の勝率 {local['batting_first_win_share']:.1%}"
                       if "batting_first_win_share" in local else ""))
            if local.get("blowout"):
                lines.append(f"  地方大会 大差 20点以上 {local['blowout']['20+']:.2%} / 30点以上 "
                             f"{local['blowout']['30+']:.2%} / 最大 {local['blowout']['max']}点差")
        ko = row.get("koshien")
        if ko:
            lines.append(f"  夏の甲子園 {ko['teams']}校: 初出場 {ko['first_time']}校"
                         f"（{ko['first_time_share']:.1%}） / 2年続けて {ko['repeat']}校")
        if ko and ko.get("prior10"):
            lines.append("  夏の甲子園 直前10年の出場 0回／1回／2回／3回以上: " + "／".join(
                f"{ko['prior10'][k]:.1%}" for k in ("0", "1", "2", "3")))
        kp = row.get("koshien_per_game")
        if kp:
            lines.append(f"  夏の甲子園 1試合あたり（{kp['games']}試合）: 本塁打 {kp['home_runs']} / 盗塁 {kp['stolen_bases']}"
                         f" / 犠打 {kp['sacrifice_bunts']} / 失策 {kp['errors']} / 四死球 {kp['walks_hbp']}"
                         f" / 三振 {kp['strikeouts']} / 打率 {kp['batting_average']} / 出塁率 {kp['on_base']}")
        if row.get("strength_prediction"):
            bands = row["strength_prediction"]
            all_matches = bands["all"]
            accuracy = "—" if all_matches["accuracy"] is None else f"{all_matches['accuracy']:.2%}"
            lines.append(f"  試合前の総合力による勝敗予測: {accuracy}（{all_matches['correct']:g}／"
                         f"{all_matches['predicted']:g}試合、総合力が同点 {all_matches['equal_strength']:g}、"
                         f"引分 {all_matches['draws']:g}）")
            lines.append("  総合力の差ごとの的中率（各帯の上端を除く） " + " / ".join(
                f"{name}点 {bands[name]['accuracy']:.2%}（{bands[name]['predicted']:g}試合）"
                for name in ("0–2", "2–5", "5–10", "10+") if name in bands and bands[name]["accuracy"] is not None))
        if row.get("infield_hits"):
            cells = row["infield_hits"]
            lines.append("  内野安打（安打のうち） " + " / ".join(
                f"{label} {cells[scope]['infield_hits']:g}／{cells[scope]['hits']:g}（{cells[scope]['share']:.1%}）"
                for scope, label in (("all", "全試合"), ("koshien", "夏の甲子園")) if scope in cells))
        if paired := row.get("strength_prediction_comparison"):
            if paired["predicted"]:
                lines.append(
                    f"  同じ選手・試合で比較した的中率: 比較元 {paired['reference_accuracy']:.2%} → "
                    f"現行 {paired['accuracy']:.2%}（両方で予測できた {paired['predicted']:g}／"
                    f"{paired['games']:g}試合）")
            else:
                lines.append(f"  同じ選手・試合での比較: 両方で予測できた試合 0／{paired['games']:g}")
        kst = row.get("koshien_starters")
        if kst:
            lines.append(f"  夏の甲子園 先発 {kst['starts']}: 平均 {kst['pitches_mean']}球 / 完投 {kst['complete_game_share']:.1%}")
        kl = row.get("koshien_leaders")
        if kl:
            lines.append("  夏の甲子園の個人（10打席以上の打率・本塁打・9回以上の防御率）: "
                         + ", ".join(f"{a:.3f}({n})" for a, n in kl["batting_average"]) + " / "
                         + ", ".join(str(h) for h in kl["home_runs"]) + " / "
                         + ", ".join(f"{e:.2f}({o // 3}回)" for e, o in kl["earned_run_average"]))
        pw = row.get("platoon_within")
        if pw:
            lines.append("  同じ打者の左右の差（逆の側−同じ側の打率）: " + " / ".join(
                f"{side}打ち {v['opposite_minus_same']:+.3f}" for side, v in pw.items()))
        st = row.get("starters")
        if st:
            lines.append(f"  先発 {st['starts']}: 平均 {st['pitches_mean']}球 / 完投 {st['complete_game_share']:.1%}")
        pg = row.get("per_game")
        if pg:
            lines.append(f"  1試合あたり（{pg['games']}試合）: 本塁打 {pg.get('home_runs', '−')}"
                         f" / 盗塁 {pg['stolen_bases']} / 併殺 {pg['double_plays']}"
                         f" / 暴投 {pg.get('wild_pitches')} / 捕逸 {pg.get('passed_balls')}"
                         f" / 重盗 {pg.get('double_steal', '−')} / 本盗 {pg.get('home_steal', '−')}")
        if pg and pg.get("errors") is not None:
            lines.append(f"  失策（1試合あたり）: 全試合 {pg['errors']} / 地方大会 {pg.get('errors_local', '−')}"
                         f" / 夏の甲子園 {pg.get('errors_koshien', '−')}")
        fd = row.get("fielding")
        if fd:
            lines.append("  守備位置ごと（打球・単打・失策の割合・失策の内訳）: " + " / ".join(
                f"{k[4:]} {v['balls']}・{v['single_rate']:.3f}・{v['error_rate']:.4f}・{v.get('error_share', 0):.1%}"
                for k, v in fd.items() if k.startswith("pos:")))
            lines.append("  守った選手の守備の値の帯・適性（単打・失策の割合）: " + " / ".join(
                f"{k} {v['single_rate']:.3f}・{v['error_rate']:.4f}（{v['balls']}）"
                for k, v in fd.items() if not k.startswith("pos:")))
        sk = row.get("steal_kinds")
        if sk:
            lines.append("  重盗・本盗（試み・成功）: " + " ".join(f"{k}:{v}" for k, v in sk.items()))
        pc = row.get("pitch_counts")
        if pc:
            lines.append(f"  球数: 1打席 {pc['per_plate_appearance']} / 1チーム1試合 {pc['per_team_game']}"
                         f" / 9回あたり {pc['per_nine_innings']}")
        co = row.get("composure")
        if co:
            lines.append("  度胸の帯ごとの被打率（ピンチ・終盤の接戦 pressure／それ以外 other）: " + " / ".join(
                f"{key} {v['average']:.3f}（{v['at_bats']}）" for key, v in co.items()))
        ta = row.get("tactics")
        rate = lambda v: "−" if v is None else f"{v:.1%}"
        for label, tk in (("全試合", ta), ("夏の甲子園", row.get("tactics_koshien"))):
            if tk:
                lines.append(f"  作戦（{label}・1試合あたり）: 犠打 {tk['sacrifice_bunts']}（試み {tk['bunt_attempts']}・成功 "
                             f"{rate(tk['bunt_success'])}）/ スクイズ {tk['squeezes']}（成功 {rate(tk['squeeze_success'])}）"
                             f" / エンドラン {tk['hit_and_runs']} / 盗塁の試み {tk['steal_attempts']}")
        if ta:
            if ta.get("bunt_failures"):
                lines.append("  犠打の失敗: " + " ".join(f"{k}:{v}" for k, v in ta["bunt_failures"].items()))
            for key, cell in (ta.get("by_tendency") or {}).items():
                lines.append(f"  監督 {key}（{cell['team_games']}チーム試合）: " + " ".join(
                    f"{k} {v}" for k, v in cell.items() if k != "team_games"))
        for scope, label in (("all", "全試合"), ("koshien", "夏の甲子園")):
            rows = (row.get("situations") or {}).get(scope)
            if rows:
                lines.append(f"  場面ごとの作戦（{label}・試みた打席の割合）: " + " / ".join(
                    f"{name} {v['plate_appearances']}打席 バント{v['bunt']:.1%}・エンドラン{v['hit_and_run']:.1%}"
                    for name, v in rows.items()))
        su = row.get("substitutions")
        if su:
            average = "−" if su["pinch_hit_average"] is None else f"{su['pinch_hit_average']:.3f}"
            lines.append(f"  交代（1試合あたり）: 代打 {su['pinch_hitters']} / 代走 {su['pinch_runners']} / "
                         f"守備固め {su['defensive_replacements']} / 代打の打率 {average}（{su['pinch_hit_at_bats']}打数）")
            bl = row.get("blowout")
            if bl or su.get("blowout_rest"):
                bl = bl or {}
                lines.append(f"  大差の場面（勝っている側）: 打席 {bl.get('plate_appearances', 0)} / "
                             f"作戦 {bl.get('tactics', 0)} / 盗塁の試み {bl.get('steal_attempts', 0)} / "
                             f"出た控え 1試合あたり {su.get('blowout_rest', 0)}"
                             f"（控えを出した {su.get('blowout_rest_team_games', 0)}チーム試合）")
            if su.get("by_tendency"):
                lines.append("  監督 交代の積極性（1チーム1試合あたりの交代）: " + " / ".join(
                    f"{band} {cell['substitutions']}（{cell['team_games']}）" for band, cell in su["by_tendency"].items()))
        lu = row.get("lineup")
        if lu:
            def share(value):
                return "−" if value is None else f"{value:.1%}"
            a = lu["all"]
            lines.append(f"  打順（平均）: 1番の走力 {a['leadoff_speed']} / 4番のパワー {a['cleanup_power']}"
                         f" / 1番が走力の上位2人 {share(a.get('leadoff_top2_speed'))}"
                         f" / 4番がパワーの最上位 {share(a.get('cleanup_top_power'))}（{a['teams']}チーム試合）")
            if lu.get("by_tendency"):
                lines.append("  監督 打順の型（1番の走力・4番のパワー・1番が走力の上位2人・4番がパワーの最上位）: "
                             + " / ".join(
                                 f"{band} {cell['leadoff_speed']}・{cell['cleanup_power']}・"
                                 f"{share(cell.get('leadoff_top2_speed'))}・{share(cell.get('cleanup_top_power'))}"
                                 f"（{cell['teams']}）"
                                 for band, cell in lu["by_tendency"].items()))
        if depth := row.get("lineup_depth"):
            lines.extend(format_lineup_depth(depth))
        lc = row.get("lineup_changes")
        if lc:
            a = lc["all"]
            lines.append(f"  前の試合から変わった割合: 先発の顔ぶれ {a['members']:.1%} / 打順 {a['order']:.1%}"
                         f"（{a['teams']}チーム試合）")
            if lc.get("by_tendency"):
                lines.append("  監督 調子の重視（顔ぶれ・打順が変わった割合）: " + " / ".join(
                    f"{band} {cell['members']:.1%}・{cell['order']:.1%}（{cell['teams']}）"
                    for band, cell in lc["by_tendency"].items()))
        ps = row.get("pitcher_shuffle")
        if ps:
            a = ps["all"]
            lines.append(f"  投手の配置転換（1チーム1試合あたり）: 守備に残す {a['to_field']} / 再登板 {a['returns']}"
                         f"（{a['team_games']}チーム試合）")
            if ps.get("by_tendency"):
                lines.append("  監督 投手の配置転換（守備に残す・再登板）: " + " / ".join(
                    f"{band} {cell['to_field']}・{cell['returns']}（{cell['team_games']}）"
                    for band, cell in ps["by_tendency"].items()))
        sp = row.get("splits")
        if sp:
            lines.append("  左右別の打率: " + " / ".join(
                f"{key} {v['average']:.3f}（{v['at_bats']}）" for key, v in sp.items()))
        leaders = row.get("leaders") or {}
        if leaders.get("batting_average"):
            lines.append("  打率: " + ", ".join(f"{r[0]:.3f}({r[3]}打数)" for r in leaders["batting_average"]))
        if leaders.get("home_runs"):
            lines.append("  本塁打: " + ", ".join(str(r[0]) for r in leaders["home_runs"]))
        if leaders.get("earned_run_average"):
            lines.append("  防御率: " + ", ".join(f"{r[0]:.2f}({r[3] // 3}回)" for r in leaders["earned_run_average"]))
        top = row.get("reputation_top50")
        if top:
            lines.append("  評判の上位50校の入れ替わり: " + " / ".join(
                f"{label} {top[key]}校" for key, label in (
                    ("vs_previous", "前の年から"), ("vs_5_years", "5年前から"), ("vs_start", "始めの年から"))
                if key in top))
        sz = row.get("sizes")
        if sz:
            q = sz["total_quantiles"]
            lines.append(f"  部員（4月1日、{sz['schools']}校）: 1校あたり 1年 {sz['per_school']['1']} / "
                         f"2年 {sz['per_school']['2']} / 3年 {sz['per_school']['3']} / 計 {sz['total_mean']}人、"
                         f"最低人数で補った {sz['floor_hits']}校"
                         + (f"、退部 {sz['withdrawn_share']:.1%}" if sz.get("withdrawn_share") is not None else ""))
            lines.append("  部員数の分布 p5/25/50/75/95/最大: " + "/".join(
                str(q[k]) for k in ("p5", "p25", "p50", "p75", "p95", "max")))
            lines.append("  帯ごとの平均: " + " ".join(f"{k}:{v}" for k, v in sz["group_mean"].items()))
            if sz.get("by_rank"):
                lines.append("  私立・公立×評判 平均（10%点〜90%点、校数）: " + " ".join(
                    f"{k}:{v['mean']}({v['p10']}〜{v['p90']},{v['n']})" for k, v in sz["by_rank"].items()))
                lines.append(f"  評判Sの私立で50人未満: {sz['private_s_under_50']}校")
        un = row.get("unions")
        if un:
            lines.append("  連合チーム（チーム／構成校／出ない学校）: " + " ".join(
                f"{k}:{v.get('teams', 0)}／{v.get('schools', 0)}／{v.get('absent', 0)}"
                for k, v in un.items()))
        summer = (un or {}).get(LOCAL) or {}
        if summer.get("entrants"):
            lines.append(f"  夏の地方大会の連合チーム: {summer.get('teams', 0)}チーム／出場{summer['entrants']}チーム"
                         f"（{summer.get('teams', 0) / summer['entrants']:.1%}）")
        for label, by_pref in sorted((row.get("prefectural_entry") or {}).items()):
            total = {k: sum(v[k] for v in by_pref.values()) for k in next(iter(by_pref.values()))}
            lines.append(
                f"  {'春季' if label == 'spring' else '秋季'}県大会の出場 {len(by_pref)}大会: "
                f"出場{total['teams']}チーム / 連合・不参加で外れた{total['unions_absent']}校 / "
                f"夏に出て単独で出ていない{total['summer_missing']}校（連合・不参加でない"
                f"{total['summer_missing_other']}校）")
            odd = [f"{p}:{v['summer_missing_other']}" for p, v in by_pref.items() if v["summer_missing_other"]]
            if odd:
                lines.append("    連合・不参加でないのに出ていない（都道府県:校数）: " + " ".join(odd))
        sh = row.get("summer_union_history")
        if sh:
            line = (f"  夏の連合：5年続けて単独だった学校が連合 {sh['five_single']}／{sh['five_single_total']}校"
                    f"（{sh['five_single_share']:.1%}）")
            if sh.get("previous") is not None and sh.get("continued_share") is not None:
                line += (f" / 前の年の連合が続けて連合 {sh['continued']}／{sh['previous']}校"
                         f"（{sh['continued_share']:.1%}）")
            lines.append(line)
        for segment in ("spring", "summer", "autumn"):
            ss = row.get(f"{segment}_seeds")
            if ss:
                lines.append(
                    f"  {SEED_LABELS[segment]}のシード: シードのある大会 {ss.get('seeded_competitions')}"
                    f"（入れた大会 {ss.get('applied')}）／{ss.get('competitions')}、シード校 {ss.get('seed_schools')}校、"
                    f"準々決勝より前のシード校どうし {ss.get('seed_meetings_before_qf')}試合"
                    f"（うちブロックを分けた回戦より前 {ss.get('seed_meetings_inside_blocks')}）、"
                    f"ベスト8に残った {ss.get('best8_share')}、ベスト4 {ss.get('best4_share')}")
        se = row.get("selection")
        if se:
            lines.append(
                f"  選抜の選考: 秋季地区大会 {se.get('regional_entrants')}校（秋季県大会のシード校 "
                f"{se.get('regional_seed_share')}）、選抜 {se.get('senbatsu_entrants')}校（同 {se.get('senbatsu_seed_share')}）")
            if se.get("by_region"):
                lines.append("  選抜の地区ごとの秋季地区大会の到達点: " + " ".join(
                    f"{region}[" + ",".join(f"{k}{v}" for k, v in counts.items()) + "]"
                    for region, counts in se["by_region"].items()))
        for segment, label in (("spring", "春季"), ("autumn", "秋季")):
            rg = row.get(f"{segment}_regionals")
            if not rg:
                continue
            lines.append(f"  {label}地区大会の開催県: " + " ".join(f"{k}:{v}" for k, v in rg["hosts"].items()))
            lines.append(f"  {label}地区大会の出場校: " + " ".join(
                f"{k}{rg['entrants'][k]}(" + ",".join(f"{p}{n}" for p, n in rg["by_prefecture"][k].items()) + ")"
                for k in rg["entrants"]))
            lines.append(
                f"  {label}地区大会の組み合わせ: 同じ県どうしの初戦 {rg['same_prefecture_first_games']}、"
                f"県1位どうしの初戦 {rg['rank1_first_games']}（当てない地区 {rg['rank1_first_games_where_forbidden']}）、"
                f"1回戦免除 {rg['byes']}校、決まりをゆるめた地区 {rg['relaxed_regions']}")
        if row.get("active_coach_reputation_mean") is not None:
            lines.append(f"  4月1日の現役監督 全国平均評判 {row['active_coach_reputation_mean']:.3f}")
        if row.get("year_seconds") is not None:
            lines.append(f"  年度を進めた時間 {row['year_seconds']:.0f}秒")
        if sizes := row.get("competition_snapshots"):
            lines.append(
                f"  大会開始時の値 {sizes['competitions']:g}大会・{sizes['seconds']:.1f}秒 / 学校 "
                f"{sizes['school_bytes'] / 1024:.0f}KB / 選手 取ったとき {sizes['player_bytes_taken'] / 1024:.0f}KB"
                f"・絞ったあと {sizes['player_bytes_kept'] / 1024:.0f}KB / 絞る前に持ついちばん大きいとき "
                f"{sizes['peak_held_bytes'] / 1024:.0f}KB")
        if row.get("intake_quality_z_mean") is not None:
            lines.append(f"  4月1日の入部品質 全国平均 z {row['intake_quality_z_mean']:+.4f}")
        ro = row.get("rosters")
        if ro:
            lines.append(f"  3年の投手 {ro['third_year_pitchers']}人: 平均 {ro['velocity_mean']}km/h / "
                         f"最速 {ro['velocity_max']} / " + " ".join(
                             f"{k}:{v}" for k, v in ro["velocity_bands"].items()))
            lines.append(f"  Sの人数（全{ro['players']}人）: " + " ".join(
                f"{k}:{v}" for k, v in ro["s_count"].items()))
            grades = ro.get("by_grade")
            if grades:
                lines.append("  主な能力のA以上 1つ以上／2つ以上: " + " / ".join(
                    f"{g}年 {grades[g]['a_one']}／{grades[g]['a_two']}人" for g in ("1", "2", "3")))
                lines.append("  投手の球速 145以上／150以上（最速）: " + " / ".join(
                    f"{g}年 {grades[g]['kmh145']}／{grades[g]['kmh150']}人（{grades[g]['fastest']}）"
                    for g in ("1", "2", "3")))
                lines.append("  3年のS（主な能力）: " + " ".join(
                    f"{k}:{v}" for k, v in ro["s_third_main"].items()))
                if "s_third_players" in ro:
                    lines.append(f"  3年の能力にSを1つ以上持つ選手 {ro['s_third_players']:g}人")
        if mix := row.get("pitches"):
            lines += format_pitch_mix(mix)
        if prefectures := row.get("prefecture_reputation"):
            lines.append("  都道府県別の評判と主力の強さ（7月1日）")
            lines += format_prefecture_reputation(prefectures, show_prefectures=year == years[0])
        if top8 := row.get("second_year_top8"):
            median = top8["private_a_median"]
            threshold = f"{median:.2f}点" if median is not None else "集計なし"
            lines.append(f"  2年生上位8人の野手能力（7月1日、私立Aの中央値 {threshold}）")
            for group, ranks in top8["by_group"].items():
                cells = []
                for rank in REPUTATION_RANKS:
                    cell = ranks[rank]
                    count = cell["at_least_private_a"]
                    reached = f"{count:g}" if count is not None else "—"
                    cells.append(f"{rank} {reached}／{cell['eligible_schools']:g}校")
                lines.append(f"    {group}（中央値以上／対象） " + "　".join(cells))
        bench = row.get("koshien_bench")
        if bench:
            total = sum(bench.values())
            lines.append("  夏の甲子園のベンチ入り: " + " / ".join(
                f"{g}年 {bench[g]}人（{bench[g] / total:.1%}）" for g in ("1", "2", "3")))
        if hands := row.get("koshien_bench_hands"):
            labels = {"RR": "右投右打", "RL": "右投左打", "RS": "右投両打", "LR": "左投右打",
                      "LL": "左投左打", "LS": "左投両打", "bats_left": "左打ち全体", "switch": "両打ち全体"}
            lines.append("  夏の甲子園のベンチ入りの投打 " + " / ".join(
                f"{label} {hands[f'{key}_share']:.2%}" for key, label in labels.items()))
        if aces := row.get("koshien_ace_hands"):
            lines.append(f"  夏の甲子園のエースの左投げ {aces['throws_left_share']:.2%}"
                         f"（{aces['left_aces']:g}／{aces['aces']:g}校）")
        for scope, cell in row.get("fielder_pitching", {}).items():
            label = "全試合" if scope == "all" else "登録17人以下"
            lines.append(f"  野手が登板したチーム試合（{label}） {cell['share']:.2%}"
                         f"（{cell['with_fielder_pitching']:g}／{cell['team_games']:g}）")
    if report.get(POWER_KEY):
        lines.append(format_power(report[POWER_KEY], actual))
    return "\n".join(lines)


ABILITY_TABLE_LEVELS = (30, 50, 80, 95)
ABILITY_TABLE_BATTER = ("contact", "power", "plate_discipline", "strikeout_resistance", "speed")
ABILITY_TABLE_PITCHER = ("velocity_kmh", "stuff", "control", "strikeout", "groundball")
TEAM_DEFENSE_LABEL = "守備（チームの守備力）"
RUN_VALUES = {
    "walk": 0.30, "hit_by_pitch": 0.32, "single": 0.45, "double": 0.75, "triple": 1.05,
    "home_run": 1.40, "reached_on_error": 0.45, "field_out": -0.26, "strikeout": -0.28,
    "fielder_choice": -0.25,
}


def _ability_table_simulator():
    import copy

    from game_core.match_simulator import MatchSimulator

    sim = MatchSimulator()
    # 左右の差を入れない（同じ側・逆の側の点を0にした写しで計算する）
    sim.params = copy.deepcopy(sim.params)
    platoon = sim.params["platoon"]
    platoon["same_side_points"] = {side: 0 for side in platoon["same_side_points"]}
    platoon["opposite_side_points"] = 0
    return sim


def _plate_appearance_rates(sim, batter, pitcher, defense=50.0):
    weights = sim._event_weights(batter, pitcher, defense)
    total = sum(weights.values())
    pa = {key: value / total for key, value in weights.items()}
    # 守備の値が50でそろった相手に対する内野安打への振り替え。
    infield_hit = (pa["field_out"] * sim._ground_share(batter, pitcher)
                   * sim._infield_hit_probability(batter.speed, 50.0))
    pa["field_out"] -= infield_hit
    pa["single"] += infield_hit
    walks = pa["walk"] + pa["hit_by_pitch"]
    at_bats = 1.0 - walks - pa.get("sacrifice_fly", 0)
    hits = sum(pa[key] for key in ("single", "double", "triple", "home_run"))
    bases = pa["single"] + 2 * pa["double"] + 3 * pa["triple"] + 4 * pa["home_run"]
    return {"strikeout": pa["strikeout"], "walk": walks, "average": hits / at_bats,
            "slugging": bases / at_bats, "home_run": pa["home_run"],
            "run_value": sum(pa[key] * value for key, value in RUN_VALUES.items())}


def ability_table() -> dict:
    """打者・守備・投手が全部50（球速は140km/h）の相手に、1つの能力だけを変えたときの打席の結果の割合。

    打席の結果の重みから計算する（左右の差・疲れ・度胸・作戦・守った選手の効きは入れない）。"""
    from dataclasses import replace

    sim = _ability_table_simulator()
    base = _neutral_player()
    batter, pitcher = replace(base, bats="R"), replace(base, throws="L", bats="L")

    def rates(b, p, defense=50.0):
        return {key: round(rate, 4 if key == "home_run" else 3)
                for key, rate in _plate_appearance_rates(sim, b, p, defense).items() if key != "run_value"}

    out = {}
    for key in ABILITY_TABLE_BATTER:
        out[f"打者 {key}"] = {lv: rates(replace(batter, **{key: lv}), pitcher) for lv in ABILITY_TABLE_LEVELS}
    for key in ABILITY_TABLE_PITCHER:
        levels = {30: 125, 50: 140, 80: 150, 95: 155} if key == "velocity_kmh" else {lv: lv for lv in ABILITY_TABLE_LEVELS}
        out[f"投手 {key}"] = {lv: rates(batter, replace(pitcher, **{key: value})) for lv, value in levels.items()}
    out[TEAM_DEFENSE_LABEL] = {lv: rates(batter, pitcher, float(lv)) for lv in ABILITY_TABLE_LEVELS}
    return out


def ability_run_values() -> dict[str, float]:
    """1打席の得点の価値の差。能力50・球速128km/hから1項目だけ10点（球速は5km/h）上げる。"""
    from dataclasses import replace

    sim = _ability_table_simulator()
    batter = _neutral_player()
    pitcher = replace(batter, velocity_kmh=128)
    base = _plate_appearance_rates(sim, batter, pitcher)["run_value"]
    changes = {
        f"打者 {key}": _plate_appearance_rates(sim, replace(batter, **{key: 60}), pitcher)["run_value"] - base
        for key in ABILITY_TABLE_BATTER
    }
    for key in ABILITY_TABLE_PITCHER:
        value = 133 if key == "velocity_kmh" else 60
        changes[f"投手 {key}"] = (
            _plate_appearance_rates(sim, batter, replace(pitcher, **{key: value}))["run_value"] - base
        )
    changes[TEAM_DEFENSE_LABEL] = _plate_appearance_rates(sim, batter, pitcher, 60.0)["run_value"] - base
    return changes


ACE_TABLE_SEED = 20261022
ACE_TABLE_PERCENTILES = (("中央値", 0.50), ("上位10%の境界", 0.90), ("上位1%の境界", 0.99))


def _ace_matchups(book):
    from dataclasses import replace

    from game_core.team_strength import TeamStrengthGenerator

    team = TeamStrengthGenerator(ROOT / "config" / "abilities")
    year = book.first_year
    batting = {key: [] for key in ABILITY_TABLE_BATTER}
    aces = []
    for school_id in book.school_ids:
        players = book.roster(year, school_id).players
        pitchers = []
        for player in players:
            if player.primary_position == "P":
                pitchers.append(book.base_ability(player))
            elif player.academic_year == 3:
                snapshot = book.base_ability(player)
                for key, values in batting.items():
                    values.append(getattr(snapshot, key))
        if pitchers:
            rated = [(team._pitcher_quality(pitcher), pitcher) for pitcher in pitchers]
            aces.append(min(rated, key=lambda row: (-row[0], row[1].player_id)))
    aces.sort(key=lambda row: (row[0], row[1].player_id))
    batter = replace(_neutral_player(), primary_position="1B",
                     **{key: statistics.median(values) for key, values in batting.items()})
    # 1パーセント幅で平均し、境界にいる選手1人の能力のばらつきに左右されにくくする。
    samples = {}
    count = len(aces)
    for label, percentile in ACE_TABLE_PERCENTILES:
        first = int(count * (percentile - 0.005))
        last = max(first + 1, math.ceil(count * (percentile + 0.005)))
        samples[label] = [replace(pitcher, platoon_trait=None) for _, pitcher in aces[first:last]]
    return batter, samples


def ace_ability_table(batter, samples) -> dict:
    sim = _ability_table_simulator()
    result = {}
    for label, pitchers in samples.items():
        rates = [_plate_appearance_rates(sim, batter, pitcher, defense=60.0) for pitcher in pitchers]
        result[label] = {key: statistics.mean(row[key] for row in rates)
                         for key in ("strikeout", "walk", "average")}
    return result


def _starting_roster_ace_matchups():
    from game_core.annual_reputation import AnnualReputation
    from game_core.coaches import CoachBook
    from game_core.live_members import new_roster_book

    from .repository import DataRepository

    repo = DataRepository(ROOT / "data")
    book = new_roster_book(repo, ACE_TABLE_SEED)
    book.reputation = AnnualReputation(ROOT, ACE_TABLE_SEED)
    book.coaches = CoachBook.generate(ROOT, (repo.team(sid) for sid in repo.schools),
                                      ACE_TABLE_SEED, first_year=book.first_year, reputation=book.reputation)
    book.build_rosters(book.first_year)
    return _ace_matchups(book)


def _neutral_player():
    """能力が全部50の架空の選手（投手の能力も持つ。変化球なし）。"""
    from dataclasses import fields, replace

    from game_core.abilities import PlayerAbilitySnapshot

    values = {}
    for f in fields(PlayerAbilitySnapshot):
        if f.name in ("player_id", "school_id"):
            values[f.name] = "FAKE-NEUTRAL"
        elif f.name == "primary_position":
            values[f.name] = "P"
        elif f.name == "pitch_repertoire":
            values[f.name] = ()
        elif f.name == "position_aptitude":
            values[f.name] = tuple((pos, 50) for pos in ("P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"))
        elif f.name == "velocity_kmh":
            values[f.name] = 140
        elif f.name in ("bats", "throws"):
            values[f.name] = "R"
        elif f.type in ("int", "int | None", "float", "float | None"):
            values[f.name] = 50
        else:
            values[f.name] = None
    return PlayerAbilitySnapshot(**values)


def format_ability_table(table: dict, run_values: dict[str, float]) -> str:
    lines = ["能力ごとの効き（相手は全部50。三振・四死球は打席あたり、打率・長打率は打数あたり、本塁打は打席あたり）"]
    lines.append("得点の価値の差は1打席あたり。基準は能力50・球速128km/h。能力を10点（球速は5km/h）上げる。")
    for name, by_level in table.items():
        lines.append(f"  {name}　得点の価値の差 {run_values[name]:+.4f}: " + " / ".join(
            f"{lv}→三振{r['strikeout']:.3f} 四死球{r['walk']:.3f} 打率{r['average']:.3f} 長打率{r['slugging']:.3f} "
            f"本塁打{r['home_run']:.4f}" for lv, r in by_level.items()))
    return "\n".join(lines)


def _run_one(args):
    seed, until, min_team_games, exports, reference_abilities = args
    return seed, run_seed(seed, until, min_team_games=min_team_games, exports=exports,
                          reference_abilities=reference_abilities,
                          progress=lambda s, d: print(f"[{s}] {d}", file=sys.stderr, flush=True))


def _csv_dir(parser, flag: str, help_text: str) -> None:
    parser.add_argument(flag, nargs="?", type=Path, const=balance_export.DEFAULT_DIR, metavar="DIR",
                        help=f"{help_text}（DIR を省くと {balance_export.DEFAULT_DIR}/。リポジトリの外か out/ に置く）")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="新しく始めて進め、バランスの指標を出す")
    parser.add_argument("--seeds", help="カンマ区切りの乱数の種")
    parser.add_argument("--until", help="進める日（YYYY-MM-DD）")
    parser.add_argument("--workers", type=int, default=1, help="乱数の種を並べて進めるプロセスの数")
    parser.add_argument("--ability-table", action="store_true",
                        help="能力ごとの効きの表だけを出す（試合は進めない）")
    parser.add_argument("--initial-reputation", action="store_true",
                        help="直近3年の夏の代表校の評判を、乱数加点前の値で集計する（試合は進めない）")
    parser.add_argument("--coach-personnel", action="store_true",
                        help="開始時・新任の監督評判と年度ごとの能力の分布を出す（試合は進めない）")
    parser.add_argument("--min-team-games", type=int, default=8,
                        help="個人成績の上位に入れる選手のチームの最少試合数（年度ごと）")
    parser.add_argument("--actual-tournaments", type=int, default=10,
                        help="実際の値に使う直近の夏の甲子園の大会の数（進める年数にそろえる）")
    parser.add_argument("--reference-abilities", type=Path, metavar="DIR",
                        help="同じ選手・勝敗に対する設定の比較（比較元の config/abilities）。"
                             "編成に監督の打順の型・調子の加点・DH・実際の先発投手は指定しない")
    parser.add_argument("--json", type=Path, help="結果をJSONで書く先（リポジトリの外に置く）")
    _csv_dir(parser, "--csv", "指標の CSV（metrics.csv・conditions.csv。--compare では compare.csv）を書く先")
    _csv_dir(parser, "--matches-csv", "試合ごとの一覧（matches_<種>.csv）を書く先")
    _csv_dir(parser, "--schools-csv", "学校×年度の一覧（schools_<種>.csv）を書く先")
    parser.add_argument("--matches-kinds", help="試合ごとの一覧に入れる大会の種類（カンマ区切り。省くと全部）")
    parser.add_argument("--matches-years", help="試合ごとの一覧に入れる年度（カンマ区切り。省くと全部）")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"),
                        help="2つの --json の結果を比べる（試合は進めない）。Markdown の表を出す")
    parser.add_argument("--only", help="--compare の Markdown に出す区分（カンマ区切り。例：§11,大差,強豪の続き方）")
    args = parser.parse_args(argv)
    if args.initial_reputation:
        result = initial_summer_reputation()
        print(f"{result['first_year']}〜{result['last_year']}年　夏の代表 {result['representatives']}校")
        print("評判 " + "、".join(f"{rank} {count}校" for rank, count in result["by_rank"].items()))
        below = result["below_weak_school"]
        print("甲子園未出場で県内実績の少ない学校の最上位を下回る代表 "
              + (f"{below}校" if below is not None else "比較対象なし"))
        if args.json:
            args.json.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    if args.ability_table:
        print(format_ability_table(ability_table(), ability_run_values()), flush=True)
        print(f"エース対3年生野手の能力別中央値（新規開始の種 {ACE_TABLE_SEED}、守備力60、投手評価の分位点±0.5ポイント）")
        for label, row in ace_ability_table(*_starting_roster_ace_matchups()).items():
            print(f"  {label}　三振 {row['strikeout']:.1%}　四死球 {row['walk']:.1%}　被打率 {row['average']:.3f}")
        return 0
    if args.compare:
        only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
        print(balance_export.compare_files(*args.compare, csv_dir=args.csv, only=only))
        if args.csv:
            print(f"比較の CSV：{args.csv / 'compare.csv'}", file=sys.stderr)
        return 0
    if not args.seeds or not args.until:
        parser.error("--seeds と --until が必要です（--ability-table、--initial-reputation のときは不要）")
    seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    until = date.fromisoformat(args.until)
    if args.coach_personnel:
        result = {str(seed): run_coach_personnel(seed, until) for seed in seeds}
        output = json.dumps(result, ensure_ascii=False, indent=1)
        print(output)
        if args.json:
            args.json.write_text(output + "\n", encoding="utf-8")
        return 0
    started = time.time()
    exports = {
        "matches": args.matches_csv, "schools": args.schools_csv,
        "match_kinds": [k.strip() for k in args.matches_kinds.split(",") if k.strip()] if args.matches_kinds else None,
        "match_years": [int(y) for y in args.matches_years.split(",") if y.strip()] if args.matches_years else None,
    }

    def progress(seed, day):
        print(f"[{seed}] {day} {time.time() - started:.0f}秒", file=sys.stderr, flush=True)

    from .repository import DataRepository
    from game_core.school_reputation import reputation_for

    # 実際の値：ゲームと同じ大会の数にそろえる（開始時の評判のランクは最初の乱数の種のもの）
    initial = reputation_for(str(ROOT))
    actual = actual_metrics(DataRepository(ROOT / "data"), args.actual_tournaments,
                            lambda school: initial.rank(school, seeds[0]))
    reports = {}
    if args.workers > 1 and len(seeds) > 1:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            jobs = [(s, until, args.min_team_games, exports, args.reference_abilities) for s in seeds]
            for seed, report in pool.map(_run_one, jobs):
                reports[seed] = report
        for seed in seeds:
            print(format_report(f"seed {seed}", reports[seed], actual), flush=True)
    else:
        for seed in seeds:
            reports[seed] = run_seed(seed, until, min_team_games=args.min_team_games, progress=progress,
                                     exports=exports, reference_abilities=args.reference_abilities)
            print(format_report(f"seed {seed}", reports[seed], actual), flush=True)
    first_year = min((int(y) for r in reports.values() for y in r if str(y).isdigit()), default=None)
    conditions = balance_export.run_conditions(seeds, f"{first_year}-04-01" if first_year else "", until)
    if args.json:
        args.json.write_text(json.dumps({**{str(k): v for k, v in reports.items()}, "actual": actual,
                                         "conditions": conditions},
                                        ensure_ascii=False, indent=1), encoding="utf-8")
    if args.csv:
        for path in balance_export.write_metrics(args.csv, reports, actual, conditions):
            print(f"CSV：{path}", file=sys.stderr)
    if len(seeds) > 1:
        print(format_report("平均", average(list(reports.values())), actual))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
