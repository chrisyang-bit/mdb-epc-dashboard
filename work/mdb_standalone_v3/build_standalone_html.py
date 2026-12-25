#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MDB·EDCF EPC 발주 대시보드 — v3.1 단독 HTML 빌더
================================================================
하나의 HTML 파일(downloads/mdb_epc_dashboard_v3.html)을 data.json / geo_data.json /
vendor/leaflet / 세계지도 SVG 로부터 다시 만든다. (Python 표준 라이브러리만 사용)

평일 07:30 자동 갱신용 한 줄 명령:
    cd /workspace/work/mdb_standalone_v3 && python3 fetch_mdb_tenders.py && python3 check_urls.py && python3 build_standalone_html.py

개별 실행:
    python3 build_standalone_html.py                 # 기본 경로로 빌드
    python3 build_standalone_html.py --check-only    # 빌드 없이 검사만
    python3 build_standalone_html.py --out /path/to/out.html

동작:
  1) build_assets/template_v3.html 의 __WORLD_LAND_PATH__ 를 세계지도 SVG 경로로 채워
     index.html (로컬 서버 사용 시의 템플릿) 을 갱신한다.
  2) 그 결과에 Leaflet CSS/JS 를 인라인하고, data.json · geo_data.json 과
     fetch 가로채기(단독 HTML용 localStorage 상태 저장) 스크립트를 심어
     단일 HTML 파일로 쓴다. (기본 출력: ../../downloads/mdb_epc_dashboard_v3.html)
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WS_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))   # v6.3: GitHub Actions(저장소 루트) 폴백

def _root_fallback(path):
    """v6.3: HERE/<f> 가 없으면 저장소 루트(HERE.parent.parent)/<f> 사용 — GitHub Actions 단독 실행 대응."""
    if path and not os.path.isfile(path):
        alt = os.path.join(WS_ROOT, os.path.basename(path))
        if os.path.isfile(alt):
            return alt
    return path

DEFAULT_TEMPLATE = os.path.join(HERE, "build_assets", "template_v3.html")
DEFAULT_WORLD = os.path.join(HERE, "build_assets", "world_svg.json")
DEFAULT_DATA = os.path.join(HERE, "data.json")
DEFAULT_COMPETITORS = os.path.join(HERE, "competitors.json")
DEFAULT_NONSOVEREIGN = os.path.join(HERE, "nonsovereign.json")
DEFAULT_CAPABILITY = os.path.join(HERE, "capability.json")
DEFAULT_GEO = os.path.join(HERE, "geo_data.json")
DEFAULT_LEAFLET_DIR = os.path.join(HERE, "vendor", "leaflet")
DEFAULT_INDEX = os.path.join(HERE, "index.html")
DEFAULT_OUT = os.path.normpath(os.path.join(HERE, "..", "..", "downloads", "mdb_epc_dashboard_v3.html"))

VERSION = "v5.0"
STATE_KEY = "mdb_epc_standalone_state_v3"

LEAFLET_CSS_TAG = '<link rel="stylesheet" href="/vendor/leaflet/leaflet.css">'
LEAFLET_JS_TAG = '<script src="/vendor/leaflet/leaflet.js"></script>'
PLACEHOLDER = "__WORLD_LAND_PATH__"


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _js_json(obj) -> str:
    """JSON 을 <script> 안에 안전하게 심을 수 있는 한 줄 문자열로."""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    s = s.replace("</script", "<\\/script").replace("<!--", "<\\!--")
    s = s.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return s


def _escape_script_body(text: str) -> str:
    """인라인한 외부 JS 본문에 </script 가 있으면 깨지므로 치환."""
    return text.replace("</script", "<\\/script")


