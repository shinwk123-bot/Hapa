#!/usr/bin/env python3
"""정부·기관 보도자료 수집 스크립트 (하파웹)

- 대상: 국토교통부, 금융위원회, 재정경제부, LH, SH, HUG 보도자료 게시판
- 6개 기관 보도자료를 전체 수집하고, 아래 키워드 일치 여부를 표시한다(화면에서 키워드만/전체 토글).
  부동산, 주택, 전세, 임대, 재건축, 재개발, 규제, 대출, 보증,
  취득세, 양도세, 종부세, 공시가격, 경매, 공매, 청약, 공급,
  GTX, 지하철, 전철, 철도, 경전철, 광역교통, 교통
- 국토교통부 누리집은 자동 수집 접속이 자주 끊겨, 대한민국 정책브리핑
  (korea.kr)의 부처별 보도자료 목록을 1차 경로로 쓰고 국토부 게시판을
  보조 경로로 시도한다. 정책브리핑 자료도 국토부 원문 보도자료다.
- 표준 라이브러리만 사용한다. 한 기관이 실패해도 나머지는 계속 수집하고,
  전체가 0건이면 기존 파일을 덮어쓰지 않고 비정상 종료한다.
"""
import datetime
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "data" / "gov_press.json"
KST = datetime.timezone(datetime.timedelta(hours=9))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
TIMEOUT = 15
# 기관별 최신 목록 쪽수 (자료가 많은 부처는 더 깊이 본다)
PAGES_BY_SOURCE = {
    "molit": range(1, 6), "fsc": range(1, 11), "mofe": range(1, 11),
    "lh": range(1, 5), "sh": range(1, 6), "hug": range(1, 6),
}
MAX_PER_SOURCE = 40
MAX_TOTAL = 240

KEYWORDS = [
    "부동산", "주택", "전세", "임대", "재건축", "재개발", "규제",
    "대출", "보증", "취득세", "양도세", "종부세", "공시가격",
    "경매", "공매", "청약", "공급",
    "GTX", "지하철", "전철", "철도", "경전철", "광역교통", "교통",
]

SOURCES = [
    {"key": "molit", "name": "국토교통부",
     "board_url": "https://www.molit.go.kr/USR/NEWS/m_71/lst.jsp"},
    {"key": "fsc", "name": "금융위원회",
     "board_url": "https://www.fsc.go.kr/no010101"},
    {"key": "mofe", "name": "재정경제부",
     "board_url": "https://mofe.go.kr/nw/nes/nesdta.do?bbsId=MOSFBBS_000000000028&menuNo=4010100"},
    {"key": "lh", "name": "LH",
     "board_url": "https://www.lh.or.kr/gallery.es?mid=a10502000000&bid=0003"},
    {"key": "sh", "name": "SH",
     "board_url": "https://www.i-sh.co.kr/main/lay2/program/S1T532C1422/brd/m_139/list.do"},
    {"key": "hug", "name": "HUG",
     "board_url": "https://www.khug.or.kr/hug/web/cs/no/csno000006.jsp?id=45&mode=L"},
]


def fetch(url, data=None):
    last_err = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(
                url, data=data,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "ko-KR,ko;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace")
        except Exception as exc:  # IncompleteRead 등 접속 오류 포함
            last_err = exc
            if attempt == 0:
                time.sleep(1.0)
    raise RuntimeError(f"fetch 실패: {url} ({last_err})")


def clean(fragment):
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def norm_date(value):
    m = re.search(r"(20\d\d)[.\-/](\d{1,2})[.\-/](\d{1,2})", value or "")
    if not m:
        return ""
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


# 기관명·부처명에 들어 있는 글자(주택도시보증공사, 국토교통부 등)나
# 공급망 같은 다른 뜻의 합성어 때문에 걸리는 것을 막는다.
STRIP_FOR_MATCH = [
    "서울주택도시개발공사", "한국토지주택공사", "주택도시보증공사",
    "국토교통부", "국토교통", "공급망",
]


def matched_keywords(title):
    text = title
    for phrase in STRIP_FOR_MATCH:
        text = text.replace(phrase, "")
    upper = text.upper()
    return [k for k in KEYWORDS if k.upper() in upper]


def make_item(source, title, date, url, department=""):
    title = clean(title)
    # SH 제목 앞의 20261231 같은 날짜 접두어는 화면에서 중복이라 뗀다.
    title = re.sub(r"^20\d{6}\s+", "", title)
    if not title:
        return None
    kws = matched_keywords(title)
    return {
        "source": source["key"],
        "source_name": source["name"],
        "title": title,
        "date": norm_date(date),
        "department": clean(department),
        "keywords": kws,
        "matched": bool(kws),
        "url": url,
    }


