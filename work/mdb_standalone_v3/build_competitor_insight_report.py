#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MDB 경쟁사 수주 시사점 보고서 생성기 (v5.0 — 100% 규칙 생성)
================================================================
입력
  · work/mdb_standalone_v3/competitors.json (검증 낙찰 사례 3,383건 · 13개 재원 · 프로필 95개사)
  · work/mdb_standalone_v3/capability.json  (핵심 경쟁사 Capability 64개사 — analyze_capability.py 산출)
출력
  1) downloads/MDB_경쟁사_수주_시사점_보고서.md            — 다운로드용 보고서(Markdown)
  2) work/mdb_standalone_v3/build_assets/competitor_insight_report.html — 인페이지 모달용 본문 조각
  3) build_assets/template_v3.html 의 CMP_INSIGHT_REPORT 마커 사이에 (2)를 주입(이미 마커가 있을 때)

v5.0: 숫자뿐 아니라 모든 해석 문장을 결정론적 규칙(Python)으로 생성한다. 원장·Capability 데이터가
      바뀌면 숫자·등급·문장이 함께 자동 갱신된다.
모든 수치는 competitor_insight_stats.compute() 의 전수 집계값이다. 추정·임의 보정 없음.
실행: python3 work/mdb_standalone_v3/build_competitor_insight_report.py
"""
from __future__ import annotations

import collections
import datetime
import html
import json
import os
import re
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

from competitor_insight_stats import (  # noqa: E402
    compute, f_usd, pct, NAT_ORDER, MDB_ORDER, MDB_KIND, COMPETITORS,
)

TEMPLATE = os.path.join(HERE, "build_assets", "template_v3.html")
FRAGMENT = os.path.join(HERE, "build_assets", "competitor_insight_report.html")
MD_OUT = os.path.join(WS, "downloads", "MDB_경쟁사_수주_시사점_보고서.md")

def _root_fallback(path):
    """v6.3: HERE/<f> 가 없으면 저장소 루트(HERE.parent.parent)/<f> 사용 — GitHub Actions 대응."""
    if path and not os.path.isfile(path):
        alt = os.path.join(WS, os.path.basename(path))
        if os.path.isfile(alt):
            return alt
    return path

CAPABILITY = _root_fallback(os.path.join(HERE, "capability.json"))
COMPETITORS = _root_fallback(os.path.join(HERE, "competitors.json"))
DATA_JSON = _root_fallback(os.path.join(HERE, "data.json"))
MARK_START = "<!-- CMP_INSIGHT_REPORT:START -->"
MARK_END = "<!-- CMP_INSIGHT_REPORT:END -->"

KST = datetime.timezone(datetime.timedelta(hours=9))


def esc(t):
    return html.escape(str(t), quote=False)


def md_to_html(t):
    """**굵게** · `코드` 만 변환."""
    t = esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
    return t


def usd(v):
    return f_usd(v).replace(".0M", "M")


def share(k, d):
    return "%.1f%%" % pct(k, d)


def _uv(a):
    """낙찰 행의 USD 금액(프레임워크·미공시 제외)."""
    if not a or a.get("fw") or a.get("u") is None:
        return 0.0
    return float(a["u"])


def _top_txt(counter, n=4, total=None):
    """[(이름, 건수)] → 'A 10(20.0%)·B 8·C 6' (첫 항목만 비중)."""
    out = []
    for i, (k_, v_) in enumerate((counter or [])[:n]):
        if i == 0 and total:
            out.append("%s %d(%s)" % (k_, v_, share(v_, total)))
        else:
            out.append("%s %d" % (k_, v_))
    return "·".join(out) if out else "—"


def _names_by(counter, n=3):
    return "·".join(k_ for k_, _ in (counter or [])[:n]) if counter else "—"


def _country_phrase(counter):
    """[('베트남', 31), ('필리핀', 14), ...] → '베트남 31, 캄보디아 13, ...'"""
    items = counter.most_common() if isinstance(counter, collections.Counter) else (counter or [])
    groups = collections.OrderedDict()
    for k_, v_ in items:
        groups.setdefault(v_, []).append(k_)
    parts = []
    for v_ in sorted(groups, reverse=True):
        names = groups[v_]
        if v_ > 1:
            parts.append("%s %d" % ("·".join(names), v_))
        else:
            parts.append("%s 각 1" % "·".join(names))
    return ", ".join(parts)


def _load_capability():
    if not os.path.isfile(CAPABILITY):
        return None
    try:
        d = json.load(open(CAPABILITY, encoding="utf-8"))
        if isinstance(d.get("companies"), list) and d["companies"]:
            return d
    except Exception:
        return None
    return None


def _load_company_short():
    try:
        d = json.load(open(COMPETITORS, encoding="utf-8"))
        return {c["id"]: (c.get("short") or c.get("name") or c["id"]) for c in (d.get("companies") or [])}
    except Exception:
        return {}


def _co_label(a, short_map):
    cids = [c for c in str(a.get("cid") or "").split("|") if c]
    if cids and cids[0] in short_map:
        names = []
        for c in cids:
            nm = short_map.get(c)
            if nm and nm not in names:
                names.append(nm)
        return "+".join(names) if names else short_map.get(cids[0], cids[0])
    s = a.get("co") or "—"
    s = re.sub(r"\s*\(.*?\)\s*", " ", s).strip()
    return s[:34]


def _short_credit(r):
    if not r:
        return "미확인"
    return str(r).split(" (")[0].split(" —")[0].strip()


# =====================================================================
# §8 핵심 경쟁사 Capability (재무·수행 역량 등 · N개사) — Python 집계 + 규칙 문장
# =====================================================================
def build_cap_blocks(cap):
    B = []
    comps = list(cap.get("companies") or [])
    meta = cap.get("meta") or {}
    sumry = cap.get("summary") or {}
    if not comps:
        B.append(("h2", "8. 핵심 경쟁사 Capability (재무·수행 역량 등 · %d개사)" % len(comps)))
        B.append(("p", "Capability 데이터(capability.json)가 비어 있어 이 장을 생성하지 못했습니다."))
        return B

    th = meta.get("thresholds") or {}
    hi = th.get("backlog_high", 3.5)
    lo = th.get("backlog_low", 1.5)
    ih = th.get("mdb_intensity_high", 10.0)
    n_total = len(comps)

    NG_ORDER = list(meta.get("nat_groups_order") or ('한국', '일본', '중국', '튀르키예', '유럽', 'CIS', '중동(MENA)', '아프리카', '동서남아시아', '북미', '중남미', '오세아니아'))
    NG_FALLBACK = {"한국": "한국", "중국": "중국", "대만": "중국", "타이완": "중국", "홍콩": "중국", "몽골": "중국", "일본": "일본", "인도": "동서남아시아", "스리랑카": "동서남아시아", "방글라데시": "동서남아시아", "파키스탄": "동서남아시아", "네팔": "동서남아시아", "부탄": "동서남아시아", "튀르키예": "튀르키예", "오스트리아": "유럽", "스페인": "유럽", "프랑스": "유럽", "이태리": "유럽", "포르투갈": "유럽", "벨기에": "유럽", "룩셈부르크": "유럽", "스위스": "유럽", "덴마크": "유럽", "스웨덴": "유럽", "네덜란드": "유럽", "영국": "유럽", "독일": "유럽", "루마니아": "유럽", "세르비아": "유럽", "그리스": "유럽", "노르웨이": "유럽", "핀란드": "유럽", "체코": "유럽", "크로아티아": "유럽", "불가리아": "유럽", "에스토니아": "유럽", "아랍에미리트": "중동(MENA)", "이집트": "중동(MENA)", "사우디아라비아": "중동(MENA)", "카타르": "중동(MENA)", "쿠웨이트": "중동(MENA)", "레바논": "중동(MENA)", "이스라엘": "중동(MENA)", "멕시코": "중남미", "페루": "중남미", "콜롬비아": "중남미", "브라질": "중남미", "칠레": "중남미", "남아프리카공화국": "아프리카", "나이지리아": "아프리카", "모로코": "아프리카", "에티오피아": "아프리카", "짐바브웨": "아프리카", "베트남": "동서남아시아", "인도네시아": "동서남아시아", "말레이시아": "동서남아시아", "태국": "동서남아시아", "필리핀": "동서남아시아", "싱가포르": "동서남아시아", "라오스": "동서남아시아", "캄보디아": "동서남아시아", "미얀마": "동서남아시아", "브루나이": "동서남아시아", "동티모르": "동서남아시아", "우즈베키스탄": "CIS", "카자흐스탄": "CIS", "우크라이나": "CIS", "아제르바이잔": "CIS", "호주": "오세아니아", "뉴질랜드": "오세아니아", "캐나다": "북미", "미국": "북미"}

    def nat_grp(c):
        return c.get("nat_group") or NG_FALLBACK.get(c.get("nat"), "기타")
    gd = collections.Counter(c.get("grade") for c in comps)
    by_grade = {g: [c["name_ko"] for c in comps if c.get("grade") == g] for g in ("A", "B", "C", "D")}

    warn_risk = [c for c in comps if c.get("financial_health") == "위험"]
    warn_care = [c for c in comps if c.get("financial_health") == "주의"]
    over = sorted([c for c in comps if c.get("backlog_to_revenue") is not None and c["backlog_to_revenue"] > hi],
                  key=lambda c: -c["backlog_to_revenue"])
    under = sorted([c for c in comps if c.get("backlog_to_revenue") is not None and c["backlog_to_revenue"] < lo],
                   key=lambda c: c["backlog_to_revenue"])
    intense = sorted([c for c in comps if c.get("mdb_intensity_pct") is not None and c["mdb_intensity_pct"] >= ih],
                     key=lambda c: -c["mdb_intensity_pct"])
    expand = [c["name_ko"] for c in comps if c.get("win_momentum") == "확대"]
    shrink = [c["name_ko"] for c in comps if c.get("win_momentum") == "축소"]

    groups = collections.OrderedDict((k, []) for k in NG_ORDER)
    for c in comps:
        groups.setdefault(nat_grp(c), []).append(c)

    def _med(rows, key):
        vals = [c[key] for c in rows if c.get(key) is not None]
        return statistics.median(vals) if vals else None

    def _avg(rows, key):
        vals = [c[key] for c in rows if c.get(key) is not None]
        return (sum(vals) / len(vals)) if vals else None

    def _fmt(v, nd=2, suffix=""):
        return "미확인" if v is None else ("%." + str(nd) + "f") % v + suffix

    B.append(("h2", "8. 핵심 경쟁사 Capability (재무·수행 역량 등 · %d개사)" % n_total))
    B.append(("p", "핵심 경쟁사 %d개사의 연매출·영업이익률·부채비율·수주잔고/매출·신용등급과 MDB 경험도·성장동력을 "
                    "**규칙 기반 Python 엔진(analyze_capability.py)**이 100점으로 채점한 결과다. "
                    "미확인 항목은 추정 없이 ‘미확인’으로 표기한다. (기준 %s · 원문 출처·연도별 집계는 capability_report.json)" % (
                        n_total, meta.get("as_of_kst") or meta.get("generated_at_kst") or "—")))

    B.append(("kpis", [
        ("핵심 경쟁사", "%d개사" % n_total, " · ".join("%s %d" % (g, len(rows)) for g, rows in groups.items())),
        ("종합 등급 분포", "A %d · B %d · C %d · D %d" % (gd.get("A", 0), gd.get("B", 0), gd.get("C", 0), gd.get("D", 0)),
         "A등급: " + ("·".join(by_grade["A"]) if by_grade["A"] else "—") + ((" · D등급(비교 보류 " + str(gd.get("D", 0)) + "개사): " + "·".join(by_grade["D"][:15]) + ((" 외 %d개사" % (len(by_grade["D"]) - 15)) if len(by_grade["D"]) > 15 else "")) if by_grade["D"] else "")),
        ("재무 경고 (위험·주의)", "%d개사" % (len(warn_risk) + len(warn_care)),
         "위험 %d · 주의 %d" % (len(warn_risk), len(warn_care))),
        ("수주잔고 과밀 (>%.1fx)" % hi, "%d개사" % len(over), "수행 리스크 점검 구간"),
        ("일감 부족 (<%.1fx)" % lo, "%d개사" % len(under), "수주잔고 ÷ 연매출 기준"),
        ("MDB 경험도 과다 (≥%.0f%%)" % ih, "%d개사" % len(intense), "최근 3년(2024–2026) 표본 낙찰 ÷ 연매출"),
    ]))

    # ---------- 8-1. 등급 분포 · 국적군 비교 ----------
    B.append(("h3", "8-1. 등급 분포 · 국적군 비교 (한국 %d개사 vs 중국 %d개사)" % (len(groups["한국"]), len(groups["중국"]))))
    cmp_rows = []
    for gname in list(groups.keys()) + ["전체"]:
        rows = groups[gname] if gname != "전체" else comps
        gc = collections.Counter(c.get("grade") for c in rows)
        cmp_rows.append([
            gname, str(len(rows)), str(gc.get("A", 0)), str(gc.get("B", 0)), str(gc.get("C", 0)), str(gc.get("D", 0)),
            _fmt(_med(rows, "revenue_usd_b"), 2), _fmt(_med(rows, "operating_margin_pct"), 2),
            _fmt(_med(rows, "debt_to_equity_pct"), 1), _fmt(_med(rows, "backlog_to_revenue"), 2),
            _fmt(_avg(rows, "mdb_intensity_pct"), 1),
            str(sum(1 for c in rows if c.get("financial_health") in ("위험", "주의"))),
        ])
    B.append(("table", {
        "head": ["국적군", "업체 수", "A", "B", "C", "D", "중앙값 연매출($B)", "중앙값 영업이익률(%)", "중앙값 부채비율(%)",
                 "중앙값 수주잔고/매출(배)", "평균 MDB경험도(%)", "재무 위험·주의"],
        "rows": cmp_rows, "num": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
        "note": "권역(nat_group) 12분류(v6.2) — 칩·표 순서: 한국·일본·중국·튀르키예·유럽·CIS·중동(MENA)·아프리카·동서남아시아·북미·중남미·오세아니아. v6.2에서 동남아를 동서남아시아로 통합(동서남아시아 = 남아시아 + 동남아), 중동 → 중동(MENA)으로 개명. 타이완·홍콩은 국적(nat) 그대로 권역은 중국에 배치(낙찰 사례 드롭박스에서는 한국·일본·중국·홍콩·타이완·몽골을 아시아로 묶음). 중앙값·평균은 해당 값이 확인된(미확인 제외) 기업만으로 계산. MDB 경험도 '원장 미등재' 기업은 평균에서 제외(값 미산출).",
    }))

    kr_rows, cn_rows = groups["한국"], groups["중국"]
    kr_med_rev, cn_med_rev = _med(kr_rows, "revenue_usd_b"), _med(cn_rows, "revenue_usd_b")
    kr_med_op, cn_med_op = _med(kr_rows, "operating_margin_pct"), _med(cn_rows, "operating_margin_pct")
    kr_med_de, cn_med_de = _med(kr_rows, "debt_to_equity_pct"), _med(cn_rows, "debt_to_equity_pct")
    kr_med_bl, cn_med_bl = _med(kr_rows, "backlog_to_revenue"), _med(cn_rows, "backlog_to_revenue")

    cap_bullets = []
    d_names_txt = ("·".join(by_grade["D"][:20]) + ((" 외 %d개사" % (len(by_grade["D"]) - 20)) if len(by_grade["D"]) > 20 else "")) if by_grade["D"] else ""
    cap_bullets.append("**등급 분포**: A등급 %d개사(%s) · B등급 %d개사 · C등급 %d개사 · D등급 %d개사(비교 보류%s). "
                       "A등급 = 70점 이상 AND 재무건전성 보통 이상 — B등급 중에는 70점을 넘겨도 재무가 주의 이하라 A로 올리지 않은 기업이 있다." % (
                           gd.get("A", 0), "·".join(by_grade["A"]) or "—", gd.get("B", 0), gd.get("C", 0), gd.get("D", 0),
                           (": " + d_names_txt) if by_grade["D"] else ""))
    em_u = (meta.get("enr_methodology") or {})
    enr_u = em_u.get("enr250_universe") or {}
    if enr_u:
        cap_bullets.append("**ENR Top 250 International Contractors 전수 동기화**: %s 250행을 자동 동기화 스크립트(sync_enr250_universe.py)로 전수 대조 — "
                           "ENR 250/%d(%.1f%%) 등재(자동 전수 등재 D등급 %d개사 포함). 감사 재무가 확인된 기업만 A/B/C 등급이며 나머지 ENR 등재사는 D등급(비교 보류). "
                           "구 사명·M&A 이력(former_names)은 company_aliases.json 기반으로 표·진단·검색에 반영." % (
                               em_u.get("title") or "ENR Top 250", enr_u.get("enr_rows", 250), enr_u.get("coverage_pct", 0.0),
                               enr_u.get("auto_registered_total", 0)))

    v6 = (meta.get("archive_info") or {})
    if v6:
        cap_bullets.append("**v6.0 한·일 D등급 재무 완전수집 · D등급 대정리**: 한국(삼성E&A·현대엔지니어링·쌍용건설·LT삼보)과 일본(JGC Holdings·Chiyoda·Kajima·Kinden·Penta-Ocean Construction·Sumitomo Mitsui Construction·Toyo Engineering) D등급 11개사의 FY2025 / FY2026.3 감사·공시 재무를 원문에서 수집해 A/B/C로 정식 채점(쌍용건설·LT삼보·Chiyoda·Toyo는 C, 나머지 7개사는 B). D등급은 메인 유지 %d개사(원장 연결·ENR Top 50·글로벌·권역 대표 대형 EPC) · 조사·검토 후 제외 아카이브 %d개사(ENR·상장·장기 업력·M&A 이력 보존, 표 하단 접이식 패널) · 완전 삭제 %d개사(로그 v60_pruned_log.json만 보관)로 정리해 메인 표를 532 → %d개사로 압축했다." % (
                               gd.get("D", 0), v6.get("count", 0), v6.get("pruned_count", 0), n_total))

    if kr_rows and cn_rows:
        ratio = (cn_med_rev / kr_med_rev) if (cn_med_rev and kr_med_rev) else None
        cmp_sent = ("**한국 %d개사 vs 중국 %d개사**: 중앙값 연매출은 중국 $%sB vs 한국 $%sB%s, "
                    "중앙값 영업이익률은 한국 %s%% vs 중국 %s%%, 중앙값 부채비율은 중국 %s%% vs 한국 %s%%, "
                    "중앙값 수주잔고/매출은 중국 %s배 vs 한국 %s배. 등급은 한국 A %d·B %d·C %d, 중국 A %d·B %d·C %d다." % (
                        len(kr_rows), len(cn_rows), _fmt(cn_med_rev, 1), _fmt(kr_med_rev, 1),
                        (" (중국이 %.1f배)" % ratio) if ratio else "",
                        _fmt(kr_med_op, 2), _fmt(cn_med_op, 2), _fmt(cn_med_de, 1), _fmt(kr_med_de, 1),
                        _fmt(cn_med_bl, 2), _fmt(kr_med_bl, 2),
                        sum(1 for c in kr_rows if c.get("grade") == "A"), sum(1 for c in kr_rows if c.get("grade") == "B"),
                        sum(1 for c in kr_rows if c.get("grade") == "C"),
                        sum(1 for c in cn_rows if c.get("grade") == "A"), sum(1 for c in cn_rows if c.get("grade") == "B"),
                        sum(1 for c in cn_rows if c.get("grade") == "C")))
        # 규칙 판정 문장 (조건별로 사실만 진술)
        jd = []
        if cn_med_rev and kr_med_rev and cn_med_rev > kr_med_rev:
            jd.append("규모(중앙값 매출)는 중국이 앞선다")
        elif kr_med_rev and cn_med_rev:
            jd.append("규모(중앙값 매출)는 한국이 앞선다")
        if kr_med_op is not None and cn_med_op is not None:
            jd.append("영업이익률 중앙값은 %s이 높다" % ("한국" if kr_med_op > cn_med_op else "중국"))
        if kr_med_de is not None and cn_med_de is not None:
            jd.append("부채비율 중앙값은 %s이 더 높다" % ("중국" if cn_med_de > kr_med_de else "한국"))
        if jd:
            cmp_sent += " 종합하면 " + ", ".join(jd) + "."
        cap_bullets.append(cmp_sent)

    cap_bullets.append("**재무 경고(위험·주의) %d개사**: %s. " % (
        len(warn_risk) + len(warn_care),
        ", ".join("%s(%s)" % (c["name_ko"], c.get("financial_health")) for c in warn_risk + warn_care) or "—"))
    cap_bullets.append("**수주잔고 과밀(>%.1fx) %d개사**: %s." % (
        hi, len(over), ", ".join("%s %.2fx" % (c["name_ko"], c["backlog_to_revenue"]) for c in over) or "없음"))
    cap_bullets.append("**일감 부족(<%.1fx) %d개사**: %s." % (
        lo, len(under), ", ".join("%s %.2fx" % (c["name_ko"], c["backlog_to_revenue"]) for c in under) or "없음"))
    cap_bullets.append("**MDB 경험도 과다(≥%.0f%%) %d개사**: %s. **수주 성장동력 확대**: %s / **축소**: %s." % (
        ih, len(intense), ", ".join("%s %.1f%%" % (c["name_ko"], c["mdb_intensity_pct"]) for c in intense) or "없음",
        ", ".join(expand) if expand else "없음", ", ".join(shrink) if shrink else "없음"))

    gs_cap = next((c for c in comps if c.get("name_ko") == "GS건설"), None)
    if gs_cap:
        ranked = sorted([c for c in comps if c.get("score") is not None], key=lambda c: -c["score"])
        rank = next((i + 1 for i, c in enumerate(ranked) if c is gs_cap), None)
        cap_bullets.append("**GS건설**: 종합 %s등급 %s점(%d개사 중 %d위) — 재무 %s(부채비율 %s%%·영업이익률 %s%%), "
                           "수주잔고 %s(%s배), MDB 경험도 %s(%s%%)·성장동력 %s." % (
                               gs_cap.get("grade"), _fmt(gs_cap.get("score"), 1), len(ranked), rank or 0,
                               gs_cap.get("financial_health") or "미확인",
                               _fmt(gs_cap.get("debt_to_equity_pct"), 1), _fmt(gs_cap.get("operating_margin_pct"), 2),
                               gs_cap.get("backlog_status") or "미확인", _fmt(gs_cap.get("backlog_to_revenue"), 2),
                               gs_cap.get("mdb_intensity_tag") or "미확인", _fmt(gs_cap.get("mdb_intensity_pct"), 1),
                               gs_cap.get("win_momentum") or "미확인"))
    B.append(("bullets", cap_bullets))

    # ---------- 8-2. Capability 표 (신호등 + 균형 열 너비) ----------
    B.append(("h3", "8-2. %d개사 Capability 표 (등급 → 점수 순)" % n_total))
    order = {"A": 0, "B": 1, "C": 2, "D": 3}
    rows_sorted = sorted(comps, key=lambda c: (order.get(c.get("grade"), 9), -(c.get("score") or 0)))

    def _tl_cls(val):
        if val in ("우수", "양호", "안정", "확대", "적정"):
            return "g"
        if val in ("보통", "유지", "과밀", "과다"):
            return "y"
        if val in ("주의", "위험", "부족", "축소"):
            return "r"
        if val == "소극":
            return "b"
        return "n"

    def _tl_pill(label, cls, tip=""):
        t_attr = (' title="%s"' % esc(tip)) if tip else ""
        return '<span class="ci-tl ci-tl-%s"%s><i class="ci-dot"></i>%s</span>' % (cls, t_attr, esc(label))

    def _grade_pill(g, sc):
        gc = (g or "D").lower()
        txt = "%s %s" % (g or "D", _fmt(sc, 1)) if sc is not None else (g or "D")
        return '<span class="ci-g ci-g-%s">%s</span>' % (gc, esc(txt))

    cap_table_md = []
    cap_table_html = []
    for c in rows_sorted:
        name = c.get("name_ko") or "—"
        nat = c.get("nat") or "—"
        ls_full = c.get("listing_status") or "미확인"
        ls_short = c.get("listing_status_short") or ls_full.split("(")[0].split("·")[0].strip() or "미확인"
        cr_full = c.get("credit_rating") or "미확인"
        cr_short = c.get("credit_rating_short") or _short_credit(cr_full)
        if cr_short == "미확인":
            cr_short = "—"
        g = c.get("grade") or "D"
        sc = c.get("score")
        rev = _fmt(c.get("revenue_usd_b"), 2)
        opm = _fmt(c.get("operating_margin_pct"), 2)
        de = _fmt(c.get("debt_to_equity_pct"), 1)
        br = _fmt(c.get("backlog_to_revenue"), 2)

        mi_tag = c.get("mdb_intensity_tag") or "미확인"
        mi_pct = c.get("mdb_intensity_pct")
        mi_md = ("%s %s%%" % (mi_tag, _fmt(mi_pct, 1))) if mi_pct is not None else ("—" if mi_tag in ("원장 미등재", "산출불가", "미확인") else mi_tag)
        mi_html = _tl_pill(
            ("%s %s%%" % (mi_tag, _fmt(mi_pct, 1))) if mi_pct is not None else "—",
            _tl_cls(mi_tag) if mi_pct is not None else "n",
            tip=("%s (%s%%)" % (mi_tag, _fmt(mi_pct, 1))) if mi_pct is not None else mi_tag,
        )

        wm = c.get("win_momentum") or "표본 부족"
        wm_lbl = "—" if wm == "표본 부족" else wm
        wm_html = _tl_pill(wm_lbl, _tl_cls(wm), tip="성장동력: %s" % wm)

        fh = c.get("financial_health") or "산출불가"
        bl = c.get("backlog_status") or "미확인"
        fh_lbl = "—" if fh == "산출불가" else fh
        bl_lbl = "—" if bl == "미확인" else bl
        fb_html = '<div class="ci-tl-pair">%s%s</div>' % (
            _tl_pill(fh_lbl, _tl_cls(fh), tip="재무건전성: %s" % fh),
            _tl_pill(bl_lbl, _tl_cls(bl), tip="수주잔고: %s" % bl),
        )

        cap_table_md.append([
            name, "%s · %s" % (nat, ls_short),
            "%s %s" % (g, _fmt(sc, 1)),
            rev, opm, de, br, cr_short, mi_md, wm_lbl, "%s · %s" % (fh_lbl, bl_lbl),
        ])
        cap_table_html.append([
            '<span class="ci-cname" title="%s">%s</span>' % (esc(name), esc(name)),
            '<span class="ci-csub" title="%s">%s · %s</span>' % (esc(ls_full), esc(nat), esc(ls_short)),
            _grade_pill(g, sc),
            esc(rev), esc(opm), esc(de), esc(br),
            '<span class="ci-cr" title="%s">%s</span>' % (esc(cr_full), esc(cr_short)),
            mi_html, wm_html, fb_html,
        ])

    B.append(("table", {
        "head": ["업체", "국적 · 상장", "등급", "매출\n($B)", "영업\n이익률%", "부채\n비율%", "잔고/\n매출(배)",
                 "신용\n등급", "MDB\n경험도", "성장\n동력", "재무 · 잔고"],
        "rows": cap_table_md,
        "html_rows": cap_table_html,
        "cls": "ci-cap-table",
        "cols": ["15.5%", "10.5%", "8.5%", "6.5%", "6.8%", "6.5%", "6.5%", "6.7%", "9.5%", "7.5%", "15.5%"],
        "num": [3, 4, 5, 6],
        "center": [2, 7, 8, 9, 10],
        "legend": (
            '<div class="ci-legend">'
            '<span><i class="ci-dot ci-dot-g"></i>우수·양호·안정·확대·적정</span>'
            '<span><i class="ci-dot ci-dot-y"></i>보통·유지·과밀·과다</span>'
            '<span><i class="ci-dot ci-dot-r"></i>주의·위험·부족·축소</span>'
            '<span><i class="ci-dot ci-dot-b"></i>소극</span>'
            '<span><i class="ci-dot ci-dot-n"></i>미확인·표본부족</span>'
            '<span class="ci-legend-note">국적·상장 / 신용등급 상세는 마우스 오버</span>'
            '</div>'
        ),
        "note": "연매출·영업이익률·부채비율·수주잔고는 기업별 최신 결산(한국·중국·튀르키예·이태리·중동·중남미·베트남 PC1·FCN·TV2·우즈베키스탄·포르투갈·스페인·프랑스·모로코·나이지리아·인도네시아 Adhi·태국 CK·중국·브라질 Odebrecht FY2025, 일본·인도·말레이시아 IJM FY2026/3 또는 FY2025/12, 유럽·캐나다(AtkinsRéalis·WSP·Aecon)·벨기에·룩셈부르크·스위스 FY2025, 미국 Fluor·Quanta·KBR(FY2025/1-2)·AECOM·Jacobs(FY2025/9 결산), 베트남 Coteccons·남아공 WBHO·Aveng FY2026/6, Raubex FY2026/2, 오세아니아·Gamuda FY2025/6·Gamuda FY2025/7) 기준. "
                "부채비율 = 부채총계 ÷ 자본총계 × 100(연결) — L&T는 금융서비스(L&T Finance) 연결분이 포함되어, Vinci·Acciona·Webuild·MAIRE·ACS·Bouygues·Mota-Engil 등 유럽 대형사는 "
                "계약부채·선수금 등 영업부채가 포함되어 높게 나타나므로 동종 비교에 주의. USD 환산은 2026-12-24(기존 6개 통화)·2026-12-25(신규 31개 통화 — v5.1 12·v5.2 7·v5.3 6·v5.5 2[CAD·CHF]·v5.7 10[LKR·BDT·PKR·NPR·BTN·SGD·KHR·MMK·BND·LAK]) 고정 환율. "
                "MDB 경험도는 competitors.json 낙찰 원장에 프로필이 있는 기업만 산출(원장 미등재 기업은 0점·산출 보류). "
                "브라질 Odebrecht는 회생절차 종결 직후로 감사 재무상태표·영업이익이 확인되지 않아 D등급(비교 보류)으로 등재. v5.5의 비상장 대형 EPC(CCC·Kharafi National·Bechtel·PCL·Kiewit·Hassan Allam·Arab Contractors·Nesma·M.A. Kharafi & Sons·Graham·EllisDon)는 감사 재무 비공개로 D등급(비교 보류)으로 등재(현존 상태·ENR 순위·공개 매출은 각사 notes). "
                "v5.6은 ENR Top 250 International Contractors 2026년판 250행 전수 자동 동기화(sync_enr250_universe.py)로 기존 기업 매칭 53개사(순위 갱신·변동 53건, 250위권 탈락 3개사 — DL이앤씨·Trevi Group·Energoprojekt Holding) + 신규 D등급 197개사 + 사우디 3사(Saudi Binladin Group·Almabani General Contractors·Saudi Constructioneers(SAUDICO) — ENR 250 미등재, 비상장 D)를 등재했다 — v6.2에서 Almabani·SAUDICO는 비교 가치 없음으로 삭제, Saudi Binladin Group만 유지. 신규 ENR 등재사는 감사재무 미수집으로 source_note 'ENR Top 250 자동 전수 등록 — 감사재무 미수집(추후 보강 대상)' · local_b 전부 null(추정 수치 없음). "
 "v6.2 개편: 비교 가치가 없는 8개사(Al Naboodah·Almabani·Archirodon·COARCO·Hidalgo e Hidalgo·Khansaheb·SAUDICO·Servicios Eléctricos Profesionales)를 완전 삭제(v62_pruned_log.json 백업)해 239 → 231개사로 정리하고, 신규 권역 11개사를 추가(타이완 4: CTCI·BES Engineering·Ruentex Engineering·Continental Holdings / 홍콩 4: China State Construction International·Build King·Asia Allied Infrastructure·Able Engineering / 사하라이남 아프리카 3: Stefanutti Stocks·Masimba Holdings·에티오피아건설공사 ECWC)해 242개사(A 11·B 106·C 91·D 34)로 재편했다. 몽골은 감사재무가 공개된 대형 EPC가 없어 0개사(사유는 capability_data.json meta.excluded_candidates). 권역은 12개 순서(한국·일본·중국·튀르키예·유럽·CIS·중동(MENA)·아프리카·동서남아시아·북미·중남미·오세아니아)로 고정하고 동남아 → 동서남아시아 통합·중동 → 중동(MENA) 개명, 5축 레이더의 ‘모멘텀’ 라벨은 ‘성장동력’으로 변경했다."
                "등급 = 재무 건전성 40 + 수주잔고 25 + MDB 경험도 15 + 수주 성장동력 20 = 100점. v5.7은 권역 [인도]를 [동서남아시아]로 개명·통합(기존 인도 7개사 이관)하고, 동서남아시아(인도 보강 12·스리랑카 3·방글라데시 5·파키스탄 4·네팔 2·부탄 1 = 27개사)와  동남아(싱가포르 8·말레이시아 6·태국 4·필리핀 3·인도네시아 5·베트남 6·라오스 1·캄보디아 1·미얀마 2·브루나이 1 = 37개사) 총 64개사를 추가했다(308 → 372개사).  상장·감사 재무 확인 기업은 분석 규칙 그대로 A/B/C 채점, 비상장·감사 재무 비공개 대형사(43개사)는 D등급(비교 보류)으로 등재하고 공개 사실·근거 URL을 notes/source_note에 기록했다. STECON Group은 former_names=[Sino-Thai Engineering & Construction, STEC]로 구 사명을 반영했다.  낙찰 원장 프로필은 Tata Projects(c23)·PT Waskita Karya(c88) 2건을 새로 연결했다.  등급 = 재무 건전성 40 + 수주잔고 25 + MDB 경험도 15 + 수주 성장동력 20 = 100점.",
    }))

    # ---------- 8-3. 규칙 자동 진단 문장 (A등급 + GS건설) ----------
    picks = [c for c in rows_sorted if c.get("grade") == "A"]
    if gs_cap and gs_cap not in picks:
        picks.append(gs_cap)
    if picks:
        B.append(("h3", "8-3. 규칙 자동 진단 문장 (A등급 %d개사 + GS건설)" % gd.get("A", 0)))
        B.append(("bullets", ["**%s** — %s" % (c["name_ko"], (c.get("diagnosis") or "").split(" — ", 1)[-1]) for c in picks]))
    return B


# =====================================================================
# 보고서 블록 구성
# =====================================================================
def build_blocks(s, cap=None):
    k = s["kpi"]
    nat = s["nat"]
    mdb = s["mdb"]
    reg = s["region"]
    sub = s["sub"]
    korea = s["korea"]
    total = k["total"]
    usd_ex = k["usd_ex"]
    aud = s.get("audit") or {}
    short_map = _load_company_short()

    B = []
    meta_line = "검증 낙찰 원장 competitors.json v1.1 · 데이터 기준 %s KST · 작성 %s KST" % (
        s["meta"]["generated_at_kst"], datetime.datetime.now(KST).strftime("%Y-%m-%d"))

    B.append(("title", {
        "h1": "MDB·EDCF 경쟁사 수주 시사점 보고서",
        "sub": "%s개 재원 · 프로필 %s개사 · competitors.json v1.1 · 데이터 기준 %s KST · 작성 %s KST" % (
            s["meta"]["sources_active"], k["profiles"], s["meta"]["generated_at_kst"],
            datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M")),
        "tag": "GS건설 사업개발 관점 · A4 세로",
        "id": "cmpInsightTitle",
    }))

    B.append(("callout", "이 보고서의 모든 건수·비율·평균·사례는 대시보드에 내장된 **검증 낙찰 원장(competitors.json, %s건)**을 Python으로 전수 집계한 결과입니다. "
                         "**현재 화면의 표 필터와 무관한 전체 원장 기준**이며, %s개 재원의 공개 낙찰 공시만 수집한 **표본**이므로 전체 시장점유율이 아닙니다. "
                         "USD 금액은 고정 참고환율 환산 추정치이고, EU (TED) 다년·프레임워크 %d건(%s)은 합계·평균에서 제외했습니다. "
                         "숫자와 해석 문장·§8 Capability 진단까지 전부 **규칙 기반(Python)**으로 생성됩니다." % (
                             f"{total:,}", s["meta"]["sources_active"], k["fw_n"], usd(k["fw_usd"]))))

    # ---------------- 1. 핵심 요약 ----------------
    B.append(("kpis", [
        ("검증 낙찰 사례", "%s건" % f"{total:,}", "%s개 재원 · %s–%s" % (s["meta"]["sources_active"], k["year_min"], k["year_max"])),
        ("USD 환산 공시액", usd(usd_ex), "프레임워크 %d건(%s) 제외 · 전체 %s" % (k["fw_n"], usd(k["fw_usd"]), usd(k["usd_all"]))),
        ("프로필 업체", "%d개사" % k["profiles"], "매칭 %s건 · 멤버십 %s(JV 양사 계상)" % (f"{k['matched_unique']:,}", f"{k['matched_memberships']:,}")),
        ("한국계 낙찰", "%d건 · %s" % (korea["all"]["n"], share(korea["all"]["n"], total)), "%s · 금액 %s" % (usd(korea["all"]["usd"]), share(korea["all"]["usd"], usd_ex))),
        ("한국계 중 EDCF", "%d건 · %s" % (korea["edcf"]["n"], share(korea["edcf"]["n"], korea["all"]["n"])), "%s · %s — EDCF %d건은 %s 한국계" % (
            usd(korea["edcf"]["usd"]), share(korea["edcf"]["usd"], korea["all"]["usd"]), mdb["EDCF"]["n"], share(mdb["EDCF"]["kr"]["n"], mdb["EDCF"]["n"]))),
        ("비EDCF 한국계", "%d건 · %s" % (korea["non_edcf"]["n"], share(korea["non_edcf"]["n"], korea["non_edcf_total"]["n"])),
         "%s · 금액 %s" % (usd(korea["non_edcf"]["usd"]), share(korea["non_edcf"]["usd"], korea["non_edcf_total"]["usd"]))),
    ]))

    B.append(("h2", "1. 핵심 요약 (Executive Summary)"))

    # 국적군 금액 순위 / 건수 1위 / 최저 평균
    nat_present = [n for n in NAT_ORDER if nat[n]["n"]]
    nat_by_usd = sorted(nat_present, key=lambda n: -nat[n]["usd"])
    nat_by_n = sorted(nat_present, key=lambda n: -nat[n]["n"])
    nat_by_avg = sorted(nat_present, key=lambda n: nat[n]["avg"])
    top_usd = nat_by_usd[0]
    cnt_top = nat_by_n[0]
    min_avg = nat_by_avg[0]
    max_avg = nat_by_avg[-1]

    gs = korea["gs"]
    gs_rows = korea["gs_rows"]
    adb_kr = korea["by_mdb"].get("ADB") or {"n": 0, "usd": 0.0}
    adb_kr_rows = [a for a in korea["non_edcf_rows"] if a["m"] == "ADB"]
    adb_kr_prof = []
    for a in adb_kr_rows:
        for cid in [c for c in str(a.get("cid") or "").split("|") if c]:
            nm = short_map.get(cid)
            if nm and nm not in adb_kr_prof:
                adb_kr_prof.append(nm)

    # 중복 계상 조정 (규칙: 콤보 세부 행 + 미공시 통합 행 제거)
    dup_drop = 0
    dup_usd = 0.0
    for cb in aud.get("combos", []):
        for d_ in cb["details"]:
            if d_["n"] == "한국" and d_["m"] != "EDCF":
                dup_drop += 1
                dup_usd += _uv(d_)
    for up in aud.get("undisclosed_pairs", []):
        c0 = up["combo"]
        if c0["n"] == "한국" and c0["m"] != "EDCF":
            dup_drop += 1
            dup_usd += _uv(c0)
    adj_non_n = korea["non_edcf"]["n"] - dup_drop
    adj_non_u = korea["non_edcf"]["usd"] - dup_usd
    adj_kr_n = korea["all"]["n"] - dup_drop
    adj_kr_u = korea["all"]["usd"] - dup_usd

    edcf = mdb["EDCF"]
    jv_non_rows = [a for a in korea["non_edcf_rows"] if a.get("jv") and a.get("jv") != "-"]
    jv_non_partners = []
    for a in jv_non_rows:
        pv = (a.get("jv") or "").strip()
        if pv and pv not in jv_non_partners:
            jv_non_partners.append(pv)

    gs_sub_cnt = collections.Counter(a["s"] for a in gs_rows)
    gs_ctry = collections.Counter(a["c"] for a in gs_rows)
    gs_mdb = collections.Counter(a["m"] for a in gs_rows)
    gs_edcf_all = all(a["m"] == "EDCF" for a in gs_rows) if gs_rows else False

    zero_kr_subs = sorted([(nm, g) for nm, g in sub.items() if g["kr"]["n"] == 0 and g["n"] > 0], key=lambda kv: -kv[1]["n"])
    zero_kr_regs = [(nm, g) for nm, g in reg.items() if g["kr"]["n"] == 0 and g["n"] > 0]
    reg_by_n = sorted([nm for nm in reg if reg[nm]["n"]], key=lambda nm: -reg[nm]["n"])
    big_reg = reg_by_n[0] if reg_by_n else None

    B.append(("bullets", [
        ("**표본 지형**: %s개 재원 공개 낙찰 공시 **%s건** · USD 환산 공시액(프레임워크 %d건 제외) **%s** · 프로필 **%d개사**. "
         "건수 1위는 %s(%s건, %s)이고 평균 계약규모가 %s로 가장 작다. 금액 기준 1위도 %s(%s, %s)로 같고, 2위 %s(%s, %s), 3위 %s(%s, %s)다." % (
             s["meta"]["sources_active"], f"{total:,}", k["fw_n"], usd(usd_ex), k["profiles"],
             cnt_top, f"{nat[cnt_top]['n']:,}", share(nat[cnt_top]["n"], total), usd(nat[cnt_top]["avg"]),
             top_usd, usd(nat[top_usd]["usd"]), share(nat[top_usd]["usd"], usd_ex),
             nat_by_usd[1], usd(nat[nat_by_usd[1]]["usd"]), share(nat[nat_by_usd[1]]["usd"], usd_ex),
             nat_by_usd[2], usd(nat[nat_by_usd[2]]["usd"]), share(nat[nat_by_usd[2]]["usd"], usd_ex)))
        if cnt_top == top_usd else
        ("**표본 지형**: %s개 재원 공개 낙찰 공시 **%s건** · USD 환산 공시액(프레임워크 %d건 제외) **%s** · 프로필 **%d개사**. "
         "건수로는 %s가 %s건(%s)으로 가장 많고 평균 계약규모가 %s로 가장 작으며, 금액 기준 1위는 **%s**(%s, %s), 2위 %s(%s, %s), 3위 %s(%s, %s)다." % (
             s["meta"]["sources_active"], f"{total:,}", k["fw_n"], usd(usd_ex), k["profiles"],
             cnt_top, f"{nat[cnt_top]['n']:,}", share(nat[cnt_top]["n"], total), usd(nat[cnt_top]["avg"]),
             top_usd, usd(nat[top_usd]["usd"]), share(nat[top_usd]["usd"], usd_ex),
             nat_by_usd[1], usd(nat[nat_by_usd[1]]["usd"]), share(nat[nat_by_usd[1]]["usd"], usd_ex),
             nat_by_usd[2], usd(nat[nat_by_usd[2]]["usd"]), share(nat[nat_by_usd[2]]["usd"], usd_ex))),
        "**오픈 경쟁 재원도 중국·인도·현지가 선점**: World Bank %d건 중 중국 %s, ADB %d건 중 중국 %s, AIIB %d건 중 인도 %s·중국 %s. "
        "EBRD %d건은 현지 %s·유럽 %s, AfDB %d건은 현지 %s·중국 %s, IDB %d건은 현지 %s다." % (
            mdb["World Bank"]["n"], share(dict(mdb["World Bank"]["nat"])["중국"], mdb["World Bank"]["n"]),
            mdb["ADB"]["n"], share(dict(mdb["ADB"]["nat"])["중국"], mdb["ADB"]["n"]),
            mdb["AIIB"]["n"], share(dict(mdb["AIIB"]["nat"])["인도"], mdb["AIIB"]["n"]), share(dict(mdb["AIIB"]["nat"])["중국"], mdb["AIIB"]["n"]),
            mdb["EBRD"]["n"], share(dict(mdb["EBRD"]["nat"])["현지·기타"], mdb["EBRD"]["n"]), share(dict(mdb["EBRD"]["nat"])["유럽"], mdb["EBRD"]["n"]),
            mdb["AfDB"]["n"], share(dict(mdb["AfDB"]["nat"])["현지·기타"], mdb["AfDB"]["n"]), share(dict(mdb["AfDB"]["nat"])["중국"], mdb["AfDB"]["n"]),
            mdb["IDB"]["n"], share(dict(mdb["IDB"]["nat"])["현지·기타"], mdb["IDB"]["n"])),
        "**한국계는 EDCF 의존 구조**: 한국계 %d건(%s) 중 EDCF가 %d건(%s)·%s(%s)이며, EDCF %d건은 %s 한국계다. "
        "비EDCF 한국계는 %d건으로 비EDCF %s건의 %s, 금액은 %s(%s)에 그친다." % (
            nat["한국"]["n"], usd(nat["한국"]["usd"]), korea["edcf"]["n"], share(korea["edcf"]["n"], korea["all"]["n"]),
            usd(korea["edcf"]["usd"]), share(korea["edcf"]["usd"], korea["all"]["usd"]),
            edcf["n"], share(edcf["kr"]["n"], edcf["n"]),
            korea["non_edcf"]["n"], f"{korea['non_edcf_total']['n']:,}", share(korea["non_edcf"]["n"], korea["non_edcf_total"]["n"]),
            usd(korea["non_edcf"]["usd"]), share(korea["non_edcf"]["usd"], korea["non_edcf_total"]["usd"])),
        "**비EDCF 한국계 금액의 대부분이 ADB 필리핀 철도 한 곳에 몰려 있다**: ADB 필리핀 %d건 %s(관련 프로필: %s)로 비EDCF 한국계 금액의 %s다. "
        "이 중 중복 계상 %d건을 조정하면 비EDCF 한국계는 **%d건·%s(%s)**로 낮아진다(§7)." % (
            adb_kr["n"], usd(adb_kr["usd"]), "·".join(adb_kr_prof) or "—", share(adb_kr["usd"], korea["non_edcf"]["usd"]),
            dup_drop, adj_non_n, usd(adj_non_u), share(adj_non_u, korea["non_edcf_total"]["usd"])),
        "**JV 패턴**: 한국계 %d건 중 JV 표기 %d건(%s) — EDCF %d건은 국내 컨소시엄+수원국 현지사와 짠 컨소시엄이고, "
        "비EDCF %d건은 ADB 필리핀 철도에서 %s와 JV다." % (
            korea["all"]["n"], korea["jv_n"], share(korea["jv_n"], korea["all"]["n"]), korea["jv_edcf"],
            korea["jv_non"], " · ".join(jv_non_partners) or "—"),
        "**GS건설**: %s **%d건 %s** — %s, %s(%s). 한국계 중 GS 비중은 건수 %s·금액 %s, EDCF 안에서는 건수 %s·금액 %s다." % (
            "/".join(gs_mdb.keys()) if len(gs_mdb) == 1 else "복수 재원", gs["n"], usd(gs["usd"]),
            " · ".join("%s %d" % (nm, ct) for nm, ct in gs_sub_cnt.most_common()),
            "전부 EDCF 트랙" if gs_edcf_all else "재원 혼재", _country_phrase(gs_ctry),
            share(gs["n"], nat["한국"]["n"]), share(gs["usd"], nat["한국"]["usd"]),
            share(gs["n"], edcf["n"]), share(gs["usd"], edcf["usd"])),
        "**빈틈**: %s는 표본 내 한국계 0건이다. %s도 사실상 공백이다." % (
            "·".join("%s(%d건)" % (nm, g["n"]) for nm, g in zero_kr_subs if nm != "LNG·가스") or "—",
            ", ".join("%s %d건(한국계 %d건·%s)" % (nm, g["n"], g["kr"]["n"], share(g["kr"]["n"], g["n"])) for nm, g in zero_kr_regs) or "—"),
    ]))

    # ---------------- 2. 국적군별 포지셔닝 ----------------
    B.append(("h2", "2. 국적군별 포지셔닝 비교"))
    jp_prof = s.get("nat_profile_companies", {}).get("일본")
    jp_mdb_txt = ""
    if jp_prof:
        if len(jp_prof["mdb"]) == 1:
            jp_mdb_txt = "전부 %s" % jp_prof["mdb"][0][0]
        else:
            jp_mdb_txt = "주요 재원 " + _top_txt(jp_prof["mdb"], 2)
    B.append(("p", "국적군(n)은 낙찰 공시의 낙찰사 표기를 대시보드 규칙으로 8개 군으로 묶은 값이다. 일본계는 별도 군 없이 **‘미국·호주·일본’** 군에 포함되며(JICA %d건), "
                    "프로필 일본 대형 건설 %s개사만 따로 보면 %d건·%s(%s)다. 비중은 전체 %s건·USD %s 기준." % (
                        mdb["JICA"]["n"],
                        (jp_prof or {}).get("companies", 0), (jp_prof or {}).get("n", 0),
                        usd((jp_prof or {}).get("usd", 0.0)), jp_mdb_txt,
                        f"{total:,}", usd(usd_ex))))

    nat_rows = []
    for n in NAT_ORDER:
        g = nat[n]
        mdb_top = " · ".join("%s %d" % (m_, c_) for m_, c_ in g["mdb"][:3])
        sub_top = " · ".join("%s %d" % (x_, c_) for x_, c_ in g["sub"][:2])
        nat_rows.append([n, f"{g['n']:,}", share(g["n"], total), usd(g["usd"]), share(g["usd"], usd_ex), usd(g["avg"]), mdb_top, sub_top])
    B.append(("table", {
        "head": ["국적군", "건수", "건수 비중", "USD 환산", "금액 비중", "평균 계약", "주요 재원(건수 Top 3)", "주력 세부분야(Top 2)"],
        "rows": nat_rows,
        "num": [1, 2, 3, 4, 5],
        "note": "평균 계약 = USD 공시 건(프레임워크 제외) 기준. 금액 비중의 분모는 USD 환산 공시액 %s(프레임워크 %d건 제외)." % (usd(usd_ex), k["fw_n"]),
    }))

    nat_bullets = []
    for n in NAT_ORDER:
        g = nat[n]
        if not g["n"]:
            continue
        tag = " (최고)" if n == max_avg else (" (최저)" if n == min_avg else "")
        extra = ""
        if n == "중국":
            npf = s.get("nat_profile_companies", {}).get("중국")
            if npf:
                extra = " 중국계 %d건 중 프로필 %d개사 매칭은 %d건(%s)·%s다." % (
                    g["n"], npf["companies"], npf["n"], share(npf["n"], g["n"]), usd(npf["usd"]))
        elif n == "인도":
            c0 = g["country"][0] if g["country"] else None
            sd = sub.get("송전")
            ind_sh = share(dict(sd["nat"]).get("인도", 0), sd["n"]) if sd and sd["n"] else "—"
            extra = " 자국 %s %d건(%s)을 포함하면 인도계는 자국 시장 + 송전 T&D(인도계가 전체 송전 %d건의 %s)가 축이다." % (
                c0[0] if c0 else "—", c0[1] if c0 else 0, share(c0[1], g["n"]) if c0 else "—", sd["n"] if sd else 0, ind_sh)
        elif n == "유럽":
            extra = " 프레임워크 %d건(%s)을 포함하면 %s로 늘지만 단건 계약과 비교할 수 없다." % (
                k["fw_n"], usd(k["fw_usd"]), usd(g["usd"] + k["fw_usd"]))
        elif n == "한국":
            reg_top = g["region"][0] if g["region"] else None
            ctry_short = _country_phrase(g["country"][:6]) + (" 외" if len(g["country"]) > 6 else "")
            if reg_top:
                extra = " %s %d건(%s)에 쏠려 있다. 상위 국가는 %s." % (
                    reg_top[0], reg_top[1], share(reg_top[1], g["n"]), ctry_short)
            else:
                extra = " 상위 국가는 %s." % ctry_short
        elif n == "튀르키예":
            c0 = g["country"][0] if g["country"] else None
            r0 = g["region"][0] if g["region"] else None
            extra = " 자국(튀르키예 포함 표기) %d건(%s)과 %s %d건이 중심." % (
                (c0[1] if c0 else 0), share(c0[1], g["n"]) if c0 else "—", r0[0] if r0 else "—", r0[1] if r0 else 0)
        elif n == "미국·호주·일본":
            extra = " 건당 단가가 가장 높다." if n == max_avg else ""
        elif n == "현지·기타":
            r0 = g["region"][0] if g["region"] else None
            if r0:
                extra = " %s %d건(%s)이 최대." % (r0[0], r0[1], share(r0[1], g["n"]))
        nat_bullets.append("**%s** %d건·%s·평균 %s%s — %s. %s.%s" % (
            n, g["n"], usd(g["usd"]), usd(g["avg"]), tag, _top_txt(g["mdb"], 4, g["n"]), _top_txt(g["sub"], 4), extra))
    B.append(("bullets", nat_bullets))

    # ---------------- 3. 재원별 경쟁 구도 ----------------
    B.append(("h2", "3. 재원별 경쟁 구도 — 오픈 경쟁 vs 자국·권역 연계"))
    B.append(("p", "재원마다 ‘누가 이기는가’가 다르다. **ADB·World Bank·AIIB·EBRD**는 오픈 경쟁 재원이지만 표본에서는 중국·인도·현지가 상위를 차지했고, "
                    "**EU (TED)·EDCF·JICA·CABEI·BOAD·EIB·IDB·AfDB·IsDB**는 자국 연계 또는 권역형 성격이 뚜렷하다."))

    mdb_rows = []
    for m_ in MDB_ORDER:
        g = mdb[m_]
        top = g["nat"][0]
        top_lbl = "%s %s" % (top[0], share(top[1], g["n"]))
        kr_lbl = "%d건 (%s)" % (g["kr"]["n"], share(g["kr"]["n"], g["n"]))
        feat = "%s. %s" % ("·".join(x for x, _ in g["sub"][:3]) or "—",
                           "·".join("%s %s" % (x, share(c_, g["n"])) for x, c_ in g["nat"][:2]))
        if g.get("fw_n"):
            feat += " · fw %d건 별도" % g["fw_n"]
        mdb_rows.append([m_, g["kind"], f"{g['n']:,}", usd(g["usd"]), usd(g["avg"]), top_lbl, kr_lbl, feat])
    B.append(("table", {
        "head": ["재원", "성격", "건수", "USD 환산", "평균", "1위 국적군(점유)", "한국계", "특징(세부분야 Top 3 · 국적군 Top 2)"],
        "rows": mdb_rows,
        "num": [2, 3, 4],
        "note": "AfDB·IDB는 법적으로 오픈 조달이지만 표본에서는 역내(현지) 낙찰이 각각 %s·%s로 ‘권역형’으로 분류했다. EU (TED) 금액·평균은 fw %d건(%s) 제외 기준(전체 표시액 %s)." % (
            share(dict(mdb["AfDB"]["nat"])["현지·기타"], mdb["AfDB"]["n"]),
            share(dict(mdb["IDB"]["nat"])["현지·기타"], mdb["IDB"]["n"]),
            k["fw_n"], usd(k["fw_usd"]), usd(mdb["EU (TED)"]["usd_all"])),
    }))

    open4_names = ("ADB", "World Bank", "AIIB", "EBRD")
    open4_n = sum(mdb[x]["n"] for x in open4_names)
    open4_kr = sum(mdb[x]["kr"]["n"] for x in open4_names)
    open4_u = sum(mdb[x]["usd"] for x in open4_names)
    open4_kru = sum(mdb[x]["kr"]["usd"] for x in open4_names)

    # 중국: 오픈·권역 재원 1~3위 위치 (점유 10% 이상만)
    cn_ranks = []
    for m_ in MDB_ORDER:
        g = mdb[m_]
        nats_order = [x for x, _ in g["nat"]]
        if "중국" in nats_order[:3]:
            cn_cnt = dict(g["nat"])["중국"]
            if g["n"] and pct(cn_cnt, g["n"]) >= 10.0:
                rk = nats_order.index("중국") + 1
                cn_ranks.append("%s %d위 %s" % (m_, rk, share(cn_cnt, g["n"])))
    cn_ted = share(dict(mdb["EU (TED)"]["nat"]).get("중국", 0), mdb["EU (TED)"]["n"])
    cn_edcf = share(dict(mdb["EDCF"]["nat"]).get("중국", 0), mdb["EDCF"]["n"])

    ind = nat["인도"]
    sd_songjeon = sub.get("송전")
    ind_song = dict(sd_songjeon["nat"]).get("인도", 0) if sd_songjeon else 0
    ind_song_sh = share(ind_song, sd_songjeon["n"]) if sd_songjeon and sd_songjeon["n"] else "—"

    jica_top = mdb["JICA"]["nat"][:3]

    cabe_rows = [a for a in korea["non_edcf_rows"] if a["m"] == "CABEI"]
    cabe_txt = ""
    if cabe_rows:
        rows_sorted = sorted(cabe_rows, key=lambda a: -_uv(a))
        mx = rows_sorted[0]
        rest = rows_sorted[1:]
        mx_txt = "%s %s %s %s%s" % (
            _co_label(mx, short_map), mx.get("c") or "", (mx.get("s") or ""), usd(_uv(mx)),
            " (최대, 낙찰연도 미상)" if not mx.get("y") else " (%s)" % mx.get("y"))
        rest_txt = ""
        if rest:
            by_co = collections.Counter(_co_label(x, short_map) for x in rest)
            parts = []
            for nm, ct in by_co.most_common():
                rr = [x for x in rest if _co_label(x, short_map) == nm]
                parts.append("%s %s %d건(%s)" % (nm, rr[0].get("c") or "", ct, usd(sum(_uv(x) for x in rr))))
            rest_txt = " · " + " · ".join(parts)
        cabe_txt = mx_txt + rest_txt

    B.append(("bullets", [
        "**오픈 경쟁 4개 재원(ADB·World Bank·AIIB·EBRD)**: %s건·%s 중 한국계 **%d건·%s** — 건수 %s, 금액 %s. ADB 필리핀 철도 %d건(%s)이 금액의 대부분이다." % (
            f"{open4_n:,}", usd(open4_u), open4_kr, usd(open4_kru), share(open4_kr, open4_n), share(open4_kru, open4_u),
            adb_kr["n"], usd(adb_kr["usd"])),
        "**중국은 오픈·권역 재원에서도 상위권**: %s. 반면 EU (TED) %s·EDCF %s로 유럽·한국 연계 재원에는 들어오지 못한다." % (
            " · ".join(cn_ranks) or "—", cn_ted, cn_edcf),
        "**인도는 AIIB·JICA·송전**: AIIB %s·JICA %s, 세부분야 송전 %s건 중 %d건(%s). World Bank %d건·ADB %d건." % (
            share(dict(mdb["AIIB"]["nat"])["인도"], mdb["AIIB"]["n"]),
            share(dict(mdb["JICA"]["nat"])["인도"], mdb["JICA"]["n"]),
            sd_songjeon["n"] if sd_songjeon else 0, ind_song, ind_song_sh,
            dict(ind["mdb"]).get("World Bank", 0), dict(ind["mdb"]).get("ADB", 0)),
        "**자국·권역형 재원의 벽**: EU (TED) 유럽 %s · EDCF 한국 %s · IDB 현지 %s · CABEI 현지 %s · AfDB 현지 %s. JICA는 %s의 ‘일본 연계+STEP’ 혼합 구조다." % (
            share(dict(mdb["EU (TED)"]["nat"]).get("유럽", 0), mdb["EU (TED)"]["n"]),
            share(dict(mdb["EDCF"]["nat"]).get("한국", 0), mdb["EDCF"]["n"]),
            share(dict(mdb["IDB"]["nat"]).get("현지·기타", 0), mdb["IDB"]["n"]),
            share(dict(mdb["CABEI"]["nat"]).get("현지·기타", 0), mdb["CABEI"]["n"]),
            share(dict(mdb["AfDB"]["nat"]).get("현지·기타", 0), mdb["AfDB"]["n"]),
            "+".join("%s %s" % (x, share(c_, mdb["JICA"]["n"])) for x, c_ in jica_top)),
        "**CABEI의 한국계 %d건(%s)**: %s. 중미 권역형 재원에서도 한국계는 예외적이다." % (
            cabe_rows and len(cabe_rows) or 0, share(len(cabe_rows), mdb["CABEI"]["n"]), cabe_txt or "—"),
        "**해석 주의**: EDCF %d건은 %s 한국계로 차관 연계 우대가 구조적이다. EDCF 수주 건수를 MDB 경쟁력 지표로 다른 재원과 직접 비교할 수 없다." % (
            edcf["n"], share(edcf["kr"]["n"], edcf["n"])),
    ]))

    # ---------------- 4. 권역·세부분야 ----------------
    B.append(("h2", "4. 권역·세부분야별 강자 & 빈틈"))
    B.append(("h3", "4-1. 권역별 구도"))
    reg_rows = []
    for r_, g in reg.items():
        top = g["nat"][0]
        feat = "%s. %s. 한국계 %d건" % (
            "·".join("%s %s" % (x, share(c_, g["n"])) for x, c_ in g["nat"][:2]),
            "·".join(x for x, _ in g["sub"][:2]), g["kr"]["n"])
        reg_rows.append([r_, f"{g['n']:,}", usd(g["usd"]), "%s %s" % (top[0], share(top[1], g["n"])),
                         "%d건 (%s)" % (g["kr"]["n"], share(g["kr"]["n"], g["n"])),
                         " · ".join("%s %d" % (m_, c_) for m_, c_ in g["mdb"][:3]), feat])
    B.append(("table", {
        "head": ["권역", "건수", "USD 환산", "1위 국적군(점유)", "한국계(점유)", "재원 Top 3", "특징(국적군 Top 2 · 세부분야 Top 2)"],
        "rows": reg_rows, "num": [1, 2],
    }))

    B.append(("h3", "4-2. 세부분야별 강자와 한국계 위치 (표본 전체 %d개 세부분야)" % len(sub)))
    sub_rows = []
    for name, g in sub.items():
        top = g["nat"][0]
        leaders = ", ".join(g["leaders"][:2]) if g["leaders"] else "—"
        sub_rows.append([name, f"{g['n']:,}", usd(g["usd"]), usd(g["avg"]),
                         "%s %s" % (top[0], share(top[1], g["n"])),
                         "%d건 (%s)" % (g["kr"]["n"], share(g["kr"]["n"], g["n"])), leaders])
    B.append(("table", {
        "head": ["세부분야", "건수", "USD 환산", "평균", "1위 국적군(점유)", "한국계", "대표 업체(프로필, 표본 건수 상위)"],
        "rows": sub_rows, "num": [1, 2, 3],
        "note": "대표 업체는 프로필 %d개사 중 해당 세부분야 매칭 건수 상위 2곳이다. ‘—’는 프로필 업체가 없는 세부분야." % k["profiles"],
    }))

    sub_by_n = sorted([nm for nm in sub if sub[nm]["n"]], key=lambda nm: -sub[nm]["n"])
    big3 = sub_by_n[:3]
    big3_txt = ", ".join(
        "%s %d건·%s(%s, 평균 %s)" % (
            nm, sub[nm]["n"], usd(sub[nm]["usd"]),
            "·".join("%s %s" % (x, share(c_, sub[nm]["n"])) for x, c_ in sub[nm]["nat"][:2]),
            usd(sub[nm]["avg"]))
        for nm in big3)

    costly_names = ["철도·도시철도", "화력·복합발전", "담수·해수담수화", "항만·해양"]
    costly_txt = []
    for nm in costly_names:
        g = sub.get(nm)
        if not g:
            continue
        costly_txt.append("%s %d건·%s·평균 %s(%s)" % (
            nm, g["n"], usd(g["usd"]), usd(g["avg"]),
            "·".join("%s %s" % (x, share(c_, g["n"])) for x, c_ in g["nat"][:2])))
    B.append(("bullets", [
        "**규모와 강자**: %s가 건수 상위 3개다." % big3_txt,
        "**고단가·고경쟁**: %s." % ", ".join(costly_txt),
    ]))

    kr_strong = sorted([(nm, g) for nm, g in sub.items() if g["n"] >= 10 and g["kr"]["n"] > 0],
                       key=lambda kv: -(kv[1]["kr"]["n"] / kv[1]["n"]))[:4]
    kr_strong_txt = ", ".join("%s %s(%d/%d건)" % (nm, share(g["kr"]["n"], g["n"]), g["kr"]["n"], g["n"]) for nm, g in kr_strong)
    zero_txt = []
    for nm, g in zero_kr_subs:
        if nm == "LNG·가스":
            continue
        zero_txt.append("%s %d건(평균 %s·%s)" % (nm, g["n"], usd(g["avg"]),
                                                "·".join("%s %s" % (x, share(c_, g["n"])) for x, c_ in g["nat"][:2])))
    sd_gyeon = sub.get("송전·변전(통합)")
    sd_gyeon_txt = "—"
    if sd_gyeon:
        gy_nats = sd_gyeon["nat"]
        kr_rank = [x for x, _ in gy_nats].index("한국") + 1 if "한국" in [x for x, _ in gy_nats] else None
        sd_gyeon_txt = "%d건에서는 %s로 한국계가 %s이다." % (
            sd_gyeon["n"],
            "·".join("%s %s" % (x, share(c_, sd_gyeon["n"])) for x, c_ in gy_nats[:2]),
            ("%d위(%s)" % (kr_rank, share(dict(gy_nats)["한국"], sd_gyeon["n"]))) if kr_rank else "순위권 밖")
    B.append(("bullets", [
        "**한국계가 상대적으로 강한 곳**: %s — 모두 EDCF 교량·전력망·수자원 트랙과 겹친다." % kr_strong_txt,
        "**빈틈(한국계 0건)**: %s." % "; ".join(zero_txt),
        "**송전 단독은 인도계 우위**: 송전 %s건 중 %s이고 한국계는 %d건(%s)뿐이다. 반대로 송전·변전(통합) %s" % (
            sd_songjeon["n"] if sd_songjeon else 0,
            "·".join("%s %d건(%s)" % (x, c_, share(c_, sd_songjeon["n"])) for x, c_ in sd_songjeon["nat"][:2]) if sd_songjeon else "—",
            sd_songjeon["kr"]["n"] if sd_songjeon else 0,
            share(sd_songjeon["kr"]["n"], sd_songjeon["n"]) if sd_songjeon and sd_songjeon["n"] else "—",
            sd_gyeon_txt),
    ]))

    # ---------------- 5. 한국 건설사 수주 현황 & JV 패턴 ----------------
    B.append(("h2", "5. 한국 건설사 수주 현황 & JV 패턴"))
    prof_kr = korea.get("prof_kr") or {}
    un_kr = korea.get("unmatched_kr") or {}
    out_prof = korea.get("outside_prof_kr") or []
    out_groups = collections.OrderedDict()
    for a in out_prof:
        key = (_co_label(a, short_map), a.get("c") or "—")
        out_groups.setdefault(key, []).append(a)
    out_txt = " · ".join("%s %s %d건" % (kk[0], kk[1], len(vv)) for kk, vv in out_groups.items())
    B.append(("p", "한국계(낙찰사 국적군 n=한국) %d건·%s. 이 중 프로필 한국 업체(%d개사)에 매칭된 건은 %d건이고, 나머지 %d건은 프로필 미수집 업체(%s 등)다. "
                    "국적군 n=한국 밖에서 한국 프로필에 매칭된 %d건(%s)이 별도로 있다." % (
                        korea["all"]["n"], usd(korea["all"]["usd"]), prof_kr.get("companies", 0), prof_kr.get("n", 0),
                        un_kr.get("n", 0), "·".join(x for x, _ in (un_kr.get("top_co") or [])[:5]),
                        len(out_prof), out_txt or "—")))

    B.append(("h3", "5-1. 재원별 — EDCF 안팎의 격차"))
    kr_mdb_rows = []
    for m_ in ["EDCF", "ADB", "World Bank", "CABEI", "AIIB"]:
        g = korea["by_mdb"].get(m_)
        if not g:
            continue
        kr_mdb_rows.append([m_, "%d건" % g["n"], usd(g["usd"]), usd(g["avg"]), share(g["usd"], korea["all"]["usd"])])
    non_by_mdb = korea.get("non_edcf_by_mdb") or []
    B.append(("table", {
        "head": ["재원", "한국계 건수", "USD 환산", "평균", "한국계 금액 내 비중"],
        "rows": kr_mdb_rows, "num": [1, 2, 3, 4],
        "note": "비EDCF %d건 = %s. 비EDCF %s건 중 한국계는 %s, 금액은 %s 중 %s다." % (
            korea["non_edcf"]["n"], " · ".join("%s %d" % (m_, c_) for m_, c_ in non_by_mdb),
            f"{korea['non_edcf_total']['n']:,}", share(korea["non_edcf"]["n"], korea["non_edcf_total"]["n"]),
            usd(korea["non_edcf_total"]["usd"]), share(korea["non_edcf"]["usd"], korea["non_edcf_total"]["usd"])),
    }))

    B.append(("h3", "5-2. 한국계 주요 업체 (프로필 %d개사, 건수 순)" % prof_kr.get("companies", 0)))
    kc_rows = []
    for c in s["korean_companies"][:16]:
        kc_rows.append([c["short"], "%d건" % c["n"], usd(c["usd"]),
                        " · ".join("%s %d" % (x, y) for x, y in c["mdb"][:2]),
                        " · ".join("%s %d" % (x, y) for x, y in c["country"][:2]),
                        " · ".join("%s %d" % (x, y) for x, y in c["sub"][:2])])
    note_parts = []
    for cb in aud.get("combos", []):
        code = cb["code"]
        combo = cb["combo"]
        details = cb["details"]
        all_rows = [combo] + details
        cids = set()
        for r_ in all_rows:
            cids.update(c for c in str(r_.get("cid") or "").split("|") if c)
        best_cid = max(cids, key=lambda cid: sum(_uv(x) for x in all_rows if cid in str(x.get("cid") or "").split("|"))) if cids else None
        if best_cid:
            comp_rows = [x for x in s["korean_companies"] if x["id"] == best_cid]
            comp_name = comp_rows[0]["short"] if comp_rows else best_cid
            comp_n = comp_rows[0]["n"] if comp_rows else 0
            comp_u = comp_rows[0]["usd"] if comp_rows else 0.0
            note_parts.append("%s 금액에는 %s %s 통합·세부 공시의 이중 계상이 포함돼 있다(§7). %s %d건 %s 중 %d건은 %s 세부 공시(%s), 1건은 보도자료 통합(%s)이다." % (
                comp_name, combo.get("m"), code, comp_name, comp_n, usd(comp_u), len(details), code,
                usd(cb["detail_usd"]), usd(cb["combo_usd"])))
    for kr_row in aud.get("kolonna", []):
        a = kr_row["award"]
        cname = kr_row["company"]
        note_parts.append("%s의 %s 1건은 %s 현지 업체명(‘%s’)이 정규식에 오매칭된 것으로 보여, 이를 빼면 %s %d건·%s%s이다." % (
            cname, a.get("m"), a.get("c"), a.get("co"), cname, kr_row["n_adj"], usd(kr_row["usd_adj"]),
            "(전부 EDCF)" if kr_row.get("non_edcf") == 0 else ""))
    B.append(("table", {
        "head": ["업체", "건수", "USD 환산", "주요 재원", "주요 국가", "주요 세부분야"],
        "rows": kc_rows, "num": [1, 2],
        "note": " ".join(note_parts) if note_parts else "중복 계상·오매칭 발견 사항 없음.",
    }))

    B.append(("h3", "5-3. JV·컨소시엄 패턴 — 누구와 손을 잡는가"))
    jv_rows = []
    for a in korea.get("jv_top", [])[:8]:
        raw_co = a.get("co") or "—"
        jv_rows.append([
            a.get("y") or "미상", "%s · %s" % (a.get("m"), a.get("c")), (a.get("p") or "")[:80] + ("…" if len(a.get("p") or "") > 80 else ""),
            raw_co[:70] + ((" · JV: " + a.get("jv")) if a.get("jv") and a.get("jv") != "-" else ""),
            usd(a.get("u")) if a.get("u") is not None else "미공시",
        ])
    jv_partners = collections.Counter()
    for a in korea["edcf_rows"]:
        pv = (a.get("jv") or "").strip()
        if pv and pv != "-":
            for part in re.split(r"[,·+]", pv):
                part = part.strip()
                if part:
                    jv_partners[part] += 1
    B.append(("table", {
        "head": ["연도", "재원 · 국가", "사업", "구성(리드 + 파트너)", "USD 환산"],
        "rows": jv_rows,
        "cols": ["7.5%", "17%", "33.5%", "31%", "11%"],
        "num": [4],
        "center": [0],
        "note": "JV 표기 기준: 한국계 %d건 중 %d건(%s) — EDCF %d건, 비EDCF %d건. EDCF JV 상대 상위: %s." % (
            korea["all"]["n"], korea["jv_n"], share(korea["jv_n"], korea["all"]["n"]), korea["jv_edcf"], korea["jv_non"],
            " · ".join("%s %d" % (nm, ct) for nm, ct in jv_partners.most_common(6)) or "—"),
    }))

    B.append(("h3", "5-4. GS건설 검증 낙찰 %d건 (%s)" % (gs["n"], "전부 EDCF" if gs_edcf_all else "재원 혼재")))
    gs_rows_tbl = []
    for a in sorted(gs_rows, key=lambda x: x["y"]):
        gs_rows_tbl.append([a["y"] or "미상", a["m"], a["c"], a["p"][:70] + ("…" if len(a["p"]) > 70 else ""), a["s"],
                            usd(a["u"]) if a.get("u") is not None else "미공시", (a.get("jv") if a.get("jv") and a.get("jv") != "-" else "—")])
    B.append(("table", {
        "head": ["연도", "재원", "국가", "사업", "세부분야", "USD 환산", "JV 파트너"],
        "rows": gs_rows_tbl,
        "cols": ["7%", "8%", "11%", "35%", "15%", "11%", "13%"],
        "num": [5],
        "center": [0],
        "note": "GS건설 %d건 %s — %s. EDCF %d건 중 건수 %s·금액 %s." % (
            gs["n"], usd(gs["usd"]), " · ".join("%s %d건" % (nm, ct) for nm, ct in gs_sub_cnt.most_common()),
            edcf["n"], share(gs["n"], edcf["n"]), share(gs["usd"], edcf["usd"])),
    }))

    # ---------------- 6. GS건설 사업개발 관점 시사점 ----------------
    B.append(("h2", "6. GS건설 사업개발 관점 시사점 (Action Takeaways)"))

    edcf_avg = edcf["avg"] if edcf else 0
    gs_band = [a for a in gs_rows if a.get("m") == "EDCF" and a.get("u") is not None and edcf_avg and 0.75 * edcf_avg <= a["u"] <= 1.25 * edcf_avg]
    gs_band = sorted(gs_band, key=lambda a: -a["u"])
    gs_band_txt = ", ".join("%s %s" % ((a["p"] or "").split("—")[0].strip()[:26], usd(a["u"])) for a in gs_band) or "—"
    gs_llrn = max(gs_rows, key=lambda a: _uv(a)) if gs_rows else None
    gs_llrn_name = (gs_llrn["p"].split("—")[0].strip()[:52]) if gs_llrn else ""
    gs_gyo = sum(1 for a in gs_rows if a["s"] == "교량")
    gs_song = sum(1 for a in gs_rows if a["s"] == "송전·변전(통합)")
    sd_rail = sub.get("철도·도시철도")
    sd_power = sub.get("수력발전")
    dl_wb_hydro = [a for a in korea["non_edcf_rows"] if a.get("m") == "World Bank" and a.get("s") == "수력발전"
                   and "c44" in str(a.get("cid") or "").split("|")]
    dl_hydro_txt = ""
    if dl_wb_hydro:
        dl_hydro_txt = "DL이앤씨가 WB %s %d건(%s)" % (
            dl_wb_hydro[0].get("c"), len(dl_wb_hydro), usd(sum(_uv(x) for x in dl_wb_hydro)))
    rail_partners = []
    for a in korea["non_edcf_rows"]:
        if a["m"] == "ADB":
            for part in re.split(r"[,+]", (a.get("jv") or "")):
                part = part.strip()
                if part and part != "-" and part not in rail_partners:
                    rail_partners.append(part)

    for key in ("도로", "상수·정수", "배전", "복합·기타"):
        g0 = sub.get(key)
        if g0 and g0["n"]:
            pass
    def _sub_line(nm):
        g0 = sub.get(nm) or {"n": 0, "usd": 0.0, "avg": 0.0, "nat": [], "kr": {"n": 0}}
        nats_txt = "·".join("%s %s" % (x, share(c_, g0["n"])) for x, c_ in g0["nat"][:2])
        return "· %s %d건 평균 %s — %s, 한국계 %s" % (nm, g0["n"], usd(g0["avg"]), nats_txt, share(g0["kr"]["n"], g0["n"]) if g0["n"] else "—")

    B.append(("three", [
        ("green", "① 정면승부 가능 구간", "EDCF 차관 연계 · GS 트랙레코드",
         "· EDCF %d건 %s 한국계(구조적) — GS %d건 %s<br>· 교량: 한국계 %s(%d건) 중 GS %d건<br>· 송전·변전(통합): 한국계 %s(%d건) 중 GS %d건<br>· 도로: %s %s (%s)" % (
             edcf["n"], share(edcf["kr"]["n"], edcf["n"]), gs["n"], usd(gs["usd"]),
             share(sub["교량"]["kr"]["n"], sub["교량"]["n"]) if sub.get("교량") else "—", sub["교량"]["kr"]["n"] if sub.get("교량") else 0, gs_gyo,
             share(sub["송전·변전(통합)"]["kr"]["n"], sub["송전·변전(통합)"]["n"]) if sub.get("송전·변전(통합)") else "—",
             sub["송전·변전(통합)"]["kr"]["n"] if sub.get("송전·변전(통합)") else 0, gs_song,
             ("EDCF " + str(gs_llrn["c"]) if gs_llrn else "—"), gs_llrn_name, usd(_uv(gs_llrn)) if gs_llrn else "—")),
        ("blue", "② JV가 필수인 구간", "ADB·JICA·WB 대형 철도·수력",
         "· 철도·도시철도 %d건 %s·평균 %s — 한국계 %s(%d건)<br>· 한국계 비EDCF %d건 중 %d건이 ADB 필리핀 철도<br>· 파트너: %s<br>· 수력발전 한국계 %s(%d/%d)%s" % (
             sd_rail["n"] if sd_rail else 0, usd(sd_rail["usd"]) if sd_rail else "—", usd(sd_rail["avg"]) if sd_rail else "—",
             share(sd_rail["kr"]["n"], sd_rail["n"]) if sd_rail else "—", sd_rail["kr"]["n"] if sd_rail else 0,
             korea["non_edcf"]["n"], adb_kr["n"], "·".join(rail_partners) or "—",
             share(sd_power["kr"]["n"], sd_power["n"]) if sd_power else "—", sd_power["kr"]["n"] if sd_power else 0,
             sd_power["n"] if sd_power else 0, (" — " + dl_hydro_txt) if dl_hydro_txt else "")),
        ("red", "③ 저가 출혈 회피 구간", "현지·중국 우위 · 소액·다건",
         "<br>".join([_sub_line("도로"), _sub_line("상수·정수"), _sub_line("배전"), _sub_line("복합·기타")]).lstrip("· ")),
    ]))

    B.append(("h3", "현실적 실행 제안"))
    edcf_sub_txt = "·".join("%s %d" % (nm, g["n"]) for nm, g in (korea.get("edcf_by_sub") or [])[:4])
    edcf_ctry_txt = "·".join("%s(%d건)" % (nm, ct) for nm, ct in (korea.get("edcf_by_country") or [])[:6])
    gs_edge = None
    for a in korea["non_edcf_rows"]:
        if "Acciona" in (a.get("jv") or "") or "Acciona" in (a.get("co") or ""):
            if gs_edge is None or _uv(a) > _uv(gs_edge):
                gs_edge = a
    edge_txt = ("‘%s’(%s %s, %s)" % (
        _co_label(gs_edge, short_map) if gs_edge else "—", (gs_edge.get("p") or "").split("—")[0].strip()[:42] if gs_edge else "",
        usd(_uv(gs_edge)) if gs_edge else "—", gs_edge.get("y") if gs_edge else "—")) if gs_edge else "DL+Acciona 모델"

    cheap = [sub.get(x) for x in ("도로", "상수·정수", "배전") if sub.get(x)]
    cheap_avgs = [g["avg"] for g in cheap if g["avg"]]
    cheap_hj = [dict(g["nat"]).get("현지·기타", 0) / g["n"] * 100 for g in cheap if g["n"]]
    cheap_cn = [dict(g["nat"]).get("중국", 0) / g["n"] * 100 for g in cheap if g["n"]]

    airport = sub.get("공항")
    thermal = sub.get("화력·복합발전")
    eu_reg = reg.get("유럽")
    latam = reg.get("중남미")
    gs_edcf_countries = " · ".join(
        x for x, _ in gs_ctry.most_common(6) if any(a["c"] == x and a["m"] == "EDCF" for a in gs_rows)) or "—"

    B.append(("olist", [
        "**EDCF 파이프라인은 GS의 ‘홈그라운드’다 — 교량·송전·도로에 집중 배분.** EDCF %d건 중 %s가 주력이고, GS가 이긴 %d건도 %s다. "
        "대상국은 %s 순. EDCF 평균 계약 %s 구간이 GS의 EDCF 실적(평균 ±25%% 구간: %s)과 겹친다." % (
            edcf["n"], edcf_sub_txt, gs["n"], " · ".join("%s %d" % (nm, ct) for nm, ct in gs_sub_cnt.most_common()),
            edcf_ctry_txt, usd(edcf_avg), gs_band_txt),
        "**비EDCF 오픈 경쟁은 ‘단독’이 아니라 ‘JV 트랙’으로만 들어간다.** 오픈 경쟁 4개 재원 %s건 중 한국계는 %d건(%s)에 불과하고, 그중 %d건이 ADB 필리핀 철도다. "
        "철도·도시철도(%d건·평균 %s)는 %s와 사전 컨소시엄이 전제다. EDCF 밖에서 ADB·AIIB·JICA를 노리려면 %s 모델을 GS에 이식하는 것이 가장 빠르다." % (
            f"{open4_n:,}", open4_kr, share(open4_kr, open4_n), adb_kr["n"],
            sd_rail["n"] if sd_rail else 0, usd(sd_rail["avg"]) if sd_rail else "—", "·".join(rail_partners) or "—", edge_txt),
        "**수력발전·송전·변전은 한국계 점유율이 높은 틈새.** 수력발전은 한국계 %s(%d/%d)로 전 세부분야 중 한국계 점유율이 가장 높고, 송전·변전(통합)도 %s(%d/%d)다. "
        "반면 송전 단독(%d건)은 인도계가 %s로 우위이니, ‘수력+송전 연계 패키지’ 또는 EDCF 전력망(%s) 트랙으로 좁히는 편이 낫다." % (
            share(sd_power["kr"]["n"], sd_power["n"]) if sd_power else "—", sd_power["kr"]["n"] if sd_power else 0, sd_power["n"] if sd_power else 0,
            share(sub["송전·변전(통합)"]["kr"]["n"], sub["송전·변전(통합)"]["n"]) if sub.get("송전·변전(통합)") else "—",
            sub["송전·변전(통합)"]["kr"]["n"] if sub.get("송전·변전(통합)") else 0, sub["송전·변전(통합)"]["n"] if sub.get("송전·변전(통합)") else 0,
            sd_songjeon["n"] if sd_songjeon else 0, share(ind_song, sd_songjeon["n"]) if sd_songjeon and sd_songjeon["n"] else "—",
            gs_edcf_countries),
        "**현지·중국이 60~70%%를 쥔 소형 도로·상수·배전은 가격으로 맞붙지 않는다.** 도로·상수·배전은 평균 %s~%s대에서 현지 %.0f~%.0f%%·중국 %.0f~%.0f%%가 가져간다. "
        "GS가 강점을 가진 설계·시공 품질·O&M 패키지, 또는 설비사와의 패키지로만 접근한다. 무리한 저가 투찰은 회피한다." % (
            usd(min(cheap_avgs)) if cheap_avgs else "—", usd(max(cheap_avgs)) if cheap_avgs else "—",
            min(cheap_hj) if cheap_hj else 0, max(cheap_hj) if cheap_hj else 0,
            min(cheap_cn) if cheap_cn else 0, max(cheap_cn) if cheap_cn else 0),
        "**빈틈은 ‘단독 진입’보다 ‘파트너십·설비 패키지’로 모니터링.** %s는 표본 내 한국계 0건이다. "
        "특히 공항(%d건, 중국 %s)·화력(%d건, 평균 %s, 중국 %s)은 단독 입찰보다 설비·EPC 컨소시엄 구도로 검토하고, "
        "유럽(%d건, 한국계 %d건)과 중남미(%s건, 한국계 %s)는 EU·IDB/CABEI 권역형 재원이라 우선순위에서 제외한다." % (
            "·".join(nm for nm, _ in zero_kr_subs if nm != "LNG·가스") or "—",
            airport["n"] if airport else 0, share(dict(airport["nat"]).get("중국", 0), airport["n"]) if airport and airport["n"] else "—",
            thermal["n"] if thermal else 0, usd(thermal["avg"]) if thermal else "—",
            share(dict(thermal["nat"]).get("중국", 0), thermal["n"]) if thermal and thermal["n"] else "—",
            eu_reg["n"] if eu_reg else 0, eu_reg["kr"]["n"] if eu_reg else 0,
            f"{latam['n']:,}" if latam else "0", share(latam["kr"]["n"], latam["n"]) if latam and latam["n"] else "—"),
    ]))

    # ---------------- 7. 표본 한계 ----------------
    B.append(("h2", "7. 표본 한계 및 유의사항"))
    sc = s["meta"].get("source_counts") or {}
    fw_examples = []
    try:
        d = json.load(open(COMPETITORS, encoding="utf-8"))
        fw_rows = [a for a in d["awards"] if a.get("fw")]
        fw_rows = sorted(fw_rows, key=lambda a: -(a.get("u") or 0))
        for a in fw_rows[:2]:
            fw_examples.append("%s %s" % ((a.get("p") or "")[:34], usd(a.get("u") or 0)))
    except Exception:
        pass

    dup_txt = []
    for cb in aud.get("combos", []):
        combo = cb["combo"]
        dtl = cb["details"]
        dup_txt.append("%s %s %s은 통합 1건(%s)과 세부 %d건(%s, 합 %s)이 같은 공사를 이중 계상한다." % (
            combo.get("m"), combo.get("c"), cb["code"], usd(cb["combo_usd"]), len(dtl),
            "·".join("%s %s" % (d_.get("p") and re.search(r"[A-Z]{1,2}-\d{2}", d_.get("p") or "").group(0) or "세부", usd(_uv(d_))) for d_ in dtl[:4]),
            usd(cb["detail_usd"])))
    for up in aud.get("undisclosed_pairs", []):
        dup_txt.append("같은 사업 %s도 통합 표기(미공시)와 세부 1건(%s)이 함께 있다." % (up["code"], usd(up["detail"].get("u") or 0)))

    kol_txt = []
    for kr_row in aud.get("kolonna", []):
        a = kr_row["award"]
        kol_txt.append("%s %s ‘%s’(%s)이 %s(%s)로 매칭돼 있다. 한국계 국적군(n=한국) 집계에는 영향이 없으나, 프로필 업체 순위에서는 %s %d건·%s%s로 보는 편이 정확하다." % (
            a.get("c"), a.get("m"), a.get("co"), usd(_uv(a)), kr_row["company"], kr_row["cid"],
            kr_row["company"], kr_row["n_adj"], usd(kr_row["usd_adj"]), "(전부 EDCF)" if kr_row.get("non_edcf") == 0 else ""))

    B.append(("bullets", [
        "**표본 ≠ 전수**: %s개 재원의 **공개 낙찰 공시만 수집한 표본 %s건**이다. EU (TED) %s건·ADB %s건·AIIB %s건·World Bank %s건·IDB %s건·AfDB %s건 등 재원별 수집 기준이 달라 **전체 시장점유율이 아니다**." % (
            s["meta"]["sources_active"], f"{total:,}", f"{sc.get('EU (TED)', 0):,}", f"{sc.get('ADB', 0):,}", f"{sc.get('AIIB', 0):,}",
            f"{sc.get('World Bank', 0):,}", f"{sc.get('IDB', 0):,}", f"{sc.get('AfDB', 0):,}"),
        "**EU (TED) 다년·프레임워크 총액**: 상위 %d건은 다년 프레임워크·복수 사업 총액(%s 등)이다. fw 표시 %d건 합계 **%s**는 단건 EPC 계약과 직접 비교·합산할 수 없어, 이 보고서의 모든 금액 합계·평균에서 **제외**했다(전체 표시액 %s에는 포함)." % (
            k["fw_n"], " · ".join(fw_examples) or "—", k["fw_n"], usd(k["fw_usd"]), usd(k["usd_all"])),
        "**환율**: USD 금액은 EU (TED)·JICA·EDCF 등 원문 통화를 2026-12 기준 **고정 참고환율**로 환산한 추정치다(예: EUR 1.08·GBP 1.27·JPY 0.0065·KRW 미표기). 실시간 시장환율이 아니며, 금액이 공시되지 않은 %d건은 0으로 집계하고 평균에서는 제외했다." % k["undisclosed"],
        "**JV 양사 계상**: 프로필 매칭은 JV·컨소시엄의 양쪽을 각각 계상하므로 **프로필 멤버십 %s건 > 고유 사례 %s건**이다(2개사 이상 매칭 %d건). 프로필별 건수·금액 순위는 ‘표본 내 등장 횟수’로만 해석해야 한다." % (
            f"{k['matched_memberships']:,}", f"{k['matched_unique']:,}", s.get("multi_match_n", 0)),
        ("**중복 계상(자동 점검)**: " + " ".join(dup_txt) + " 이 원장 집계를 조정하면 한국계는 %d건·%s → **%d건·%s**, 비EDCF는 %d건·%s → **%d건·%s(%s)**다. 서로 다른 재원이 같은 계약을 공동융자로 함께 공시한 쌍도 재원별로 각각 계상돼 있다." % (
            korea["all"]["n"], usd(korea["all"]["usd"]), adj_kr_n, usd(adj_kr_u),
            korea["non_edcf"]["n"], usd(korea["non_edcf"]["usd"]), adj_non_n, usd(adj_non_u),
            share(adj_non_u, korea["non_edcf_total"]["usd"]))) if dup_txt else "**중복 계상(자동 점검)**: 규칙 기준 이중 계상 후보가 발견되지 않았다.",
        "**국적군(n)의 기준**: 낙찰 공시의 낙찰사 표기를 대시보드 규칙으로 묶은 값이다. 리드사 기준이므로 JV·컨소시엄은 리드/표기 순서에 따라 다른 군으로 들어갈 수 있다(예: 롯데+Gülermak은 ‘튀르키예’ 군). 프로필 업체의 국적과 원장 국적군이 다른 경우도 있다(일본 프로필은 ‘미국·호주·일본’ 군).",
        "**부분 수집·해석 주의**: EBRD는 ECEPP 상세 12건+2026년 서명 Works 66건만 확보(2022–2025 미수집), IsDB 12건·BOAD 25건은 전수 원장이 아니다. EDCF는 차관 연계로 한국기업 참여가 구조적으로 우대되므로 MDB 경쟁력과 직접 비교할 수 없다. 세부분야는 키워드 자동분류(정확도 추정 85~90%%)이며 ‘복합·기타’ %d건은 잔여 미분류다. JICA 연도는 일본 회계연도, BOAD 금액은 부가세 별도(HT)다." % (
            sub.get("복합·기타", {}).get("n", 0)),
        ("**프로필 매칭 오탐(자동 점검)**: " + " ".join(kol_txt)) if kol_txt else "**프로필 매칭 오탐(자동 점검)**: 규칙 검사에서 발견되지 않았다.",
        "**데이터 기준**: %s. 대시보드 내장 competitors.json v1.1과 동일하며, 이후 자동 갱신으로 원장이 바뀌면 이 보고서의 수치·문장도 다시 만들어야 한다." % meta_line,
    ]))

    # ---------------- 8. Capability ----------------
    if cap:
        B.extend(build_cap_blocks(cap))

    # ---------------- 부록 ----------------
    B.append(("h2", "부록. 프로필 업체 상위 (USD 환산 기준)"))
    B.append(("p", "이 표는 §8의 재무·역량 등급(A~D)과 **측정 기준이 다르다.** §8이 ‘앞으로도 건강하게 싸울 체력(재무 40 + 잔고 25 + MDB 경험도 15 + 성장동력 20)’을 잰다면, 이 부록은 **검증 낙찰 원장(competitors.json, 프로필 %d개사) 기준 누적 MDB 낙찰 금액(USD 환산)** 상위 12곳을 뽑은 ‘과거 수주 실적표’다. 두 지표를 나란히 봐야 실적 규모와 실제 재무 리스크가 함께 보인다." % k["profiles"]))

    pid_to_cap = {}
    if cap:
        for cc in cap.get("companies") or []:
            for pid in (cc.get("profile_ids") or []):
                pid_to_cap[pid] = cc

    ap_rows_md = []
    ap_rows_html = []
    ap_gcnt = {"A": 0, "B": 0, "C": 0, "D": 0, "미연동": 0}
    ap_b_names, ap_c_risk_names, ap_c_other_names, ap_unlinked_names = [], [], [], []
    def _ap_g_pill(cc):
        if not cc:
            return '<span class="ci-g ci-g-d">미연동</span>'
        g = cc.get("grade") or "D"
        sc = cc.get("score")
        txt = ("%s %.1f" % (g, sc)) if sc is not None else g
        return '<span class="ci-g ci-g-%s">%s</span>' % (g.lower(), esc(txt))

    for i, c in enumerate(s["top_companies_usd"][:12], 1):
        cc = pid_to_cap.get(c.get("id"))
        if cc:
            g = cc.get("grade") or "D"
            ap_gcnt[g] = ap_gcnt.get(g, 0) + 1
            sc = cc.get("score")
            g_md = ("%s %.1f" % (g, sc)) if sc is not None else g
            fh = cc.get("financial_health") or "—"
            if g == "B":
                ap_b_names.append(c["short"])
            elif g == "C":
                if fh in ("주의", "위험"):
                    ap_c_risk_names.append(c["short"])
                else:
                    ap_c_other_names.append(c["short"])
        else:
            ap_gcnt["미연동"] += 1
            ap_unlinked_names.append(c["short"])
            g_md = "미연동"
            fh = "—"
        mdb_txt = " · ".join("%s %d" % (x, y) for x, y in c["mdb"][:2])
        ap_rows_md.append([str(i), c["short"], c["nat"], "%d건" % c["n"], usd(c["usd"]), mdb_txt, g_md, fh])
        fh_cls = "g" if fh in ("우수", "양호") else ("y" if fh == "보통" else ("r" if fh in ("주의", "위험") else "n"))
        ap_rows_html.append([
            esc(str(i)),
            '<span class="ci-cname">%s</span>' % esc(c["short"]),
            esc(c["nat"]),
            esc("%d건" % c["n"]),
            esc(usd(c["usd"])),
            esc(mdb_txt),
            _ap_g_pill(cc),
            '<span class="ci-tl ci-tl-%s"><i class="ci-dot"></i>%s</span>' % (fh_cls, esc(fh)),
        ])

    B.append(("table", {
        "head": ["순위", "업체", "국적", "건수", "USD 환산", "주요 재원", "Capability", "재무건전성"],
        "rows": ap_rows_md,
        "html_rows": ap_rows_html,
        "cols": ["5%", "17%", "9%", "7%", "11%", "21%", "14%", "16%"],
        "num": [3, 4],
        "center": [0, 6, 7],
        "note": "프로필 %d개사 중 누적 MDB 낙찰 금액(USD 환산, 프레임워크 제외) 상위 12곳. JV 양사 계상을 포함하므로 업체별 합계를 더해 전체와 비교할 수 없다. ‘미연동’은 종합상사·개별 자회사 법인명 등 Capability(§8) 재무 비교표에 별도 행이 없는 프로필이다." % k["profiles"],
    }))
    # 고정 포맷 시각화: 분포 막대 + 4분할 결론 카드 (자동 갱신 시 포맷 유지 · 내용만 갱신)
    total_ap = max(1, sum(ap_gcnt.values()))
    bar_segs = []
    for gk, glbl, gcls in [("A", "A", "a"), ("B", "B", "b"), ("C", "C", "c"), ("D", "D", "d"), ("미연동", "미연동", "u")]:
        cnt = ap_gcnt.get(gk, 0)
        if cnt:
            bar_segs.append(
                '<span class="ci-ap-seg ci-ap-seg-%s" style="flex:%d" title="%s %d곳">%s %d</span>'
                % (gcls, cnt, glbl, cnt, glbl, cnt)
            )
    def _ap_card(title, sub, chips, cls):
        chip_html = "".join('<span class="ci-ap-chip">%s</span>' % esc(nm) for nm in chips) if chips else '<span class="ci-ap-empty">해당 없음</span>'
        return (
            '<div class="ci-ap-card ci-ap-%s">'
            '<div class="ci-ap-ch"><strong>%s</strong><span>%d곳</span></div>'
            '<div class="ci-ap-sub">%s</div>'
            '<div class="ci-ap-chips">%s</div>'
            '</div>'
        ) % (cls, esc(title), len(chips), esc(sub), chip_html)

    ap_headline = (
        "상위 %d곳 중 A등급 %d곳 — 절대 체력 1군이 아닌 실적 중심 B·C등급 대형사 주도 구도"
        % (sum(ap_gcnt.values()), ap_gcnt["A"])
        if ap_gcnt["A"] == 0
        else "상위 %d곳 중 A등급 %d곳 · B등급 %d곳 · C등급 %d곳 · 미연동 %d곳 분포"
        % (sum(ap_gcnt.values()), ap_gcnt["A"], ap_gcnt["B"], ap_gcnt["C"], ap_gcnt["미연동"])
    )
    ap_note = (
        "MDB 대형 입찰은 가격·현장 이력 비중이 높아 재무 부담이 있는 대형사도 상위권에 오르며, "
        "재무·잔고 A등급사는 선별 수주·비MDB 비중이 커 최상위권 업체도 적극적으로 입찰에 임하는 경우가 드물다. "
        "따라서 <b>핵심 견제</b>는 정면 경쟁 상대로, <b>재무 주의</b>는 가격 대신 수행 안정성·조달 조건으로 차별화할 상대로 판단된다."
    )
    ap_html = (
        '<div class="ci-ap-viz">'
        '<div class="ci-ap-head"><strong>교차 검증 결론</strong><span>%s</span></div>'
        '<div class="ci-ap-bar">%s</div>'
        '<div class="ci-ap-grid">%s%s%s%s</div>'
        '<div class="ci-ap-foot">%s</div>'
        '</div>'
    ) % (
        esc(ap_headline),
        "".join(bar_segs),
        _ap_card("핵심 견제", "실적 + B등급 (직접 경쟁)", ap_b_names, "b"),
        _ap_card("재무 주의", "C등급 + 주의·위험 (수행 안정성 차별화)", ap_c_risk_names, "r"),
        _ap_card("보완 관찰", "C등급 (잔고·성장 보완 필요)", ap_c_other_names, "y"),
        _ap_card("별도 관리", "단일 EPC 재무 비교표 미연동", ap_unlinked_names, "u"),
        ap_note,
    )
    ap_md_parts = [
        "**교차 검증 결론**: %s" % ap_headline,
        "- **핵심 견제(B등급 %d곳)**: %s" % (len(ap_b_names), " · ".join(ap_b_names) or "없음"),
        "- **재무 주의(C등급+주의·위험 %d곳)**: %s" % (len(ap_c_risk_names), " · ".join(ap_c_risk_names) or "없음"),
        "- **보완 관찰(C등급 %d곳)**: %s" % (len(ap_c_other_names), " · ".join(ap_c_other_names) or "없음"),
        "- **별도 관리(미연동 %d곳)**: %s" % (len(ap_unlinked_names), " · ".join(ap_unlinked_names) or "없음"),
        "> MDB 대형 입찰은 가격·현장 이력 비중이 높아 재무 부담이 있는 대형사도 상위권에 오르며, 재무·잔고 A등급사는 선별 수주·비MDB 비중이 커 최상위권 업체도 적극적으로 입찰에 임하는 경우가 드물다. 따라서 핵심 견제는 정면 경쟁 상대로, 재무 주의는 가격 대신 수행 안정성·조달 조건으로 차별화할 상대로 판단된다.",
    ]
    B.append(("raw_viz", {"html": ap_html, "md": "\n".join(ap_md_parts)}))

    return B, {"meta_line": meta_line, "stamp": s["meta"]["generated_at_kst"], "total": total, "profiles": k["profiles"], "cap_n": (len(cap.get("companies") or []) if cap else 0)}


# =====================================================================
# 렌더링 — Markdown
# =====================================================================
def _md_cell(t):
    return str(t).replace("|", "\\|").replace("\n", " ")


def render_md(blocks, meta):
    out = []
    out.append("# MDB·EDCF 경쟁사 수주 시사점 보고서")
    out.append("")
    out.append("> **검증 낙찰 원장 %s건 · 13개 재원 · 프로필 %d개사** · 데이터 기준 %s KST · 작성 %s KST  " % (
        "{:,}".format(meta.get("total", 0)), meta.get("profiles", 0), meta["stamp"], datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M")))
    out.append("> GS건설 사업개발 관점 · 대시보드 탭 3 `검증 낙찰 사례`의 **📄 수주 시사점 보고서** 인페이지 모달과 동일한 내용입니다. 숫자·문장·§8 Capability 진단은 모두 Python 규칙으로 자동 생성됩니다.")
    out.append("")
    for kind, payload in blocks:
        if kind == "title":
            continue
        if kind == "callout":
            out.append("> " + payload)
            out.append("")
        elif kind == "kpis":
            out.append("| " + " | ".join(x[0] for x in payload) + " |")
            out.append("|" + "---|" * len(payload))
            out.append("| " + " | ".join("**%s** (%s)" % (x[1], x[2]) for x in payload) + " |")
            out.append("")
        elif kind == "h2":
            out.append("---")
            out.append("")
            out.append("## " + payload)
            out.append("")
        elif kind == "h3":
            out.append("### " + payload)
            out.append("")
        elif kind == "p":
            out.append(payload)
            out.append("")
        elif kind == "bullets":
            for b in payload:
                out.append("- " + b)
            out.append("")
        elif kind == "olist":
            for i, b in enumerate(payload, 1):
                out.append("%d. %s" % (i, b))
            out.append("")
        elif kind == "table":
            head = payload["head"]
            out.append("| " + " | ".join(_md_cell(h) for h in head) + " |")
            out.append("|" + "|".join("---:" if i in payload.get("num", []) else "---" for i in range(len(head))) + "|")
            for r in payload["rows"]:
                out.append("| " + " | ".join(_md_cell(c) for c in r) + " |")
            if payload.get("note"):
                out.append("")
                out.append("※ " + payload["note"])
            out.append("")
        elif kind == "raw_viz":
            out.append(payload["md"] + "\n")
        elif kind == "three":
            for cls, title, sub, body in payload:
                out.append("#### %s — %s" % (title, sub))
                for line in body.split("<br>"):
                    out.append("- " + line.lstrip("· ").replace("<b>", "**").replace("</b>", "**").replace("<br>", ""))
                out.append("")
    out.append("---")
    out.append("")
    out.append("*출처: 대시보드 내장 검증 낙찰 원장 `competitors.json` v1.1 (13개 재원 공개 낙찰 공시 %s건 · 프로필 %d개사) · "
               "핵심 경쟁사 Capability `capability.json` (%d개사, analyze_capability.py 규칙 엔진). "
               "원문 링크는 대시보드 경쟁사 현황 탭의 낙찰 사례 표에서 확인할 수 있습니다.*" % (
                   "{:,}".format(meta.get("total", 0)), meta.get("profiles", 0), meta.get("cap_n", 0)))
    out.append("")
    return "\n".join(out)


# =====================================================================
# 렌더링 — HTML (인페이지 모달 본문 조각)
# =====================================================================
def render_html(blocks, meta):
    out = []
    for kind, payload in blocks:
        if kind == "title":
            out.append('<div class="ci-head"><div><h1 id="%s">%s</h1><p class="ci-sub">%s</p></div><span class="brief-tag">%s</span></div>' % (
                payload["id"], esc(payload["h1"]), esc(payload["sub"]), esc(payload["tag"])))
        elif kind == "callout":
            out.append('<div class="ci-callout">%s</div>' % md_to_html(payload))
        elif kind == "kpis":
            out.append('<div class="ci-kpis">' + "".join(
                '<div class="ci-kpi"><div class="k">%s</div><div class="v">%s</div><div class="s">%s</div></div>' % (esc(a), esc(b), esc(c))
                for a, b, c in payload) + "</div>")
        elif kind == "h2":
            out.append('<h2 class="ci-h2">%s</h2>' % esc(payload))
        elif kind == "h3":
            out.append('<h3 class="ci-h3">%s</h3>' % esc(payload))
        elif kind == "p":
            out.append('<p class="ci-p">%s</p>' % md_to_html(payload))
        elif kind == "bullets":
            out.append('<ul class="ci-ul">' + "".join("<li>%s</li>" % md_to_html(b) for b in payload) + "</ul>")
        elif kind == "olist":
            out.append('<ol class="ci-ol">' + "".join("<li>%s</li>" % md_to_html(b) for b in payload) + "</ol>")
        elif kind == "table":
            head = payload["head"]
            num = set(payload.get("num", []))
            ctr = set(payload.get("center", []))
            tcls = ("ci-table " + payload["cls"]) if payload.get("cls") else "ci-table"
            cg = ""
            if payload.get("cols"):
                cg = "<colgroup>" + "".join('<col style="width:%s">' % w for w in payload["cols"]) + "</colgroup>"
            def _align(i):
                return "r" if i in num else ("c" if i in ctr else "")
            th = "".join('<th class="%s">%s</th>' % (_align(i), esc(h).replace("\n", "<br>")) for i, h in enumerate(head))
            trs = []
            hrows = payload.get("html_rows")
            if hrows is not None:
                for r in hrows:
                    tds = "".join('<td class="%s">%s</td>' % (_align(i), c) for i, c in enumerate(r))
                    trs.append("<tr>%s</tr>" % tds)
            else:
                for r in payload["rows"]:
                    tds = "".join('<td class="%s">%s</td>' % (_align(i), md_to_html(c)) for i, c in enumerate(r))
                    trs.append("<tr>%s</tr>" % tds)
            if payload.get("legend"):
                out.append(payload["legend"])
            out.append('<div class="ci-table-wrap"><table class="%s">%s<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (tcls, cg, th, "".join(trs)))
            if payload.get("note"):
                out.append('<div class="ci-note">※ %s</div>' % md_to_html(payload["note"]))
        elif kind == "three":
            out.append('<div class="ci-three">' + "".join(
                '<div class="ci-box ci-%s"><h4>%s</h4><div class="ci-box-sub">%s</div><div class="ci-box-body">%s</div></div>' % (
                    cls, esc(title), esc(sub), body.replace("<br>", "<br>"))
                for cls, title, sub, body in payload) + "</div>")
        elif kind == "raw_viz":
            out.append(payload["html"])
    return "\n".join(out)


def inject_into_template(fragment):
    if not os.path.isfile(TEMPLATE):
        return False
    t = open(TEMPLATE, encoding="utf-8").read()
    if t.count(MARK_START) != 1 or t.count(MARK_END) != 1:
        return False
    pre, rest = t.split(MARK_START, 1)
    _, post = rest.split(MARK_END, 1)
    new = pre + MARK_START + "\n" + fragment + "\n" + MARK_END + post
    if new != t:
        tmp = TEMPLATE + ".tmp"
        open(tmp, "w", encoding="utf-8").write(new)
        os.replace(tmp, TEMPLATE)
    return True


def main():
    s = compute()
    cap = _load_capability()
    blocks, meta = build_blocks(s, cap)
    md = render_md(blocks, meta)
    frag = render_html(blocks, meta)
    os.makedirs(os.path.dirname(MD_OUT), exist_ok=True)
    os.makedirs(os.path.dirname(FRAGMENT), exist_ok=True)
    open(MD_OUT, "w", encoding="utf-8").write(md)
    open(FRAGMENT, "w", encoding="utf-8").write(frag)
    injected = inject_into_template(frag)
    print("[insight] MD   %s (%.1f KB)" % (MD_OUT, os.path.getsize(MD_OUT) / 1024.0))
    print("[insight] HTML %s (%.1f KB)" % (FRAGMENT, os.path.getsize(FRAGMENT) / 1024.0))
    print("[insight] template 주입: %s" % ("OK" if injected else "마커 없음 — patch_v491.py 를 먼저 실행"))
    print("[insight] Capability §8: %s" % ("포함 (%d개사)" % len(cap["companies"]) if cap else "capability.json 없음 — 생략"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
