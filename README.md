# 경매 수익률 계산기 · 뉴스 브리핑 · 관심물건 비교장

단일 페이지 부동산 도구(`index.html`)와 GitHub Pages 배포 패키지입니다.

- **뉴스**: 6시간마다 네이버 뉴스에서 부동산·경제 기사를 모아 `data/news.json`을 갱신
- **서울시 보도자료**: 서울시 보도자료 게시판 최신 자료를 분야별로 모아 `data/seoul_press.json`을 갱신 (매일 11시·16시 KST)
- **정부·기관 보도자료**: 국토교통부·금융위원회·재정경제부·LH·SH·HUG 보도자료 중 부동산·주택·전세·임대·재건축·재개발·규제·대출·보증·취득세·양도세·종부세·공시가격·경매·공매·청약·공급·GTX·지하철 등 교통 키워드가 제목에 있는 자료만 모아 `data/gov_press.json`을 갱신 (매일 11시 10분·16시 10분 KST, 무료·API 키 불필요)
- **오늘의 뉴스 핵심 요약**: `data/news.json`의 `digest`(키워드 빈도 상위 5개 + 분야별 대표 기사 5줄)를 뉴스 탭 상단에 표시. 유료 AI API 없이 제목·요약 문자열만으로 생성하며, `digest`가 없는 예전 파일이어도 브라우저에서 같은 규칙으로 즉시 계산합니다.
- **검색**: 사건번호·지역·단지명을 여러 경매·시세 사이트로 바로 넘김
- **사이트**: 경매·공매, 시세·실거래(아실·부동산플래닛·국토부), 입지·토지, 차량 이력 사이트 모음
- **비교장**: 관심물건을 최대 3개까지 등록해 총 실투자금·월 이자·시세 대비 할인율·예상 차익을 자동 계산하고, 전체/자금·수익/입지·스펙/권리·메모 카테고리별로 나란히 비교 (이 기기 브라우저 `localStorage` 전용, 서버로 전송하지 않음)
- **체크리스트 / 계산기**: 권리분석·임장 체크, 세후 수익률 계산

## 3시간마다 자동 뉴스 업데이트 설정 방법

1. 이 폴더의 모든 파일(`index.html`, `scripts/`, `.github/`, `data/`)을 본인 GitHub 저장소에 업로드합니다.
2. [NAVER API HUB - 뉴스 검색 API](https://api.ncloud-docs.com/docs/naver-api-hub-search-news)에서 애플리케이션을 등록해 **Client ID**와 **Client Secret**을 발급받습니다. (2026년 7월 31일 이후 검색 API 신규 신청은 네이버 클라우드 플랫폼의 [NAVER API HUB](https://www.ncloud.com/product/applicationService/naverApiHub)에서만 가능하며, 기존 개발자 센터 키로는 호출되지 않습니다.)
3. GitHub 저장소의 **Settings > Secrets and variables > Actions**에 `NAVER_CLIENT_ID`와 `NAVER_CLIENT_SECRET`을 등록합니다. (등록하지 않으면 한국경제·매일경제 공개 RSS로 자동 수집됩니다.)
4. **Settings > Pages**에서 Branch를 `main` / `/ (root)`로 켜두면 3시간마다 자동으로 업데이트됩니다.

참고: 수집 스크립트는 `https://naverapihub.apigw.ntruss.com/search/v1/news`를 호출하고, 헤더에는 `X-NCP-APIGW-API-KEY-ID`(Client ID)와 `X-NCP-APIGW-API-KEY`(Client Secret)를 넣습니다. API HUB 호출이 실패하면 기존 개발자 센터 규격을 한 번 더 시도한 뒤 RSS 수집으로 넘어갑니다.

`python3 scripts/fetch_daily_news.py --digest-only`는 새로 수집하지 않고 기존 `data/news.json`의 `digest`만 다시 만듭니다(요약 규칙을 고쳤을 때 사용).

## 비교장 저장 방식

- 저장 위치: 브라우저 `localStorage` 키 `hapa_property_compare_v1` (기기·브라우저별, 로그인 불필요, 서버 전송 없음)
- 처음에는 비어 있고, 개인 물건 정보는 코드에 넣지 않습니다.
- 브라우저 데이터를 지우면 입력한 물건도 함께 사라집니다.

## 실거래가 확인

지도 탭은 없습니다. 실거래가는 `사이트` 탭의 **아실**, **부동산플래닛**, **국토부 실거래가**에서 바로 확인합니다.
