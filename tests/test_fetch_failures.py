# -*- coding: utf-8 -*-
"""取り込みの失敗が成功扱いにならないことの確認（通信しない）。"""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import fetch_all
import fetch_pdf_results

UNIVS = [{"region": "kanto", "name": "A"}] * 4 + [{"region": "kinki-hokuriku", "name": "B"}] * 4
CALENDAR = [{"region": "kinki-hokuriku", "year": 2026}] * 4 + [{"region": ""}] * 2
PDFS = [{"id": str(i), "first_detected_at": "2026-01-01", "last_seen_at": "2026-12-31"} for i in range(4)]
FILES = {"universities.json": UNIVS, "calendar.json": CALENDAR, "results_pdfs.json": PDFS,
         "schedule_pdfs.json": [{}] * 2, "meta.json": {"fetched_at": "2026-12-31T00:00:00"}}


def down(*a):
    raise OSError("down")


@mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", "GITHUB_STEP_SUMMARY": ""})
class Failures(unittest.TestCase):
    def run_all(self, kanto, kinki, national, pdfs):
        with TemporaryDirectory() as d:
            for name, value in FILES.items():
                (Path(d) / name).write_text(json.dumps(value), encoding="utf-8")
            with mock.patch.object(fetch_all, "DATA_DIR", Path(d)), \
                    mock.patch.object(fetch_all.fetch_kanto, "main", kanto), \
                    mock.patch.object(fetch_all.fetch_kinki_hokuriku, "main", kinki), \
                    mock.patch.object(fetch_all.fetch_zennihon, "fetch_national_calendar", national), \
                    mock.patch.object(fetch_all.fetch_zennihon, "fetch_result_pdfs", pdfs):
                code = fetch_all.main()
            return code, {n: json.loads((Path(d) / n).read_text(encoding="utf-8")) for n in FILES}

    def test_all_down_keeps_previous_data(self):
        code, after = self.run_all(down, down, down, down)
        self.assertEqual(code, 1)
        for name, value in FILES.items():
            if name != "meta.json":
                self.assertCountEqual(after[name], value, name)
        self.assertEqual(after["meta.json"]["fetched_at"], "2026-12-31T00:00:00")

    def test_zero_results_keep_previous_data(self):
        code, after = self.run_all(lambda: [], lambda: ([], []), lambda: ([], []), lambda: [])
        self.assertEqual(code, 1)
        self.assertEqual(after["universities.json"], UNIVS)
        self.assertEqual(after["calendar.json"], CALENDAR)

    def test_new_year_calendar_is_not_compared(self):
        events = [{"region": "kinki-hokuriku", "year": 2027}]
        national = [{"category": "c", "title": "t", "source": "s", "url": "u"}]
        code, after = self.run_all(lambda: UNIVS[:4], lambda: (UNIVS[4:], events),
                                   lambda: (national, [{}] * 2), lambda: [dict(p) for p in PDFS])
        self.assertEqual(code, 0)
        self.assertEqual(after["calendar.json"][0], events[0])

    def test_pdf_download_failure_exits_nonzero(self):
        with TemporaryDirectory() as d:
            (Path(d) / "results_pdfs.json").write_text(
                json.dumps([{"id": "1", "url": "u", "filename": "f.pdf"}]), encoding="utf-8")
            with mock.patch.object(fetch_pdf_results, "DATA", Path(d)), \
                    mock.patch.object(fetch_pdf_results, "OUT_DIR", Path(d) / "parsed"), \
                    mock.patch.object(fetch_pdf_results, "fetch_bytes", down):
                self.assertEqual(fetch_pdf_results.main(), 1)


if __name__ == "__main__":
    unittest.main()
