"""AI分析用のデータを書き出す（記録をChatGPT・Claudeなどに読ませて展望・考察を書かせる）。

画面の「CSVに出力」（``screen/csv_export.py``）は見えている表をそのまま出す。こちらはAIが読む前提の形で、
範囲（大会・学校・歴史）ごとに1つのフォルダへ、README.md と CSV を書く。

- 1マスに1項目。結び付けの列は ``school_id``・``player_id``・``coach_id``・``competition_id``・
  ``match_id``・``year``（年度）。名前の列も並べる
- 文字コードは UTF-8（BOM付き。Excel でもそのまま開ける）。空欄は空文字
- 行のない表はファイルを作らない。README に出したファイルと各列の意味を書く
- 値は画面の読み取り（``screen/data.py`` の ``GameScreenData``）から取り、同じ計算を作り直さない。
  能力の項目と段階は画面と同じ定義（``screen/player_views.py``・``config/abilities/ability_scale_v1.json``・
  ``config/screen/screen_v1.json``）

今は大会の範囲だけ。学校戦力・選手能力は大会が始まるときに残した値（``competition_snapshots.py``）を出す。
残していない今の年度の大会（まだ始まっていない大会など）は、書き出した時点の値を出す。
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
import re

from .competition_snapshots import PREFECTURAL_LEVELS, ability_bytes, is_prefectural, single_prefecture_regions
from .competition_history import competition_status
from .competition_records import NATIONAL as NATIONAL_CATEGORIES
from .school_year import school_year_of
from .screen import player_records
from .screen.coach_views import RECORD_CATEGORIES as COACH_RECORD_LABELS
from .screen.ability_rankings import player_summary
from .screen.coach_views import ABILITY_LABELS as COACH_ABILITY_LABELS
from .screen.competition_views import POSITION_LABELS, REASON_LABELS, main_runtime, seed_numbers
from .screen.data import BASIS_LABELS
from .tournament_runtime import winner_next_matches
from .screen.koshien_records import actual_history
from .screen.record_filters import edition as record_edition
from .screen.player_views import (
    ABILITY_NAMES,
    BATTER_LABELS,
    CATCHER_LABELS,
    PITCHER_LABELS,
    ability_rows,
    ability_values,
    injury_row,
    rank,
)

ENCODING = "utf-8-sig"
FOLDER_PREFIX = "AI分析"
README_NAME = "README.md"
# ファイル名・フォルダ名に使えない文字（Windows）
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
HANDS = {"R": "右", "L": "左", "S": "両"}
LEVEL_RANK = {"local": 1, "regional": 2, "national": 3}
LEVEL_NAMES = {"local": "都道府県", "regional": "地区", "national": "全国"}
# 予選の大会を探すときの季節（選抜は前の秋の成績で選ぶ）
FEEDER_SEGMENT = {"national_invitational": "autumn"}
# 全国大会の種類 → 予選の大会か（学校の画面の年度ごとの成績の行で判定。level は大会の competition_level）
FEEDER_LEVELS = PREFECTURAL_LEVELS | {"regional"}
FEEDERS = {
    "national_championship": lambda r: r["segment"] == "summer" and r["level"] in FEEDER_LEVELS,
    "national_invitational": lambda r: (r["segment"] == "autumn" and r["level"] in FEEDER_LEVELS)
    or r["type"] == "national_autumn_championship",
    "national_autumn_championship": lambda r: r["segment"] == "autumn" and r["level"] == "regional",
}
KIND_NOTE = ("本大会・予選。全国大会を大会の範囲で書き出したときの、出場校がこの大会に出るまでに戦った予選の大会"
             "（夏の地方大会、秋季県大会・秋季地区大会・神宮大会）の行は「予選」で、competition_id・大会名はその予選の大会。"
             "それ以外は「本大会」")
POINT_COMPETITION_NOTE = (
    "値をとった大会のID。「大会開始時」の行はその大会。「書き出した時点」の行は、大会の範囲では書き出した大会"
    "（大会開始時の値を残していないので、今の部員の値をその大会の行として出す）、学校の範囲では空欄（今の部員の値）")
# 学校の能力（画面の学校一覧の列と同じ並び・名前）
SCHOOL_ABILITIES = (("batting", "打撃"), ("pitching", "投手"), ("defense", "守備"), ("running", "走力"))
# 選手の能力の列の並び（画面の選手の画面と同じ名前。投手の能力 → 野手 → 捕手）
ABILITY_ORDER = tuple(key for key, _ in PITCHER_LABELS + BATTER_LABELS + CATCHER_LABELS)
# 一部の選手だけの能力（画面の選手の詳細と同じ：投手の能力は投手、捕手の能力は捕手だけに出る。ほかは全員）
ABILITY_HOLDERS = {
    **{key: "主な守備位置が投手の選手だけ（ほかの選手は空欄）" for key, _ in PITCHER_LABELS},
    **{key: "主な守備位置が捕手の選手だけ（ほかの選手は空欄）" for key, _ in CATCHER_LABELS},
}


# ---- 表とフォルダ ----


@dataclass
class Table:
    """1つの CSV。``columns`` は (列名, 説明)。"""

    name: str
    unit: str
    columns: list[tuple[str, str]]
    rows: list[dict] = field(default_factory=list)
    note: str = ""

    @property
    def file_name(self) -> str:
        return f"{self.name}.csv"


def safe_name(text) -> str:
    return _UNSAFE.sub("", " ".join(str(text or "").split())).strip(" .")


def folder_name(scope_name: str, day: str) -> str:
    return "_".join(part for part in (FOLDER_PREFIX, safe_name(scope_name), safe_name(day)) if part)


def write_tables(path: Path, table: Table) -> None:
    names = [name for name, _ in table.columns]
    with path.open("w", encoding=ENCODING, newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(names)
        for row in table.rows:
            writer.writerow([_cell(row.get(name)) for name in names])


def write_export(parent, name: str, tables: list[Table], readme) -> dict:
    """``parent`` の中にフォルダ ``name`` を作り（あれば ``name_2`` …）、行のある表と README を書く。

    ``readme(書いた表)`` は README.md の本文を返す。"""
    parent = Path(parent)
    written = [table for table in tables if table.rows]
    if not written:
        raise ValueError("書き出すデータがありません")
    folder = parent / name
    number = 2
    while folder.exists():
        folder = parent / f"{name}_{number}"
        number += 1
    folder.mkdir(parents=True)
    for table in written:
        write_tables(folder / table.file_name, table)
    (folder / README_NAME).write_text(readme(written), encoding=ENCODING)
    return {
        "path": str(folder),
        "files": [README_NAME, *(table.file_name for table in written)],
        "row_counts": {table.file_name: len(table.rows) for table in written},
    }


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "有" if value else ""
    if isinstance(value, float):
        return f"{value:g}"
    return " ".join(str(value).split())


# ---- 列の定義（README にもそのまま書く） ----


def school_master_table() -> Table:
    return Table("学校マスター", "1行＝1校", [
        ("school_id", "学校のID。ほかのファイルの school_id と結び付く"),
        ("学校名", "画面に出す校名（略した名前）"),
        ("正式名", "学校の正式な名前"),
        ("都道府県", "学校のある都道府県"),
        ("地区", "秋の地区大会・選抜の地区（北海道・東北・関東・東京・北信越・東海・近畿・中国・四国・九州）"),
        ("公立/私立", "公立か私立か"),
        ("夏の代表地区", "夏の甲子園の代表が2校ある都道府県での区分（北北海道・南北海道・東東京・西東京）。ほかは空欄"),
    ])


def entrant_table() -> Table:
    return Table("大会出場校", "1行＝1大会×1チーム（連合チームは代表校の school_id）", [
        ("year", "年度（4月〜翌年3月）"),
        ("competition_id", "大会のID"),
        ("大会名", "大会の名前"),
        ("school_id", "学校のID（連合チームは代表校）"),
        ("学校名", "校名（連合チームは「代表校・ほかの学校」）"),
        ("都道府県", "学校のある都道府県"),
        ("連合の構成校", "連合チームのときの、代表校以外の構成校の school_id（「／」区切り）"),
        ("出場の経緯", "この大会に出た理由（前の大会の成績・21世紀枠・神宮枠・予選から・本大会からなど）"),
        ("シード", "シードの順（第1シード＝1）。シードでなければ空欄"),
        ("予選のブロック", "本大会の前の予選に出たときのブロック・地区の名前"),
        ("本大会の枠番号", "本大会の組み合わせの上からの位置（1から）。本大会に出ていなければ空欄"),
        ("初戦の相手 school_id", "この大会の最初の試合の相手"),
        ("初戦の相手", "最初の試合の相手の校名"),
        ("通算出場回数（実際）", "甲子園（夏・選抜）だけ。ゲーム開始前の実際の出場回数（夏は第107回、選抜は第98回まで）"),
        ("通算出場回数（ゲーム内）", "ゲームの中でこの大会の本大会に出た回数（今回も本大会に出たなら今回を含む。"
         "予選だけで敗れた回は数えない）。甲子園は実際＋ゲーム内が「〇回目」"),
        ("前回の出場年度", "前にこの大会の本大会に出た年度（実際の記録も含む）。初めてなら空欄"),
        ("最終成績", "この大会の成績（優勝・準優勝・ベスト4・3回戦敗退など。途中なら「勝ち残り」）"),
    ])


def match_table() -> Table:
    return Table("試合結果", "1行＝1試合（組み合わせが決まった試合。まだの試合は状態が「未実施」で得点が空欄）", [
        ("year", "年度"),
        ("competition_id", "大会のID"),
        ("大会名", "大会の名前"),
        ("大会の種類", KIND_NOTE),
        ("match_id", "試合のID（大会の中で一意。year・competition_id と合わせて結び付ける）"),
        ("日付", "試合の日"),
        ("回戦", "回戦（予選は段階とブロックの名前）"),
        ("状態", "終了・未実施"),
        ("勝者の進む試合", "勝った学校が次に出る試合の match_id（同じ大会の中。組み合わせから決まるので、試合の前でも"
         "入る）。同じ値の試合の勝者どうしが次に対戦する。抽選で組む回戦（夏の甲子園の準々決勝・準決勝など）へ進む試合は、"
         "抽選が済むまで空欄。次の試合の行が試合結果.csv にないことがある：両校が決まるまで行がないほか、"
         "予選の行は出場校の試合だけなので、出場校に勝った相手が次に出た試合（終わっていても）は出していない。"
         "決勝・3位決定戦・リーグ戦の試合と、予選のブロックの勝者が本大会のどこに入るかが試合でつながって"
         "いない試合は空欄"),
        ("先攻 school_id", "先攻の学校のID"),
        ("先攻 学校名", "先攻の校名"),
        ("後攻 school_id", "後攻の学校のID"),
        ("後攻 学校名", "後攻の校名"),
        ("先攻 得点", "先攻の得点"),
        ("後攻 得点", "後攻の得点"),
        ("勝者 school_id", "勝った学校のID"),
        ("先攻 イニング得点", "1回からの得点を「-」でつないだもの。行わなかった裏は「x」、サヨナラは「1x」"),
        ("後攻 イニング得点", "同上"),
        ("先攻 安打", "先攻の安打"),
        ("後攻 安打", "後攻の安打"),
        ("先攻 失策", "先攻の失策"),
        ("後攻 失策", "後攻の失策"),
        ("延長回数", "9回を超えた回の数（10回までなら1）。延長でなければ空欄"),
        ("タイブレーク", "タイブレーク（10回から無死一・二塁）になったら「有」"),
        ("コールド", "コールドゲームなら「7回コールド」のように終わった回"),
        ("勝ち投手 player_id", "勝利投手の選手ID"),
        ("勝ち投手", "勝利投手の名前"),
        ("負け投手 player_id", "敗戦投手の選手ID"),
        ("負け投手", "敗戦投手の名前"),
        ("先攻 強さの順位（出場校の中）", "学校戦力.csv の総合力の、この大会の出場校の中の順位（同じ時点）。"
         "出せないときは空欄"),
        ("後攻 強さの順位（出場校の中）", "同上"),
        ("詳細", "記録の少ない試合の印。個人成績のない試合は「得点のみ」、得点の記録もない試合は「勝敗のみ」"),
    ])


def player_match_table() -> Table:
    return Table("試合の個人成績", "1行＝1試合×1選手（出場した選手だけ）", [
        ("year", "年度"),
        ("competition_id", "大会のID"),
        ("大会の種類", KIND_NOTE),
        ("match_id", "試合のID（試合結果.csv と year・competition_id・match_id で結び付く）"),
        ("school_id", "選手の学校のID（連合チームの選手は自分の学校）"),
        ("team_school_id", "試合に出たチームの学校のID（連合チームは代表校、連合でなければ school_id と同じ）。試合結果.csv の先攻・後攻 school_id と結び付く"),
        ("player_id", "選手のID"),
        ("選手名", "選手の名前"),
        ("学年", "その時の学年"),
        ("打順", "打順（途中出場は入った打順）。打順に入らなかった投手は空欄"),
        ("出場", "先発・代打・代走・守備固め・途中出場（投手交代など）"),
        ("途中出場の回", "途中出場した回（「7回表」）"),
        ("守備位置", "守った位置の移り変わり（「遊→二」）。守備に就かなければ空欄"),
        ("打数", "打者の成績（打席に立たなかった選手は空欄。盗塁は打席がなくても出す）"),
        ("安打", ""), ("二塁打", ""), ("三塁打", ""), ("本塁打", ""), ("打点", ""),
        ("四死球", "四球＋死球"), ("三振", ""), ("盗塁", ""),
        ("投球回", "投手の成績（投げなかった選手は空欄）。「5 1/3」のように"),
        ("球数", ""), ("被安打", ""), ("与四死球", "与四球＋与死球"), ("奪三振", ""),
        ("失点", ""), ("自責点", ""),
        ("勝敗", "勝利投手は「勝」、敗戦投手は「敗」"),
    ])


def school_strength_table() -> Table:
    return Table("学校戦力", "1行＝1校×1時点", [
        ("year", "年度"),
        ("時点", "値をとった時点"),
        ("competition_id", POINT_COMPETITION_NOTE),
        ("大会名", "値をとった大会の名前"),
        ("school_id", "学校のID"),
        ("学校名", "校名"),
        ("総合力", "学校の総合力（部員の能力から計算。高いほど強い）"),
        ("総合ランク", "総合力の段階（画面と同じS〜G。README の「学校の総合力」）"),
        *((label, f"学校の{label}の力（総合力と同じ尺度）") for _, label in SCHOOL_ABILITIES),
        ("出場校の中の順位", "総合力の、この大会の出場校（連合チームの構成校も1校ずつ）の中の順位"),
        ("直前の県大会での順位", "総合力の、直前の県大会の出場校の中の順位（その県大会が始まったとき）。都道府県の"
         "大会（地区に属する都道府県が1つだけの地区大会も）ではこの大会の出場校の中の順位と同じ。地区大会・全国大会では、その学校が出た都道府県の大会のうち、"
         "この大会より前に始まった最後のもの。夏の東西東京・南北北海道・記念大会の分割した大会では、分けた大会の"
         "中の順位で、県全体の順位ではない"),
        ("直前の県大会", "「直前の県大会での順位」の元にした大会の名前"),
        ("評判", "学校の評判のランク（README の「評判」）"),
        ("新入生の質", "その年度の新入生の入部品質（全国の平均が0、大きいほど良い選手が入る）"),
        ("部員数", "その時点の部員の数（夏の大会で引退した3年生を除く）"),
        ("連合チーム", "この大会に連合チームで出たら「有」"),
        ("監督 coach_id", "監督のID"),
        ("監督名", "監督の名前"),
    ])


def player_ability_table(bands) -> Table:
    ability_columns = []
    for key in ABILITY_ORDER:
        label = ABILITY_NAMES[key]
        who = ABILITY_HOLDERS.get(key, "")
        if key == "velocity_kmh":
            ability_columns.append((label, f"最速（km/h）。{who}"))
            continue
        ability_columns.append((label, f"{label}の値（1〜100）。{who}" if who else f"{label}の値（1〜100）。全員"))
        ability_columns.append((f"{label}_段階", f"{label}の段階（{band_text(bands)}）" + (f"。{who}" if who else "")))
    return Table("選手能力", "1行＝1選手×1時点", [
        ("year", "年度"),
        ("時点", "値をとった時点"),
        ("competition_id", POINT_COMPETITION_NOTE),
        ("大会名", "値をとった大会の名前"),
        ("school_id", "学校のID"),
        ("player_id", "選手のID"),
        ("選手名", "選手の名前"),
        ("学年", "その時点の学年"),
        ("出身都道府県", "出身の都道府県"),
        ("県外出身", "学校と違う都道府県の出身なら「有」"),
        ("投打", "右投左打など"),
        ("主な守備位置", "本職の守備位置"),
        ("選手の総合", "能力ランキングの画面と同じ選手の総合（野手・投手で別の重み）"),
        *ability_columns,
        ("プロ注目", "能力ランキングのプロ注目に入る選手なら「有」"),
        ("プロ注目の理由", "入学時の有望選手、またはS段階の主な能力（「・」区切り）"),
        ("怪我", "その時点で怪我をしていれば重さ"),
        ("復帰予定日", "怪我から戻る見込みの日"),
        ("この大会のベンチ入り", "この大会の登録メンバー（20人まで）なら「有」、外れたら「無」。"
         "まだ決まっていない学校（その学校の最初の試合の前）は空欄"),
    ])


def top_record_table() -> Table:
    return Table("大会別上位記録", "1行＝1大会×1校（ゲームの中の結果。全国・地区大会はベスト8以上、都道府県の大会は"
                 "ベスト4以上。結果が確定した大会だけで、進行中の大会は入れない：記録の画面と同じ）", [
        ("year", "年度"),
        ("competition_id", "大会のID"),
        ("大会名", "大会の名前"),
        ("段階", "全国・地区・都道府県"),
        ("成績", "優勝・準優勝・ベスト4・ベスト8"),
        ("school_id", "学校のID（連合チームの構成校も1校ずつ）"),
        ("学校名", "校名"),
        ("都道府県", "学校の都道府県"),
        ("team_school_id", "大会に出たチームの代表校のID（連合でなければ school_id と同じ）"),
    ])


def year_record_table() -> Table:
    return Table("年度別記録", "1行＝1年度×1大会×1校（夏の甲子園・選抜・神宮大会の本大会に出た学校。組み合わせが決まって"
                 "まだ試合をしていない学校も入れる。ゲームの中の結果だけ）", [
        ("year", "年度（選抜は秋と同じ年度。2026年度の選抜は2027年3月）"),
        ("competition_id", "大会のID"),
        ("大会", "夏の甲子園・選抜・神宮"),
        ("回", "大会の回（第◯回）"),
        ("成績", "優勝・準優勝・ベスト4・ベスト8・2回戦敗退など。大会が終わっていなければ、敗れた学校だけ"
         "（勝ち残っている学校・まだ試合をしていない学校は空欄）"),
        ("大会の状況", "完了・進行中・未開催（記録の画面と同じ）"),
        ("school_id", "学校のID（連合チームの構成校も1校ずつ）"),
        ("学校名", "校名"),
        ("都道府県", "学校の都道府県"),
        ("出場枠", "一般・21世紀枠・神宮枠（21世紀枠・神宮枠は選抜だけ）"),
        ("team_school_id", "大会に出たチームの代表校のID（連合でなければ school_id と同じ）"),
    ])


def player_stat_table() -> Table:
    return Table("選手成績", "1行＝1選手×1大会（その大会の公式戦の合計。記録の画面の「個人の記録」と同じ集計）", [
        ("year", "年度"),
        ("competition_id", "大会のID"),
        ("大会名", "大会の名前"),
        ("大会の種類", KIND_NOTE),
        ("school_id", "選手の学校のID（連合チームの選手は自分の学校）"),
        ("学校名", "選手の学校の名前"),
        ("team_school_id", "試合に出たチームの学校のID（連合チームは代表校、連合でなければ school_id と同じ）。大会出場校.csv の school_id と結び付く"),
        ("player_id", "選手のID"),
        ("選手名", "選手の名前"),
        ("学年", "その年度の学年"),
        ("試合数", "出場した試合の数（打撃か投球の記録がある試合）"),
        ("打席", "打席の数"),
        ("打数", "打数"),
        ("安打", "安打"),
        ("打率", "安打÷打数（打数がなければ空欄）"),
        ("本塁打", "本塁打"),
        ("打点", "打点"),
        ("盗塁", "盗塁"),
        ("登板数", "投手として投げた試合の数（投げていなければ空欄）"),
        ("投球回", "投球回（「5 2/3」は5回と3分の2）"),
        ("勝利", "勝利投手になった数"),
        ("奪三振", "奪三振"),
        ("自責点", "自責点"),
        ("防御率", "自責点×9÷投球回（投球回がなければ空欄）"),
    ])


def coach_table() -> Table:
    return Table("監督履歴", "1行＝1監督×1在任期間（監督の画面の「在任」と同じ）", [
        ("coach_id", "監督のID"),
        ("監督名", "監督の名前（架空）"),
        ("school_id", "在任した学校のID"),
        ("学校名", "在任した学校の名前"),
        ("着任日", "着任した日（ゲーム開始前から在任の監督は設定上の日）"),
        ("退任日", "離れた日（この日から次の監督。在任中は空欄）"),
        ("着任年度", "着任した年度"),
        ("退任年度", "最後に在任した日の年度（在任中は空欄）"),
        ("在任年数", "在任の年数"),
        ("状態", "現任・異動・退任"),
        ("在任中の甲子園出場回数", "この在任期間に指揮した甲子園（春・夏）の出場回数。ゲーム開始後だけ数える。"
         "監督の画面と同じく初戦の日に数えるが、書き出した大会が甲子園で、出場が決まってまだ終わっていなければ、"
         "その大会も（初戦の前でも）数える"),
        ("在任中の甲子園の最高成績", "この在任期間に指揮した甲子園のいちばん良い成績（「夏の甲子園 ベスト4」など）"),
        ("在任中の優勝", "この在任期間に指揮して優勝した大会（「・」区切り。大会名と年度）"),
        *((label, f"監督の能力（今の値。1〜100）。{description}") for _, label, description in COACH_ABILITY_LABELS),
    ])


def band_text(bands) -> str:
    return "・".join(f"{band['grade']} {band['min']}以上" for band in bands[:-1]) + \
        f"・{bands[-1]['grade']} それ未満"


# ---- 大会の範囲 ----


class CompetitionExport:
    """1つの大会の出場校・試合・個人成績（と今の年度なら学校戦力・選手能力）。

    ``focus`` に学校ID（またはその集まり）を渡すと、その学校（連合チームならそのチーム）の行だけにする
    （学校の範囲、全国大会の出場校の予選）。"""

    def __init__(self, data, school_year, competition_id: str, focus=()):
        self.data = data
        self.year = int(school_year)
        self.cid = competition_id
        self.bracket = data.bracket(self.year, competition_id)
        self.competition = self.bracket["competition"]
        self.repo = data.service.repo
        self.row = self.repo.competitions.get(competition_id, {})
        season = data._season_of(self.year)
        self.season = season
        self.scheduled = season.competitions.get(competition_id) if season is not None else None
        if self.scheduled is None:
            raise ValueError("この大会はまだ組み合わせが決まっていません")
        self.main = main_runtime(self.scheduled)
        self.today = data.state.current_date
        live = getattr(data.state, "seasons", None)
        self.live = self.year in (live if live is not None else {data.state.year: data.state})
        self.current = self.live and self.year == data._current_year()
        self.notes: list[str] = []
        self.teams = self._teams()
        self.focus = frozenset([focus] if isinstance(focus, str) else focus) - {""}
        self.focus_teams = {team for team in self.teams if self.focus & set(self.members_of(team))}
        # 学校の戦力・選手の能力：大会が始まるときに残した値。なければ今の年度だけ書き出した時点の値
        self.snapshot = data.competition_snapshot(self.year, competition_id)
        self.point = f"大会開始時（{self.snapshot['taken_on']}）" if self.snapshot else ""
        if self.snapshot is None and self.current and not self.focus:
            self.snapshot = data.snapshot_now(self.year, competition_id)
            self.point = f"書き出した時点（{self.today.isoformat()}）"

    @property
    def name(self) -> str:
        return self.competition["name"]

    @property
    def scope_name(self) -> str:
        return f"{self.year}年度{self.competition.get('short_name') or self.name}"

    @property
    def title(self) -> str:
        return f"{self.name}（{self.year}年度）"

    def scope_lines(self) -> list[str]:
        """README の「書き出した範囲と時点」。"""
        return [
            f"- 範囲：大会「{self.name}」（{self.year}年度、competition_id {self.cid}、"
            f"{LEVEL_NAMES.get(self.competition.get('level', ''), '')}の大会、{self.competition.get('status_label', '')}）",
            f"- 書き出した時点（ゲームの中の日付）：{self.today.isoformat()}",
            self.point_line(),
            f"- 出場チーム：{len(self.teams)}",
            *self.feeder_lines(),
        ]

    def feeder_lines(self) -> list[str]:
        """README：予選の勝ち上がりの行（全国大会だけ）。"""
        feeders = self.feeder_competitions()
        if not feeders:
            return []
        names = "、".join(self.data.competition_display_name(self.year, cid) for cid, _ in feeders[:3])
        more = f"ほか{len(feeders) - 3}大会" if len(feeders) > 3 else ""
        return [f"- 予選の勝ち上がり：出場校がこの大会に出るまでに戦った予選の大会（{len(feeders)}大会：{names}{more}）の、"
                "出場校の試合と選手の成績も入れる（試合結果.csv・試合の個人成績.csv・選手成績.csv の「大会の種類」が"
                "「予選」の行）。相手の学校は試合結果.csv の行の中だけで、相手の選手の成績・予選の大会開始時の"
                "学校戦力・選手能力・強さの順位は出さない"]

    def point_line(self) -> str:
        """README の学校の戦力・選手の能力の時点（大会開始時の値があるか、書き出した時点の値か、なしか）。"""
        if not self.snapshot:
            return f"- 学校の戦力・選手の能力の時点：なし（{self.no_values_reason()}）"
        if self.point.startswith("書き出した時点"):
            return (f"- 学校の戦力・選手の能力の時点：{self.point}。この大会が始まるときの値をまだ残していない"
                    "（大会が始まる前、またはゲーム開始前に始まった大会）ので、今の部員から計算した値です。"
                    f"学校戦力.csv・選手能力.csv の competition_id はこの大会（{self.cid}）")
        return (f"- 学校の戦力・選手の能力の時点：{self.point}。大会が始まる日の、その日の試合の前の値です"
                "（都道府県の大会の選手は、大会が終わったらベスト8以上の学校だけ残す）")

    def no_values_reason(self) -> str:
        """学校戦力・選手能力を出せない理由（README）。"""
        if self.current and getattr(self.data.state, "rosters", None) is None:
            return "このセーブには選手の名簿がない（選手なしの進行）ので、能力の値を出していない"
        if not self.current:
            return "この大会が始まるときの値を残しておらず、今の年度の大会でもないので出していない"
        return "この大会が始まるときの値を残しておらず、今の部員の値も取得できなかったので出していない"

    # -- 出場校 --

    def _teams(self) -> list[str]:
        """大会に出たチーム（連合チームは代表校）。全国大会は画面の出場校一覧の並び、ほかは都道府県・ID順。"""
        ids = set(self.main.entrant_school_ids) if self.main is not None else set()
        for row in self.scheduled.matches.values():
            ids |= {team for team in (row.team1_id, row.team2_id) if team}
        listed = [row["school_id"] for row in self.bracket.get("entrants") or ()]
        rest = sorted(ids - set(listed), key=lambda sid: (
            self.repo.schools.get(sid, {}).get("prefecture_code", ""), sid))
        return [sid for sid in listed if sid in ids or not ids] + rest

    def members_of(self, team: str) -> tuple[str, ...]:
        union = self.data.union(team, self.cid, self.year)
        return tuple(union.schools) if union is not None else (team,)

    def schools(self) -> list[str]:
        """出場した学校（連合チームの構成校も入れる）。"""
        out = []
        for team in self.teams:
            for school in self.members_of(team):
                if school not in out:
                    out.append(school)
        return out

    def team_name(self, team: str) -> str:
        return self.data.union_name(team, self.cid, self.year) or self.data.names(team)

    def prefecture(self, school_id: str) -> str:
        code = self.repo.schools.get(school_id, {}).get("prefecture_code")
        return self.data.prefectures.get(code, "")

    def _matches(self) -> list:
        return sorted(
            (row for row in self.scheduled.matches.values() if row.team1_id and row.team2_id
             and (not self.focus or bool(self.focus_teams & {row.team1_id, row.team2_id}))),
            key=lambda row: (row.match_date or "9", row.match_id),
        )

    def round_name(self, row) -> str:
        if row.stage_code == "MAIN":
            return row.round_name
        return self.data.stage_label(row.match_id, row.group_name)

    def entrant_rows(self) -> list[dict]:
        data = self.data
        teams = [team for team in self.teams if team in self.focus_teams] if self.focus else self.teams
        results = data._results(self.year)
        history = data._appearance_history(self.cid, teams, self.year)
        kind = data._kind(self.cid)
        seeds = seed_numbers(self.main) if self.main is not None else {}
        slots = {
            school: index for index, school in enumerate(
                (school for school in (self.main.initial_slots if self.main else ()) if school), start=1)
        }
        basis = data._selection_basis(self.year, self.cid) if kind == "spring" else {}
        matches = self._matches()
        rows = []
        for team in teams:
            mine = [row for row in matches if team in (row.team1_id, row.team2_id)]
            first = mine[0] if mine else None
            opponent = (first.team2_id if first.team1_id == team else first.team1_id) if first else ""
            group = next((row.group_name or self.round_name(row) for row in mine if row.stage_code != "MAIN"), "")
            finish = next((r["finish"] for r in results.get(team, ()) if r["competition_id"] == self.cid), "")
            actual, game, last = self._appearances(team, kind, history)
            rows.append({
                "year": self.year, "competition_id": self.cid, "大会名": self.name,
                "school_id": team, "学校名": self.team_name(team), "都道府県": self.prefecture(team),
                "連合の構成校": "／".join(self.members_of(team)[1:]),
                "出場の経緯": self._route(team, results, basis, group),
                "シード": seeds.get(team), "予選のブロック": group,
                "本大会の枠番号": slots.get(team),
                "初戦の相手 school_id": opponent,
                "初戦の相手": self.team_name(opponent) if opponent else "",
                "通算出場回数（実際）": actual, "通算出場回数（ゲーム内）": game,
                "前回の出場年度": last, "最終成績": finish,
            })
        return rows

    def _appearances(self, team: str, kind: str, history: dict) -> tuple:
        """(実際の出場回数, ゲーム内の本大会の出場回数, 前回の出場年度)。

        過去の回数（``_appearance_history``）は本大会の出場校だけを数えるので、今回も本大会に
        出たチームだけ足す（予選だけで敗れたチームは足さない）。"""
        data = self.data
        this_year = data._series_year(self.cid, self.year)
        game_years = {y for y in history.get(team, {}).get("appear", ()) if y < this_year}
        actual_count, actual_years = None, set()
        if kind:
            count, years, _ = actual_history(data.actual_koshien.get(team, {}).get(kind), kind)
            actual_count, actual_years = count, set(years)
        before = [y for y in game_years | actual_years if y < this_year]
        # 選抜は回数を暦の年で数える（3月の大会）。年度に直す
        shift = this_year - self.year
        main = self.main is not None and team in self.main.entrant_school_ids
        return actual_count, len(game_years) + int(main), (max(before) - shift) if before else None

    def _route(self, team: str, results: dict, basis: dict, group: str) -> str:
        """出場の経緯。この大会の予選に出たチームは「予選（ブロック）から」、全国・地区大会は同じ年度の
        前の段階の大会の成績、都道府県の大会で予選のないチームは「本大会から」。"""
        if group:
            return f"予選（{group}）から"
        level = self.competition.get("level", "")
        if level == "local":
            return "本大会から"
        segment = FEEDER_SEGMENT.get(self.row.get("competition_type"), self.row.get("season_segment"))
        start = self.competition.get("start_date") or "9"
        feeders = [
            r for r in results.get(team, ())
            if r["competition_id"] != self.cid and r["segment"] == segment
            and LEVEL_RANK.get(r["level"], 0) < LEVEL_RANK.get(level, 0) and r["first_date"] < start
        ]
        feeders.sort(key=lambda r: (LEVEL_RANK.get(r["level"], 0), r["first_date"]))
        text = f"{feeders[-1]['competition_name']} {feeders[-1]['finish']}" if feeders else ""
        special = BASIS_LABELS.get(basis.get(team, ""))
        if special:
            return f"{special}（{text}）" if text else special
        return text

    # -- 学校マスター --

    def master_rows(self) -> list[dict]:
        return school_master_rows(self.data, self.schools(), self.year)

    # -- 試合 --

    def match_rows(self, details: dict) -> list[dict]:
        tiebreak = _tiebreak_inning(self.data)
        ranks = self.entrant_ranks()
        following = winner_next_matches(self.scheduled.runtime)
        rows = []
        for row in self._matches():
            view = details.get(row.match_id)
            board = {line["school_id"]: line for line in (view or {}).get("board") or ()}
            decisions = (view or {}).get("decisions") or {}
            innings = max((len(line["cells"]) for line in board.values()), default=0)
            done = row.status == "completed"
            out = {
                "year": self.year, "competition_id": self.cid, "大会名": self.name, "大会の種類": "本大会",
                "match_id": row.match_id, "日付": row.match_date, "回戦": self.round_name(row),
                "状態": "終了" if done else "未実施", "勝者の進む試合": following.get(row.match_id, ""),
                "先攻 school_id": row.team1_id, "先攻 学校名": self.team_name(row.team1_id),
                "後攻 school_id": row.team2_id, "後攻 学校名": self.team_name(row.team2_id),
                "先攻 得点": row.team1_score if done else None,
                "後攻 得点": row.team2_score if done else None,
                "勝者 school_id": row.winner_id if done else "",
                "延長回数": innings - 9 if innings > 9 else None,
                "タイブレーク": bool(tiebreak and innings >= tiebreak),
                "コールド": (view or {}).get("called", ""),
                "先攻 強さの順位（出場校の中）": ranks.get(row.team1_id),
                "後攻 強さの順位（出場校の中）": ranks.get(row.team2_id),
                "詳細": _detail_label(done, view, row),
            }
            for side, team in (("先攻", row.team1_id), ("後攻", row.team2_id)):
                line = board.get(team)
                if line is None:
                    continue
                out[f"{side} イニング得点"] = "-".join(cell or "0" for cell in line["cells"])
                out[f"{side} 安打"] = line.get("hits")
                out[f"{side} 失策"] = line.get("errors")
            for key, side in (("win", "勝ち投手"), ("loss", "負け投手")):
                if decisions.get(key):
                    out[f"{side} player_id"] = decisions[key]["player_id"]
                    out[side] = decisions[key]["name"]
            rows.append(out)
        return rows

    def details(self) -> dict:
        """match_id → 試合の画面のデータ（終わった試合だけ）。"""
        out = {}
        for row in self._matches():
            if row.status == "completed":
                out[row.match_id] = self.data.match(self.year, self.cid, row.match_id)
        return out

    def player_match_rows(self, details: dict) -> list[dict]:
        rows = []
        for match_id, view in details.items():
            if not _has_player_stats(view):
                continue
            decided = {
                (v["school_id"], v["player_id"]): label
                for key, label in (("win", "勝"), ("loss", "敗"))
                for v in [((view.get("decisions") or {}).get(key))] if v
            }
            for team in (view["team1_id"], view["team2_id"]):
                players = self._match_players(team)
                rows.extend(player_match_rows(view, team, players, decided,
                                              year=self.year, competition_id=self.cid))
        for row in rows:
            row["大会の種類"] = "本大会"
        return rows

    def _match_players(self, team: str) -> dict:
        """選手ID → 選手（学年を出すのに使う。試合の画面と同じ名簿から）。"""
        data = self.data
        if self.live:
            return self.fixed_bench(team) or data._union_roster_players(self.year, self.cid, team)
        return data._union_roster_players(self.year, self.cid, team)

    def fixed_bench(self, team: str) -> dict | None:
        """確定済みのベンチ入り（選手ID → 選手）。まだ決まっていなければ None。

        出場メンバーを読む入口（``GameScreenData._players``）は、ベンチ入りが決まっていないと
        その日の能力で選んで年度の状態に保存する。書き出しでゲームを変えないよう、保存済みの
        学校だけ読む（学校の詳細の ``_bench_info`` と同じ）。"""
        saved = getattr(self.season, "bench_members", None) or {}
        if f"{self.cid}:{team}" not in saved:
            return None
        return self.data._players(self.season, self.cid, team)

    # -- 学校の戦力・選手の能力 --

    def entrant_ranks(self) -> dict[str, int]:
        """学校ID → 総合力の出場校の中の順位（学校戦力.csv と同じ時点）。"""
        schools = self.snapshot["schools"] if self.snapshot else {}
        return {sid: row["rank"] for sid, row in schools.items() if row.get("rank")}

    def prefectural_ranks(self) -> dict[str, tuple[int, str]]:
        """学校ID → (直前の県大会での順位, その大会名)。都道府県の大会（1都道府県だけの地区大会も：
        ``is_prefectural``）はこの大会の出場校の中の順位、ほかの地区大会・全国大会は直前の都道府県の大会が
        始まったときの順位（3月の選抜は、翌年度の春季県大会が先に始まっていればそちら）。"""
        if is_prefectural(self.repo, self.cid):
            return {sid: (rank, self.name) for sid, rank in self.entrant_ranks().items()}
        return self.data.prefectural_ranks((self.year, self.year + 1), self.snapshot_schools(),
                                           self.snapshot["taken_on"])

    def snapshot_schools(self) -> list[str]:
        """値を残した学校（出場校の並び）。"""
        schools = self.snapshot["schools"] if self.snapshot else {}
        if self.focus:
            return [sid for sid in schools if sid in self.focus]
        listed = [sid for sid in self.schools() if sid in schools]
        return listed + [sid for sid in schools if sid not in listed]

    def strength_rows(self) -> list[dict]:
        if not self.snapshot:
            return []
        data = self.data
        unions = {school for team in self.teams for school in self.members_of(team) if len(self.members_of(team)) > 1}
        prefectural = self.prefectural_ranks()
        return [
            strength_row(data, self.year, self.point, sid, self.snapshot["schools"][sid],
                         prefectural=prefectural.get(sid, (None, "")), union=sid in unions,
                         competition=(self.cid, self.name))
            for sid in self.snapshot_schools()
        ]

    def bench(self) -> dict[str, tuple | None]:
        """学校ID → この大会のベンチ入りの選手ID（全員なら空の並び）。まだ決まっていなければ None。"""
        saved = getattr(self.season, "bench_members", None) or {}
        out = {}
        for team in self.teams:
            ids = saved.get(f"{self.cid}:{team}")
            for school in self.members_of(team):
                out[school] = tuple(ids) if ids is not None else None
        return out

    def player_ability_rows(self, bands) -> list[dict]:
        rosters = getattr(self.data.state, "rosters", None)
        if not self.snapshot or rosters is None:
            return []
        bench = self.bench()
        order = {sid: index for index, sid in enumerate(self.snapshot_schools())}
        build = AbilityRows(self.data, bands, self.repo)
        rows = []
        for player in sorted(self.snapshot["players"], key=lambda p: order.get(p["school_id"], len(order))):
            if self.focus and player["school_id"] not in self.focus:
                continue
            ids = bench.get(player["school_id"])
            row = build(self.year, self.point, player, competition=(self.cid, self.name))
            row["この大会のベンチ入り"] = "" if ids is None else ("有" if not ids or player["player_id"] in ids else "無")
            rows.append(row)
        return rows

    # -- 予選の勝ち上がり（全国大会） --

    def feeder_competitions(self) -> list[tuple[str, set[str]]]:
        """(予選の大会ID, その大会に出たこの大会の出場校)。全国大会だけ。出場校が出た順の大会の並び。

        夏の甲子園は夏の地方大会、選抜は同じ年度の秋季県大会・秋季地区大会（神宮大会に出ていれば神宮大会も）、
        神宮大会は秋季地区大会（学校の画面と同じ年度ごとの成績から）。"""
        rule = FEEDERS.get(self.row.get("competition_type", ""))
        if rule is None:
            return []
        results = self.data._results(self.year)
        found: dict[str, set[str]] = {}
        first: dict[str, str] = {}
        for sid in self.schools():
            for result in results.get(sid, ()):
                if rule(result) and result["competition_id"] != self.cid:
                    found.setdefault(result["competition_id"], set()).add(sid)
                    first[result["competition_id"]] = min(first.get(result["competition_id"], "9"),
                                                          result["first_date"])
        return [(cid, found[cid]) for cid in sorted(found, key=lambda cid: (first[cid], cid))]

    def feeder_rows(self):
        """予選の大会ごとの (試合結果, 試合の個人成績, 選手成績) の行。出場校の試合と選手だけで、
        強さの順位（予選の大会開始時の値）は出さない。"""
        for cid, schools in self.feeder_competitions():
            try:
                part = CompetitionExport(self.data, self.year, cid, focus=schools)
            except ValueError:
                continue
            details = part.details()
            matches = part.match_rows(details)
            for row in matches:
                row.update({"大会の種類": "予選", "先攻 強さの順位（出場校の中）": None,
                            "後攻 強さの順位（出場校の中）": None})
            players = [row for row in part.player_match_rows(details) if row["school_id"] in schools]
            stats = sorted(player_stat_rows(self.data, years={self.year}, competition_id=cid,
                                            school_ok=lambda sid, schools=schools: sid in schools),
                           key=lambda row: (row["school_id"], -row["試合数"], row["player_id"]))
            for row in players + stats:
                row["大会の種類"] = "予選"
            yield matches, players, stats

    # -- 監督 --

    def coach_ids(self) -> list[str]:
        """出場校の監督（大会開始時の値があればその監督、なければ今の監督）。"""
        book = getattr(self.data.state, "coaches", None)
        schools = self.snapshot["schools"] if self.snapshot else {}
        out = []
        for sid in self.schools():
            coach_id = (schools.get(sid) or {}).get("coach_id")
            if not coach_id and book is not None:
                coach = book.for_school(sid, on=self.today)
                coach_id = coach.coach_id if coach is not None else None
            if coach_id and coach_id not in out:
                out.append(coach_id)
        return out

    def coach_rows(self) -> list[dict]:
        if getattr(self.data.state, "coaches", None) is None:
            self.notes.append("監督履歴.csv：このセーブには監督の記録がないので出していない")
            return []
        return coach_rows(self.data, self.coach_ids(), upcoming=self.upcoming_koshien())

    def upcoming_koshien(self) -> dict[tuple[str, str], tuple[int, str]]:
        """(監督ID, 学校ID) → (年度, 大会ID)：この大会が甲子園で、出場が決まってまだ終わっていないときの、
        出場チームの今の監督（監督の画面は初戦の日に出場を数えるので、その前の分を足す）。"""
        season = (getattr(self.data.state, "seasons", None) or {}).get(self.year)
        book = getattr(self.data.state, "coaches", None)
        if not self.data._kind(self.cid) or season is None or book is None \
                or competition_status(season, self.cid) == "完了":
            return {}
        out = {}
        for team in self.teams:
            coach = book.for_school(team, on=self.today)
            if coach is not None:
                out[coach.coach_id, team] = (self.year, self.cid)
        return out

    # -- まとめ --

    def tables(self, bands) -> list[Table]:
        details = self.details()
        out = [
            school_master_table(), entrant_table(), match_table(), player_match_table(),
            school_strength_table(), player_ability_table(bands), player_stat_table(), coach_table(),
        ]
        master, entrants, matches, players, strength, abilities, stats, coaches = out
        master.rows = self.master_rows()
        entrants.rows = self.entrant_rows()
        matches.rows = self.match_rows(details)
        players.rows = self.player_match_rows(details)
        strength.rows = self.strength_rows()
        abilities.rows = self.player_ability_rows(bands)
        order = {sid: index for index, sid in enumerate(self.schools())}
        stats.rows = sorted(
            player_stat_rows(self.data, years={self.year}, competition_id=self.cid),
            key=lambda row: (order.get(row["school_id"], len(order)), -row["試合数"], row["player_id"]))
        for kind_rows in self.feeder_rows():
            for table, rows in zip((matches, players, stats), kind_rows):
                table.rows += rows
        coaches.rows = self.coach_rows()
        if not self.snapshot:
            self.notes.append(f"学校戦力.csv・選手能力.csv：{self.no_values_reason()}")
        elif self.point.startswith("書き出した時点"):
            self.notes.append(
                "学校戦力.csv・選手能力.csv・試合結果.csv の強さの順位は、大会が始まるときの値を残していない"
                f"ので、書き出した時点（{self.today.isoformat()}）の値")
        elif is_prefectural(self.repo, self.cid):
            self.notes.append(
                "選手能力.csv：都道府県の大会（1都道府県だけの地区大会も）は、大会が終わったらベスト8以上の学校の選手だけを残す"
                + ("（今は全出場校の選手）" if self.snapshot["prune"] else "（ほかの学校の選手は出していない）"))
        if any(row["詳細"] for row in matches.rows):
            self.notes.append("試合結果.csv：詳細が「得点のみ」「勝敗のみ」の試合は、個人成績・イニング得点がない"
                              "（ゲーム開始前に処理した試合など）")
        return out


class SchoolExport:
    """1つの学校の全年度：出た大会の出場・試合・個人成績、大会開始時と今の戦力・能力、選手成績、監督。

    大会ごとの行は大会の範囲（``CompetitionExport``）をその学校に絞って使う。"""

    def __init__(self, data, school_id: str):
        self.data = data
        self.repo = data.service.repo
        if school_id not in self.repo.schools:
            raise ValueError("その学校はありません")
        self.school_id = school_id
        self.today = data.state.current_date
        self.notes: list[str] = []
        self.years = sorted(data._years())
        self.competitions = [(year, cid) for year in self.years for cid in self._competitions_of(year)]

    def _competitions_of(self, year: int) -> list[str]:
        """その年度に出た大会（始まった順）。学校の画面と同じ年度ごとの成績（試合をした大会。連合チームで
        出た大会も）に、進行中の年度は組み合わせが決まってまだ試合をしていない大会も足す。"""
        data, sid = self.data, self.school_id
        first = {r["competition_id"]: r["first_date"] for r in data._results(year).get(sid, ())}
        season = (getattr(data.state, "seasons", None) or {}).get(year)
        for cid, scheduled in (season.competitions.items() if season is not None else ()):
            if cid in first:
                continue
            team = next((union.lead for union in data._union_teams(year, cid) if sid in union.schools), sid)
            days = [row.match_date or "9" for row in scheduled.matches.values() if team in (row.team1_id, row.team2_id)]
            main = main_runtime(scheduled)
            if days or (main is not None and team in main.entrant_school_ids):
                first[cid] = min(days, default="9")
        return sorted(first, key=lambda cid: (first[cid], cid))

    @property
    def name(self) -> str:
        return self.data.names(self.school_id)

    @property
    def scope_name(self) -> str:
        return self.name

    @property
    def title(self) -> str:
        return f"{self.name}（学校）"

    def scope_lines(self) -> list[str]:
        code = self.repo.schools[self.school_id].get("prefecture_code", "")
        years = f"{self.years[0]}〜{self.years[-1]}年度" if self.years else "なし"
        return [
            f"- 範囲：学校「{self.name}」（school_id {self.school_id}、{self.data.prefectures.get(code, '')}）の、"
            f"ゲームの中の全年度（{years}）",
            f"- 書き出した時点（ゲームの中の日付）：{self.today.isoformat()}",
            "- 学校の戦力・選手の能力の時点：出た大会ごとの大会開始時（大会が始まる日の、その日の試合の前の値）と、"
            "書き出した時点（今の部員）。都道府県の大会の選手は、ベスト8に残らなかった大会では残していない",
            f"- 出た大会：{len(self.competitions)}（組み合わせが決まってまだ試合をしていない大会も入れる）",
            "- 試合結果.csv はこの学校の試合（相手の得点なども同じ行）。試合の個人成績.csv・選手成績.csv は"
            "この学校の選手だけ（相手と、連合チームのほかの構成校の選手は入れない）",
            "- 監督履歴.csv はこの学校での在任期間だけ（ほかの学校に移った後・移る前の在任期間は入れない）",
        ]

    def coach_ids(self) -> list[str]:
        """この学校に在任した監督（着任の順）。"""
        try:
            periods = self.data.school_coaches(self.school_id)["coaches"]
        except ValueError:
            return []
        return list(dict.fromkeys(period["coach_id"] for period in periods))

    def now_rows(self, bands) -> tuple[list[dict], list[dict]]:
        """書き出した時点の学校戦力・選手能力（今の部員）。"""
        now = self.data.school_now(self.school_id)
        if now is None:
            return [], []
        point = f"書き出した時点（{self.today.isoformat()}）"
        year = self.data._current_year()
        school = now["schools"][self.school_id]
        prefectural = self.data.prefectural_ranks((year - 1, year), [self.school_id], now["taken_on"])
        strength = [strength_row(self.data, year, point, self.school_id, school,
                                 prefectural=prefectural.get(self.school_id, (None, "")))]
        build = AbilityRows(self.data, bands, self.repo)
        return strength, [build(year, point, player) for player in now["players"]]

    def tables(self, bands) -> list[Table]:
        data, sid = self.data, self.school_id
        out = [
            school_master_table(), top_record_table(), entrant_table(), match_table(), player_match_table(),
            school_strength_table(), player_ability_table(bands), player_stat_table(), coach_table(),
        ]
        master, top, entrants, matches, players, strength, abilities, stats, coaches = out
        master.rows = school_master_rows(data, [sid], data._current_year())
        top.rows = top_record_rows(data, self.years, school_ok=lambda school: school == sid)
        missing = []
        for year, cid in self.competitions:
            try:
                part = CompetitionExport(data, year, cid, focus=sid)
            except ValueError:
                continue
            details = part.details()
            entrants.rows += part.entrant_rows()
            matches.rows += part.match_rows(details)
            players.rows += [row for row in part.player_match_rows(details) if row["school_id"] == sid]
            strength.rows += part.strength_rows()
            abilities.rows += part.player_ability_rows(bands)
            if not part.snapshot:
                missing.append(f"{year}年度{part.name}")
        now_strength, now_abilities = self.now_rows(bands)
        strength.rows += now_strength
        abilities.rows += now_abilities
        stats.rows = sorted(
            player_stat_rows(data, school_ok=lambda school: school == sid),
            key=lambda row: (row["year"], row["competition_id"], -row["試合数"], row["player_id"]))
        if getattr(data.state, "coaches", None) is None:
            self.notes.append("監督履歴.csv：このセーブには監督の記録がないので出していない")
        else:
            coaches.rows = coach_rows(data, self.coach_ids(), school_ok=lambda school: school == sid)
        if missing:
            self.notes.append("学校戦力.csv・選手能力.csv：大会が始まるときの値を残していない大会（"
                              + "・".join(missing) + "。ゲーム開始前に始まった大会など）の行は出していない")
        if any(row["詳細"] for row in matches.rows):
            self.notes.append("試合結果.csv：詳細が「得点のみ」「勝敗のみ」の試合は、個人成績・イニング得点がない"
                              "（ゲーム開始前に処理した試合など）")
        return out


class HistoryExport:
    """ゲームの中の全年度の、全国大会（夏の甲子園・選抜・神宮）と地区大会の上位の記録（記録の画面）。

    実際の記録（ゲーム開始前）は行に入れない。甲子園の出場回数だけ「通算出場回数（実際）」の列に出す。"""

    def __init__(self, data):
        self.data = data
        self.repo = data.service.repo
        self.today = data.state.current_date
        self.notes: list[str] = []
        self.years = sorted(data._years())

    @property
    def scope_name(self) -> str:
        return "記録"

    @property
    def title(self) -> str:
        return "記録（全年度）"

    def scope_lines(self) -> list[str]:
        years = f"{self.years[0]}〜{self.years[-1]}年度" if self.years else "なし"
        return [
            f"- 範囲：ゲームの中の全年度（{years}）の、夏の甲子園・選抜・明治神宮大会の記録と、"
            "全国大会・地区大会のベスト8以上",
            f"- 書き出した時点（ゲーム内の日付）：{self.today.isoformat()}",
            "- ゲーム開始前の実際の記録は行に入れていません（甲子園の出場回数だけ、大会出場校.csv の"
            "「通算出場回数（実際）」に出します）。",
        ]

    def national_competitions(self) -> list[tuple[int, str]]:
        """(年度, 大会ID)：全国大会のうち、試合のあった大会と、進行中の年度で組み合わせが決まった大会
        （年度ごとに始まった順）。"""
        out = []
        seasons = getattr(self.data.state, "seasons", None) or {}
        national = lambda cid: self.repo.competitions.get(cid, {}).get("competition_level") == "national"
        for year in self.years:
            first: dict[str, str] = {}
            for results in self.data._results(year).values():
                for result in results:
                    if national(result["competition_id"]):
                        cid = result["competition_id"]
                        first[cid] = min(first.get(cid, "9"), result["first_date"])
            season = seasons.get(year)
            for cid, scheduled in (season.competitions.items() if season is not None else ()):
                if cid in first or not national(cid):
                    continue
                main = main_runtime(scheduled)
                days = [row.match_date or "9" for row in scheduled.matches.values() if row.team1_id or row.team2_id]
                if days or (main is not None and main.entrant_school_ids):
                    first[cid] = min(days, default="9")
            out += [(year, cid) for cid in sorted(first, key=lambda cid: (first[cid], cid))]
        return out

    def status(self, year: int, cid: str) -> str:
        """大会の状況（記録の画面と同じ）。閉じた年度は「完了」。"""
        season = (getattr(self.data.state, "seasons", None) or {}).get(year)
        return competition_status(season, cid) if season is not None else "完了"

    def year_record_rows(self, parts) -> list[dict]:
        """年度別記録.csv の行。``parts`` は全国大会ごとの ``CompetitionExport``（出場チームの起点）。"""
        data = self.data
        rows = []
        for part in parts:
            year, cid = part.year, part.cid
            labels = data._basis_labels(year, cid)
            name = data.competition_display_name(year, cid)
            series = NATIONAL_SERIES.get(self.repo.competitions[cid].get("competition_type", ""), "")
            status = self.status(year, cid)
            results = data._results(year)
            found = []
            for order, team in enumerate(part.teams):
                for sid in part.members_of(team):
                    result = next((r for r in results.get(sid, ()) if r["competition_id"] == cid), None)
                    # 大会が終わるまでは、敗れた学校の成績だけ（勝ち残り・初戦前は空欄）
                    decided = result is not None and (status == "完了" or "勝ち残り" not in result["finish"])
                    code = self.repo.schools.get(sid, {}).get("prefecture_code", "")
                    found.append((-result["score"] if decided else 1, order, sid, {
                        "year": year, "competition_id": cid, "大会": series, "回": record_edition(name),
                        "成績": result["finish"] if decided else "", "大会の状況": status,
                        "school_id": sid, "学校名": data.names(sid),
                        "都道府県": data.prefectures.get(code, ""), "出場枠": labels.get(team, "一般"),
                        "team_school_id": team,
                    }))
            rows += [row for *_, row in sorted(found, key=lambda item: item[:3])]
        return rows

    def tables(self, bands=None) -> list[Table]:
        data = self.data
        out = [school_master_table(), year_record_table(), top_record_table(), entrant_table()]
        master, records, top, entrants = out
        parts = []
        for year, cid in self.national_competitions():
            try:
                parts.append(CompetitionExport(data, year, cid))
            except ValueError:
                continue
        records.rows = self.year_record_rows(parts)
        top.rows = top_record_rows(data, self.years, competition_ok=lambda result: self.repo.competitions.get(
            result["competition_id"], {}).get("competition_level") in STAGE_NAMES)
        for part in parts:
            entrants.rows += part.entrant_rows()
        schools = dict.fromkeys(row["school_id"] for table in (records, top, entrants) for row in table.rows)
        for row in entrants.rows:
            schools.update(dict.fromkeys(filter(None, row["連合の構成校"].split("／"))))
        master.rows = school_master_rows(data, list(schools), data._current_year())
        self.notes.append("大会出場校.csv は全国大会（夏の甲子園・選抜・神宮）だけ。地区大会・都道府県の大会の出場校は、"
                          "大会の範囲の書き出し（大会の画面）で出せます")
        return out


NATIONAL_SERIES = {"national_championship": "夏の甲子園", "national_invitational": "選抜",
                   "national_autumn_championship": "神宮"}


# ---- 行の組み立て（画面のデータから） ----


def school_master_rows(data, school_ids, year: int) -> list[dict]:
    repo = data.service.repo
    regions = _region_names(repo.data_dir)
    areas = _summer_areas(data, year)
    rows = []
    for sid in school_ids:
        school = repo.schools.get(sid, {})
        code = school.get("prefecture_code", "")
        rows.append({
            "school_id": sid, "学校名": data.names(sid), "正式名": data._official_name(sid),
            "都道府県": data.prefectures.get(code, ""),
            "地区": regions.get(data._regions.get(code, ""), ""),
            "公立/私立": "私立" if repo.ownership_type(sid) == "private" else "公立",
            "夏の代表地区": areas.get(sid, ""),
        })
    return rows


def player_match_rows(view: dict, team: str, players: dict, decided: dict, *,
                      year: int, competition_id: str) -> list[dict]:
    """試合の画面のデータ（``competition_views.match_detail``）から、1チームの選手ごとの行。"""
    lineup = (view.get("lineups") or {}).get(team) or {}
    starters = {p["player_id"] for p in lineup.get("players") or ()}
    if lineup.get("pitcher"):
        starters.add(lineup["pitcher"]["player_id"])
    entered = {}
    for change in view.get("lineup_changes") or ():
        if change.get("school_id") != team:
            continue
        incoming = [change.get("incoming")] + [b.get("incoming") for b in change.get("batting_changes") or ()]
        if change.get("pitcher_change"):
            incoming.append(change["pitcher_change"].get("incoming"))
        for person in incoming:
            if person and person["player_id"] not in starters and person["player_id"] not in entered:
                entered[person["player_id"]] = (
                    REASON_LABELS.get(change.get("reason"), "途中出場"),
                    f"{change['inning']}回{change['half']}",
                )
    batting = {row["player_id"]: row for row in (view.get("batting") or {}).get(team) or ()}
    pitching = {row["player_id"]: row for row in (view.get("pitching") or {}).get(team) or ()}
    order = list(batting) + [pid for pid in pitching if pid not in batting]
    rows = []
    for pid in order:
        bat, pitch = batting.get(pid), pitching.get(pid)
        player = players.get(pid)
        name = (bat or pitch)["name"]
        how, when = ("先発", "") if pid in starters or pid not in entered else entered[pid]
        position = (bat or pitch).get("position", "")
        row = {
            "year": year, "competition_id": competition_id, "match_id": view["match_id"],
            "school_id": getattr(player, "school_id", None) or team, "team_school_id": team,
            "player_id": pid, "選手名": name,
            "学年": player.academic_year if player is not None else None,
            "打順": (bat or {}).get("batting_order"),
            "出場": how, "途中出場の回": when,
            "守備位置": position if position not in ("守備出場なし", "配置記録なし") else "",
            "勝敗": decided.get((team, pid), ""),
        }
        if bat is not None and _came_to_bat(bat):
            row.update({
                "打数": bat["at_bats"], "安打": bat["hits"], "二塁打": bat["doubles"],
                "三塁打": bat["triples"], "本塁打": bat["home_runs"], "打点": bat["rbi"],
                "四死球": bat["walks"] + bat["hit_by_pitch"], "三振": bat["strikeouts"],
            })
        if bat is not None:
            # 盗塁は打席と別（代走の盗塁も出す）
            row["盗塁"] = bat["stolen_bases"]
        if pitch is not None and (pitch.get("outs") or pitch.get("batters_faced")):
            row.update({
                "投球回": pitch["innings"], "球数": pitch["pitches"], "被安打": pitch["hits_allowed"],
                "与四死球": pitch["walks"] + pitch["hit_batters"], "奪三振": pitch["strikeouts"],
                "失点": pitch["runs_allowed"], "自責点": pitch["earned_runs"],
            })
        rows.append(row)
    return rows


def school_year_of_day(day: str) -> int:
    from datetime import date

    return school_year_of(date.fromisoformat(day))


TOP_FINISHES = ("優勝", "準優勝", "ベスト4", "ベスト8")
STAGE_NAMES = {"national": "全国", "regional": "地区"}


def top_record_rows(data, years, *, school_ok=None, competition_ok=None) -> list[dict]:
    """大会別上位記録.csv の行（学校の画面・記録の画面と同じ年度ごとの成績 ``_results`` から）。
    都道府県の大会（夏の地方大会・春季・秋季の県大会）はベスト4以上、ほかはベスト8以上。結果が確定した大会だけ。"""
    repo = data.service.repo
    seasons = getattr(data.state, "seasons", None) or {}
    decided = {}

    def is_decided(year, cid):
        # 記録の画面と同じ確定した結果だけ（進行中の大会の途中で敗れた学校は入れない）。閉じた年度は確定
        if (year, cid) not in decided:
            season = seasons.get(year)
            decided[year, cid] = season is None or competition_status(season, cid) == "完了"
        return decided[year, cid]

    rows = []
    for year in years:
        for sid, results in data._results(year).items():
            if school_ok is not None and not school_ok(sid):
                continue
            for result in results:
                level = repo.competitions.get(result["competition_id"], {}).get("competition_level", "")
                best = TOP_FINISHES[:3] if level in PREFECTURAL_LEVELS else TOP_FINISHES
                if result["finish"] not in best or (competition_ok is not None and not competition_ok(result)):
                    continue
                if not is_decided(year, result["competition_id"]):
                    continue
                code = repo.schools.get(sid, {}).get("prefecture_code", "")
                rows.append({
                    "year": year, "competition_id": result["competition_id"],
                    "大会名": data.competition_display_name(year, result["competition_id"]),
                    "段階": STAGE_NAMES.get(level, "都道府県"), "成績": result["finish"],
                    "school_id": sid, "学校名": data.names(sid), "都道府県": data.prefectures.get(code, ""),
                    "team_school_id": result.get("union_lead") or sid,
                    "_order": (year, result["first_date"], result["competition_id"],
                               TOP_FINISHES.index(result["finish"]), sid),
                })
    rows.sort(key=lambda row: row["_order"])
    for row in rows:
        del row["_order"]
    return rows


def strength_row(data, year: int, point: str, sid: str, school: dict, *, prefectural=(None, ""),
                 union: bool = False, competition=("", "")) -> dict:
    """学校戦力.csv の1行（大会開始時の値などの学校の値 ``school`` から）。"""
    value = school["values"] or {}
    return {
        "year": year, "時点": point, "competition_id": competition[0], "大会名": competition[1],
        "school_id": sid, "学校名": data.names(sid),
        "総合力": value.get("overall"), "総合ランク": school_rank(value.get("overall"), data.config),
        **{label: value.get(key) for key, label in SCHOOL_ABILITIES},
        "出場校の中の順位": school["rank"], "直前の県大会での順位": prefectural[0], "直前の県大会": prefectural[1],
        "評判": school["reputation"],
        "新入生の質": _intake_quality(data, sid, year),
        "部員数": school["members"],
        "連合チーム": union,
        "監督 coach_id": school["coach_id"], "監督名": school["coach_name"],
    }


class AbilityRows:
    """選手能力.csv の行（大会開始時の値などの選手の行から。画面と同じ能力の項目・段階）。"""

    def __init__(self, data, bands, repo):
        self.data = data
        self.bands = bands
        self.config = data._ability_ranking_config()
        self.pitch_types = data.state.rosters.pitch_types()
        self.schools = repo.schools

    def __call__(self, year: int, point: str, player: dict, *, competition=("", "")) -> dict:
        data, bands = self.data, self.bands
        sid = player["school_id"]
        code = self.schools.get(sid, {}).get("prefecture_code", "")
        values = ability_values(ability_bytes(player), self.pitch_types)
        overall, reasons = player_summary(
            values, player["position"], player["prospect"], self.config, lambda v: rank(v, bands))
        injury = injury_row(*player["injury"]) if player["injury"] else None
        row = {
            "year": year, "時点": point, "competition_id": competition[0], "大会名": competition[1],
            "school_id": sid, "player_id": player["player_id"], "選手名": player["name"], "学年": player["grade"],
            "出身都道府県": data.prefectures.get(player["hometown"], ""),
            "県外出身": bool(player["hometown"]) and player["hometown"] != code,
            "投打": f"{HANDS.get(player['throws'], player['throws'])}投{HANDS.get(player['bats'], player['bats'])}打",
            "主な守備位置": POSITION_LABELS.get(player["position"], ""),
            "選手の総合": overall,
            "プロ注目": bool(reasons),
            "プロ注目の理由": "・".join(
                "入学時の有望選手" if reason == "prospect" else ABILITY_NAMES.get(reason, reason)
                for reason in reasons),
            "怪我": injury["label"] if injury else "",
            "復帰予定日": injury["return_date"] if injury else "",
        }
        for item in ability_rows(values, player["position"], bands):
            row[item["label"]] = item["value"]
            if item["rank"]:
                row[f"{item['label']}_段階"] = item["rank"]
        return row


def player_stat_rows(data, *, years=None, competition_id: str = "", school_ok=None) -> list[dict]:
    """選手成績.csv の行（記録の画面の個人の記録の集計 ``player_tallies`` から。1選手×1大会）。"""
    tallies = data.player_tallies()
    lookup = data._roster_lookup()
    totals: dict[tuple, dict] = {}
    for year, tally in sorted(tallies.items()):
        if years is not None and year not in years:
            continue
        parsed = tally.parsed()
        for kind, names in (("batters", player_records.BATTING), ("pitchers", player_records.PITCHING)):
            for y, cid, school, player, values in parsed[kind]:
                if (competition_id and cid != competition_id) or (school_ok is not None and not school_ok(school)):
                    continue
                entry = totals.setdefault((y, cid, school, player), {"grade": tally.grades.get(f"{y}|{player}")})
                entry[kind] = dict(zip(names, values))
    leads: dict[tuple, dict] = {}

    def lead_of(year, cid) -> dict[str, str]:
        """連合チームの構成校 → 代表校（その年度・大会）。"""
        if (year, cid) not in leads:
            leads[year, cid] = {school: team.lead for team in data._union_teams(year, cid) for school in team.schools}
        return leads[year, cid]

    rows = []
    for (year, cid, school, player), entry in totals.items():
        bat, pitch = entry.get("batters"), entry.get("pitchers")
        # 3月に始まる大会だけに出た年度は、まだその年度の名簿がない（前の年度の名簿で引く）
        name = lookup.name(year, school, player) or lookup.name(year - 1, school, player)
        row = {
            "year": year, "competition_id": cid, "大会名": data.competition_display_name(year, cid),
            "大会の種類": "本大会",
            "school_id": school, "学校名": data.names(school),
            "team_school_id": lead_of(year, cid).get(school, school), "player_id": player, "選手名": name,
            "学年": entry["grade"],
            "試合数": max((bat or {}).get("games", 0), (pitch or {}).get("games", 0)),
        }
        if bat is not None:
            average = player_records.category_value("average", bat)
            row.update({
                "打席": bat["plate_appearances"], "打数": bat["at_bats"], "安打": bat["hits"],
                "打率": player_records.average_label(average) if average is not None else "",
                "本塁打": bat["home_runs"], "打点": bat["rbi"], "盗塁": bat["stolen_bases"],
            })
        if pitch is not None and pitch["games"]:
            era = player_records.category_value("era", pitch)
            row.update({
                "登板数": pitch["games"], "投球回": player_records.innings_label(pitch["outs_recorded"]),
                "勝利": pitch["wins"], "奪三振": pitch["strikeouts"], "自責点": pitch["earned_runs"],
                "防御率": player_records.era_label(era) if era is not None else "",
            })
        rows.append(row)
    return rows


def coach_rows(data, coach_ids, *, school_ok=None, upcoming=None) -> list[dict]:
    """監督履歴.csv の行（監督の画面と同じ在任期間・大会の記録。``GameScreenData.coach_tenures``）。
    ``school_ok`` を渡すと、その学校での在任期間だけ。``upcoming``（(監督ID, 学校ID) → (年度, 大会ID)）は、
    出場が決まってまだ初戦の前の甲子園で、今の在任期間の出場回数に足す。"""
    labels = dict(COACH_RECORD_LABELS)
    rows = []
    for coach_id, person in data.coach_tenures(coach_ids).items():
        records = person["tournament_record"]["records"]
        abilities = {item["label"]: item["value"] for item in person["abilities"]}
        for period in person["periods"]:
            if school_ok is not None and not school_ok(period["school_id"]):
                continue
            start, end = period["start_date"], period["end_date"] or "9999"

            def within(day, period=period, start=start, end=end):
                return bool(day) and start <= day < end

            mine = [r for r in records if r["school_id"] == period["school_id"]]
            koshien = [r for r in mine if r["category"] in NATIONAL_CATEGORIES]
            appeared = {(r["year"], r["competition_id"]) for r in koshien
                        if r["appearance"] and within(r["first_game_date"])}
            if period["end_date"] is None and (coach_id, period["school_id"]) in (upcoming or {}):
                appeared.add(upcoming[coach_id, period["school_id"]])
            finished = [r for r in mine if r["personal_finish"] and within(r["decision_date"])]
            best = max((r for r in finished if r["category"] in NATIONAL_CATEGORIES),
                       key=lambda r: r["depth"], default=None)
            titles = [r["competition_name"] or f"{r['year']}年度{labels.get(r['category'], '')}"
                      for r in finished if r["personal_finish"] == "優勝"]
            rows.append({
                "coach_id": coach_id, "監督名": person["name"],
                "school_id": period["school_id"], "学校名": period["current_school_name"],
                "着任日": period["start_date"], "退任日": period["end_date"] or "",
                "着任年度": school_year_of_day(period["start_date"]),
                "退任年度": school_year_of_day(period["last_day"]) if period.get("last_day") else None,
                "在任年数": period["tenure_years"], "状態": period["status"],
                "在任中の甲子園出場回数": len(appeared),
                "在任中の甲子園の最高成績":
                    f"{labels[best['category']]} {best['personal_finish']}" if best is not None else "",
                "在任中の優勝": "・".join(titles),
                **abilities,
            })
    return rows


def _detail_label(done: bool, view, row) -> str:
    """試合結果の「詳細」：個人成績のない試合は「得点のみ」、得点もなければ「勝敗のみ」。

    履歴の記録があるか（``has_detail``）ではなく、実際に読めた個人成績・得点で決める
    （セーブの前後で同じ印になる）。"""
    if not done or _has_player_stats(view):
        return ""
    return "得点のみ" if row.team1_score is not None else "勝敗のみ"


def _has_player_stats(view) -> bool:
    return any((view or {}).get(table, {}).get(team) for table in ("batting", "pitching")
               for team in ((view or {}).get("team1_id"), (view or {}).get("team2_id")))


def _came_to_bat(stat: dict) -> bool:
    """打席に立ったか。打席数があればそれで、なければ打数・四死球・犠打・犠飛で見る。"""
    if stat.get("plate_appearances") is not None:
        return int(stat["plate_appearances"]) > 0
    return any(int(stat.get(key) or 0) for key in (
        "at_bats", "walks", "hit_by_pitch", "sacrifice_bunts", "sacrifice_flies"))


def school_rank(value, config: dict) -> str:
    """学校の総合力の段階（画面の ``rankOf`` と同じ。``screen_v1.json`` の ``ability_ranks``）。"""
    if value is None:
        return ""
    for label, minimum in config["ability_ranks"].items():
        if value >= minimum:
            return label
    return "G"


def _tiebreak_inning(data) -> int | None:
    import json

    path = data.config_root / "match" / "game_rules_v1.json"
    return json.loads(path.read_text(encoding="utf-8")).get("tiebreak", {}).get("start_inning")


def _intake_quality(data, school_id: str, year: int):
    rosters = getattr(data.state, "rosters", None)
    generator = getattr(rosters, "ability_generator", None)
    model = getattr(generator, "intake_model", None)
    if model is None:
        return None
    profile = model.profile(school_id=school_id, entry_year=year, base_seed=rosters.career_seed)
    return round(profile.intake_quality_z, 3)


def _region_names(data_dir) -> dict[str, str]:
    from .paths import resolve_data_file

    with resolve_data_file(data_dir, "baseball_regions.csv").open(encoding="utf-8-sig", newline="") as handle:
        return {row["region_id"]: row["region_name"] for row in csv.DictReader(handle)}


def _summer_areas(data, year: int) -> dict[str, str]:
    """学校ID → 夏の代表地区（夏の地方大会が2つある都道府県だけ。その年度の区分）。"""
    repo = data.service.repo
    by_prefecture: dict[str, list[dict]] = {}
    for cid, row in repo.competitions.items():
        if row.get("competition_type") == "summer_local_qualifier" and row.get("qualifying_area_id"):
            by_prefecture.setdefault(row.get("prefecture_code", ""), []).append(row)
    out = {}
    for rows in by_prefecture.values():
        if len(rows) < 2:
            continue
        for row in rows:
            name = data.competition_names(row["competition_id"], row["competition_name"])
            name = name.replace("夏・", "").removesuffix("大会")
            for sid in repo.group_school_ids({"source_area_ids": row["qualifying_area_id"]}, year):
                out[sid] = name
    return out


# ---- README ----

GAME_PREMISE = """\
## この資料について