def build_shim(data: dict) -> str:
    """단독 HTML 용 fetch 가로채기 스크립트 (v3.0 과 같은 localStorage 키 사용)."""
    meta = data.get("meta") or {}
    checked = (meta.get("url_check_summary") or {}).get("checked_at_kst") or meta.get("url_checked_at_kst") or ""
    off_msg = ("단독 HTML 파일은 브라우저 보안(CORS) 정책 때문에 외부 발주 사이트를 직접 "
               "새로고침할 수 없습니다. 데이터는 평일 07:30(KST) 자동 갱신 작업이 새 HTML로 다시 만듭니다.")
    check_msg = ("단독 HTML 파일은 브라우저 보안(CORS) 때문에 원문 링크 일괄 재점검이 제한됩니다. "
                 "현재 표시된 상태는 %s KST 점검 결과입니다." % (checked or "최근 점검"))
    return """(function(){
  const KEY = %s;
  const loadState = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch(e) { return {}; } };
  const saveState = (s) => { try { localStorage.setItem(KEY, JSON.stringify(s)); } catch(e) {} };
  const origFetch = window.fetch ? window.fetch.bind(window) : null;
  window.fetch = async function(input, init) {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    // v4.2: GitHub Pages 최신 data.json 같은 외부 HTTPS 요청은 가로채지 않고 실제 네트워크로 보낸다.
    if (/^https?:/i.test(url)) {
      if (origFetch) return origFetch(input, init);
      throw new Error('Offline standalone HTML: fetch unavailable');
    }
    if (url.includes('/api/load') || url.endsWith('api/load')) {
      const st = loadState();
      return new Response(JSON.stringify({
        ok: true,
        data: window.__EMBEDDED_DATA__,
        dataset: window.__EMBEDDED_DATA__,
        state: Object.assign({reviews:{}, presets:[], favs:[]}, st),
        reviews: st.reviews || {},
        presets: st.presets || [],
        favs: st.favs || []
      }), { status: 200, headers: {'Content-Type':'application/json'} });
    }
    if (url.includes('/api/save_state') || url.endsWith('api/save_state')) {
      try {
        const body = init && init.body ? JSON.parse(init.body) : {};
        const st = {
          reviews: body.reviews || {},
          presets: body.presets || [],
          favs: body.favs || [],
          updated_at_kst: new Date().toISOString()
        };
        saveState(st);
        return new Response(JSON.stringify({ ok: true, saved_at_kst: st.updated_at_kst }), { status: 200, headers: {'Content-Type':'application/json'} });
      } catch(e) {
        return new Response(JSON.stringify({ ok: false, message: String(e) }), { status: 400, headers: {'Content-Type':'application/json'} });
      }
    }
    if (url.includes('/api/refresh') || url.endsWith('api/refresh')) {
      return new Response(JSON.stringify({ ok: false, message: %s }), { status: 200, headers: {'Content-Type':'application/json'} });
    }
    if (url.includes('/api/check_urls') || url.endsWith('api/check_urls')) {
      return new Response(JSON.stringify({ ok: false, message: %s }), { status: 200, headers: {'Content-Type':'application/json'} });
    }
    if (url.includes('geo_data.json')) {
      return new Response(JSON.stringify(window.__EMBEDDED_GEO__), { status: 200, headers: {'Content-Type':'application/json'} });
    }
    if (url.includes('data.json')) {
      return new Response(JSON.stringify(window.__EMBEDDED_DATA__), { status: 200, headers: {'Content-Type':'application/json'} });
    }
    if (origFetch) return origFetch(input, init);
    throw new Error('Offline standalone HTML: fetch unavailable');
  };
})();""" % (json.dumps(STATE_KEY), json.dumps(off_msg, ensure_ascii=False), json.dumps(check_msg, ensure_ascii=False))


def _comp_b64(comp_path: str) -> str:
    """경쟁사 데이터(competitors.json)를 gzip+base64 한 줄 문자열로 압축 (페이지가 DecompressionStream 으로 해제)."""
    raw = open(comp_path, "rb").read()
    obj = json.loads(raw.decode("utf-8"))
    if not (isinstance(obj.get("awards"), list) and isinstance(obj.get("companies"), list)):
        raise SystemExit("[build] competitors.json 형식 오류")
    minified = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(gzip.compress(minified, 9, mtime=0)).decode("ascii")


def _ns_b64(ns_path: str) -> str:
    """비주권·밸류체인 데이터(nonsovereign.json)를 gzip+base64 한 줄 문자열로 압축 (페이지가 DecompressionStream 으로 해제)."""
    raw = open(ns_path, "rb").read()
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj.get("deals"), list):
        raise SystemExit("[build] nonsovereign.json 형식 오류")
    minified = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(gzip.compress(minified, 9, mtime=0)).decode("ascii")


def _cap_b64(cap_path: str) -> str:
    """v5.0: 핵심 경쟁사 Capability 데이터(capability.json = capability_report_compact.json)를 gzip+base64 로 압축."""
    raw = open(cap_path, "rb").read()
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj.get("companies"), list) or not obj["companies"]:
        raise SystemExit("[build] capability.json 형식 오류 (companies 없음)")
    minified = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(gzip.compress(minified, 9, mtime=0)).decode("ascii")



