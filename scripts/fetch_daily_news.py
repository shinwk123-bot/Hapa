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
import unicodedata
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
    ("realestate", "아파트값"),
    ("realestate", "경매"),
    ("realestate", "전세"),
    ("realestate", "월세"),
    ("realestate", "재개발"),
    ("realestate", "재건축"),
    ("realestate", "정비사업"),
    ("realestate", "신통기획"),
    ("realestate", "신속통합기획"),
    ("realestate", "모아타운"),
    ("realestate", "공공재개발"),
    # 도심복합·도심공공주택복합(공공재개발의 도심 복합개발 방식)
    ("realestate", "도심복합"),
    ("realestate", "도심공공주택복합"),
    ("realestate", "공공재건축"),
    ("realestate", "노후계획도시"),
    # 정부 부동산 정책·규제·공급 대책
    ("realestate", "부동산 대책"),
    ("realestate", "공급대책"),
    ("realestate", "토지거래허가구역"),
    ("realestate", "분양가상한제"),
    ("realestate", "분양가"),
    # GTX·철도·지하철 연장 같은 교통호재(집값·분양가에 영향을 주는 재료)
    ("realestate", "GTX"),
    ("realestate", "GTX 개통"),
    ("realestate", "광역철도"),
    ("realestate", "철도 개통"),
    ("realestate", "지하철 연장"),
    ("realestate", "역세권"),
    ("realestate", "트램"),
    ("economy", "기준금리"),
    ("economy", "대출금리"),
    ("economy", "주택담보대출"),
    ("economy", "주담대"),
    ("economy", "DSR"),
    ("economy", "금리 인상"),
]

# 검색어 1개당 네이버에서 받아오는 후보 기사 수(API display 값).
# 화면에 싣는 건수(NEWS_LIMIT)와는 별개로, 중복 제거·관련성 필터를 거치기 전
# 후보를 넉넉히 확보해 보도 건수(coverage_count)·주요 이슈 판별을 유지한다.
NEWS_DISPLAY = 60
# data/news.json에 실제로 저장·표시하는 기사 건수.
NEWS_LIMIT = 50
# 전체 50건 안에 '경제·금리'(category="economy") 기사를 최소 이만큼 확보한다.
# 후보가 MIN_ECONOMY_COUNT보다 적으면 가능한 만큼만 넣는다.
MIN_ECONOMY_COUNT = 10

# 부동산·주택 키워드: 제목에 하나라도 있으면 관련 기사로 본다.
RE_KEYWORDS = [
    "부동산", "경매", "아파트", "전세", "월세", "재개발", "재건축",
    "정비사업", "입주권", "분양권",
    # 정비사업 세부 제도(신통기획·모아타운 등)
    "신통기획", "신속통합기획", "모아타운", "공공재개발",
    # 정비·공급
    "도심복합", "도심공공주택복합", "공공재건축", "가로주택정비",
    "소규모재건축", "노후계획도시", "1기 신도시", "공공주택", "택지지구",
    # 정부 정책·규제·세제. '지구지정'처럼 산업단지에도 쓰이는 넓은 말은 넣지 않는다.
    "토지거래허가", "토허제", "투기과열지구", "조정대상지역", "분양가상한제",
    "재초환", "재건축초과이익", "부동산 대책", "공급대책", "주거대책",
    "공시가격", "종부세", "양도세", "취득세",
    "분양", "청약", "집값", "주택", "임대", "매매", "전셋값", "아파트값",
    # 교통호재(GTX·광역철도·지하철 연장 등). '지하철'·'철도'처럼 넓은 말은
    # NARROW_KEYWORDS에 넣어 TRANSIT_CONTEXT가 함께 있을 때만 통과시킨다.
    "GTX", "gtx", "광역철도", "도시철도", "지하철", "철도", "트램", "역세권",
    "교통호재",
]
# 금리·대출 키워드: 경제 카테고리 기사의 제목 판별에 쓴다.
ECON_KEYWORDS = [
    "기준금리", "대출금리", "금리", "대출",
    # 가계대출 규제·대출 종류
    "주담대", "DSR", "LTV", "전세대출",
]
RELEVANT_KEYWORDS = RE_KEYWORDS + ECON_KEYWORDS

