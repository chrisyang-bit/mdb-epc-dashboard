#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_archive_promotion.py — 아카이브 승격·재조사 후보 자동 점검 (표준 라이브러리만 사용)

  목적
    checked_excluded_archive.json(메인 제외 보존 목록) + capability_data.json(메인) + competitors.json(낙찰 원장)
    + company_aliases.json(있으면)을 스캔해 **메인 승격·재조사 후보**를 우선순위(P1/P2/P3)로 자동 발굴·리포트한다.
    (v6.5에서 수동으로 한 '아카이브 14개사 재검증 → 7개사 복원' 작업을 이후 주기적으로 반복하기 위한 점검 도구.)

  탐지 규칙 (우선순위 점수화)
    P1  · listing_status == '상장'
        · enr_intl_rank <= --enr-max(기본 100) AND listing_status == '미확인'
        · profile_ids 보유 (낙찰 원장 프로필이 이미 붙은 업체)
    P2  · enr_intl_rank <= 150
        · reason_detail(비고)에 키워드 존재: 상장 / 채권 / 유로본드 / 빌란초 / bilancio / 신평사 / IFRS / 회사채
        · company_aliases.json·낙찰 원장 업체명과 매칭(구 사명·ENR 별칭 포함)
    P3  · 그 외 일반 비상장·ENR 151~250

  플래그
    --enr-max N        ENR 상위권 기준(기본 100)
    --check-due        분기/연차 공시 시기 도래 여부 점검 (update_financials.py와 같은 주기:
                       상장 3·5·8·11월 15일 / 비상장 4월 15일)
    --as-of YYYY-MM-DD --check-due 기준일(기본 오늘)
    --json [PATH]      후보 JSON 출력 (기본 archive_promotion_candidates.json)
    --md [PATH]        후보 Markdown 리포트 출력 (기본 archive_promotion_candidates.md)
    --archive/--data/--ledger/--aliases PATH   입력 경로 수동 지정(선택)

  사용법
    python3 work/mdb_competitor_capability/audit_archive_promotion.py
    python3 work/mdb_competitor_capability/audit_archive_promotion.py --md
    python3 work/mdb_competitor_capability/audit_archive_promotion.py --check-due --json out.json --md out.md
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.abspath(os.path.join(HERE, "..", ".."))

DEFAULT_ARCHIVE = os.path.join(HERE, "checked_excluded_archive.json")
DEFAULT_DATA = os.path.join(HERE, "capability_data.json")
DEFAULT_ALIASES = os.path.join(HERE, "company_aliases.json")
DEFAULT_JSON_OUT = os.path.join(HERE, "archive_promotion_candidates.json")
DEFAULT_MD_OUT = os.path.join(HERE, "archive_promotion_candidates.md")

# update_financials.py 와 동일한 공시 주기
LISTED_MONTHS = (3, 5, 8, 11)   # FY(3월), Q1(5월), H1(8월), Q3(11월)
UNLISTED_MONTHS = (4,)          # 연 1회 감사보고서(4월)
DUE_DAY = 15

BOND_KEYWORDS = ["상장", "채권", "유로본드", "빌란초", "bilancio", "신평사", "IFRS", "회사채"]

PRIORITY_BASE = {"P1": 100, "P2": 60, "P3": 20}
PRIORITY_LABEL = {
    "P1": "즉시 재조사 — 상장·ENR 상위권·원장 프로필 후보",
    "P2": "2순위 — ENR 150위 이내 또는 채권·신평사·감사보고서 창구 언급",
    "P3": "3순위 — 일반 비상장·ENR 151~250",
}
ACTION = {
    "P1": "최우선: 거래소 연차·분기 공시 / 감사 연차보고서에서 매출·영업이익·부채비율 3항목을 원문 대조해 capability_data.json 복원 검토",
    "P2": "차순위: 신평사 보고서·채권 공시·연차보고서 공개 시 재확인(3항목 확보 시 승격, 미확보 시 reason_detail 1줄 보강)",
    "P3": "보류: 감사보고서·채권 공시 등 근거 자료가 새로 공개될 때만 재조사",
}


