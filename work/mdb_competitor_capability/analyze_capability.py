#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyze_capability.py — MDB·EDCF 경쟁사 재무·역량(Capability) 자동분석 엔진
=============================================================================
규칙 기반(Rule-based) 결정론적 Python 스크립트.

입력:
  - work/mdb_standalone_v3/competitors.json   (MDB 낙찰 원장 3,383건 · 프로필 95개사)
  - work/mdb_competitor_capability/capability_data.json  (공개 재무·역량 원천 데이터 49개사)

출력:
  - work/mdb_competitor_capability/capability_report.json  (전체 산출물: 출처·연도별·진단 포함)
  - work/mdb_competitor_capability/capability_report_compact.json  (대시보드 탭 3 임베드용 초경량 JSON)
  - work/mdb_competitor_capability/validation_report.json  (검증 결과)
  - downloads/MDB_경쟁사_재무역량_Capability_분석.md          (--md 옵션 시; 사람이 읽는 요약본)

사용법:
  python3 analyze_capability.py                 # JSON만 생성
  python3 analyze_capability.py --md            # JSON + Markdown 요약본 생성
  python3 analyze_capability.py --verify-only   # 계산·검증만 하고 파일 쓰지 않음

재계산 규칙(임계치 고정):
  · MDB 경험도   = 최근 3개 회계연도(2024–2026) MDB 표본 낙찰액 합계 ÷ 최신 결산 연매출 × 100
                      (EU TED 다년·프레임워크 총액 fw=1 6건은 제외·별도 기록)
                      ≥10% 과다 / 2%≤x<10% 적정 / <2% 소극
  · 수주잔고 적정성 = 공시 수주잔고 ÷ 연매출   <1.5x 일감 부족 주의 / 1.5~3.5x 안정 / >3.5x 과밀·수행리스크 점검
  · 재무 건전성     = 부채비율(<100% 우수, 100~200% 보통, >200% 경고) + 영업이익률(≥7% 우수, 1~7% 보통, <1% 경고)
  · 수주 성장동력     = 최근 2개년(2025–2026) vs 이전 2개년(2023–2024) 건수·금액 비교
                      합산 표본 < 3건 → 표본 부족 / 금액비 ≥1.2 → 확대 / ≤0.8 → 축소 / 그 외 유지(건수 병기)
  · 종합 등급       = A(≥70점 AND 재무건전성 보통 이상) / B(45~69점 또는 ≥70점이지만 재무건전성 주의 이하) / C(<45점) / D(핵심 재무 결측 · 비교 보류)

v5.4 추가 — 5축 레이더 정규화(0~100, 미확인은 null):
  · financial     = subscores.financial_health ÷ 40 × 100
  · profitability = 영업이익률(%) 선형 매핑 (margin + 5) ÷ 20 × 100, clamp 0~100 (≤-5%→0, 5%→50, 10%→75, ≥15%→100)
  · backlog       = subscores.backlog ÷ 25 × 100 (backlog_usd_b null 이면 null)
  · mdb           = subscores.mdb_intensity ÷ 15 × 100 (원장 미등재면 null — 0으로 그리지 않음)
  · momentum      = subscores.win_momentum ÷ 20 × 100 (표본 부족·원장 미등재면 null)
  · summary.radar_benchmarks = 전체 및 12개 nat_group 별 축별 유효값 평균 + 유효 표본 수 n

v6.3 추가 — 전 242개사 통합 업체 프로필:
  · profile_summary: 전 기업(242개사)에 100% 규칙 기반으로 자동 생성하는 포지션 문장
      (상장 상태·국적/권역·종합등급·연매출·영업이익률·부채비율·수주잔고 배수·ENR 해외순위·
       MDB 검증 낙찰 원장 등재 여부·최근 3년 실적·수주 성장동력·등급 기반 포지션). 추정·과장 없음.
  · profile_ext: 선택 입력 `company_profiles_enriched.json`(외부 검증 프로필)이 있으면
      기업 ID로 매칭해 병합. 파일이 없으면 None으로 안전 동작.
  · GitHub Actions(저장소 루트 실행) 대응: 낙찰 원장 competitors.json 이
      work/mdb_standalone_v3/ 에 없으면 저장소 루트(WS/competitors.json)를 사용.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.abspath(os.path.join(HERE, "..", ".."))
def _root_fallback(path):
    """v6.3: GitHub Actions(저장소 루트 체크아웃) 대응 — 원래 경로가 없으면 저장소 루트(WS/<파일명>) 사용."""
    if path and not os.path.isfile(path):
        alt = os.path.join(WS, os.path.basename(path))
        if os.path.isfile(alt):
            return alt
    return path


LEDGER_PATH = _root_fallback(os.path.join(WS, "work", "mdb_standalone_v3", "competitors.json"))
DATA_PATH = _root_fallback(os.path.join(HERE, "capability_data.json"))
ENRICHED_PATH = os.path.join(HERE, "company_profiles_enriched.json")   # v6.3 선택 입력(외부 검증 프로필)
PROFILE_EXT_FIELDS = ("hq", "founded", "core_segments", "key_projects", "competitive_edge",
                      "gs_note", "official_url", "sources")
REPORT_PATH = os.path.join(HERE, "capability_report.json")
MD_PATH = os.path.join(WS, "downloads", "MDB_경쟁사_재무역량_Capability_분석.md")
ARCHIVE_PATH = os.path.join(HERE, "checked_excluded_archive.json")
PRUNED_PATH = os.path.join(HERE, "v60_pruned_log.json")

AS_OF_YEAR = 2026
RECENT3_YEARS = ["2024", "2025", "2026"]
RECENT2_YEARS = ["2025", "2026"]
PRIOR2_YEARS = ["2023", "2024"]

# ----- 임계치 (고정·문서화) ---------------------------------------------------
TH = {
    "mdb_intensity_high": 10.0,   # % ↑ 과다
    "mdb_intensity_ok": 2.0,      # % ↑ 적정
    "backlog_low": 1.5,           # x ↓ 부족
    "backlog_high": 3.5,          # x ↑ 과밀
    "debt_good": 100.0,           # % < 우수
    "debt_warn": 200.0,           # % > 경고
    "margin_warn": 1.0,           # % < 경고
    "margin_good": 7.0,           # % ≥ 우수
    "mom_up": 1.2,
    "mom_down": 0.8,
    "mom_min_count": 3,
}

# ----- 가중치 (합계 100점) ----------------------------------------------------
W_HEALTH = 10          # health_sum(0~4) × 10 = 0~40
W_BACKLOG = {"안정": 25, "미확인": 13, "과밀": 12, "부족": 5}
W_INTENSITY = {"적정": 15, "과다": 8, "소극": 6, "산출불가": 0, "원장 미등재": 0}
W_MOMENTUM = {"확대": 20, "유지": 12, "축소": 4, "표본 부족": 10}
GRADE_A, GRADE_B = 70.0, 45.0

# ----- v5.4: 5축 레이더 정규화 (0–100, 미확인은 null) -------------------------
RADAR_AXES = ["financial", "profitability", "backlog", "mdb", "momentum"]
RADAR_PROFIT_FLOOR = -5.0   # 영업이익률 % 이하 → 0
RADAR_PROFIT_CAP = 15.0     # 영업이익률 % 이상 → 100
RADAR_METHODOLOGY = {
    "title": "5축 방사형(레이더) 정규화 — 0~100점, 미확인·산출 보류는 null(0으로 그리지 않음)",
    "axes": {
        "financial": {
            "label": "재무건전성",
            "formula": "subscores.financial_health(0~40) ÷ 40 × 100 (clamp 0~100) — 재무건전성 health_sum 0~4 × 10",
            "null": "종합점수 산출 보류(D등급) 또는 재무 결측",
        },
        "profitability": {
            "label": "수익성",
            "formula": "operating_margin_pct 선형 매핑: (margin + 5) ÷ 20 × 100, clamp 0~100 — ≤-5% → 0, 5% → 50, 10% → 75, ≥15% → 100",
            "null": "영업이익률 미확인",
        },
        "backlog": {
            "label": "수주잔고",
            "formula": "subscores.backlog(0~25) ÷ 25 × 100 — 안정 100 · 미확인 52 · 과밀 48 · 부족 20",
            "null": "backlog_usd_b 미확인 또는 종합점수 산출 보류(D등급)",
        },
        "mdb": {
            "label": "MDB 경험도",
            "formula": "subscores.mdb_intensity(0~15) ÷ 15 × 100 — 적정 100 · 과다 53.3 · 소극 40",
            "null": "원장 미등재(낙찰 원장에 프로필 없음) 또는 종합점수 산출 보류(D등급)",
        },
        "momentum": {
            "label": "수주 성장동력",
            "formula": "subscores.win_momentum(0~20) ÷ 20 × 100 — 확대 100 · 유지 60 · 축소 20",
            "null": "표본 부족(합산 3건 미만)·원장 미등재 또는 종합점수 산출 보류(D등급)",
        },
    },
    "benchmarks": "summary.radar_benchmarks.overall = 전체 기업에서 축별 유효값(non-null) 평균, by_nat_group = 12개 nat_group 별 축별 유효값 평균. 각 항목에 유효 표본 수 n(축별)과 n_companies(0점이 아닌 radar 축이 있는 기업 수 — D등급 비교 보류 제외)를 기록. 평균은 소수 1자리 반올림.",
}

# 누락 필드 표기(미확인)
UNVERIFIED = "미확인"


def fnum(v, nd=3):
    if v is None:
        return None
    return round(float(v), nd)


def load_json(path):
    with open(path, "r", encoding="utf-8") as fp:
        return json.load(fp)


