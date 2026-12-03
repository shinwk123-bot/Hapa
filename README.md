# 경매 수익률 계산기 & 네이버 뉴스 일일 브리핑

단일 페이지 경매 수익률 계산기(`index.html`)와 매일 오전 7시(KST) 자동으로 네이버 뉴스에서 부동산·경제 기사를 필터링해 `data/news.json`을 갱신하는 GitHub Pages 배포 패키지입니다.

## 매일 오전 7시 자동 뉴스 업데이트 설정 방법

1. 이 폴더의 모든 파일(`index.html`, `scripts/`, `.github/`, `data/`)을 본인 GitHub 저장소에 업로드합니다.
2. [NAVER API HUB - 뉴스 검색 API](https://api.ncloud-docs.com/docs/naver-api-hub-search-news)에서 애플리케이션을 등록해 **Client ID**와 **Client Secret**을 발급받습니다. (2026년 7월 31일 이후 검색 API 신규 신청은 네이버 클라우드 플랫폼의 [NAVER API HUB](https://www.ncloud.com/product/applicationService/naverApiHub)에서만 가능하며, 기존 개발자 센터 키로는 호출되지 않습니다.)
3. GitHub 저장소의 **Settings > Secrets and variables > Actions**에 `NAVER_CLIENT_ID`와 `NAVER_CLIENT_SECRET`을 등록합니다. (등록하지 않으면 한국경제·매일경제 공개 RSS로 자동 수집됩니다.)
4. **Settings > Pages**에서 Branch를 `main` / `/ (root)`로 켜두면 매일 아침 7시 자동으로 업데이트됩니다.

참고: 수집 스크립트는 `https://naverapihub.apigw.ntruss.com/search/v1/news`를 호출하고, 헤더에는 `X-NCP-APIGW-API-KEY-ID`(Client ID)와 `X-NCP-APIGW-API-KEY`(Client Secret)를 넣습니다. API HUB 호출이 실패하면 기존 개발자 센터 규격을 한 번 더 시도한 뒤 RSS 수집으로 넘어갑니다.