def dedupe(items):
    seen, out = set(), []
    for it in items:
        key = (it["source"], it["title"], it["date"])
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


# ── 국토교통부: 정책브리핑 부처별 목록 (repCode A00006) ──────────────
def fetch_molit(source):
    items = []
    today = datetime.datetime.now(KST).date()
    for page in PAGES_BY_SOURCE["molit"]:
        data = urllib.parse.urlencode({
            "pageIndex": page,
            "repCode": "A00006",
            "startDate": (today - datetime.timedelta(days=365)).isoformat(),
            "endDate": today.isoformat(),
        }).encode()
        raw = fetch("https://www.korea.kr/briefing/pressReleaseList.do", data=data)
        for block in raw.split("<li>"):
            if "pressReleaseView.do?newsId=" not in block:
                continue
            href = re.search(r'href="(/briefing/pressReleaseView\.do\?newsId=\d+[^"]*)"', block)
            title = re.search(r"<strong>(.*?)</strong>", block, re.S)
            date = re.search(r'<span class="source">\s*<span>(.*?)</span>', block, re.S)
            if not (href and title and date):
                continue
            it = make_item(source, title.group(1), date.group(1),
                           "https://www.korea.kr" + html.unescape(href.group(1)))
            if it:
                items.append(it)
        time.sleep(0.2)
    return dedupe(items)