def load_json(path, required=False):
    if not path or not os.path.isfile(path):
        if required:
            raise SystemExit("[audit] 입력 파일 없음: %s" % path)
        return None
    with open(path, encoding="utf-8") as fp:
        return json.load(fp)


def _root_fallback(path):
    if path and not os.path.isfile(path):
        alt = os.path.join(WS, os.path.basename(path))
        if os.path.isfile(alt):
            return alt
    return path


def _norm(s):
    return "".join((s or "").lower().split())


def build_alias_index(aliases_doc, ledger):
    """company_aliases.json + 낙찰 원장 업체명 → {정규화 이름: 설명} 인덱스."""
    idx = {}
    if aliases_doc:
        entries = aliases_doc.get("aliases") or []
        if isinstance(entries, dict):
            entries = list(entries.values())
        for e in entries:
            names = [e.get("key")] + list(e.get("former_names") or []) + \
                    list(e.get("enr_aliases") or []) + list(e.get("enr_match") or [])
            for n in names:
                if n:
                    idx[_norm(n)] = "alias:%s" % (e.get("id") or e.get("key"))
    if ledger:
        for c in ledger.get("companies") or []:
            for n in [c.get("name"), c.get("en"), c.get("short")]:
                if n:
                    idx.setdefault(_norm(n), "ledger:%s" % c.get("id"))
    return idx


def match_ledger_or_alias(entry, alias_index):
    """아카이브 항목의 이름·구 사명이 별칭·원장 이름과 매칭되는지."""
    if not alias_index:
        return []
    names = [entry.get("name_en"), entry.get("name_ko")] + list(entry.get("former_names") or [])
    hits = []
    for n in names:
        key = _norm(n)
        if not key:
            continue
        if key in alias_index:
            hits.append("%s → %s" % (n, alias_index[key]))
            continue
        # 부분 일치(긴 이름 안에 별칭이 통째로 들어가는 경우) — 짧은 토큰 오탐(ECC 등)을 막기 위해
        # 양쪽 모두 8자 이상일 때만
        for k, v in alias_index.items():
            if min(len(k), len(key)) >= 8 and (k in key or key in k):
                hits.append("%s ~ %s (%s)" % (n, k, v))
                break
    return hits


def classify(entry, enr_max, alias_index):
    """아카이브 항목 1건 → (priority, score, signals, matched_alias)."""
    rank = entry.get("enr_intl_rank")
    ls = entry.get("listing_status") or "미확인"
    detail = (entry.get("reason_detail") or "") + " " + (entry.get("reason") or "")
    signals = []
    p1 = p2 = False

    # ---- P1
    if ls == "상장":
        p1 = True
        signals.append("listing_status=상장")
    if isinstance(rank, int) and rank <= enr_max and ls == "미확인":
        p1 = True
        signals.append("ENR %d위≤%d · 상장여부 미확인" % (rank, enr_max))
    if entry.get("profile_ids"):
        p1 = True
        signals.append("낙찰 원장 profile_ids 보유(%s)" % ",".join(entry["profile_ids"]))

    # ---- P2
    if isinstance(rank, int) and rank <= 150:
        p2 = True
        signals.append("ENR ≤150 (%d위)" % rank)
    kw_hits = [k for k in BOND_KEYWORDS if k.lower() in detail.lower()]
    if kw_hits:
        p2 = True
        signals.append("비고 키워드: " + "/".join(kw_hits))
    alias_hits = match_ledger_or_alias(entry, alias_index)
    if alias_hits:
        p2 = True
        signals.append("별칭·원장 이름 매칭: " + "; ".join(alias_hits[:2]))

    # ---- 보조 신호(점수 가산)
    extra = []
    if entry.get("former_names"):
        extra.append("구 사명·M&A 이력")
    if "장기 업력" in detail:
        extra.append("장기 업력")
    if "내수 대형" in detail:
        extra.append("내수 대형")
    if "LISTED" in (entry.get("reason_codes") or []):
        extra.append("reason_codes=LISTED")
    signals.extend(extra)

    priority = "P1" if p1 else ("P2" if p2 else "P3")
    score = PRIORITY_BASE[priority]
    if isinstance(rank, int):
        score += 15 if rank <= 100 else (8 if rank <= 150 else 3)
    score += 5 * len(kw_hits)
    if alias_hits:
        score += 10
    if entry.get("former_names"):
        score += 5
    if "내수 대형" in detail:
        score += 3
    if "장기 업력" in detail:
        score += 2
    return priority, score, signals, alias_hits


