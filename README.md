# MDB · EDCF EPC 발주 대시보드

14개 다자개발은행(MDB) · EDCF의 공식 공고에서 **EPC / Design-Build / Turnkey** 성격의 발주를 모아 보는 정적 대시보드입니다.

- **대시보드(GitHub Pages)**: https://chrisyang-bit.github.io/mdb-epc-dashboard/
- **최신 데이터(JSON)**: https://chrisyang-bit.github.io/mdb-epc-dashboard/data.json

## 구성 파일

| 파일 | 설명 |
| --- | --- |
| `index.html` | 대시보드 단독 HTML (데이터·세계지도·Leaflet을 파일 안에 포함) |
| `data.json` | 발주 레코드와 메타데이터 (평일 07:20 KST 자동 갱신 결과를 반영) |
| `url_check_summary.json` | 원문 URL 연결 상태 점검 요약 |
| `README.md` | 이 안내문 |

## 자동 동기화

`index.html`은 열 때마다 이 저장소의 `data.json`을 자동으로 확인합니다.
파일에 내장된 스냅샷보다 새로운 데이터가 있으면 KPI·차트·매트릭스·지도·목록·푸터를 자동으로 갱신합니다.
헤더 배지로 현재 상태를 표시합니다.

- `● 최신 동기화됨 (기준 YYYY-MM-DD HH:MM)` — 최신 데이터 반영 완료
- `↻ 동기화 중…` — 확인 중
- `○ 내장본 표시 (오프라인/네트워크 차단)` — 네트워크 차단·오프라인 등으로 받지 못해 파일 내장 스냅샷 표시

헤더의 **↻ 지금 동기화** 버튼으로 언제든 직접 다시 받을 수 있습니다.

## 대상 재원 (14개)

EBRD · EU(TED) · ADB · EDCF · World Bank · AfDB · IDB · AIIB · EIB · IsDB · CABEI · NDB · BOAD · 기타 MDB

## 데이터 기준과 한계

- 각 기관의 공개 공고·공개 API에서 수집한 **공개 정보**만 담습니다.
- 금액의 USD 환산은 기준 환율을 적용한 **추정치**이며, 원문에 없는 항목은 `미확인`으로 표시합니다.
- 수집 기준·분류·한계에 대한 자세한 설명은 대시보드 하단 안내를 참고하세요.
- 최종 판단은 각 기관의 **원문 공고**를 확인해 주세요.
