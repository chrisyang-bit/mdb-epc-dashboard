#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_capability_pipeline.py — Capability 파이프라인 한 줄 오케스트레이터 (표준 라이브러리만 사용)

  순서
    1) audit_archive_promotion.py            (아카이브 승격·재조사 후보 점검 → JSON/MD)
    2) audit_country_coverage.py             (0개사·부족 국가 감사 → JSON/MD)
    3) update_financials.py --check-due      (공시 주기 도래 점검)
    4) enforce_quality_gate.py --dry-run     (--apply-gate 시 --apply · 백업 생성)
    5) analyze_capability.py --md            (등급 산정 · 검증)
       → capability_report_compact.json → ../mdb_standalone_v3/capability.json 복사
    6) build_competitor_insight_report.py    (수주 시사점 보고서 · 템플릿 주입)
    7) build_standalone_html.py              (downloads/mdb_epc_dashboard_v3.html)

  사용법
    python3 work/mdb_competitor_capability/run_capability_pipeline.py
    python3 work/mdb_competitor_capability/run_capability_pipeline.py --skip-build
    python3 work/mdb_competitor_capability/run_capability_pipeline.py --apply-gate
    옵션: --as-of YYYY-MM-DD (check-due 기준일) · --quiet · --dry-run-gate(기본)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STANDALONE = os.path.abspath(os.path.join(HERE, "..", "mdb_standalone_v3"))
WS = os.path.abspath(os.path.join(HERE, "..", ".."))


def _py(*parts):
    return os.path.join(*parts)


def build_steps(apply_gate=False, skip_build=False, as_of=None):
    steps = [
        {"name": "1. audit_archive_promotion", "cwd": HERE,
         "cmd": [sys.executable, _py(HERE, "audit_archive_promotion.py"), "--json", "--md"]},
        {"name": "2. audit_country_coverage", "cwd": HERE,
         "cmd": [sys.executable, _py(HERE, "audit_country_coverage.py")]},
        {"name": "3. update_financials --check-due", "cwd": HERE,
         "cmd": [sys.executable, _py(HERE, "update_financials.py"), "--check-due"]
                + (["--as-of", as_of] if as_of else [])},
        {"name": "4. enforce_quality_gate " + ("--apply" if apply_gate else "--dry-run"), "cwd": HERE,
         "cmd": [sys.executable, _py(HERE, "enforce_quality_gate.py"),
                 "--apply" if apply_gate else "--dry-run"]},
        {"name": "5. analyze_capability --md", "cwd": HERE,
         "cmd": [sys.executable, _py(HERE, "analyze_capability.py"), "--md"]},
        {"name": "5b. copy capability.json", "internal": "copy_capability"},
    ]
    if not skip_build:
        steps.append({"name": "6. build_competitor_insight_report", "cwd": STANDALONE,
                      "cmd": [sys.executable, _py(STANDALONE, "build_competitor_insight_report.py")]})
        steps.append({"name": "7. build_standalone_html", "cwd": STANDALONE,
                      "cmd": [sys.executable, _py(STANDALONE, "build_standalone_html.py")]})
    return steps


def copy_capability():
    src = os.path.join(HERE, "capability_report_compact.json")
    dst = os.path.join(STANDALONE, "capability.json")
    if not os.path.isfile(src):
        return False, "capability_report_compact.json 없음"
    shutil.copyfile(src, dst)
    n = len(json.load(open(dst, encoding="utf-8")).get("companies") or [])
    return True, "→ %s (%d개사)" % (dst, n)


def run_pipeline(apply_gate=False, skip_build=False, as_of=None, quiet=False, tail_lines=14):
    results = []
    t_all = time.time()
    for st in build_steps(apply_gate, skip_build, as_of):
        t0 = time.time()
        if st.get("internal") == "copy_capability":
            try:
                ok, msg = copy_capability()
            except Exception as e:  # noqa
                ok, msg = False, "%s: %s" % (type(e).__name__, e)
            results.append({"step": st["name"], "ok": ok, "sec": round(time.time() - t0, 1), "msg": msg})
            if not quiet:
                print("[%s] %-36s %s  %s" % ("OK" if ok else "FAIL", st["name"], "%.1fs" % (time.time() - t0), msg))
            continue
        try:
            p = subprocess.run(st["cmd"], cwd=st["cwd"], text=True, capture_output=True, timeout=900)
            ok = p.returncode == 0
            out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
            tail = "\n".join(out.strip().splitlines()[-tail_lines:])
        except Exception as e:  # noqa
            ok, tail = False, "%s: %s" % (type(e).__name__, e)
        results.append({"step": st["name"], "ok": ok, "sec": round(time.time() - t0, 1), "tail": tail})
        if not quiet:
            print("[%s] %-36s %.1fs" % ("OK" if ok else "FAIL", st["name"], time.time() - t0))
            if tail:
                for ln in tail.splitlines():
                    print("      | " + ln[:220])
    dt_all = time.time() - t_all
    n_ok = sum(1 for r in results if r["ok"])
    print("=" * 78)
    print("[pipeline] %d/%d 단계 OK · %.1fs · apply_gate=%s · skip_build=%s"
          % (n_ok, len(results), dt_all, apply_gate, skip_build))
    print("=" * 78)
    return 0 if n_ok == len(results) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Capability 파이프라인 오케스트레이터")
    ap.add_argument("--skip-build", action="store_true", help="6·7(시사점 보고서·단독 HTML) 건너뜀")
    ap.add_argument("--apply-gate", action="store_true", help="품질 게이트 --apply 로 실행(기본 dry-run)")
    ap.add_argument("--as-of", default=None, help="check-due 기준일 YYYY-MM-DD")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    if a.as_of is None:
        a.as_of = dt.date.today().isoformat()
    return run_pipeline(apply_gate=a.apply_gate, skip_build=a.skip_build, as_of=a.as_of, quiet=a.quiet)


if __name__ == "__main__":
    sys.exit(main())
