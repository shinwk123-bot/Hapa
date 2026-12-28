#!/usr/bin/env python3
"""서울특별시 공식 보도자료 전체 자동 수집 스크립트

- 대상: 서울시 뉴스 보도자료 게시판(bbsNo=158) 전체 — 분야 필터 없이 최신 5쪽(50건)
- 각 보도자료에 서울시 공식 분야 코드(srchCtgry) 8종을 대조해 category / categories 태그를 붙임
  (464 경제, 465 주택, 466 문화, 467 교통, 470 안전, 471 환경, 474 행정, 475 복지)
- 표준 라이브러리만 사용 (urllib.request, re, html, json, datetime)
- 메인 게시판에서 0건을 파싱하면 기존 파일을 덮어쓰지 않고 비정상 종료(exit 1)
"""
import datetime
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BOARD_URL = "https://www.seoul.go.kr/news/news_report.do"
BOARD_NO = "158"
SOURCE_URL = f"{BOARD_URL}?bbsNo={BOARD_NO}"
DETAIL_URL = BOARD_URL + "?bbsNo={bbs_no}&nttNo={ntt_no}"
MAIN_PAGES = range(1, 6)       # 최신 5쪽 = 50건
CATEGORY_PAGES = range(1, 3)   # 분야별 최신 2쪽 = 20건씩 대조
CATEGORY = "전체"
UNCATEGORIZED = "기타"
# 서울시 공식 보도자료 분야 코드 (srchCtgry) — 화면 칩 순서와 같게 둔다
CATEGORY_CODES = [
    ("465", "주택"),
    ("467", "교통"),
    ("464", "경제"),
    ("466", "문화"),
    ("470", "안전"),
    ("471", "환경"),
    ("474", "행정"),
    ("475", "복지"),
]
OUTPUT_PATH = Path(__file__).resolve().parent.parent / "data" / "seoul_press.json"
KST = datetime.timezone(datetime.timedelta(hours=9))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
TIMEOUT = 20


