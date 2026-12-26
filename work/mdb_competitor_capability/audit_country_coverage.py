#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_country_coverage.py — Capability 커버리지 국가 감사 (0개사 / 부족 국가 리포트 · 표준 라이브러리만 사용)

  비교 축
    ① capability_data.json  — 국적(nat)별 경쟁사 Capability 보유 현황
    ② competitors.json      — MDB 낙찰 원장의 사업국(225개 국가 토큰, 다국적·지역 집계 토큰 포함)
    ③ 글로벌 주요 EPC 국가 체크리스트(CHECKLIST — 내장)

  산출
    · 원장 사업국 중 Capability 등재 기업이 0개사인 국가 (낙찰 건수·금액 순)
    · 체크리스트 국가 중 0개사인 국가 (원장 낙찰 유무 포함)
    · 커버리지 요약(원장 국가 커버율 · 체크리스트 커버율)
    --json PATH / --md PATH 로 저장 (기본: country_coverage_report.json / .md)

  사용법
    python3 work/mdb_competitor_capability/audit_country_coverage.py
    python3 work/mdb_competitor_capability/audit_country_coverage.py --json out.json --md out.md --top 20
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(HERE, "capability_data.json")
LEDGER_PATH = os.path.join(HERE, "..", "mdb_standalone_v3", "competitors.json")
FETCH_SCRIPT = os.path.join(HERE, "..", "mdb_standalone_v3", "fetch_mdb_tenders.py")
DEFAULT_JSON = os.path.join(HERE, "country_coverage_report.json")
DEFAULT_MD = os.path.join(HERE, "country_coverage_report.md")

# 원장 영문 국가명 중 fetch_mdb_tenders.norm_country 가 못 잡는 것 보완
EXTRA_ALIASES = {
    "afghanistan": "아프가니스탄", "belarus": "벨라루스", "burundi": "부룬디",
    "cape verde": "카보베르데", "centrafrique": "중앙아프리카공화국",
    "central african republic": "중앙아프리카공화국", "dominica": "도미니카연방",
    "eswatini": "에스와티니", "sao tome and principe": "상투메프린시페",
    "st maarten": "신트마르턴", "st. lucia": "세인트루시아",
    "st. vincent and the grenadines": "세인트빈센트그레나딘", "venezuela": "베네수엘라",
    "west bank and gaza": "팔레스타인", "벵골라데시": "방글라데시",
}
# 국가가 아닌 지역·다국적 집계 토큰
AGGREGATES = {"multi-countries", "multi-regional", "regional", "central asia", "central africa",
              "eastern and southern africa", "southern africa", "western and central africa", "아시아 기타"}
# Capability nat 표기 ↔ 감사 표준 표기
CAP_NAT_ALIAS = {"이태리": "이탈리아", "한국": "대한민국", "타이완": "대만"}