# 시장·정책과 무관한 사건사고·연예·운세 기사를 걷러내는 제외어.
EXCLUDE_WORDS = [
    "사고", "사망", "숨진", "숨져", "부상", "경찰", "검찰", "구속", "기소",
    "재판", "선고", "운세", "폭행", "음주", "음주운전", "마약", "살인", "화재",
    "결혼", "이혼", "열애", "은퇴", "성폭력",
    # 화재·재난 사건사고 기사(예: 아파트에서 불…주민 대피)
    "대피", "소방", "화상", "실종", "익사",
    # 부동산이 아닌 물품 경매(축산물·수산물·미술품 등)
    "한우", "축산", "수산", "미술품", "농산물",
    # 교통 파업·집회·사회 사건은 호재 기사가 아니다.
    "파업", "태업", "시위", "집회", "투신",
]
# 교통 사고·운행 장애 제외어. 교통 단어(TRANSIT_WORDS)와 함께일 때만 걷어낸다.
# ('착공 지연'·'입주 지연'처럼 부동산 기사에 흔한 말까지 지우지 않기 위함)
TRANSIT_WORDS = [
    "지하철", "철도", "전동차", "열차", "GTX", "gtx", "트램", "노선", "운행",
]
TRANSIT_INCIDENT_WORDS = [
    "고장", "지연", "단전", "탈선", "추돌", "멈춰", "서행", "운행 중단", "사고",
]
# '경매'만 걸린 기사는 부동산 경매일 때만 남긴다(딸기 경매·미술품 경매 등 제외).
AUCTION_CONTEXT = [
    "아파트", "주택", "부동산", "오피스텔", "빌라", "토지", "상가", "건물", "빌딩",
    "감정가", "낙찰", "법원", "재개발", "재건축", "주거",
    "공공임대", "임대주택", "공공주택", "행복주택",
]
# 의미가 넓어 단독으로는 부동산 기사라고 보기 어려운 키워드.
NARROW_KEYWORDS = {"경매", "임대", "지하철", "철도", "도시철도"}
AUCTION_NARROW = {"경매", "임대"}
TRANSIT_NARROW = {"지하철", "철도", "도시철도"}
# 교통호재 문맥: 지하철·철도 기사라도 노선 사업·집값과 이어질 때만 남긴다.
TRANSIT_CONTEXT = [
    "GTX", "gtx", "노선", "연장", "개통", "착공", "예타", "신설", "환승",
    "역세권", "트램", "광역철도", "수혜", "호재", "집값", "부동산", "아파트",
    "분양", "개발",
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
    # 지하철 고장·탈선·운행 지연 같은 교통 사건·장애 기사 제외
    if any(w in title for w in TRANSIT_WORDS) and any(w in title for w in TRANSIT_INCIDENT_WORDS):
        return False
    hits = [k for k in RELEVANT_KEYWORDS if k in title]
    if not hits:
        return False
    if all(k in NARROW_KEYWORDS for k in hits):
        # 좁은 키워드만 걸린 기사는 문맥어까지 있어야 인정한다.
        if any(k in AUCTION_NARROW for k in hits) and any(c in title for c in AUCTION_CONTEXT):
            return True
        if any(k in TRANSIT_NARROW for k in hits) and any(c in title for c in TRANSIT_CONTEXT):
            return True
        return False
    return True


# ── 같은 사건 기사 묶기(dedupe) ─────────────────────────────────────
# 다른 언론사가 같은 사건을 조금 다른 제목으로 낸 기사를 1건으로 줄인다.
# 단어 집합만 세는 방식으로는 조사(만에·에서·서), 말머리([분양캘린더]),
# 동의어(분양/청약, 응찰/입찰, 인하/내려, 하락/내렸/꺾였) 때문에 같은 사건을 놓치므로,
#  1) 대괄호 말머리를 떼고, 2) 조사·어미와 대표 동의어를 맞춘 뒤,
#  3) 문자 2-gram 유사도 + 고유 숫자 앵커(9666가구·95주) + 고유 핵심어(강남·수주·입찰)를
#     함께 보고 '같은 사건'이라고 확신할 때만 합친다(서로 다른 기사 과병합 방지).

_TAG_RE = re.compile(r"[\[\(【<][^\]\)】>]{1,24}[\]\)】>]")  # [분양캘린더] [분석] [단독] 등 말머리

# 활용형·동의어를 한 표현으로 모은다(긴 패턴을 앞에 둔다).
_SYNONYM_PATTERNS = [
    ("하락세", "하락"), ("하락전환", "하락"), ("하락", "하락"),
    ("꺾였다", "하락"), ("꺾였", "하락"), ("꺾이", "하락"), ("꺾인", "하락"),
    ("떨어졌", "하락"), ("떨어지", "하락"), ("내렸", "하락"), ("내린", "하락"),
    ("내리", "하락"), ("급락", "하락"), ("약세", "하락"),
    ("상승세", "상승"), ("상승장", "상승"), ("상승", "상승"), ("올랐", "상승"),
    ("올라", "상승"), ("오르", "상승"), ("뛰었", "상승"), ("급등", "상승"), ("강세", "상승"),
    ("인하", "인하"), ("내려", "인하"),
    ("응찰", "입찰"), ("투찰", "입찰"),
    ("청약", "분양"),
    ("아파트값", "집값"), ("아파트가격", "집값"), ("시세", "집값"),
]

# 어절 끝에서 떼어 낼 조사·어미(떼고 남는 길이가 2자 이상일 때만).
_JOSA = (
    "에서는", "으로는", "에서", "으로", "까지", "부터", "보다", "처럼", "마다",
    "에게", "한테", "께서", "이라", "라는", "이나", "든지", "만큼", "만에",
    "지만", "는데", "은데", "라고", "다고", "하며", "되고",
    "은", "는", "이", "가", "을", "를", "의", "에", "도", "만", "로", "와", "과",
    "서", "며", "고", "게", "요", "다",
)

# 비교에서 뺄 군더더기(한 글자·의미 없는 접속 표현·어미 자투리).
_STOPWORDS = {
    "등", "및", "그", "저", "것", "수", "더", "안", "못", "오는", "내주", "이번",
    "지난", "오늘", "내년", "올해", "이날", "관련", "대한", "위한", "통해", "대신", "무슨",
    # 동의어 치환 뒤 어절 끝에 남는 조사·어미 조각("내렸지만" → "하락 지만", "하락하나" → "하락 하나")
    "하나", "지만", "는데", "은데", "만에", "라며", "하며", "이며", "되고", "되면",
    "라고", "다고", "이라", "라도", "이어", "넘을", "수도", "여전", "결국", "대해",
}

# 사건의 고유 앵커가 아니라 '주제 영역'만 가리키는 말.
# 두 기사가 이런 말만 겹치면(서울·집값·하락 같은 말만 같으면) 다른 기사로 본다.
_TOPIC_WORDS = {
    "서울", "전국", "수도권", "지방", "경기", "집값", "아파트", "부동산", "시장", "주택",
    "하락", "상승", "보합", "조정", "매매", "매수", "매도", "거래", "전세", "월세", "임대",
    "금리", "대출", "규제", "공급", "수요", "분양", "재건축", "재개발", "정비사업", "입주",
    "가격", "상황", "전망", "분석", "기사", "집", "값", "주간", "이번주", "다음주", "기준",
    "우리", "국내", "한국", "정부", "국토부", "사상", "최대", "최고", "최저", "역대",
    # 기간·시점은 사건을 가르는 앵커가 아니므로 뺀다.
    "1년", "2년", "3년", "1개월", "2개월", "3개월", "11월", "12월", "내달", "이달",
    # 같은 주제 영역을 가리키는 말.
    "전셋값", "월셋값", "매물", "전월세", "시장상황",
    # 기사 형식·일반 명사(단지·대통령처럼 여러 사건에 두루 나오는 말)
    "단지", "대통령", "전문", "사설", "칼럼", "기자", "사진", "영상", "종합", "속보",
    "포토", "인터뷰", "단독",
}

# 숫자 앵커로 쓸 단위(고유한 사건 번호가 드러나는 단위만).
_ANCHOR_UNITS = {"%", "가구", "주", "곳", "조", "억", "개", "명", "원", "건", "배", "층", "평", "대"}

_NUM_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(%|가구|주|곳|조|억|개|명|원|건|배|층|평|대|년|개월)"
)

