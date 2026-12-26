#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
enforce_quality_gate.py — Capability 품질 게이트: 기준 미달 업체를 checked_excluded_archive.json 으로 자동 이동
(표준 라이브러리만 사용 · --dry-run / --apply · --apply 시 백업 생성)

  통과 규칙 (하나라도 해당하면 메인 표 유지 · 모두 미달이면 아카이브 이동)
    · 감사재무 3항목(revenue · operating_margin · debt_to_equity) 확보 AND 연매출(USD 환산) ≥ $100M
    · ENR Top 250 International Contractors 등재 (enr_intl_rank 존재) — 감사재무 미수집 D등급도 보존
    · MDB 낙찰 원장 낙찰 ≥ 1건 — 감사재무 미수집 D등급도 보존
        - competitors.json 프로필 연결(profile_ids → awards.cid)
        - 또는 awards.co / jv 가 기업의 name_en·name_ko 와 정확히 일치(정규화 후 동일)

  예외 보존 화이트리스트 (config/whitelist 내장 · D등급 유지)
    · Odebrecht(구 OEC)           br_odebrecht
    · Saudi Binladin Group (SBG)  sa_sbg
    · Techint E&C                 ar_techint
    (글로벌 최상위 인지도 비상장 대표사 — 재무가 극히 작거나 미확인이어도 비교 보류 D등급으로 메인 유지)

  아카이브 이동 시 기록
    reason_codes ["SIZE"], reason_detail(연매출·ENR·원장 건수·전년 ENR 이력), reason(1줄),
    gate: {revenue_usd_b, enr_intl_rank, ledger_awards}

  사용법
    python3 work/mdb_competitor_capability/enforce_quality_gate.py --dry-run
    python3 work/mdb_competitor_capability/enforce_quality_gate.py --apply --backup-tag before_v70_gate
    옵션: --data PATH --archive PATH --ledger PATH --json OUT --tag v7.0
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.abspath(os.path.join(HERE, "..", ".."))
DATA_PATH = os.path.join(HERE, "capability_data.json")
ARCHIVE_PATH = os.path.join(HERE, "checked_excluded_archive.json")
LEDGER_PATH = os.path.join(HERE, "..", "mdb_standalone_v3", "competitors.json")
DEFAULT_JSON = os.path.join(HERE, "quality_gate_report.json")

MIN_REVENUE_USD = 100_000_000.0   # $100M

# ---------------------------------------------------------------------------
# config/whitelist (내장) — D등급 유지 예외 보존
# ---------------------------------------------------------------------------
WHITELIST = [
    {"id": "br_odebrecht", "label": "Odebrecht(구 OEC) — 글로벌 최상위 인지도 비상장 대표사(D등급 유지)",
     "patterns": ["odebrecht"]},
    {"id": "sa_sbg", "label": "Saudi Binladin Group (SBG) — 글로벌 최상위 인지도 비상장 대표사(D등급 유지)",
     "patterns": ["saudi binladin", "binladin"]},
    {"id": "ar_techint", "label": "Techint E&C — 글로벌 최상위 인지도 비상장 대표사(D등급 유지)",
     "patterns": ["techint"]},
]


def _now_kst():
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M:%S")


def _norm(s):
    return re.sub(r"[^0-9a-z가-힣]", "", (s or "").lower())


def _name_variants(c):
    out = set()
    for v in (c.get("name_en"), c.get("name_ko")):
        if not v:
            continue
        out.add(_norm(v))
        base = re.sub(r"\(.*?\)", "", v).strip()
        if base:
            out.add(_norm(base))
    out.discard("")
    return out


def build_award_index(ledger):
    by_co = {}
    by_cid = {}
    for a in ledger.get("awards") or []:
        co = _norm(a.get("co"))
        if co:
            by_co.setdefault(co, []).append(a)
        cid = a.get("cid")
        if cid:
            by_cid.setdefault(cid, []).append(a)
    return by_co, by_cid


def ledger_awards(c, by_co, by_cid):
    """기업의 MDB 원장 낙찰 매칭 건수 (프로필 + 정확 사명 일치)."""
    hits = []
    seen = set()
    for pid in (c.get("profile_ids") or []):
        for a in by_cid.get(pid, []):
            k = (a.get("y"), a.get("m"), a.get("co"), a.get("u"), a.get("p"))
            if k not in seen:
                seen.add(k)
                hits.append(a)
    for v in _name_variants(c):
        for a in by_co.get(v, []):
            k = (a.get("y"), a.get("m"), a.get("co"), a.get("u"), a.get("p"))
            if k not in seen:
                seen.add(k)
                hits.append(a)
    return hits