# 글로벌 주요 EPC 국가 체크리스트 (내장 — BD 참고용 자체 목록, 공식 통계 아님)
CHECKLIST = [
    # 아시아·중동
    "대한민국", "일본", "중국", "인도", "튀르키예", "사우디아라비아", "아랍에미리트", "카타르",
    "쿠웨이트", "오만", "바레인", "이스라엘", "인도네시아", "말레이시아", "태국", "베트남",
    "필리핀", "싱가포르", "파키스탄", "방글라데시", "스리랑카", "네팔", "카자흐스탄", "우즈베키스탄",
    "아제르바이잔", "조지아", "아르메니아",
    # 유럽
    "영국", "프랑스", "독일", "이탈리아", "스페인", "포르투갈", "네덜란드", "벨기에", "오스트리아",
    "스위스", "스웨덴", "노르웨이", "덴마크", "핀란드", "아일랜드", "폴란드", "체코", "헝가리",
    "루마니아", "불가리아", "그리스", "세르비아", "크로아티아", "슬로베니아", "슬로바키아",
    "우크라이나", "룩셈부르크", "리투아니아", "라트비아", "에스토니아", "북마케도니아", "알바니아",
    "보스니아헤르체고비나", "키프로스", "몰타", "아이슬란드",
    # 아프리카
    "이집트", "모로코", "알제리", "튀니지", "나이지리아", "가나", "케냐", "에티오피아", "탄자니아",
    "우간다", "르완다", "남아프리카공화국", "앙골라", "모잠비크", "짐바브웨", "잠비아", "봇츠와나",
    "나미비아", "세네갈", "코트디부아르", "카메룬", "콩고민주공화국", "가봉", "마다가스카르",
    "모리셔스", "카보베르데",
    # 아메리카
    "미국", "캐나다", "멕시코", "브라질", "아르헨티나", "칠레", "콜롬비아", "페루", "에콰도르",
    "볼리비아", "파라과이", "우루과이", "베네수엘라", "파나마", "코스타리카", "과테말라",
    "도미니카공화국", "온두라스", "엘살바도르", "니카라과", "자메이카", "트리니다드토바고",
    # 오세아니아
    "호주", "뉴질랜드", "파푸아뉴기니", "피지",
]


