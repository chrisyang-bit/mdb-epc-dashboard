#!/usr/bin/env python3
"""
분기·반기·연차 재무 공시 주기 추적 및 일괄 갱신 스크립트 (update_financials.py)
- 상장사: 분기·반기·연차 공시 시즌(3·5·8·11월) 기준 next_review_due 자동 산정
- 비상장사: 연 1회(3~4월) 또는 반기(8월) 감사보고서 주기 기준 산정
- 유료/비공개 자료는 추정 금지(미확인 유지), 검증된 CSV/JSON만 반영

사용법:
  python3 update_financials.py --check-due
  python3 update_financials.py --check-due --as-of 2027-03-15
  python3 update_financials.py --from-json updates.json --dry-run
  python3 update_financials.py --from-csv updates.csv --rebuild
"""
import argparse
import csv
import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "capability_data.json"
ANALYZE_SCRIPT = BASE_DIR / "analyze_capability.py"
COMPACT_OUT = BASE_DIR / "capability_report_compact.json"
STANDALONE_DIR = BASE_DIR.parent / "mdb_standalone_v3"
STANDALONE_CAP = STANDALONE_DIR / "capability.json"

LISTED_MONTHS = (3, 5, 8, 11)   # FY(3월), Q1(5월), H1(8월), Q3(11월)
UNLISTED_MONTHS = (4,)          # 연 1회 감사보고서(4월)


def next_due_date(listing_status: str, as_of: dt.date) -> dt.date:
    months = LISTED_MONTHS if "상장" in (listing_status or "") and "비상장" not in (listing_status or "") else UNLISTED_MONTHS
    for m in months:
        cand = dt.date(as_of.year, m, 15)
        if cand >= as_of:
            return cand
    return dt.date(as_of.year + 1, months[0], 15)


def cycle_label(listing_status: str) -> str:
    if "상장" in (listing_status or "") and "비상장" not in (listing_status or ""):
        return "분기·반기·연차 (3·5·8·11월)"
    return "연 1회 감사 (4월)"


def check_due(as_of: dt.date):
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    companies = data.get("companies", [])
    is_season_month = as_of.month in LISTED_MONTHS or as_of.month in UNLISTED_MONTHS
    listed_due, unlisted_due = [], []
    for c in companies:
        ls = c.get("listing_status", "")
        is_listed = "상장" in ls and "비상장" not in ls
        nd = next_due_date(ls, as_of)
        item = {
            "id": c["id"],
            "name_ko": c["name_ko"],
            "nat_group": c.get("nat_group"),
            "listing_status": ls,
            "fiscal_period": c.get("fiscal_period"),
            "review_cycle": cycle_label(ls),
            "next_review_due": nd.isoformat(),
            "missing_fields": c.get("missing_fields", []),
        }
        if is_listed:
            listed_due.append(item)
        else:
            unlisted_due.append(item)
    summary = {
        "as_of": as_of.isoformat(),
        "is_disclosure_season": is_season_month,
        "total_companies": len(companies),
        "listed_count": len(listed_due),
        "unlisted_count": len(unlisted_due),
        "due_now_count": (len(listed_due) if as_of.month in LISTED_MONTHS else 0) + (len(unlisted_due) if as_of.month in UNLISTED_MONTHS else 0),
        "next_listed_cycle": next_due_date("상장", as_of).isoformat(),
        "next_unlisted_cycle": next_due_date("비상장", as_of).isoformat(),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def apply_updates(records, dry_run=False, rebuild=False):
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in data["companies"]}
    allowed = {
        "fiscal_period", "revenue_local_b", "operating_income_local_b", "net_income_local_b",
        "total_liabilities_local_b", "total_equity_local_b", "backlog_local_b",
        "backlog_revenue_basis_local_b", "credit_rating", "notes", "source_urls",
    }
    matched, unmatched = 0, []
    for r in records:
        cid = (r.get("id") or "").strip()
        if cid not in by_id:
            unmatched.append(cid or r.get("name_ko"))
            continue
        matched += 1
        if not dry_run:
            c = by_id[cid]
            for k in allowed:
                if k in r and r[k] not in ("", None):
                    c[k] = r[k]
    print(f"[update_financials] matched={matched}, unmatched={len(unmatched)}, dry_run={dry_run}")
    if unmatched:
        print(f"  unmatched: {unmatched}")
    if dry_run or matched == 0:
        return
    bak = BASE_DIR / f"capability_data.before_fin_{dt.date.today().strftime('%Y%m%d')}.json"
    shutil.copy2(DATA_PATH, bak)
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"  backup: {bak.name}")
    subprocess.run([sys.executable, str(ANALYZE_SCRIPT), "--md"], check=True)
    shutil.copy2(COMPACT_OUT, STANDALONE_CAP)
    if rebuild:
        subprocess.run([sys.executable, str(STANDALONE_DIR / "build_competitor_insight_report.py")], check=True)
        subprocess.run([sys.executable, str(STANDALONE_DIR / "build_standalone_html.py")], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-due", action="store_true")
    ap.add_argument("--as-of", default=dt.date.today().isoformat())
    ap.add_argument("--from-json")
    ap.add_argument("--from-csv")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    args = ap.parse_args()
    if args.check_due:
        check_due(dt.date.fromisoformat(args.as_of))
    elif args.from_json:
        recs = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        apply_updates(recs if isinstance(recs, list) else recs.get("companies", []), args.dry_run, args.rebuild)
    elif args.from_csv:
        with open(args.from_csv, encoding="utf-8-sig") as f:
            recs = list(csv.DictReader(f))
        apply_updates(recs, args.dry_run, args.rebuild)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