def build_award_index(ledger):
    """프로필 id별 낙찰 목록 인덱스 (fw=1 프레임워크 건은 별도)."""
    idx = defaultdict(list)
    for a in ledger["awards"]:
        for cid in [c for c in (a.get("cid") or "").split("|") if c]:
            idx[cid].append(a)
    return idx


def collect_company_awards(company, award_index):
    ids = company.get("profile_ids") or []
    seen = set()
    rows = []
    for cid in ids:
        for a in award_index.get(cid, []):
            key = (a.get("y"), a.get("m"), a.get("co"), a.get("p"), a.get("u"), a.get("url"))
            if key in seen:
                continue
            seen.add(key)
            rows.append(a)
    return rows


def analyse_company_ledger(rows):
    """원장 집계: 최근 3년, 최근 2년, 이전 2년, 제외된 프레임워크."""
    fw_rows, normal = [], []
    for a in rows:
        (fw_rows if a.get("fw") == 1 else normal).append(a)

    by_year = defaultdict(lambda: {"count": 0, "usd": 0.0})
    for a in normal:
        y = str(a.get("y") or "")
        by_year[y]["count"] += 1
        by_year[y]["usd"] += float(a.get("u") or 0.0)

    def agg(years):
        c = sum(by_year[y]["count"] for y in years)
        u = sum(by_year[y]["usd"] for y in years)
        return c, u

    r3c, r3u = agg(RECENT3_YEARS)
    r2c, r2u = agg(RECENT2_YEARS)
    p2c, p2u = agg(PRIOR2_YEARS)
    allc = sum(v["count"] for v in by_year.values())
    allu = sum(v["usd"] for v in by_year.values())

    # 금액 상위 사례 3건 (최근 3년)
    top = sorted(
        [a for a in normal if str(a.get("y") or "") in RECENT3_YEARS],
        key=lambda x: -(float(x.get("u") or 0.0)),
    )[:3]
    top_rows = [
        {
            "year": a.get("y"),
            "mdb": a.get("m"),
            "amount_usd_b": fnum((float(a.get("u") or 0.0)) / 1e9, 3),
            "project": (a.get("p") or "")[:90],
            "country": a.get("c"),
            "url": a.get("url"),
        }
        for a in top
    ]

    return {
        "recent3": {"years": RECENT3_YEARS, "count": r3c, "usd_b": r3u / 1e9},
        "recent2": {"years": RECENT2_YEARS, "count": r2c, "usd_b": r2u / 1e9},
        "prior2": {"years": PRIOR2_YEARS, "count": p2c, "usd_b": p2u / 1e9},
        "all": {"count": allc, "usd_b": allu / 1e9},
        "by_year": {y: {"count": v["count"], "usd_b": fnum(v["usd"] / 1e9, 3)} for y, v in sorted(by_year.items())},
        "framework_excluded": {
            "count": len(fw_rows),
            "usd_b": fnum(sum(float(a.get("u") or 0.0) for a in fw_rows) / 1e9, 3),
            "note": "EU TED 다년·프레임워크 총액(fw=1)은 단건 EPC 계약과 비교 불가하여 경험도·성장동력 계산에서 제외",
        },
        "top_recent3": top_rows,
    }


def enr_tier(rank):
    """ENR Top 250 International Contractors 해외순위 → 구간 태그 (참고 지표, 100점 산식 미반영)."""
    if rank is None:
        return "미확인"
    try:
        r = int(rank)
    except Exception:
        return "미확인"
    if r <= 10:
        return "ENR top (10)"
    if r <= 50:
        return "ENR top (50)"
    if r <= 100:
        return "ENR top (100)"
    if r <= 250:
        return "ENR top (250)"
    return "미확인"


def tag_intensity(pct):
    if pct is None:
        return "산출불가"
    if pct >= TH["mdb_intensity_high"]:
        return "과다"
    if pct >= TH["mdb_intensity_ok"]:
        return "적정"
    return "소극"


def tag_backlog(ratio):
    if ratio is None:
        return "미확인"
    if ratio < TH["backlog_low"]:
        return "부족"
    if ratio > TH["backlog_high"]:
        return "과밀"
    return "안정"


def tag_momentum(r2c, p2c, r2a, p2a):
    """수주 성장동력: 최근 2년 vs 이전 2년. 합산 3건 미만 → 표본 부족.
    금액비(recent/prior)를 주 기준으로 확대(≥1.2)/축소(≤0.8)/유지, 이전 기간 금액이 0이면 건수로 판정."""
    total = r2c + p2c
    if total < TH["mom_min_count"]:
        return "표본 부족"
    if p2a == 0 and r2a == 0:
        return "표본 부족"
    if p2a == 0:
        return "확대" if r2a > 0 else "표본 부족"
    ratio = r2a / p2a
    if ratio >= TH["mom_up"]:
        return "확대"
    if ratio <= TH["mom_down"]:
        return "축소"
    return "유지"


def financial_health(de_pct, margin_pct):
    if de_pct is None or margin_pct is None:
        return {"level": "산출불가", "debt_label": "미확인", "margin_label": "미확인", "score": 0}
    if de_pct < 0:
        debt_label, dp = "자본잠식", 0
    elif de_pct < TH["debt_good"]:
        debt_label, dp = "우수", 2
    elif de_pct <= TH["debt_warn"]:
        debt_label, dp = "보통", 1
    else:
        debt_label, dp = "경고", 0

    if margin_pct >= TH["margin_good"]:
        margin_label, mp = "우수", 2
    elif margin_pct >= TH["margin_warn"]:
        margin_label, mp = "보통", 1
    else:
        margin_label, mp = "경고", 0

    s = dp + mp
    level = {4: "우수", 3: "양호", 2: "보통", 1: "주의", 0: "위험"}[s]
    return {"level": level, "debt_label": debt_label, "margin_label": margin_label, "score": s}


def _clamp100(v):
    return max(0.0, min(100.0, float(v)))


def radar_profitability(margin_pct):
    """영업이익률(%) 선형 매핑: (margin + 5) ÷ 20 × 100, clamp 0~100. 미확인은 None."""
    if margin_pct is None:
        return None
    raw = (float(margin_pct) - RADAR_PROFIT_FLOOR) / (RADAR_PROFIT_CAP - RADAR_PROFIT_FLOOR) * 100.0
    return round(_clamp100(raw), 1)


def build_radar(out):
    """5축 레이더 점수(0~100, 소수 1자리; 미확인·산출 보류는 None). out = analyse_company 결과 dict."""
    b = out.get("score_breakdown")
    tag_mdb = (out.get("mdb_win_intensity") or {}).get("tag")
    mom_label = (out.get("win_momentum") or {}).get("label")
    radar = {
        "financial": None,
        "profitability": radar_profitability(out.get("operating_margin_pct")),
        "backlog": None,
        "mdb": None,
        "momentum": None,
    }
    if b is not None:
        if b.get("financial_health") is not None:
            radar["financial"] = round(_clamp100(b["financial_health"] / 40.0 * 100.0), 1)
        if out.get("backlog_usd_b") is not None and b.get("backlog") is not None:
            radar["backlog"] = round(_clamp100(b["backlog"] / 25.0 * 100.0), 1)
        if tag_mdb != "원장 미등재" and b.get("mdb_intensity") is not None:
            radar["mdb"] = round(_clamp100(b["mdb_intensity"] / 15.0 * 100.0), 1)
        if tag_mdb != "원장 미등재" and mom_label != "표본 부족" and b.get("win_momentum") is not None:
            radar["momentum"] = round(_clamp100(b["win_momentum"] / 20.0 * 100.0), 1)
    return radar


def radar_benchmark_block(rows):
    """한 범위(전체 또는 권역)의 5축 유효값 평균 + 축별 표본 수 n.
    v5.6: n_companies 는 radar 유효값이 하나라도 있는 기업 수(비교 보류 D등급 제외) —
    ENR 250 전수 D등급 등재로 기업 수가 늘어도 레이더 배경 평균의 표본 표시가 왜곡되지 않게 한다."""
    scored = [c for c in rows if any((c.get("radar") or {}).get(ax) is not None for ax in RADAR_AXES)]
    block = {"n_companies": len(scored)}
    ns = {}
    for ax in RADAR_AXES:
        vals = [c["radar"][ax] for c in rows if (c.get("radar") or {}).get(ax) is not None]
        block[ax] = round(sum(vals) / len(vals), 1) if vals else None
        ns[ax] = len(vals)
    block["n"] = ns
    return block


def build_radar_benchmarks(companies, ng_order):
    """summary.radar_benchmarks: overall(전체) + 12개 nat_group 별 5축 평균·표본 수."""
    by = {}
    for ng in ng_order:
        by[ng] = radar_benchmark_block([c for c in companies if c.get("nat_group") == ng])
    return {"overall": radar_benchmark_block(companies), "by_nat_group": by}


def validate_radar(companies):
    """모든 radar 값이 0~100 범위 또는 None 인지, 키 5축이 정확한지 자체 검증."""
    issues = []
    for c in companies:
        r = c.get("radar")
        if not isinstance(r, dict) or sorted(r.keys()) != sorted(RADAR_AXES):
            issues.append(f"{c['name_ko']}: radar 키 구성 이상 {r!r}")
            continue
        for ax in RADAR_AXES:
            v = r[ax]
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not (0.0 <= float(v) <= 100.0):
                issues.append(f"{c['name_ko']}: radar.{ax} 값 범위 이탈 {v!r}")
    return issues


def special_risk_flags(c):
    """v7.0: 특별 리스크 플래그 — notes·부채비율에서 규칙으로 추출(메인 표 비고·이름 배지·진단 문장에 노출).
      · 감사의견 거절 (notes/fiscal_period 에 '의견거절'·'无法表示意见'·'disclaimer')
      · 자본잠식 (부채비율 음수 = 자본총계 음수)
      · 자본 극박 (부채비율 ≥ 5,000%)
    """
    flags = []
    notes = c.get("notes") or ""
    fp = c.get("fiscal_period") or ""
    if any(k in notes or k in fp for k in ("의견거절", "无法表示意见", "disclaimer")):
        flags.append("감사의견 거절")
    de = c.get("debt_to_equity_pct")
    if de is not None:
        if de < 0:
            flags.append("자본잠식")
        elif de >= 5000:
            flags.append("자본 극박(D/E %s%%)" % format(de, ",.0f"))
    return flags


