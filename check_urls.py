#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
원문 URL 연결 상태 정직 점검 (check_urls.py) — Python 표준 라이브러리만 사용

- data.json 의 모든 레코드에 대해 원문 URL(url)과 design_source_url(있으면)을 실제로 요청해
  url_status / url_status_code / url_status_note / url_checked_at 필드를 저장한다.
- 분류: ok | blocked | broken | timeout | unreachable | missing
- 외부 서버 예의: 중복 URL은 1회만 요청, 동시 6개 이하, 타임아웃 8초, 재시도 없음.
- 실행: python3 check_urls.py [--data data.json] [--timeout 8] [--workers 6]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_JSON = os.path.join(HERE, "data.json")
SUMMARY_JSON = os.path.join(HERE, "url_check_summary.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
BASE_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}
BLOCKED_CODES = {401, 403, 429, 503}
BROKEN_CODES = {400, 404, 405, 410, 451, 500, 501, 502, 504, 505}


def now_kst_str() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def _is_http_url(u: str) -> bool:
    try:
        p = urllib.parse.urlparse(u)
        return p.scheme in ("http", "https") and bool(p.netloc)
    except Exception:
        return False


def check_one(url: str, timeout: float = 8.0) -> dict:
    """단일 URL 점검 → {status, code, note}"""
    u = (url or "").strip()
    if not u:
        return {"status": "missing", "code": None, "note": "원문 링크 없음"}
    if not _is_http_url(u):
        return {"status": "broken", "code": None, "note": "유효하지 않은 URL 형식"}
    req = urllib.request.Request(u, headers=BASE_HEADERS, method="GET")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = getattr(resp, "status", None) or resp.getcode()
            # 본문 전체를 받지 않고 연결만 확인한다
            try:
                resp.close()
            except Exception:
                pass
            if 200 <= int(code) < 400:
                return {"status": "ok", "code": int(code), "note": f"HTTP {code} · {time.time()-t0:.1f}s"}
            if int(code) in BLOCKED_CODES:
                return {"status": "blocked", "code": int(code), "note": f"HTTP {code} · 자동 확인 차단(봇/WAF·로그인 필요)"}
            return {"status": "broken", "code": int(code), "note": f"HTTP {code} · 페이지 응답 오류"}
    except urllib.error.HTTPError as e:
        code = int(e.code)
        try:
            e.close()
        except Exception:
            pass
        if code in BLOCKED_CODES:
            return {"status": "blocked", "code": code, "note": f"HTTP {code} · 자동 확인 차단(봇/WAF·로그인 필요)"}
        if code in (404, 410):
            return {"status": "broken", "code": code, "note": f"HTTP {code} · 페이지 없음"}
        if code >= 500:
            return {"status": "broken", "code": code, "note": f"HTTP {code} · 서버 오류"}
        return {"status": "broken", "code": code, "note": f"HTTP {code} · 응답 오류"}
    except (socket.timeout, TimeoutError) as e:
        return {"status": "timeout", "code": None, "note": f"시간 초과({timeout:.0f}초) · {type(e).__name__}"}
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return {"status": "timeout", "code": None, "note": f"시간 초과({timeout:.0f}초)"}
        if isinstance(reason, socket.gaierror):
            return {"status": "unreachable", "code": None, "note": "DNS 조회 실패(주소를 찾을 수 없음)"}
        if isinstance(reason, ssl.SSLError):
            return {"status": "unreachable", "code": None, "note": f"TLS 오류 · {str(reason)[:80]}"}
        return {"status": "unreachable", "code": None, "note": f"접속 불가 · {str(reason)[:90]}"}
    except ssl.SSLError as e:
        return {"status": "unreachable", "code": None, "note": f"TLS 오류 · {str(e)[:80]}"}
    except ConnectionError as e:
        return {"status": "unreachable", "code": None, "note": f"연결 끊김 · {str(e)[:80]}"}
    except Exception as e:
        return {"status": "unreachable", "code": None, "note": f"{type(e).__name__} · {str(e)[:80]}"}


