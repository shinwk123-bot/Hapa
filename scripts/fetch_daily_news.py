#!/usr/bin/env python3
"""
네이버 뉴스 검색 API 기반 부동산 · 경제 뉴스 3시간마다 자동 수집 스크립트
- 기본 API: NAVER API HUB https://naverapihub.apigw.ntruss.com/search/v1/news
  (헤더: X-NCP-APIGW-API-KEY-ID / X-NCP-APIGW-API-KEY, JSON 응답)
- 기존 개발자 센터 규격(https://openapi.naver.com/v1/search/news.json)은
  API HUB 호출이 실패했을 때만 보조로 시도
- NAVER_CLIENT_ID, NAVER_CLIENT_SECRET 환경변수 설정 시 네이버 뉴스에서 부동산/경제 키워드 필터링 수집
- 키가 없거나 API 호출이 모두 실패하면 한국경제·매일경제 공개 RSS 피드로 자동 폴백
"""
import datetime
import email.utils
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

# NAVER API HUB (2026-07-31 이후 신규 규격)
NAVER_HUB_NEWS_API = "https://naverapihub.apigw.ntruss.com/search/v1/news"
# 기존 NAVER 개발자 센터 규격 (API HUB 실패 시 보조 시도용)
NAVER_LEGACY_NEWS_API = "https://openapi.naver.com/v1/search/news.json"

NAVER_QUERIES = [
    ("realestate", "부동산"),
    ("realestate", "아파트"),
    ("realestate", "경매"),
    ("realestate", "전세"),
    ("realestate", "월세"),
    ("realestate", "재개발"),
    ("realestate", "재건축"),
    ("realestate", "정비사업"),
    ("economy", "기준금리"),
    ("economy", "대출금리"),
]

NEWS_DISPLAY = 30
NEWS_LIMIT = 40

# 부동산·주택 키워드: 제목에 하나라도 있으면 관련 기사로 본다.
RE_KEYWORDS = [
    "부동산", "경매", "아파트", "전세", "월세", "재개발", "재건축",
    "정비사업", "입주권", "분양권",
    "분양", "청약", "집값", "주택", "임대", "매매", "전셋값", "아파트값",
]
# 금리·대출 키워드: 경제 카테고리 기사의 제목 판별에 쓴다.
ECON_KEYWORDS = ["기준금리", "대출금리", "금리", "대출"]
RELEVANT_KEYWORDS = RE_KEYWORDS + ECON_KEYWORDS

# 시장·정책과 무관한 사건사고·연예·운세 기사를 걷러내는 제외어.
EXCLUDE_WORDS = [
    "사고", "사망", "숨진", "숨져", "부상", "경찰", "검찰", "구속", "기소",
    "재판", "선고", "운세", "폭행", "음주", "음주운전", "마약", "살인", "화재",
    "결혼", "이혼", "열애", "은퇴", "성폭력",
]
# '경매'만 걸린 기사는 부동산 경매일 때만 남긴다(딸기 경매·미술품 경매 등 제외).
AUCTION_CONTEXT = [
    "아파트", "주택", "부동산", "오피스텔", "빌라", "토지", "상가", "건물", "빌딩",
    "감정가", "낙찰", "입찰", "법원", "재개발", "재건축", "주거",
    "공공임대", "임대주택", "공공주택", "행복주택",
]
# 의미가 넓어 단독으로는 부동산 기사라고 보기 어려운 키워드.
NARROW_KEYWORDS = {"경매", "임대"}

RSS_FEEDS = [
    ("한국경제", "realestate", "https://www.hankyung.com/feed/realestate"),
    ("한국경제", "economy", "https://www.hankyung.com/feed/economy"),
    ("매일경제", "economy", "https://www.mk.co.kr/rss/30100041/"),
    ("매일경제", "realestate", "https://www.mk.co.kr/rss/30000001/"),
]