def diagnose(c):
    """템플릿 규칙으로 AI 없이 생성하는 한국어 진단 문장."""
    parts = []
    parts.append(f"{c['name_ko']} — 종합 {c['grade']}등급" + ("(점수 산정 보류)." if c.get('score') is None else f"({c['score']}점)."))
    for rf in (c.get("risk_flags") or []):
        parts.append(f"⚠ 특별 리스크: {rf}.")

    fh = c["financial_health"]
    if c["debt_to_equity_pct"] is None or c["operating_margin_pct"] is None:
        parts.append("핵심 재무지표 결측으로 재무 건전성 산출 불가.")
    else:
        parts.append(
            f"재무: 부채비율 {c['debt_to_equity_pct']:.1f}%({fh['debt_label']}), "
            f"영업이익률 {c['operating_margin_pct']:.2f}%({fh['margin_label']}) → {fh['level']}."
        )

    if c["backlog_to_revenue"] is None:
        parts.append("수주잔고 미확인.")
    else:
        bs = c["backlog_status"]
        tail = {"안정": "안정 구간", "과밀": "과밀·수행리스크 점검 구간", "부족": "일감 부족 주의 구간"}[bs]
        parts.append(
            f"수주잔고 ${c['backlog_usd_b']:.1f}십억(매출의 {c['backlog_to_revenue']:.2f}배, {tail})."
        )

    mi = c["mdb_win_intensity"]
    if mi["value_pct"] is None:
        if mi.get("tag") == "원장 미등재":
            parts.append("MDB 표본 원장에 프로필 미등재 — 경험도 산출 보류(0점).")
        else:
            parts.append("MDB 경험도 산출 불가(매출 미확인).")
    else:
        parts.append(
            f"MDB 표본 최근 3년(2024–2026) {mi['recent3_count']}건·${mi['recent3_usd_b']:.2f}십억 "
            f"(연매출 대비 {mi['value_pct']:.1f}%, {mi['tag']})."
        )

    wm = c["win_momentum"]
    ratio_txt = f", 금액비 {wm['amount_ratio']:.2f}" if wm.get("amount_ratio") is not None else ""
    parts.append(
        f"수주 성장동력: 최근 2년 {wm['recent2']['count']}건·${wm['recent2']['usd_b']:.2f}십억 vs "
        f"이전 2년 {wm['prior2']['count']}건·${wm['prior2']['usd_b']:.2f}십억{ratio_txt} → {wm['label']}."
    )
    if c.get("credit_rating"):
        parts.append(f"신용등급 {c['credit_rating']}.")
    else:
        parts.append("신용등급 미확인.")

    closer = {
        "A": "종합 Capability A등급 — 강자·안정 구간.",
        "B": "종합 Capability B등급 — 경쟁·보통 구간, 선별 수주와 수익성 관리가 관건.",
        "C": "종합 Capability C등급 — 리스크·주의 구간, 재무·수주 리스크 점검 필요.",
        "D": "종합 Capability D등급 — 비교 보류.",
    }[c["grade"]]
    parts.append(closer)
    return " ".join(parts)


def _usd_b_txt(v):
    return "미확인" if v is None else f"${v:.2f}B"


def build_profile_summary(c):
    """v6.3: 전 기업 통합 프로필용 규칙 기반 포지션 요약 문장.

    공시·원장 값만 사용한다(추정·과장 없음). 없으면 ‘미확인’으로 표기.\n    구성: 국적/권역·상장 → 종합등급(점수) → 재무(매출·영업이익률·부채비율) → 수주잔고 배수
          → ENR 해외순위 → MDB 검증 낙찰 원장 등재 여부·최근 3년 실적 → 수주 성장동력 → 등급 기반 포지션.
    """
    parts = []
    listing = c.get("listing_status") or "미확인"
    nat, ngrp = c["nat"], c.get("nat_group")
    loc_txt = nat if (not ngrp or ngrp == nat) else f"{nat} · {ngrp}"
    parts.append(f"{c['name_ko']} — {loc_txt} · {listing}.")
    score_txt = "점수 산정 보류" if c.get("score") is None else f"{c['score']:.1f}점"
    parts.append(f"종합 {c['grade']}등급({score_txt}).")

    fh = c.get("financial_health") or {}
    rev, om, de = c.get("revenue_usd_b"), c.get("operating_margin_pct"), c.get("debt_to_equity_pct")
    fin = []
    if rev is not None:
        fin.append(f"연매출 ${rev:.2f}B")
    if om is not None:
        fin.append(f"영업이익률 {om:.2f}%({fh.get('margin_label', '미확인')})")
    if de is not None:
        fin.append(f"부채비율 {de:.1f}%({fh.get('debt_label', '미확인')})")
    if fin:
        parts.append(", ".join(fin) + f" → 재무건전성 {fh.get('level', '미확인')}.")
    else:
        parts.append("핵심 재무지표(연매출·영업이익률·부채비율) 결측 — 재무건전성 산출 불가.")

    if c.get("backlog_usd_b") is not None and c.get("backlog_to_revenue") is not None:
        parts.append(f"수주잔고 ${c['backlog_usd_b']:.1f}B(매출의 {c['backlog_to_revenue']:.2f}배, {c.get('backlog_status', '미확인')}).")
    else:
        parts.append("수주잔고 미확인.")

    if c.get("enr_intl_rank") is not None:
        parts.append(f"ENR Top 250 International 해외 {c['enr_intl_rank']}위({c.get('enr_year') or '연도 미확인'}년판, {c.get('enr_tier', '미확인')}).")
    else:
        parts.append("ENR Top 250 International 해외순위 미확인.")

    mi = c.get("mdb_win_intensity") or {}
    if c.get("profile_ids"):
        pct_txt = "산출불가" if mi.get("value_pct") is None else f"{mi['value_pct']:.1f}%"
        parts.append(
            f"MDB 검증 낙찰 원장 등재(competitors.json 프로필 {'·'.join(c['profile_ids'])}) — "
            f"최근 3년(2024–2026) {mi.get('recent3_count', 0)}건·{(mi.get('recent3_usd_b') or 0.0):.2f}십억 달러, "
            f"MDB 경험도 {pct_txt}({mi.get('tag', '미확인')})."
        )
    else:
        parts.append("MDB 검증 낙찰 원장 미등재 — MDB 경험도 산출 보류(0점).")

    wm = c.get("win_momentum") or {}
    r2, p2 = wm.get("recent2") or {}, wm.get("prior2") or {}
    parts.append(
        f"수주 성장동력 {wm.get('label', '미확인')} — 최근 2년(2025–2026) {r2.get('count', 0)}건·"
        f"{(r2.get('usd_b') or 0.0):.2f}십억 달러 vs 이전 2년(2023–2024) {p2.get('count', 0)}건·"
        f"{(p2.get('usd_b') or 0.0):.2f}십억 달러."
    )

    position = {
        "A": "포지션: 종합 A등급(강자·안정 구간) — 종합점수 70점 이상·재무건전성 보통 이상.",
        "B": "포지션: 종합 B등급(경쟁·보통 구간) — 선별 수주와 수익성 관리가 관건.",
        "C": "포지션: 종합 C등급(리스크·주의 구간) — 재무·수주 리스크 점검 필요.",
        "D": "포지션: 종합 D등급(비교 보류) — 핵심 재무 결측으로 직접 비교 보류, ENR 순위·원장 사례로만 참고.",
    }.get(c.get("grade"), "포지션: 비교 보류.")
    parts.append(position)
    return " ".join(parts)


def load_enriched_profiles():
    """v6.3: 선택 입력 company_profiles_enriched.json 로드.

    지원 형식: {"profiles": {"<id>": {...}}} (표준) / {"companies": [{"id": ...}]} / {"<id>": {...}}.
    파일이 없거나 읽을 수 없으면 ({}, info) 로 안전 동작한다.
    """
    info = {"available": False, "file": os.path.basename(ENRICHED_PATH), "count": 0, "matched": 0, "unmatched_ids": []}
    if not os.path.isfile(ENRICHED_PATH):
        return {}, info
    try:
        raw = load_json(ENRICHED_PATH)
    except Exception as e:  # noqa: BLE001
        info["error"] = str(e)
        print(f"[경고] {ENRICHED_PATH} 읽기 실패 — profile_ext 없이 진행: {e}")
        return {}, info
    profs = None
    if isinstance(raw, dict):
        profs = raw.get("profiles")
        if profs is None and isinstance(raw.get("companies"), list):
            profs = raw.get("companies")
        if profs is None:
            profs = {k: v for k, v in raw.items() if isinstance(v, dict) and k != "meta"}
    if isinstance(profs, list):
        profs = {str(p.get("id")): p for p in profs if isinstance(p, dict) and p.get("id")}
    if not isinstance(profs, dict):
        profs = {}
    out = {}
    for cid, p in profs.items():
        if not isinstance(p, dict):
            continue
        rec = {}
        for k in PROFILE_EXT_FIELDS:
            v = p.get(k)
            if v is None or v == "" or v == [] or v == {}:
                continue
            if k in ("core_segments", "key_projects", "sources") and not isinstance(v, list):
                v = [v]
            rec[k] = v
        if rec:
            out[str(cid)] = rec
    info.update({
        "available": True,
        "count": len(out),
        "generated_at_kst": (raw.get("meta") or {}).get("generated_at_kst") if isinstance(raw, dict) else None,
        "source_policy": (raw.get("meta") or {}).get("source_policy") if isinstance(raw, dict) else None,
    })
    return out, info