def next_due_date(listing_status, as_of):
    ls = listing_status or ""
    months = LISTED_MONTHS if ("상장" in ls and "비상장" not in ls) else UNLISTED_MONTHS
    for m in months:
        cand = dt.date(as_of.year, m, DUE_DAY)
        if cand >= as_of:
            return cand
    return dt.date(as_of.year + 1, months[0], DUE_DAY)


def check_due(candidates, as_of):
    """update_financials.py와 같은 공시 주기 기준으로 지금 점검할 후보를 고른다."""
    m = as_of.month
    season = None
    if m in LISTED_MONTHS:
        season = "listed"
    elif m in UNLISTED_MONTHS:
        season = "unlisted"
    due = []
    for c in candidates:
        ls = c.get("listing_status") or ""
        is_listed = ("상장" in ls and "비상장" not in ls)
        if season == "listed" and is_listed:
            due.append(c["id"])
        elif season == "unlisted" and not is_listed and c["priority"] in ("P1", "P2"):
            due.append(c["id"])
    return {
        "as_of": as_of.isoformat(),
        "month": m,
        "disclosure_season": season,
        "is_due_now": season is not None,
        "due_ids": due,
        "due_count": len(due),
        "listed_months": list(LISTED_MONTHS),
        "unlisted_months": list(UNLISTED_MONTHS),
        "due_day": DUE_DAY,
        "next_listed_cycle": dt.date(as_of.year, LISTED_MONTHS[0], DUE_DAY).isoformat()
        if as_of <= dt.date(as_of.year, LISTED_MONTHS[0], DUE_DAY) else next_due_date("상장", as_of).isoformat(),
        "next_unlisted_cycle": next_due_date("비상장", as_of).isoformat(),
        "integration": "update_financials.py 와 동일 주기(상장 3·5·8·11월 / 비상장 4월, 매월 15일 기준) — "
                       "update_financials.py --check-due 와 함께 크론·자동갱신 작업에서 호출 가능",
    }