def whitelist_hit(c):
    cid = c.get("id")
    names = " ".join([str(c.get("name_ko") or ""), str(c.get("name_en") or "")]).lower()
    for w in WHITELIST:
        if cid == w["id"]:
            return w
        if any(p in names for p in w["patterns"]):
            return w
    return None


def evaluate(c, fx, by_co, by_cid):
    lb = c.get("local_b") or {}
    cur = c.get("currency")
    rate = fx.get(cur)
    rev = lb.get("revenue")
    oi = lb.get("operating_income")
    tl, eq = lb.get("total_liabilities"), lb.get("total_equity")
    rev_usd_b = (rev / rate) if (rev is not None and rate) else None
    core_missing = []
    if rev is None or rev <= 0:
        core_missing.append("revenue")
    if oi is None or rev in (None, 0):
        core_missing.append("operating_margin")
    if (tl is None or eq in (None, 0)) and c.get("debt_to_equity_pct_reported") is None:
        core_missing.append("debt_to_equity")
    if rate is None:
        core_missing.append("fx(%s)" % cur)
    core_ok = len(core_missing) == 0
    pass_revenue = rev_usd_b is not None and rev_usd_b * 1e9 >= MIN_REVENUE_USD
    pass_enr = c.get("enr_intl_rank") is not None
    awards = ledger_awards(c, by_co, by_cid)
    pass_ledger = len(awards) >= 1
    wl = whitelist_hit(c)
    # 통과 = 화이트리스트 OR ENR 등재 OR 원장 낙찰 ≥ 1건 OR (감사재무 3항목 + 연매출 ≥ $100M)
    keep = bool(wl) or pass_enr or pass_ledger or (core_ok and pass_revenue)
    if not core_ok and not (wl or pass_enr or pass_ledger):
        keep = False  # 감사재무 결측 + 비-ENR + 원장 0 → 기준 미달
    return {
        "id": c.get("id"), "name_ko": c.get("name_ko"), "name_en": c.get("name_en"),
        "nat": c.get("nat"), "nat_group": c.get("nat_group"),
        "revenue_usd_b": round(rev_usd_b, 4) if rev_usd_b is not None else None,
        "enr_intl_rank": c.get("enr_intl_rank"),
        "enr_prev_rank": c.get("enr_prev_rank"), "enr_prev_year": c.get("enr_prev_year"),
        "ledger_awards": len(awards),
        "core_ok": core_ok, "core_missing": core_missing,
        "pass_revenue": pass_revenue, "pass_enr": pass_enr, "pass_ledger": pass_ledger,
        "whitelisted": wl["label"] if wl else None,
        "keep": keep,
        "fiscal_period": c.get("fiscal_period"),
        "currency": cur, "revenue_local_b": rev,
    }


def archive_entry(c, ev):
    """메인 → 아카이브 이동용 레코드 생성."""
    rev_usd_m = (ev["revenue_usd_b"] or 0) * 1000.0
    bits = []
    bits.append("연매출 $%.1fM (%s %.2fbn)" % (rev_usd_m, ev["currency"], ev["revenue_local_b"] or 0))
    if ev["enr_intl_rank"] is None:
        extra = "ENR 미확인"
        if ev.get("enr_prev_rank"):
            extra += " (전년 %s ENR 해외 %s위)" % (ev.get("enr_prev_year") or "", ev["enr_prev_rank"])
        bits.append(extra)
    else:
        bits.append("ENR 해외 %s위" % ev["enr_intl_rank"])
    bits.append("MDB 원장 낙찰 %d건" % ev["ledger_awards"])
    if ev["core_ok"]:
        bits.append("감사재무 3항목 확보")
    else:
        bits.append("감사재무 결측: %s" % ", ".join(ev["core_missing"]))
    detail = " · ".join(bits)
    return {
        "id": c["id"],
        "name_ko": c.get("name_ko"),
        "name_en": c.get("name_en"),
        "nat": c.get("nat"),
        "nat_group": c.get("nat_group"),
        "enr_intl_rank": c.get("enr_intl_rank"),
        "enr_year": c.get("enr_year"),
        "enr_prev_rank": c.get("enr_prev_rank"),
        "enr_prev_year": c.get("enr_prev_year"),
        "former_names": list(c.get("former_names") or []),
        "listing_status": c.get("listing_status"),
        "listing_detail": c.get("listing_detail"),
        "profile_ids": list(c.get("profile_ids") or []),
        "reason_codes": ["SIZE"],
        "reason_detail": detail,
        "reason": "연매출 $100M 미만 · 비-ENR · MDB 원장 낙찰 0건 — 품질 게이트(v7.0)로 메인 표 제외(감사재무는 확보·보존)",
        "gate": {"revenue_usd_b": ev["revenue_usd_b"], "enr_intl_rank": ev["enr_intl_rank"],
                 "ledger_awards": ev["ledger_awards"], "core_ok": ev["core_ok"],
                 "fiscal_period": ev.get("fiscal_period")},
    }


