#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
merge_research_batch.py — 독립 조사 배치(research_*.json)를 capability_data.json 에 병합 (표준 라이브러리만 사용)

  하는 일
    1) 배치 파일에서 `upgrade_eligible: true` 기업만 추출
       (배치에 upgrade_eligible 키가 없으면 meta.counts.new_upgrade_eligible_ids /
        meta.counts.upgrade_eligible_ids 를 사용)
    2) id · 사명 중복 검사 (기존 메인 · 배치 내부)
    3) 3대 감사재무 필수 검증 — revenue · operating_margin(영업이익) · debt_to_equity
    4) 기존 아카이브(checked_excluded_archive.json)에 같은 id 가 있으면 자동 제거(복원)
    5) 신규 통화 환율(fx_rates_per_usd) 자동 병합 (배치 meta/fx 스냅샷에서 추출)
    6) meta.fx_rates_per_usd 동기화 + meta 기록(v70_*)
    7) 병합 통계 출력 (배치별 · 중복 · 3대재무 미달 · 환율 추가)

  배치 스키마 유연 대응
    · v6.6 (research_north_africa_v66) : local_b · debt_to_equity_pct_reported · upgrade_eligible
    · v6.7 (research_ssa_oil_v67)      : upgrade_eligible 없음 → meta.counts.new_upgrade_eligible_ids
    · v6.8 (research_gap12_v68)        : debt_to_equity_pct_reported 없음 → local 값으로 산출 · fx.new_currencies_per_usd
    · v6.9 (research_tr_bond_v69)      : local_b · upgrade_eligible
    · v6.9b(research_cn_archive_v69b)  : name_ko=영문 · name_zh 있음 · enr_source_url 없음 → 기본 ENR URL 보완

  사용법
    python3 work/mdb_competitor_capability/merge_research_batch.py --input research_gap12_v68.json --dry-run
    python3 work/mdb_competitor_capability/merge_research_batch.py \
        --input research_north_africa_v66.json research_ssa_oil_v67.json research_gap12_v68.json \
                research_tr_bond_v69.json research_cn_archive_v69b.json \
        --apply --tag v7.0 --backup-tag before_v70
    옵션: --data PATH · --archive PATH · --fx-only(환율만) · --json OUT · --no-backup
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(HERE, "capability_data.json")
ARCHIVE_PATH = os.path.join(HERE, "checked_excluded_archive.json")

# ENR 2026 Top 250 International Contractors 공개 목록 (enr_source_url 기본값 — v6.5.1 복원 4개사와 동일)
ENR_SRC_DEFAULT = "https://www.enr.com/toplists/2026-Top-250-International-Contractors-Preview"
ENR_YEAR_DEFAULT = 2026

NG_ORDER = ["한국", "일본", "중국", "튀르키예", "유럽", "CIS", "중동(MENA)", "아프리카",
            "동서남아시아", "북미", "중남미", "오세아니아"]

LOCAL_B_KEYS = ("revenue", "operating_income", "net_income", "total_liabilities", "total_equity", "backlog")


def _now_kst() -> str:
    # 시스템이 UTC 여도 KST(+9) 표기
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M:%S")


