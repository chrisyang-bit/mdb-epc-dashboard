#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MDB · EDCF EPC 발주 대시보드 (Standalone v3.0) — PC 단독 실데이터 수집기 (fetch_mdb_tenders.py)

수집원 (모두 사용자 PC에서 직접 조회 — 외부 백엔드 없음)
  1) EU (TED)  — TED Search API v3 (POST https://api.ted.europa.eu/v3/notices/search, API 키 불필요)  [live_api]
  2) ADB       — ADB Tenders 검색 인덱스(SearchStax emselect, ADB 공개 페이지가 쓰는 공개 토큰)         [live_api]
  3) EBRD      — ECEPP 공개 공고 목록 (https://ecepp.ebrd.com/delta/noticeSearchResults.html)          [live_web]
  4) EDCF      — EDCF 입찰공고 게시판 (https://www.edcfkorea.go.kr/fe/HPHFFE065M01, 상세 HPHFFE066M01) [live_web]
  5) World Bank— search.worldbank.org/api/v2/procnotices 공개 JSON API                              [live_api]  (v4.0)
  6) AfDB      — afdb.org 조달 페이지 (Cloudflare 봇 챌린지 HTTP 403으로 자동 수집 차단 → blocked)      [blocked]  (v4.0)
  7) IDB       — data.iadb.org CKAN datastore 공개 데이터셋(procurement notices)                      [live_api]  (v4.0)
  8) AIIB      — aiib.org ppo-data-all.js 공개 조달 데이터                                              [live_web]  (v4.0)
  9) EIB       — EU TED Search API v3 내 European Investment Bank 재원(FT) works 공고                  [live_api]  (v4.0)
 10) JICA      — jica.go.jp 영문 공지(일반 공지뿐, EPC 입찰 없음 → empty)                              [empty]    (v4.0)
 11) KfW       — GTAI(KfW-Tenders) Radware 캡차로 자동 수집 차단 → blocked                               [blocked]  (v4.0)
 12) AFD       — tenders-afd.dgmarket.com Cloudflare 챌린지로 자동 수집 차단 → blocked                  [blocked]  (v4.0)
 13) IsDB      — isdb.org/project-procurement/tenders 공개 목록·상세                                     [live_web]  (v4.0)
 14) CABEI     — bcie.org/api/adquisiciones-en-proyecto 공개 JSON API(공사 Obras, 인증 없음)               [live_api]  (v4.1)
 15) NDB       — ndb.int/procurement-opportunities/project-procurement 목록·상세(+PDF 기한)               [live_html] (v4.1)
 16) BOAD      — boad.org/fr/opportunites/appels-doffre (프랑스어, data-page JSON)                       [live_html] (v4.1)
 17) 사전조사   — 번들 prior_research.json 스냅샷(2026-12-01/12-17 조사, v4.0에서 신규 재원으로 24건 이관) [prior_research]

- 모든 값은 실제 응답에서만 채운다. 없으면 "미확인"/null.
- 의존성: Python 3.9+ 표준 라이브러리만 사용 (requests/openpyxl 불필요).
- 실행:  python3 fetch_mdb_tenders.py                    → data.json 갱신 + 새 URL만 연결 확인
        python3 fetch_mdb_tenders.py --skip-url-check     → URL 확인 생략(빠르게)