def fetch_html(url: str) -> str:
    """GET 요청 후 HTML 문자열 반환. 일시적 오류는 한 번 더 시도한다."""
    last_err = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(
                url,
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
        except (urllib.error.URLError, TimeoutError, OSError, UnicodeError) as exc:
            last_err = exc
            if attempt == 0:
                time.sleep(1.0)
    raise RuntimeError(f"fetch 실패: {url} ({last_err})")


def clean_text(fragment: str) -> str:
    """태그를 공백으로 바꾸고 HTML 엔티티를 풀어 한 줄 텍스트로 정리한다."""
    no_tags = re.sub(r"<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def extract_rows(raw: str):
    for tbody in re.findall(r"<tbody[^>]*>(.*?)</tbody>", raw, re.S | re.I):
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", tbody, re.S | re.I):
            yield row


def parse_items(raw: str) -> list[dict]:
    """보도자료 목록 표의 각 <tr>을 항목 dict로 바꾼다."""
    items = []
    for row in extract_rows(raw):
        ntt_match = re.search(r"fnTbbsView\(\s*['\"]?(\d+)", row)
        if not ntt_match:
            continue
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)
        if len(tds) < 4:
            continue
        subject_td = tds[1]
        anchor = re.search(r"<a\b[^>]*>(.*?)</a>", subject_td, re.S | re.I)
        title = clean_text(anchor.group(1) if anchor else subject_td)
        if not title:
            continue
        ntt_no = int(ntt_match.group(1))
        seq_text = clean_text(tds[0])
        seq_no = int(seq_text) if seq_text.isdigit() else seq_text
        has_file = ("파일있음" in row) or ("sib-ico-set-file" in row)
        department = clean_text(tds[2])
        date_text = clean_text(tds[3])
        date_match = re.search(r"\d{4}-\d{2}-\d{2}", date_text)
        date = date_match.group(0) if date_match else date_text
        items.append({
            "ntt_no": ntt_no,
            "seq_no": seq_no,
            "title": title,
            "has_file": has_file,
            "department": department,
            "date": date,
            "url": DETAIL_URL.format(bbs_no=BOARD_NO, ntt_no=ntt_no),
        })
    return items


def parse_board_total(raw: str):
    m = re.search(r"총\s*(?:<[^>]+>\s*)*([\d,]+)\s*(?:<[^>]+>\s*)*건", raw)
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def sort_key(item: dict):
    seq = item.get("seq_no")
    seq_num = seq if isinstance(seq, int) else 0
    return (item.get("date") or "", seq_num, item.get("ntt_no") or 0)


def collect_main_items() -> tuple[list[dict], int | None]:
    """분야 필터 없는 전체 보도자료 최신 5쪽을 모은다."""
    all_items = []
    board_total = None
    for page in MAIN_PAGES:
        url = f"{BOARD_URL}?curPage={page}&bbsNo={BOARD_NO}"
        raw = fetch_html(url)
        if page == 1:
            board_total = parse_board_total(raw)
        page_items = parse_items(raw)
        if not page_items:
            print(f"[warn] 메인 게시판 {page}쪽에서 항목을 찾지 못했습니다.", file=sys.stderr)
        all_items.extend(page_items)

    # 같은 글이 여러 번 잡히면 ntt_no 기준으로 첫 항목만 유지하고 최신순으로 정렬
    seen = set()
    deduped = []
    for it in all_items:
        if it["ntt_no"] in seen:
            continue
        seen.add(it["ntt_no"])
        deduped.append(it)
    deduped.sort(key=sort_key, reverse=True)
    return deduped, board_total


def build_category_map() -> dict[int, list[str]]:
    """공식 분야 코드별 최신 2쪽을 대조해 ntt_no -> 분야 이름 목록을 만든다."""
    mapping: dict[int, list[str]] = {}
    for code, name in CATEGORY_CODES:
        for page in CATEGORY_PAGES:
            url = f"{BOARD_URL}?curPage={page}&bbsNo={BOARD_NO}&srchCtgry={code}"
            try:
                raw = fetch_html(url)
            except Exception as exc:  # 한 분야가 일시적으로 실패해도 전체 수집은 계속
                print(f"[warn] 분야 {code}({name}) {page}쪽 수집 실패: {exc}", file=sys.stderr)
                continue
            for it in parse_items(raw):
                names = mapping.setdefault(it["ntt_no"], [])
                if name not in names:
                    names.append(name)
            time.sleep(0.1)
    return mapping


def main() -> int:
    try:
        items, board_total = collect_main_items()
    except Exception as exc:
        print(f"[error] 메인 게시판 수집 실패: {exc}", file=sys.stderr)
        return 1
    if not items:
        print("[error] 서울시 보도자료를 0건만 파싱했습니다. 기존 파일을 유지합니다.", file=sys.stderr)
        return 1

    cat_map = build_category_map()
    for it in items:
        cats = cat_map.get(it["ntt_no"]) or []
        if not cats:
            cats = [UNCATEGORIZED]
        it["category"] = cats[0]
        it["categories"] = cats

    payload = {
        "updated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"),
        "source_url": SOURCE_URL,
        "category": CATEGORY,
        "total_count": len(items),
        "items": items,
    }
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = OUTPUT_PATH.with_name(OUTPUT_PATH.name + ".tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(OUTPUT_PATH)

    counts: dict[str, int] = {}
    for it in items:
        for c in it["categories"]:
            counts[c] = counts.get(c, 0) + 1
    summary = ", ".join(f"{name} {counts.get(name, 0)}" for _, name in CATEGORY_CODES)
    print(f"저장 완료: {OUTPUT_PATH} · {len(items)}건 (게시판 전체 {board_total}건)")
    print(f"분야별 건수(중복 포함): {summary}, {UNCATEGORIZED} {counts.get(UNCATEGORIZED, 0)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        sys.exit(1)