def _norm_name(s: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", (s or "").lower())


def _has_hangul(s: str) -> bool:
    return bool(re.search(r"[가-힣]", s or ""))


def _has_cjk(s: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", s or ""))


def zh_short_name(zh: str) -> str:
    """중문 사명에서 간결 표시명 추출 — '上海建工集团股份有限公司' → '上海建工'."""
    if not zh:
        return ""
    s = zh.strip()
    s = re.sub(r"[（(].*?[)）]", "", s)
    for cut in ("集团", "股份", "控股", "有限"):
        i = s.find(cut)
        if i >= 2:
            s = s[:i]
            break
    return s.strip()


def load_json(path):
    with open(path, encoding="utf-8") as fp:
        return json.load(fp)


def _numeric(d):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                out[str(k).upper()] = float(v)
    return out


def extract_fx(batch):
    """배치 파일에서 신규 환율 후보를 추출 (스키마별 위치가 다름)."""
    out = {}
    meta = batch.get("meta") or {}
    out.update(_numeric(meta.get("fx_rates_per_usd_added")))
    out.update(_numeric(meta.get("fx_added")))
    snap = meta.get("fx_snapshot") or {}
    out.update(_numeric(snap.get("new_currencies_per_usd")))
    fx = batch.get("fx") or {}
    out.update(_numeric(fx.get("new_currencies_per_usd")))
    out.update(_numeric((fx.get("snapshot") or {})))
    return out


def eligible_ids(batch):
    """배치에서 upgrade_eligible: true 인 id 집합. 반환: (ids, mode)."""
    companies = batch.get("companies") or []
    has_flag = any("upgrade_eligible" in c for c in companies)
    if has_flag:
        return {c["id"] for c in companies if c.get("upgrade_eligible") is True}, "record.upgrade_eligible"
    counts = (batch.get("meta") or {}).get("counts") or {}
    for key in ("new_upgrade_eligible_ids", "upgrade_eligible_ids"):
        ids = counts.get(key)
        if isinstance(ids, list) and ids:
            return set(ids), "meta.counts.%s" % key
    # upgrade_eligible 가 아예 없고 counts.upgrade_eligible == len(companies) → 전원
    n = counts.get("upgrade_eligible")
    if isinstance(n, int) and n == len(companies) and n > 0:
        return {c["id"] for c in companies}, "meta.counts.upgrade_eligible(all)"
    return set(), "none"


def batch_excluded_candidates(batch):
    """배치가 기록한 excluded_candidates(또는 v6.7 dangote_construction) 를 meta.excluded_candidates 형식으로 변환."""
    out = []
    meta = batch.get("meta") or {}
    for e in (meta.get("excluded_candidates") or []):
        if isinstance(e, dict) and e.get("name"):
            out.append({"name": e["name"], "reason": e.get("reason") or e.get("note") or ""})
    if isinstance(batch.get("dangote_construction"), dict):
        dc = batch["dangote_construction"]
        reasons = dc.get("verdict_reasons") or []
        first = reasons[0] if reasons else (dc.get("verdict") or "")
        out.append({
            "name": "Dangote Projects Limited (나이지리아 · Dangote Industries 100% 자회사)",
            "reason": ("[v6.7] %s — 캡티브(그룹 내부 전용) 시공·EPC 관리 조직으로 그룹 밖 제3자·MDB EPC 입찰 실적 없음, "
                       "독립 감사재무 비공개 → EPC 경쟁사 비교 대상 아님. (원문 근거: %s)"
                       % (dc.get("verdict") or "등재 의미 없음", (first or "")[:180])),
        })
    return out


def normalize_company(rec, batch_tag):
    """배치 레코드를 capability_data.json 메인 스키마로 정규화."""
    lb_in = rec.get("local_b") or {}
    lb = {k: lb_in.get(k) for k in LOCAL_B_KEYS}
    if "backlog" not in lb_in:
        lb["backlog"] = None

    name_ko = (rec.get("name_ko") or "").strip()
    name_en = (rec.get("name_en") or "").strip()
    name_zh = (rec.get("name_zh") or "").strip()
    # v6.9b 중국: name_ko 가 영문 → 중문 간칭을 대표 표시명으로 사용 (영문은 name_en 에 유지)
    if name_zh and name_ko and not _has_hangul(name_ko) and not _has_cjk(name_ko):
        short = zh_short_name(name_zh)
        if short:
            name_ko = short

    # 부채비율(보고값): 없으면 local 값으로 산출. v6.8/v6.9b 는 debt_to_equity_pct 만 있음
    tl, eq = lb.get("total_liabilities"), lb.get("total_equity")
    computed_de = round(tl / eq * 100.0, 2) if (tl is not None and eq not in (None, 0)) else None
    reported = rec.get("debt_to_equity_pct_reported")
    de_from_pct = rec.get("debt_to_equity_pct")
    if reported is None:
        if de_from_pct is not None:
            reported = de_from_pct
        elif computed_de is not None:
            reported = computed_de

    enr = rec.get("enr_intl_rank")
    enr_year = rec.get("enr_year")
    if enr is not None and enr_year is None:
        enr_year = ENR_YEAR_DEFAULT
    enr_url = rec.get("enr_source_url")
    if enr is not None and not enr_url:
        enr_url = ENR_SRC_DEFAULT

    out = {
        "id": rec["id"],
        "profile_ids": list(rec.get("profile_ids") or []),
        "name_ko": name_ko,
        "name_en": name_en,
        "nat": rec.get("nat"),
        "listing_status": rec.get("listing_status"),
        "listing_detail": rec.get("listing_detail"),
        "fiscal_period": rec.get("fiscal_period"),
        "currency": rec.get("currency"),
        "local_b": lb,
        "debt_to_equity_pct_reported": reported,
        "backlog_revenue_basis_local_b": rec.get("backlog_revenue_basis_local_b"),
        "backlog_basis": rec.get("backlog_basis"),
        "operating_margin_basis": rec.get("operating_margin_basis"),
        "credit_rating": rec.get("credit_rating"),
        "missing_fields": dict(rec.get("missing_fields") or {}),
        "sources": list(rec.get("sources") or []),
        "notes": rec.get("notes") or "",
        "nat_group": rec.get("nat_group"),
        "enr_intl_rank": enr,
        "enr_year": enr_year if enr is not None else rec.get("enr_year"),
        "enr_source_url": enr_url,
        "enr_prev_rank": rec.get("enr_prev_rank"),
        "enr_prev_year": rec.get("enr_prev_year"),
        "former_names": list(rec.get("former_names") or []),
    }
    if name_zh:
        out["name_zh"] = name_zh
    if rec.get("ticker"):
        out["ticker"] = rec.get("ticker")
    if rec.get("entity_scope"):
        out["entity_scope"] = rec.get("entity_scope")
    if rec.get("parent_note"):
        out["parent_note"] = rec.get("parent_note")
    if rec.get("audit_opinion"):
        out["audit_opinion"] = rec.get("audit_opinion")
    out["_meta"] = {"source_batch": batch_tag, "computed_de": computed_de,
                    "de_from_pct": de_from_pct, "upgrade_eligible_basis": rec.get("upgrade_eligible")}
    return out


def check_core(main_rec, fx):
    """3대 감사재무 필수 검증 → (ok, problems[])."""
    probs = []
    lb = main_rec["local_b"]
    rev = lb.get("revenue")
    oi = lb.get("operating_income")
    tl, eq = lb.get("total_liabilities"), lb.get("total_equity")
    if rev is None or rev <= 0:
        probs.append("revenue 미확인")
    if oi is None:
        probs.append("operating_income(영업이익률) 미확인")
    if (tl is None or eq in (None, 0)) and main_rec.get("debt_to_equity_pct_reported") is None:
        probs.append("debt_to_equity 미확인")
    cur = main_rec.get("currency")
    if cur not in fx:
        probs.append("환율 누락(%s)" % cur)
    return (len(probs) == 0), probs


def merge(inputs, apply=False, tag="v7.0", backup_tag="before_v70", data_path=DATA_PATH,
          archive_path=ARCHIVE_PATH, fx_only=False, no_backup=False, include_gated=False):
    data = load_json(data_path)
    arch = load_json(archive_path)
    arch_by_id = {c.get("id"): c for c in arch["companies"]}
    meta = data["meta"]
    fx = meta["fx_rates_per_usd"]
    main_ids = {c["id"] for c in data["companies"]}
    main_names = {}
    for c in data["companies"]:
        for n in [c.get("name_en"), c.get("name_ko")] + list(c.get("former_names") or []):
            k = _norm_name(n)
            if k:
                main_names.setdefault(k, c["id"])

    stats = {"tag": tag, "apply": apply, "batches": [], "fx_added": {}, "fx_existing": {},
             "merged": [], "skipped": [], "archive_restored": [], "excluded_candidates_added": []}
    merged_recs = []
    seen_ids, seen_names = set(), {}
    fx_candidates = {}

    for path in inputs:
        batch = load_json(path)
        bname = os.path.basename(path)
        companies = batch.get("companies") or []
        eids, mode = eligible_ids(batch)
        bs = {"file": bname, "n_companies": len(companies), "eligible": len(eids), "mode": mode,
              "merged": [], "skipped": []}

        # --- ⑤ 신규 통화 환율 후보 수집 ---
        bfx = extract_fx(batch)
        for k, v in bfx.items():
            if k in fx:
                if abs(float(fx[k]) - v) > 1e-6:
                    stats["fx_existing"].setdefault(k, {"existing": fx[k], "batch": v, "file": bname})
            else:
                fx_candidates.setdefault(k, (v, bname))

        for rec in companies:
            cid = rec.get("id")
            if cid not in eids:
                continue
            # ② 중복 검사 (id · 사명)
            if cid in main_ids or cid in seen_ids:
                bs["skipped"].append({"id": cid, "reason": "duplicate id (이미 메인/배치 내 존재)"})
                continue
            norm = normalize_company(rec, bname)
            name_keys = {_norm_name(n) for n in [norm.get("name_en"), norm.get("name_ko")] + norm.get("former_names", [])}
            name_keys = {k for k in name_keys if k}
            dup_id = next((main_names[k] for k in name_keys if k in main_names), None)
            dup_id = dup_id or next((seen_names[k] for k in name_keys if k in seen_names), None)
            if dup_id:
                bs["skipped"].append({"id": cid, "reason": "duplicate name (기존 %s)" % dup_id})
                continue
            # 품질 게이트(enforce_quality_gate.py)로 아카이브 이동된 기업은 기본 재복원 보류(멱등성 보호)
            if cid in arch_by_id and (arch_by_id[cid].get("gate") or "SIZE" in (arch_by_id[cid].get("reason_codes") or [])) and not include_gated:
                bs["skipped"].append({"id": cid, "reason": "quality gate archived — 기본 보류(--include-gated 로 복원)"})
                continue
            seen_ids.add(cid)
            for k in name_keys:
                seen_names.setdefault(k, cid)
            merged_recs.append(norm)
            bs["merged"].append(cid)

        if bs["merged"]:
            stats["batches"].append(bs)
        else:
            stats["batches"].append(bs)

    # ⑤ 환율 병합 대상 확정 (배치에서 추출 + 병합 기업이 쓰는 통화)
    used_cur = sorted({m["currency"] for m in merged_recs if m.get("currency")})
    for cur in used_cur:
        if cur not in fx and cur not in fx_candidates:
            stats["skipped"].append({"id": "-", "reason": "환율 누락 통화: %s (배치에 환율 없음)" % cur})
    new_fx = {}
    for k, (v, bname) in fx_candidates.items():
        if k not in fx:
            new_fx[k] = v

    # --- ③ 3대 감사재무 검증 ---
    accepted = []
    effective_fx = dict(fx)
    effective_fx.update(new_fx)
    for m in merged_recs:
        ok, probs = check_core(m, effective_fx)
        if not ok:
            stats["skipped"].append({"id": m["id"], "name": m.get("name_ko"), "reason": "3대 감사재무 미달 — " + ", ".join(probs)})
            # 배치별 skipped 에도 기록
            for bs in stats["batches"]:
                if m["id"] in bs["merged"]:
                    bs["merged"].remove(m["id"])
                    bs["skipped"].append({"id": m["id"], "reason": "3대 감사재무 미달 — " + ", ".join(probs)})
            continue
        # 부채비율 교차검증 (±0.6%p) — local 로 계산한 값과 보고값이 어긋나면 경고
        cm = m["_meta"].get("computed_de")
        rep = m.get("debt_to_equity_pct_reported")
        if cm is not None and rep is not None and abs(cm - rep) > 0.6:
            stats["skipped"].append({"id": m["id"], "reason": "부채비율 불일치 경고: computed %.2f vs reported %.2f" % (cm, rep)})
        accepted.append(m)

    # 되돌려 쓰지 않는 내부 메타 제거
    for m in accepted:
        m.pop("_meta", None)

    # ④ 아카이브 복원
    arch_ids = {c.get("id") for c in arch["companies"]}
    to_restore = [m["id"] for m in accepted if m["id"] in arch_ids]
    stats["archive_restored"] = to_restore

    # 배치 기록 excluded_candidates
    excl_adds = []
    for path in inputs:
        batch = load_json(path)
        for e in batch_excluded_candidates(batch):
            excl_adds.append(e)
    stats["excluded_candidates_added"] = [e["name"] for e in excl_adds]

    # 통계 요약
    stats["start_counts"] = {"main": len(data["companies"]), "archive": len(arch["companies"])}
    stats["end_counts_preview"] = {"main": len(data["companies"]) + len(accepted),
                                   "archive": len(arch["companies"]) - len(to_restore)}
    stats["accepted_total"] = len(accepted)
    stats["by_nat_group"] = {}
    for m in accepted:
        stats["by_nat_group"][m.get("nat_group") or "미확인"] = stats["by_nat_group"].get(m.get("nat_group") or "미확인", 0) + 1
    stats["fx_added"] = new_fx

    if not apply:
        stats["applied"] = False
        return stats, None

    # ---------------- 적용 ----------------
    if not no_backup:
        bd = os.path.join(HERE, "capability_data.%s.json" % backup_tag)
        ba = os.path.join(HERE, "checked_excluded_archive.%s.json" % backup_tag)
        if not os.path.isfile(bd):
            shutil.copyfile(data_path, bd)
        if not os.path.isfile(ba):
            shutil.copyfile(archive_path, ba)

    # 환율 동기화
    for k, v in new_fx.items():
        fx[k] = v
    meta["fx_rates_per_usd"] = fx

    # 병합
    data["companies"].extend(accepted)
    main_ids |= {m["id"] for m in accepted}
    data["companies"] = [c for c in data["companies"]]
    # 아카이브 제거
    if to_restore:
        rs = set(to_restore)
        arch["companies"] = [c for c in arch["companies"] if c.get("id") not in rs]

    # excluded_candidates 추가 (중복 name 제외)
    ex_list = meta.get("excluded_candidates") or []
    ex_names = {e.get("name") for e in ex_list if isinstance(e, dict)}
    for e in excl_adds:
        if e["name"] not in ex_names:
            ex_list.append(e)
            ex_names.add(e["name"])
    meta["excluded_candidates"] = ex_list

    # archive meta 갱신
    by_ng = {}
    for c in arch["companies"]:
        ng = c.get("nat_group") or "미확인"
        by_ng[ng] = by_ng.get(ng, 0) + 1
    am = arch["meta"]
    am["generated_at_kst"] = _now_kst()
    am["count"] = len(arch["companies"])
    am["by_nat_group"] = by_ng
    am["version"] = tag
    if to_restore:
        am["%s_restored" % tag.replace(".", "").replace("v", "v")] = sorted(to_restore)
        am.setdefault("restored_history", []).append({"tag": tag, "ids": sorted(to_restore), "at_kst": _now_kst()})

    # data meta 갱신
    meta["as_of_kst"] = dt.datetime.now().strftime("%Y-%m-%d")
    meta["title"] = ("MDB·EDCF 경쟁사 재무·역량(Capability) 원천 데이터 — 핵심 경쟁사 %d개사 "
                     "(%s · 12개 권역 · 아카이브 %d개사 별도 보존)" % (len(data["companies"]), tag, len(arch["companies"])))
    key_tag = tag.replace(".", "")
    meta["%s_notes" % key_tag] = (
        "%s 병합: 독립 조사 배치 %d개에서 upgrade_eligible 기업 %d개사 병합 · 아카이브 복원 %d개사. "
        "신규 환율 %d개 통화 추가(%s). 3대 감사재무(revenue·operating_margin·debt_to_equity) 미달 %d건 제외."
        % (tag, len(inputs), len(accepted), len(to_restore), len(new_fx), ", ".join(sorted(new_fx)), len(stats["skipped"]))
    )
    meta["%s_fx_added" % key_tag] = dict(new_fx)
    meta["%s_merged" % key_tag] = sorted(m["id"] for m in accepted)
    meta["%s_restored" % key_tag] = sorted(to_restore)
    meta["%s_skipped" % key_tag] = [s for s in stats["skipped"] if s.get("id") != "-"]

    with open(data_path, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=1)
    with open(archive_path, "w", encoding="utf-8") as fp:
        json.dump(arch, fp, ensure_ascii=False, indent=2)

    stats["applied"] = True
    stats["end_counts"] = {"main": len(data["companies"]), "archive": len(arch["companies"])}
    return stats, None


def main(argv=None):
    ap = argparse.ArgumentParser(description="research_*.json 배치 → capability_data.json 병합 (규칙 기반)")
    ap.add_argument("--input", nargs="+", required=True, help="research_*.json 경로(여러 개)")
    ap.add_argument("--dry-run", action="store_true", help="변경 없이 미리보기 (기본)")
    ap.add_argument("--apply", action="store_true", help="실제 병합(백업 후 저장)")
    ap.add_argument("--data", default=DATA_PATH)
    ap.add_argument("--archive", default=ARCHIVE_PATH)
    ap.add_argument("--tag", default="v7.0", help="meta 기록 태그 (기본 v7.0)")
    ap.add_argument("--backup-tag", default="before_v70", help="백업 파일 접미사 (기본 before_v70)")
    ap.add_argument("--fx-only", action="store_true", help="환율만 미리보기 (병합 없음 · dry-run 전용)")
    ap.add_argument("--json", dest="json_out", default=None, help="통계 JSON 저장 경로")
    ap.add_argument("--include-gated", action="store_true", help="품질 게이트로 아카이브 이동된 기업도 강제 복원")
    ap.add_argument("--no-backup", action="store_true")
    a = ap.parse_args(argv)
    if a.apply and a.dry_run:
        raise SystemExit("[merge] --apply 와 --dry-run 은 함께 쓸 수 없습니다.")

    paths = []
    for p in a.input:
        if not os.path.isabs(p) and not os.path.isfile(p):
            cand = os.path.join(HERE, p)
            p = cand if os.path.isfile(cand) else p
        if not os.path.isfile(p):
            raise SystemExit("[merge] 입력 파일 없음: %s" % p)
        paths.append(p)

    stats, _ = merge(paths, apply=a.apply, tag=a.tag, backup_tag=a.backup_tag,
                     data_path=a.data, archive_path=a.archive, fx_only=a.fx_only, no_backup=a.no_backup,
                     include_gated=a.include_gated)

    print("=" * 78)
    print("[merge_research_batch] %s · %s" % (a.tag, "APPLY" if a.apply else "DRY-RUN"))
    print("-" * 78)
    for bs in stats["batches"]:
        print("  · %-34s 기업 %3d · eligible %2d(%s) · 병합 %2d · 제외 %d"
              % (bs["file"], bs["n_companies"], bs["eligible"], bs["mode"], len(bs["merged"]), len(bs["skipped"])))
        for s in bs["skipped"]:
            print("       - skip %-36s : %s" % (s.get("id"), s.get("reason")))
    print("-" * 78)
    print("  병합 대상 합계: %d개사 (권역별 %s)" % (stats["accepted_total"], stats["by_nat_group"]))
    print("  아카이브 복원 대상: %d개사 %s" % (len(stats["archive_restored"]), stats["archive_restored"]))
    print("  신규 환율 추가: %d개 통화 %s" % (len(stats["fx_added"]), stats["fx_added"]))
    if stats["fx_existing"]:
        print("  기존 환율과 배치값 차이(기존 유지): %s" % {k: v for k, v in stats["fx_existing"].items()})
    print("  excluded_candidates 추가: %s" % stats["excluded_candidates_added"])
    print("  건수: %s → %s" % (stats["start_counts"], stats.get("end_counts") or stats["end_counts_preview"]))
    print("=" * 78)

    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fp:
            json.dump(stats, fp, ensure_ascii=False, indent=2)
        print("[merge] stats JSON: %s" % a.json_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
