# MDB · EDCF EPC 발주 대시보드

14개 다자개발은행(MDB) · EDCF의 공식 공고에서 **EPC / Design-Build / Turnkey** 성격의 발주를 모아 보는 정적 대시보드입니다.

- **대시보드(GitHub Pages)**: https://chrisyang-bit.github.io/mdb-epc-dashboard/
- **최신 데이터(JSON)**: https://chrisyang-bit.github.io/mdb-epc-dashboard/data.json

## 구성 파일

| 파일 | 설명 |
| --- | --- |
| `index.html` | 대시보드 단독 HTML (데이터·세계지도·Leaflet·경쟁사 데이터를 파일 안에 포함) |
| `data.json` | 발주 레코드와 메타데이터 (평일 07:20 KST 자동 갱신 결과를 반영) |
| `competitors.json` | 🏢 경쟁사 현황 탭 데이터 — 검증 낙찰 사례 **3,383건 · 13개 재원** + 프로필 **95개사**(v4.7 신규 22개사) (공개 낙찰 공시만 · NDB는 공개 낙찰 원장 0건) |
| `nonsovereign.json` | 🌱 비주권·밸류체인 탭 데이터 — 비주권·정책금융 공시 검증 딜 111행(고유 자산 97건 · v4.8 LNG 인수기지·FSRU 19건 포함) · 밸류체인 태그 · 그린파워 조건 (공개 공시만) |
| `url_check_summary.json` | 원문 URL 연결 상태 점검 요약 |
| `fetch_mdb_tenders.py` `prior_research.json` `geo_data.json` | GitHub Actions 자동 갱신용 수집 스크립트(표준 라이브러리만) · 사전조사 번들 · 좌표 데이터 |
| `.github/workflows/update_data.yml` | GitHub Actions 자동 갱신 워크플로 (평일 07:30 · 13:00 · 18:00 KST + 수동 실행 `workflow_dispatch`) |
| `README.md` | 이 안내문 |

## 보기 탭 (4개)

- **📋 발주 대시보드** — 14개 재원 EPC / Design-Build / Turnkey 발주 현황 (KPI · 필터 · 차트 · 국가×재원 매트릭스 · 목록)
- **⚡ 전력망·발전 지도** — 송배전·변전 + 발전(태양광·풍력·수력·일반·ESS) 계통연계 통합 보기
- **🏢 경쟁사 현황** — 13개 재원 공개 낙찰 공시 표본 3,383건 내 업체별 반복수주 매트릭스(업체 × 권역 / 세부분야 / 재원 3축 전환)
  · 셀·업체명을 누르면 아래 검증 낙찰 사례 표가 즉시 필터됨 · 🇰🇷 한국계만 / 🏗️ GS건설만 빠른 필터
  · 모든 건수·금액은 **수집 표본 내 검증 수치이며 전체 시장점유율이 아님** (EU (TED) 금액 상위 6건은 ⚠ 다년·프레임워크 총액으로 표시)
  · 📥 매트릭스 CSV · 📥 낙찰 사례 CSV 로 현재 필터 그대로 내려받기 (UTF-8 BOM · Excel 호환)
- **🌱 비주권·밸류체인** — 수소·암모니아·e-Fuel · CCUS·산업탈탄소 · BESS·전력망 · SAF(HEFA·ATJ) · 데이터센터(DC) · LNG 인수기지·FSRU
  · 비주권(Non-sovereign)·정책금융 파이프라인 111행(원천 113행에서 동일 자산·동일 창구 중복 2행 정리, 고유 자산 97건 · 창구 32곳 — v4.8에서 2026-12-24 LNG 인수기지·FSRU 조사 19건(확정도 상6·중상2·중6·하5, MDB·다자 DFI 7 + ECA·정책은행 12) 추가)
  · **DFI 금융액과 총사업비는 별도 표시하며 합산하지 않음** · `[사실]`=공시 확인, `[검토]`=연계 가능성 검토
  · ⚡ Energy ↔ Digital 밸류체인 시너지: 공공발주(탭1) + 비주권 딜을 국가별로 합산한 동시 진행 매트릭스
  · 권역 표기는 v4.5부터 `아태·오세아니아`(호주·태평양 도서국 포함)로 통일

## 자동 동기화

`index.html`은 열 때마다 이 저장소의 `data.json`을 자동으로 확인합니다.
파일에 내장된 스냅샷보다 새로운 데이터가 있으면 KPI·차트·매트릭스·지도·목록·푸터를 자동으로 갱신합니다.
헤더 배지로 현재 상태를 표시합니다.

- `● 최신 동기화됨 (기준 YYYY-MM-DD HH:MM)` — 최신 데이터 반영 완료
- `↻ 동기화 중…` — 확인 중
- `○ 내장본 표시 (오프라인/네트워크 차단)` — 네트워크 차단·오프라인 등으로 받지 못해 파일 내장 스냅샷 표시

헤더의 **↻ 지금 동기화** 버튼으로 언제든 직접 다시 받을 수 있습니다.

## GitHub Actions 자동 갱신 (평일 07:30 · 13:00 · 18:00 KST)

`.github/workflows/update_data.yml`이 평일 하루 3번(`30 22 * * 0-4` · `0 4 * * 1-5` · `0 9 * * 1-5`, UTC 기준) `fetch_mdb_tenders.py`를 실행해 `data.json`의 레코드·상태가 실제로 바뀌었을 때만 커밋·푸시합니다.

- GitHub 저장소의 **Actions** 탭 → **MDB EPC data auto-update** → **Run workflow** 로 언제든 수동 실행(`workflow_dispatch`)할 수 있습니다.
- 소스가 차단(예: AfDB Cloudflare 403)·시간 초과로 실패하면 직전 `data.json`의 해당 재원 레코드를 그대로 유지합니다.
- 수집 스크립트는 Python 표준 라이브러리만 사용합니다(추가 pip 패키지 없음).

## 대상 재원 (14개)

EBRD · EU(TED) · ADB · EDCF · World Bank · AfDB · IDB · AIIB · EIB · IsDB · CABEI · NDB · BOAD · 기타 MDB

## 데이터 기준과 한계

- 각 기관의 공개 공고·공개 API에서 수집한 **공개 정보**만 담습니다.
- 금액의 USD 환산은 기준 환율을 적용한 **추정치**이며, 원문에 없는 항목은 `미확인`으로 표시합니다.
- 수집 기준·분류·한계에 대한 자세한 설명은 대시보드 하단 안내를 참고하세요.
- 최종 판단은 각 기관의 **원문 공고**를 확인해 주세요.
