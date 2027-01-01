# -*- coding: utf-8 -*-
"""ヨットマニアのデータ取得を一括実行し、data/ 配下に正規化JSONを書き出す。

- data/universities.json   加盟大学ディレクトリ（関東36校・近畿北陸10校）
- data/calendar.json       大会カレンダー（近畿北陸の日程 + 全国大会の最新情報）
- data/results_pdfs.json   成績PDFリンクの検知結果（初検知日を維持しながら日次マージ）
- data/meta.json           取得メタ情報（取得日時・出典一覧）

PDFはダウンロード・解析せず、リンク（URL・大会名・水域・クラス・検知日）のみを保存する。

取得の失敗・0件・前回の半分未満への減少があった出典は前回の内容を残し、非0で終了する。
"""
import json
import sys
import traceback
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_kanto
import fetch_kinki_hokuriku
import fetch_zennihon
from common import report_failure
from regions import REGIONS

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def merge_result_pdfs(new_pdfs: list[dict]) -> list[dict]:
    """既存データに新規取得分をマージし、初検知日(first_detected_at)を保持する。"""
    existing_path = DATA_DIR / "results_pdfs.json"
    existing = {}
    if existing_path.exists():
        for e in json.loads(existing_path.read_text(encoding="utf-8")):
            existing[e["id"]] = e

    today = date.today().isoformat()
    merged = {}
    for p in new_pdfs:
        prev = existing.get(p["id"])
        first_detected = prev["first_detected_at"] if prev else today
        merged[p["id"]] = {
            **p,
            "first_detected_at": first_detected,
            "last_seen_at": today,
        }
    # 今回のクロールで見つからなかった過去分も（リンク切れ確認用に）残しておく
    for pid, prev in existing.items():
        if pid not in merged:
            merged[pid] = prev

    out = sorted(merged.values(), key=lambda e: (e["first_detected_at"], e["id"]), reverse=True)
    return out


def previous(name: str, default):
    path = DATA_DIR / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def attempt(label: str, fn, failures: list[str]):
    """取得する。失敗したら理由を failures に足して None を返す（ほかの取得は続ける）。"""
    try:
        return fn()
    except Exception as e:
        traceback.print_exc()
        failures.append(f"{label}: 取得失敗（{e}）")
        return None


def keep_previous(label: str, new: list | None, old: list, failures: list[str]) -> list:
    """取得できなかったとき（None）と、前回の半分未満（0件を含む）に減ったときは前回を返す。"""
    if new is None:
        return old
    if len(new) * 2 < len(old):
        failures.append(f"{label}が{len(old)}件から{len(new)}件に減りました")
        return old
    return new


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    failures: list[str] = []
    old_univs = previous("universities.json", [])
    old_calendar = previous("calendar.json", [])

    # ---- 1. 加盟大学ディレクトリ ----
    kanto_new = attempt("関東学連", fetch_kanto.main, failures)
    kinki = attempt("近畿北陸学連", fetch_kinki_hokuriku.main, failures)
    kanto_univs = keep_previous("関東の加盟大学", kanto_new,
                                [u for u in old_univs if u["region"] == "kanto"], failures)
    kinki_univs = keep_previous("近畿北陸の加盟大学", kinki[0] if kinki else None,
                                [u for u in old_univs if u["region"] == "kinki-hokuriku"], failures)
    universities = kanto_univs + kinki_univs

    # ---- 2. 成績PDF・全国大会カレンダー ----
    old_events = [e for e in old_calendar if e["region"] == "kinki-hokuriku"]
    kinki_events = kinki[1] if kinki else None
    # 年度が替わった直後は日程が少なくてよいので比べない
    new_year = bool(kinki_events and old_events and kinki_events[0].get("year")
                    and kinki_events[0]["year"] != old_events[0].get("year"))
    if not new_year:
        kinki_events = keep_previous("近畿北陸の大会日程", kinki_events, old_events, failures)

    national = attempt("全日本学連の大会日程", fetch_zennihon.fetch_national_calendar, failures)
    national_events = None if national is None else [
        {
            "date_text": "",
            "event": f'{e["category"]} {e["title"]}',
            "region": "",
            "source": e["source"],
            "source_url": e["url"],
        }
        for e in national[0]
    ]
    calendar = kinki_events + keep_previous(
        "全国大会の情報", national_events, [e for e in old_calendar if e["region"] == ""], failures)
    schedule_pdfs = keep_previous("日程PDF", national[1] if national else None,
                                  previous("schedule_pdfs.json", []), failures)

    # 成績PDFは過去分を残してマージするので消えない。今回の検知が前回より大きく減ったら知らせる
    result_pdfs = attempt("全日本学連の成績PDF", fetch_zennihon.fetch_result_pdfs, failures)
    old_pdfs = previous("results_pdfs.json", [])
    last_seen = max((e.get("last_seen_at", "") for e in old_pdfs), default="")
    seen_last_time = [e for e in old_pdfs if e.get("last_seen_at", "") == last_seen]
    if result_pdfs is not None and len(result_pdfs) * 2 < len(seen_last_time):
        failures.append(f"成績PDFの検知が{len(seen_last_time)}件から{len(result_pdfs)}件に減りました")
    merged_pdfs = merge_result_pdfs(result_pdfs or [])

    # ---- 3. 書き出し ----
    (DATA_DIR / "universities.json").write_text(
        json.dumps(universities, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA_DIR / "calendar.json").write_text(
        json.dumps(calendar, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA_DIR / "results_pdfs.json").write_text(
        json.dumps(merged_pdfs, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA_DIR / "schedule_pdfs.json").write_text(
        json.dumps(schedule_pdfs, ensure_ascii=False, indent=1), encoding="utf-8")

    sources = [
        {"label": "関東学生ヨット連盟", "url": "https://kantogakuren.org/members"},
        {"label": "近畿北陸学生ヨット連盟", "url": "https://www.kinhokugakuren.com/スケジュール"},
        {"label": "全日本学生ヨット連盟", "url": "https://www.zennihon201809.com/"},
    ]
    meta = {
        # 取れなかった出典があるときは、更新日時を前回のままにする
        "fetched_at": (failures and previous("meta.json", {}).get("fetched_at"))
                      or datetime.now().isoformat(timespec="seconds"),
        "sources": sources,
        "region_count": len(REGIONS),
        "university_count": len(universities),
        "calendar_count": len(calendar),
        "results_pdf_count": len(merged_pdfs),
    }
    (DATA_DIR / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    new_today = sum(1 for p in merged_pdfs if p["first_detected_at"] == date.today().isoformat())
    print(f"done: 大学{len(universities)}校 / カレンダー{len(calendar)}件 / "
          f"成績PDF{len(merged_pdfs)}件(本日新着{new_today}件)")
    if failures:
        report_failure("ヨットの取り込み失敗", "前回の内容を残します: " + " / ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
