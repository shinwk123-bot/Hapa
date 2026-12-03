#!/usr/bin/env python3
"""
네이버 뉴스 검색 API 기반 부동산 · 경제 뉴스 매일 오전 7시(KST) 자동 수집 스크립트 (made by HAPA)
- 공식 API: https://openapi.naver.com/v1/search/news.json
- NAVER_CLIENT_ID, NAVER_CLIENT_SECRET 환경변수 설정 시 네이버 뉴스에서 부동산/경제 키워드 필터링 수집
- 키가 없는 경우 한국경제·매일경제 공개 RSS 피드로 자동 폴백
"""
import datetime
import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

NAVER_NEWS_API = "https://openapi.naver.com/v1/search/news.json"

NAVER_QUERIES = [
    ("realestate", "부동산 경매 아파트 실거래가"),
    ("realestate", "전세 매매 주택 공급"),
    ("economy", "기준금리 대출금리 경제"),
]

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

def fetch_naver_news(client_id: str, client_secret: str) -> list:
    articles = []
    seen = set()
    for category, query in NAVER_QUERIES:
        params = urllib.parse.urlencode({
            "query": query,
            "display": "12",
            "start": "1",
            "sort": "date",
        })
        url = f"{NAVER_NEWS_API}?{params}"
        req = urllib.request.Request(url, headers={
            "X-Naver-Client-Id": client_id,
            "X-Naver-Client-Secret": client_secret,
        })
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            print(f"[WARN] 네이버 뉴스 API 조회 실패 ({query}): {exc}")
            continue
        for it in data.get("items", []):
            title = clean_text(it.get("title", ""))
            link = it.get("link") or it.get("originallink") or ""
            desc = clean_text(it.get("description", ""))[:140]
            pub = (it.get("pubDate") or "")[:16]
            if title and link and title not in seen:
                seen.add(title)
                articles.append({
                    "title": title,
                    "source": "네이버 뉴스",
                    "category": category,
                    "date": pub or datetime.date.today().strftime("%Y.%m.%d"),
                    "summary": desc,
                    "url": link,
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
                pub = clean_text(it.findtext("pubDate", ""))[:16]
                if title and link and title not in seen:
                    seen.add(title)
                    articles.append({
                        "title": title,
                        "source": source,
                        "category": cat,
                        "date": pub or datetime.date.today().strftime("%Y.%m.%d"),
                        "summary": desc,
                        "url": link,
                    })
        except Exception as exc:
            print(f"[WARN] RSS 수집 실패 ({source}): {exc}")
    return articles

def main():
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    cid = os.environ.get("NAVER_CLIENT_ID", "").strip()
    csec = os.environ.get("NAVER_CLIENT_SECRET", "").strip()

    articles = []
    if cid and csec:
        print("Fetching via Naver News Search API...")
        articles = fetch_naver_news(cid, csec)
    if not articles:
        print("Falling back to Korean Economic/Real Estate RSS feeds...")
        articles = fetch_rss_fallback()

    os.makedirs("data", exist_ok=True)
    out_path = os.path.join("data", "news.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": now.strftime("%Y.%m.%d %H:%M KST"),
            "count": len(articles[:30]),
            "articles": articles[:30],
        }, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(articles[:30])} articles to {out_path}")

if __name__ == "__main__":
    main()