# 같은 사건 판정 기준값(40건 실데이터로 검증).
SURFACE_SAME = 0.50       # 제목 2-gram이 사실상 같은 기사
ANCHOR_SAME_SIM = 0.30    # 숫자 앵커 + 제목 유사도
ANCHOR_SAME_OVERLAP = 0.45
CORE_MIN_COUNT = 2        # 고유 핵심어 2개 이상
CORE_SAME_SIM = 0.22
CORE_SAME_OVERLAP = 0.40
ONE_CORE_SAME_SIM = 0.20  # 고유 핵심어 1개 + 제목 어절 중첩 높음
ONE_CORE_SAME_OVERLAP = 0.38
SUMMARY_SAME = 0.40       # 제목 핵심어가 겹치는데 본문 요약까지 거의 같을 때


def _strip_tags(title: str) -> str:
    text = title or ""
    prev = None
    while prev != text:
        prev = text
        text = _TAG_RE.sub(" ", text)
    return text


def _normalize_title(title: str) -> str:
    text = _strip_tags(title)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("·", " ")
    text = re.sub(r"[^0-9A-Za-z가-힣%]", " ", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    for pat, rep in _SYNONYM_PATTERNS:
        text = text.replace(pat, " " + rep + " ")
    return re.sub(r"\s+", " ", text).strip()


def _stem(word: str) -> str:
    for _ in range(2):
        for josa in _JOSA:
            if word.endswith(josa) and len(word) - len(josa) >= 2:
                word = word[: -len(josa)]
                break
    return word


def _title_tokens(title: str) -> set:
    tokens = set()
    for word in _normalize_title(title).split():
        stemmed = _stem(word)
        if len(stemmed) >= 2 and stemmed not in _STOPWORDS:
            tokens.add(stemmed)
    return tokens


def _bigrams(text: str) -> set:
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _dice(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def _overlap(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _number_anchors(title: str) -> set:
    """9666가구·95주·20%처럼 사건을 특정하는 숫자(단위 붙은 숫자만)."""
    anchors = set()
    for m in _NUM_RE.finditer(_strip_tags(title)):
        raw, unit = m.group(1), m.group(2)
        if unit not in _ANCHOR_UNITS:
            continue
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        anchors.add((int(value) if value == int(value) else value, unit))
    return anchors


def _shared_core(a_tokens: set, b_tokens: set) -> set:
    """주제어(서울·집값·하락…)를 빼고 실제로 겹치는 고유 핵심어.
    숫자가 들어간 어절은 숫자 앵커 쪽에서 따로 보므로 여기서는 건너뛴다."""
    shared = set()
    used = set()
    for a in a_tokens:
        if a in _TOPIC_WORDS or any(ch.isdigit() for ch in a):
            continue
        for b in b_tokens:
            if b in _TOPIC_WORDS or b in used or any(ch.isdigit() for ch in b):
                continue
            if a == b or ((a in b or b in a) and abs(len(a) - len(b)) <= 3):
                shared.add(a if len(a) <= len(b) else b)
                used.add(b)
                break
    return shared


def _title_features(article: dict) -> dict:
    title = article.get("title", "") or ""
    tokens = _title_tokens(title)
    return {
        "tokens": tokens,
        "bigrams": _bigrams("".join(sorted(tokens))),
        "numbers": _number_anchors(title),
        "summary": _bigrams("".join(sorted(_title_tokens(article.get("summary", "") or "")))),
    }


def _is_same_story(a: dict, b: dict):
    """두 기사가 같은 사건을 다룬 기사인지(제목·숫자·핵심어·요약 종합).
    같은 사건이면 어떤 근거로 판단했는지 문자열로 돌려준다(로그용)."""
    title_sim = _dice(a["bigrams"], b["bigrams"])
    token_overlap = _overlap(a["tokens"], b["tokens"])
    core = _shared_core(a["tokens"], b["tokens"])
    numbers = a["numbers"] & b["numbers"]
    if numbers and (title_sim >= ANCHOR_SAME_SIM or token_overlap >= ANCHOR_SAME_OVERLAP):
        return f"숫자 앵커 {sorted(numbers)}"
    if title_sim >= SURFACE_SAME:
        return f"제목 유사 {title_sim:.2f}"
    if len(core) >= CORE_MIN_COUNT and title_sim >= CORE_SAME_SIM and token_overlap >= CORE_SAME_OVERLAP:
        return f"핵심어 {sorted(core)} · 제목 {title_sim:.2f}"
    if core:
        if title_sim >= ONE_CORE_SAME_SIM and token_overlap >= ONE_CORE_SAME_OVERLAP:
            return f"핵심어 {sorted(core)} · 어절중첩 {token_overlap:.2f}"
        summary_sim = _dice(a["summary"], b["summary"])
        if summary_sim >= SUMMARY_SAME:
            return f"본문 요약 유사 {summary_sim:.2f}"
    return None


def dedupe_similar(articles: list) -> list:
    """같은 사건을 다룬 기사를 한 건으로 합친다.

    입력 순서(최신순)에서 먼저 나온 기사를 남기므로, 같은 사건은 가장 최근 기사가 남는다.
    연쇄로 이어지는 기사(A~B, B~C)는 하나의 묶음으로 본다.
    """
    if len(articles) < 2:
        return list(articles)
    features = [_title_features(a) for a in articles]
    parent = list(range(len(articles)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    for i in range(len(articles)):
        for j in range(i + 1, len(articles)):
            if find(i) == find(j):
                continue
            reason = _is_same_story(features[i], features[j])
            if reason:
                print(
                    "[DEDUPE] "
                    + (articles[i].get("title", "") or "")[:55]
                    + "  <=>  "
                    + (articles[j].get("title", "") or "")[:55]
                    + "  ("
                    + reason
                    + ")"
                )
                union(i, j)

    kept = []
    kept_titles = {}
    cluster_size = {}
    for i in range(len(articles)):
        root = find(i)
        cluster_size[root] = cluster_size.get(root, 0) + 1
    for i, article in enumerate(articles):
        root = find(i)
        if root in kept_titles:
            continue
        kept_titles[root] = article.get("title", "") or ""
        # 같은 이슈를 다룬 기사가 몇 건이었는지(보도 건수) 대표 기사에 남긴다.
        article["coverage_count"] = max(1, cluster_size.get(root, 1))
        kept.append(article)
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


# ── 오늘의 뉴스 핵심 요약(digest) ─────────────────────────────────────────
# 유료 AI API 없이 제목·요약 문자열만으로 만드는 0원 요약.
# index.html의 fallback 계산과 같은 규칙을 쓴다(둘 중 하나만 고칠 때는 양쪽을 맞춘다).

# 제목에 등장한 횟수(기사 수)를 세는 태그 묶음. 한 기사는 한 태그에 1번만 센다.
DIGEST_TAG_GROUPS = [
    ("아파트", ["아파트"]),
    ("재건축", ["재건축"]),
    ("재개발", ["재개발"]),
    ("정비사업", ["정비사업", "리모델링", "안전진단"]),
    ("분양", ["분양"]),
    ("청약", ["청약"]),
    ("전월세", ["전월세", "전세", "월세", "전셋값", "보증금", "반전세"]),
    ("매매", ["매매", "집값", "시세", "거래", "아파트값"]),
    ("경매", ["경매", "공매", "낙찰", "감정가"]),
    ("GTX·철도", ["GTX", "gtx", "광역철도", "도시철도", "지하철", "철도", "트램", "역세권", "교통호재"]),
    ("금리", ["금리"]),
    ("대출", ["대출", "주담대", "DSR", "LTV"]),
    ("공급", ["공급", "택지"]),
    ("세제", ["양도세", "종부세", "취득세", "세제", "세금"]),
    ("정책", ["국토부", "정부", "대책", "규제"]),
    ("오피스텔", ["오피스텔"]),
    ("상가", ["상가", "상권"]),
    ("토지", ["토지", "땅값"]),
    ("임대주택", ["임대주택", "공공임대", "행복주택"]),
]

# 요약에 넣을 기사는 부동산·주택·금리와 직접 연결된 제목만 쓴다(한우·미술품 경매 같은 비부동산 기사 제거).
DIGEST_CONTEXT_WORDS = [
    "아파트", "주택", "부동산", "오피스텔", "빌라", "토지", "상가", "건물", "빌딩",
    "전세", "월세", "재개발", "재건축", "정비사업", "분양", "청약", "집값", "시세",
    "매매", "임대", "금리", "대출", "공급", "세제", "규제", "국토부", "리츠",
    # 교통호재(GTX·철도·역세권) 기사도 요약에 실을 수 있게 한다.
    "GTX", "gtx", "광역철도", "도시철도", "지하철", "철도", "트램", "역세권",
    "교통호재",
]

# 분야별 핵심 요약 줄. 앞에서부터 우선순위대로 6개까지 싣는다.
# anti: 제목에 있으면 이 분야 답이 아닌 단어, strong: anti가 있어도 이 단어가 같이 있으면 인정.
DIGEST_SECTIONS = [
    {
        "key": "market", "label": "매매·시세",
        "words": ["아파트값", "집값", "시세", "매매가", "매매", "거래", "상승", "하락", "보합", "부동산원"],
        "core": ["아파트값", "집값", "시세", "매매가", "매매", "부동산원"],
        "anti": ["전세", "월세", "보증금"],
        "strong": ["아파트값", "집값", "매매가", "매매", "시세"],
    },
    {
        "key": "supply", "label": "정비·청약",
        "words": ["재건축", "재개발", "정비사업", "리모델링", "안전진단", "분양가", "분양", "청약", "입주권", "조합", "공급"],
        "core": ["재건축", "재개발", "정비사업", "분양", "청약", "입주권", "안전진단", "리모델링"],
    },
    {
        "key": "rent", "label": "전월세",
        "words": ["전월세", "전셋값", "전세", "월세", "보증금", "반전세", "임대", "계약갱신"],
        "core": ["전월세", "전셋값", "전세", "월세", "보증금", "임대"],
    },
    {
        "key": "auction", "label": "경매·투자",
        "words": ["경매", "공매", "낙찰", "감정가", "유찰"],
        "core": ["경매", "공매", "낙찰", "감정가"],
    },
    {
        "key": "transit", "label": "교통·입지",
        "words": ["GTX", "gtx", "광역철도", "도시철도", "지하철", "철도", "트램", "역세권", "교통호재", "개통", "연장"],
        "core": ["GTX", "gtx", "광역철도", "도시철도", "지하철", "철도", "트램", "역세권", "교통호재"],
    },
    {
        "key": "rate", "label": "금리·대출",
        "words": ["기준금리", "금리", "대출", "주담대", "DSR", "LTV", "한국은행", "한은"],
        "core": ["금리", "대출", "주담대"],
    },
    {
        "key": "policy", "label": "정책·세제",
        "words": ["양도세", "종부세", "취득세", "세제", "세금", "국토부", "정부", "대책", "규제"],
        "core": ["양도세", "종부세", "취득세", "세제", "국토부", "규제", "대책"],
    },
]

DIGEST_TAG_LIMIT = 5
DIGEST_SECTION_LIMIT = 6
DIGEST_SENTENCE_LIMIT = 88


def digest_sentence(raw: str, limit: int = DIGEST_SENTENCE_LIMIT) -> str:
    """본문 요약에서 한 문장 분량만 남긴다(인터뷰 머리말·말줄임표 정리 후 길이 제한)."""
    text = clean_text(raw)
    if not text:
        return ""
    text = re.sub(r"^(?:▶|◇|☞)\s*[^:：]{0,20}[:：]\s*", "", text)
    text = text.strip(" \t\"'“”‘’[]")
    text = re.sub(r"(?:\s*\.{2,}|\s*…+|\s*↑)+$", "", text).strip()
    first = re.search(r"[.!?]\s", text)
    if first and first.start() + 1 <= limit:
        text = text[: first.start() + 1]
    if len(text) > limit:
        cut = text[:limit]
        if " " in cut[limit // 2:]:
            cut = cut[: cut.rfind(" ")]
        text = cut.rstrip(" ,·-") + "…"
    # 문장을 끊은 뒤 남은 말줌표("나타났다....")를 다시 정리한다.
    text = re.sub(r"(?:\s*\.{2,}|\s*…+)+", "…", text).strip()
    return text


def digest_usable(article: dict) -> bool:
    """요약에 실을 수 있는 기사인지(비부동산 기사 · 분야가 다른 기사 걷러내기)."""
    title = article.get("title", "") or ""
    return any(w in title for w in DIGEST_CONTEXT_WORDS)


def digest_section_match(article: dict, sec: dict) -> bool:
    title = article.get("title", "") or ""
    if not any(w in title for w in sec["words"]):
        return False
    core = sec.get("core") or []
    if core and not any(w in title for w in core):
        return False
    anti = sec.get("anti") or []
    if anti and any(w in title for w in anti):
        strong = sec.get("strong") or []
        return any(w in title for w in strong)
    return True


def digest_tags(articles: list, limit: int = DIGEST_TAG_LIMIT) -> list:
    """오늘 기사 제목에서 많이 다뤄진 키워드 상위 N개 + 기사 수."""
    counts = {tag: 0 for tag, _ in DIGEST_TAG_GROUPS}
    usable = [a for a in articles if digest_usable(a)]
    for art in usable:
        title = art.get("title", "") or ""
        for tag, words in DIGEST_TAG_GROUPS:
            if any(w in title for w in words):
                counts[tag] += 1
    order = {tag: i for i, (tag, _) in enumerate(DIGEST_TAG_GROUPS)}
    ranked = sorted(
        ((tag, n) for tag, n in counts.items() if n > 0),
        key=lambda x: (-x[1], order.get(x[0], 99)),
    )
    return [{"word": tag, "count": n} for tag, n in ranked[:limit]]


# 문장 중간에서 잘려나온 요약(예: "따른 대출 부실이...", "그런데 정작...")은 쓰지 않는다.
SUMMARY_BAD_STARTS = (
    "그런데", "그래서", "그러나", "하지만", "다만", "이에", "이어", "한편", "또한",
    "결국", "따른", "따라", "관련", "위해", "때문", "앞서", "이후", "현재",
    "▶", "◇", "[", "(", "\u201c", "'", "\"",
)


def is_readable_summary(text: str) -> bool:
    """그대로 읽어도 말이 되는 한 문장 요약인지."""
    if not text or len(text) < 30:
        return False
    if text.endswith("?") or text.endswith("까"):
        return False
    if text.startswith(SUMMARY_BAD_STARTS):
        return False
    return True


def digest_sections(articles: list, limit: int = DIGEST_SECTION_LIMIT) -> list:
    """분야별로 대표 기사 1건(제목·한 문장 요약·원문 링크)과 관련 기사 수를 뽑는다."""
    used = set()
    out = []
    usable = [a for a in articles if digest_usable(a)]
    for sec in DIGEST_SECTIONS:
        words = sec["words"]
        matched = [a for a in usable if digest_section_match(a, sec)]
        if not matched:
            continue

        pool = [a for a in matched if a.get("url") not in used] or matched
        scored = []
        for art in pool:
            title = art.get("title", "") or ""
            sentence = digest_sentence(art.get("summary", ""))
            scored.append({
                "art": art,
                "hits": len({w for w in words if w in title}),
                "sentence": sentence if is_readable_summary(sentence) else "",
            })
        # 분야에 꼭 맞는 제목을 먼저, 그다음 말이 되는 요약이 있는 기사를 고른다(동점이면 최신).
        best = max(scored, key=lambda s: (s["hits"] + (0.9 if s["sentence"] else 0), s["hits"]))
        art = best["art"]
        used.add(art.get("url"))
        out.append({
            "key": sec["key"],
            "label": sec["label"],
            "title": art.get("title", ""),
            "summary": best["sentence"],
            "url": art.get("url", ""),
            "source": art.get("source", ""),
            "count": len(matched),
        })
        if len(out) >= limit:
            break
    return out


def build_digest(articles: list, updated_at: str = "") -> dict:
    """data/news.json에 함께 저장하는 오늘의 핵심 요약."""
    return {
        "generated_at": updated_at,
        "total": len(articles),
        "keywords": digest_tags(articles),
        "sections": digest_sections(articles),
    }


# ── 중요도 점수(importance_score) ────────────────────────────────────────
# 화면의 '중요도순' 정렬과 '🔥 주요 이슈' 배지에 쓰는 점수.
# 같은 이슈를 여러 매체가 다룬 정도(coverage_count) + 시장 핵심 키워드 + 최신성을 합친다.
KST = datetime.timezone(datetime.timedelta(hours=9))

# 시장 판단에 직접 쓰이는 말일수록 높은 가중치.
IMPORTANCE_KEYWORDS = {
    # 금리·대출: 시장 방향을 가르는 1군
    "기준금리": 12, "금리 인상": 12, "금리 인하": 12, "FOMC": 10,
    "한국은행": 8, "한은": 7, "주담대": 10, "주택담보대출": 10,
    "대출규제": 9, "DSR": 7, "LTV": 7,
    # 집값 지표·시장 심리
    "서울 집값": 12, "아파트값": 10, "집값": 10, "매수우위지수": 11,
    "KB부동산": 8, "부동산원": 6, "매매가": 6, "시세": 4,
    # 공급·정비사업·분양
    "분양가상한제": 12, "분양가": 8, "청약": 6, "분양": 6, "미분양": 7,
    "재건축": 9, "재개발": 9, "정비사업": 9, "안전진단": 6, "리모델링": 5,
    "입주권": 6, "조합설립": 5, "사업시행": 5,
    # 경매·투자
    "낙찰가율": 11, "경매": 8, "공매": 7, "감정가": 6, "유찰": 6, "낙찰": 5,
    # 교통호재
    "GTX": 9, "국가철도망": 9, "광역철도": 7, "지하철 연장": 6, "트램": 4, "역세권": 5,
    # 전월세·세제·정책
    "전셋값": 8, "전세사기": 9, "전세": 6, "월세": 5, "전월세": 6,
    "종부세": 6, "양도세": 6, "보유세": 6, "취득세": 4, "대책": 4, "규제": 4, "국토부": 5,
    # 서울·수도권 핵심 단지·지역 이슈
    "오금현대": 10, "여의도": 6, "반포": 6, "목동": 6, "강남": 5, "송파": 4, "마용성": 5,
    "공급": 4, "금리": 4, "대출": 4,
}
# 서울·수도권 기사에 주는 지역 가산점(사용자가 보는 시장과 가까운 기사 우대).
SEOUL_METRO_WORDS = [
    "서울", "수도권", "경기", "인천", "강남", "서초", "송파", "강동", "마포", "용산",
    "노원", "성동", "광진", "영등포", "양천", "구로", "남양주", "하남", "구리", "광명",
    "과천", "의왕", "성남", "분당", "일산", "평촌",
]
IMPORTANCE_KEYWORD_CAP = 36   # 키워드 가산점이 한 기사를 독점하지 않도록 상한
MAJOR_SCORE_MIN = 45          # 이 점수 이상이면 보도 1건이어도 주요 이슈로 표시
MAJOR_TOP_N = 5               # 점수 상위 N건은 무조건 주요 이슈


def _pub_ts(raw: str):
    """pubDate 문자열을 epoch 밀리초(정수)로. 실패하면 None.
    RFC822 형식이 아닌 'Sat, 05 Dec 2026'·'2026.12.03' 같은 값도 받아 준다."""
    raw = (raw or "").strip()
    if not raw:
        return None
    dt = parse_pubdate(raw)
    if dt is None:
        m = re.match(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", raw)
        if m:
            try:
                dt = datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=KST)
            except ValueError:
                dt = None
    if dt is None:
        m = re.match(r"[A-Za-z]{3},\s*(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})", raw)
        if m:
            try:
                parsed = datetime.datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%d %b %Y")
                dt = parsed.replace(tzinfo=KST)
            except ValueError:
                dt = None
    if dt is None:
        return None
    return int(dt.timestamp() * 1000)


def _recency_bonus(pub_ts, now_ms: int) -> float:
    """최신 기사 우대, 너무 오래된 기사는 감점."""
    if not pub_ts:
        return 0.0
    hours = max(0.0, (now_ms - pub_ts) / 3_600_000)
    if hours <= 3:
        return 10.0
    if hours <= 6:
        return 8.0
    if hours <= 12:
        return 6.0
    if hours <= 24:
        return 4.0
    if hours <= 48:
        return 1.0
    if hours <= 72:
        return -4.0
    return -8.0


def compute_importance(article: dict, now=None) -> float:
    """기사 하나의 중요도 점수(대략 0~90). 제목 키워드를 우선 보고 요약은 낮게 본다."""
    now = now or datetime.datetime.now(KST)
    now_ms = int(now.timestamp() * 1000)
    title = article.get("title", "") or ""
    summary = article.get("summary", "") or ""
    score = 10.0
    kw = 0.0
    for word, weight in IMPORTANCE_KEYWORDS.items():
        if word in title:
            kw += weight
        elif word in summary:
            kw += weight * 0.35
    score += min(kw, IMPORTANCE_KEYWORD_CAP)

    coverage = max(1, int(article.get("coverage_count") or 1))
    if coverage >= 2:
        score += {2: 8.0, 3: 12.0, 4: 15.0}.get(coverage, 18.0)

    if any(w in title for w in SEOUL_METRO_WORDS):
        score += 3.0

    score += _recency_bonus(article.get("pub_ts") or _pub_ts(article.get("date", "")), now_ms)
    return round(score, 1)


def apply_importance(articles: list, now=None) -> list:
    """coverage_count·pub_ts를 채우고 importance_score·is_major를 매긴 뒤
    중요도 내림차순(동점은 최신순)으로 정렬한 목록을 돌려준다."""
    now = now or datetime.datetime.now(KST)
    for art in articles:
        if not art.get("pub_ts"):
            ts = _pub_ts(art.get("date", ""))
            if ts:
                art["pub_ts"] = ts
        art["coverage_count"] = max(1, int(art.get("coverage_count") or 1))
        art["importance_score"] = compute_importance(art, now)

    ranked = sorted(articles, key=lambda a: (-a["importance_score"], -(a.get("pub_ts") or 0)))
    top_ids = {id(a) for a in ranked[:MAJOR_TOP_N]}
    for art in articles:
        art["is_major"] = bool(
            art["coverage_count"] >= 2
            or art["importance_score"] >= MAJOR_SCORE_MIN
            or id(art) in top_ids
        )
    return ranked


def select_with_category_quota(ranked: list, limit: int = NEWS_LIMIT,
                               min_economy: int = MIN_ECONOMY_COUNT) -> list:
    """중요도순으로 정렬된 후보에서 '경제·금리' 기사를 최소 min_economy건 확보한 뒤
    남은 자리를 중요도순으로 채워 limit건을 고른다(후보가 적으면 가능한 만큼).
    최종 목록은 다시 중요도 내림차순(동점 시 최신순)으로 정렬해 돌려준다."""
    def rank_key(a):
        return (-(a.get("importance_score") or 0), -(a.get("pub_ts") or 0))

    chosen = []
    chosen_ids = set()
    economy_left = min_economy
    if economy_left > 0:
        for art in ranked:
            if economy_left <= 0 or len(chosen) >= limit:
                break
            if art.get("category") == "economy":
                chosen.append(art)
                chosen_ids.add(id(art))
                economy_left -= 1
    for art in ranked:
        if len(chosen) >= limit:
            break
        if id(art) in chosen_ids:
            continue
        chosen.append(art)
        chosen_ids.add(id(art))
    chosen.sort(key=rank_key)
    return chosen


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
    articles = dedupe_similar(articles)
    for a in articles:
        ts = _pub_ts(a.get("_pub", "") or "")
        if ts:
            a["pub_ts"] = ts
    # 중요도 점수를 매긴 뒤 그 순서로 자른다(점수 없는 기사는 뒤로 밀리지 않게 원래 순서 유지).
    # 경제·금리 기사는 최소 MIN_ECONOMY_COUNT건을 확보하고 나머지를 중요도순으로 채운다.
    ranked = apply_importance(articles)
    articles = select_with_category_quota(ranked)
    print(f"Deduped similar stories: {before} -> {len(articles)}")
    cand_econ = sum(1 for a in ranked if a.get("category") == "economy")
    sel_econ = sum(1 for a in articles if a.get("category") == "economy")
    print(
        f"Candidates: total {len(ranked)} / economy {cand_econ} · "
        f"Selected: total {len(articles)} / economy {sel_econ}"
    )
    major_n = sum(1 for a in articles if a.get("is_major"))
    top_score = articles[0]["importance_score"] if articles else 0
    print(f"Major issues: {major_n} / top importance {top_score}")
    for a in articles:
        a.pop("_pub", None)

    updated_at = now.strftime("%Y.%m.%d %H:%M KST")
    digest = build_digest(articles, updated_at)
    print(
        "Digest tags: "
        + ", ".join(f"{k['word']} {k['count']}" for k in digest["keywords"])
        + " / sections: "
        + ", ".join(s["label"] for s in digest["sections"])
    )

    os.makedirs("data", exist_ok=True)
    out_path = os.path.join("data", "news.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": updated_at,
            "count": len(articles),
            "digest": digest,
            "articles": articles,
        }, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(articles)} articles to {out_path}")


def rescore_only():
    """--rescore-only: 새로 수집하지 않고 기존 data/news.json의 중요도 점수·정렬만 다시 매긴다."""
    out_path = os.path.join("data", "news.json")
    with open(out_path, encoding="utf-8") as f:
        data = json.load(f)
    articles = apply_importance(data.get("articles") or [])
    data["articles"] = articles
    data["count"] = len(articles)
    data["digest"] = build_digest(articles, data.get("updated_at", ""))
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"Rescored {len(articles)} articles in {out_path}")


def rebuild_digest_only():
    """--digest-only: 새로 수집하지 않고 기존 data/news.json에 digest만 다시 만든다."""
    out_path = os.path.join("data", "news.json")
    with open(out_path, encoding="utf-8") as f:
        data = json.load(f)
    articles = data.get("articles") or data.get("items") or []
    updated_at = data.get("updated_at", "")
    data["digest"] = build_digest(articles, updated_at)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"Rebuilt digest for {len(articles)} articles in {out_path}")


if __name__ == "__main__":
    import sys

    if "--digest-only" in sys.argv[1:]:
        rebuild_digest_only()
    elif "--rescore-only" in sys.argv[1:]:
        rescore_only()
    else:
        main()