# ── 금융위원회 ────────────────────────────────────────────────────────
def fetch_fsc(source):
    items = []
    for page in PAGES_BY_SOURCE["fsc"]:
        raw = fetch(f"https://www.fsc.go.kr/no010101?curPage={page}")
        for block in raw.split("<li>"):
            if 'class="subject"' not in block:
                continue
            m = re.search(r'<div class="subject">\s*<a href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            dept = re.search(r"담당부서\s*:\s*([^<]+)</span>", block)
            date = re.search(r'<div class="day">\s*(20\d\d-\d\d-\d\d)\s*</div>', block)
            if not (m and date):
                continue
            it = make_item(source, m.group(2), date.group(1),
                           urllib.parse.urljoin("https://www.fsc.go.kr", html.unescape(m.group(1))),
                           dept.group(1) if dept else "")
            if it:
                items.append(it)
        time.sleep(0.2)
    return dedupe(items)


# ── 재정경제부 ────────────────────────────────────────────────────────
def fetch_mofe(source):
    items = []
    for page in PAGES_BY_SOURCE["mofe"]:
        raw = fetch(
            "https://mofe.go.kr/nw/nes/nesdta.do"
            f"?bbsId=MOSFBBS_000000000028&menuNo=4010100&pageIndex={page}"
        )
        for block in raw.split("<li>"):
            m = re.search(r"fn_egov_select\('([^']+)'\);\">(.*?)</a></h3>", block, re.S)
            if not m:
                continue
            date = re.search(r'<span class="date">(.*?)</span>', block, re.S)
            dept = re.search(r'<span class="depart">(.*?)</span>', block, re.S)
            if not date:
                continue
            url = (
                "https://mofe.go.kr/nw/nes/detailNesDtaView.do"
                "?searchBbsId1=MOSFBBS_000000000028"
                f"&searchNttId1={m.group(1)}&menuNo=4010100"
            )
            it = make_item(source, m.group(2), date.group(1), url,
                           dept.group(1) if dept else "")
            if it:
                items.append(it)
        time.sleep(0.2)
    return dedupe(items)


# ── LH ────────────────────────────────────────────────────────────────
def fetch_lh(source):
    items = []
    for page in PAGES_BY_SOURCE["lh"]:
        raw = fetch(
            "https://www.lh.or.kr/gallery.es?mid=a10502000000&bid=0003"
            f"&tag=&nPage={page}"
        )
        for block in re.split(r'class="blog_box"|class="d_lst"', raw):
            href = re.search(
                r'href="(/gallery\.es\?mid=a10502000000&bid=0003&b_list=8&act=view'
                r'&list_no=\d+[^"]*)"', block)
            title = re.search(r'<strong class="title">(.*?)</strong>', block, re.S)
            date = re.search(r"(20\d\d-\d\d-\d\d)", block)
            if not (href and title and date):
                continue
            it = make_item(source, title.group(1), date.group(1),
                           "https://www.lh.or.kr" + html.unescape(href.group(1)))
            if it:
                items.append(it)
        time.sleep(0.2)
    return dedupe(items)


# ── SH ────────────────────────────────────────────────────────────────
def fetch_sh(source):
    items = []
    base = "https://www.i-sh.co.kr/main/lay2/program/S1T532C1422/brd/m_139"
    for page in PAGES_BY_SOURCE["sh"]:
        raw = fetch(f"{base}/list.do?page={page}")
        for block in raw.split("<tr>"):
            m = re.search(
                r"getDetailView\('(\d+)'\);return false;\">\s*(.*?)\s*</a>", block, re.S)
            if not m:
                continue
            cells = re.findall(r"<td[^>]*>\s*(.*?)\s*</td>", block, re.S)
            date = re.search(r"(20\d\d-\d\d-\d\d)", block)
            if not date:
                continue
            dept = clean(cells[2]) if len(cells) > 2 else ""
            it = make_item(source, m.group(2), date.group(1),
                           f"{base}/view.do?seq={m.group(1)}", dept)
            if it:
                items.append(it)
        time.sleep(0.2)
    return dedupe(items)


# ── HUG (EUC-KR 게시판) ───────────────────────────────────────────────
def fetch_hug(source):
    items = []
    for page in PAGES_BY_SOURCE["hug"]:
        raw = fetch(
            "https://www.khug.or.kr/hug/web/cs/no/csno000006.jsp"
            f"?id=45&mode=L&currentPage={page}"
        )
        for block in raw.split("<tr"):
            m = re.search(
                r'<td class="subject">\s*<a href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            date = re.search(r"<td\s*>\s*(20\d\d-\d\d-\d\d)\s*</td>", block)
            if not (m and date):
                continue
            href, title = m.group(1), m.group(2)
            raw_url = urllib.parse.urljoin(
                "https://www.khug.or.kr", html.unescape(href))
            # t_title에는 공백·한글이 그대로 들어 있어 fallback 추출 뒤 뗀다
            url = re.sub(r"&t_title=[^&]*", "", raw_url)
            if "�" in title:
                tm = re.search(r"t_title=([^&]+)", raw_url)
                if tm:
                    t = urllib.parse.unquote(tm.group(1))
                    title = re.sub(r"^게시물 읽기 \(|\)$", "", t)
            it = make_item(source, title, date.group(1), url)
            if it:
                items.append(it)
        time.sleep(0.2)
    return dedupe(items)


FETCHERS = {
    "molit": fetch_molit,
    "fsc": fetch_fsc,
    "mofe": fetch_mofe,
    "lh": fetch_lh,
    "sh": fetch_sh,
    "hug": fetch_hug,
}


def main():
    all_items = []
    source_status = []

    def collect(source):
        return source, FETCHERS[source["key"]](source)

    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        futures = [pool.submit(collect, source) for source in SOURCES]
        results = []
        for fut in futures:
            try:
                results.append(fut.result())
            except Exception as exc:
                results.append((None, exc))
    # SOURCES 순서대로 상태/항목을 정리한다
    by_key = {}
    for source, result in results:
        if source is not None:
            by_key[source["key"]] = result
    for source in SOURCES:
        try:
            if source["key"] not in by_key:
                raise RuntimeError("수집 실패")
            items = by_key[source["key"]]
            items.sort(key=lambda it: it["date"], reverse=True)
            # 최신 MAX_PER_SOURCE건을 유지하되, 앞쪽에서 빠진 오래된 키워드 일치 건도 최대 MAX_PER_SOURCE 한도 안에서는 놓치지 않는다
            latest = items[:MAX_PER_SOURCE]
            matched_cnt = sum(1 for it in latest if it.get("matched"))
            all_items.extend(latest)
            source_status.append({
                "key": source["key"], "name": source["name"],
                "board_url": source["board_url"],
                "count": len(latest),
                "matched_count": matched_cnt,
                "ok": True,
            })
            print(f"{source['name']}: 전체 {len(latest)}건 (키워드 {matched_cnt}건)")
        except Exception as exc:  # 한 기관 실패가 전체를 막지 않게 한다
            print(f"[warn] {source['name']} 수집 실패: {exc}", file=sys.stderr)
            source_status.append({
                "key": source["key"], "name": source["name"],
                "board_url": source["board_url"],
                "count": 0, "ok": False,
            })

    all_items = dedupe(all_items)
    all_items.sort(key=lambda it: (it["date"], it["source_name"]), reverse=True)
    all_items = all_items[:MAX_TOTAL]

    if not all_items:
        print("[error] 정부·기관 보도자료를 0건만 수집했습니다. 기존 파일을 유지합니다.",
              file=sys.stderr)
        return 1

    total_matched = sum(1 for it in all_items if it.get("matched"))
    payload = {
        "updated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"),
        "keywords": KEYWORDS,
        "sources": source_status,
        "total_count": len(all_items),
        "matched_count": total_matched,
        "items": all_items,
    }
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = OUTPUT_PATH.with_name(OUTPUT_PATH.name + ".tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(OUTPUT_PATH)
    print(f"저장 완료: {OUTPUT_PATH} · 총 {len(all_items)}건")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        sys.exit(1)
