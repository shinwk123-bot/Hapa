# 경매 수익률 계산기 · 뉴스 브리핑 · 서울·수도권 실거래가 지도

단일 페이지 부동산 도구(`index.html`)와 GitHub Pages 배포 패키지입니다.

- **뉴스**: 3시간마다 네이버 뉴스에서 부동산·경제 기사를 모아 `data/news.json`을 갱신
- **검색**: 사건번호·지역·단지명을 여러 경매·시세 사이트로 바로 넘김
- **실거래가지도**: 서울 25개 자치구 + 경기·인천 주요 33개 시·구 아파트·연립다세대 실거래가를 최근 1년(월별 파일) 지도에 표시, 기간·지역 필터 제공 (`data/trades/`)
- **사이트 / 계산기 / 체크리스트**: 경매 사이트 모음, 세후 수익률 계산, 권리분석·임장 체크

## 3시간마다 자동 뉴스 업데이트 설정 방법

1. 이 폴더의 모든 파일(`index.html`, `scripts/`, `.github/`, `data/`)을 본인 GitHub 저장소에 업로드합니다.
2. [NAVER API HUB - 뉴스 검색 API](https://api.ncloud-docs.com/docs/naver-api-hub-search-news)에서 애플리케이션을 등록해 **Client ID**와 **Client Secret**을 발급받습니다. (2026년 7월 31일 이후 검색 API 신규 신청은 네이버 클라우드 플랫폼의 [NAVER API HUB](https://www.ncloud.com/product/applicationService/naverApiHub)에서만 가능하며, 기존 개발자 센터 키로는 호출되지 않습니다.)
3. GitHub 저장소의 **Settings > Secrets and variables > Actions**에 `NAVER_CLIENT_ID`와 `NAVER_CLIENT_SECRET`을 등록합니다. (등록하지 않으면 한국경제·매일경제 공개 RSS로 자동 수집됩니다.)
4. **Settings > Pages**에서 Branch를 `main` / `/ (root)`로 켜두면 3시간마다 자동으로 업데이트됩니다.

참고: 수집 스크립트는 `https://naverapihub.apigw.ntruss.com/search/v1/news`를 호출하고, 헤더에는 `X-NCP-APIGW-API-KEY-ID`(Client ID)와 `X-NCP-APIGW-API-KEY`(Client Secret)를 넣습니다. API HUB 호출이 실패하면 기존 개발자 센터 규격을 한 번 더 시도한 뒤 RSS 수집으로 넘어갑니다.

## 지도 탭 · 서울·수도권 실거래가 데이터

`실거래가지도` 탭은 `data/trades_index.json`(월 목록·건수)을 먼저 읽고, 고른 기간에 속한
`data/trades/YYYYMM.json` 만 내려받습니다(월 2,200건·약 260KB). 그래서 초기 화면 로딩에는 영향이 없고,
탭을 처음 열 때 지도(Leaflet + MarkerCluster, OpenStreetMap 타일)를 만듭니다.
기간 칩은 최근 2개월(기본)·3개월·6개월·1년·직접 날짜이고, 이미 받은 월은 메모리에 캐시합니다.
`data/real_trades.json` 은 예전 페이지·캐시 호환용으로 최근 2개월 통합본을 계속 갱신합니다.

### 수집

```bash
DATA_GO_KR_API_KEY=<공공데이터포털 인증키> python3 scripts/fetch_real_trade.py            # 매일: 이번 달 + 지난 달
DATA_GO_KR_API_KEY=<...> python3 scripts/fetch_real_trade.py --backfill                    # 없는 월 채우기(최근 13개월)
DATA_GO_KR_API_KEY=<...> python3 scripts/fetch_real_trade.py --backfill --months-back 24 --force
```

- 국토교통부 실거래가 OpenAPI: 아파트 매매(`RTMSDataSvcAptTrade`), 연립다세대 매매(`RTMSDataSvcRHTrade2`)
- 서울 25개 자치구 + 경기 26개 시·구 + 인천 7개 구 = 58개 시·구, 계약 해제(`cdealType`) 건 제외
- 월마다 시·구별 최신순으로 균형 있게 골라 2,200건으로 맞춥니다(약 260KB). 파일이 커지면 모바일에서 느려지기 때문입니다.
- `--backfill` 은 이미 있는 월 파일을 건너뜁니다(`--force` 로 다시 받기).
- 인증키는 환경변수로만 읽습니다. 저장소에는 키를 두지 않습니다.
- 수집 결과가 500건 미만이면(API 차단·키 오류 등) 파일을 하나도 덮어쓰지 않고 실패로 끝납니다.
  월별 파일도 기존 건수의 60% 미만으로 줄면(일시 장애) 덮어쓰지 않습니다.

### 갱신 자동화

`.github/workflows/daily_trades.yml`을 추가하고 저장소 시크릿에 `DATA_GO_KR_API_KEY`를 넣으면
매일 오전 6시 10분(KST)에 `data/trades/`, `data/trades_index.json`, `data/real_trades.json`을 새로 커밋합니다.
워크플로 원본은 `docs/daily_trades.yml`에 있습니다.

### 좌표

- `data/dong_coords.json` — 시·구 + 법정동 중심 좌표(법정동코드|법정동). 빠진 곳은 `scripts/geocode_dongs.py` 로 채웁니다.
  `python3 scripts/geocode_dongs.py` — 좌표가 없어 `data/missing_dongs.txt` 에 남은 법정동을 `maps geocode` 로 찾아 추가합니다.
- `data/geocode_cache.json` — 단지·지번(구|동|지번) 단위 좌표. 여기에 있으면 건물 위치에 정확히 찍고,
  없으면 법정동 중심 + 단지명 기준 고정 지터로 찍습니다(같은 단지는 늘 같은 자리).
- 캐시를 늘리려면 지번 주소를 지오코딩해 `data/geocode_cache.json`에 추가하면 됩니다.