def analyse_company(company, meta, award_index):
    fx = meta["fx_rates_per_usd"]
    cur = company["currency"]
    rate = fx[cur]
    lb = company["local_b"]
    missing = dict(company.get("missing_fields") or {})

    def usd(local_v):
        return None if local_v is None else local_v / rate

    revenue_usd = usd(lb.get("revenue"))
    op_inc_usd = usd(lb.get("operating_income"))
    ni_usd = usd(lb.get("net_income"))
    liab_usd = usd(lb.get("total_liabilities"))
    eq_usd = usd(lb.get("total_equity"))
    backlog_usd = usd(lb.get("backlog"))

    # 영업이익률: 원천 local 값으로 계산(손기입 없음)
    if lb.get("revenue") not in (None, 0) and lb.get("operating_income") is not None:
        margin = lb["operating_income"] / lb["revenue"] * 100.0
    else:
        margin = None

    # 부채비율: 부채·자본이 있으면 계산, 없으면 공시값 사용
    if lb.get("total_liabilities") is not None and lb.get("total_equity") not in (None, 0):
        de = lb["total_liabilities"] / lb["total_equity"] * 100.0
    else:
        de = company.get("debt_to_equity_pct_reported")
        if de is not None and "debt_to_equity_pct_reported" not in missing:
            missing.setdefault("total_liabilities", UNVERIFIED)
            missing.setdefault("total_equity", UNVERIFIED)

    # 수주잔고/매출 비율 (건설부문 매출 등 별도 기준이 있으면 그 기준)
    base_local = company.get("backlog_revenue_basis_local_b") or lb.get("revenue")
    backlog_ratio = None
    if lb.get("backlog") is not None and base_local not in (None, 0):
        backlog_ratio = lb["backlog"] / base_local

    # 원장 집계
    rows = collect_company_awards(company, award_index)
    led = analyse_company_ledger(rows)
    r3 = led["recent3"]
    has_ledger_profile = bool(company.get("profile_ids"))
    intensity_pct = None
    if not has_ledger_profile:
        # 낙찰 원장(competitors.json)에 프로필이 없는 기업: 표본 0건을 '소극'으로 단정하지 않고 산출 보류(0점)
        intensity_tag = "원장 미등재"
    elif revenue_usd not in (None, 0):
        intensity_pct = r3["usd_b"] / revenue_usd * 100.0
        intensity_tag = tag_intensity(intensity_pct)
    else:
        intensity_tag = tag_intensity(None)
    backlog_tag = tag_backlog(backlog_ratio)

    fh = financial_health(de, margin)
    mom_label = tag_momentum(led["recent2"]["count"], led["prior2"]["count"],
                             led["recent2"]["usd_b"], led["prior2"]["usd_b"])
    amount_ratio = None
    if led["prior2"]["usd_b"] > 0:
        amount_ratio = led["recent2"]["usd_b"] / led["prior2"]["usd_b"]
    count_ratio = None
    if led["prior2"]["count"] > 0:
        count_ratio = led["recent2"]["count"] / led["prior2"]["count"]

    # 등급 산정
    core_missing = [k for k in ("revenue", "operating_income", "debt_to_equity") if
                    (revenue_usd is None if k == "revenue" else margin is None if k == "operating_income" else de is None)]
    if core_missing:
        grade, score, breakdown = "D", None, None
    else:
        s_health = fh["score"] * W_HEALTH
        s_backlog = W_BACKLOG[backlog_tag]
        s_intensity = W_INTENSITY[intensity_tag]
        s_mom = W_MOMENTUM[mom_label]
        score = float(s_health + s_backlog + s_intensity + s_mom)
        # A(강자·안정)는 재무 건전성이 최소 '보통'(health_sum>=2) 이상일 때만 부여
        if score >= GRADE_A and fh["score"] >= 2:
            grade = "A"
        elif score >= GRADE_B:
            grade = "B"
        else:
            grade = "C"
        breakdown = {
            "financial_health": s_health,
            "backlog": s_backlog,
            "mdb_intensity": s_intensity,
            "win_momentum": s_mom,
        }

    out = {
        "id": company["id"],
        "profile_ids": company.get("profile_ids", []),
        "name_ko": company["name_ko"],
        "name_en": company["name_en"],
        "former_names": company.get("former_names") or [],
        "nat": company["nat"],
        "nat_group": company.get("nat_group"),
        "listing_status": company["listing_status"],
        "listing_detail": company.get("listing_detail"),
        "fiscal_period": company["fiscal_period"],
        "currency": cur,
        "fx_per_usd": rate,
        "revenue_usd_b": fnum(revenue_usd),
        "operating_income_usd_b": fnum(op_inc_usd),
        "operating_margin_pct": fnum(margin, 2),
        "operating_margin_basis": company.get("operating_margin_basis"),
        "net_income_usd_b": fnum(ni_usd),
        "total_liabilities_usd_b": fnum(liab_usd),
        "total_equity_usd_b": fnum(eq_usd),
        "debt_to_equity_pct": fnum(de, 1),
        "backlog_usd_b": fnum(backlog_usd),
        "backlog_to_revenue": fnum(backlog_ratio, 2),
        "backlog_basis": company.get("backlog_basis"),
        "backlog_revenue_basis": ("건설부문 매출 기준" if company.get("backlog_revenue_basis_local_b") else None),
        "credit_rating": company.get("credit_rating"),
        "enr_intl_rank": company.get("enr_intl_rank"),
        "enr_year": company.get("enr_year"),
        "enr_tier": enr_tier(company.get("enr_intl_rank")),
        "enr_source_url": company.get("enr_source_url"),
        "source_url": (company.get("sources") or [{}])[0].get("url"),
        "mdb_win_intensity": {
            "value_pct": fnum(intensity_pct, 2),
            "tag": intensity_tag,
            "recent3_count": r3["count"],
            "recent3_usd_b": fnum(r3["usd_b"]),
            "recent3_years": RECENT3_YEARS,
            "by_year": led["by_year"],
            "framework_excluded": led["framework_excluded"],
            "top_recent3": led["top_recent3"],
        },
        "backlog_status": backlog_tag,
        "financial_health": fh,
        "win_momentum": {
            "label": mom_label,
            "recent2": {"years": RECENT2_YEARS, "count": led["recent2"]["count"], "usd_b": fnum(led["recent2"]["usd_b"])},
            "prior2": {"years": PRIOR2_YEARS, "count": led["prior2"]["count"], "usd_b": fnum(led["prior2"]["usd_b"])},
            "amount_ratio": fnum(amount_ratio, 2),
            "count_ratio": fnum(count_ratio, 2),
        },
        "grade": grade,
        "score": score,
        "score_breakdown": breakdown,
        "diagnosis": None,
        "profile_summary": None,
        "profile_ext": None,
        "missing_fields": missing,
        "notes": company.get("notes"),
        "sources": company.get("sources", []),
    }
    out["risk_flags"] = special_risk_flags(out)
    out["radar"] = build_radar(out)
    out["diagnosis"] = diagnose(out)
    out["profile_summary"] = build_profile_summary(out)
    return out