def _load_norm():
    """fetch_mdb_tenders.norm_country 재사용 (없으면 최소 폴백)."""
    try:
        spec = importlib.util.spec_from_file_location("fetch_mdb_tenders", FETCH_SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.norm_country
    except Exception:
        def _fallback(v):
            return (v or "").strip()
        return _fallback


def canon_country(raw, norm_country):
    s = (raw or "").strip()
    if not s:
        return ""
    k = norm_country(s)
    k = EXTRA_ALIASES.get(k.lower(), k)
    k = CAP_NAT_ALIAS.get(k, k)
    return k


def _now_kst():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def build_report(data_path=DATA_PATH, ledger_path=LEDGER_PATH):
    norm_country = _load_norm()
    data = json.load(open(data_path, encoding="utf-8"))
    ledger = json.load(open(ledger_path, encoding="utf-8"))

    # --- capability by nat
    cap_by_nat = {}
    for c in data.get("companies") or []:
        nat = canon_country(c.get("nat"), norm_country)
        if not nat:
            continue
        slot = cap_by_nat.setdefault(nat, {"nat": nat, "companies": [], "grades": {}})
        slot["companies"].append(c.get("name_ko") or c.get("id"))

    # --- ledger by country
    led_by_country = {}
    agg_tokens = {}
    raw_tokens = set()
    for a in ledger.get("awards") or []:
        raw = (a.get("c") or "").strip()
        if not raw:
            continue
        raw_tokens.add(raw)
        if raw.lower() in AGGREGATES:
            s = agg_tokens.setdefault(raw, {"token": raw, "awards": 0, "usd_b": 0.0})
            s["awards"] += 1
            s["usd_b"] += (a.get("u") or 0) / 1e9
            continue
        k = canon_country(raw, norm_country)
        slot = led_by_country.setdefault(k, {"country": k, "awards": 0, "usd_b": 0.0, "raw": set()})
        slot["awards"] += 1
        slot["usd_b"] += (a.get("u") or 0) / 1e9
        slot["raw"].add(raw)
    for s in led_by_country.values():
        s["raw"] = sorted(s["raw"])

    checklist = [canon_country(x, norm_country) for x in CHECKLIST]

    zero_company = []
    for k, s in led_by_country.items():
        if k in cap_by_nat:
            continue
        zero_company.append({
            "country": k, "awards": s["awards"], "usd_b": round(s["usd_b"], 3),
            "in_checklist": k in checklist,
        })
    zero_company.sort(key=lambda x: (-x["awards"], -x["usd_b"], x["country"]))

    checklist_gaps = []
    for k in checklist:
        if k in cap_by_nat:
            continue
        ls = led_by_country.get(k)
        checklist_gaps.append({
            "country": k,
            "in_ledger": ls is not None,
            "awards": ls["awards"] if ls else 0,
            "usd_b": round(ls["usd_b"], 3) if ls else 0.0,
        })
    checklist_gaps.sort(key=lambda x: (not x["in_ledger"], -x["awards"], x["country"]))

    ledger_countries = set(led_by_country)
    cap_countries = set(cap_by_nat)
    covered = ledger_countries & cap_countries
    checklist_covered = [k for k in checklist if k in cap_by_nat]

    report = {
        "meta": {
            "generated_at_utc": _now_kst(),
            "title": "Capability 커버리지 국가 감사 (원장 사업국 · 글로벌 주요 EPC 체크리스트)",
            "inputs": {"capability_data": os.path.basename(data_path), "ledger": os.path.basename(ledger_path)},
            "note": "competitors.json 의 국가 토큰은 발주/사업국(차관 수혜국) 기준, capability_data 의 nat 는 기업 국적(본국) 기준. 두 축이 같은 개념이 아님을 전제로 커버리지 점검용으로만 사용.",
        },
        "summary": {
            "capability_companies": len(data.get("companies") or []),
            "capability_countries": len(cap_countries),
            "ledger_raw_country_tokens": len(raw_tokens),
            "ledger_countries": len(ledger_countries),
            "ledger_aggregate_tokens": len(agg_tokens),
            "ledger_countries_with_capability": len(covered),
            "ledger_countries_zero_capability": len(zero_company),
            "ledger_coverage_pct": round(len(covered) / len(ledger_countries) * 100.0, 1) if ledger_countries else None,
            "checklist_countries": len(checklist),
            "checklist_with_capability": len(checklist_covered),
            "checklist_zero_capability": len(checklist_gaps),
            "checklist_zero_with_ledger_awards": sum(1 for g in checklist_gaps if g["in_ledger"] and g["awards"] > 0),
        },
        "aggregate_tokens": sorted(agg_tokens.values(), key=lambda x: -x["awards"]),
        "capability_by_country": sorted(
            [{"country": k, "n": len(v["companies"]), "companies": v["companies"][:8]} for k, v in cap_by_nat.items()],
            key=lambda x: (-x["n"], x["country"])),
        "zero_company_countries": zero_company,
        "checklist_gaps": checklist_gaps,
        "checklist_covered": checklist_covered,
        "ledger_countries_without_capability_top": zero_company[:25],
    }
    return report


def to_markdown(rep):
    s = rep["summary"]
    L = []
    L.append("# Capability 커버리지 국가 감사")
    L.append("")
    L.append("- 생성: %s · 입력: `%s` + `%s`" % (rep["meta"]["generated_at_utc"], rep["meta"]["inputs"]["capability_data"], rep["meta"]["inputs"]["ledger"]))
    L.append("- ⚠ 원장 국가는 **발주·사업국(차관 수혜국)**, Capability `nat` 는 **기업 국적(본국)** 기준 — 같은 개념이 아닌 커버리지 점검용.")
    L.append("")
    L.append("## 요약")
    L.append("")
    L.append("| 지표 | 값 |")
    L.append("|---|---:|")
    L.append("| Capability 기업 수 | %d |" % s["capability_companies"])
    L.append("| Capability 보유 국가 수 | %d |" % s["capability_countries"])
    L.append("| 원장 국가 토큰(원시) | %d |" % s["ledger_raw_country_tokens"])
    L.append("| 원장 국가(지역·다국적 집계 %d개 제외) | %d |" % (s["ledger_aggregate_tokens"], s["ledger_countries"]))
    L.append("| 원장 국가 중 Capability 보유 | %d (%.1f%%) |" % (s["ledger_countries_with_capability"], s["ledger_coverage_pct"] or 0))
    L.append("| 원장 국가 중 **0개사** | %d |" % s["ledger_countries_zero_capability"])
    L.append("| 체크리스트 국가 | %d |" % s["checklist_countries"])
    L.append("| 체크리스트 중 0개사 | %d (그중 원장 낙찰 있는 국가 %d) |" % (s["checklist_zero_capability"], s["checklist_zero_with_ledger_awards"]))
    L.append("")
    L.append("## 원장 국가 중 Capability 0개사 (낙찰 건수 순)")
    L.append("")
    L.append("| # | 국가 | 원장 낙찰 건수 | 낙찰액($B) | 체크리스트 포함 |")
    L.append("|---:|---|---:|---:|---|")
    for i, z in enumerate(rep["zero_company_countries"], 1):
        L.append("| %d | %s | %d | %.3f | %s |" % (i, z["country"], z["awards"], z["usd_b"], "예" if z["in_checklist"] else "—"))
    L.append("")
    L.append("## 글로벌 주요 EPC 체크리스트 — 0개사 국가")
    L.append("")
    L.append("| 국가 | 원장 낙찰 | 원장 낙찰 건수 | 낙찰액($B) |")
    L.append("|---|---:|---:|---:|")
    for g in rep["checklist_gaps"]:
        L.append("| %s | %s | %d | %.3f |" % (g["country"], "예" if g["in_ledger"] else "—", g["awards"], g["usd_b"]))
    L.append("")
    L.append("## 원장 지역·다국적 집계 토큰 (국가 아님)")
    L.append("")
    L.append("| 토큰 | 낙찰 건수 | 낙찰액($B) |")
    L.append("|---|---:|---:|")
    for a in rep["aggregate_tokens"]:
        L.append("| %s | %d | %.3f |" % (a["token"], a["awards"], a["usd_b"]))
    L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Capability 커버리지 국가 감사 (0개사 리포트)")
    ap.add_argument("--data", default=DATA_PATH)
    ap.add_argument("--ledger", default=LEDGER_PATH)
    ap.add_argument("--json", dest="json_out", nargs="?", const=DEFAULT_JSON, default=DEFAULT_JSON)
    ap.add_argument("--md", dest="md_out", nargs="?", const=DEFAULT_MD, default=DEFAULT_MD)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    rep = build_report(a.data, a.ledger)
    s = rep["summary"]
    if not a.quiet:
        print("=" * 86)
        print("[audit_country_coverage] Capability %d개사 · %d개국 / 원장 국가 토큰 %d(집계 %d 제외 → %d개국)"
              % (s["capability_companies"], s["capability_countries"], s["ledger_raw_country_tokens"],
                 s["ledger_aggregate_tokens"], s["ledger_countries"]))
        print("  원장 국가 커버리지: %d/%d (%.1f%%) · 0개사 국가 %d개"
              % (s["ledger_countries_with_capability"], s["ledger_countries"], s["ledger_coverage_pct"] or 0,
                 s["ledger_countries_zero_capability"]))
        print("  체크리스트 %d개국 중 0개사 %d개국 (원장 낙찰 있는 국가 %d)"
              % (s["checklist_countries"], s["checklist_zero_capability"], s["checklist_zero_with_ledger_awards"]))
        print("-" * 86)
        print("  원장 국가 중 0개사 Top %d:" % a.top)
        for z in rep["zero_company_countries"][:a.top]:
            print("    %-16s 낙찰 %3d건 · $%.3fB%s" % (z["country"], z["awards"], z["usd_b"],
                                                   "  [체크리스트]" if z["in_checklist"] else ""))
        print("=" * 86)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fp:
            json.dump(rep, fp, ensure_ascii=False, indent=2)
        if not a.quiet:
            print("[coverage] JSON: %s" % a.json_out)
    if a.md_out:
        with open(a.md_out, "w", encoding="utf-8") as fp:
            fp.write(to_markdown(rep))
        if not a.quiet:
            print("[coverage] MD: %s" % a.md_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