def clean_text(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def title_key(title: str) -> str:
    """공백·문장부호·따옴표 차이만 있는 같은 기사를 같은 기사로 보기 위한 비교 키."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", title or "").lower()[:60]


def is_relevant(article: dict) -> bool:
    """제목에 부동산·금리 키워드가 있어야 관련 기사로 보고,
    사건사고·연예·비부동산 경매 기사는 걷러낸다.
    (본문에만 스치는 키워드로 끌려온 무관 기사를 막기 위함)"""
    title = article.get("title", "") or ""
    if any(w in title for w in EXCLUDE_WORDS):
        return False
    hits = [k for k in RELEVANT_KEYWORDS if k in title]
    if not hits:
        return False
    if all(k in NARROW_KEYWORDS for k in hits):
        return any(c in title for c in AUCTION_CONTEXT)
    return True


def _tokens(title: str) -> set:
    text = re.sub(r"[^0-9A-Za-z가-힣]", " ", title or "")
    return {w for w in text.split() if len(w) > 1}


def dedupe_similar(articles: list, threshold: float = 0.5) -> list:
    """같은 사건을 다룬 다른 신문 기사(제목 단어가 거의 같은 기사)를 하나로 합친다."""
    kept = []
    kept_tokens = []
    for article in articles:
        tokens = _tokens(article.get("title", ""))
        duplicate = False
        for other in kept_tokens:
            if not tokens or not other:
                continue
            if len(tokens & other) / len(tokens | other) >= threshold:
                duplicate = True
                break
        if not duplicate:
            kept.append(article)
            kept_tokens.append(tokens)
    return kept

def _naver_request(url: str, headers: dict):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {exc.code} {exc.reason} {body}".strip())
    except Exception as exc:
        raise RuntimeError(str(exc))

def fetch_naver_news(client_id: str, client_secret: str, use_hub: bool = True) -> list:
    """NAVER API HUB 규격(기본) 또는 기존 개발자 센터 규격으로 뉴스 검색."""
    articles = []
    seen = set()
    endpoint = "NAVER API HUB" if use_hub else "NAVER 개발자 센터"
    for category, query in NAVER_QUERIES:
        params = {
            "query": query,
            "display": str(NEWS_DISPLAY),
            "start": "1",
            "sort": "date",
        }
        if use_hub:
            base = NAVER_HUB_NEWS_API
            params["format"] = "json"
            headers = {
                "X-NCP-APIGW-API-KEY-ID": client_id,
                "X-NCP-APIGW-API-KEY": client_secret,
            }
        else:
            base = NAVER_LEGACY_NEWS_API
            headers = {
                "X-Naver-Client-Id": client_id,
                "X-Naver-Client-Secret": client_secret,
            }
        url = f"{base}?{urllib.parse.urlencode(params)}"
        try:
            data = _naver_request(url, headers)
        except Exception as exc:
            print(f"[WARN] {endpoint} 뉴스 검색 실패 ({query}): {exc}")
            continue
        for it in data.get("items", []):
            title = clean_text(it.get("title", ""))
            link = it.get("link") or it.get("originallink") or ""
            desc = clean_text(it.get("description", ""))[:140]
            raw_pub = (it.get("pubDate") or "").strip()
            pub = raw_pub[:16]
            if title and link and title_key(title) not in seen:
                seen.add(title_key(title))
                articles.append({
                    "title": title,
                    "source": "네이버 뉴스",
                    "category": category,
                    "date": pub or datetime.date.today().strftime("%Y.%m.%d"),
                    "summary": desc,
                    "url": link,
                    "_pub": raw_pub,
                })
    return articles

def fetch_rss_fallback() -> list:
    articles = []
    seen = set()
    for source, cat, url in RSS_FEEDS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HAPA-NewsBot/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                root = ET.fromstring(resp.read())
            for it in root.findall(".//item")[:10]:
                title = clean_text(it.findtext("title", ""))
                link = clean_text(it.findtext("link", ""))
                desc = clean_text(it.findtext("description", ""))[:140]
                raw_pub = clean_text(it.findtext("pubDate", ""))
                pub = raw_pub[:16]
                if title and link and title_key(title) not in seen:
                    seen.add(title_key(title))
                    articles.append({
                        "title": title,
                        "source": source,
                        "category": cat,
                        "date": pub or datetime.date.today().strftime("%Y.%m.%d"),
                        "summary": desc,
                        "url": link,
                        "_pub": raw_pub,
                    })
        except Exception as exc:
            print(f"[WARN] RSS 수집 실패 ({source}): {exc}")
    return articles

def parse_pubdate(raw: str):
    """pubDate 문자열을 timezone-aware datetime으로 파싱. 실패 시 None."""
    if not raw:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw)
    except Exception:
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def sort_articles_by_pubdate(articles: list) -> list:
    """수집된 기사 전체를 pubDate 최신순(내림차순)으로 정렬."""
    oldest = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)

    def key(a):
        return parse_pubdate(a.get("_pub", "")) or oldest

    return sorted(articles, key=key, reverse=True)


def main():
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    cid = os.environ.get("NAVER_CLIENT_ID", "").strip()
    csec = os.environ.get("NAVER_CLIENT_SECRET", "").strip()

    articles = []
    if cid and csec:
        print("Fetching via NAVER API HUB news search...")
        articles = fetch_naver_news(cid, csec, use_hub=True)
        if not articles:
            # 구 개발자 센터 키가 등록되어 있는 경우를 위한 보조 시도
            print("[WARN] NAVER API HUB 결과 없음. 기존 개발자 센터 규격으로 재시도...")
            articles = fetch_naver_news(cid, csec, use_hub=False)
    if not articles:
        print("Falling back to Korean Economic/Real Estate RSS feeds...")
        articles = fetch_rss_fallback()

    relevant = [a for a in articles if is_relevant(a)]
    print(f"Collected {len(articles)} articles, {len(relevant)} after relevance filter")
    articles = sort_articles_by_pubdate(relevant or articles)
    before = len(articles)
    articles = dedupe_similar(articles)[:NEWS_LIMIT]
    print(f"Deduped similar stories: {before} -> {len(articles)}")
    for a in articles:
        a.pop("_pub", None)

    os.makedirs("data", exist_ok=True)
    out_path = os.path.join("data", "news.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": now.strftime("%Y.%m.%d %H:%M KST"),
            "count": len(articles),
            "articles": articles,
        }, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(articles)} articles to {out_path}")

if __name__ == "__main__":
    main()