def build(template_path=DEFAULT_TEMPLATE, world_path=DEFAULT_WORLD, data_path=DEFAULT_DATA,
          geo_path=DEFAULT_GEO, leaflet_dir=DEFAULT_LEAFLET_DIR, out_path=DEFAULT_OUT,
          index_path=DEFAULT_INDEX, write_index=True, check_only=False, quiet=False,
          competitors_path=DEFAULT_COMPETITORS, nonsovereign_path=DEFAULT_NONSOVEREIGN,
          capability_path=DEFAULT_CAPABILITY):
    log = (lambda *a: None) if quiet else (lambda *a: print(*a, flush=True))

    # v6.3: GitHub Actions(저장소 루트 체크아웃) 대응 — 로컬 경로에 없으면 저장소 루트 파일 사용
    data_path = _root_fallback(data_path)
    geo_path = _root_fallback(geo_path)
    competitors_path = _root_fallback(competitors_path)
    nonsovereign_path = _root_fallback(nonsovereign_path)
    capability_path = _root_fallback(capability_path)

    template = _read(template_path)
    world = json.loads(_read(world_path))
    data = json.loads(_read(data_path))
    geo = json.loads(_read(geo_path))
    if not os.path.isfile(competitors_path):
        raise SystemExit("[build] competitors.json 이 없습니다: %s (python3 build_competitors.py 로 생성)" % competitors_path)
    if not os.path.isfile(nonsovereign_path):
        raise SystemExit("[build] nonsovereign.json 이 없습니다: %s (python3 build_nonsovereign.py 로 생성)" % nonsovereign_path)
    if not os.path.isfile(capability_path):
        raise SystemExit("[build] capability.json 이 없습니다: %s (analyze_capability.py 산출 capability_report_compact.json 복사)" % capability_path)
    comp_b64 = _comp_b64(competitors_path)
    ns_b64 = _ns_b64(nonsovereign_path)
    cap_b64 = _cap_b64(capability_path)
    leaflet_css = _read(os.path.join(leaflet_dir, "leaflet.css"))
    leaflet_js = _read(os.path.join(leaflet_dir, "leaflet.js"))

    # ---------- 1) 세계지도 SVG 경로 채우기 → index.html ----------
    if template.count(PLACEHOLDER) != 1:
        raise SystemExit("[build] template 에서 %s 자리표시자가 정확히 1개가 아닙니다: %d" % (PLACEHOLDER, template.count(PLACEHOLDER)))
    land = world.get("land") or ""
    if len(land) < 1000 or '"' in land or "<" in land:
        raise SystemExit("[build] world_svg.json land 경로가 비정상입니다 (len=%d)" % len(land))
    index_html = template.replace(PLACEHOLDER, land)

    # ---------- 2) 단독 HTML ----------
    if index_html.count(LEAFLET_CSS_TAG) != 1 or index_html.count(LEAFLET_JS_TAG) != 1:
        raise SystemExit("[build] Leaflet <link>/<script> 태그를 찾지 못했습니다.")
    if "</head>" not in index_html:
        raise SystemExit("[build] </head> 를 찾지 못했습니다.")

    head_inject = ("<script>\n"
                   "window.__STANDALONE_HTML__ = true;\n"
                   "window.__STANDALONE_VERSION__ = %s;\n"
                   "window.__EMBEDDED_DATA__ = %s;\n"
                   "window.__EMBEDDED_GEO__ = %s;\n"
                   "window.__EMBEDDED_COMPETITORS_GZ__ = %s;\n"
                   "window.__EMBEDDED_NONSOVEREIGN_GZ__ = %s;\n"
                   "window.__EMBEDDED_CAPABILITY_GZ__ = %s;\n"
                   "%s\n"
                   "</script>\n" % (json.dumps(VERSION), _js_json(data), _js_json(geo), json.dumps(comp_b64), json.dumps(ns_b64), json.dumps(cap_b64), build_shim(data)))

    standalone = index_html
    standalone = standalone.replace(LEAFLET_CSS_TAG, "<style>\n" + leaflet_css + "\n</style>", 1)
    standalone = standalone.replace(LEAFLET_JS_TAG, "<script>\n" + _escape_script_body(leaflet_js) + "\n</script>", 1)
    standalone = standalone.replace("</head>", head_inject + "</head>", 1)

    # ---------- 3) 검사 ----------
    problems = []
    if PLACEHOLDER in standalone:
        problems.append("__WORLD_LAND_PATH__ 미치환")
    if '/vendor/leaflet/' in standalone:
        problems.append("/vendor/leaflet/ 외부 참조 남음")
    if "window.__EMBEDDED_DATA__ = {" not in standalone:
        problems.append("데이터 임베드 실패")
    if "window.__EMBEDDED_GEO__ = {" not in standalone:
        problems.append("지오 임베드 실패")
    recs = data.get("records") or []
    if not recs:
        problems.append("data.json 레코드 0건")
    # 단독 HTML 에서는 화면 내 새로고침 버튼이 없어야 한다 (v3.1)
    for dead in ("refreshBtn", "btnCheckUrls"):
        if ('id="%s"' % dead) in standalone:
            problems.append("죽은 버튼 흔적: %s" % dead)
    if "id=\"stampBadge\"" not in standalone:
        problems.append("기준 시각 배지 없음")
    # v4.2: GitHub Pages 자동 동기화(원격 data.json · 지금 동기화 버튼 · 상태 배지) 확인
    if "REMOTE_DATA_URL" not in standalone or "https://chrisyang-bit.github.io/mdb-epc-dashboard/data.json" not in standalone:
        problems.append("원격 data.json 주소 없음")
    if 'id="syncNowBtn"' not in standalone:
        problems.append("지금 동기화 버튼 없음")
    if 'id="syncState"' not in standalone:
        problems.append("동기화 상태 배지 없음")
    # v4.4: 경쟁사 현황 탭 + 내장 경쟁사 데이터(gzip+base64)
    if 'data-view="competitors"' not in standalone or 'id="competitorsView"' not in standalone:
        problems.append("경쟁사 현황 탭 없음")
    if "window.__EMBEDDED_COMPETITORS_GZ__ = \"" not in standalone:
        problems.append("경쟁사 데이터 내장 실패")
    if 'id="cmpMatrixTable"' not in standalone or 'id="cmpAwardsTable"' not in standalone:
        problems.append("경쟁사 매트릭스/낙찰 표 없음")
    # v4.5: 🌱 비주권·밸류체인 탭 + 내장 비주권 데이터(gzip+base64) + 권역명 통일
    if 'data-view="nonsovereign"' not in standalone or 'id="nonsovereignView"' not in standalone:
        problems.append("비주권·밸류체인 탭 없음")
    if "window.__EMBEDDED_NONSOVEREIGN_GZ__ = \"" not in standalone:
        problems.append("비주권 데이터 내장 실패")
    for _id in ('id="nsKpis"', 'id="nsSynergyTable"', 'id="nsDealsTable"', 'id="nsModal"'):
        if _id not in standalone:
            problems.append("비주권 UI 요소 없음: %s" % _id)
    # v4.7: 경쟁사 13개 재원 · 프레임워크 태그 · 접기형 안내(details) · 시너지 3색 범례
    for _id in ('id="cmpProvDetails"', 'id="pmProvDetails"', 'id="nsProvDetails"', 'id="nsDedupDetails"',
                'id="nsLngDetails"', 'id="nsSynLeg"', 'id="footProvStatus"', 'id="footProvLimits"',
                'id="footProvComp"', 'id="footProvAuto"'):
        if _id not in standalone:
            problems.append("v4.7 요소 없음: %s" % _id)
    if '"EU (TED)","EIB","IsDB","JICA","CABEI","BOAD"' not in standalone:
        problems.append("경쟁사 13개 재원 필터 없음")
    if '· 단독 HTML v5.0</p>' not in standalone:
        problems.append("v5.0 버전 라벨 없음")
    # v5.0: 🏭 핵심 경쟁사 Capability 카드 + 내장 capability.json + PWA(manifest·아이콘·theme-color)
    for _id in ('id="capCard"', 'id="capTable"', 'id="capGradeChips"', 'id="capNatChips"', 'id="capCsv"',
                'id="capSummary"', 'id="capNotesDetails"'):
        if _id not in standalone:
            problems.append("v5.0 Capability 요소 없음: %s" % _id)
    if 'window.__EMBEDDED_CAPABILITY_GZ__ = "' not in standalone:
        problems.append("Capability 데이터 내장 실패")
    if '<link rel="manifest" href="./manifest.webmanifest">' not in standalone:
        problems.append("PWA manifest 링크 없음")
    for _tag in ('rel="apple-touch-icon"', 'name="theme-color" content="#0f2744"',
                 'name="apple-mobile-web-app-capable" content="yes"', 'name="apple-mobile-web-app-title" content="MDB EPC"'):
        if _tag not in standalone:
            problems.append("PWA head 태그 없음: %s" % _tag)
    if 'function capRender(){' not in standalone or 'function exportCapabilityCsv(){' not in standalone:
        problems.append("Capability JS 없음")
    # v4.9: BD 실무 5대 기능 (경쟁사 매칭 · 관심/메모 · 타임라인 · 상태 분리 · 보고서 내보내기)
    for _id in ('id="watchChip"', 'id="timelineCard"', 'id="timelineBody"', 'id="timelineDetails"',
                'id="btnBriefingReport"', 'id="btnReportXls"', 'id="briefingModal"', 'id="briefingReport"',
                'id="matchTopBox"', 'id="watchMemo"', 'id="btnWatchSave"', 'id="stageLegend"'):
        if _id not in standalone:
            problems.append("v4.9 요소 없음: %s" % _id)
    if 'const WATCH_KEY = "mdb_epc_watch_v1"' not in standalone:
        problems.append("관심 공고 localStorage 키 없음")
    if 'const PROJECT_FILTERS = ["전체","입찰 진행","낙찰·후속","사전예고","On Hold(추정)"]' not in standalone:
        problems.append("프로젝트 상태 4분류 필터 없음")
    if 'id="fFavOnly"' in standalone:
        problems.append("구 관심 체크박스(fFavOnly) 잔존")
    if '1_필터_발주목록' not in standalone or '2_매칭_경쟁사_요약' not in standalone:
        problems.append("보고서 Excel 2시트 없음")
    if '이 국가·분야 반복 수주 강자 Top 5' not in standalone:
        problems.append("경쟁사 매칭 섹션 제목 없음")
    if "아시아·태평양" in standalone:
        problems.append("구 권역명(아시아·태평양) 잔존")
    if "아태·오세아니아" not in standalone:
        problems.append("신 권역명(아태·오세아니아) 없음")
    if problems:
        raise SystemExit("[build] 검사 실패: " + "; ".join(problems))

    meta = data.get("meta") or {}
    meta_line = ("기준 시각 %s KST · 전력 지도 %d건 · 원문 연결 점검 %s"
                 % (meta.get("generated_at_kst", "—"),
                    sum(1 for r in recs if r.get("sector_group") == "전력·에너지" and r.get("power_category") and r.get("lat") is not None),
                    (meta.get("url_check_summary") or {}).get("checked_at_kst", "—")))

    if check_only:
        log("[build] --check-only OK · %s" % meta_line)
        return {"ok": True, "meta": meta_line, "problems": []}

    # ---------- 4) 쓰기 ----------
    if write_index:
        tmp = index_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(index_html)
        os.replace(tmp, index_path)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(standalone)
    os.replace(tmp, out_path)
    size = os.path.getsize(out_path)
    log("[build] ✓ %s" % out_path)
    log("[build]   크기 %.1f KB (%d bytes) · 레코드 %d건 · %s" % (size / 1024.0, size, len(recs), VERSION))
    log("[build]   %s" % meta_line)
    if write_index:
        log("[build]   서버용 템플릿 갱신: %s (%.1f KB)" % (index_path, os.path.getsize(index_path) / 1024.0))
    return {"ok": True, "out": out_path, "size": size, "records": len(recs), "meta": meta_line}