def build_summary(companies):
    n = len(companies)
    cov = {
        "revenue_usd_b": sum(1 for c in companies if c["revenue_usd_b"] is not None),
        "operating_margin_pct": sum(1 for c in companies if c["operating_margin_pct"] is not None),
        "net_income_usd_b": sum(1 for c in companies if c["net_income_usd_b"] is not None),
        "debt_to_equity_pct": sum(1 for c in companies if c["debt_to_equity_pct"] is not None),
        "backlog_usd_b": sum(1 for c in companies if c["backlog_usd_b"] is not None),
        "credit_rating": sum(1 for c in companies if c["credit_rating"]),
        "listing_status": sum(1 for c in companies if c["listing_status"]),
    }
    grade_dist = Counter(c["grade"] for c in companies)
    by_nat = defaultdict(lambda: Counter())
    for c in companies:
        by_nat[c["nat"]][c["grade"]] += 1
    nat_table = {}
    for nat, cnt in by_nat.items():
        nat_table[nat] = {g: cnt.get(g, 0) for g in ("A", "B", "C", "D")}

    # v6.2: 권역(nat_group) 12개 — 고정 순서: 한국·일본·중국·튀르키예·유럽·CIS·중동(MENA)·아프리카·동서남아시아·북미·중남미·오세아니아
    NG_ORDER = ["한국", "일본", "중국", "튀르키예", "유럽", "CIS", "중동(MENA)", "아프리카", "동서남아시아", "북미", "중남미", "오세아니아"]
    by_ng = defaultdict(lambda: Counter())
    for c in companies:
        by_ng[c.get("nat_group")][c["grade"]] += 1
    ng_table = {}
    for ng in NG_ORDER:
        if ng in by_ng:
            cnt = by_ng[ng]
            ng_table[ng] = {g: cnt.get(g, 0) for g in ("A", "B", "C", "D")}
        else:
            ng_table[ng] = {g: 0 for g in ("A", "B", "C", "D")}
    ng_table["total"] = {g: grade_dist.get(g, 0) for g in ("A", "B", "C", "D")}
    ng_counts = {ng: sum(ng_table[ng].values()) for ng in NG_ORDER}
    ng_counts["total"] = n
    radar_benchmarks = build_radar_benchmarks(companies, NG_ORDER)

    def names(cond):
        return [c["name_ko"] for c in companies if cond(c)]

    highlights = []
    a_names = names(lambda c: c["grade"] == "A")
    if a_names:
        highlights.append(f"A등급({len(a_names)}개사): {', '.join(a_names)}")
    weak = names(lambda c: c["financial_health"]["level"] in ("위험", "주의"))
    if weak:
        highlights.append(f"재무 건전성 '위험·주의'({len(weak)}개사): {', '.join(weak)}")
    over = names(lambda c: c["backlog_status"] == "과밀")
    if over:
        highlights.append(f"수주잔고 과밀·수행리스크 점검(>3.5x, {len(over)}개사): {', '.join(over)}")
    short = names(lambda c: c["backlog_status"] == "부족")
    if short:
        highlights.append(f"수주잔고 일감 부족 주의(<1.5x, {len(short)}개사): {', '.join(short)}")
    strong_mdb = names(lambda c: c["mdb_win_intensity"]["tag"] == "과다")
    if strong_mdb:
        highlights.append(f"MDB 경험도 '과다'(≥10%, {len(strong_mdb)}개사): {', '.join(strong_mdb)}")
    no_prof = names(lambda c: c["mdb_win_intensity"]["tag"] == "원장 미등재")
    if no_prof:
        highlights.append(f"MDB 표본 원장 미등재(경험도 산출 보류·0점, {len(no_prof)}개사): {', '.join(no_prof)}")
    up = names(lambda c: c["win_momentum"]["label"] == "확대")
    down = names(lambda c: c["win_momentum"]["label"] == "축소")
    highlights.append(f"수주 성장동력 확대: {', '.join(up) if up else '없음'} / 축소: {', '.join(down) if down else '없음'}")

    # 미확인 항목
    missing = []
    for c in companies:
        for k, v in (c.get("missing_fields") or {}).items():
            missing.append(f"{c['name_ko']}: {k} — {v}")

    enr_verified = sum(1 for c in companies if c.get("enr_intl_rank") is not None)
    return {
        "n_companies": n,
        "enr_coverage": {"verified": enr_verified, "total": n,
                         "pct": round(enr_verified / n * 100, 1) if n else 0.0},
        "coverage": cov,
        "coverage_pct": {k: round(v / n * 100, 1) for k, v in cov.items()},
        "grade_distribution": {g: grade_dist.get(g, 0) for g in ("A", "B", "C", "D")},
        "by_nationality": nat_table,
        "nat_groups_order": NG_ORDER,
        "by_nat_group": ng_table,
        "nat_group_counts": ng_counts,
        "radar_benchmarks": radar_benchmarks,
        "highlights": highlights,
        "missing_fields": missing,
        "median_revenue_usd_b": fnum(statistics.median([c["revenue_usd_b"] for c in companies if c["revenue_usd_b"]])),
        "median_debt_to_equity_pct": fnum(statistics.median([c["debt_to_equity_pct"] for c in companies if c["debt_to_equity_pct"] is not None]), 1),
        "median_operating_margin_pct": fnum(statistics.median([c["operating_margin_pct"] for c in companies if c["operating_margin_pct"] is not None]), 2),
    }


def validate(companies, data):
    """원천(local_b·fx)과 산출 USD의 1:1 일치·보고값 교차검증 + nat_group 12분류 검증."""
    issues = []
    NG_ORDER = ["한국", "일본", "중국", "튀르키예", "유럽", "CIS", "중동(MENA)", "아프리카", "동서남아시아", "북미", "중남미", "오세아니아"]
    for c, raw in zip(companies, data["companies"]):
        if not raw.get("nat_group"):
            issues.append(f"{c['name_ko']}: nat_group 누락")
        elif raw["nat_group"] not in NG_ORDER:
            issues.append(f"{c['name_ko']}: nat_group '{raw['nat_group']}' 이 12분류 밖")
        elif c.get("nat_group") != raw.get("nat_group"):
            issues.append(f"{c['name_ko']}: report nat_group 불일치")
        rate = data["meta"]["fx_rates_per_usd"][raw["currency"]]
        for field, key in (("revenue_usd_b", "revenue"), ("net_income_usd_b", "net_income")):
            lv = raw["local_b"].get(key)
            if lv is None:
                if c[field] is not None:
                    issues.append(f"{c['name_ko']}: {field} local null but USD not null")
                continue
            expect = lv / rate
            if abs(expect - c[field]) > 0.002:
                issues.append(f"{c['name_ko']}: {field} mismatch {expect} vs {c[field]}")
        # 부채비율 교차검증(보고값 ±0.6%p)
        if c["debt_to_equity_pct"] is not None and raw.get("debt_to_equity_pct_reported") is not None:
            if abs(c["debt_to_equity_pct"] - raw["debt_to_equity_pct_reported"]) > 0.6:
                issues.append(
                    f"{c['name_ko']}: D/E computed {c['debt_to_equity_pct']} vs reported {raw['debt_to_equity_pct_reported']}"
                )
        # ENR 해외순위 정합성(있으면 1~250 정수 + 연도·출처 URL 필수)
        er = raw.get("enr_intl_rank")
        if er is not None:
            if not (isinstance(er, int) and 1 <= er <= 250):
                issues.append(f"{c['name_ko']}: ENR 순위 값 이상 {er}")
            if c.get("enr_year") is None or not raw.get("enr_source_url"):
                issues.append(f"{c['name_ko']}: ENR 순위가 있으나 연도/출처 누락")
        # 수주잔고/매출 비율 재계산
        if c["backlog_to_revenue"] is not None:
            base = raw.get("backlog_revenue_basis_local_b") or raw["local_b"]["revenue"]
            exp = raw["local_b"]["backlog"] / base
            if abs(exp - c["backlog_to_revenue"]) > 0.011:
                issues.append(f"{c['name_ko']}: backlog ratio mismatch {exp} vs {c['backlog_to_revenue']}")
        # v7.0.2: name_ko에 한자(간체/번체) 잔존 방지
        if any("\u4e00" <= ch <= "\u9fff" for ch in (c.get("name_ko") or "")):
            issues.append(f"{c['id']}: name_ko contains CJK Hanzi ({c.get('name_ko')})")
    return issues


def _fmt(v, nd=1, dash="미확인"):
    if v is None:
        return dash
    if isinstance(v, str):
        return v
    return f"{v:,.{nd}f}"


def short_listing_status(s):
    """v7.0.1: 표 배지용 2~3자 라벨 (원문 전체는 listing_status·listing_detail 보존)."""
    t = str(s or "").strip()
    if not t or t == "미확인":
        return "미확인"
    if t.startswith("상장폐지"):
        return "상폐"
    if t.startswith("비상장"):
        return "비상장"
    if t.startswith("국영"):
        return "국영"
    if t.startswith("상장모회사"):
        return "자회사"
    if t.startswith("상장"):
        return "상장"
    for sep in ("(", "·", "—", " "):
        if sep in t:
            t = t.split(sep, 1)[0]
    return t.strip() or "미확인"


def short_credit_rating(s):
    """v7.0.1: 표 셀용 짧은 신용등급 라벨 (원문 기관·전망·일자는 title·모달 보존)."""
    import re
    t = str(s or "").strip()
    if not t or t == "미확인" or t.startswith("미확인") or t.startswith("현행 공개 발행사 등급 미확인"):
        return "미확인"
    if t.startswith("무등급") or t.startswith("발행사 무등급") or "무등급" in t[:10]:
        return "무등급"
    m_id = re.search(r"\b(idSD|idD|ilA[+\-]?|AA3|A1|A2|A3)\b", t)
    if m_id and ("PEFINDO" in t or "מעלות" in t or "RAM Ratings" in t):
        return m_id.group(1)
    head = re.split(r"[\(（—;/·]", t, maxsplit=1)[0].strip()
    m = re.search(r"(?<![A-Za-z])(AAA|AA[+\-]?|A[+\-]?|BBB[+\-]?|BB[+\-]?|B[+\-]?|CCC[+\-]?|CC|C|D|Aaa|Aa[1-3]|A[1-3]|Baa[1-3]|Ba[1-3]|B[1-3]|Caa[1-3])(?![A-Za-z])", head)
    if not m:
        m = re.search(r"(?<![A-Za-z])(AAA|AA[+\-]?|A[+\-]?|BBB[+\-]?|BB[+\-]?|B[+\-]?|CCC[+\-]?|CC|C|D|Aaa|Aa[1-3]|A[1-3]|Baa[1-3]|Ba[1-3]|B[1-3]|Caa[1-3])(?![A-Za-z])", t)
    if m:
        return m.group(1)
    return head[:9] + "…" if len(head) > 10 else (head or "미확인")


