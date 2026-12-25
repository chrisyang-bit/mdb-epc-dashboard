#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MDB 경쟁사 수주 시사점 보고서 — 통계 산출 모듈
================================================================
work/mdb_standalone_v3/competitors.json (검증 낙찰 사례 3,383건 · 13개 재원 · 프로필 95개사)만 읽어
보고서용 수치를 계산한다. 추정·임의 보정 없음.

금액 원칙
  · a['u'] = USD 환산 공시액(2026-12 기준 고정 참고환율 추정치). 미공시(null)는 0으로 집계.
  · a['fw'] = EU (TED) 다년·프레임워크 총액 배지 6건 → 기본 금액 합계·평균에서 제외(별도 표기).
    (fw 6건은 단건 EPC 계약과 비교·합산할 수 없음)
"""
from __future__ import annotations

import collections
import json
import os
import re
import statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))
WS_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))   # v6.3: GitHub Actions(저장소 루트) 폴백

def _root_fallback(path):
    """v6.3: HERE/<f> 가 없으면 저장소 루트(HERE.parent.parent)/<f> 사용."""
    if path and not os.path.isfile(path):
        alt = os.path.join(WS_ROOT, os.path.basename(path))
        if os.path.isfile(alt):
            return alt
    return path

COMPETITORS = _root_fallback(os.path.join(HERE, "competitors.json"))
DATA_JSON = _root_fallback(os.path.join(HERE, "data.json"))

NAT_ORDER = ["중국", "인도", "한국", "유럽", "튀르키예", "중동·MENA", "미국·호주·일본", "현지·기타"]
NAT_LABEL = {"미국·호주·일본": "미국·호주·일본"}
MDB_ORDER = ["World Bank", "ADB", "AIIB", "EBRD", "AfDB", "IDB", "EU (TED)", "JICA", "EDCF", "EIB", "CABEI", "BOAD", "IsDB"]
# 재원 성격 분류(보고서 분석용): 오픈 경쟁형 vs 권역·자국 연계형
MDB_KIND = {
    "World Bank": "오픈 경쟁", "ADB": "오픈 경쟁", "AIIB": "오픈 경쟁", "EBRD": "오픈 경쟁",
    "AfDB": "권역형(아프리카)", "IDB": "권역형(중남미)", "CABEI": "권역형(중미)", "BOAD": "권역형(서아프리카)",
    "JICA": "자국 연계(STEP)", "EDCF": "자국 연계(차관)", "EIB": "권역형(EU)", "EU (TED)": "권역형(EU)", "IsDB": "권역형(이슬람권)",
}


def f_usd(v):
    """USD 금액을 보고서 표기용으로. v 단위: USD."""
    if v is None:
        return "—"
    if v >= 1e9:
        return "$%.2fB" % (v / 1e9)
    if v >= 1e6:
        return "$%.1fM" % (v / 1e6)
    if v >= 1e3:
        return "$%.0fK" % (v / 1e3)
    return "$%d" % round(v)


def pct(n, d):
    return (100.0 * n / d) if d else 0.0


def _agg(rows):
    """award 리스트 → 건수·금액(제외 fw)·공시 건수·평균·중앙값."""
    n = len(rows)
    u = sum((a.get("u") or 0) for a in rows if not a.get("fw"))
    disclosed = [a["u"] for a in rows if a.get("u") is not None and not a.get("fw")]
    avg = (u / len(disclosed)) if disclosed else 0
    med = st.median(disclosed) if disclosed else 0
    return {"n": n, "usd": u, "disclosed": len(disclosed), "avg": avg, "med": med}


def _audit(awards, usd, by_id):
    """규칙 기반 원장 점검 (v5.0 — v4.9.1 보고서의 수작업 발견 사항을 자동 검출로 전환).

    1) ‘콤보 코드’ 행(예: S-04/05/06)과 그 세부 코드(S-04·S-05·S-06) 행이 같은 재원·국가에 함께 있으면
       ‘통합·세부 이중 계상’ 후보로 잡는다.
    2) 같은 재원·국가에서 코드 토큰(예: S-07)을 공유하는 두 행 중 한쪽만 금액 미공시(None)이면
       ‘통합 표기(미공시) + 세부 공시’ 후보로 잡는다.
    """
    tok_re = re.compile(r"\b([A-Z]{1,2}-\d{2}(?:/\d{2})*)\b")
    combos = []
    for i, a in enumerate(awards):
        p = a.get("p") or ""
        for mm in tok_re.finditer(p):
            code = mm.group(1)
            if "/" not in code:
                continue
            parts = code.split("/")
            prefix = parts[0].split("-")[0]
            codes = [parts[0]] + [prefix + "-" + x for x in parts[1:]]
            details = []
            for j, b in enumerate(awards):
                if j == i or b["m"] != a["m"] or b["c"] != a["c"]:
                    continue
                bp = b.get("p") or ""
                if code in bp:
                    continue
                if any(re.search(r"(?<![A-Z0-9-])" + re.escape(cd) + r"(?![0-9])", bp) for cd in codes):
                    details.append(b)
            if details:
                combos.append({"code": code, "combo": a, "details": details,
                               "combo_usd": usd(a), "detail_usd": sum(usd(b) for b in details)})
    undisc = []
    for i, a in enumerate(awards):
        if a.get("u") is not None:
            continue
        p = a.get("p") or ""
        for mm in tok_re.finditer(p):
            code = mm.group(1)
            if "/" in code:
                continue
            for j, b in enumerate(awards):
                if j == i or b.get("u") is None:
                    continue
                if b["m"] != a["m"] or b["c"] != a["c"]:
                    continue
                bp = b.get("p") or ""
                if re.search(r"(?<![A-Z0-9-])" + re.escape(code) + r"(?![0-9/])", bp):
                    undisc.append({"code": code, "combo": a, "detail": b})
    kol = [a for a in awards if "KOLONNA" in (a.get("co") or "").upper()]
    kol_rows = []
    for a in kol:
        for cid in [c for c in str(a.get("cid") or "").split("|") if c]:
            c = by_id.get(cid)
            if not c:
                continue
            rs = [x for x in awards if cid in str(x.get("cid") or "").split("|")]
            kol_rows.append({"award": a, "cid": cid, "company": c["short"],
                             "n_all": len(rs), "usd_all": sum(usd(x) for x in rs),
                             "n_adj": len(rs) - 1, "usd_adj": sum(usd(x) for x in rs) - usd(a),
                             "non_edcf": sum(1 for x in rs if x["m"] != "EDCF")})
    return {"combos": combos, "undisclosed_pairs": undisc, "kolonna": kol_rows}


def compute():
    d = json.load(open(COMPETITORS, encoding="utf-8"))
    awards = d["awards"]
    companies = d["companies"]
    by_id = {c["id"]: c for c in companies}
    meta = d.get("meta") or {}

    def usd(a):
        if a.get("u") is None or a.get("fw"):
            return 0.0
        return float(a["u"])

    total = len(awards)
    usd_all = sum(float(a.get("u") or 0) for a in awards)
    usd_ex = sum(usd(a) for a in awards)
    fw_rows = [a for a in awards if a.get("fw")]
    undisclosed = sum(1 for a in awards if a.get("u") is None)
    countries = sorted(set(a["c"] for a in awards if a.get("c")))
    years = sorted(a["y"] for a in awards if a.get("y"))
    cids = collections.Counter()
    for a in awards:
        for cid in str(a.get("cid") or "").split("|"):
            if cid:
                cids[cid] += 1
    memberships = sum(cids.values())
    unique_profiled = sum(1 for a in awards if a.get("cid"))

    out = {
        "meta": {
            "generated_at_kst": meta.get("generated_at_kst", ""),
            "total_awards": total, "profile_count": len(companies),
            "source_counts": meta.get("source_counts") or {},
            "sources_active": meta.get("sources_active", 13),
            "matched_memberships": memberships, "matched_unique": unique_profiled,
        },
        "kpi": {
            "total": total, "usd_all": usd_all, "usd_ex": usd_ex, "fw_n": len(fw_rows),
            "fw_usd": usd_all - usd_ex, "undisclosed": undisclosed,
            "countries": len(countries), "year_min": years[0], "year_max": years[-1],
            "profiles": len(companies), "matched_unique": unique_profiled,
            "matched_memberships": memberships,
        },
        "nat": {}, "mdb": {}, "region": {}, "group": {}, "sub": {}, "year": {},
    }

    # ---- 국적군(n) ----
    for n in NAT_ORDER:
        rows = [a for a in awards if a["n"] == n]
        g = _agg(rows)
        g["mdb"] = collections.Counter(a["m"] for a in rows).most_common()
        g["mdbs"] = sorted([(m, len(rs)) for m, rs in collections.defaultdict(list, {}).items()])  # placeholder
        md = collections.defaultdict(list)
        for a in rows:
            md[a["m"]].append(a)
        g["mdb_agg"] = {m: _agg(rs) for m, rs in md.items()}
        g["sub"] = collections.Counter(a["s"] for a in rows).most_common()
        g["region"] = collections.Counter(a["r"] for a in rows).most_common()
        g["country"] = collections.Counter(a["c"] for a in rows).most_common()
        g["year"] = collections.Counter(a["y"] for a in rows).most_common()
        out["nat"][n] = g

    # ---- 재원(m) ----
    mdb_dd = collections.defaultdict(list)
    for a in awards:
        mdb_dd[a["m"]].append(a)
    for m in MDB_ORDER:
        rows = mdb_dd.get(m, [])
        g = _agg(rows)
        g["kind"] = MDB_KIND.get(m, "")
        g["nat"] = collections.Counter(a["n"] for a in rows).most_common()
        g["sub"] = collections.Counter(a["s"] for a in rows).most_common()
        g["region"] = collections.Counter(a["r"] for a in rows).most_common()
        g["country"] = collections.Counter(a["c"] for a in rows).most_common()
        g["fw_n"] = sum(1 for a in rows if a.get("fw"))
        g["usd_all"] = sum(float(a.get("u") or 0) for a in rows)
        g["kr"] = _agg([a for a in rows if a["n"] == "한국"])
        out["mdb"][m] = g

    # ---- 권역(r) ----
    reg_dd = collections.defaultdict(list)
    for a in awards:
        reg_dd[a["r"]].append(a)
    for r, rows in sorted(reg_dd.items(), key=lambda kv: -len(kv[1])):
        g = _agg(rows)
        g["nat"] = collections.Counter(a["n"] for a in rows).most_common()
        g["mdb"] = collections.Counter(a["m"] for a in rows).most_common()
        g["sub"] = collections.Counter(a["s"] for a in rows).most_common()
        g["kr"] = _agg([a for a in rows if a["n"] == "한국"])
        out["region"][r] = g

    # ---- 대분류(g) ----
    for grp in collections.Counter(a["g"] for a in awards):
        rows = [a for a in awards if a["g"] == grp]
        g = _agg(rows)
        g["nat"] = collections.Counter(a["n"] for a in rows).most_common()
        out["group"][grp] = g

    # ---- 세부분야(s) ----
    sub_dd = collections.defaultdict(list)
    for a in awards:
        sub_dd[a["s"]].append(a)
    for s, rows in sorted(sub_dd.items(), key=lambda kv: -len(kv[1])):
        g = _agg(rows)
        g["nat"] = collections.Counter(a["n"] for a in rows).most_common()
        g["mdb"] = collections.Counter(a["m"] for a in rows).most_common()
        g["grp"] = rows[0]["g"]
        g["kr"] = _agg([a for a in rows if a["n"] == "한국"])
        # 프로필 업체 리더(건수)
        cc = collections.Counter()
        for a in rows:
            for cid in str(a.get("cid") or "").split("|"):
                if cid and cid in by_id:
                    cc[cid] += 1
        g["leaders"] = [by_id[cid]["short"] for cid, _ in cc.most_common(3)]
        out["sub"][s] = g

    # ---- 연도 ----
    for y in sorted(set(a["y"] for a in awards)):
        rows = [a for a in awards if a["y"] == y]
        out["year"][y] = {"n": len(rows), "usd": sum(usd(a) for a in rows)}

    # ---- 프로필 업체 순위 ----
    comp_rows = {}
    for c in companies:
        rs = [a for a in awards if c["id"] in str(a.get("cid") or "").split("|")]
        if not rs:
            continue
        comp_rows[c["id"]] = {
            "id": c["id"], "short": c["short"], "name": c["name"], "nat": c["nat"], "grp": c["grp"],
            "n": len(rs), "usd": sum(usd(a) for a in rs),
            "mdb": collections.Counter(a["m"] for a in rs).most_common(),
            "sub": collections.Counter(a["s"] for a in rs).most_common(),
            "country": collections.Counter(a["c"] for a in rs).most_common(),
            "years": sorted(set(a["y"] for a in rs if a["y"])),
        }
    out["companies"] = comp_rows
    out["top_companies_usd"] = sorted(comp_rows.values(), key=lambda x: (-x["usd"], -x["n"]))[:15]
    out["top_companies_n"] = sorted(comp_rows.values(), key=lambda x: (-x["n"], -x["usd"]))[:15]
    out["korean_companies"] = sorted([v for v in comp_rows.values() if v["nat"] == "한국"], key=lambda x: (-x["n"], -x["usd"]))

    # ---- 한국계 심층 ----
    kr = [a for a in awards if a["n"] == "한국"]
    kr_edcf = [a for a in kr if a["m"] == "EDCF"]
    kr_non = [a for a in kr if a["m"] != "EDCF"]
    non_edcf_total = [a for a in awards if a["m"] != "EDCF"]
    gs = [a for a in awards if "c41" in str(a.get("cid") or "").split("|")]
    jv_kr = [a for a in kr if a.get("jv") and a.get("jv") != "-"]

    out["korea"] = {
        "all": _agg(kr),
        "edcf": _agg(kr_edcf),
        "non_edcf": _agg(kr_non),
        "non_edcf_total": _agg(non_edcf_total),
        "jv_n": len(jv_kr),
        "jv_edcf": sum(1 for a in jv_kr if a["m"] == "EDCF"),
        "jv_non": sum(1 for a in jv_kr if a["m"] != "EDCF"),
        "by_mdb": {m: _agg([a for a in kr if a["m"] == m]) for m in MDB_ORDER if any(a["m"] == m for a in kr)},
        "by_sub": sorted([(s, _agg([a for a in kr if a["s"] == s])) for s in set(a["s"] for a in kr)], key=lambda kv: -kv[1]["n"]),
        "by_region": sorted([(r, _agg([a for a in kr if a["r"] == r])) for r in set(a["r"] for a in kr)], key=lambda kv: -kv[1]["n"]),
        "by_country": collections.Counter(a["c"] for a in kr).most_common(),
        "by_year": sorted(collections.Counter(a["y"] for a in kr).items()),
        "non_edcf_rows": kr_non,
        "gs": _agg(gs),
        "gs_rows": gs,
    }

    out["fw_rows"] = fw_rows

    # ---- v5.0: 프로필 매칭(국적군별) / 국적별 프로필 업체 집계 ----
    def _prof_match(rows):
        ids = set()
        n = 0
        u = 0.0
        for a in rows:
            cs = [c for c in str(a.get("cid") or "").split("|") if c]
            if cs:
                n += 1
                u += usd(a)
                for c in cs:
                    if c in by_id:
                        ids.add(c)
        return {"n": n, "usd": u, "companies": len(ids)}

    for n in NAT_ORDER:
        rows = [a for a in awards if a["n"] == n]
        out["nat"][n]["prof"] = _prof_match(rows)

    nat_prof = {}
    for pn in sorted(set(c["nat"] for c in companies)):
        ids = set(c["id"] for c in companies if c["nat"] == pn)
        rows = [a for a in awards if any(cid in ids for cid in str(a.get("cid") or "").split("|") if cid)]
        nat_prof[pn] = {"companies": len(ids), "n": len(rows), "usd": sum(usd(a) for a in rows),
                        "mdb": collections.Counter(a["m"] for a in rows).most_common()}
    out["nat_profile_companies"] = nat_prof

    # ---- v5.0: 한국 프로필 매칭 심층 ----
    kr_prof_ids = set(c["id"] for c in companies if c.get("nat") == "한국")

    def _has_kr_prof(a):
        return any(cid in kr_prof_ids for cid in str(a.get("cid") or "").split("|") if cid)

    kr_prof_rows = [a for a in kr if _has_kr_prof(a)]
    kr_unmatched = [a for a in kr if not _has_kr_prof(a)]
    out["korea"]["prof_kr"] = {"n": len(kr_prof_rows), "usd": sum(usd(a) for a in kr_prof_rows), "companies": len(kr_prof_ids)}
    out["korea"]["unmatched_kr"] = {"n": len(kr_unmatched), "usd": sum(usd(a) for a in kr_unmatched),
                                    "top_co": collections.Counter(a["co"] for a in kr_unmatched).most_common(8)}
    out["korea"]["outside_prof_kr"] = [a for a in awards if a["n"] != "한국" and _has_kr_prof(a)]
    out["korea"]["edcf_by_sub"] = sorted([(s2, _agg([a for a in kr_edcf if a["s"] == s2])) for s2 in set(a["s"] for a in kr_edcf)], key=lambda kv: -kv[1]["n"])
    out["korea"]["edcf_by_country"] = collections.Counter(a["c"] for a in kr_edcf).most_common()
    out["korea"]["non_edcf_by_mdb"] = collections.Counter(a["m"] for a in kr_non).most_common()
    out["korea"]["jv_top"] = sorted(jv_kr, key=lambda a: (-(a.get("u") or 0), -len(a.get("co") or "")))[:10]
    out["korea"]["edcf_rows"] = kr_edcf
    out["audit"] = _audit(awards, usd, by_id)
    out["multi_match_n"] = sum(1 for a in awards if len([c for c in str(a.get("cid") or "").split("|") if c]) >= 2)
    return out


if __name__ == "__main__":
    s = compute()
    print(json.dumps(s["kpi"], ensure_ascii=False, indent=1))
    print("KR", s["korea"]["all"], "\nEDCF", s["korea"]["edcf"], "\nNON", s["korea"]["non_edcf"], "\nNON TOTAL", s["korea"]["non_edcf_total"])
    print("JV", s["korea"]["jv_n"], s["korea"]["jv_edcf"], s["korea"]["jv_non"])
    print("GS", s["korea"]["gs"])