def build_report(args):
    archive_doc = load_json(args.archive, required=True)
    data_doc = load_json(args.data, required=True)
    ledger_path = _root_fallback(args.ledger or os.path.join(WS, "work", "mdb_standalone_v3", "competitors.json"))
    ledger_doc = load_json(ledger_path)
    alias_path = args.aliases if args.aliases else (_root_fallback(DEFAULT_ALIASES))
    alias_doc = load_json(alias_path)

    archive_rows = archive_doc.get("companies") or []
    main_rows = data_doc.get("companies") or []
    main_ids = {c.get("id") for c in main_rows}
    alias_index = build_alias_index(alias_doc, ledger_doc)

    candidates = []
    dup_with_main = []
    for e in archive_rows:
        if e.get("id") in main_ids:
            dup_with_main.append(e.get("id"))
        pr, score, signals, alias_hits = classify(e, args.enr_max, alias_index)
        candidates.append({
            "id": e.get("id"),
            "name_ko": e.get("name_ko"),
            "name_en": e.get("name_en"),
            "nat": e.get("nat"),
            "nat_group": e.get("nat_group"),
            "enr_intl_rank": e.get("enr_intl_rank"),
            "enr_year": e.get("enr_year"),
            "listing_status": e.get("listing_status"),
            "listing_detail": e.get("listing_detail"),
            "profile_ids": e.get("profile_ids") or [],
            "former_names": e.get("former_names") or [],
            "reason_codes": e.get("reason_codes") or [],
            "reason_detail": e.get("reason_detail"),
            "reason": e.get("reason"),
            "priority": pr,
            "score": score,
            "signals": signals,
            "alias_match": alias_hits,
            "recommended_action": ACTION[pr],
        })
    candidates.sort(key=lambda x: (-x["score"], x["enr_intl_rank"] or 999, x["id"] or ""))

    by_pri = {"P1": 0, "P2": 0, "P3": 0}
    for c in candidates:
        by_pri[c["priority"]] += 1
    by_ng = {}
    for c in candidates:
        if c["priority"] in ("P1", "P2"):
            k = c.get("nat_group") or "미확인"
            by_ng[k] = by_ng.get(k, 0) + 1

    due = check_due(candidates, dt.date.fromisoformat(args.as_of)) if args.check_due else None

    report = {
        "meta": {
            "tool": "audit_archive_promotion.py (v6.5, 표준 라이브러리만)",
            "generated_at_kst": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "enr_max": args.enr_max,
            "inputs": {
                "archive": os.path.relpath(args.archive, WS),
                "capability_data": os.path.relpath(args.data, WS),
                "ledger": os.path.relpath(ledger_path, WS) if ledger_doc else None,
                "aliases": os.path.relpath(alias_path, WS) if alias_doc else None,
            },
            "counts": {
                "archive": len(archive_rows),
                "main": len(main_rows),
                "ledger_profiles": len((ledger_doc or {}).get("companies") or []),
                "alias_entries": len((alias_doc or {}).get("aliases") or (alias_doc or {}) if isinstance((alias_doc or {}).get("aliases"), list) else 0),
            },
            "rules": {
                "P1": ["listing_status == '상장'",
                       "enr_intl_rank <= %d AND listing_status == '미확인'" % args.enr_max,
                       "profile_ids 보유"],
                "P2": ["enr_intl_rank <= 150", "reason_detail 키워드: " + ", ".join(BOND_KEYWORDS),
                       "company_aliases.json·낙찰 원장 업체명 매칭"],
                "P3": ["일반 비상장·ENR 151~250"],
                "score": "base(P1 100 / P2 60 / P3 20) + ENR 순위 가산(≤100 +15 · ≤150 +8 · 그 외 +3) "
                         "+ 키워드당 +5 + 별칭·원장 매칭 +10 + 구 사명 +5 + 내수 대형 +3 + 장기 업력 +2",
            },
        },
        "summary": {
            "candidates_total": len(candidates),
            "by_priority": by_pri,
            "priority_labels": PRIORITY_LABEL,
            "top_nat_group_P1P2": dict(sorted(by_ng.items(), key=lambda kv: -kv[1])),
            "dup_ids_with_main": dup_with_main,
        },
        "check_due": due,
        "candidates": candidates,
    }
    return report