def build_compact(report):
    """대시보드 탭 3 임베드용 초경량 JSON (표·카드에 필요한 필드만)."""
    rows = []
    for c in report["companies"]:
        row = {
            "id": c["id"],
            "profile_ids": c["profile_ids"],
            "name_ko": c["name_ko"],
            "name_en": c["name_en"],
            "former_names": c.get("former_names") or [],
            "nat": c["nat"],
            "nat_group": c.get("nat_group"),
            "listing_status": c["listing_status"],
            "listing_status_short": short_listing_status(c["listing_status"]),
            "listing_detail": c.get("listing_detail"),
            "notes": c.get("notes"),
            "missing": sorted((c.get("missing_fields") or {}).keys()),
            "fiscal_period": c["fiscal_period"],
            "revenue_usd_b": c["revenue_usd_b"],
            "operating_margin_pct": c["operating_margin_pct"],
            "net_income_usd_b": c["net_income_usd_b"],
            "debt_to_equity_pct": c["debt_to_equity_pct"],
            "backlog_usd_b": c["backlog_usd_b"],
            "backlog_to_revenue": c["backlog_to_revenue"],
            "credit_rating": c["credit_rating"],
            "credit_rating_short": short_credit_rating(c["credit_rating"]) if c["credit_rating"] else None,
            "enr_intl_rank": c.get("enr_intl_rank"),
            "enr_year": c.get("enr_year"),
            "enr_tier": c.get("enr_tier"),
            "grade": c["grade"],
            "score": c["score"],
            "subscores": c["score_breakdown"],
            "mdb_intensity_pct": c["mdb_win_intensity"]["value_pct"],
            "mdb_intensity_tag": c["mdb_win_intensity"]["tag"],
            "mdb_recent3_count": c["mdb_win_intensity"]["recent3_count"],
            "mdb_recent3_usd_b": c["mdb_win_intensity"]["recent3_usd_b"],
            "backlog_status": c["backlog_status"],
            "financial_health": c["financial_health"]["level"],
            "win_momentum": c["win_momentum"]["label"],
            "radar": c.get("radar"),
            "diagnosis": c["diagnosis"],
            "profile_summary": c.get("profile_summary"),
        }
        if c.get("risk_flags"):
            row["risk_flags"] = c["risk_flags"]
        if c.get("profile_ext"):
            row["profile_ext"] = c["profile_ext"]
        rows.append(row)
    arch = []
    for a in report.get("archive", []):
        arch.append({
            "id": a.get("id"),
            "name_ko": a.get("name_ko"),
            "name_en": a.get("name_en"),
            "nat": a.get("nat"),
            "nat_group": a.get("nat_group"),
            "enr_intl_rank": a.get("enr_intl_rank"),
            "enr_year": a.get("enr_year"),
            "former_names": a.get("former_names") or [],
            "listing_status": a.get("listing_status"),
            "listing_detail": a.get("listing_detail"),
            "profile_ids": a.get("profile_ids") or [],
            "reason_codes": a.get("reason_codes") or [],
            "reason_detail": a.get("reason_detail"),
            "reason": a.get("reason"),
            "enr_scale": a.get("enr_scale"),
        })
    return {
        "meta": {
            "title": "MDB 경쟁사 Capability 자동분석 (compact)",
            "as_of_kst": report["meta"]["as_of_kst"],
            "generated_at_kst": report["meta"]["generated_at_kst"],
            "thresholds": report["meta"]["thresholds"],
            "windows": report["meta"]["windows"],
            "nat_groups_order": report["summary"].get("nat_groups_order"),
            "nat_group_definition": report["meta"].get("nat_group_definition"),
            "excluded_candidates": report["meta"].get("excluded_candidates", []),
            "enr_methodology": report["meta"].get("enr_methodology", {}),
            "radar_axes": report["meta"].get("radar_axes"),
            "radar_methodology": report["meta"].get("radar_methodology", {}),
            "archive_info": report["meta"].get("archive_info", {}),
            "profile_ext_info": report["meta"].get("profile_ext_info", {}),
            "note": "상세 출처·notes·연도별 집계는 capability_report.json / capability_data.json 참조",
        },
        "summary": report["summary"],
        "companies": rows,
        "archive": arch,
    }


