"""画面の表を CSV に書く（記録の画面の「CSVに出力」）。

表の中身は画面（``web/app.js`` の ``recordsCsvSections``）が、見えている表をそのまま文字の
行にして渡す。ここでは行を整えて書くだけで、記録を読み直さない（画面と同じ並び・絞り込みになる）。

- 表が1つならその行だけ。2つ以上（個人の記録の部門ごとの表など）なら、表ごとに見出しの行を置き、
  表の間を1行空ける
- Excel でそのまま開けるよう UTF-8（BOM付き）で書く（``balance_export.py`` と同じ）
"""
from __future__ import annotations

import csv
from pathlib import Path
import re

# ファイル名に使えない文字（Windows）
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def csv_rows(sections) -> list[list[str]]:
    """画面から受け取った表（``[{"title": 見出し, "rows": [[マス, ...], ...]}, ...]``）を CSV の行にする。
    行のない表は飛ばす。"""
    tables = []
    for section in sections or []:
        rows = [[_text(cell) for cell in row] for row in (section or {}).get("rows") or []]
        rows = [row for row in rows if any(row)]
        if rows:
            tables.append((_text((section or {}).get("title")), rows))
    if len(tables) == 1:
        return tables[0][1]
    out: list[list[str]] = []
    for title, rows in tables:
        if out:
            out.append([])
        if title:
            out.append([title])
        out.extend(rows)
    return out


def write_csv(path, rows: list[list[str]]) -> None:
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        csv.writer(handle).writerows(rows)


def safe_file_name(name) -> str:
    """保存の画面に最初に入れておくファイル名。使えない文字を除き、``.csv`` で終える。"""
    stem = _UNSAFE.sub("", _text(name)).strip(" .") or "記録"
    return stem if stem.lower().endswith(".csv") else f"{stem}.csv"


def _text(value) -> str:
    return "" if value is None else " ".join(str(value).split())