def to_markdown(report):
    m = report["meta"]
    s = report["summary"]
    cands = report["candidates"]
    L = []
    L.append("# 🗂️ 아카이브 승격·재조사 후보 자동 점검 (audit_archive_promotion.py)")
    L.append("")
    L.append("- 생성: **%s KST** · 도구: `%s`" % (m["generated_at_kst"], m["tool"]))
    L.append("- 입력: 아카이브 `%s` (%d개사) · 메인 `%s` (%d개사) · 낙찰 원장 프로필 %d개 · 별칭 %d항목" % (
        m["inputs"]["archive"], m["counts"]["archive"], m["inputs"]["capability_data"],
        m["counts"]["main"], m["counts"]["ledger_profiles"], m["counts"]["alias_entries"]))
    L.append("- 기준: `--enr-max %d` · 점수 산식: %s" % (m["enr_max"], m["rules"]["score"]))
    L.append("")
    L.append("## 1. 요약")
    L.append("")
    L.append("| 우선순위 | 뜻 | 후보 수 |")
    L.append("|---|---|---:|")
    for k in ("P1", "P2", "P3"):
        L.append("| **%s** | %s | **%d** |" % (k, s["priority_labels"][k], s["by_priority"][k]))
    L.append("| 합계 | 아카이브 %d개사 | %d |" % (m["counts"]["archive"], s["candidates_total"]))
    L.append("")
    if s["dup_ids_with_main"]:
        L.append("- ⚠ 아카이브·메인 중복 ID: %s (정리 필요)" % ", ".join(s["dup_ids_with_main"]))
    else:
        L.append("- 아카이브·메인 중복 ID: 0건")
    if s["top_nat_group_P1P2"]:
        L.append("- P1·P2 권역 분포: " + " · ".join("%s %d" % (k, v) for k, v in s["top_nat_group_P1P2"].items()))
    L.append("")

    due = report.get("check_due")
    if due:
        L.append("## 2. 공시 주기 점검 (`--check-due`, as of %s)" % due["as_of"])
        L.append("")
        L.append("- 해당 월: **%d월** · 공시 시기: **%s** · 지금 점검 대상: **%d개**" % (
            due["month"], {"listed": "상장 분기·연차 공시", "unlisted": "비상장 연 1회 감사보고서", None: "비수기"}[due["disclosure_season"]],
            due["due_count"]))
        L.append("- 주기: 상장 %s월 / 비상장 %s월 (매월 %d일 기준) — `update_financials.py --check-due` 와 동일 주기" % (
            "·".join(str(x) for x in due["listed_months"]), "·".join(str(x) for x in due["unlisted_months"]), due["due_day"]))
        L.append("- 다음 상장 주기: %s · 다음 비상장 주기: %s" % (due["next_listed_cycle"], due["next_unlisted_cycle"]))
        if due["due_ids"]:
            names = {c["id"]: c for c in cands}
            L.append("")
            L.append("| id | 기업 | 국가/권역 | ENR | 상장 | 점수 | 우선 |")
            L.append("|---|---|---|---:|---|---:|---|")
            for cid in due["due_ids"]:
                c = names[cid]
                L.append("| `%s` | %s | %s / %s | %s | %s | %d | %s |" % (
                    c["id"], c["name_ko"], c.get("nat"), c.get("nat_group"),
                    c.get("enr_intl_rank") or "—", c.get("listing_status") or "—", c["score"], c["priority"]))
        L.append("")

    L.append("## 3. P1 후보 (즉시 재조사)")
    L.append("")
    p1 = [c for c in cands if c["priority"] == "P1"]
    if p1:
        L.append("| # | id | 기업 | 국가/권역 | ENR | 상장 | 점수 | 신호 |")
        L.append("|---:|---|---|---|---:|---|---:|---|")
        for i, c in enumerate(p1, 1):
            L.append("| %d | `%s` | %s | %s / %s | %s | %s | %d | %s |" % (
                i, c["id"], c["name_ko"], c.get("nat"), c.get("nat_group"),
                c.get("enr_intl_rank") or "—", c.get("listing_status") or "—", c["score"],
                " · ".join(c["signals"])))
    else:
        L.append("없음")
    L.append("")

    L.append("## 4. P2 후보 (2순위)")
    L.append("")
    p2 = [c for c in cands if c["priority"] == "P2"]
    if p2:
        L.append("| # | id | 기업 | 국가/권역 | ENR | 상장 | 점수 | 신호 |")
        L.append("|---:|---|---|---|---:|---|---:|---|")
        for i, c in enumerate(p2, 1):
            L.append("| %d | `%s` | %s | %s / %s | %s | %s | %d | %s |" % (
                i, c["id"], c["name_ko"], c.get("nat"), c.get("nat_group"),
                c.get("enr_intl_rank") or "—", c.get("listing_status") or "—", c["score"],
                " · ".join(c["signals"])))
    else:
        L.append("없음")
    L.append("")

    p3 = [c for c in cands if c["priority"] == "P3"]
    L.append("## 5. P3 후보 요약 (일반 비상장·ENR 151~250)")
    L.append("")
    L.append("- %d개사 — 상위 15개만 표시(전체는 `--json` 출력 참조)" % len(p3))
    L.append("")
    if p3:
        L.append("| id | 기업 | 국가/권역 | ENR | 점수 |")
        L.append("|---|---|---|---:|---:|")
        for c in p3[:15]:
            L.append("| `%s` | %s | %s / %s | %s | %d |" % (
                c["id"], c["name_ko"], c.get("nat"), c.get("nat_group"), c.get("enr_intl_rank") or "—", c["score"]))
    L.append("")
    L.append("## 6. 다음 행동")
    L.append("")
    if due and due["is_due_now"]:
        L.append("- 이번 달은 **%s** 시기 — §2 점검 대상부터 감사 원문을 대조하세요." % {
            "listed": "상장 분기·연차 공시", "unlisted": "비상장 연 1회 감사보고서"}[due["disclosure_season"]])
    else:
        L.append("- 비수기 — P1 후보는 상시 재조사 가능, 주기 점검은 %s(상장)·%s(비상장)." % (
            due["next_listed_cycle"], due["next_unlisted_cycle"]) if due else "- `--check-due` 로 공시 시기 도래를 확인할 수 있습니다.")
    L.append("- 복원 원칙: 감사재무 원문에서 **매출·영업이익(률)·부채비율** 3항목이 확인된 기업만 메인으로 승격 "
             "(추정치 금지 · 스코프 주의 notes 기재 · 승격 시 아카이브에서 제거).")
    L.append("- 승격·탈락 결과는 `reason_detail` 1줄(확인 범위·탈락 사유·향후 창구)로 아카이브에 남깁니다.")
    L.append("")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="아카이브 승격·재조사 후보 자동 점검 (표준 라이브러리만)")
    ap.add_argument("--enr-max", type=int, default=100, help="ENR 상위권 기준 (기본 100)")
    ap.add_argument("--check-due", action="store_true", help="분기/연차 공시 시기 도래 여부 점검")
    ap.add_argument("--as-of", default=dt.date.today().isoformat(), help="--check-due 기준일 YYYY-MM-DD")
    ap.add_argument("--json", nargs="?", const=DEFAULT_JSON_OUT, default=None, help="후보 JSON 출력 경로")
    ap.add_argument("--md", nargs="?", const=DEFAULT_MD_OUT, default=None, help="후보 Markdown 리포트 출력 경로")
    ap.add_argument("--archive", default=DEFAULT_ARCHIVE)
    ap.add_argument("--data", default=DEFAULT_DATA)
    ap.add_argument("--ledger", default=None)
    ap.add_argument("--aliases", default=None)
    ap.add_argument("--top", type=int, default=10, help="콘솔 미리보기 상위 개수")
    args = ap.parse_args(argv)

    report = build_report(args)
    s = report["summary"]

    print("[audit_archive_promotion] 아카이브 %d개사 · 메인 %d개사 · 후보 %d개 (P1 %d · P2 %d · P3 %d) · enr-max %d" % (
        report["meta"]["counts"]["archive"], report["meta"]["counts"]["main"], s["candidates_total"],
        s["by_priority"]["P1"], s["by_priority"]["P2"], s["by_priority"]["P3"], args.enr_max))
    if s["dup_ids_with_main"]:
        print("  ⚠ 아카이브·메인 중복 ID: %s" % ", ".join(s["dup_ids_with_main"]))
    for c in report["candidates"][:args.top]:
        print("  %s %3d  %-38s ENR %-4s %-8s %s" % (
            c["priority"], c["score"], c["id"], c["enr_intl_rank"] or "—",
            c["listing_status"] or "—", " · ".join(c["signals"][:3])))
    due = report.get("check_due")
    if due:
        print("[check-due] as of %s · %s · 점검 대상 %d개%s" % (
            due["as_of"], due["disclosure_season"] or "비수기", due["due_count"],
            (" — " + ", ".join(due["due_ids"][:12])) if due["due_ids"] else ""))

    if args.json:
        out = args.json if os.path.isabs(args.json) else os.path.join(os.getcwd(), args.json)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fp:
            json.dump(report, fp, ensure_ascii=False, indent=1)
        print("[저장] JSON %s" % out)
    if args.md:
        out = args.md if os.path.isabs(args.md) else os.path.join(os.getcwd(), args.md)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        md = to_markdown(report)
        with open(out, "w", encoding="utf-8") as fp:
            fp.write(md)
        print("[저장] MD %s (%d chars)" % (out, len(md)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
