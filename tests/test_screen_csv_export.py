"""正式な画面：記録の表を CSV に出力する（ScreenApi.export_csv）。"""
from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest

from phase2_engine.screen.app import ScreenApi
from phase2_engine.screen.csv_export import csv_rows, safe_file_name


class CsvRowsTests(unittest.TestCase):
    def test_one_table_is_rows_only(self):
        rows = csv_rows([{"title": "ランキング", "rows": [["順位", "学校"], ["1", "架空  高"], ["", ""]]}])
        self.assertEqual([["順位", "学校"], ["1", "架空 高"]], rows)

    def test_several_tables_get_titles_and_blank_lines(self):
        rows = csv_rows([
            {"title": "打率", "rows": [["順位", "選手"], ["1", "選手A"]]},
            {"title": "空", "rows": []},
            {"title": "本塁打", "rows": [["順位", "選手"]]},
        ])
        self.assertEqual(
            [["打率"], ["順位", "選手"], ["1", "選手A"], [], ["本塁打"], ["順位", "選手"]], rows,
        )

    def test_file_name(self):
        self.assertEqual("記録_ランキング_2027-05-03.csv", safe_file_name("記録_ランキング_2027-05-03"))
        self.assertEqual("記録A.csv", safe_file_name('記録/A?'))
        self.assertEqual("記録.csv", safe_file_name(""))
        self.assertEqual("a.CSV", safe_file_name("a.CSV"))


class ExportCsvTests(unittest.TestCase):
    sections = [{"title": "", "rows": [["学校", "出場"], ["架空高", "3"]]}]

    def test_writes_where_chosen_with_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            asked = []

            def dialog(name, directory):
                asked.append((name, directory))
                return str(Path(tmp) / "出力")  # 拡張子なしで選んでも .csv にする

            api = ScreenApi(None, save_dialog=dialog)
            result = api.export_csv("記録_年度別記録", self.sections)
            path = Path(tmp) / "出力.csv"
            self.assertEqual({"path": str(path), "row_count": 2}, result)
            self.assertEqual([("記録_年度別記録.csv", "")], asked)
            self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
            with path.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual([["学校", "出場"], ["架空高", "3"]], list(csv.reader(handle)))
            # 次は前に保存したフォルダから選ぶ
            api.export_csv("次", self.sections)
            self.assertEqual(tmp, asked[-1][1])

    def test_cancel_and_empty(self):
        api = ScreenApi(None, save_dialog=lambda name, directory: None)
        self.assertEqual({"cancelled": True}, api.export_csv("記録", self.sections))
        self.assertIn("error", api.export_csv("記録", [{"title": "x", "rows": []}]))

    def test_write_error_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = ScreenApi(None, save_dialog=lambda name, directory: (str(Path(tmp) / "無い" / "a.csv"),))
            self.assertIn("書き出せませんでした", api.export_csv("記録", self.sections)["error"])


if __name__ == "__main__":
    unittest.main()