"""
from __future__ import annotations

import hashlib
import html as html_lib
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_JSON = os.path.join(HERE, "data.json")
GEO_JSON = os.path.join(HERE, "geo_data.json")
PRIOR_JSON = os.path.join(HERE, "prior_research.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9,ko;q=0.8"}

# ADB 공개 Tenders 페이지(app-*.js)가 쓰는 공개 검색 토큰 (SearchStax authType=token)
ADB_SEARCH_URL = "https://searchcloud-2-ap-southeast-1.searchstax.com/29847/tenders-11959/emselect"
ADB_SEARCH_TOKEN = "2a076eb3a48fd68fc78506c1a16a5d5000da76e4"

TED_API = "https://api.ted.europa.eu/v3/notices/search"
EBRD_LIST_URL = "https://ecepp.ebrd.com/delta/noticeSearchResults.html"
EBRD_DETAIL_URL = "https://ecepp.ebrd.com/delta/viewNotice.html?displayNoticeId={}"
EDCF_BID_LIST = "https://www.edcfkorea.go.kr/fe/HPHFFE065M01"
EDCF_BID_DETAIL = "https://www.edcfkorea.go.kr/fe/HPHFFE066M01?isIframe=&pagesize=10&boardtypeid=162&boardid={}"

# v4.0 (2026-12-23): 신규 9개 재원 중 실제 데이터가 있는 6개(World Bank·AfDB·IDB·AIIB·EIB·IsDB)만 재원으로 추가 → 총 11개 독립 재원
#   JICA·KfW·AFD 는 검증된 공고 0건(차단/공고없음)이라 SOURCES·차트·매트릭스에서 제외(statuses에 이유만 기록)
# v4.1 (2026-12-23): A그룹 7곳 선행 점검(work/mdb_v41_probe)에서 포함 권장으로 검증된 CABEI·NDB·BOAD 3곳 추가 → 총 14개 독립 재원
#   CAF(차단)·CEB·NIB·EBID(공사 공고 없음/극소)는 재원 열에서 제외(statuses에 이유만 기록)
SOURCES = ["EBRD", "EU (TED)", "ADB", "EDCF", "World Bank", "AfDB", "IDB", "AIIB", "EIB",
           "IsDB", "CABEI", "NDB", "BOAD", "기타 MDB"]
EXCLUDED_SOURCES = ["JICA", "KfW", "AFD", "CAF", "CEB", "NIB", "EBID"]
# v4.1: 검증 공고 0건/차단으로 재원 열에서 제외한 A그룹 4곳 — statuses·푸터에 사유만 기록(네트워크 호출 없음)
EXCLUDED_AGENCY_STATUSES = [
    ("CAF", "blocked", "caf.com TLS 체인 불완전 + Imperva Incapsula JS 챌린지(HTTP 403) — 자동 수집 불가 · 공사성 공고 극소(날짜 필드 없음) → 재원 열 제외"),
    ("CEB", "empty", "EU TED 연동 공사 3건(2026년, 모두 마감)·자체조달 위주 — 진행 중 공사 0건 → 재원 열 제외"),
    ("NIB", "empty", "조달 과정 비공개 명시(발주 공고 0건) · 구 /notice/ 16건은 2020년 벨라루스 하수처리장 → 재원 열 제외"),
    ("EBID", "empty", "은행 자체조달(칠러·가구·차량·IT) 위주 · 차입자 프로젝트(EPC) 공고 없음 · 진행 중 공사 1건 → 재원 열 제외"),
]
DASHBOARD_VERSION = "v4.1"
# 2단계 분야 분류체계 (대분류 → 세부분야). 복합·기타는 다중 스코프/판별 불가에만 사용
# v3.6 (2026-12-23): 사업 1건 = 대표 분야 1개 — 도로/교량 · 하수/폐수처리 분리, 송전·변전(통합) 신설
TAXONOMY = {
    "전력·에너지": ["송전", "변전", "송전·변전(통합)", "배전", "화력·복합발전", "수력발전", "태양광", "풍력",
               "ESS·계통저장", "LNG·가스", "수소·암모니아·신재생연료"],
    "플랜트·환경": ["석유화학·정유", "산업·제조 플랜트", "담수·해수담수화", "상수·정수", "하수", "폐수처리",
               "폐기물·환경 플랜트"],
    "교통·인프라": ["도로", "교량", "철도·도시철도", "항만·해양", "공항", "건축·병원·기타 인프라"],
    "복합·기타": ["복합·기타"],
}
TAXONOMY_VERSION = "v3.6"
SUB_GROUP = {sub: grp for grp, subs in TAXONOMY.items() for sub in subs}
SECTOR_GROUPS = list(TAXONOMY.keys())
SECTOR_SUBS = [s for subs in TAXONOMY.values() for s in subs]
CONTRACT_TYPES = ["EPC", "Design-Build", "Turnkey", "확인 필요"]
STAGES = ["입찰 중", "사전예고·IFB 예정", "PQ", "마감임박", "낙찰·후속"]
DESIGN_STAGES = ["타당성조사(F/S)", "기본설계/FEED", "상세설계", "감리·PMC", "확인 중/미공개", "미확인"]

# 참고용 고정 환율(2026-12 기준, USD 1달러당) — USD 환산 추정에만 사용, 화면에도 "추정"으로 표기
FX_TO_USD = {
    "EUR": 1.08, "USD": 1.0, "GBP": 1.27, "CZK": 0.043, "PLN": 0.25, "SEK": 0.095,
    "NOK": 0.09, "DKK": 0.145, "HUF": 0.0027, "RON": 0.22, "BGN": 0.55, "CHF": 1.12,
    "ISK": 0.008, "JPY": 0.0065, "CAD": 0.73, "AUD": 0.66, "NZD": 0.58, "TRY": 0.03,
}

# ---------------------------------------------------------------------------
# 국가 코드/명칭 → 한국어 국가명
# ---------------------------------------------------------------------------
ISO3_KO = {
    "AUT": "오스트리아", "BEL": "벨기에", "BGR": "불가리아", "HRV": "크로아티아", "CYP": "키프로스",
    "CZE": "체코", "DNK": "덴마크", "EST": "에스토니아", "FIN": "핀란드", "FRA": "프랑스",
    "DEU": "독일", "GRC": "그리스", "HUN": "헝가리", "IRL": "아일랜드", "ITA": "이탈리아",
    "LVA": "라트비아", "LTU": "리투아니아", "LUX": "룩셈부르크", "MLT": "몰타", "NLD": "네덜란드",
    "POL": "폴란드", "PRT": "포르투갈", "ROU": "루마니아", "SVK": "슬로바키아", "SVN": "슬로베니아",
    "ESP": "스페인", "SWE": "스웨덴", "NOR": "노르웨이", "ISL": "아이슬란드", "LIE": "리히텐슈타인",
    "CHE": "스위스", "GBR": "영국", "UKR": "우크라이나", "MDA": "몰도바", "SRB": "세르비아",
    "BIH": "보스니아헤르체고비나", "MKD": "북마케도니아", "ALB": "알바니아", "MNE": "몬테네그로",
    "XKX": "코소보", "TUR": "튀르키예", "GEO": "조지아", "ARM": "아르메니아", "AZE": "아제르바이잔",
    "KAZ": "카자흐스탄", "UZB": "우즈베키스탄", "KGZ": "키르기스스탄", "TJK": "타지키스탄",
    "TKM": "투르크메니스탄", "MNG": "몽골", "CHN": "중국", "IND": "인도", "PAK": "파키스탄",
    "BGD": "방글라데시", "LKA": "스리랑카", "NPL": "네팔", "BTN": "부탄", "MDV": "몰디브",
    "MMR": "미얀마", "THA": "태국", "VNM": "베트남", "LAO": "라오스", "KHM": "캄보디아",
    "IDN": "인도네시아", "PHL": "필리핀", "MYS": "말레이시아", "SGP": "싱가포르", "TLS": "동티모르",
    "PNG": "파푸아뉴기니", "FJI": "피지", "WSM": "사모아", "TON": "통가", "VUT": "바누아투",
    "SLB": "솔로몬제도", "KIR": "키리바시", "TUV": "투발루", "NRU": "나우루", "FSM": "미크로네시아",
    "MHL": "마셜제도", "PLW": "팔라우", "COK": "쿡제도", "NIU": "니우에",
    "EGY": "이집트", "TUN": "튀니지", "MAR": "모로코", "DZA": "알제리", "LBY": "리비아",
    "ETH": "에티오피아", "KEN": "케냐", "TZA": "탄자니아", "UGA": "우간다", "RWA": "르완다",
    "GHA": "가나", "NGA": "나이지리아", "SEN": "세네갈", "CIV": "코트디부아르", "ZMB": "잠비아",
    "MWI": "말라위", "MOZ": "모잠비크", "MDG": "마다가스카르", "ZWE": "짐바브웨", "BWA": "보츠와나",
    "NAM": "나미비아", "ZAF": "남아프리카공화국", "AGO": "앙골라", "CMR": "카메룬",
    "COD": "콩고민주공화국", "COG": "콩고", "GAB": "가봉", "BEN": "베냉", "BFA": "부르키나파소",
    "MLI": "말리", "NER": "니제르", "TCD": "차드", "SDN": "수단", "SSD": "남수단", "SOM": "소말리아",
    "DJI": "지부티", "ERI": "에리트레아", "MUS": "모리셔스", "SYC": "세이셸", "COM": "코모로",
    "CPV": "카보베르데", "GIN": "기니", "SLE": "시에라리온", "LBR": "라이베리아", "TGO": "토고",
    "GMB": "감비아", "GNB": "기니비사우", "GNQ": "적도기니", "STP": "상투메프린시페",
    "SWZ": "에스와티니", "LSO": "레소토",
    "BHS": "바하마", "BLZ": "벨리즈", "BOL": "볼리비아", "ECU": "에콰도르", "GTM": "과테말라",
    "DOM": "도미니카공화국", "SLV": "엘살바도르", "NIC": "니카라과", "HND": "온두라스",
    "PAN": "파나마", "CRI": "코스타리카", "COL": "콜롬비아", "PER": "페루", "BRA": "브라질",
    "MEX": "멕시코", "CHL": "칠레", "ARG": "아르헨티나", "PRY": "파라과이", "URY": "우루과이",
    "JAM": "자메이카", "HTI": "아이티", "BRB": "바베이도스", "TTO": "트리니다드토바고",
    "GUY": "가이아나", "SUR": "수리남", "USA": "미국", "CAN": "캐나다", "AUS": "호주",
    "NZL": "뉴질랜드", "JPN": "일본", "KOR": "대한민국", "ISR": "이스라엘", "JOR": "요르단",
    "LBN": "레바논", "IRQ": "이라크", "IRN": "이란", "SAU": "사우디아라비아",
    "ARE": "아랍에미리트", "QAT": "카타르", "KWT": "쿠웨이트", "OMN": "오만", "BHR": "바레인",
    "YEM": "예멘", "SYR": "시리아", "PSE": "팔레스타인",
}

EN_KO_ALIASES = {
    "poland": "폴란드", "czechia": "체코", "czech republic": "체코", "germany": "독일",
    "france": "프랑스", "spain": "스페인", "italy": "이탈리아", "netherlands": "네덜란드",
    "the netherlands": "네덜란드", "belgium": "벨기에", "austria": "오스트리아",
    "sweden": "스웨덴", "denmark": "덴마크", "finland": "핀란드", "ireland": "아일랜드",
    "portugal": "포르투갈", "greece": "그리스", "hungary": "헝가리", "romania": "루마니아",
    "bulgaria": "불가리아", "croatia": "크로아티아", "slovakia": "슬로바키아",
    "slovenia": "슬로베니아", "lithuania": "리투아니아", "latvia": "라트비아",
    "estonia": "에스토니아", "luxembourg": "룩셈부르크", "malta": "몰타", "cyprus": "키프로스",
    "norway": "노르웨이", "switzerland": "스위스", "united kingdom": "영국", "iceland": "아이슬란드",
    "ukraine": "우크라이나", "moldova": "몰도바", "serbia": "세르비아",
    "bosnia and herzegovina": "보스니아헤르체고비나", "north macedonia": "북마케도니아",
    "albania": "알바니아", "montenegro": "몬테네그로", "kosovo": "코소보", "türkiye": "튀르키예",
    "turkey": "튀르키예", "turkiye": "튀르키예", "georgia": "조지아", "armenia": "아르메니아", "azerbaijan": "아제르바이잔",
    "kazakhstan": "카자흐스탄", "uzbekistan": "우즈베키스탄", "kyrgyz republic": "키르기스스탄",
    "kyrgyzstan": "키르기스스탄", "tajikistan": "타지키스탄", "turkmenistan": "투르크메니스탄",
    "mongolia": "몽골", "china": "중국", "china, people's republic of": "중국",
    "people's republic of china": "중국", "india": "인도", "pakistan": "파키스탄",
    "bangladesh": "방글라데시", "sri lanka": "스리랑카", "nepal": "네팔", "bhutan": "부탄",
    "maldives": "몰디브", "myanmar": "미얀마", "thailand": "태국", "viet nam": "베트남",
    "vietnam": "베트남", "lao people's democratic republic": "라오스", "laos": "라오스",
    "cambodia": "캄보디아", "indonesia": "인도네시아", "philippines": "필리핀",
    "malaysia": "말레이시아", "singapore": "싱가포르", "timor-leste": "동티모르",
    "papua new guinea": "파푸아뉴기니", "fiji": "피지", "samoa": "사모아", "tonga": "통가",
    "vanuatu": "바누아투", "solomon islands": "솔로몬제도", "kiribati": "키리바시",
    "tuvalu": "투발루", "nauru": "나우루", "micronesia, federated states of": "미크로네시아",
    "micronesia": "미크로네시아", "marshall islands": "마셜제도", "palau": "팔라우",
    "cook islands": "쿡제도", "niue": "니우에", "naoero": "나우루",
    "egypt": "이집트", "tunisia": "튀니지", "morocco": "모로코", "algeria": "알제리",
    "libya": "리비아", "ethiopia": "에티오피아", "kenya": "케냐", "tanzania": "탄자니아",
    "uganda": "우간다", "rwanda": "르완다", "ghana": "가나", "nigeria": "나이지리아",
    "senegal": "세네갈", "côte d'ivoire": "코트디부아르", "cote d'ivoire": "코트디부아르",
    "zambia": "잠비아", "malawi": "말라위", "mozambique": "모잠비크", "madagascar": "마다가스카르",
    "zimbabwe": "짐바브웨", "botswana": "보츠와나", "namibia": "나미비아",
    "south africa": "남아프리카공화국", "angola": "앙골라", "cameroon": "카메룬",
    "congo, democratic republic of": "콩고민주공화국", "dr congo": "콩고민주공화국",
    "congo": "콩고", "gabon": "가봉", "benin": "베냉", "burkina faso": "부르키나파소",
    "mali": "말리", "niger": "니제르", "chad": "차드", "sudan": "수단", "south sudan": "남수단",
    "somalia": "소말리아", "djibouti": "지부티", "eritrea": "에리트레아",
    "mauritius": "모리셔스", "seychelles": "세이셸", "comoros": "코모로",
    "cabo verde": "카보베르데", "guinea": "기니", "sierra leone": "시에라리온",
    "liberia": "라이베리아", "togo": "토고", "gambia": "감비아",
    "bahamas": "바하마", "belize": "벨리즈", "bolivia": "볼리비아", "ecuador": "에콰도르",
    "guatemala": "과테말라", "dominican republic": "도미니카공화국", "el salvador": "엘살바도르",
    "nicaragua": "니카라과", "honduras": "온두라스", "panama": "파나마", "costa rica": "코스타리카",
    "colombia": "콜롬비아", "peru": "페루", "brazil": "브라질", "mexico": "멕시코",
    "chile": "칠레", "argentina": "아르헨티나", "paraguay": "파라과이", "uruguay": "우루과이",
    "jamaica": "자메이카", "haiti": "아이티", "barbados": "바베이도스",
    "trinidad and tobago": "트리니다드토바고", "guyana": "가이아나", "suriname": "수리남",
    "united states": "미국", "united states of america": "미국", "usa": "미국",
    "canada": "캐나다", "australia": "호주", "new zealand": "뉴질랜드", "japan": "일본",
    "korea": "대한민국", "republic of korea": "대한민국", "israel": "이스라엘",
    "jordan": "요르단", "lebanon": "레바논", "iraq": "이라크", "iran": "이란",
    "saudi arabia": "사우디아라비아", "united arab emirates": "아랍에미리트", "qatar": "카타르",
    "kuwait": "쿠웨이트", "oman": "오만", "bahrain": "바레인", "yemen": "예멘", "syria": "시리아",
    "palestine": "팔레스타인",
    # v4.1: CABEI(스페인어권)·BOAD(프랑스어권) 국가명 표기 대응
    "belice": "벨리즈", "rep. dominicana": "도미니카공화국", "rep dominicana": "도미니카공화국",
    "sénégal": "세네갈", "guinée-bissau": "기니비사우", "guinée bissau": "기니비사우",
    "bénin": "베냉", "cameroun": "카메룬", "tchad": "차드", "mauritanie": "모리타니",
}

REGION_BY_KO = {}


def _build_region_map():
    """표준 BD 권역 6분류 (스티어링 요구)."""
    groups = {
        "유럽": ["오스트리아", "벨기에", "불가리아", "크로아티아", "키프로스", "체코", "덴마크", "에스토니아",
               "핀란드", "프랑스", "독일", "그리스", "헝가리", "아일랜드", "이탈리아", "라트비아",
               "리투아니아", "룩셈부르크", "몰타", "네덜란드", "폴란드", "포르투갈", "루마니아",
               "슬로바키아", "슬로베니아", "스페인", "스웨덴", "노르웨이", "아이슬란드", "리히텐슈타인",
               "스위스", "영국", "우크라이나", "몰도바", "세르비아", "보스니아헤르체고비나",
               "북마케도니아", "알바니아", "몬테네그로", "코소보", "튀르키예"],
        "중앙아시아·코카서스": ["카자흐스탄", "우즈베키스탄", "키르기스스탄", "타지키스탄", "투르크메니스탄",
                        "조지아", "아르메니아", "아제르바이잔"],
        "중동·북아프리카(MENA)": ["이스라엘", "요르단", "레바논", "이라크", "이란", "사우디아라비아",
                           "아랍에미리트", "카타르", "쿠웨이트", "오만", "바레인", "예멘", "시리아",
                           "팔레스타인", "이집트", "튀니지", "모로코", "알제리", "리비아"],
        "사하라이남 아프리카": ["에티오피아", "케냐", "탄자니아", "우간다", "르완다", "가나", "나이지리아",
                        "세네갈", "코트디부아르", "잠비아", "말라위", "모잠비크", "마다가스카르",
                        "짐바브웨", "보츠와나", "나미비아", "남아프리카공화국", "앙골라", "카메룬",
                        "콩고민주공화국", "콩고", "가봉", "베냉", "부르키나파소", "말리", "니제르",
                        "차드", "수단", "남수단", "소말리아", "지부티", "에리트레아", "모리셔스",
                        "세이셸", "코모로", "카보베르데", "기니", "시에라리온", "라이베리아", "토고",
                        "감비아", "기니비사우", "적도기니", "상투메프린시페", "에스와티니", "레소토"],
        "아태·오세아니아": ["인도", "파키스탄", "방글라데시", "스리랑카", "네팔", "부탄", "몰디브",
                      "미얀마", "태국", "베트남", "라오스", "캄보디아", "인도네시아", "필리핀",
                      "말레이시아", "싱가포르", "동티모르",
                      "호주", "뉴질랜드", "팔라우", "쿡제도", "니우에"],   # v4.5: '아태·오세아니아' 명칭에 맞춰 오세아니아 편입
        "중남미·기타": [
                   "바하마", "벨리즈", "볼리비아",
                   "에콰도르", "과테말라", "도미니카공화국", "엘살바도르", "니카라과", "온두라스",
                   "파나마", "코스타리카", "콜롬비아", "페루", "브라질", "멕시코", "칠레", "아르헨티나",
                   "파라과이", "우루과이", "자메이카", "아이티", "바베이도스", "트리니다드토바고",
                   "가이아나", "수리남", "미국", "캐나다"],
    }
    for reg, names in groups.items():
        for n in names:
            REGION_BY_KO[n] = reg


STANDARD_REGIONS = ["유럽", "중앙아시아·코카서스", "중동·북아프리카(MENA)", "사하라이남 아프리카",
                    "아태·오세아니아", "중남미·기타"]


_build_region_map()


def norm_country(value) -> str:
    """ISO3 코드 / 영문 국가명 / 한국어 국가명 → 한국어 국가명."""
    if not value:
        return "미확인"
    s = str(value).strip()
    if s.upper() in ISO3_KO:
        return ISO3_KO[s.upper()]
    if s in REGION_BY_KO:
        return s
    key = s.lower().strip()
    if key in EN_KO_ALIASES:
        return EN_KO_ALIASES[key]
    # 부분 일치 (긴 이름 우선)
    for k in sorted(EN_KO_ALIASES, key=len, reverse=True):
        if k and k in key:
            return EN_KO_ALIASES[k]
    return s


APAC_FORCE = ['나우루', '니우에', '대한민국', '마셜제도', '몽골', '미크로네시아', '바누아투', '사모아', '솔로몬제도', '일본', '중국', '쿡제도', '키리바시', '통가', '투발루', '파푸아뉴기니', '팔라우', '피지']
def region_of(country_ko: str) -> str:
    if country_ko in ("서부발칸",): return "유럽"
    if country_ko in APAC_FORCE: return "아태·오세아니아"
    return REGION_BY_KO.get(country_ko, "중남미·기타")


# ---------------------------------------------------------------------------
# 공통 유틸
# ---------------------------------------------------------------------------
def now_kst() -> datetime:
    return datetime.now(KST)


def today_kst() -> date:
    return now_kst().date()


def kst_stamp() -> str:
    return now_kst().strftime("%Y-%m-%d %H:%M KST")


class HttpResponse:
    """표준 라이브러리 urllib 응답을 최소 인터페이스로 감싼다."""
    def __init__(self, status_code, body: bytes, headers=None, url=""):
        self.status_code = int(status_code)
        self.content = body or b""
        self.headers = headers or {}
        self.url = url

    @property
    def text(self):
        enc = None
        try:
            enc = self.headers.get("Content-Type", "").split("charset=")[-1].strip().split(";")[0] if "charset=" in self.headers.get("Content-Type", "") else None
        except Exception:
            enc = None
        try:
            return self.content.decode(enc or "utf-8", errors="replace")
        except Exception:
            return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code} for {self.url}")
        return self


def _http_request(method, url, headers=None, params=None, json_body=None, timeout=20):
    # requests 스타일 (connect, read) 튜플 타임아웃 허용
    if isinstance(timeout, (tuple, list)):
        try:
            timeout = max(float(x) for x in timeout)
        except Exception:
            timeout = 20
    h = dict(HEADERS)
    if headers:
        h.update(headers)
    if params:
        sep = "&" if "?" in url else "?"
        url = url + sep + urllib.parse.urlencode(params, doseq=True)
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=h, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return HttpResponse(resp.getcode(), body, dict(resp.headers.items()), resp.geturl())
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        status = int(e.code)
        if status == 304:
            return HttpResponse(status, body, dict(e.headers.items()) if e.headers else {}, url)
        return HttpResponse(status, body, dict(e.headers.items()) if e.headers else {}, url)
    except urllib.error.URLError as e:
        raise RuntimeError(f"URL 오류: {getattr(e, 'reason', e)}")
    except (socket.timeout, TimeoutError) as e:
        raise RuntimeError(f"시간 초과: {e}")


def http_get(url, timeout=20, headers=None, **kw):
    params = kw.get("params")
    r = _http_request("GET", url, headers=headers, params=params, timeout=timeout)
    r.raise_for_status()
    return r


def http_post_json(url, json_body, timeout=20, headers=None):
    r = _http_request("POST", url, headers=headers, json_body=json_body, timeout=timeout)
    r.raise_for_status()
    return r


def strip_tags(raw: str) -> str:
    t = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    t = re.sub(r"<style.*?</style>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html_lib.unescape(t)
    return re.sub(r"\s+", " ", t).strip()


def parse_iso_date(value):
    """'2027-01-25', '2027-01-25+01:00', '2027-01-25T10:00:00Z' → 'YYYY-MM-DD'."""
    if not value:
        return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(value))
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def parse_dmy(value):
    """'25/01/2027 10:00', '11 Jan 2027' → 'YYYY-MM-DD'."""
    if not value:
        return None
    s = str(value).strip()
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)  # dd/mm/yyyy (ECEPP)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})", s)
    if m:
        months = {mth: i for i, mth in enumerate(
            ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
        mo = months.get(m.group(2)[:3].lower())
        if mo:
            return f"{m.group(3)}-{mo:02d}-{int(m.group(1)):02d}"
    return parse_iso_date(s)


def parse_kr_date(snippet: str):
    """'2027. 1. 25(월) 10:00' / '2027년 1월 29일' → 'YYYY-MM-DD'."""
    if not snippet:
        return None
    m = re.search(r"(\d{4})\s*[.년]\s*(\d{1,2})\s*[.월]\s*(\d{1,2})", snippet)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    return None


def parse_usd(text):
    """텍스트에서 대략적인 USD 금액(달러) 추출. 없으면 None."""
    if not text:
        return None
    s = str(text).replace(",", "")
    m = re.search(r"(?:US)?\$\s*(\d+(?:\.\d+)?)\s*(bn|billion|m|million)?", s, flags=re.I)
    if not m:
        m2 = re.search(r"(\d+(?:\.\d+)?)\s*억\s*달러", s)
        if m2:
            return round(float(m2.group(1)) * 1e8)
        m3 = re.search(r"(\d+(?:\.\d+)?)\s*(백만|천)\s*달러", s)
        if m3:
            mult = 1e6 if m3.group(2) == "백만" else 1e3
            return round(float(m3.group(1)) * mult)
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit in ("bn", "billion"):
        val *= 1e9
    elif unit in ("m", "million"):
        val *= 1e6
    return round(val)


def make_amount_display(value, cur):
    if value in (None, "", "-"):
        return "미확인"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)[:60]
    if v >= 1e9:
        disp = f"{v/1e9:,.2f}B"
    elif v >= 1e6:
        disp = f"{v/1e6:,.1f}M"
    elif v >= 1e3:
        disp = f"{v/1e3:,.0f}K"
    else:
        disp = f"{v:,.0f}"
    cur = (cur or "").upper().strip()
    return f"{cur} {disp}".strip() if cur else disp


# ---------------------------------------------------------------------------
# 분류기 (2단계 분야 / 계약방식 / 단계 / 설계단계)
# ---------------------------------------------------------------------------
# v2.1: 단어 경계·부정 lookbehind 로 오탐 차단
#   - "Enhancement/Reinforcement" 안의 "cement" → 산업·제조 플랜트 오탐(통가 49450-043 사례)
#   - "gas transmission" → 송전 오탐, "water distribution network" → 배전 오탐
#   - "waste water treatment" → 상수·정수 오탐, "power plant/solar plant" → 산업 플랜트 오탐
_SUB_PATTERNS = {
    # ---- 전력·에너지 ----
    "송전": [r"\btransmission lines?", r"power transmission", r"\btransmission network", r"transmission strengthening",
           r"transmission enhancement", r"transmission grid", r"grid interconnection", r"interconnection lines?",
           r"interconnector", r"\bhvdc\b", r"overhead lines?", r"\b400\s?kv\b", r"\b500\s?kv\b", r"\b230\s?kv\b",
           r"\b220\s?kv\b", r"\b132\s?kv\b", r"\b115\s?kv\b",
           r"(?<!gas )(?<!gas-)(?<!water )(?<!oil )(?<!pipeline )\btransmission\b",
           r"\bpower lines?\b", r"\belectricity transmission\b", r"\bgrid connection\b", r"\bpower system\b",
           r"송전", r"송변전", r"전력연계", r"인터커넥터",
           r"전력망", r"전력 계통", r"power network", r"electricity grid", r"power grid", r"grid reinforcement",
           r"grid expansion", r"grid enhancement", r"grid moderni", r"grid strengthen", r"grid reliability"],
    "변전": [r"substation", r"switchyard", r"switchgear", r"transformer", r"변전소", r"변전", r"송변전",
           r"\bgis\b(?=.{0,14}(?:substation|switchyard|switchgear|변전))",
           r"(?:substation|switchyard|switchgear|변전소).{0,14}\bgis\b"],
    "배전": [r"(?<!water )(?<!water-)\bdistribution network", r"(?<!water )\bdistribution strengthening",
           r"\bpower distribution", r"\belectricity distribution", r"(?<!water )\bdistribution grid",
           r"(?<!water )\bdistribution system", r"(?<!water )\bdistribution improvement",
           r"\bdistribution lines?\b", r"\belectrification\b", r"\brural electrification\b",
           r"smart meter", r"\bami\b", r"smart grid", r"배전", r"지방전력화", r"배전망", r"배전선로", r"농촌 전력화"],
    "화력·복합발전": [r"combined cycle", r"\bccgt\b", r"gas turbine", r"thermal power", r"coal[- ]fired", r"coal power",
                r"(?<!solar )(?<!wind )(?<!hydro )(?<!nuclear )(?<!biomass )(?<!geothermal )\bpower plant",
                r"(?<!solar )(?<!wind )(?<!hydro )(?<!nuclear )(?<!biomass )(?<!geothermal )\bpower station",
                r"(?<!solar )(?<!wind )(?<!hydro )(?<!nuclear )\bpower generation", r"generation upgrade", r"thermal plant",
                r"(?<!수력)(?<!태양광)(?<!풍력)(?<!원자력)(?<!바이오)(?<!소수력)(?<!조력)(?<!지열)발전소",
                r"복합발전", r"화력", r"발전설비"],
    "수력발전": [r"hydropower", r"hydro power", r"hydroelectric", r"hydro plant", r"pumped storage", r"수력", r"양수발전"],
    "태양광": [r"solar", r"photovoltaic", r"\bpv\b", r"\bcsp\b", r"태양광"],
    "풍력": [r"wind farm", r"wind power", r"offshore wind", r"onshore wind", r"wind energy", r"wind plant", r"풍력"],
    "ESS·계통저장": [r"battery", r"\bbess\b", r"energy storage", r"storage system", r"배터리", r"에너지저장",
                 r"저장장치", r"\bess\b"],
    "LNG·가스": [r"\blng\b", r"liquefied natural gas", r"gas pipeline", r"gas transmission", r"gas distribution",
              r"gas processing", r"regasification", r"natural gas", r"(?<!greenhouse )\bgas\b(?!\s+emissions?\b)",
              r"천연가스", r"가스관", r"가스전", r"가스 처리"],
    "수소·암모니아·신재생연료": [r"hydrogen", r"ammonia", r"e-methanol", r"methanol", r"\bsaf\b", r"sustainable aviation fuel",
                       r"biofuel", r"green ammonia", r"전해조", r"수소", r"암모니아", r"메탄올", r"바이오연료"],
    # ---- 플랜트·환경 ----
    "석유화학·정유": [r"refinery", r"refining", r"petrochemical", r"olefin", r"\bcracker\b", r"hydrocracker", r"정유",
                 r"석유화학", r"석유화학\s*고도화", r"화학플랜트"],
    "산업·제조 플랜트": [r"\bfertilizer\b", r"\burea\b", r"\bcement\b", r"\bsteel (?:plant|mill|works)\b",
                   r"\bindustrial plant\b", r"\bfactor(?:y|ies)\b", r"\bmanufacturing plant\b",
                   r"\bindustrial (?:zone|estate|park)\b", r"비료", r"시멘트", r"제철", r"제강", r"공장",
                   r"산업단지", r"제약\s*클러스터", r"산업\s*플랜트", r"제조\s*플랜트", r"요소\s*(?:비료|공장|플랜트)"],
    "담수·해수담수화": [r"desalination", r"seawater reverse osmosis", r"\bswro\b", r"담수화", r"해수담수"],
    "상수·정수": [r"water supply", r"potable water", r"drinking water", r"(?<!waste )(?<!waste)\bwater treatment",
              r"water intake", r"water transmission", r"clear water", r"water reservoir", r"water works", r"water pump",
              r"pump station", r"filter station", r"irrigation", r"\bcanals?\b", r"\bdam\b", r"river basin",
              r"\bfloods?\b", r"\bdrainage\b", r"water security", r"(?<!waste )\bwater\b",
              r"상수도", r"상수", r"정수장", r"정수시설", r"취수", r"식수", r"용수", r"관개", r"댐", r"하천",
              r"홍수", r"수자원", r"수도", r"관망"],
    # v3.6: 하수(sewer/sewage/sludge/sanitation) ↔ 폐수처리(wastewater/WWTP) 분리
    "하수": [r"sewerage", r"\bsewage\b", r"\bsewers?\b", r"sludge", r"sanitation",
           r"하수", r"오수", r"슬러지", r"정화조"],
    "폐수처리": [r"wastewater", r"waste water", r"\bwwtp\b", r"폐수"],
    "폐기물·환경 플랜트": [r"solid waste", r"landfill", r"waste management", r"waste to energy", r"incinerat",
                    r"recycling", r"remediation", r"hazardous waste", r"waste treatment", r"폐기물", r"매립",
                    r"소각", r"오염정화", r"환경정화", r"재활용", r"위생매립"],
    # ---- 교통·인프라 ----
    # v3.6: 도로 ↔ 교량 분리 (둘 다 있으면 제목에 먼저 나온 쪽을 대표로, 상세는 sector_tags 유지)
    "도로": [r"\broads?\b", r"\bhighways?\b", r"\btunnels?\b", r"\binterchange\b",
              r"\bjunction\b", r"\bbypass\b", r"bus rapid transit", r"\bbrt\b",
              r"도로", r"교차로", r"국도", r"고속도로", r"터널", r"우회도로"],
    "교량": [r"\bbridges?\b", r"\bviaduct\b", r"교량", r"교량건설",
              r"다리\s*(?:건설|신설|개보수|보수|확장)"],
    "철도·도시철도": [r"railway", r"\brail\b", r"\bmetro\b", r"mass rapid transit", r"\bmrt\b",
                 r"light rail", r"\btram\b", r"locomotive", r"rolling stock", r"electric multiple", r"철도", r"지하철",
                 r"도시철도", r"전동차", r"고속철", r"궤도"],
    "항만·해양": [r"\bport\b", r"harbour", r"harbor", r"\bquay\b", r"\bjetty\b", r"breakwater", r"\bmarine\b",
              r"해상교량", r"항만", r"부두", r"방파제", r"해양", r"여객선", r"선착장"],
    "공항": [r"airport", r"runway", r"baggage[- ]handling", r"공항"],
    "건축·병원·기타 인프라": [r"(?<!capacity )(?<!capacity-)(?<!nation )(?<!peace )\bbuilding\b", r"hospital", r"school",
                      r"housing", r"residential", r"university",
                      r"laboratory", r"\bcourt\b", r"prison", r"parking", r"stadium", r"museum", r"library",
                      r"customs", r"logistics cent", r"urban development", r"urban livability", r"urban resilience",
                      r"urban infrastructure", r"urban improv", r"city region", r"\btown\s+(?:hall|centre|center)\b",
                      r"\btownship\b", r"건립", r"병원", r"학교",
                      r"주택", r"청사", r"연구소", r"도서관", r"체육", r"공공건축", r"건축", r"도시개발",
                      r"도시인프라", r"스마트시티", r"타운", r"센터 건립", r"복합건물", r"문화유적",
                      r"fire station", r"nursing home", r"health cent", r"daycare", r"day-care", r"kindergarten",
                      r"multi-function", r"multifunction", r"sorting hall", r"boarding", r"college", r"accommodation",
                      r"office building", r"dormitory", r"sports hall", r"swimming", r"pre-school", r"preschool",
                      r"care home", r"city hall", r"renovation", r"new build",
                      r"brannstasjon", r"sykehjem", r"helsesenter", r"flerbrukshall", r"skole", r"barnehage",
                      r"nybygg", r"parkovac[íi]", r"stavb", r"budov", r"[šs]kola", r"nemocnice", r"rekonstrukce",
                      r"novostavba", r"v[ýy]stavba", r"budowa", r"przebudowa", r"rozbudowa", r"szpital",
                      r"szko[łl]a", r"neubau", r"sanierung", r"schule", r"krankenhaus", r"travaux de construction",
                      r"b[âa]timent", r"[ée]cole", r"h[ôo]pital", r"construcci[óo]n", r"edificio", r"escuela",
                      r"costruzione", r"scuola", r"rakennus", r"koulu", r"bygging", r"schoolgebouw",
                      r"nieuwbouw", r"rijkskantoor", r"kantoor"],
}
_SUB_RE = {sub: [re.compile(p, re.I) for p in pats] for sub, pats in _SUB_PATTERNS.items()}
_SUB_ORDER = {sub: i for i, sub in enumerate(SECTOR_SUBS)}


def _score_taxonomy(title: str, other: str) -> dict:
    scores = {}
    for sub, pats in _SUB_RE.items():
        s = 0
        for rx in pats:
            s += 3 * min(2, len(rx.findall(title)))
            s += min(2, len(rx.findall(other)))
        if s:
            scores[sub] = s
    return scores


def classify_taxonomy(title: str, other: str = "", hint: str = "") -> dict:
    """제목(가중 3) + 본문(가중 1) 키워드 점수로 대분류/세부분야/태그 산출.
    hint(출처가 준 분야 메타데이터)는 제목·본문에서 아무 단서도 못 찾았을 때만 fallback 으로 쓴다
    (힌트 문구가 다른 세부분야 태그를 덧붙이는 오염을 막기 위함).
    다중 스코프(예: 송전선+변전소)는 점수 높은 세부분야를 primary, 나머지를 sector_tags에 함께 저장."""
    title = title or ""
    other = other or ""
    scores = _score_taxonomy(title, other)
    if not scores and hint:
        scores = _score_taxonomy("", hint or "")
    if not scores:
        return {"sector_group": "복합·기타", "sector_sub": "복합·기타", "sector_tags": ["복합·기타"]}
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], _SUB_ORDER.get(kv[0], 99)))
    # primary 결정: 제목에서 가장 먼저 언급된 세부분야(동일 제목에 여러 스코프) 우선, 없으면 최고점
    first_pos = {}
    for sub, pats in _SUB_RE.items():
        if sub not in scores:
            continue
        pos = None
        for rx in pats:
            m = rx.search(title)
            if m and (pos is None or m.start() < pos):
                pos = m.start()
        if pos is not None:
            first_pos[sub] = pos
    if first_pos:
        primary = sorted(first_pos.items(), key=lambda kv: (kv[1], -scores[kv[0]], _SUB_ORDER.get(kv[0], 99)))[0][0]
    else:
        primary = ranked[0][0]
    # v3.6: 송전선과 변전소를 함께 포함하면 송전·변전(통합) — 순수 송전선은 송전, 순수 변전소/SS·스위치야드는 변전
    if primary in ("송전", "변전") and scores.get("송전", 0) > 0 and scores.get("변전", 0) > 0:
        primary = "송전·변전(통합)"
    if primary == "송전·변전(통합)":
        others = [s for s, _ in ranked if s not in ("송전", "변전")][:1]
        return {"sector_group": SUB_GROUP[primary], "sector_sub": primary,
                "sector_tags": (["송전", "변전"] + others)[:3]}
    tags = [sub for sub, _ in ranked[:3]]
    if primary not in tags:
        tags = [primary] + tags[:2]
    return {"sector_group": SUB_GROUP[primary], "sector_sub": primary, "sector_tags": tags[:3]}


_EPC_RE = re.compile(r"\bEPC\b|engineering[,\s]+procurement\s+(?:and|&)\s+construction|engineering\s+procurement\s+construction|"
                     r"설계[·\s]*구매[·\s]*시공", re.I)
_TURNKEY_RE = re.compile(r"turn[\s\-]?key|턴키", re.I)
_DB_RE = re.compile(r"design[\s\-–&]*(?:and|&)?[\s\-–]*build|design[\s\-]+and\s+construct|design\s*,?\s*build|"
                    r"design\s*,\s*(?:supply|execution|erection)|design[\s·]*시공|설계[·\s]*시공|"
                    r"plant design, supply\s*(?:&|and)?\s*install|design,\s*supply\s+and\s+install|"
                    r"design,\s*supply\s*&\s*install", re.I)


def classify_contract_type(*texts):
    """(type, basis) — 제목 우선, 없으면 본문 단서. 아무 단서 없으면 '확인 필요'."""
    for basis, txt in zip(["제목", "본문", "조달방식"], texts):
        s = txt or ""
        if not s:
            continue
        if _DB_RE.search(s):
            return "Design-Build", basis
        if _TURNKEY_RE.search(s):
            return "Turnkey", basis
        if _EPC_RE.search(s):
            return "EPC", basis
    return "확인 필요", ""


def days_until(dl: str):
    try:
        y, m, d = map(int, dl.split("-"))
        return (date(y, m, d) - today_kst()).days
    except Exception:
        return None


def compute_stage(deadline, kind="ifb"):
    """kind: 'ifb' | 'pq' | 'pin' | 'award'"""
    if kind == "award":
        return "낙찰·후속"
    if kind == "pin":
        return "사전예고·IFB 예정"
    if not deadline:
        return "입찰 중" if kind in ("ifb", "pq") else "사전예고·IFB 예정"
    d = days_until(deadline)
    if d is None:
        return "입찰 중" if kind in ("ifb", "pq") else "사전예고·IFB 예정"
    if d < 0:
        return "낙찰·후속"
    if d <= 14:
        return "마감임박"
    if kind == "pq":
        return "PQ"
    if d <= 30:
        return "마감임박"
    return "입찰 중"


def normalize_expired_stage(records):
    """마감임박 중 마감일이 이미 지난 건은 낙찰·후속으로 정리한다.
    (사전조사 등 고정 stage 로 들어온 경과 건이 마감임박에 남지 않게 — D-0~D-30 만 유지)"""
    today_s = today_kst().isoformat()
    n = 0
    for r in records or []:
        dl = r.get("deadline_date")
        if r.get("stage") == "마감임박" and dl and str(dl)[:10] < today_s:
            r["stage"] = "낙찰·후속"
            n += 1
    return n


def design_stage_from_text(text: str, default="확인 중/미공개") -> str:
    t = (text or "")
    if re.search(r"상세설계|detailed design|\bDED\b", t, re.I):
        return "상세설계"
    if re.search(r"감리|PMC|Owner'?s Engineer|Independent Engineer|Project Management Consult|PMU|PMA", t, re.I):
        return "감리·PMC"
    if re.search(r"타당성|feasibility|\bF/S\b|\bFS\b|APD|CCTP", t, re.I):
        return "타당성조사(F/S)"
    if re.search(r"\bFEED\b|기본설계|early market engagement|\bEME\b|preliminary design", t, re.I):
        return "기본설계/FEED"
    return default


def _clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _record(**kw):
    """스키마 고정 레코드."""
    tags = kw.get("sector_tags") or [kw.get("sector_sub") or "복합·기타"]
    rec = {
        "id": kw.get("id"), "source": kw.get("source"), "source_type": kw.get("source_type"),
        "title": kw.get("title") or "제목 미확인", "country": kw.get("country") or "미확인",
        "region": kw.get("region") or region_of(kw.get("country") or ""),
        "sector_group": kw.get("sector_group") or "복합·기타",
        "sector_sub": kw.get("sector_sub") or "복합·기타",
        "sector_tags": tags,
        "contract_type": kw.get("contract_type") or "확인 필요",
        "stage": kw.get("stage") or "확인 필요",
        "buyer": kw.get("buyer") or "미확인",
        "amount_display": kw.get("amount_display") or "미확인",
        "amount_usd_est": kw.get("amount_usd_est"),
        "published_date": kw.get("published_date"),
        "updated_date": kw.get("updated_date"),
        "deadline_date": kw.get("deadline_date"),
        "stale_notice": False,
        "project_status": kw.get("project_status") or "",
        "project_status_reason": kw.get("project_status_reason") or "",
        "url": kw.get("url") or "",
        "notes": kw.get("notes") or "",
        "design_stage": kw.get("design_stage") or "미확인",
        "design_contractor": kw.get("design_contractor") or "미확인",
        "design_details": kw.get("design_details") or "",
        "design_source_url": kw.get("design_source_url") or "",
    }
    return rec


# ---------------------------------------------------------------------------
# 1) EU (TED) — live API
# ---------------------------------------------------------------------------
TED_FIELDS = ["publication-number", "notice-title", "buyer-name", "buyer-country",
              "deadline-receipt-tender-date-lot", "deadline-date-lot", "total-value", "total-value-cur",
              "estimated-value-lot", "publication-date", "notice-type", "contract-nature",
              "description-lot", "place-of-performance-country-lot", "links"]


def _ted_text(d):
    """다국어 dict → 대표 문자열(영문 우선)."""
    if not d:
        return ""
    if isinstance(d, str):
        return d
    if isinstance(d, list):
        return " ".join(str(x) for x in d)
    if isinstance(d, dict):
        for k in ("eng", "en"):
            if k in d and d[k]:
                v = d[k]
                return " ".join(v) if isinstance(v, list) else str(v)
        for v in d.values():
            if v:
                return " ".join(v) if isinstance(v, list) else str(v)
    return str(d)


def fetch_ted(days_back=100, timeout=15):
    """TED Search API v3 — works + EPC/design-build/turnkey 키워드, 최근 공고."""
    since = (today_kst() - timedelta(days=days_back)).strftime("%Y%m%d")
    query = (f'contract-nature IN (works) AND publication-date >= {since} AND '
             '(FT ~ ("design-build") OR FT ~ ("design and build") OR FT ~ ("design & build") '
             'OR FT ~ epc OR FT ~ turnkey OR FT ~ "turn-key")')
    notices, page, total = [], 1, None
    while True:
        r = http_post_json(TED_API, {"query": query, "fields": TED_FIELDS, "limit": 250,
                                     "page": page, "scope": "ACTIVE"}, timeout=timeout)
        d = r.json()
        total = d.get("totalNoticeCount", 0)
        notices.extend(d.get("notices", []))
        if len(notices) >= total or page >= 4 or not d.get("notices"):
            break
        page += 1

    today_s = today_kst().isoformat()
    recs = []
    for n in notices:
        nt = (n.get("notice-type") or "").lower()
        deadline = None
        for f in ("deadline-receipt-tender-date-lot", "deadline-date-lot"):
            v = n.get(f)
            if isinstance(v, list) and v:
                deadline = parse_iso_date(v[0])
                break
            if isinstance(v, str) and v:
                deadline = parse_iso_date(v)
                break
        is_call = nt.startswith("cn")
        is_pin = nt.startswith("pin")
        if not (is_call or is_pin):
            continue
        if is_call and (not deadline or deadline < today_s):
            continue
        title = _ted_text(n.get("notice-title"))
        desc = _ted_text(n.get("description-lot"))
        buyer = _ted_text(n.get("buyer-name")) or "미확인"
        cc = (n.get("buyer-country") or [None])[0]
        country = norm_country(cc)
        pub = parse_iso_date(n.get("publication-date"))
        # 금액
        amount_display, usd = "미확인", None
        cur = (n.get("total-value-cur") or [None])[0]
        val = None
        ev = n.get("estimated-value-lot")
        if isinstance(ev, list) and ev:
            val = ev[0]
        if val in (None, ""):
            tv = n.get("total-value")
            if tv not in (None, ""):
                val = tv
        if val not in (None, ""):
            try:
                fval = float(val)
                amount_display = make_amount_display(fval, cur) + " (추정)"
                if cur and cur.upper() in FX_TO_USD:
                    usd = round(fval * FX_TO_USD[cur.upper()])
            except (TypeError, ValueError):
                amount_display = str(val)[:40]
        ctype, basis = classify_contract_type(title, desc)
        tax = classify_taxonomy(title, desc[:400])
        url = ""
        links = n.get("links") or {}
        if isinstance(links, dict) and isinstance(links.get("html"), dict):
            url = links["html"].get("ENG") or next(iter(links["html"].values()), "")
        if not url:
            url = f"https://ted.europa.eu/en/notice/-/detail/{n.get('publication-number')}"
        kind = "pin" if is_pin else ("pq" if ("prequalification" in title.lower() or "prequalification" in desc.lower()) else "ifb")
        stage = compute_stage(deadline, kind)
        notes = f"EU TED {nt}"
        if basis:
            notes += f" · 계약방식 단서: {basis}"
        notes += f" · 게시 {pub or '미확인'}"
        if is_pin:
            notes += " · 사전정보공고(PIN)"
        recs.append(_record(
            id="t-" + str(n.get("publication-number")), source="EU (TED)", source_type="live_api",
            title=_clip(title, 170), country=country,
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=stage,
            buyer=_clip(buyer, 80), amount_display=amount_display, amount_usd_est=usd,
            published_date=pub, updated_date=pub, deadline_date=deadline, url=url, notes=_clip(notes, 120),
            design_stage="확인 중/미공개" if ctype in ("Design-Build", "Turnkey", "EPC") else "미확인",
            design_contractor="미확인", design_details="", design_source_url=""))
    status = {"source": "EU (TED)", "status": "ok", "count": len(recs),
              "message": f"TED Search API v3 · 조회 {len(notices)}건 중 진행 중 공고 {len(recs)}건"}
    return recs, status


# ---------------------------------------------------------------------------
# 2) ADB — live API (SearchStax, ADB 공개 Tenders 페이지가 쓰는 인덱스)
# ---------------------------------------------------------------------------
# v2.1 검증 보정: 공개 원문·교차 확인으로 확정된 사실만 반영(추정 없음)
#   49450-043 통가: 패키지1 = 33kV 연결(약 12km, Fualu~Popua) + 11kV 피더 약 7.5km 개량, 2026-12 입찰 예정
#   - ADB 증여 약정 US$2.1M(2024-11-20, ADB record) / 발주처 Ministry of Finance·TPL
#   - 공고 갱신일 2026-10-19 (DevelopmentAid 공고 목록 "Last update: Oct 19, 2026", 첨부 2026-10-18)
VERIFIED_OVERRIDES = {
    "49450-043": {
        "sector_group": "전력·에너지", "sector_sub": "송전·변전(통합)", "sector_tags": ["송전", "변전", "배전"],
        "buyer": "Ministry of Finance / Tonga Power Limited (TPL)",
        "amount_display": "ADB 증여 $2.1M (참고)",
        "updated_date": "2026-10-19",
        "notes": "ADB 사전공지 · 49450-043 · 33kV 12km+11kV 7.5km 개량, 2026-12 입찰예정 · 갱신 2026-10-19",
    },
}


def apply_verified_overrides(recs):
    n = 0
    for r in recs or []:
        if r.get("source") != "ADB":
            continue
        blob = f"{r.get('title', '')} {r.get('notes', '')} {r.get('url', '')}"
        for pno, ov in VERIFIED_OVERRIDES.items():
            if pno in blob:
                for k, v in ov.items():
                    r[k] = v
                n += 1
                break
    return n


# ---------------------------------------------------------------------------
# v3.6 (2026-12-23): 세부분야 재분류 — 도로/교량, 하수/폐수처리 분리 · 송전·변전(통합) 신설
#   · 대표 분야(sector_sub) 1개 기준 · 위 원문 확인 결과(오분류 교정 포함)를 자동 갱신에서도 고정한다.
#   · 매칭: 레코드 id exact → (ADB 등 id가 바뀔 수 있는 건) 참조 문자열(프로젝트 번호·공고 파일명) 부분일치
# ---------------------------------------------------------------------------
SECTOR_OVERRIDES_36 = {
    # v4.0: World Bank — Eastern Türkiye Middle Corridor Railway(전철화 포함) → 철도·도시철도(배전 오분류 교정)
    'wb-OP00476726': ('철도·도시철도', ['철도·도시철도', '배전']),
    't-645520-2026': ('건축·병원·기타 인프라', ['건축·병원·기타 인프라', '교량', '도로']),
    't-659550-2026': ('철도·도시철도', ['철도·도시철도', '교량']),
    't-795153-2026': ('폐수처리', ['폐수처리', '상수·정수', '폐기물·환경 플랜트']),
    't-831812-2026': ('하수', ['하수', '건축·병원·기타 인프라', '도로']),
    't-835604-2026': ('교량', ['교량']),
    't-836188-2026': ('화력·복합발전', ['화력·복합발전']),
    't-841829-2026': ('변전', ['변전', '송전']),
    't-857393-2026': ('하수', ['하수']),
    't-866965-2026': ('교량', ['교량', '도로']),
    't-871026-2026': ('하수', ['하수']),
    't-873052-2026': ('화력·복합발전', ['화력·복합발전']),
    't-873976-2026': ('하수', ['하수']),
    'e-46947597': ('폐수처리', ['폐수처리']),
    'e-45743808': ('폐수처리', ['폐수처리']),
    'd-117209': ('교량', ['교량']),
    'd-116003': ('교량', ['교량']),
    'd-115283': ('하수', ['하수']),
    'd-111342': ('교량', ['교량']),
    'd-111170': ('도로', ['도로']),
    'd-111127': ('교량', ['교량']),
    'd-110392': ('도로', ['도로', '건축·병원·기타 인프라']),
    'd-110322': ('도로', ['도로']),
    'p-tnd-1': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-3': ('변전', ['변전']),
    'p-tnd-6': ('변전', ['변전']),
    'p-tnd-7': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-8': ('송전·변전(통합)', ['송전', '변전', '배전']),
    'p-tnd-9': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-11': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-16': ('변전', ['변전']),
    'p-tnd-17': ('송전', ['송전']),
    'p-tnd-18': ('변전', ['변전']),
    'p-tnd-19': ('변전', ['변전']),
    'p-tnd-20': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-21': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-23': ('변전', ['변전']),
    'p-tnd-26': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-28': ('송전', ['송전']),
    'p-tnd-29': ('송전', ['송전']),
    'p-tnd-32': ('송전·변전(통합)', ['송전', '변전']),
    'p-tnd-33': ('변전', ['변전']),
    'p-tnd-35': ('송전·변전(통합)', ['송전', '변전']),
    'p-edcf-1': ('송전·변전(통합)', ['송전', '변전']),
    'p-edcf-3': ('송전·변전(통합)', ['송전', '변전']),
    'p-edcf-4': ('변전', ['변전']),
    'p-edcf-5': ('송전·변전(통합)', ['송전', '변전']),
    'p-edcf-6': ('송전·변전(통합)', ['송전', '변전']),
    'p-edcf-7': ('변전', ['변전']),
    'p-edcf-8': ('변전', ['변전']),
    'p-edcf-9': ('송전', ['송전']),
    'p-edcf-13': ('송전·변전(통합)', ['송전', '변전']),
    'p-syc-2': ('폐기물·환경 플랜트', ['폐기물·환경 플랜트']),
    'p-syc-4': ('송전·변전(통합)', ['송전', '변전', '배전']),
    'p-syc-11': ('건축·병원·기타 인프라', ['건축·병원·기타 인프라', '도로', '하수']),
    'p-syc-13': ('도로', ['도로', '교량', '항만·해양']),
    'p-isl-22': ('상수·정수', ['상수·정수', '하수']),
}
SECTOR_OVERRIDES_36_BY_REF = [
    ('프로젝트 53389-001', '상수·정수', ['상수·정수', '하수']),
    ('프로젝트 58014-001', '도로', ['도로']),
    ('프로젝트 57004-001', '도로', ['도로']),
    ('프로젝트 47279-002', '도로', ['도로']),
    ('프로젝트 59176-001', '교량', ['교량']),
    ('프로젝트 59176-001', '교량', ['교량']),
    ('프로젝트 48078-001', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 43464-027', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 51137-001', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 51122-002', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 50020-002', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 49370-002', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 51137-003', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 51236-001', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 53324-001', '송전·변전(통합)', ['송전', '변전']),
    ('프로젝트 54107-002', '송전·변전(통합)', ['송전', '변전']),
    ('56306-001', '송전·변전(통합)', ['송전', '변전']),
    ('49450-043', '송전·변전(통합)', ['송전', '변전', '배전']),
    ('프로젝트 52322-004', '송전·변전(통합)', ['송전', '변전']),
]


def apply_sector_overrides(recs):
    n = 0
    for r in recs or []:
        hit = SECTOR_OVERRIDES_36.get(r.get("id"))
        if hit is None:
            blob = f"{r.get('title', '')} {r.get('notes', '')} {r.get('url', '')}"
            for ref, sub, tags in SECTOR_OVERRIDES_36_BY_REF:
                if ref in blob:
                    hit = (sub, tags)
                    break
        if hit:
            sub, tags = hit
            r["sector_sub"] = sub
            r["sector_tags"] = list(tags)
            r["sector_group"] = SUB_GROUP[sub]
            n += 1
    return n


_ADB_EXCLUDE = re.compile(
    r"\bERP\b|SAP|locomotive|rolling stock|EMU|electric multiple|textbook|learning material|furniture|"
    r"office equipment|vehicle|buses|ambulance|medical equipment|teaching|training equipment|computer|"
    r"server|software license|shipping asset|vessel|aircraft|tires|tire|pumps? supply|"
    r"Procurement of \d|supply of \d|Supply of equipment|skills development|early warning|technical and vocational|"
    r"\bSTEM\b|Fiscal and Investment Resilience|Sustainable Operation of|market sounding|request for information|"
    r"\bRFI\b", re.I)
_ADB_SECTOR_HINT = {
    "Water and other urban infrastructure and services": "water supply wastewater",
    "Agriculture, natural resources and rural development": "irrigation water resources",
    "Health": "hospital health building", "Education": "school education building",
    "Energy": "energy power electricity",
}


def _adb_doc_country(d):
    for k in ("tm_X3b_en_country", "sm_fct_country"):
        v = d.get(k)
        if isinstance(v, list) and v and v[0]:
            return v[0]
    return ""


def fetch_adb(timeout=18):
    hd = {"Accept": "application/json", "Authorization": f"token {ADB_SEARCH_TOKEN}"}
    params = {
        "q": "*",
        "fq": ['ss_fct_group:"goods"', 'sm_fct_status:"Active"'],
        "rows": 400, "start": 0, "model": "Default", "language": "en", "fl": "*",
        "sort": "ds_date_closing desc",
    }
    r = _http_request("GET", ADB_SEARCH_URL, params=params, headers=hd, timeout=timeout)
    r.raise_for_status()
    docs = r.json().get("response", {}).get("docs", [])

    seen, recs = set(), []
    for d in docs:
        ntype = (d.get("sm_fct_type") or [""])[0]
        title = (d.get("tm_X3b_en_title") or [""])[0].strip()
        proj_no = (d.get("tm_X3b_en_project_number") or [""])[0].strip()
        proj_title = (d.get("tm_X3b_en_project_title") or [""])[0].strip()
        country_raw = _adb_doc_country(d)
        sector_raw = (d.get("sm_fct_sector") or [""])[0]
        if not title:
            continue
        if ntype == "Invitation for Bids":
            if _ADB_EXCLUDE.search(title) and not re.search(r"design|works|construction", title, re.I):
                continue
            kind = "ifb"
        elif ntype == "Advance Notice":
            if sector_raw != "Energy":
                continue
            kind = "pin"
        else:
            continue
        key = re.sub(r"\W+", "", (proj_no + "|" + title).lower())[:48]
        if key in seen:
            continue
        seen.add(key)

        deadline_raw = d.get("ds_date_closing") or d.get("ss_closing_date_formatted")
        deadline = parse_dmy(deadline_raw)
        pub = parse_iso_date(d.get("ds_date_posted"))
        path = d.get("ss_file_url") or d.get("ss_url") or ""
        url = ("https://www.adb.org" + path) if path.startswith("/") else path
        country = norm_country(country_raw) if country_raw else "미확인"
        ctype, basis = classify_contract_type(title, proj_title)
        note_title = title if title.lower() == proj_title.lower() else f"{title} — {proj_title}" if proj_title else title
        hint = _ADB_SECTOR_HINT.get(sector_raw, "") + " " + (d.get("tm_X3b_en_sector") or [""])[0]
        tax = classify_taxonomy(title + " " + proj_title, "", hint=hint)
        stage = compute_stage(deadline, kind)
        notes = f"ADB {ntype}"
        if proj_no and proj_no not in title:
            notes += f" · 프로젝트 {proj_no}"
        if kind == "pin":
            notes += " · 사전 입찰공지(Advance Notice) — 세부 패키지는 원문 PDF"
        if basis:
            notes += f" · 계약방식 단서: {basis}"
        recs.append(_record(
            id="a-" + key[:20], source="ADB", source_type="live_api",
            title=_clip(note_title, 165), country=country,
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=stage,
            buyer="미확인 (ADB 발주처 정보는 원문 PDF)", amount_display="미확인", amount_usd_est=None,
            published_date=pub, deadline_date=deadline, url=url, notes=_clip(notes, 120),
            design_stage="확인 중/미공개" if ctype != "확인 필요" else "미확인",
            design_contractor="미확인", design_details="", design_source_url=""))
    apply_verified_overrides(recs)
    status = {"source": "ADB", "status": "ok" if recs else "partial", "count": len(recs),
              "message": f"ADB Tenders 검색 인덱스(SearchStax) · Active {len(docs)}건 중 works/Energy 발주 {len(recs)}건"}
    return recs, status


# ---------------------------------------------------------------------------
# 3) EBRD — live web (ECEPP 공개 목록)
# ---------------------------------------------------------------------------
def _parse_ecepp_rows(page_html):
    body = page_html[page_html.find("<tbody>"): page_html.find("</tbody>")]
    rows = re.findall(r"<tr>(.*?)</tr>", body, flags=re.S)
    out = []
    for r in rows:
        tds = re.findall(r"<td[^>]*>(.*?)</td>", r, flags=re.S)
        if len(tds) < 6:
            continue
        texts = [html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", td))).strip() for td in tds]
        link_m = re.search(r'viewNotice\.html\?displayNoticeId=(\d+)', tds[0])
        hidden = texts[-1]
        parsed = {}
        if hidden.startswith("["):
            # 형식: [project, pid, country, exercise title, notice_id, ptype, method, buyer, sector, notice_type]
            # 제목·발주처에 쉼표가 있어도 안전하도록 notice_id + ptype 경계로 오른쪽을 먼저 잘라낸다
            inner = hidden[1:-1] if hidden.endswith("]") else hidden[1:]
            mk = re.search(r",\s*(\d{4,}),\s*(Works|Goods|Consultancy),\s*", inner)
            if mk:
                nid, ptype = mk.group(1), mk.group(2)
                left = inner[:mk.start()]
                right = inner[mk.end():]
                ltoks = [t.strip() for t in left.split(", ")]
                idx = None
                for i, t in enumerate(ltoks):
                    if re.fullmatch(r"\d+|N/A|n/a|0|-", t):
                        idx = i
                        break
                if idx is None:
                    idx = 1 if len(ltoks) > 2 else 0
                proj = ", ".join(ltoks[:idx])
                pid = ltoks[idx] if idx < len(ltoks) else ""
                country = ltoks[idx + 1] if idx + 1 < len(ltoks) else ""
                ex = ", ".join(ltoks[idx + 2:]) if idx + 2 < len(ltoks) else ""
                rtoks = [t.strip() for t in right.split(", ") if t.strip()]
                ntype = rtoks[-1] if rtoks else ""
                sector = rtoks[-2] if len(rtoks) > 1 else ""
                method = rtoks[0] if len(rtoks) > 2 else ""
                buyer = ", ".join(rtoks[1:-2]) if len(rtoks) > 3 else ""
                parsed = {"proj": proj, "pid": pid, "country": country, "ex": ex, "nid": nid,
                          "ptype": ptype, "method": method, "buyer": buyer, "sector": sector, "ntype": ntype}
        out.append({
            "title": texts[0], "notice_type": texts[1], "exercise": texts[2], "published": texts[3],
            "closing": texts[4], "state": texts[5], "display_id": link_m.group(1) if link_m else None,
            "parsed": parsed, "hidden": hidden,
        })
    return out


def _fetch_ecepp_detail(display_id, timeout=8):
    try:
        r = http_get(EBRD_DETAIL_URL.format(display_id), timeout=timeout)
        txt = strip_tags(r.text)
        def grab(label, nxt):
            m = re.search(re.escape(label) + r"\s*:?\s*(.*?)\s*(?=" + nxt + r")", txt)
            return m.group(1).strip() if m else ""
        return {
            "description": grab("Procurement Exercise Description:", "Type of Procurement:"),
            "client": grab("Client Name:", "ECEPP ID:"),
            "method": grab("Procurement Method:", "Business Sector:"),
            "sector": grab("Business Sector:", "Notice Type:"),
            "notice_type": grab("Notice Type:", "Publication Date:"),
            "closing": grab("Closing Date:", "Opportunity Status"),
        }
    except Exception:
        return {}


def fetch_ebrd(timeout=10, with_detail=True, retries=1, cache_path=None, detail_timeout=8):
    html_text, used_cache, last_err = None, False, None
    for attempt in range(retries + 1):
        try:
            html_text = http_get(EBRD_LIST_URL, timeout=timeout).text
            break
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(1.0)
    if html_text is None and cache_path and os.path.exists(cache_path):
        try:
            html_text = open(cache_path, encoding="utf-8", errors="ignore").read()
            used_cache = True
        except Exception:
            html_text = None
    if html_text is None:
        raise last_err if last_err else RuntimeError("EBRD ECEPP 수집 실패")
    if cache_path and not used_cache:
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                f.write(html_text)
        except Exception:
            pass
    rows = _parse_ecepp_rows(html_text)
    open_works = []
    for row in rows:
        if row["state"] != "Open":
            continue
        p = row["parsed"]
        if p.get("ptype") != "Works":
            continue
        open_works.append(row)

    details = {}
    if with_detail and open_works and not used_cache:
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(_fetch_ecepp_detail, row["display_id"], detail_timeout): row
                    for row in open_works if row["display_id"]}
            for f in as_completed(futs):
                row = futs[f]
                try:
                    details[row["display_id"]] = f.result()
                except Exception:
                    details[row["display_id"]] = {}

    recs = []
    for row in open_works:
        p = row["parsed"]
        det = details.get(row["display_id"], {}) or {}
        title = row["title"] or p.get("ex") or ""
        desc = det.get("description") or ""
        country = norm_country(p.get("country") or "")
        buyer = det.get("client") or p.get("buyer") or "미확인"
        sector_hint = det.get("sector") or p.get("sector") or ""
        ntype = row["notice_type"] or p.get("ntype") or ""
        deadline = parse_dmy(row["closing"])
        pub = parse_dmy(row["published"])
        ctype, basis = classify_contract_type(title, desc, det.get("method") or p.get("method") or "")
        tax = classify_taxonomy(title, desc[:300], hint=sector_hint)
        kind = "pq" if "prequalification" in ntype.lower() else "ifb"
        stage = compute_stage(deadline, kind)
        url = EBRD_DETAIL_URL.format(row["display_id"]) if row["display_id"] else EBRD_LIST_URL
        notes = f"EBRD ECEPP {ntype}"
        if basis:
            notes += f" · 계약방식 단서: {basis}"
        dstage = "확인 중/미공개"
        ddetail = _clip(desc, 110) if desc else ""
        recs.append(_record(
            id="e-" + str(p.get("nid") or row["display_id"]), source="EBRD", source_type="live_web",
            title=_clip(title, 165), country=country,
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=stage,
            buyer=_clip(buyer, 80), amount_display="미확인 (ECEPP 공고 비공개)", amount_usd_est=None,
            published_date=pub, updated_date=pub, deadline_date=deadline, url=url, notes=_clip(notes, 120),
            design_stage=dstage, design_contractor="미확인", design_details=ddetail, design_source_url=""))
    status = {"source": "EBRD", "status": "partial" if used_cache else "ok", "count": len(recs),
              "message": (f"EBRD ECEPP 공고목록 {len(rows)}건 중 Open·Works {len(recs)}건"
                          + (" (ECEPP 접속 실패 → 당일 캐시 사용)" if used_cache else ""))}
    return recs, status


# ---------------------------------------------------------------------------
# 4) EDCF — live web (edcfkorea.go.kr 입찰공고)
# ---------------------------------------------------------------------------
_EDCF_EXCL = re.compile(r"용역|컨설턴트|F/S|타당성|사후평가|\bPMA\b|평가|기자재|구매사업|차량|버스|항공기|"
                        r"장비|공급사업|시스템\s*확장|연구|교육|모집|목록\s*공개")
_EDCF_FIELD_HINT = {
    "에너지": "energy power transmission substation", "교통": "transport road rail bridge airport",
    "환경·위생": "water supply wastewater environment", "보건·의료": "hospital health building",
    "IT": "it digital system", "인적자원개발": "education school", "기타": "infrastructure",
}
_EDCF_WORKS = re.compile(r"본구매|공사|건설|건립|개선사업|개보수|확장|구축|조성|도로|교량|철도|하수|상수|관개|전력|"
                         r"항만|공항|현대화|정비|개량|우회도로|개선\s*사업")


def _parse_edcf_list(page_html):
    items = re.findall(r'<div class="notice-list-item">(.*?)(?=<div class="notice-list-item">|<div class="paging")',
                       page_html, flags=re.S)
    out = []
    for it in items:
        spans = {}
        for t, body in re.findall(r'<span[^>]*title="([^"]+)"[^>]*>(.*?)</span>', it, flags=re.S):
            spans[t] = html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))).strip()
        href_m = re.search(r'href="([^"]*HPHFFE066M01[^"]*)"', it)
        bid_m = re.search(r"boardid=(\d+)", href_m.group(1)) if href_m else None
        out.append({
            "no": spans.get("번호", ""), "kind": spans.get("분류", ""), "field": spans.get("사업분야", ""),
            "country": spans.get("국가", ""), "title": spans.get("사업명", ""), "posted": spans.get("공고일", ""),
            "boardid": bid_m.group(1) if bid_m else None,
        })
    return out


def _fetch_edcf_detail(boardid, timeout=12):
    try:
        r = http_get(EDCF_BID_DETAIL.format(boardid), timeout=timeout)
        txt = strip_tags(r.text)
        i = txt.rfind("등록일")
        seg = txt[i: i + 6000] if i >= 0 else txt
        m = re.search(r"조회수\s*\d+\s*(.*?)(?:이전글|다음글|목록\s+07242)", seg, flags=re.S)
        body = m.group(1).strip() if m else ""
        deadline = None
        for pat in (r"입찰\s*마감(?:일시|일|기한)?\s*[:：]\s*(.{0,50})",
                    r"제출\s*마감(?:일시|일)?\s*[:：]\s*(.{0,50})",
                    r"마감(?:일시|기한|일)?\s*[:：]\s*(.{0,50})"):
            mm = re.search(pat, body)
            if mm:
                deadline = parse_kr_date(mm.group(1))
                if deadline:
                    break
        pub_m = re.search(r"등록일\s*(\d{4})\.(\d{2})\.(\d{2})", seg)
        pub = f"{pub_m.group(1)}-{pub_m.group(2)}-{pub_m.group(3)}" if pub_m else None
        return {"body": body, "deadline": deadline, "published": pub}
    except Exception:
        return {}


def fetch_edcf(timeout=20, days_back=None, detail_timeout=12, detail_workers=6, detail_max=None):
    params = {"boardtypeid": "162", "currentpage": "1", "pagesize": "100"}
    r = http_get(EDCF_BID_LIST, params=params, timeout=timeout)
    items = _parse_edcf_list(r.text)
    today_s = today_kst().isoformat()
    cand = []
    # allow both 개도국발주사업 and EDCF발주사업 게시글 (컨설팅/용역은 _EDCF_EXCL로 제외)
    for it in items:
        if not it["kind"]:
            continue
        if not it["title"] or not _EDCF_WORKS.search(it["title"]):
            continue
        if _EDCF_EXCL.search(it["title"]):
            continue
        posted = parse_dmy(it["posted"]) or (it["posted"] or "").replace(".", "-")
        if posted and posted < "2025-01-01":
            continue
        cand.append((it, posted))

    details = {}
    detail_cand = cand if detail_max is None else cand[:detail_max]
    with ThreadPoolExecutor(max_workers=detail_workers) as ex:
        futs = {ex.submit(_fetch_edcf_detail, it["boardid"], detail_timeout): it
                for it, _ in detail_cand if it["boardid"]}
        for f in as_completed(futs):
            it = futs[f]
            try:
                details[it["boardid"]] = f.result()
            except Exception:
                details[it["boardid"]] = {}
    # 상세 조회 실패({}) 건은 1~2회 재시도 — SSL 핸드셰이크 타임아웃 등 일시 실패로
    # 마감일을 못 읽어 마감 지난 공고가 '마감일 미확인'으로 유입되는 것을 막는다.
    for _attempt in range(2):
        miss = [it for it, _ in detail_cand if it["boardid"] and not details.get(it["boardid"])]
        if not miss:
            break
        time.sleep(1.0)
        with ThreadPoolExecutor(max_workers=max(1, min(4, len(miss)))) as ex:
            futs = {ex.submit(_fetch_edcf_detail, it["boardid"], detail_timeout + 4): it for it in miss}
            for f in as_completed(futs):
                it = futs[f]
                try:
                    details[it["boardid"]] = f.result()
                except Exception:
                    details[it["boardid"]] = {}

    recs = []
    for it, posted in cand:
        det = details.get(it["boardid"], {}) or {}
        deadline = det.get("deadline")
        if deadline and deadline < today_s:
            continue  # 마감된 공고는 live 목록에서 제외(사전조사 항목으로 보완)
        pub = det.get("published") or posted
        body = det.get("body") or ""
        ctype, basis = classify_contract_type(it["title"], body)
        tax = classify_taxonomy(it["title"], body[:300], hint=_EDCF_FIELD_HINT.get(it["field"], it["field"]))
        stage = compute_stage(deadline, "ifb")
        url = EDCF_BID_DETAIL.format(it["boardid"])
        title = it["title"]
        notes = f"EDCF {it['kind']} · {it['field'] or '분야 미확인'}"
        if not deadline:
            notes += " · 마감일 미확인(본문 확인 필요)"
        if basis:
            notes += f" · 계약방식 단서: {basis}"
        dstage = "확인 중/미공개"
        recs.append(_record(
            id="d-" + str(it["boardid"] or it["no"]), source="EDCF", source_type="live_web",
            title=_clip(title, 165),
            country=norm_country(it["country"]) if it["country"] else next((k for k in sorted(REGION_BY_KO, key=len, reverse=True) if title.startswith(k)), "미확인"),
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=stage, buyer="미확인 (수원국 발주기관 — 원문 참조)",
            amount_display="미확인", amount_usd_est=None, published_date=pub, updated_date=pub, deadline_date=deadline,
            url=url, notes=_clip(notes, 120), design_stage=dstage, design_contractor="미확인",
            design_details="", design_source_url=""))
    status = {"source": "EDCF", "status": "ok", "count": len(recs),
              "message": f"EDCF 입찰공고 최근 100건 중 진행 중 works 공고 {len(recs)}건 "
                         f"(MDB 입찰정보 게시판은 컨설턴트풀 로그인 필요로 제외)"}
    return recs, status


# ---------------------------------------------------------------------------
# 6) World Bank — live API (search.worldbank.org/api/v2/procnotices, 공개 JSON)
# ---------------------------------------------------------------------------
_WB_API = "https://search.worldbank.org/api/v2/procnotices"
_WB_DETAIL = "https://projects.worldbank.org/en/projects-operations/procurement-detail/{}"
_WB_QUERIES = ["EPC", "design and build", "substation", "transmission line", "power plant",
               "solar power", "road construction", "bridge construction", "water supply",
               "wastewater", "water treatment plant", "railway", "port", "airport",
               "irrigation", "dam"]
_WB_OPEN_TYPES = ("Invitation for Bids", "Invitation for Prequalification", "Request for Bids",
                  "General Procurement Notice")
_WB_REGION_KO = {
    "western balkans": "서부발칸", "eastern and southern africa": "동부·남부아프리카",
    "central asia": "중앙아시아", "western and central africa": "서부·중부아프리카",
    "eastern africa": "동부아프리카", "western africa": "서부아프리카", "southern africa": "남부아프리카",
    "middle east": "중동", "latin america": "중남미", "africa": "아프리카", "asia": "아시아",
}


def _wb_country(v):
    s = str(v or "").strip()
    if s.lower() in _WB_REGION_KO:
        return _WB_REGION_KO[s.lower()]
    return norm_country(s)


def _parse_wb_date(s):
    """'16-Dec-2026' → '2026-12-16'."""
    try:
        return datetime.strptime(str(s).strip(), "%d-%b-%Y").date().isoformat()
    except Exception:
        return parse_iso_date(s)


def _wb_one_query(q, timeout):
    params = {"format": "json", "rows": 100, "srt": "noticedate", "order": "desc",
              "procurement_group": "CW", "qterm": q}
    return http_get(_WB_API, params=params, timeout=timeout).json()


def fetch_worldbank(days_back=90, timeout=15, max_records=12, workers=6):
    """World Bank procurement notices API — 최근 CW(공사) 공고 중 EPC/Design-Build·인프라."""
    today_s = today_kst().isoformat()
    cutoff = (today_kst() - timedelta(days=days_back)).isoformat()
    raw, errs = {}, 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_wb_one_query, q, timeout): q for q in _WB_QUERIES}
        for f in as_completed(futs):
            try:
                raw[futs[f]] = f.result()
            except Exception:
                errs += 1
    if not raw:
        raise RuntimeError("World Bank procnotices API 조회 실패(모든 키워드 요청 오류)")
    scanned, cands = 0, {}
    for q, d in raw.items():
        for n in (d.get("procnotices") or []):
            scanned += 1
            nt = (n.get("notice_type") or "").strip()
            if nt not in _WB_OPEN_TYPES:
                continue
            nd = _parse_wb_date(n.get("noticedate"))
            if not nd or nd < cutoff:
                continue
            dl = parse_iso_date(n.get("submission_deadline_date")) or None
            if nt != "General Procurement Notice" and dl and dl < today_s:
                continue
            bid = strip_tags(n.get("bid_description") or "")
            proj = strip_tags(n.get("project_name") or "")
            if not bid:
                continue
            tax = classify_taxonomy(bid, proj[:400])
            ctype, basis = classify_contract_type(bid, proj, n.get("procurement_method_name") or "")
            if tax["sector_sub"] == "복합·기타" and ctype == "확인 필요":
                continue
            nid = n.get("id")
            if not nid or nid in cands:
                continue
            cands[nid] = {"n": n, "nt": nt, "nd": nd, "dl": dl, "bid": bid, "proj": proj,
                          "tax": tax, "ctype": ctype, "basis": basis}
    def _rk(kv):
        c = kv[1]
        ct_rank = 0 if c["ctype"] in ("EPC", "Design-Build", "Turnkey") else 1
        grp_rank = {"전력·에너지": 0, "교통·인프라": 1, "플랜트·환경": 2}.get(c["tax"]["sector_group"], 3)
        return (ct_rank, grp_rank, c["dl"] or "9999", c["nd"])
    picked = sorted(cands.items(), key=_rk)[:max_records]
    picked.sort(key=lambda kv: (kv[1]["dl"] or "9999", kv[1]["nd"]))
    recs = []
    for nid, c in picked:
        n = c["n"]
        ctype = c["ctype"]
        kind = "pq" if "prequalification" in c["nt"].lower() else ("pin" if "General" in c["nt"] else "ifb")
        stage = compute_stage(c["dl"], kind)
        notes = f"World Bank procnotices · {c['nt']} · {n.get('project_id') or ''}"
        if c["basis"]:
            notes += f" · 계약방식 단서: {c['basis']}"
        recs.append(_record(
            id="wb-" + str(nid), source="World Bank", source_type="live_api",
            title=_clip(c["bid"], 170), country=_wb_country(n.get("project_ctry_name")),
            sector_group=c["tax"]["sector_group"], sector_sub=c["tax"]["sector_sub"],
            sector_tags=c["tax"]["sector_tags"], contract_type=ctype, stage=stage,
            buyer=_clip(n.get("contact_organization") or "미확인", 80),
            amount_display="미확인 (공고 비공개)", amount_usd_est=None,
            published_date=c["nd"], updated_date=c["nd"], deadline_date=c["dl"],
            url=_WB_DETAIL.format(nid), notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if ctype in ("EPC", "Design-Build", "Turnkey") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    status = {"source": "World Bank", "status": "ok" if not errs else "partial", "count": len(recs),
              "message": (f"World Bank procnotices API(공개 JSON) · CW 키워드 {len(_WB_QUERIES)}개 조회 {scanned}건 → "
                          f"최근 {days_back}일 진행 중 EPC·인프라 {len(cands)}건 중 {len(recs)}건"
                          + (f" (키워드 조회 {errs}개 실패)" if errs else ""))}
    return recs, status


# ---------------------------------------------------------------------------
# 7) IDB — live API (data.iadb.org CKAN datastore, 공개 공고 데이터셋)
# ---------------------------------------------------------------------------
_IDB_CKAN = "https://data.iadb.org/api/3/action/datastore_search"
_IDB_RES = "856aabfd-2c6a-48fb-a8b8-19f3ff443618"   # IDB Project procurement bidding notices (open data)
_IDB_SECTORS = {"ENERGY", "TRANSPORT", "WATER AND SANITATION", "URBAN DEVELOPMENT AND HOUSING",
                "ENVIRONMENT AND NATURAL DISASTERS"}
_IDB_EXCL = re.compile(r"volqueta|retroexcavadora|ambulancia|veh[ií]culos?\b|mobiliario|muebles\b|"
                       r"computador|servidor(?:es)?\b|licencias? de software|equipos? de oficina", re.I)
# 스페인어·포르투갈어 제목을 분류기(영문 패턴)가 읽을 수 있게 핵심 어휘만 영문화
_IDB_ES_EN = [
    (r"\bsubestaci[oó]n(?:es)?\b|\bsubesta[cç][aã]o\b|\bsubesta[cç][oõ]es\b", " substation "),
    (r"\bl[ií]neas? de transmisi[oó]n\b|\blinhas? de transmiss[aã]o\b", " transmission line "),
    (r"\btransmisi[oó]n\b|\btransmiss[aã]o\b", " transmission "),
    (r"\btransformador(?:es)?\b", " transformer "),
    (r"\bplantas? de tratamiento de aguas residuales\b|\bptar\b", " wastewater treatment plant "),
    (r"\bplantas? de tratamiento de agua potable\b|\bptap\b", " water treatment plant "),
    (r"\btratamiento de aguas?\b|\btratamento de [aá]gua\b", " water treatment plant "),
    (r"\bagua potable\b|\b[aá]gua pot[aá]vel\b|\bacueducto\b|\babastecimento de [aá]gua\b", " water supply "),
    (r"\balcantarillado\b|\bsaneamiento\b|\besgoto\b", " sewerage "),
    (r"\bcarreteras?\b|\brodovias?\b|\bcorredor(?:es)? vial(?:es)?\b|\brutas?\b", " road "),
    (r"\bpavimenta\w*\b|\basfalto\b", " road construction "),
    (r"\bpuentes?\b|\bponte\b", " bridge "),
    (r"\bferrocarril(?:es)?\b|\bferrovia\b|\bv[ií]a f[eé]rrea\b|\btren(?:es)?\b", " railway "),
    (r"\baeropuerto\b|\baeroporto\b", " airport "),
    (r"\bpuertos?\b|\bporto\b", " port "),
    (r"\bsolar\b", " solar "),
    (r"\be[oó]lic\w*\b", " wind "),
    (r"\bhidroel[eé]ctric\w*\b|\bhidrel[eé]tric\w*\b", " hydropower "),
    (r"\bcentral(?:es)? el[eé]ctrica\b|\bplanta(?:s)? de generaci[oó]n\b|\busina\b", " power plant "),
    (r"\brelleno sanitario\b|\bresiduos s[oó]lidos\b|\bres[ií]duos s[oó]lidos\b", " solid waste "),
    (r"\bhospital(?:es)?\b", " hospital "),
    (r"\bescuelas?\b|\bcolegios?\b", " school "),
    # 일반 건설 동사·명사는 분야 단서가 아니므로 중성어로 치환(건축 오분류 방지)
    (r"\bconstrucci[oó]n\b|\bconstru[cç][aã]o\b|\brehabilitaci[oó]n\b|\bampliaci[oó]n\b|\bmejoramiento\b|"
     r"\bobras?\b|\btrabajos\b|\bproyecto\b|\bdise[ñn]o\b|\bsuministro\b|\binstalaci[oó]n\b|"
     r"\bmodernizaci[oó]n\b|\bpuesta en marcha\b|\bimplementaci[oó]n\b", " works "),
]

def _idb_en(text):
    s = text or ""
    for pat, rep in _IDB_ES_EN:
        s = re.sub(pat, rep, s, flags=re.I)
    return s


def _idb_query(type_, limit, timeout, offset=0):
    params = {"resource_id": _IDB_RES, "limit": limit, "offset": offset,
              "sort": "publicationdate desc", "filters": json.dumps({"type": type_})}
    j = http_get(_IDB_CKAN, params=params, timeout=timeout).json()
    return ((j or {}).get("result") or {}).get("records") or []


def fetch_idb(days_back=120, timeout=15, max_records=10):
    """IDB Open Data(CKAN) 공고 데이터셋 — SPECIFIC(입찰공고)·GENERAL(PG) 중 인프라·에너지."""
    today_s = today_kst().isoformat()
    cutoff = (today_kst() - timedelta(days=days_back)).isoformat()
    errs = 0
    try:
        spec = _idb_query("SPECIFIC", 100, timeout)
    except Exception:
        spec, errs = [], errs + 1
    try:
        gen = _idb_query("GENERAL", 60, timeout)
    except Exception:
        gen, errs = [], errs + 1
    if not spec and not gen:
        raise RuntimeError("IDB CKAN datastore 조회 실패")
    rows = []
    total_scanned = len(spec) + len(gen)
    for x in spec + gen:
        sect = (x.get("sectorenglnm") or "").upper()
        if sect not in _IDB_SECTORS:
            continue
        pub = parse_iso_date(x.get("publicationdate"))
        if not pub or pub < cutoff:
            continue
        tp = (x.get("type") or "").upper()
        dl = parse_iso_date(x.get("deadline")) or None
        if tp == "SPECIFIC" and dl and dl < today_s:
            continue
        title = strip_tags(x.get("noticetitle") or "")
        if not title or _IDB_EXCL.search(title):
            continue
        other = strip_tags(x.get("projectname") or "")
        tax = classify_taxonomy(_idb_en(title), _idb_en(other)[:400])
        ctype, basis = classify_contract_type(title, other)
        if tax["sector_sub"] == "복합·기타" and ctype == "확인 필요":
            continue
        rows.append({"x": x, "tp": tp, "sect": sect, "pub": pub, "dl": dl, "title": title,
                     "other": other, "tax": tax, "ctype": ctype, "basis": basis})
    rows.sort(key=lambda r: r["pub"], reverse=True)
    seen_key, picked = set(), []
    for r in rows:
        x = r["x"]
        base = re.sub(r"(?i)^\s*enmienda\s*-?\s*(no\.?\s*\d+)?\s*[-–:]?\s*", "", r["title"]).strip().lower()[:70]
        key = (x.get("projectnumber") or "") + "|" + base
        if key in seen_key or x.get("noticeid") in seen_key:
            continue
        seen_key.add(key)
        seen_key.add(x.get("noticeid"))
        picked.append(r)
        if len(picked) >= max_records:
            break
    recs = []
    for r in picked:
        x = r["x"]
        country = norm_country(x.get("countryname") or "")
        if country.upper() == "REGIONAL":
            country = "역내(다국가)"
        url = (x.get("documenturl") or x.get("proyecturl") or "").strip()
        kind = "pin" if r["tp"] == "GENERAL" else "ifb"
        stage = compute_stage(r["dl"], kind)
        notes = f"IDB 공개데이터 CKAN · {r['tp']} · {r['sect']} · {x.get('projectnumber') or ''}"
        recs.append(_record(
            id="idb-" + str(x.get("noticeid")), source="IDB", source_type="live_api",
            title=_clip(r["title"], 170), country=country,
            sector_group=r["tax"]["sector_group"], sector_sub=r["tax"]["sector_sub"],
            sector_tags=r["tax"]["sector_tags"], contract_type=r["ctype"], stage=stage,
            buyer="미확인 (IDB 수원국 발주처)", amount_display="미확인", amount_usd_est=None,
            published_date=r["pub"], updated_date=r["pub"], deadline_date=r["dl"],
            url=url, notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if r["ctype"] in ("EPC", "Design-Build", "Turnkey") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    status = {"source": "IDB", "status": "ok" if not errs else "partial", "count": len(recs),
              "message": (f"IDB Open Data CKAN(공개 데이터셋, 2026-12-22 갱신) · 최근 {days_back}일 공고 {total_scanned}건 → "
                          f"인프라·에너지 입찰 {len(recs)}건 (제목 스페인어·포르투갈어 영문화 후 분류)")
              }
    return recs, status


# ---------------------------------------------------------------------------
# 8) AIIB — live web (aiib.org ppo-data-all.js 공개 데이터)
# ---------------------------------------------------------------------------
_AIIB_DATA = "https://www.aiib.org/en/opportunities/business/project-procurement/_common/ppo-data-all.js"
_AIIB_SITE = "https://www.aiib.org"
_AIIB_SECTORS = {"transport", "water", "energy", "urban", "multi-sector", "health infrastructure",
                 "rural infrastructure and agriculture development"}
_AIIB_SKIP_TYPES = ("addend", "business outreach", "webinar", "extension", "clarification", "cancellation")


def _aiib_date(s):
    s = re.sub(r"\s*,\s*", ", ", str(s or "").strip())
    s = re.sub(r"\s+", " ", s).strip()
    if not s or s.lower() in ("n/a", "na"):
        return None
    for fmt in ("%b %d, %Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except Exception:
            pass
    return parse_iso_date(s)


def _parse_aiib_rows(text):
    out = []
    for m in re.finditer(r"\{([^{}]*)\}", text):
        s = m.group(1)
        if "id:" not in s:
            continue
        d = {mm.group(1): mm.group(2).replace('\\"', '"')
             for mm in re.finditer(r'(\w+):"((?:[^"\\]|\\.)*)"', s)}
        if d.get("id") and d.get("pj") is not None:
            out.append(d)
    return out


def fetch_aiib(days_back=150, timeout=15, max_records=8):
    """AIIB Project Procurement Opportunities 공개 JS 데이터(ppo-data-all.js) — Notices 중 최근 입찰."""
    today_s = today_kst().isoformat()
    cutoff = (today_kst() - timedelta(days=days_back)).isoformat()
    r = http_get(_AIIB_DATA, timeout=timeout)
    rows = _parse_aiib_rows(r.text)
    if not rows:
        raise RuntimeError("AIIB ppo-data-all.js 파싱 실패(구조 변경 의심)")
    cands = {}
    for d in rows:
        if (d.get("ct") or "").strip() != "Notices":
            continue
        tp = (d.get("tp") or "").strip()
        if not tp or any(k in tp.lower() for k in _AIIB_SKIP_TYPES):
            continue
        st = (d.get("st") or "").strip()
        if st.lower() not in _AIIB_SECTORS:
            continue
        pub = _aiib_date(d.get("id"))
        if not pub or pub < cutoff:
            continue
        dl = _aiib_date(d.get("cd"))
        if dl and dl < today_s:
            continue
        pj = strip_tags(d.get("pj") or "")
        ds = strip_tags(d.get("ds") or "")
        if not pj or pj.upper() == "N/A":
            continue
        key = (pj.lower()[:80], tp.lower())
        if key in cands:
            continue
        title = (pj + (" — " + ds if ds else "")).strip()
        tax = classify_taxonomy(title, f"{pj} {ds} {st}"[:400])
        ctype, basis = classify_contract_type(title, pj)
        if tax["sector_sub"] == "복합·기타" and ctype == "확인 필요":
            continue
        cands[key] = {"d": d, "tp": tp, "st": st, "pub": pub, "dl": dl, "title": title,
                      "tax": tax, "ctype": ctype, "basis": basis}
    picked = sorted(cands.values(), key=lambda c: (c["dl"] or "9999", c["pub"]))[:max_records]
    picked.sort(key=lambda c: c["pub"], reverse=True)
    recs = []
    for c in picked:
        d = c["d"]
        dc = (d.get("dc") or "").strip()
        url = dc if dc.startswith("http") else (_AIIB_SITE + dc if dc.startswith("/") else _AIIB_SITE)
        kind = "pin" if any(k in c["tp"].lower() for k in ("general", "early", "market", "advance")) else "ifb"
        stage = compute_stage(c["dl"], kind)
        notes = f"AIIB PPO · {c['tp']} · {c['st']}"
        recs.append(_record(
            id="aiib-" + hashlib.md5(f"{c['pub']}|{c['tp']}|{c['title']}".encode("utf-8")).hexdigest()[:10],
            source="AIIB", source_type="live_web",
            title=_clip(c["title"], 170), country=norm_country(d.get("mb") or ""),
            sector_group=c["tax"]["sector_group"], sector_sub=c["tax"]["sector_sub"],
            sector_tags=c["tax"]["sector_tags"], contract_type=c["ctype"], stage=stage,
            buyer="미확인 (AIIB 회원국 발주처)", amount_display="미확인", amount_usd_est=None,
            published_date=c["pub"], updated_date=c["pub"], deadline_date=c["dl"],
            url=url, notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if c["ctype"] in ("EPC", "Design-Build", "Turnkey") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    status = {"source": "AIIB", "status": "ok", "count": len(recs),
              "message": (f"AIIB ppo-data-all.js(공개) 전체 {len(rows)}건 중 최근 {days_back}일 Notices {len(cands)}건 → "
                          f"인프라·에너지 {len(recs)}건 (Addenda·Contract Award·Procurement Plan 제외)")}
    return recs, status


# ---------------------------------------------------------------------------
# 9) EIB — EU TED 공개 API 내 EIB 재원(FT 검색) 공사 공고
# ---------------------------------------------------------------------------
_EIB_TED_QUERY = 'FT ~ ("European Investment Bank") AND contract-nature IN (works) AND publication-date >= {}'


def fetch_eib(days_back=330, timeout=15, max_records=10):
    """EU TED Search API v3 — 본문에 European Investment Bank(재원) 언급된 works 공고."""
    since = (today_kst() - timedelta(days=days_back)).strftime("%Y%m%d")
    today_s = today_kst().isoformat()
    r = http_post_json(TED_API, {"query": _EIB_TED_QUERY.format(since), "fields": TED_FIELDS,
                                 "limit": 100, "page": 1, "scope": "ACTIVE"}, timeout=timeout)
    d = r.json()
    notices = d.get("notices", []) or []
    recs = []
    for n in notices:
        nt = (n.get("notice-type") or "").lower()
        if nt.startswith("can") or nt.startswith("corr") or nt.startswith("mod"):
            continue
        deadline = None
        for f in ("deadline-receipt-tender-date-lot", "deadline-date-lot"):
            v = n.get(f)
            if isinstance(v, list) and v:
                deadline = parse_iso_date(v[0]); break
            if isinstance(v, str) and v:
                deadline = parse_iso_date(v); break
        is_call = nt.startswith("cn")
        is_pin = nt.startswith("pin")
        if not (is_call or is_pin):
            continue
        if is_call and (not deadline or deadline < today_s):
            continue
        title = _ted_text(n.get("notice-title"))
        desc = _ted_text(n.get("description-lot"))
        buyer = _ted_text(n.get("buyer-name")) or "미확인"
        codes = n.get("place-of-performance-country-lot") or n.get("buyer-country") or []
        cc = codes[0] if isinstance(codes, list) and codes else None
        country = norm_country(cc)
        pub = parse_iso_date(n.get("publication-date"))
        amount_display, usd = "미확인", None
        cur = (n.get("total-value-cur") or [None])[0] if isinstance(n.get("total-value-cur"), list) else n.get("total-value-cur")
        val = None
        ev = n.get("estimated-value-lot")
        if isinstance(ev, list) and ev:
            val = ev[0]
        if val in (None, ""):
            tv = n.get("total-value")
            if tv not in (None, ""):
                val = tv
        if val not in (None, ""):
            try:
                fval = float(val)
                amount_display = make_amount_display(fval, cur) + " (추정)"
                if cur and str(cur).upper() in FX_TO_USD:
                    usd = round(fval * FX_TO_USD[str(cur).upper()])
            except (TypeError, ValueError):
                amount_display = str(val)[:40]
        ctype, basis = classify_contract_type(title, desc)
        tax = classify_taxonomy(title, desc[:400])
        url = ""
        links = n.get("links") or {}
        if isinstance(links, dict) and isinstance(links.get("html"), dict):
            url = links["html"].get("ENG") or next(iter(links["html"].values()), "")
        if not url:
            url = f"https://ted.europa.eu/en/notice/-/detail/{n.get('publication-number')}"
        kind = "pin" if is_pin else ("pq" if ("prequalification" in title.lower() or "prequalification" in desc.lower()) else "ifb")
        stage = compute_stage(deadline, kind)
        notes = f"EIB 재원(본문 검색) EU TED {nt}"
        if basis:
            notes += f" · 계약방식 단서: {basis}"
        notes += f" · 게시 {pub or '미확인'}"
        recs.append(_record(
            id="t-" + str(n.get("publication-number")), source="EIB", source_type="live_api",
            title=_clip(title, 170), country=country,
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=stage,
            buyer=_clip(buyer, 80), amount_display=amount_display, amount_usd_est=usd,
            published_date=pub, updated_date=pub, deadline_date=deadline, url=url,
            notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if ctype in ("Design-Build", "Turnkey", "EPC") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    recs.sort(key=lambda x: (x.get("deadline_date") or "9999", x.get("published_date") or ""))
    recs = recs[:max_records]
    status = {"source": "EIB", "status": "ok", "count": len(recs),
              "message": (f"EU TED Search API v3 — 본문에 European Investment Bank(재원) 언급된 works 공고 {len(notices)}건 중 "
                          f"진행 중 {len(recs)}건 (EU (TED) 소스와 중복되는 공고는 EU (TED)로만 집계)")}
    return recs, status


# ---------------------------------------------------------------------------
# 10) IsDB — live web (isdb.org/project-procurement/tenders)
# ---------------------------------------------------------------------------
_ISDB_BASE = "https://www.isdb.org"
_ISDB_LIST = "https://www.isdb.org/project-procurement/tenders"
_ISDB_TYPES_OK = {"Pre-Qualification", "Specific Procurement Notice",
                  "Specific Procurement Notice (Civil Works)", "General Procurement Notice"}
_ISDB_EXCL = re.compile(r"poverty graduation|cattle production|capacity[- ]building|islamic finance|"
                        r"waqf|shari'?ah|procurement review|ERP implementation|financial management", re.I)


def _isdb_parse_list(html_text):
    out = []
    for m in re.finditer(r'<article role="article" about="([^"]+)".*?</article>', html_text, re.S):
        s = m.group(0)
        tm = re.search(r"<h2><a[^>]*>(.*?)</a></h2>", s, re.S)
        title = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", "", tm.group(1)))).strip() if tm else ""
        badges = [html_lib.unescape(x).strip() for x in
                  re.findall(r'class="taxonomy-term[^"]*"[^>]*>\s*([^<]+)', s)]
        status = next((x for x in badges if x.lower() in ("active", "closed")), "")
        ttype = next((x for x in badges if x.lower() not in ("active", "closed")), "")
        cm = re.search(r'field--name-field-world-country[^>]*>\s*([^<]+)', s)
        country = html_lib.unescape(cm.group(1)).strip() if cm else ""
        out.append({"url": m.group(1), "title": title, "status": status, "type": ttype, "country": country})
    return out


def _isdb_detail(path, timeout=12):
    u = path if path.startswith("http") else _ISDB_BASE + path
    h = http_get(u, timeout=timeout).text
    t = re.sub(r"<script.*?</script>", " ", h, flags=re.S)
    t = re.sub(r"<style.*?</style>", " ", t, flags=re.S)
    t = html_lib.unescape(re.sub(r"<[^>]+>", " | ", t))
    t = re.sub(r"(\s*\|\s*)+", " | ", t)
    t = re.sub(r"\s+", " ", t)

    def g(pat):
        mm = re.search(pat, t, re.S)
        return mm.group(1).strip() if mm else ""
    return {
        "url": u,
        "issue": g(r"Issue Date \| (.+?) \|"),
        "deadline": g(r"Last date of submission \| (.+?) \|"),
        "tender_type": g(r"Tender Type \| (.+?) \|"),
        "project_code": g(r"Project code \| (.+?) \|"),
        "project_title": g(r"Project title \| (.+?) \|"),
        "country": g(r"Country: \| (.+?) \|"),
        "agency": g(r"(?:Executing Agency|Implementing Agency|Agency)\s*:?\s*\|?\s*(.+?)\s*\|"),
        "sector": g(r"Sector: \| (.+?) \|"),
    }


def fetch_isdb(timeout=15, max_records=10, detail_workers=5, detail_timeout=12):
    """IsDB Project Procurement Tenders — Active 중 PQN·SPN·SPN(Civil Works)·GPN."""
    today_s = today_kst().isoformat()
    items, errs = [], 0
    for page in range(0, 4):
        try:
            h = http_get(_ISDB_LIST + (f"?page={page}" if page else ""), timeout=timeout).text
        except Exception:
            errs += 1
            break
        page_items = _isdb_parse_list(h)
        if not page_items:
            break
        items.extend(page_items)
    if not items:
        raise RuntimeError("IsDB tenders 목록 조회 실패(구조 변경 또는 차단)")
    cand = [it for it in items if it["status"].lower() == "active" and it["type"] in _ISDB_TYPES_OK]
    details = {}
    with ThreadPoolExecutor(max_workers=detail_workers) as ex:
        futs = {ex.submit(_isdb_detail, it["url"], detail_timeout): it for it in cand}
        for f in as_completed(futs):
            it = futs[f]
            try:
                details[it["url"]] = f.result()
            except Exception:
                details[it["url"]] = {}
    recs = []
    for it in cand:
        det = details.get(it["url"], {}) or {}
        dl = parse_dmy(det.get("deadline") or "")
        if dl and dl < today_s:
            continue
        pub = parse_dmy(det.get("issue") or "")
        ttype = det.get("tender_type") or it["type"]
        title = it["title"]
        if _ISDB_EXCL.search(title):
            continue
        proj = det.get("project_title") or ""
        sec = det.get("sector") or ""
        agency = det.get("agency") or ""
        if (len(agency) > 120 or agency.lstrip().startswith((",", "Mr.", "Ms.", "Dr."))
                or "data from" in agency.lower() or "@" in agency):
            agency = ""
        other = f"{proj} {sec} {agency}"
        tax = classify_taxonomy(title, other[:400])
        ctype, basis = classify_contract_type(title, other)
        if tax["sector_sub"] == "복합·기타" and ctype == "확인 필요":
            continue
        kind = "pq" if "Pre-Qualification" in ttype else ("pin" if "General" in ttype else "ifb")
        stage = compute_stage(dl, kind)
        country = norm_country(det.get("country") or it.get("country") or "")
        notes = f"IsDB PPO · {ttype} · {det.get('project_code') or ''} · {sec}"
        recs.append(_record(
            id="isdb-" + re.sub(r"[^a-z0-9]+", "-", it["url"].lower().split("/tenders/")[-1])[:60].strip("-"),
            source="IsDB", source_type="live_web",
            title=_clip(title, 170), country=country,
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=stage,
            buyer=_clip(agency or "미확인", 80),
            amount_display="미확인", amount_usd_est=None,
            published_date=pub, updated_date=pub, deadline_date=dl,
            url=it["url"] if it["url"].startswith("http") else _ISDB_BASE + it["url"],
            notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if ctype in ("EPC", "Design-Build", "Turnkey") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    recs.sort(key=lambda x: (x.get("deadline_date") or "9999"))
    recs = recs[:max_records]
    status = {"source": "IsDB", "status": "ok" if not errs else "partial", "count": len(recs),
              "message": (f"IsDB tenders(공개) Active {len(cand)}건 중 PQN·SPN·GPN 진행 중 {len(recs)}건 "
                          f"(EOI·Contract Award·컨설팅 제외, 상세 페이지에서 마감일·발주처 확인)")}
    return recs, status


# ---------------------------------------------------------------------------
# 15) CABEI (BCIE) — live API (bcie.org 공개 JSON, 인증 없음)  [v4.1]
# ---------------------------------------------------------------------------
_CABEI_API = "https://www.bcie.org/api/adquisiciones-en-proyecto"
_CABEI_PORTAL = "https://www.bcie.org/adquisiciones-en-proyectos/avisos-de-adquisicion"
_CABEI_COUNTRY_ALIASES = {"belice": "벨리즈", "rep. dominicana": "도미니카공화국",
                          "rep dominicana": "도미니카공화국", "republica dominicana": "도미니카공화국"}
# 스페인어 제목 → 기존 영문 분류기 입력용. _IDB_ES_EN 뒤에 CABEI 전용 어휘만 추가 적용
_CABEI_ES_EN_EXTRA = [
    (r"\bllave\s+en\s+mano\b", " turnkey "),
    (r"\bdise[nñ]o\s+y\s+construcci[oó]n\b|\bdise[nñ]o\s*,\s*construcci[oó]n\b", " design-build "),
    (r"\bsegundo\s+circuito\b|\bcir?cuito\s+(?:de\s+)?transmisi[oó]n\b|\bl[ií]nea\s+siepac\b", " transmission line "),
    (r"\bpaso\s+a\s+desnivel\b|\bviaducto\b", " bridge "),
    (r"\bintersecci[oó]n\b|\bbulevar\b|\bcalle\b|\bconectividad\s+vial\b|\bvial(?:es)?\b", " road "),
    (r"\bsistema\s+de\s+agua\b|\bsuministro\s+de\s+agua\b|\bred\s+de\s+agua\b", " water supply "),
    (r"\bcentro\s+de\s+cumplimiento(?:\s+de\s+condena)?\b|\bcentro\s+penitenciario\b|\bc[aá]rcel\b", " prison "),
    (r"\bresiduos\b", " solid waste "),
    (r"\bmedic\s+cent(?:re|er)\b|\bmedical\s+cent(?:re|er)\b|\bhealth\s+cent(?:re|er)\b", " health center building "),
    (r"\b911\s+facility\b", " 911 building "),
    (r"\bpolice\s+sub[\s\-]?station\b", " police building "),
]


def _cabei_en(text):
    s = _idb_en(text)
    for pat, rep in _CABEI_ES_EN_EXTRA:
        s = re.sub(pat, rep, s, flags=re.I)
    return s


def _cabei_country(v):
    k = (v or "").strip().lower()
    if k in _CABEI_COUNTRY_ALIASES:
        return _CABEI_COUNTRY_ALIASES[k]
    return norm_country(v)


def fetch_cabei(timeout=15, max_records=12, days_back=365):
    """CABEI/BICIE 공개 JSON API — category 에 'obra' 포함(공사 Obras/Obrasv2) 중 최근 12개월."""
    docs, total_docs, errs = [], 0, 0
    r = _http_request("GET", _CABEI_API, params={"limit": 100, "page": 1}, timeout=timeout)
    if r.status_code != 200 or not r.content:
        raise RuntimeError(f"CABEI API HTTP {r.status_code} — HTML 페이지는 유지보수 모드이므로 API만 사용")
    try:
        j = r.json()
    except Exception:
        raise RuntimeError("CABEI API JSON 파싱 실패(구조 변경 의심)")
    docs.extend(j.get("docs") or [])
    total_docs = int(j.get("totalDocs") or len(docs))
    total_pages = int(j.get("totalPages") or 1)
    for p in range(2, min(total_pages, 5) + 1):
        try:
            rr = _http_request("GET", _CABEI_API, params={"limit": 100, "page": p}, timeout=timeout)
            if rr.status_code != 200:
                errs += 1
                continue
            docs.extend(rr.json().get("docs") or [])
        except Exception:
            errs += 1
    if not docs:
        raise RuntimeError("CABEI API 응답에 docs 없음(구조 변경 의심)")
    cutoff = (today_kst() - timedelta(days=days_back)).isoformat()
    obras = []
    for x in docs:
        if "obra" not in str(x.get("category") or "").lower():
            continue
        pub = parse_iso_date(x.get("date_adjudication"))
        if pub and pub < cutoff:
            continue
        obras.append(x)
    obras.sort(key=lambda x: (x.get("date_adjudication") or ""), reverse=True)
    picked = obras[:max_records]
    recs = []
    for x in picked:
        pub = parse_iso_date(x.get("date_adjudication"))
        dl = parse_iso_date(x.get("reception_date"))
        title = strip_tags(x.get("object") or "") or strip_tags(x.get("title_project") or "") or "제목 미확인"
        other = strip_tags(" ".join(str(x.get(k) or "") for k in ("title_project", "name", "modality_description")))
        tax = classify_taxonomy(_cabei_en(title), _cabei_en(other)[:400])
        ctype, basis = classify_contract_type(_cabei_en(title), _cabei_en(other))
        web = (x.get("website") or "").strip()
        m = re.search(r"https?://\S+", web)
        url = m.group(0) if m else _CABEI_PORTAL
        amt_raw = str(x.get("amount_awarded") or x.get("mount") or "").strip()
        amt_disp = "미확인"
        if amt_raw:
            try:
                amt_disp = f"{float(amt_raw.replace(',', '')):,.2f} (통화 미표시)"
            except Exception:
                amt_disp = f"{amt_raw[:30]} (통화 미표시)"
        notes = f"CABEI API · {x.get('category') or ''} · {x.get('process_number') or ''}"
        recs.append(_record(
            id="cabei-" + str(x.get("process_id") or x.get("process_number")),
            source="CABEI", source_type="live_api",
            title=_clip(title, 170), country=_cabei_country(x.get("country")),
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=compute_stage(dl, "ifb"),
            buyer=_clip(strip_tags(x.get("executor") or "") or "미확인", 80),
            amount_display=amt_disp, amount_usd_est=None,
            published_date=pub, updated_date=pub, deadline_date=dl,
            url=url, notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if ctype in ("EPC", "Design-Build", "Turnkey") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    status = {"source": "CABEI", "status": "ok" if not errs else "partial", "count": len(recs),
              "message": (f"CABEI /api/adquisiciones-en-proyecto 공개 JSON · 전체 {total_docs}건 중 Obras {len(obras)}건 → "
                          f"최근/진행 중 {len(recs)}건")}
    return recs, status


# ---------------------------------------------------------------------------
# 16) NDB — live HTML (ndb.int project-procurement 목록 + 상세 + PDF 기한)  [v4.1]
# ---------------------------------------------------------------------------
_NDB_LIST = "https://www.ndb.int/procurement-opportunities/project-procurement/"
_NDB_BASE = "https://www.ndb.int"
_NDB_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _ndb_doc_date(s):
    """'22 Dec 2026' → '2026-12-22'."""
    m = re.match(r"(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})", (s or "").strip())
    if m and m.group(2)[:3].lower() in _NDB_MONTHS:
        return f"{int(m.group(3)):04d}-{_NDB_MONTHS[m.group(2)[:3].lower()]:02d}-{int(m.group(1)):02d}"
    return parse_iso_date(s)


def _ndb_parse_cards(h):
    out = []
    for m in re.finditer(r'<div class="search-card-title[^"]*">(.*?)</div>.*?<a class="card-link[^"]*"\s+href="([^"]+)"', h, re.S):
        title = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1)))).strip()
        url = html_lib.unescape(m.group(2)).strip()
        if title and url:
            out.append({"title": title, "url": url})
    return out


def _ndb_fetch_detail(url, timeout=12):
    h = http_get(url, timeout=timeout).text
    det = {"url": url, "country": "", "area": "", "docs": []}
    m = re.search(r'project-banner-label[^>]*>\s*Country\s*</div>.*?<span class="val">([^<]+)</span>', h, re.S)
    if m:
        det["country"] = html_lib.unescape(m.group(1)).strip()
    m = re.search(r'project-banner-label[^>]*>\s*Area Of Operation\s*</div>.*?<span class="val">([^<]+)</span>', h, re.S)
    if m:
        det["area"] = html_lib.unescape(m.group(1)).strip()
    for m in re.finditer(r'<div class="document-card-small-title[^"]*">(.*?)</div>.*?<div class="document-card-small-date(?:\s[^"]*)?">(.*?)</div>.*?href="([^"]+)"', h, re.S):
        t = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1)))).strip()
        d = re.sub(r"\s+", " ", html_lib.unescape(m.group(2))).strip()
        pdf = html_lib.unescape(m.group(3)).strip()
        det["docs"].append({"doc": t, "date": d, "pdf": pdf, "iso": _ndb_doc_date(d)})
    det["docs"].sort(key=lambda d: (d.get("iso") or ""), reverse=True)
    return det


def _ndb_quote_url(u):
    try:
        parts = urllib.parse.urlsplit(u)
        path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=~-._")
        query = urllib.parse.quote(parts.query, safe="=&%:@!$'()*+,;~-._")
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))
    except Exception:
        return urllib.parse.quote(u, safe=":/?&=#%")


def _ndb_pdf_bytes(pdf_url, timeout=12, max_bytes=8 * 1024 * 1024):
    qurl = _ndb_quote_url(pdf_url)
    req = urllib.request.Request(qurl, headers=dict(HEADERS))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        cl = resp.headers.get("Content-Length")
        if cl and str(cl).isdigit() and int(cl) > max_bytes:
            return None
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        return None
    return data


def _ndb_iso_from_phrase(expr):
    m = re.search(r"([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(\d{4})", expr or "")
    if m and m.group(1)[:3].lower() in _NDB_MONTHS:
        return f"{m.group(3)}-{_NDB_MONTHS[m.group(1)[:3].lower()]:02d}-{int(m.group(2)):02d}"
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})", expr or "")
    if m and m.group(2)[:3].lower() in _NDB_MONTHS:
        return f"{m.group(3)}-{_NDB_MONTHS[m.group(2)[:3].lower()]:02d}-{int(m.group(1)):02d}"
    m = re.search(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", expr or "")
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", expr or "")
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    return None


def _ndb_parse_pdf_text(txt):
    """PDF 텍스트에서 기한·발주처·금액을 best-effort 추출. 없으면 None."""
    s = re.sub(r"\s+", " ", txt or "")
    dl = None
    if s:
        dl_pats = [
            r"(?:Deadline\s+for\s+Submission|Submission\s+Deadline|Bid\s+Submission\s+Deadline)\s*:?\s*([^.]{0,70})",
            r"\bDeadline\s*:\s*([^.]{0,70})",
            r"Receipt\s+of\s+(?:documentation/)?proposal(?:s|s?\s+envelopes)?\s*:?\s*([^.]{0,90})",
            r"Bids?\s+must\s+be\s+delivered[^.]{0,90}?(?:on|before)\s+([^.()]{5,45})",
            r"Last\s+Date\s+for\s+Online\s+Submission\s*:?\s*([^.(]{5,35})",
            r"deadline\s+is\s+hereby\s+extended\s+up\s+to\s+([^.]{5,45})",
            r"(?:on|up to|before)\s+([A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?\s*,?\s*\d{4})",
            r"(?:on|before|by)\s+(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\s+\d{4})",
        ]
        for pat in dl_pats:
            for m in re.finditer(pat, s):
                dl = _ndb_iso_from_phrase(m.group(1))
                if dl:
                    break
            if dl:
                break
        if not dl and re.search(r"[\u4e00-\u9fff]", s):
            m = re.search(r"(?:提交|截止|递交|响应文件)[^。]{0,60}?(\d{4}年\d{1,2}月\d{1,2}日)", s)
            if not m:
                m = re.search(r"(\d{4}年\d{1,2}月\d{1,2}日)", s)
            if m:
                dl = _ndb_iso_from_phrase(m.group(1))
    buyer = None
    for line in (txt or "").split("\n"):
        m = re.match(r"\s*(?:Employer|Client)\s*:\s*(.{3,120})$", line.strip())
        if m:
            b = re.sub(r"\s+", " ", m.group(1)).strip(" .;,|")
            if 2 < len(b) <= 100:
                buyer = b
                break
    amt = None
    if s:
        # 1) TOTAL VALUE 문구 우선, 2) 계약·추정 문구 근처만 채택(예: 수수료·보증금·투자규모 제외)
        m = re.search(r"(?:TOTAL\s+VALUE|total\s+value)[^.]{0,50}?((?:R\$|BRL|CNY|USD|EUR|ZAR)\s?[\d.,]+)", s)
        if m:
            amt = m.group(1)
        else:
            for mm in re.finditer(r"((?:R\$|BRL|CNY|USD|EUR|ZAR)\s?[\d.,]{3,}(?:\s?(?:billion|million))?)", s):
                ctx = s[max(0, mm.start() - 120): mm.end() + 40].lower()
                strong = ("contract value", "contract amount", "estimated contract", "estimated at", "estimated value",
                          "estimated cost", "value of the object", "value for this contract", "bid value", "contract price")
                block = ("bid security", "bid document fee", "document fee", "deposit", "investment scale", "bid bond",
                         "not less than", "no less than", "at least", "experience", "qualification")
                if any(k in ctx for k in strong) and not any(b in ctx for b in block):
                    amt = mm.group(1)
                    break
        if amt:
            amt = re.sub(r"\s+", " ", amt).strip().rstrip(",.")
    return dl, buyer, amt


def _ndb_pdf_info(pdf_url, timeout=12):
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except Exception:
            import fitz  # type: ignore
    except Exception:
        return {"deadline": None, "buyer": None, "amount": None, "note": "pymupdf 없음"}
    try:
        data = _ndb_pdf_bytes(pdf_url, timeout=timeout)
        if not data:
            return {"deadline": None, "buyer": None, "amount": None, "note": "PDF 생략(용량)"}
        doc = fitz.open(stream=data, filetype="pdf")
        try:
            txt = "\n".join(p.get_text() for p in doc)
        finally:
            doc.close()
        dl, buyer, amt = _ndb_parse_pdf_text(txt)
        return {"deadline": dl, "buyer": buyer, "amount": amt, "note": "" if txt.strip() else "스캔 PDF(텍스트 없음)"}
    except Exception as e:
        return {"deadline": None, "buyer": None, "amount": None, "note": f"PDF 오류 {type(e).__name__}"}


def fetch_ndb(timeout=15, max_records=10, detail_max=10, with_pdf=True, list_pages=2,
              detail_timeout=12, detail_workers=4, pdf_max=8, pdf_timeout=12):
    """NDB project-procurement — 목록 정적 HTML + 상세(국가/분야/문서) + 최신 문서 PDF에서 기한·발주처·금액."""
    cards, seen, errs = [], set(), 0
    for p in range(1, max(1, list_pages) + 1):
        u = _NDB_LIST + (f"page/{p}/" if p > 1 else "")
        try:
            r = _http_request("GET", u, timeout=timeout)
            if r.status_code != 200:
                errs += 1
                continue
            for c in _ndb_parse_cards(r.text):
                if c["url"] in seen:
                    continue
                seen.add(c["url"])
                cards.append(c)
        except Exception:
            errs += 1
    if not cards:
        raise RuntimeError("NDB project-procurement 목록 조회 실패(구조 변경 또는 차단)")
    cards = cards[:detail_max]
    details = {}
    with ThreadPoolExecutor(max_workers=max(1, detail_workers)) as ex:
        futs = {ex.submit(_ndb_fetch_detail, c["url"], detail_timeout): c for c in cards}
        for f in as_completed(futs):
            c = futs[f]
            try:
                details[c["url"]] = f.result()
            except Exception:
                details[c["url"]] = {"url": c["url"], "country": "", "area": "", "docs": []}
    rows = []
    for c in cards:
        det = details.get(c["url"]) or {}
        docs = det.get("docs") or []
        latest = docs[0] if docs else None
        rows.append({"card": c, "det": det, "docs": docs, "latest": latest,
                     "pub": (latest.get("iso") if latest else None)})
    rows.sort(key=lambda r: (r["pub"] or ""), reverse=True)
    rows = rows[:max_records]
    pdf_infos = {}
    if with_pdf and pdf_max > 0:
        pdf_jobs = []
        for r in rows:
            latest = r["latest"]
            if latest and str(latest.get("pdf") or "").lower().split("?")[0].endswith(".pdf"):
                pdf_jobs.append(latest["pdf"])
        pdf_jobs = pdf_jobs[:pdf_max]
        if pdf_jobs:
            with ThreadPoolExecutor(max_workers=max(1, detail_workers)) as ex:
                futs = {ex.submit(_ndb_pdf_info, u, pdf_timeout): u for u in set(pdf_jobs)}
                for f in as_completed(futs):
                    u = futs[f]
                    try:
                        pdf_infos[u] = f.result()
                    except Exception:
                        pdf_infos[u] = {"deadline": None, "buyer": None, "amount": None, "note": "PDF 오류"}
    recs = []
    for r in rows:
        c, det, docs, latest = r["card"], r["det"], r["docs"], r["latest"]
        area = det.get("area") or ""
        latest_doc = (latest or {}).get("doc") or ""
        title = c["title"]
        other = f"{area} {latest_doc}"
        tax = classify_taxonomy(title, other[:400])
        ctype, basis = classify_contract_type(title, other)
        pi = {}
        if with_pdf and latest and latest.get("pdf") in pdf_infos:
            pi = pdf_infos[latest["pdf"]]
        dl = pi.get("deadline")
        buyer = pi.get("buyer") or "미확인"
        amt = pi.get("amount") or "미확인"
        slug = c["url"].rstrip("/").split("/procurement/")[-1].strip("/")
        notes = f"NDB project-procurement · {area or '분야 미확인'} · 문서 {len(docs)}개"
        if pi.get("note"):
            notes += f" · {pi['note']}"
        recs.append(_record(
            id="ndb-" + (slug or hashlib.md5(c["url"].encode("utf-8")).hexdigest()[:10])[:60],
            source="NDB", source_type="live_html",
            title=_clip(title, 170), country=norm_country(det.get("country") or ""),
            sector_group=tax["sector_group"], sector_sub=tax["sector_sub"], sector_tags=tax["sector_tags"],
            contract_type=ctype, stage=compute_stage(dl, "ifb"),
            buyer=_clip(buyer, 80), amount_display=amt, amount_usd_est=None,
            published_date=r["pub"], updated_date=r["pub"], deadline_date=dl,
            url=c["url"], notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if ctype in ("EPC", "Design-Build", "Turnkey") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    status = {"source": "NDB", "status": "ok" if not errs else "partial", "count": len(recs),
              "message": (f"NDB project-procurement 정적 HTML {list_pages}페이지(목록 {len(seen)}건) + 상세 {len(details)}건"
                          + ("·PDF 기한 파싱" if with_pdf else "·PDF 생략") + f" → {len(recs)}건")}
    return recs, status


# ---------------------------------------------------------------------------
# 17) BOAD — live HTML (프랑스어 appels-doffre, div#app data-page JSON)  [v4.1]
# ---------------------------------------------------------------------------
_BOAD_LIST = "https://www.boad.org/fr/opportunites/appels-doffre/"
_BOAD_BASE = "https://www.boad.org"
_BOAD_FR_EN = [
    (r"\bcentrale\s+hydro[ée]lectrique\b|\bbarrage\s+hydro[ée]lectrique\b", " hydropower "),
    (r"\bcentrale\s+thermique\b|\bcentrale\s+diesel\b|\bcentrale\s+[ée]lectrique\b", " thermal power plant "),
    (r"\bcentrale\s+solaire\b|\bcentrale\s+photovolta[iï]que\b", " solar "),
    (r"\bparc\s+[ée]olien\b", " wind farm "),
    (r"\bbarrag(?:e|es)\b", " dam "),
    (r"\beau\s+potable\b|\badduction\s+d['’]eau\b|\bforages?\b|\bch[âa]teau\s+d['’]eau\b", " water supply "),
    (r"\beaux?\s+us[ée]es\b|\bstation\s+d['’][ée]puration\b", " wastewater "),
    (r"\bassainissement\b", " sewerage "),
    (r"\bpistes?\s+rurales?\b|\bpistes?\b|\bvoiries?\b|\broutes?\b|\bautoroutes?\b", " road "),
    (r"\bouvrages?\s+d['’]art\b|\bponts?\b", " bridge "),
    (r"\bchemin\s+de\s+fer\b|\bvoie\s+ferr[ée]e\b", " railway "),
    (r"\bportuaires?\b|\bport\s+de\b", " port "),
    (r"\ba[ée]roportuaire\b|\ba[ée]roport\b", " airport "),
    (r"\bh[ôo]pitaux\b|\bh[ôo]pital\b", " hospital "),
    (r"\b[ée]coles?\b", " school "),
    (r"\bhangars?\b|\bentrep[ôo]ts?\b|\bcomplexes?\s+de\s+stockage\b", " storage building "),
    (r"\btravaux\s+de\s+construction\b", " building construction "),
    (r"\bb[âa]timents?\b", " building "),
    (r"\b[ée]lectrification\b", " electrification "),
    (r"\blignes?\s+(?:[ée]lectriques?|[àa]\s+haute\s+tension)\b", " transmission line "),
    (r"\bpostes?\s+[ée]lectriques?\b|\bpostes?\s+de\s+transformation\b", " substation "),
    (r"\bcentrale\b", " power plant "),
    (r"\bp[ée]rim[èe]tres?\s+irrigu[ée]s?\b|\birrigation\b", " irrigation "),
    (r"\bstation\s+de\s+pompage\b", " pump station "),
    (r"\bd[ée]chets\b", " solid waste "),
    (r"\bcl[ée]\s+en\s+main\b", " turnkey "),
    (r"\bconception[\s\-–]+r[ée]alisation\b|\bconception\s+et\s+r[ée]alisation\b", " design-build "),
    (r"\btravaux\b|\br[ée]alisation\b|\bconstruction\b|\b[ée]quipement\b|\bam[ée]nagement\b", " works "),
]
_BOAD_COUNTRY_HINTS = [
    (r"guin[ée]e[\s\-–]*bissau|\bapgb\b", "기니비사우"),
    (r"burkina[\s\-]*faso|\bonbah\b", "부르키나파소"),
    (r"\bb[ée]nin\b|\bsoneb\b|ouidah|hillacondji|agonkanmey|gu[ée]zin", "베냉"),
    (r"\bs[ée]n[ée]gal\b|\bsaed\b|\bdiass\b|\bzesid\b", "세네갈"),
    (r"c[ôo]te\s+d['’]ivoire", "코트디부아르"),
    (r"\bmali\b|bamako|malienne|\bsomapep\b", "말리"),
    (r"\btogo\b|\blom[ée]\b", "토고"),
    (r"\bniger\b|\bniamey\b", "니제르"),
    (r"cameroun", "카메룬"),
    (r"\btchad\b", "차드"),
    (r"\bghana\b", "가나"),
    (r"\bguin[ée]e\b", "기니"),
]
_BOAD_AGENCIES = r"(SONEB|SONABEL|SBEE|CIE|SENELEC|NIGELEC|CEET|ONEA|ONBAH|SOMAPEP(?:\s+SA)?|SAED|APGB|BOAD)"


def _boad_en(text):
    s = text or ""
    for pat, rep in _BOAD_FR_EN:
        s = re.sub(pat, rep, s, flags=re.I)
    return s


def _boad_country(title, text):
    blob = f"{title} {text}"
    for pat, ko in _BOAD_COUNTRY_HINTS:
        if re.search(pat, blob, re.I):
            return ko
    return "미확인"


_BOAD_LAUNCH_AGENCIES = r"(SONEB|SONABEL|SBEE|CIE|SENELEC|NIGELEC|CEET|ONEA|ONBAH|SOMAPEP(?:\s+SA)?|SAED|APGB)"


def _boad_buyer(title, text):
    t = text or ""
    # 1) 발주기관 괄호 약어 (BOAD 제외 — BOAD는 재원 언급인 경우가 많아 아래에서 따로 판별)
    m = re.search(r"\((" + _BOAD_LAUNCH_AGENCIES + r")\)", t)
    if m:
        return m.group(1)
    # 2) 정부·국가 기관이 발주 주체로 명시된 경우
    m = re.search(r"(Gouvernement\s+de\s+Guin[ée]e-Bissau|L[’']?[ÉE]tat\s+du\s+S[ée]n[ée]gal|[ÉE]tat\s+du\s+S[ée]n[ée]gal|R[ée]publique\s+du\s+(?:B[ée]nin|S[ée]n[ée]gal|Togo|Mali|Niger))", t)
    if m:
        return re.sub(r"^L[’']?[ÉE]tat", "État", m.group(1).replace("’", "'")).strip()
    # 3) BOAD 자체 조달 — 'Banque Ouest Africaine de Développement (BOAD) lance' 또는 'siège de la BOAD'
    if re.search(r"\(BOAD\)\s*(?:lance|envisage)", t) or "siège de la BOAD" in t:
        return "BOAD"
    m = re.search(r"Cellule\s+[A-Z0-9][A-Za-z0-9\-]{2,24}(?:\s+MW)?", t)
    if m:
        return m.group(0).strip()
    m = re.search(_BOAD_LAUNCH_AGENCIES, f"{title} {t}")
    if m:
        return m.group(1)
    m = re.search(r"N[°o]\s*[^/]{0,20}/([A-Za-z]{2,10})\b", title or "")
    if m:
        return m.group(1).upper()
    return "미확인"


def _boad_items_from_page(h):
    m = re.search(r'<div id="app"[^>]*data-page="([^"]*)"', h)
    if not m:
        return []
    try:
        dp = json.loads(html_lib.unescape(m.group(1)))
    except Exception:
        return []
    return (((dp.get("props") or {}).get("tenders") or {}).get("data")) or []


def fetch_boad(timeout=15, max_records=12, pages=12, page_workers=6):
    """BOAD 프랑스어 appels-doffre — 'Avis d'appel d'offre'(입찰) 위주 + 사전예고(pin), Résultats 제외."""
    def _one(p):
        u = _BOAD_LIST + f"?page={p}"
        r = _http_request("GET", u, timeout=timeout)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        return r.text
    page_map, errs = {}, 0
    with ThreadPoolExecutor(max_workers=max(1, page_workers)) as ex:
        futs = {ex.submit(_one, p): p for p in range(1, max(1, pages) + 1)}
        for f in as_completed(futs):
            p = futs[f]
            try:
                page_map[p] = _boad_items_from_page(f.result())
            except Exception:
                errs += 1
    items = []
    for p in sorted(page_map):
        items.extend(page_map[p])
    if not items:
        raise RuntimeError("BOAD appels-doffre 목록 조회 실패(구조 변경 또는 차단)")
    cands, seen = [], set()
    for x in items:
        slug = x.get("slug") or ""
        if not slug or slug in seen:
            continue
        seen.add(slug)
        sts = [(s.get("name") if isinstance(s, dict) else s) or "" for s in (x.get("project_status") or [])]
        if not sts or any("r[ée]sultat" in s.lower() for s in sts):
            continue
        is_aao = any(s == "Avis d'appel d'offre" for s in sts)
        is_pin = (not is_aao) and any("passation" in s.lower() for s in sts)
        if not (is_aao or is_pin):
            continue
        acf = x.get("acf") or {}
        pub = parse_dmy(acf.get("start_at") or "") or parse_iso_date(x.get("created_at"))
        dl = parse_dmy(acf.get("end_at") or "")
        title = strip_tags(x.get("title") or "")
        if not title:
            continue
        text = strip_tags((acf.get("presentation") or {}).get("text") or "")
        ten, ten_txt = _boad_en(title), _boad_en(text)
        tax = classify_taxonomy(ten, ten_txt[:400])
        ctype, basis = classify_contract_type(ten, ten_txt)
        if tax["sector_sub"] == "복합·기타" and ctype == "확인 필요":
            continue
        cands.append({"x": x, "slug": slug, "is_pin": is_pin, "pub": pub, "dl": dl, "title": title,
                      "text": text, "tax": tax, "ctype": ctype})
    cands.sort(key=lambda c: (1 if c["is_pin"] else 0, c["dl"] or "9999", c["pub"] or ""))
    picked = cands[:max_records]
    recs = []
    for c in picked:
        x = c["x"]
        kind = "pin" if c["is_pin"] else "ifb"
        country = _boad_country(c["title"], c["text"])
        buyer = _boad_buyer(c["title"], c["text"])
        url = (_BOAD_BASE + (x.get("link") or "")) if str(x.get("link") or "").startswith("/") else _BOAD_BASE
        notes = f"BOAD 프랑스어 공고 · {'사전예고' if c['is_pin'] else 'Avis d appel d offre'} · {c['slug'][:40]}"
        recs.append(_record(
            id="boad-" + c["slug"][:70], source="BOAD", source_type="live_html",
            title=_clip(c["title"], 170), country=country,
            sector_group=c["tax"]["sector_group"], sector_sub=c["tax"]["sector_sub"], sector_tags=c["tax"]["sector_tags"],
            contract_type=c["ctype"], stage=compute_stage(c["dl"], kind),
            buyer=_clip(buyer, 80), amount_display="미확인", amount_usd_est=None,
            published_date=c["pub"], updated_date=c["pub"], deadline_date=c["dl"],
            url=url, notes=_clip(notes, 120),
            design_stage=("확인 중/미공개" if c["ctype"] in ("EPC", "Design-Build", "Turnkey") else "미확인"),
            design_contractor="미확인", design_details="", design_source_url=""))
    status = {"source": "BOAD", "status": "ok" if not errs else "partial", "count": len(recs),
              "message": (f"BOAD 프랑스어 appels-doffre data-page JSON(최근 {pages}페이지 {len(items)}건) → "
                          f"'Avis d'appel d'offre'·사전예고 중 공사·인프라·에너지 {len(recs)}건 (Résultats·AMI 제외)")}
    return recs, status


# ---------------------------------------------------------------------------
# 11) AfDB / 12) KfW / 13) AFD / 14) JICA — 자동 수집 불가(차단) 또는 공고 없음 → 정직하게 상태만 기록
# ---------------------------------------------------------------------------
def _prior_count_by_source(src):
    """prior_research.json에 번들된 해당 재원 레코드 수(상태 메시지용)."""
    try:
        with open(PRIOR_JSON, encoding="utf-8") as f:
            data = json.load(f)
        recs = data.get("records", []) if isinstance(data, dict) else (data or [])
        return sum(1 for r in recs if r.get("source") == src)
    except Exception:
        return 0


def fetch_afdb(timeout=12):
    """AfDB — afdb.org 조달 페이지는 Cloudflare 봇 챌린지(HTTP 403)로 자동 조회가 막힌다."""
    url = "https://www.afdb.org/en/projects-and-operations/procurement"
    n_prior = _prior_count_by_source("AfDB")
    try:
        r = _http_request("GET", url, timeout=timeout)
        if r.status_code == 200 and len(r.content or b"") > 20000:
            return [], {"source": "AfDB", "status": "partial", "count": 0,
                        "message": f"afdb.org HTTP 200 수신 — 자동 파서 미구현(구조 확인 필요). 사전조사 AfDB {n_prior}건 유지"}
        return [], {"source": "AfDB", "status": "blocked", "count": 0,
                    "message": (f"afdb.org HTTP {r.status_code} (Cloudflare 봇 챌린지 cf-mitigated: challenge) — 자동 수집 차단. "
                                f"사전조사 AfDB {n_prior}건 유지")}
    except Exception as e:
        return [], {"source": "AfDB", "status": "blocked", "count": 0,
                    "message": f"afdb.org 접속 실패({type(e).__name__}: {str(e)[:70]}) — 사전조사 AfDB {n_prior}건 유지"}


def fetch_kfw(timeout=12):
    """KfW — 개발은행 자체 입찰목록 없이 GTAI(KfW-Tenders)에 위탁 · GTAI는 Radware 캡차로 차단."""
    url = "https://www.gtai.de/en/trade/tenders"
    try:
        r = _http_request("GET", url, timeout=timeout)
        body = (r.content or b"")[:3000].decode("utf-8", "ignore").lower()
        if r.status_code == 200 and "captcha" not in body and "radware" not in body and "shieldsquare" not in body:
            return [], {"source": "KfW", "status": "partial", "count": 0,
                        "message": "GTAI KfW-Tenders HTTP 200이지만 자동 파서 미구현(구조 변경 가능성) — 사전조사 없음"}
        return [], {"source": "KfW", "status": "blocked", "count": 0,
                    "message": ("GTAI(KfW-Tenders) Radware 캡차 페이지(HTTP %s) — KfW 개발은행은 자체 공개 입찰목록 없이 "
                                "GTAI에 위탁해 자동 수집 불가. 검증된 공고 0건 → 대시보드 재원 열에서 제외" % r.status_code)}
    except Exception as e:
        return [], {"source": "KfW", "status": "blocked", "count": 0,
                    "message": f"GTAI(KfW-Tenders) 접속 실패({type(e).__name__}: {str(e)[:70]}) — 검증된 공고 0건 → 재원 열에서 제외"}


def fetch_afd(timeout=12):
    """AFD — 조달 포털(tenders-afd.dgmarket.com)이 Cloudflare 챌린지로 차단."""
    url = "https://tenders-afd.dgmarket.com/index.do"
    try:
        r = _http_request("GET", url, timeout=timeout)
        body = (r.content or b"")[:2000].decode("utf-8", "ignore").lower()
        if r.status_code == 200 and "just a moment" not in body and "challenge" not in body:
            return [], {"source": "AFD", "status": "partial", "count": 0,
                        "message": "AFD 조달 포털 HTTP 200 — 자동 파서 미구현(구조 확인 필요)"}
        return [], {"source": "AFD", "status": "blocked", "count": 0,
                    "message": (f"AFD 조달 포털 tenders-afd.dgmarket.com HTTP {r.status_code} "
                                "(Cloudflare 챌린지 'Just a moment…') — 자동 수집 차단. 검증된 공고 0건 → 대시보드 재원 열에서 제외")}
    except Exception as e:
        return [], {"source": "AFD", "status": "blocked", "count": 0,
                    "message": f"AFD 조달 포털 접속 실패({type(e).__name__}: {str(e)[:70]}) — 검증된 공고 0건 → 재원 열에서 제외"}


def fetch_jica(timeout=12):
    """JICA — 영문 공지 페이지(HTTP 200)는 일반 공지뿐, ODA 차관 EPC 입찰은 차관 수령기관이 실시 → 공고 없음."""
    url = "https://www.jica.go.jp/english/information/notice/index.html"
    try:
        r = http_get(url, timeout=timeout)
        txt = strip_tags(r.text).lower()
        hit = sum(txt.count(k) for k in ("procurement notice", "invitation for bids", "prequalification"))
        if hit:
            return [], {"source": "JICA", "status": "partial", "count": 0,
                        "message": f"JICA 영문 공지 페이지에서 조달 문구 {hit}건 감지 — 자동 파서 미구현(구조 확인 필요)"}
        return [], {"source": "JICA", "status": "empty", "count": 0,
                    "message": ("JICA 영문 공지 페이지(HTTP 200)는 일반 공지(부정방지 등)만 게시 — EPC·공사 입찰 공고 없음. "
                                "JICA ODA 차관 조달은 차관 수령기관(발주처)이 개별 실시. 검증된 공고 0건 → 대시보드 재원 열에서 제외")}
    except Exception as e:
        return [], {"source": "JICA", "status": "blocked", "count": 0,
                    "message": f"JICA 영문 공지 페이지 접속 실패({type(e).__name__}: {str(e)[:70]})"}


# ---------------------------------------------------------------------------
# 5) 사전조사 (prior_research) — 작업공간 검증 파일
# ---------------------------------------------------------------------------
def _find_usd_in(text):
    if not text:
        return None
    usd = parse_usd(text)
    return usd


def load_prior_research():
    """번들 prior_research.json 스냅샷을 그대로 사용한다(엑셀/openpyxl 불필요)."""
    recs = []
    if os.path.exists(PRIOR_JSON):
        try:
            with open(PRIOR_JSON, encoding="utf-8") as f:
                data = json.load(f)
            recs = data.get("records", []) if isinstance(data, dict) else (data or [])
        except Exception as e:
            return recs, {"source": "사전조사", "status": "blocked", "count": 0,
                          "message": f"사전조사 번들 파일을 읽지 못했습니다: {type(e).__name__}"}
    if not recs:
        return recs, {"source": "사전조사", "status": "blocked", "count": 0,
                      "message": "사전조사 번들(prior_research.json)이 없습니다"}
    status = {"source": "사전조사", "status": "ok", "count": len(recs),
              "message": (f"번들 사전조사 스냅샷(2026-12-01~12-24 조사·교차확인 포함) {len(recs)}건 — v4.0에서 신규 재원별 주 재원 확인분 24건을 "
                          "World Bank·AfDB·AIIB로 이관(내역: source별 반영), 기준일 후 변동 미반영")}
    return recs, status


# ---------------------------------------------------------------------------
# v3: 전력망·발전 지도용 분류(6종) · 좌표 · 전압/연장 추출
# ---------------------------------------------------------------------------
POWER_CATEGORIES = ["grid", "solar", "wind", "hydro", "thermal", "ess"]
TND_TAGS = {"송전", "변전", "배전"}
_RE_SOLAR = re.compile(r"\bsolar\b|\bpv\b|photovoltaic|\bcsp\b|태양광", re.I)
_RE_WIND = re.compile(r"\bwind\b|풍력|turbine", re.I)
_RE_ESS = re.compile(r"battery|\bbess\b|energy storage|storage system|\bess\b|계통저장", re.I)
_RE_GRID = re.compile(r"transmission line|substation|switchyard|switchgear|distribution|power lines|power network|electrical grid|grid reinforcement|grid enhancement|grid modernization|grid expansion|distribution network|transmission grid|power transmission|distribution and transmission|송전선|송변전망|변전소|배전망|계통 보강|계통보강|승압|\bss\b", re.I)
_RE_HYDRO = re.compile(r"\bhydro\b|hydropower|pumped storage|수력", re.I)
_RE_THERMAL = re.compile(r"thermal|\bgas\b|ccgt|combined cycle|coal|diesel|\bhfo\b|steam|cogeneration|combined heat|lng|power plant|generation|발전소|화력", re.I)


def classify_power_category(r):
    """실제 title/notes/sector_tags 만으로 전력·에너지 6개 대표 분류를 정한다(추정 없음).
    grid(송배전·변전) / solar(태양광) / wind(풍력) / hydro(수력) / thermal(일반 발전소) / ess(ESS·기타 에너지)
    반환: (category, reason) 또는 ("", "")
    """
    if r.get("sector_group") != "전력·에너지":
        return "", ""
    tags = set(r.get("sector_tags") or [])
    t = (r.get("title") or "").lower()
    n = (r.get("notes") or "").lower()
    txt = t + " " + n
    if _RE_SOLAR.search(t):
        return "solar", "제목에 solar/PV/태양광"
    if _RE_WIND.search(t):
        return "wind", "제목에 wind/풍력"
    if _RE_ESS.search(t):
        return "ess", "제목에 battery/BESS/energy storage"
    if _RE_GRID.search(txt):
        return "grid", "제목·비고에 송전선/변전소/배전망/switchyard 등"
    if re.search(r"gas transmission", t):
        return "ess", "가스 송전 효율(발전소 아님 → 기타 에너지)"
    if _RE_HYDRO.search(t):
        return "hydro", "제목에 hydro/hydropower/수력"
    if _RE_THERMAL.search(t):
        return "thermal", "제목에 gas/CCGT/combined cycle/power plant/generation 등"
    for cat, tag in (
        ("grid", "송전"), ("grid", "변전"), ("grid", "배전"),
        ("solar", "태양광"), ("wind", "풍력"), ("hydro", "수력발전"),
        ("ess", "ESS·계통저장"), ("thermal", "화력·복합발전"),
        ("thermal", "LNG·가스"), ("thermal", "수소·암모니아·신재생연료"),
    ):
        if tag in tags:
            return cat, f"sector_tags에 {tag}"
    return "ess", "전력·에너지 분류 중 기타 에너지"


def _extract_specs(r):
    text = f"{r.get('title') or ''} {r.get('notes') or ''}"
    kvs, kms = [], []
    for m in re.finditer(r"((?:\d+(?:\.\d+)?\s*/\s*)*\d+(?:\.\d+)?)\s*kV", text, re.I):
        v = re.sub(r"\s+", "", m.group(1))
        if v not in kvs:
            kvs.append(v)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*km\b", text, re.I):
        v = m.group(1)
        if v not in kms:
            kms.append(v)
    r["voltage_text"] = (" / ".join(kvs) + " kV") if kvs else ""
    r["length_text"] = (" + ".join(kms) + " km") if kms else ""


_GEO_CACHE = None


def _load_geo():
    global _GEO_CACHE
    if _GEO_CACHE is None:
        try:
            with open(GEO_JSON, encoding="utf-8") as f:
                _GEO_CACHE = json.load(f)
        except Exception:
            _GEO_CACHE = {"country_centroids": {}, "city_by_id": {}}
    return _GEO_CACHE


def enrich_geo_and_power(records):
    """모든 레코드에 전력 분류·전압/연장·좌표(도시 vs 국가 중심)를 채운다."""
    geo = _load_geo()
    cc = geo.get("country_centroids") or {}
    city = geo.get("city_by_id") or {}
    for r in records or []:
        cat, why = classify_power_category(r)
        r["power_category"] = cat
        r["power_category_reason"] = why
        _extract_specs(r)
        rid = r.get("id") or ""
        c = city.get(rid)
        if c and c.get("lat") is not None:
            r["lat"], r["lon"] = float(c["lat"]), float(c["lon"])
            r["coord_precision"] = "city"
            r["coord_label"] = c.get("label") or r.get("country") or ""
            r["coord_note"] = c.get("note") or ""
        else:
            ctry = r.get("country") or ""
            pt = cc.get(ctry)
            if pt:
                r["lat"], r["lon"] = float(pt[0]), float(pt[1])
                r["coord_precision"] = "country_centroid"
                r["coord_label"] = f"{ctry} 국가 중심(근사)"
                r["coord_note"] = "특정 도시가 공고문에 확인되지 않아 국가 중심 좌표 사용"
            else:
                r["lat"] = r["lon"] = None
                r["coord_precision"] = "unmapped"
                r["coord_label"] = ctry
                r["coord_note"] = "좌표 미매핑"
    return records


# ---------------------------------------------------------------------------
# 조합/요약
# ---------------------------------------------------------------------------
def dedupe(records):
    seen, out = set(), []
    for r in records:
        key = r["id"]
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def summarize(records):
    from collections import Counter
    c = {
        "total": len(records),
        "by_source": dict(Counter(r["source"] for r in records)),
        "by_source_type": dict(Counter(r["source_type"] for r in records)),
        "by_contract_type": dict(Counter(r["contract_type"] for r in records)),
        "by_sector_group": dict(Counter(r["sector_group"] for r in records)),
        "by_sector_sub": dict(Counter(r["sector_sub"] for r in records)),
        "by_stage": dict(Counter(r["stage"] for r in records)),
        "by_project_status": dict(Counter(r.get("project_status") or "미분류" for r in records)),
        "stale_notice_count": sum(1 for r in records if r.get("stale_notice")),
        "by_design_stage": dict(Counter(r["design_stage"] for r in records)),
        "design_contractor_verified": sum(1 for r in records if r["design_contractor"] not in ("미확인", "", None)),
        "design_contractor_unverified": sum(1 for r in records if r["design_contractor"] in ("미확인", "", None)),
        "by_power_category": dict(Counter(r.get("power_category") or "" for r in records if r.get("power_category"))),
        "coord_city": sum(1 for r in records if r.get("coord_precision") == "city"),
        "coord_country_centroid": sum(1 for r in records if r.get("coord_precision") == "country_centroid"),
    }
    return c


# ---------------------------------------------------------------------------
# v2 스냅샷 비교 (NEW / 마감변경 / 설계사 공개 / 변경)
# ---------------------------------------------------------------------------
PREV_SNAPSHOT_JSON = os.path.join(HERE, "prev_snapshot.json")
SNAPSHOT_FIELDS = ("deadline_date", "design_contractor", "design_stage", "stage", "title",
                   "amount_display", "buyer", "contract_type", "updated_date", "project_status")


def snapshot_entry(r):
    return {k: r.get(k) for k in SNAPSHOT_FIELDS}


def recent7_diffs(records, base_date=None, days=7):
    """직전 스냅샷이 없을 때의 v2 초기 기준(정직한 근사):
    사전조사가 아닌 live 레코드 중 최근 7일 이내 공시된 항목을 NEW 로 표시."""
    if not base_date:
        base_date = today_kst().isoformat()
    try:
        base = date.fromisoformat(str(base_date)[:10])
    except Exception:
        base = today_kst()
    cutoff = base - timedelta(days=days - 1)
    out = {}
    for r in records or []:
        if r.get("source_type") == "prior_research":
            continue
        pd = r.get("published_date")
        if not pd:
            continue
        try:
            d = date.fromisoformat(str(pd)[:10])
        except Exception:
            continue
        if cutoff <= d <= base:
            out[r.get("id")] = {"tags": ["NEW"], "note": f"최근 {days}일 공시 ({pd})", "basis": "recent7"}
    return out


def compute_diffs(prev_records, cur_records, basis="refresh"):
    """직전 스냅샷(레코드 목록 또는 스냅샷 엔트리 목록)과 현재 레코드를 비교한다."""
    prev = {r.get("id"): r for r in (prev_records or []) if r.get("id")}
    out = {}
    for r in cur_records or []:
        rid = r.get("id")
        if not rid:
            continue
        p = prev.get(rid)
        if p is None:
            out[rid] = {"tags": ["NEW"], "note": "신규 수집", "basis": basis}
            continue
        tags, notes = [], []
        pd_, cd_ = p.get("deadline_date"), r.get("deadline_date")
        if (pd_ or None) != (cd_ or None):
            tags.append("마감변경")
            notes.append(f"마감 {pd_ or '미정'} → {cd_ or '미정'}")
        prev_dc, cur_dc = p.get("design_contractor"), r.get("design_contractor")
        prev_un = prev_dc in ("미확인", "", None)
        cur_ok = cur_dc not in ("미확인", "", None)
        if prev_un and cur_ok:
            tags.append("설계사 공개")
            notes.append(f"설계사 {cur_dc}")
        other = []
        for k, label in (("title", "공고명"), ("amount_display", "금액"),
                         ("buyer", "발주처"), ("contract_type", "계약방식"),
                         ("updated_date", "갱신일"), ("project_status", "프로젝트 상태")):
            if k in p and (p.get(k) or "") != (r.get(k) or ""):
                other.append(label)
        if (pd_ or None) == (cd_ or None) and (p.get("stage") or "") != (r.get("stage") or ""):
            other.append("단계")
        if other:
            tags.append("변경")
            notes.append(", ".join(other) + " 변경")
        if tags:
            out[rid] = {"tags": tags, "note": " · ".join(notes), "basis": basis}
    return out


def load_prev_snapshot(path=None):
    p = path or PREV_SNAPSHOT_JSON
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        recs = d.get("records") if isinstance(d, dict) else d
        return recs if isinstance(recs, list) else []
    except Exception:
        return []


def save_prev_snapshot(records, path=None, saved_at=None):
    p = path or PREV_SNAPSHOT_JSON
    data = {
        "saved_at_kst": saved_at or kst_stamp(),
        "records": [dict({"id": r.get("id")}, **snapshot_entry(r)) for r in records if r.get("id")],
    }
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))


PROJECT_STATUSES = ["Ongoing", "Upcoming", "On Hold(추정)"]
STALE_DAYS = 365
_HOLD_RE = re.compile(r"\bsuspend(?:ed|sion)?\b|\bpostpon(?:ed|ement)?\b|\bdelay(?:ed)?\b|\bon hold\b|중단|연기|보류|무기한", re.I)


def _parse_date(ds):
    try:
        y, m, d = map(int, str(ds)[:10].split("-"))
        return date(y, m, d)
    except Exception:
        return None


def enrich_project_status(records, ref_date=None):
    """v2.1 프로젝트 상태 분류(정직한 근거):
      - On Hold(추정): 제목·비고에 중단/연기/보류 문구가 있거나,
                       사전예고·IFB 예정 + 마감일 없음 + 최신 기준일(갱신일||공시일)이 365일 이상 지난 경우
      - Ongoing : 입찰 중 / 마감임박 / PQ / 낙찰·후속
      - Upcoming: 사전예고·IFB 예정 + (미래 마감일 있음 | 최신 기준일 365일 이내 | 일정 미확인 사전조사)
    """
    ref = ref_date or today_kst()
    ref_s = ref.isoformat()
    for r in records or []:
        upd, pub = r.get("updated_date"), r.get("published_date")
        latest = upd if (upd and (not pub or upd >= pub)) else (pub or upd)
        ld = _parse_date(latest) if latest else None
        age = (ref - ld).days if ld else None
        stage = r.get("stage") or ""
        dl = r.get("deadline_date")
        r["stale_notice"] = bool(stage == "사전예고·IFB 예정" and not dl and age is not None and age >= STALE_DAYS)
        text = f"{r.get('title', '')} {r.get('notes', '')}"
        if _HOLD_RE.search(text):
            status, reason = "On Hold(추정)", "중단·연기 문구 확인"
        elif stage in ("입찰 중", "마감임박", "PQ", "낙찰·후속"):
            status = "Ongoing"
            reason = {"입찰 중": "입찰 진행 중", "마감임박": "마감 임박", "PQ": "PQ 진행 중", "낙찰·후속": "낙찰·후속"}[stage]
        elif stage == "사전예고·IFB 예정":
            if dl and dl >= ref_s:
                status, reason = "Upcoming", "마감 예정"
            elif latest is None:
                status, reason = "Upcoming", "일정 미확인(사전조사)"
            elif age is not None and age < STALE_DAYS:
                status = "Upcoming"
                reason = f"최근 갱신 {upd}" if (upd and upd != pub) else f"최근 공시 {latest}"
            else:
                status, reason = "On Hold(추정)", "1년+ 미갱신(추정)"
        else:
            status, reason = "Upcoming", "단계 미확인"
        r["project_status"] = status
        r["project_status_reason"] = reason
    return records


def collect_all(fast=False):
    """모든 소스를 수집하여 (dataset dict) 반환."""
    t0 = time.time()
    statuses = []
    records = []
    # 소스 실패·차단 시 직전 data.json의 해당 소스 레코드를 유지하기 위한 백업
    prev_records = []
    if os.path.exists(OUT_JSON):
        try:
            with open(OUT_JSON, encoding="utf-8") as f:
                prev_records = (json.load(f) or {}).get("records", []) or []
        except Exception:
            prev_records = []

    jobs = {"ted": fetch_ted, "adb": fetch_adb,
            "ebrd": lambda: fetch_ebrd(timeout=(8, 20), with_detail=True, retries=1,
                                       cache_path=os.path.join(HERE, "ecepp_cache.html")),
            "edcf": fetch_edcf,
            # ---- v4.0 신규 9개 재원 (각각 독립 try/except, 타임아웃 12~15초) ----
            "worldbank": lambda: fetch_worldbank(timeout=15),
            "afdb": lambda: fetch_afdb(timeout=12),
            "idb": lambda: fetch_idb(timeout=15),
            "aiib": lambda: fetch_aiib(timeout=15),
            "eib": lambda: fetch_eib(timeout=15),
            "jica": lambda: fetch_jica(timeout=12),
            "kfw": lambda: fetch_kfw(timeout=12),
            "afd": lambda: fetch_afd(timeout=12),
            "isdb": lambda: fetch_isdb(timeout=15),
            # ---- v4.1 신규 3개 재원 (A그룹 선행 점검 포함 권장) ----
            "cabei": lambda: fetch_cabei(timeout=15),
            "ndb": lambda: fetch_ndb(timeout=15, max_records=10, detail_max=10, with_pdf=True,
                                    list_pages=2, detail_timeout=12, detail_workers=4, pdf_max=8),
            "boad": lambda: fetch_boad(timeout=15, max_records=12, pages=12)}
    src_map = {"ted": "EU (TED)", "adb": "ADB", "ebrd": "EBRD", "edcf": "EDCF",
               "worldbank": "World Bank", "afdb": "AfDB", "idb": "IDB", "aiib": "AIIB",
               "eib": "EIB", "jica": "JICA", "kfw": "KfW", "afd": "AFD", "isdb": "IsDB",
               "cabei": "CABEI", "ndb": "NDB", "boad": "BOAD"}
    order = ["ted", "adb", "ebrd", "edcf", "worldbank", "afdb", "idb", "aiib", "eib", "isdb",
             "cabei", "ndb", "boad", "jica", "kfw", "afd"]
    results = {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(fn): name for name, fn in jobs.items()}
        for f in as_completed(futs):
            name = futs[f]
            try:
                results[name] = f.result()
            except Exception as e:  # 소스 실패는 다른 소스를 막지 않음
                results[name] = ([], {"source": src_map[name],
                                      "status": "blocked", "count": 0,
                                      "message": f"수집 실패: {type(e).__name__}: {str(e)[:140]}"})
    seen_ids = set()
    for name in order:
        recs, st = results.get(name, ([], {"source": src_map[name], "status": "blocked", "count": 0,
                                           "message": "결과 없음"}))
        st = dict(st or {})
        st.setdefault("source", src_map[name])
        if not recs and st.get("status") == "blocked":
            srcname = src_map[name]
            kept = [r for r in prev_records if r.get("source") == srcname and r.get("source_type") != "prior_research"]
            if kept:
                recs = kept
                st["count"] = len(kept)
                st["message"] = (st.get("message") or "") + f" · 직전 data.json의 {srcname} {len(kept)}건 유지"
        # v4.0: 다른 재원(예: EU (TED))과 같은 공고 ID가 이미 있으면 중복 제외 (예: EIB∩TED)
        if recs and seen_ids:
            kept_new = [r for r in recs if r.get("id") not in seen_ids]
            if len(kept_new) != len(recs):
                dup = len(recs) - len(kept_new)
                recs = kept_new
                st["count"] = len(recs)
                st["message"] = (st.get("message") or "") + f" · 타 재원 중복 공고 {dup}건 제외"
        for r in recs:
            seen_ids.add(r.get("id"))
        records.extend(recs)
        statuses.append(st)

    prior_recs, prior_status = load_prior_research()
    records.extend(prior_recs)
    statuses.append(prior_status)
    # v4.0: 기타 MDB 잔여(사전조사) 상태 1줄 — 주 재원이 명확한 건은 신규 9개 재원으로 이관
    other_prior = [r for r in prior_recs if r.get("source") == "기타 MDB"]
    if other_prior:
        statuses.append({"source": "기타 MDB", "status": "prior_research", "count": len(other_prior),
                         "message": ("사전조사 잔여(2026-12-01~12-24) — v4.0에서 주 재원이 명확한 24건을 "
                                     "World Bank(16)·AfDB(7)·AIIB(1)로 이관 후 " + str(len(other_prior)) + "건")})
    # v4.1: A그룹 7곳 중 제외한 4곳(CAF·CEB·NIB·EBID) — 재원 열에는 넣지 않고 상태·사유만 기록
    for _name, _st, _msg in EXCLUDED_AGENCY_STATUSES:
        statuses.append({"source": _name, "status": _st, "count": 0, "message": _msg})

    records = dedupe(records)
    # 마감 지난 마감임박(사전조사 고정 stage 등) → 낙찰·후속 정리
    _n_exp = normalize_expired_stage(records)
    if _n_exp:
        print(f"[STAGE] 마감 경과 마감임박 {_n_exp}건 → 낙찰·후속 정리")
    # 파일 크기 관리 — 긴 텍스트만 일관되게 축약
    for r in records:
        r["title"] = _clip(r["title"], 126)
        r["notes"] = _clip(r["notes"], 82)
        r["buyer"] = _clip(r["buyer"], 45)
        r["design_details"] = _clip(r["design_details"], 80)
        r["amount_display"] = _clip(r["amount_display"], 50)
    # v2.1 검증 보정은 축약 뒤에 적용해 온전한 값을 유지한다(통가 49450-043 등)
    apply_verified_overrides(records)
    apply_sector_overrides(records)   # v3.6: 대표 분야(sector_sub) 원문 확인 값 고정
    # v2.1: 장기 미갱신 판정 + 프로젝트 상태(Ongoing / Upcoming / On Hold(추정)) + 근거 1줄
    enrich_project_status(records)
    # v3: 전력망·발전 지도용 분류 · 좌표(도시/국가 중심) · 전압/연장 추출
    enrich_geo_and_power(records)
    dataset = {
        "meta": {
            "generated_at_kst": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
            "generated_date_kst": today_kst().isoformat(),
            "title": "MDB · EDCF EPC 발주 대시보드 (Standalone v4.1)",
            "fx_note": "USD 환산은 2026-12 기준 고정 참고환율 적용 추정치",
            "elapsed_s": round(time.time() - t0, 1),
            "taxonomy_version": TAXONOMY_VERSION,
            "dashboard_version": DASHBOARD_VERSION,
        },
        "statuses": statuses,
        "summary": summarize(records),
        "records": records,
    }
    return dataset


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    fast = "--fast" in argv
    dataset = collect_all(fast=fast)
    out = OUT_JSON
    for a in argv:
        if a.startswith("--out="):
            out = a.split("=", 1)[1]
    # v2: 직전 스냅샷(또는 기존 data.json)과 비교해 NEW / 마감변경 / 설계사 공개 / 변경 산출
    prev = load_prev_snapshot()
    if not prev and os.path.exists(out):
        try:
            with open(out, encoding="utf-8") as f:
                prev = (json.load(f) or {}).get("records", [])
        except Exception:
            prev = []
    if prev:
        dataset["diffs"] = compute_diffs(prev, dataset["records"], basis="refresh")
        dataset["diff_basis"] = "refresh"
    else:
        dataset["diffs"] = recent7_diffs(dataset["records"], dataset["meta"].get("generated_date_kst"))
        dataset["diff_basis"] = "recent7"
    dataset["diff_generated_at_kst"] = dataset["meta"]["generated_at_kst"]
    # 기존 data.json 에 저장된 원문 URL 연결 상태를 같은 URL 에 대해 보존
    old_by_url, old_by_design = {}, {}
    if os.path.exists(out):
        try:
            with open(out, encoding="utf-8") as f:
                old = json.load(f)
            for o in old.get("records", []):
                if o.get("url") and o.get("url_status"):
                    old_by_url[o["url"]] = {k: o.get(k) for k in ("url_status", "url_status_code", "url_status_note", "url_checked_at")}
                if o.get("design_source_url") and o.get("design_url_status"):
                    old_by_design[o["design_source_url"]] = {k: o.get(k) for k in ("design_url_status", "design_url_code", "design_url_note", "design_url_checked_at")}
        except Exception:
            pass
    for r in dataset["records"]:
        u = (r.get("url") or "").strip()
        if u in old_by_url:
            r.update(old_by_url[u])
        elif not u:
            r.update({"url_status": "missing", "url_status_code": None, "url_status_note": "원문 링크 없음", "url_checked_at": None})
        du = str(r.get("design_source_url") or "").strip()
        if du in old_by_design:
            r.update(old_by_design[du])
    with open(out, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, separators=(",", ":"))
    if out == OUT_JSON:
        try:
            save_prev_snapshot(dataset["records"], saved_at=dataset["meta"].get("generated_at_kst"))
        except Exception as e:  # 스냅샷 저장 실패는 수집 결과에 영향 없음
            print("[WARN] prev_snapshot 저장 실패:", e)
    # 새로 등장한 URL(또는 첫 실행)만 원문 연결 상태 점검 — 기본 동작, --skip-url-check 로 생략
    if "--skip-url-check" not in argv:
        try:
            import check_urls
            with open(out, encoding="utf-8") as f:
                ds_now = json.load(f)
            sm = check_urls.check_records(ds_now, timeout=8.0, workers=6, only_unchecked=True)
            with open(out, "w", encoding="utf-8") as f:
                json.dump(ds_now, f, ensure_ascii=False, separators=(",", ":"))
            print("[URL] 연결 확인:", json.dumps(sm.get("by_status"), ensure_ascii=False),
                  "· 이번 요청", sm.get("urls_requested_this_run", 0))
        except Exception as e:
            print("[WARN] URL 연결 확인 실패(데이터는 유지):", type(e).__name__, str(e)[:120])
    size_kb = os.path.getsize(out) / 1024
    print(f"[OK] {out} ({size_kb:.1f} KB)")
    print(f"    diffs: basis={dataset['diff_basis']} · {len(dataset['diffs'])}건")
    print("    generated:", dataset["meta"]["generated_at_kst"], "KST")
    for st in dataset["statuses"]:
        print(f"    - {st.get('source'):10s} {st.get('status'):8s} {st.get('count'):4d}건 | {st.get('message')}")
    print("    summary:", json.dumps(dataset["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