def run(apply=False, data_path=DATA_PATH, archive_path=ARCHIVE_PATH, ledger_path=LEDGER_PATH,
        tag="v7.0", backup_tag="before_v70_gate"):
    data = json.load(open(data_path, encoding="utf-8"))
    arch = json.load(open(archive_path, encoding="utf-8"))
    ledger = json.load(open(ledger_path, encoding="utf-8"))
    fx = data["meta"]["fx_rates_per_usd"]
    by_co, by_cid = build_award_index(ledger)
    arch_ids = {a.get("id") for a in arch["companies"]}

    evals = [evaluate(c, fx, by_co, by_cid) for c in data["companies"]]
    moved = [e for e in evals if not e["keep"]]
    kept_wl = [e for e in evals if e["keep"] and e["whitelisted"]]
    kept_pass = [e for e in evals if e["keep"] and not e["whitelisted"]]

    report = {
        "tag": tag,
        "generated_at_kst": _now_kst(),
        "mode": "apply" if apply else "dry-run",
        "rules": {
            "pass_any": ["감사재무 3항목 + 연매출 USD ≥ $100M", "ENR Top 250 등재", "MDB 낙찰 원장 낙찰 ≥ 1건"],
            "whitelist": WHITELIST,
        },
        "scanned": len(evals),
        "kept": len(kept_pass),
        "kept_by_revenue": sum(1 for e in kept_pass if e["pass_revenue"] and e["core_ok"]),
        "kept_by_enr_only": sum(1 for e in kept_pass if not (e["pass_revenue"] and e["core_ok"]) and e["pass_enr"]),
        "kept_by_ledger_only": sum(1 for e in kept_pass if not (e["pass_revenue"] and e["core_ok"]) and not e["pass_enr"] and e["pass_ledger"]),
        "whitelisted": kept_wl,
        "moved_count": len(moved),
        "moved": moved,
        "start_counts": {"main": len(data["companies"]), "archive": len(arch["companies"])},
        "applied": False,
    }
    if not apply:
        return report

    if moved:
        bd = os.path.join(HERE, "capability_data.%s.json" % backup_tag)
        ba = os.path.join(HERE, "checked_excluded_archive.%s.json" % backup_tag)
        if not os.path.isfile(bd):
            shutil.copyfile(data_path, bd)
        if not os.path.isfile(ba):
            shutil.copyfile(archive_path, ba)
        mv_ids = {m["id"] for m in moved}
        by_id = {c["id"]: c for c in data["companies"]}
        new_arch = []
        for ev in moved:
            if ev["id"] in arch_ids:
                continue  # 이미 아카이브에 존재하면 중복 추가 안 함
            new_arch.append(archive_entry(by_id[ev["id"]], ev))
        arch["companies"].extend(new_arch)
        data["companies"] = [c for c in data["companies"] if c["id"] not in mv_ids]

        by_ng = {}
        for c in arch["companies"]:
            ng = c.get("nat_group") or "미확인"
            by_ng[ng] = by_ng.get(ng, 0) + 1
        am = arch["meta"]
        am["generated_at_kst"] = _now_kst()
        am["count"] = len(arch["companies"])
        am["by_nat_group"] = by_ng
        am["version"] = tag
        am["quality_gate_%s" % tag.replace(".", "")] = {
            "applied_at_kst": _now_kst(),
            "moved": sorted(mv_ids),
            "rules": {"min_revenue_usd": MIN_REVENUE_USD,
                      "pass_any": ["revenue >= $100M", "ENR", "MDB ledger award >= 1"],
                      "whitelist": [w["id"] for w in WHITELIST]},
        }
        am.setdefault("quality_gate_history", []).append(
            {"tag": tag, "moved": sorted(mv_ids), "at_kst": _now_kst()})

        dm = data["meta"]
        dm["title"] = ("MDB·EDCF 경쟁사 재무·역량(Capability) 원천 데이터 — 핵심 경쟁사 %d개사 "
                       "(%s · 12개 권역 · 아카이브 %d개사 별도 보존)"
                       % (len(data["companies"]), tag, len(arch["companies"])))
        dm["%s_gate_notes" % tag.replace(".", "")] = (
            "품질 게이트(%s): 전체 %d개사 스캔 → 통과 규칙 [감사재무 3항목 + (연매출 ≥ $100M OR ENR 등재 OR MDB 원장 낙찰 ≥ 1건)]. "
            "기준 미달 %d개사 아카이브 이동: %s. 화이트리스트 %d개사(D등급 유지): %s."
            % (tag, len(evals), len(mv_ids), ", ".join(sorted(mv_ids)),
               len(WHITELIST), ", ".join(w["id"] for w in WHITELIST))
        )
        dm["%s_gate_moved" % tag.replace(".", "")] = sorted(mv_ids)

        with open(data_path, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=1)
        with open(archive_path, "w", encoding="utf-8") as fp:
            json.dump(arch, fp, ensure_ascii=False, indent=2)

    report["applied"] = True
    report["end_counts"] = {"main": len(data["companies"]), "archive": len(arch["companies"])}
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Capability 품질 게이트 (기준 미달 → 아카이브 자동 이동)")
    ap.add_argument("--dry-run", action="store_true", help="미리보기 (기본)")
    ap.add_argument("--apply", action="store_true", help="실제 이동 (백업 생성)")
    ap.add_argument("--data", default=DATA_PATH)
    ap.add_argument("--archive", default=ARCHIVE_PATH)
    ap.add_argument("--ledger", default=LEDGER_PATH)
    ap.add_argument("--tag", default="v7.0")
    ap.add_argument("--backup-tag", default="before_v70_gate")
    ap.add_argument("--json", dest="json_out", default=DEFAULT_JSON)
    a = ap.parse_args(argv)
    if a.apply and a.dry_run:
        raise SystemExit("[gate] --apply 와 --dry-run 은 함께 쓸 수 없습니다.")
    if not a.apply and not a.dry_run:
        a.dry_run = True

    rep = run(apply=a.apply, data_path=a.data, archive_path=a.archive, ledger_path=a.ledger,
              tag=a.tag, backup_tag=a.backup_tag)

    print("=" * 90)
    print("[enforce_quality_gate] %s · 스캔 %d개사 · 이동 %d개사 · 통과 %d · 화이트리스트 %d"
          % ("APPLY" if a.apply else "DRY-RUN", rep["scanned"], rep["moved_count"], rep["kept"], len(rep["whitelisted"])))
    print("  통과 사유: 매출≥$100M %d · ENR(매출 미달·결측 포함) %d · 원장만 %d"
          % (rep["kept_by_revenue"], rep["kept_by_enr_only"], rep["kept_by_ledger_only"]))
    for w in rep["whitelisted"]:
        print("  · 화이트리스트 보존: %-34s %s" % (w["id"], w["name_ko"]))
    print("-" * 90)
    print("  %-34s %-26s %10s %6s %6s  %s" % ("id", "name", "rev $M", "ENR", "awards", "core"))
    for m in rep["moved"]:
        print("  %-34s %-26s %10.1f %6s %6d  %s"
              % (m["id"], (m["name_ko"] or "")[:26], (m["revenue_usd_b"] or 0) * 1000.0,
                 m["enr_intl_rank"] if m["enr_intl_rank"] is not None else "-",
                 m["ledger_awards"], "OK" if m["core_ok"] else "결측:" + ",".join(m["core_missing"])))
    print("-" * 90)
    print("  건수: %s → %s" % (rep["start_counts"], rep.get("end_counts") or rep["start_counts"]))
    print("=" * 90)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fp:
            json.dump(rep, fp, ensure_ascii=False, indent=2)
        print("[gate] report: %s" % a.json_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