def check_records(dataset: dict, timeout: float = 8.0, workers: int = 6,
                  only_unchecked: bool = False, progress=None) -> dict:
    """data.json dict 를 제자리 갱신하고 요약 dict 반환."""
    records = dataset.get("records") or []
    # 점검 대상 URL 수집 (중복 1회)
    main_urls, design_urls = set(), set()
    for r in records:
        u = (r.get("url") or "").strip()
        if u:
            if not (only_unchecked and r.get("url_status")):
                main_urls.add(u)
        if r.get("design_source_url"):
            du = str(r.get("design_source_url")).strip()
            if du and not (only_unchecked and r.get("design_url_status")):
                design_urls.add(du)
    all_urls = sorted(main_urls | design_urls)
    checked_at = now_kst_str()
    cache: dict[str, dict] = {}
    if only_unchecked:
        # 이미 점검한 URL은 기존 결과를 재사용
        for r in records:
            for fld, key in (("url", "url"), ("design_source_url", "design")):
                u = str(r.get(fld) or "").strip()
                if u and fld == "url" and r.get("url_status"):
                    cache[u] = {"status": r.get("url_status"), "code": r.get("url_status_code"),
                                "note": r.get("url_status_note")}
                if u and fld == "design_source_url" and r.get("design_url_status"):
                    cache.setdefault(u, {"status": r.get("design_url_status"), "code": r.get("design_url_code"),
                                         "note": r.get("design_url_note")})
    todo = [u for u in all_urls if u not in cache]
    done = 0
    if todo:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, 10))) as ex:
            futs = {ex.submit(check_one, u, timeout): u for u in todo}
            for f in as_completed(futs):
                u = futs[f]
                try:
                    cache[u] = f.result()
                except Exception as e:
                    cache[u] = {"status": "unreachable", "code": None, "note": f"점검 오류: {type(e).__name__}"}
                done += 1
                if progress:
                    try:
                        progress(done, len(todo), u)
                    except Exception:
                        pass
    else:
        checked_at = (dataset.get("meta") or {}).get("url_checked_at_kst") or checked_at

    # 레코드에 반영
    for r in records:
        u = (r.get("url") or "").strip()
        if not u:
            r["url_status"] = "missing"
            r["url_status_code"] = None
            r["url_status_note"] = "원문 링크 없음"
            r["url_checked_at"] = checked_at
        else:
            c = cache.get(u) or {"status": "unreachable", "code": None, "note": "점검 결과 없음"}
            r["url_status"] = c.get("status")
            r["url_status_code"] = c.get("code")
            r["url_status_note"] = c.get("note")
            r["url_checked_at"] = checked_at
        du = str(r.get("design_source_url") or "").strip()
        if du:
            c = cache.get(du) or {"status": "unreachable", "code": None, "note": "점검 결과 없음"}
            r["design_url_status"] = c.get("status")
            r["design_url_code"] = c.get("code")
            r["design_url_note"] = c.get("note")
            r["design_url_checked_at"] = checked_at
        else:
            r.pop("design_url_status", None)
            r.pop("design_url_code", None)
            r.pop("design_url_note", None)
            r.pop("design_url_checked_at", None)

    # 기관별 요약
    statuses = ["ok", "blocked", "broken", "timeout", "unreachable", "missing"]
    by_source: dict[str, dict] = {}
    totals = {s: 0 for s in statuses}
    for r in records:
        src = r.get("source") or "미분류"
        st = r.get("url_status") or "missing"
        d = by_source.setdefault(src, {"total": 0, **{s: 0 for s in statuses}})
        d["total"] += 1
        if st in d:
            d[st] += 1
        if st in totals:
            totals[st] += 1
    summary = {
        "checked_at_kst": checked_at,
        "total_records": len(records),
        "unique_urls_checked": len(all_urls),
        "urls_requested_this_run": len(todo),
        "by_status": totals,
        "by_source": by_source,
        "timeout_s": timeout,
        "note": "실제 HTTP 요청 결과(리다이렉트 추적, GET, 본문 미수신). blocked는 자동 확인만 차단된 경우로 브라우저에서는 열릴 수 있음.",
    }
    dataset.setdefault("meta", {})["url_checked_at_kst"] = checked_at
    dataset["meta"]["url_check_summary"] = summary
    return summary


def check_file(data_path: str = DATA_JSON, timeout: float = 8.0, workers: int = 6,
               only_unchecked: bool = False, write_summary: bool = True) -> dict:
    with open(data_path, encoding="utf-8") as f:
        dataset = json.load(f)
    def prog(done, total, u):
        if done == 1 or done % 20 == 0 or done == total:
            print(f"  [{done}/{total}] {u[:110]}", flush=True)
    summary = check_records(dataset, timeout=timeout, workers=workers,
                            only_unchecked=only_unchecked, progress=prog)
    tmp = data_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, data_path)
    if write_summary:
        with open(SUMMARY_JSON, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description="MDB 대시보드 원문 URL 연결 상태 점검")
    ap.add_argument("--data", default=DATA_JSON)
    ap.add_argument("--timeout", type=float, default=8.0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only-unchecked", action="store_true")
    args = ap.parse_args(argv)
    print(f"[check_urls] {args.data} · timeout={args.timeout}s · workers={args.workers}", flush=True)
    s = check_file(args.data, timeout=args.timeout, workers=args.workers,
                   only_unchecked=args.only_unchecked)
    print("[check_urls] 완료:", json.dumps(s["by_status"], ensure_ascii=False))
    for src, d in sorted(s["by_source"].items(), key=lambda kv: -kv[1]["total"]):
        print(f"  - {src:10s} " + " ".join(f"{k}={d.get(k,0)}" for k in ["total", "ok", "blocked", "broken", "timeout", "unreachable", "missing"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
