# 경매 수익률 계산기 & 네이버 뉴스 일일 브리핑 (made by HAPA)

단일 페이지 경매 수익률 계산기(`index.html`)와 매일 오전 7시(KST) 자동으로 네이버 뉴스에서 부동산·경제 기사를 필터링해 `data/news.json`을 갱신하는 GitHub Pages 배포 패키지입니다.

## 매일 오전 7시 자동 뉴스 업데이트 설정 방법

1. 이 폴더의 모든 파일(`index.html`, `scripts/`, `.github/`, `data/`)을 본인 GitHub 저장소에 업로드합니다.
2. [네이버 개발자 센터 - 뉴스 검색 API](https://developers.naver.com/docs/serviceapi/search/news/news.md)에서 애플리케이션을 등록해 **Client ID**와 **Client Secret**을 발급받습니다.
3. GitHub 저장소의 **Settings > Secrets and variables > Actions**에 `NAVER_CLIENT_ID`와 `NAVER_CLIENT_SECRET`을 등록합니다. (등록하지 않으면 한국경제·매일경제 공개 RSS로 자동 수집됩니다.)
4. **Settings > Pages**에서 Branch를 `main` / `/ (root)`로 켜두면 매일 아침 7시 자동으로 업데이트됩니다.