- これは高校野球のシミュレーションゲーム「ココシミュNew」の**ゲームの中の世界**の記録です。
- 校名・所在地は実在の学校ですが、**選手・監督の名前と能力、ゲーム開始後の試合の結果はすべて架空**です。
- 分析・展望を書くときは、**ここにある数字だけを使ってください**。実在の選手名、現実の試合結果、
  現実の学校の強さ・評判の知識で補ったり、言い換えたりしないでください。
- ゲームは2026年4月に始まりました。甲子園の出場回数のうち、ゲーム開始前の分は実際の記録
  （夏は第107回〈2025年〉まで、選抜は第98回〈2026年3月〉まで）、それより後はゲームの中の結果です。
  「通算出場回数」は実際の記録＋ゲームの中の回数です。
"""

YEAR_RULES = """\
## 年度の数え方

- 年度は4月1日〜翌年3月31日（year の列）。2026年度は2026年4月〜2027年3月。
- 1年度の流れ：春季県大会（4〜5月）→ 春季地区大会 → 夏の地方大会（6〜7月）→ 夏の甲子園（8月）→
  秋季県大会 → 秋季地区大会 → 明治神宮大会（11月）→ 選抜（翌年3月）。
- 選抜はその年度の秋の地区大会の成績などで選ばれ、翌年3月に行われます。year は秋と同じ年度
  （2026年度の選抜は2027年3月の大会）。