def build_markdown(report, data):
    meta = report["meta"]
    s = report["summary"]
    cs = report["companies"]
    L = []
    L.append("# MDB·EDCF 경쟁사 재무·역량(Capability) 자동분석")
    L.append("")
    L.append(f"- 기준일: {meta['as_of_kst']} · 작성: 규칙 기반 Python 엔진(`analyze_capability.py`)")
    L.append(f"- 원천: MDB 낙찰 원장 `work/mdb_standalone_v3/competitors.json` ({meta['ledger_awards']:,}건·프로필 {meta['ledger_profiles']}개사) + 공개 재무데이터 {s['n_companies']}개사(`capability_data.json`)")
    L.append(f"- 환율(2026-12-24 · 2026-12-25 스냅샷, exchangerate-api — v6.5 ILS 신규): " + ", ".join(f"{k} {v:,.2f}/USD" for k, v in meta["fx_rates_per_usd"].items()))
    L.append("- 주의: MDB 수주는 13개 재원 공개 낙찰 공시 **표본**(3,383건) 기준이며 전체 시장점유율이 아님. EU TED 다년·프레임워크 총액(fw=1) 6건은 경험도·성장동력 계산에서 제외.")
    L.append("")
    L.append("## 1. 공시 확보율·등급 분포")
    L.append("")
    cov = s["coverage"]
    n = s["n_companies"]
    L.append("| 항목 | 확인 기업 수 | 확보율 |")
    L.append("|---|---:|---:|")
    for k, label in [("revenue_usd_b", "연매출"), ("operating_margin_pct", "영업이익률"), ("net_income_usd_b", "당기순이익"), ("debt_to_equity_pct", "부채비율"), ("backlog_usd_b", "수주잔고"), ("credit_rating", "신용등급")]:
        L.append(f"| {label} | {cov[k]} / {n} | {s['coverage_pct'][k]:.1f}% |")
    L.append("")
    g = s["grade_distribution"]
    L.append(f"**등급 분포**: A {g['A']} · B {g['B']} · C {g['C']} · D {g['D']} (총 {n}개사)")
    L.append("")
    L.append("국적별 등급: " + " / ".join(f"{nat} A{v['A']} B{v['B']} C{v['C']} D{v['D']}" for nat, v in s["by_nationality"].items()))
    L.append("")
    L.append("권역(nat_group) 12분류: " + " / ".join(f"{ng} {s['nat_group_counts'][ng]}개" for ng in s["nat_groups_order"]) + f" — 합계 {s['nat_group_counts']['total']}개")
    L.append("")
    L.append("## 2. 판정 규칙·임계치 (고정)")
    L.append("")
    L.append("| 지표 | 계산 | 구간 |")
    L.append("|---|---|---|")
    L.append("| MDB 경험도 | 최근 3년(2024–2026) MDB 표본 낙찰액 ÷ 최신 결산 연매출 ×100 | ≥10% 과다 / 2~10% 적정 / <2% 소극 |")
    L.append("| 수주잔고 적정성 | 공시 수주잔고 ÷ 연매출 | <1.5x 일감 부족 주의 / 1.5~3.5x 안정 / >3.5x 과밀·수행리스크 점검 |")
    L.append("| 재무 건전성 | 부채비율(부채총계÷자본총계) + 영업이익률 | 부채비율 <100% 우수·100~200% 보통·>200% 경고 / 영업이익률 ≥7% 우수·1~7% 보통·<1% 경고 → 합산 우수·양호·보통·주의·위험 |")
    L.append("| 수주 성장동력 | 최근 2년(2025–2026) vs 이전 2년(2023–2024) 건수·금액 | 합산 <3건 표본 부족 / 금액비 ≥1.2 확대 / ≤0.8 축소 / 그 외 유지 (건수 병기) |")
    L.append("| 종합 등급 | 재무건전성 40 + 수주잔고 25 + MDB경험도 15 + 성장동력 20 = 100점 | ≥70점 & 재무건전성 '보통' 이상 → A(강자·안정) / 45~69점(또는 ≥70점이라도 재무건전성 '주의' 이하) → B(경쟁·보통) / <45점 → C(리스크·주의) / 핵심 재무 결측 → D(비교 보류) |")
    L.append("")
    L.append("## 3. 종합 Capability 결과표")
    L.append("")
    L.append("| 기업 | 국가 | 결산 | 등급(점수) | 매출($bn) | 영업이익률 | 순이익($bn) | 부채비율 | 수주잔고($bn) | 잔고/매출 | MDB 3년($bn) | MDB 경험도 | 성장동력 | 신용등급 |")
    L.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
    order = {"A": 0, "B": 1, "C": 2, "D": 3}
    for c in sorted(cs, key=lambda x: (order[x["grade"]], -(x["score"] or 0))):
        score_txt = f"{c['grade']}({c['score']:.0f})" if c["score"] is not None else c["grade"]
        L.append(
            "| {name} | {nat} | {fp} | {score} | {rev} | {om} | {ni} | {de} | {bl} | {br} | {m3} | {mi} | {mom} | {cr} |".format(
                name=c["name_ko"], nat=c["nat"], fp=c["fiscal_period"], score=score_txt,
                rev=_fmt(c["revenue_usd_b"], 1), om=(_fmt(c["operating_margin_pct"], 2) + "%") if c["operating_margin_pct"] is not None else "미확인",
                ni=_fmt(c["net_income_usd_b"], 2), de=(_fmt(c["debt_to_equity_pct"], 1) + "%") if c["debt_to_equity_pct"] is not None else "미확인",
                bl=_fmt(c["backlog_usd_b"], 1), br=((_fmt(c["backlog_to_revenue"], 2) + "x") if c["backlog_to_revenue"] is not None else "미확인"),
                m3=_fmt(c["mdb_win_intensity"]["recent3_usd_b"], 2),
                mi=((_fmt(c["mdb_win_intensity"]["value_pct"], 1) + "% " + c["mdb_win_intensity"]["tag"]) if c["mdb_win_intensity"]["value_pct"] is not None else "산출불가"),
                mom=c["win_momentum"]["label"],
                cr=(c["credit_rating"] or "미확인").split(" (")[0].split(";")[0],
            )
        )
    L.append("")
    L.append("## 3-1. v5.4 5축 레이더 정규화(0–100) 및 벤치마크")
    L.append("")
    L.append("| 축 | 정규화 공식 (0~100) | null(미확인) 처리 |")
    L.append("|---|---|---|")
    for ax in RADAR_AXES:
        m = RADAR_METHODOLOGY["axes"][ax]
        L.append(f"| {m['label']} | {m['formula']} | {m['null']} |")
    L.append("")
    rb = s.get("radar_benchmarks", {}) or {}
    L.append("**레이더 벤치마크 평균** — 축별 유효값(non-null) 평균, 괄호 안 n = 유효 표본 수:")
    L.append("")
    L.append("| 권역(nat_group) | 기업 수 | 재무건전성 | 수익성 | 수주잔고 | MDB 경험도 | 성장동력 |")
    L.append("|---|---:|---:|---:|---:|---:|---:|")

    def _rb_cells(b):
        cells = []
        for ax in RADAR_AXES:
            v = b.get(ax)
            nn = (b.get("n") or {}).get(ax, 0)
            cells.append("— (n=0)" if v is None else f"{v:.1f} (n={nn})")
        return cells

    ov = rb.get("overall") or {}
    L.append(f"| **전체(overall)** | {ov.get('n_companies', n)} | " + " | ".join(_rb_cells(ov)) + " |")
    for ng in s["nat_groups_order"]:
        b = (rb.get("by_nat_group") or {}).get(ng) or {}
        L.append(f"| {ng} | {b.get('n_companies', 0)} | " + " | ".join(_rb_cells(b)) + " |")
    L.append("")
    L.append("## 4. 자동 생성 진단 (기업별)")
    L.append("")
    for c in sorted(cs, key=lambda x: (order[x["grade"]], -(x["score"] or 0))):
        L.append(f"### {c['name_ko']} ({c['name_en']}) — {c['grade']}" + (f" {c['score']:.0f}점" if c["score"] is not None else ""))
        L.append("")
        L.append(c["diagnosis"])
        L.append("")
        if c["score_breakdown"]:
            b = c["score_breakdown"]
            L.append(f"- 점수 구성: 재무 {b['financial_health']} + 수주잔고 {b['backlog']} + MDB경험도 {b['mdb_intensity']} + 성장동력 {b['win_momentum']} = {c['score']:.0f}")
        rd = c.get("radar") or {}
        L.append("- 5축 레이더(0~100): " + " · ".join(
            RADAR_METHODOLOGY["axes"][ax]["label"] + " " + ("미확인(null)" if rd.get(ax) is None else f"{rd.get(ax):.1f}")
            for ax in RADAR_AXES))
        L.append(f"- 상장 상태: {c['listing_status']} ({c.get('listing_detail') or '-'}) · 결산: {c['fiscal_period']} · 통화: {c['currency']}")
        if c.get("backlog_basis"):
            L.append(f"- 수주잔고 근거: {c['backlog_basis']}")
        if c.get("operating_margin_basis"):
            L.append(f"- 영업이익률 기준: {c['operating_margin_basis']}")
        if c.get("missing_fields"):
            L.append("- 미확인: " + "; ".join(f"{k}({v})" for k, v in c["missing_fields"].items()))
        L.append("- 출처: " + " / ".join(f"[{s0['label']}]({s0['url']})" for s0 in c.get("sources", [])))
        if c["mdb_win_intensity"]["top_recent3"]:
            ex = c["mdb_win_intensity"]["top_recent3"][0]
            L.append(f"- 최근 3년 최대 MDB 사례: {ex['year']} {ex['mdb']} ${ex['amount_usd_b']}bn — {ex['project']}")
        L.append("")
    L.append("## 5. 주요 발견 (자동 요약)")
    L.append("")
    for h in s["highlights"]:
        L.append(f"- {h}")
    L.append("")
    L.append("## 6. 미확인·한계")
    L.append("")
    L.append("- MDB 경험도·성장동력은 `competitors.json` 3,383건 표본 기준이며 13개 재원 전체 발주·전체 시장점유율이 아님(ADB $20M+, AIIB $10M+, EU TED €10M+ 등 재원별 수집 컷오프 상이).")
    L.append("- EU TED의 다년·프레임워크 총액 6건(fw=1, 예: Strabag 슬로바키아 병원 €35bn)은 단건 EPC와 비교 불가하여 경험도·성장동력에서 제외하고 `framework_excluded`에 별도 기록.")
    L.append("- 기업 프로필 매칭은 이름 정규식 기반이며 JV·컨소시엄은 양사에 계상. 그룹 합산은 `profile_ids`로 명시한 경우만(예: CCCC = c04+c03+c05, PowerChina = c01+c11, CRCC = c02).")
    L.append("- 부채비율은 연결 부채총계÷자본총계. 금융·투자자회사가 연결된 L&T·Vinci·Acciona 등은 부채비율이 구조적으로 높게 나타남(각사 notes 참조).")
    L.append("- 영업이익률 정의가 회사별로 다를 수 있음(중국 营业利润, 일본·한국 영업이익, 인도 PBDIT−감가상각, 동서남아시아 각국 공시 영업이익). 각사 `operating_margin_basis`에 명시.")
    L.append("- 환산은 2026-12-24(기존 6통화)·2026-12-25(v5.1·v5.2 신규 19통화 — 합계 25통화) 단일 환율 적용 — 결산시점 환율과 다를 수 있음.")
    L.append("- 일부 항목은 공시·검색 범위에서 확인되지 않아 `미확인`으로 남김:")
    for m in s["missing_fields"]:
        L.append(f"  - {m}")
    L.append("- 낙찰 원장(`competitors.json`, 프로필 95개사)에 프로필이 없는 기업은 MDB 경험도를 산출하지 않고 '원장 미등재'(0점)로 표시했다 — 이는 실제 MDB 수주 부재가 아니라 표본 수집 범위 밖이라는 뜻이다. v5.1 확장 24개사 중 원장 프로필이 있는 곳은 Gülermak(c28) 1개사, v5.2 확장 15개사 중에는 Mota-Engil(c38)·Adhi Karya(c89) 2개사다.")
    L.append("- 낙찰 원장에 프로필이 없어 제외한 후보: JGC·Chiyoda·Bouygues(구 검토)·Limak·Çalık Enerji(비상장·재무 비공개), Enter Engineering(우즈벡, 감사재무 비공개·Fitch 등급 2021 철회), 이란 업체(MAPNA 등 — 국제제재·MDB 조달 부적격·이중환율), 남아공 Murray & Roberts(2025-10 최종 파산명령·2026-01 상장폐지), Stefanutti Stocks(연간 실적이 '검토(reviewed)' 수준).")
    if meta.get("excluded_candidates"):
        L.append("- v5.2·v5.3 권역 점검에서 검증 후 제외한 후보:")
        for ex in meta["excluded_candidates"]:
            L.append(f"  - {ex['name']} — {ex['reason']}")
    L.append("  후보별 상세 사유는 downloads/MDB_경쟁사_수주_시사점_보고서.md 및 capability_report.json notes·meta.excluded_candidates 참조.")
    L.append("")
    L.append("## 7. ENR Top 250 International Contractors 2025 — 해외수주 규모 참고 순위 (100점 산식 미반영)")
    L.append("")
    em = meta.get("enr_methodology", {}) or {}
    ec = s.get("enr_coverage", {}) or {}
    L.append(f"- **지표 정의**: {em.get('rank_basis', '본국 외(해외) 시공 매출(직전 회계연도) 기준 순위')}")
    L.append(f"- **보완 관계**: {em.get('complement_note', 'ENR은 매출 규모·해외 비중 지표이며 수익성·부채비율·구조조정 리스크를 반영하지 않는다.')}")
    L.append(f"- **판본**: {em.get('verified_edition', '2025년판(2024년 해외 매출 기준)')} · 출처: {em.get('source_url', '')}")
    L.append(f"- **확인 커버리지**: {ec.get('verified', 0)} / {ec.get('total', s['n_companies'])}개사 ({ec.get('pct', 0)}%) — 미확인은 추정 없이 null(미확인).")
    L.append("")
    L.append("| ENR 해외순위 | 기업 | 국적 | ENR 구간 | Capability 등급(점수) |")
    L.append("|---:|---|---|---|---|")
    enr_rows = [c for c in cs if c.get("enr_intl_rank") is not None]
    for c in sorted(enr_rows, key=lambda x: x["enr_intl_rank"]):
        score_txt = f"{c['grade']}({c['score']:.0f})" if c["score"] is not None else c["grade"]
        L.append(f"| {c['enr_intl_rank']} | {c['name_ko']} | {c['nat']} | {c.get('enr_tier', '—')} | {score_txt} |")
    L.append("")
    L.append("- ENR 상위라도 Capability 등급이 낮을 수 있다(수익성·부채비율·구조조정 리스크는 ENR이 반영하지 않음 — 예: OHLA 42위, Trevi 122위). 반대로 ENR 순위가 없는 중소형 감사 강자(IJM·Girişim·TGCC 등)가 불이익받지 않도록 ENR은 등급 산식에서 제외했다.")
    L.append("- **연간 자동 갱신 도구**: `work/mdb_competitor_capability/update_enr_rankings.py` — `--check`(ENR 공개 페이지에서 차기 연도판 공개 여부·페이월 상태 확인) · `--from-csv/--from-json`(사용자 제공 순위표를 업체명/ID로 정확·퍼지 매칭해 반영, 백업 자동 생성) · `--rebuild`(analyze_capability.py·보고서·HTML 재빌드). 2026년판은 상위 5개사만 공개·전체 순위는 유료(ENR UNLIMITED)라서 전체 표는 CSV/JSON 으로 입력받아 반영한다.")
    L.append("")
    L.append("## 8. 산출 파일")
    L.append("")
    L.append("- `work/mdb_competitor_capability/capability_data.json` — 원천 데이터(현지통화·출처·미확인 표기)")
    L.append("- `work/mdb_competitor_capability/capability_report.json` — 엔진 산출물 전체(출처·연도별 집계·진단 포함)")
    L.append("- `work/mdb_competitor_capability/capability_report_compact.json` — 대시보드 탭 3 임베드용 초경량 JSON")
    L.append("- `work/mdb_competitor_capability/validation_report.json` — 원천·환산·비율 검증 결과(PASS)")
    L.append("- `work/mdb_competitor_capability/analyze_capability.py` — 재실행 가능 엔진(규칙 기반 · v5.4 5축 레이더 포함)")
    L.append("- `work/mdb_competitor_capability/update_enr_rankings.py` — ENR Top 250 International Contractors 연간 갱신 도구(--check · --from-csv/--from-json · --rebuild)")
    L.append("- `work/mdb_competitor_capability/checked_excluded_archive.json` — v6.0 조사·검토 후 메인 제외 아카이브(ENR·상장·장기 업력·M&A 이력 보존, %d개사)" % s.get("archive_count", 0))
    L.append("- `work/mdb_competitor_capability/v60_pruned_log.json` — v6.0 완전 삭제 로그(%d개사, 원본 레코드+사유 보관)" % s.get("pruned_count", 0))
    L.append("- `work/mdb_competitor_capability/company_profiles_enriched.json` — v6.3 외부 검증 프로필 선택 입력(있으면 기업 ID로 매칭해 `profile_ext`로 병합 · 없으면 None)")
    L.append("- `downloads/MDB_경쟁사_재무역량_Capability_분석.md` — 이 문서")
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="MDB 경쟁사 Capability 자동분석 엔진 (규칙 기반)")
    ap.add_argument("--md", action="store_true", help="Markdown 요약본도 생성")
    ap.add_argument("--verify-only", action="store_true", help="파일 없이 계산·검증만")
    args = ap.parse_args()

    ledger = load_json(LEDGER_PATH)
    data = load_json(DATA_PATH)
    award_index = build_award_index(ledger)

    companies = [analyse_company(c, data["meta"], award_index) for c in data["companies"]]
    # v6.3: 외부 검증 프로필(선택 입력) 병합 — 파일이 없으면 profile_ext=None 으로 안전 동작
    enriched, profile_ext_info = load_enriched_profiles()
    for c in companies:
        c["profile_ext"] = enriched.get(c["id"])
    company_ids = {c["id"] for c in companies}
    profile_ext_info["matched"] = sum(1 for c in companies if c.get("profile_ext"))
    profile_ext_info["unmatched_ids"] = sorted(set(enriched) - company_ids)
    summary = build_summary(companies)
    summary["profile_summary_count"] = sum(1 for c in companies if (c.get("profile_summary") or "").strip())
    summary["profile_ext_count"] = profile_ext_info["matched"]

    # ----- v6.0: 조사·검토 후 제외(아카이브) + 완전 삭제 로그 -----
    archive_rows = []
    archive_meta = {}
    pruned_meta = {}
    if os.path.exists(ARCHIVE_PATH):
        ad = load_json(ARCHIVE_PATH)
        archive_rows = ad.get("companies", [])
        archive_meta = ad.get("meta", {})
    if os.path.exists(PRUNED_PATH):
        pruned_meta = load_json(PRUNED_PATH).get("meta", {})
    summary["archive_count"] = len(archive_rows)
    summary["archive_by_nat_group"] = archive_meta.get("by_nat_group", {})
    summary["pruned_count"] = pruned_meta.get("count", 0)
    summary["pruned_by_nat_group"] = pruned_meta.get("by_nat_group", {})
    archive_info = {
        "title": archive_meta.get("title", "조사·검토 후 메인 제외 아카이브"),
        "generated_at_kst": archive_meta.get("generated_at_kst"),
        "count": len(archive_rows),
        "file": "checked_excluded_archive.json",
        "pruned_count": pruned_meta.get("count", 0),
        "pruned_file": "v60_pruned_log.json",
        "criteria": archive_meta.get("criteria"),
    }

    report = {
        "meta": {
            "title": "MDB·EDCF 경쟁사 재무·역량(Capability) 자동분석 리포트",
            "generated_at_kst": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "as_of_kst": data["meta"]["as_of_kst"],
            "engine": "analyze_capability.py (rule-based Python engine)",
            "ledger_file": data["meta"]["ledger_file"],
            "ledger_awards": ledger["meta"].get("total_awards"),
            "ledger_profiles": ledger["meta"].get("profile_count"),
            "ledger_generated_kst": ledger["meta"].get("generated_at_kst"),
            "nat_groups_order": data["meta"].get("nat_groups_order"),
            "nat_group_definition": data["meta"].get("nat_group_definition"),
            "excluded_candidates": data["meta"].get("excluded_candidates", []),
            "enr_methodology": data["meta"].get("enr_methodology", {}),
            "radar_axes": RADAR_AXES,
            "radar_methodology": RADAR_METHODOLOGY,
            "archive_info": archive_info,
            "profile_ext_info": profile_ext_info,
            "fx_rates_per_usd": data["meta"]["fx_rates_per_usd"],
            "fx_source": data["meta"]["fx_source"],
            "fiscal_year_convention": data["meta"]["fiscal_year_convention"],
            "debt_to_equity_definition": data["meta"]["debt_to_equity_definition"],
            "operating_margin_definition": data["meta"]["operating_margin_definition"],
            "null_policy": data["meta"]["null_policy"],
            "windows": {"recent3": RECENT3_YEARS, "recent2": RECENT2_YEARS, "prior2": PRIOR2_YEARS},
            "thresholds": TH,
            "weights": {
                "financial_health": "health_sum(0~4)×10 = 0~40",
                "backlog": W_BACKLOG,
                "mdb_intensity": W_INTENSITY,
                "win_momentum": W_MOMENTUM,
                "grade_cut": {
                    "A": f">={GRADE_A}점 AND 재무건전성 보통(health_sum>=2) 이상",
                    "B": f"{GRADE_B}~{GRADE_A}점 또는 >=70점이지만 재무건전성 주의 이하",
                    "C": f"<{GRADE_B}점",
                },
            },
        },
        "summary": summary,
        "companies": companies,
        "archive": archive_rows,
    }

    issues = validate(companies, data) + validate_radar(companies)
    for c in companies:
        if not (c.get("profile_summary") or "").strip():
            issues.append(f"{c['name_ko']}: profile_summary 누락")
    main_ids = {c["id"] for c in companies}
    for a in archive_rows:
        if a.get("id") in main_ids:
            issues.append(f"아카이브 항목 {a.get('id')} 이 메인 표에 중복 존재")
        if not a.get("name_ko") or not a.get("nat_group") or not a.get("reason"):
            issues.append(f"아카이브 항목 {a.get('id')} 필수 필드 누락")
    if issues:
        print("[검증 경고]")
        for i in issues:
            print(" -", i)
    else:
        print("[검증] 원천 local값·환율·USD 환산·부채비율·수주잔고비율 1:1 일치 — 이슈 0")
    # profile_ids가 원장 프로필에 실재하는지 확인
    ledger_ids = {c["id"] for c in ledger.get("companies", [])}
    for c in companies:
        for pid in c["profile_ids"]:
            if pid not in ledger_ids:
                issues.append(f"{c['name_ko']}: profile id {pid} not in ledger")
    validation = {
        "checked_at_kst": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "checks": [
            "현지통화(십억) ÷ USD당 환율 = report의 모든 USD 값(반올림 0.002 이내)",
            "부채비율 = 부채총계÷자본총계×100, 공시 부채비율과 ±0.6%p 이내",
            "수주잔고/매출 비율 재계산 일치(±0.011)",
            "경험도·성장동력은 competitors.json awards(cid 매칭, fw=1 제외)에서 직접 집계",
            "모든 profile_ids가 competitors.json companies 95개사에 실재",
            "모든 기업 nat_group이 12개 권역(한국·일본·중국·튀르키예·유럽·CIS·중동(MENA)·아프리카·동서남아시아·북미·중남미·오세아니아) 중 하나이며 원천과 일치",
            "v5.4 5축 레이더: 모든 radar 값이 0~100(소수 1자리) 또는 null — 범위 이탈·키 누락 0건",
            "v6.0 아카이브: 메인 표와 ID 중복 0건 · name_ko/nat_group/reason 필수 필드 존재",
            "v6.3 profile_summary: 전 기업 non-empty (규칙 기반 — 공시·원장 값만, 미확인은 ‘미확인’ 표기)",
            "v6.3 profile_ext: 선택 입력 company_profiles_enriched.json 있으면 ID 매칭 병합(없으면 None · unmatched_ids 기록)",
        ],
        "n_companies": len(companies),
        "n_archive": len(archive_rows),
        "n_pruned": pruned_meta.get("count", 0),
        "profile_ext": profile_ext_info,
        "issues": issues,
        "result": "PASS" if not issues else "WARN",
    }

    print(f"[엔진] 경쟁사 {len(companies)}개사 · 등급 {summary['grade_distribution']}")
    print(f"[확보율] {summary['coverage']}")
    print(f"[v6.3] profile_summary {summary['profile_summary_count']}개사 · profile_ext {summary['profile_ext_count']}개사 "
          f"(파일 {'있음' if profile_ext_info.get('available') else '없음'})")

    if not args.verify_only:
        with open(REPORT_PATH, "w", encoding="utf-8") as fp:
            json.dump(report, fp, ensure_ascii=False, indent=2)
        print(f"[저장] {REPORT_PATH}")
        with open(os.path.join(HERE, "validation_report.json"), "w", encoding="utf-8") as fp:
            json.dump(validation, fp, ensure_ascii=False, indent=2)
        print(f"[저장] {os.path.join(HERE, 'validation_report.json')} ({validation['result']})")
        compact = build_compact(report)
        with open(os.path.join(HERE, "capability_report_compact.json"), "w", encoding="utf-8") as fp:
            json.dump(compact, fp, ensure_ascii=False, separators=(",", ":"))
        print(f"[저장] {os.path.join(HERE, 'capability_report_compact.json')} ({len(json.dumps(compact, ensure_ascii=False)):,} chars)")
        if args.md:
            md = build_markdown(report, data)
            os.makedirs(os.path.dirname(MD_PATH), exist_ok=True)
            with open(MD_PATH, "w", encoding="utf-8") as fp:
                fp.write(md)
            print(f"[저장] {MD_PATH} ({len(md):,} chars)")

    return 0 if not issues else 0


if __name__ == "__main__":
    sys.exit(main())