def main(argv=None):
    ap = argparse.ArgumentParser(description="MDB·EDCF EPC 대시보드 v3.1 단독 HTML 빌더")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE)
    ap.add_argument("--world", default=DEFAULT_WORLD)
    ap.add_argument("--data", default=DEFAULT_DATA)
    ap.add_argument("--competitors", default=DEFAULT_COMPETITORS, help="경쟁사 현황 데이터(competitors.json) 경로")
    ap.add_argument("--nonsovereign", default=DEFAULT_NONSOVEREIGN, help="비주권·밸류체인 데이터(nonsovereign.json) 경로")
    ap.add_argument("--capability", default=DEFAULT_CAPABILITY, help="v5.0 핵심 경쟁사 Capability 데이터(capability.json) 경로")
    ap.add_argument("--geo", default=DEFAULT_GEO)
    ap.add_argument("--leaflet-dir", default=DEFAULT_LEAFLET_DIR)
    ap.add_argument("--index", default=DEFAULT_INDEX, help="서버용 index.html 경로 (--no-index 로 끔)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="출력 단독 HTML 경로")
    ap.add_argument("--no-index", action="store_true", help="index.html 은 쓰지 않음")
    ap.add_argument("--check-only", action="store_true", help="파일을 쓰지 않고 입력 검사만")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    t0 = time.time()
    r = build(template_path=a.template, world_path=a.world, data_path=a.data, geo_path=a.geo,
              leaflet_dir=a.leaflet_dir, out_path=a.out, index_path=a.index,
              write_index=not a.no_index, check_only=a.check_only, quiet=a.quiet,
              competitors_path=a.competitors, nonsovereign_path=a.nonsovereign,
              capability_path=a.capability)
    if not a.quiet:
        print("[build] 완료 %.2fs" % (time.time() - t0))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