- 3年生は自分の学校の夏の大会が終わると引退し、3月に卒業します。4月に新入生が入ります。
"""

VELOCITY_NOTE = (
    "球速は最速（km/h）。全国の3年生投手の平均は128〜129km/h、145km/h以上は1学年で100〜150人ほど、"
    "150km/h以上は1学年で十数人の目安です。"
)


def _single_region_text(export: CompetitionExport) -> str:
    """地区に属する都道府県が1つだけの地区大会（県大会と同じに扱う）の説明。都道府県名と季節は地区の所属から。"""
    seasons = {"spring": "春季", "summer": "夏", "autumn": "秋季"}
    found: dict[str, list[str]] = {}
    for (_, segment), code in sorted(single_prefecture_regions(export.repo).items(),
                                     key=lambda item: (item[1], list(seasons).index(item[0][1])
                                                       if item[0][1] in seasons else 9)):
        found.setdefault(code, []).append(seasons.get(segment, segment))
    if not found:
        return ""
    names = "、".join(f"{export.data.prefectures.get(code, code)}の{'・'.join(labels)}"
                      for code, labels in found.items())
    return ("地区大会のうち、地区に属する都道府県が1つだけのもの（" + names + "の地区大会）は県大会と同じに扱い、"
            "その大会の出場校の中の順位（その都道府県だけの大会の中の順位）を使います。")


def ability_notes(export, bands) -> list[str]:
    """README の「能力・強さの見方」（学校戦力・選手能力を出したときだけ）。"""
    data = export.data
    return [
        "## 能力・強さの見方",
        "",
        f"- 選手の能力は1〜100。段階は {band_text(bands)}（画面と同じ）。Sはプロ注目の選手だけで、"
        "全国でも1つの能力につき数十人です。",
        f"- {VELOCITY_NOTE}",
        "- 学校の総合力は、部員の能力から計算した学校の強さです。段階は "
        + "・".join(f"{label} {minimum}以上" for label, minimum in data.config["ability_ranks"].items())
        + "・G それ未満（画面と同じ）。",
        "- 学校戦力.csv の「出場校の中の順位」は、その大会の出場校の中での総合力の順位です（全国の順位は出していません）。"
        "「直前の県大会での順位」は、その学校が出た都道府県の大会のうち、この大会より前に始まった最後のもの"
        "（隣の列「直前の県大会」）の出場校の中の、その大会が始まったときの順位です。都道府県の大会ではこの大会の"
        "出場校の中の順位と同じです。夏の東西東京・南北北海道や記念大会で県を分けた大会では、分けた大会の中の"
        "順位なので、県全体の順位ではありません。"
        + _single_region_text(export)
        + "ゲームを始める前に始まった県大会は値を残していないので、最初の年度（2026年度）の春の地区大会では"
        "「直前の県大会」が空になります。",
        "- 評判は学校の人気・実績で、新入生の質に効きます。段階は " + _reputation_text(data) + "。",
        "- 新入生の質は全国の平均が0で、大きいほど能力の高い新入生が入ります（標準偏差はおよそ1）。",
        "",
    ]


def readme_text(export, tables: list[Table]) -> str:
    data = export.data
    bands = data._player_bands()
    lines = [
        f"# AI分析用データ：{export.title}",
        "",
        GAME_PREMISE,
        "## 書き出した範囲と時点",
        "",
        *export.scope_lines(),
        "",
        YEAR_RULES,
    ]
    written = {table.name for table in tables}
    if written & {"学校戦力", "選手能力"}:
        lines += ability_notes(export, bands)
    lines += [
        "## 出したファイル",
        "",
    ]
    for table in tables:
        lines += [f"### {table.file_name}（{len(table.rows)}行）", "", f"- {table.unit}", ""]
        lines += ["| 列 | 意味 |", "|---|---|"]
        lines += [f"| {name} | {text} |" for name, text in table.columns]
        lines.append("")
    lines += [
        "## 結び付け方",
        "",
        "- 学校は school_id、選手は player_id、監督は coach_id、大会は competition_id、年度は year で結び付けます。",
        "- 試合は year・competition_id・match_id の3つで1試合です（試合結果.csv と 試合の個人成績.csv）。",
        "- 選手の school_id は選手自身の学校です。連合チームは team_school_id（試合に出たチームの代表校。"
        "連合でなければ school_id と同じ）で試合結果.csv・大会出場校.csv と結び付きます。",
        "- 空欄は次のどれかです。",
        "  - まだ決まっていない：開幕前・試合前の成績や得点、ベンチ入り、勝ち残っている学校の最終成績など。"
        "大会が進むと埋まります",
        "  - 保存していない：ゲーム開始前に始まった大会の能力、記録の少ない試合の個人成績など（下の「出せなかったもの」）",
        "  - 当てはまらない：投手でない選手の投手の能力、投げていない選手の投手成績、連合でない学校の構成校、"
        "延長でない試合の延長回数など",
        "",
        "## 出せなかったもの",
        "",
    ]
    lines += [f"- {note}" for note in export.notes] or ["- なし"]
    lines.append("")
    return "\n".join(lines)


def _reputation_text(data) -> str:
    rep = getattr(data.state, "reputation", None)
    labels = list(getattr(rep, "rank_labels", None) or ())
    if not labels:
        return "・".join(data._reputation_labels())
    parts = []
    previous = 1.0
    for label, minimum in labels:
        share = (previous - float(minimum)) * 100
        parts.append(f"{label} 全国の{share:g}%")
        previous = float(minimum)
    return "・".join(parts) + "（上から順に）"


# ---- 入口 ----


def export_competition(data, school_year, competition_id: str, parent) -> dict:
    """大会の範囲を ``parent`` の中のフォルダに書く。書いたフォルダとファイルを返す。"""
    export = CompetitionExport(data, school_year, competition_id)
    bands = data._player_bands()
    tables = export.tables(bands)
    name = folder_name(export.scope_name, export.today.isoformat())
    return write_export(parent, name, tables, lambda written: readme_text(export, written))


def export_history(data, parent) -> dict:
    """歴史の範囲（記録の画面）を ``parent`` の中のフォルダに書く。書いたフォルダとファイルを返す。"""
    export = HistoryExport(data)
    tables = export.tables()
    name = folder_name(export.scope_name, export.today.isoformat())
    return write_export(parent, name, tables, lambda written: readme_text(export, written))


def export_school(data, school_id: str, parent) -> dict:
    """学校の範囲を ``parent`` の中のフォルダに書く。書いたフォルダとファイルを返す。"""
    export = SchoolExport(data, school_id)
    tables = export.tables(data._player_bands())
    name = folder_name(export.scope_name, export.today.isoformat())
    return write_export(parent, name, tables, lambda written: readme_text(export, written))


SCOPES = {
    "competition": lambda data, params, parent: export_competition(
        data, params.get("school_year"), params.get("competition_id", ""), parent),
    "school": lambda data, params, parent: export_school(data, params.get("school_id", ""), parent),
    "history": lambda data, params, parent: export_history(data, parent),
}


def export(data, scope: str, params: dict, parent) -> dict:
    """画面の「AI分析用に出力」の入口。``scope`` は範囲（``competition``・``school``・``history``）。"""
    if scope not in SCOPES:
        raise ValueError("その範囲はまだ出力できません")
    return SCOPES[scope](data, params or {}, parent)
