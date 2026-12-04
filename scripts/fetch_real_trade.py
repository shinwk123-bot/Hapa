#!/usr/bin/env python3
"""서울·수도권(경기·인천) 아파트·연립다세대 매매 실거래가 수집

출력:
    data/trades/YYYYMM.json   월별 파일 (지도 기간 필터가 필요한 월만 내려받는다)
    data/trades_index.json    사용 가능한 월 목록·건수 인덱스
    data/real_trades.json     기존 호환용 (최근 2개월 통합 · 예전 페이지/캐시 대비)

- 국토교통부 실거래가 공개시스템(data.go.kr) OpenAPI 사용
- API 키는 환경변수 DATA_GO_KR_API_KEY 에서만 읽는다 (코드/저장소에 하드코딩 금지)

사용:
    # 매일 갱신(기본): 이번 달 + 지난 달만 새로 받아 월별 파일을 덮어쓴다
    DATA_GO_KR_API_KEY=... python3 scripts/fetch_real_trade.py

    # 특정 월만
    DATA_GO_KR_API_KEY=... python3 scripts/fetch_real_trade.py --months 202612,202611

    # 과거 채우기: 없는 월 파일만 한 번에 수집 (기본 최근 13개월)
    DATA_GO_KR_API_KEY=... python3 scripts/fetch_real_trade.py --backfill
    DATA_GO_KR_API_KEY=... python3 scripts/fetch_real_trade.py --backfill --months-back 24
    DATA_GO_KR_API_KEY=... python3 scripts/fetch_real_trade.py --backfill --force   # 있는 월도 다시

좌표:
    data/dong_coords.json      자치구/시·구 + 법정동 중심 좌표 (한 번 만들어 커밋)
    data/geocode_cache.json    단지/지번 단위 좌표 캐시 (있으면 우선 사용, 없으면 동 중심 + 지터)
    좌표가 없는 법정동은 data/missing_dongs.txt 에 남는다 → 지오코딩해 dong_coords.json 에 추가

안전장치:
    모은 거래가 MIN_TOTAL 건에 못 미치면(API 장애·차단 등) 파일을 하나도 덮어쓰지 않고 exit 1.
    월별 파일도 기존 건수의 60% 미만으로 줄어들면 덮어쓰지 않는다(일시 장애 방어).
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
TRADES_DIR = DATA_DIR / "trades"
INDEX_PATH = DATA_DIR / "trades_index.json"
LEGACY_PATH = DATA_DIR / "real_trades.json"

APT_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade"
RH_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcRHTrade2/getRTMSDataSvcRHTrade2"

KST = timezone(timedelta(hours=9))

SEOUL = [
    ("11110", "종로구"), ("11140", "중구"), ("11170", "용산구"), ("11200", "성동구"),
    ("11215", "광진구"), ("11230", "동대문구"), ("11260", "중랑구"), ("11290", "성북구"),
    ("11305", "강북구"), ("11320", "도봉구"), ("11350", "노원구"), ("11380", "은평구"),
    ("11410", "서대문구"), ("11440", "마포구"), ("11470", "양천구"), ("11500", "강서구"),
    ("11530", "구로구"), ("11545", "금천구"), ("11560", "영등포구"), ("11590", "동작구"),
    ("11620", "관악구"), ("11650", "서초구"), ("11680", "강남구"), ("11710", "송파구"),
    ("11740", "강동구"),
]

# 경기 — 2026-12 API 응답으로 코드 유효성 확인(totalCount>0)한 법정동코드만 넣는다.
GYEONGGI = [
    ("41111", "수원시 장안구"), ("41113", "수원시 권선구"), ("41115", "수원시 팔달구"),
    ("41117", "수원시 영통구"),
    ("41131", "성남시 수정구"), ("41133", "성남시 중원구"), ("41135", "성남시 분당구"),
    ("41150", "의정부시"),
    ("41171", "안양시 만안구"), ("41173", "안양시 동안구"),
    ("41192", "부천시 원미구"), ("41194", "부천시 소사구"), ("41196", "부천시 오정구"),
    ("41210", "광명시"),
    ("41281", "고양시 덕양구"), ("41285", "고양시 일산동구"), ("41287", "고양시 일산서구"),
    ("41290", "과천시"), ("41310", "구리시"), ("41360", "남양주시"), ("41390", "시흥시"),
    ("41450", "하남시"), ("41463", "용인시 기흥구"), ("41465", "용인시 수지구"),
    ("41480", "파주시"), ("41570", "김포시"),
]

# 인천 — 2026년 서구가 서해구·검단구로 분구되어 28260(서구)은 응답 0건.
INCHEON = [
    ("28177", "인천 미추홀구"), ("28185", "인천 연수구"), ("28200", "인천 남동구"),
    ("28237", "인천 부평구"), ("28245", "인천 계양구"),
    ("28275", "인천 서해구"), ("28290", "인천 검단구"),
]

REGIONS = [("서울", SEOUL), ("경기", GYEONGGI), ("인천", INCHEON)]
ALL_DISTRICTS = SEOUL + GYEONGGI + INCHEON
LAWD_TO_NAME = dict(ALL_DISTRICTS)

MONTHLY_TARGET = 2200       # 월별 파일 목표 건수 (약 260~300KB)
MAX_PER_DISTRICT = 70       # 1차 선별: 시·구별 최신순 상한 (지역 균형)
MAX_PAGES = 3               # 시·구×월 API 페이지 상한 (numOfRows=1000 → 최대 3,000건)
MIN_MONTH = 300             # 이보다 적으면 해당 월 파일을 덮어쓰지 않는다
MIN_TOTAL = 500             # 전체가 이보다 적으면 아무 파일도 건드리지 않고 exit 1
DEFAULT_MONTHS_BACK = 13    # --backfill 기본 범위 (이번 달 포함 13개월 = 최근 1년 + 이번 달)
JITTER_DEG_LAT = 0.0013     # 동 중심에서 단지별 고정 지터 (±약 140m)
JITTER_DEG_LNG = 0.0017

FIELDS = ["name", "district", "dong", "jibun", "lat", "lng", "date", "price",
          "area", "floor", "year", "type", "approx"]

MISSING_FILE = DATA_DIR / "missing_dongs.txt"


# ---------------------------------------------------------------- 달력 유틸

def month_add(month: str, delta: int) -> str:
    y, m = int(month[:4]), int(month[4:])
    total = y * 12 + (m - 1) + delta
    return f"{total // 12:04d}{total % 12 + 1:02d}"


def month_span(start: str, end: str) -> list[str]:
    out, cur = [], start
    while cur <= end:
        out.append(cur)
        cur = month_add(cur, 1)
        if len(out) > 240:
            break
    return out


# ---------------------------------------------------------------- HTTP / 파싱

def http_get(url: str, params: dict, retries: int = 3) -> bytes:
    qs = urllib.parse.urlencode(params, safe="")
    req = urllib.request.Request(f"{url}?{qs}", headers={"User-Agent": "hapa-real-trade/1.2"})
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.2 * (attempt + 1))
    raise last  # type: ignore[misc]


def parse_items(xml_bytes: bytes):
    """응답 XML → (items, totalCount). 실패 시 ([], 0)."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return [], 0
    body = root.find("body")
    if body is None:
        # 오류 응답(resultCode != 000)은 items 가 없다
        return [], 0
    try:
        total = int((body.findtext("totalCount") or "0").strip() or 0)
    except ValueError:
        total = 0
    items = []
    for item in body.iter("item"):
        row = {}
        for child in item:
            row[child.tag] = (child.text or "").strip()
        if row:
            items.append(row)
    return items, total


def fetch_month(kind: str, lawd: str, month: str, key: str):
    url = APT_URL if kind == "apt" else RH_URL
    out = []
    page = 1
    while page <= MAX_PAGES:
        params = {
            "serviceKey": key,
            "LAWD_CD": lawd,
            "DEAL_YMD": month,
            "numOfRows": "1000",
            "pageNo": str(page),
        }
        try:
            raw = http_get(url, params)
        except Exception as e:  # noqa: BLE001
            print(f"  ! {lawd} {month} {kind} p{page} 실패: {e}", file=sys.stderr)
            break
        items, total = parse_items(raw)
        out.extend(items)
        if not items or len(out) >= total:
            break
        page += 1
    return kind, lawd, month, out


# ---------------------------------------------------------------- 정규화

def num(s, default=None):
    if s is None:
        return default
    s = str(s).replace(",", "").strip()
    if not s:
        return default
    try:
        return float(s)
    except ValueError:
        return default


def jitter(seed: str, lat: float, lng: float):
    h = hashlib.md5(seed.encode("utf-8")).digest()
    dy = (h[0] / 255.0 - 0.5) * 2 * JITTER_DEG_LAT
    dx = (h[1] / 255.0 - 0.5) * 2 * JITTER_DEG_LNG
    return round(lat + dy, 5), round(lng + dx, 5)


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def normalize_rows(raw_rows, dong_coords: dict, geo_cache: dict):
    """(kind, lawd, month, item) 목록 → 달·중복 제거된 레코드 목록."""
    seen = set()
    records = []
    for kind, lawd, month, it in raw_rows:
        if it.get("cdealType"):  # 계약 해제된 거래 제외
            continue
        name = it.get("aptNm") or it.get("mhouseNm") or ""
        dong = it.get("umdNm") or ""
        jibun = it.get("jibun") or ""
        price = num(it.get("dealAmount"))
        area = num(it.get("excluUseAr"))
        if not name or price is None or not dong:
            continue
        try:
            y = int(it.get("dealYear") or 0)
            m = int(it.get("dealMonth") or 0)
            d = int(it.get("dealDay") or 0)
        except ValueError:
            continue
        if not (2000 < y < 2100 and 1 <= m <= 12 and 1 <= d <= 31):
            continue
        date = f"{y:04d}-{m:02d}-{d:02d}"
        floor = it.get("floor") or ""
        year = it.get("buildYear") or ""
        area_r = round(area, 2) if area else None
        sig = (lawd, dong, jibun, name, area_r, floor, int(price), date)
        if sig in seen:
            continue
        seen.add(sig)

        # 좌표: 단지/지번 캐시 → 동 중심 + 고정 지터
        ck = f"{lawd}|{dong}|{jibun}"
        base = geo_cache.get(ck) or dong_coords.get(f"{lawd}|{dong}")
        approx = 0
        if base:
            lat, lng = float(base[0]), float(base[1])
            if ck not in geo_cache:
                lat, lng = jitter(f"{lawd}|{dong}|{jibun}|{name}", lat, lng)
                approx = 1
        else:
            lat = lng = None
        records.append({
            "lawd": lawd, "district": LAWD_TO_NAME[lawd], "dong": dong, "jibun": jibun,
            "name": name, "price": int(price), "area": area_r, "floor": floor,
            "year": year, "date": date, "type": 0 if kind == "apt" else 1,
            "lat": lat, "lng": lng, "approx": approx, "month": month,
        })
    return records


def select_balanced(records, target: int = MONTHLY_TARGET):
    """시·구별 최신순 상한으로 균형 배분 후, 남는 예산은 전체 최신순으로 보충."""
    per_dist = min(max(1, target // len(ALL_DISTRICTS)), MAX_PER_DISTRICT)
    by_dist = {}
    for r in records:
        by_dist.setdefault(r["lawd"], []).append(r)
    picked, rest = [], []
    for lawd, _ in ALL_DISTRICTS:
        rows = sorted(by_dist.get(lawd, []), key=lambda r: (r["date"], r["price"]), reverse=True)
        picked.extend(rows[:per_dist])
        rest.extend(rows[per_dist:])
    if len(picked) < target:
        rest.sort(key=lambda r: (r["date"], r["price"]), reverse=True)
        picked.extend(rest[: target - len(picked)])
    if len(picked) > target:
        picked.sort(key=lambda r: (r["date"], r["price"]), reverse=True)
        picked = picked[:target]
    picked.sort(key=lambda r: (r["date"], r["district"]), reverse=True)
    return picked


def to_array(r) -> list:
    return [r["name"], r["district"], r["dong"], r["jibun"], r["lat"], r["lng"],
            r["date"], r["price"], r["area"], r["floor"], r["year"], r["type"], r["approx"]]


def now_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")


def regions_payload() -> dict:
    return {label: [name for _, name in rows] for label, rows in REGIONS}


# ---------------------------------------------------------------- 파일 쓰기

def month_path(month: str) -> Path:
    return TRADES_DIR / f"{month}.json"


def read_month_file(month: str):
    d = load_json(month_path(month))
    trades = d.get("trades") if isinstance(d.get("trades"), list) else None
    return trades


def write_month_file(month: str, picked) -> int:
    TRADES_DIR.mkdir(parents=True, exist_ok=True)
    trades = [to_array(r) for r in picked]
    out = {
        "month": month,
        "generated": now_kst(),
        "source": "국토교통부 실거래가 공개시스템 (data.go.kr)",
        "count": len(trades),
        "regions": regions_payload(),
        "districts": [name for _, name in ALL_DISTRICTS],
        "fields": FIELDS,
        "trades": trades,
    }
    p = month_path(month)
    p.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return p.stat().st_size


def rebuild_index() -> dict:
    """data/trades/*.json 을 훑어 인덱스를 다시 만든다."""
    TRADES_DIR.mkdir(parents=True, exist_ok=True)
    months = []
    total = 0
    district_counts: dict[str, int] = {}
    for p in sorted(TRADES_DIR.glob("*.json")):
        month = p.stem
        if len(month) != 6 or not month.isdigit():
            continue
        d = load_json(p)
        trades = d.get("trades") if isinstance(d.get("trades"), list) else []
        if not trades:
            continue
        months.append({"month": month, "count": len(trades),
                       "generated": d.get("generated", ""), "bytes": p.stat().st_size})
        total += len(trades)
        for t in trades:
            if isinstance(t, list) and len(t) > 1:
                district_counts[t[1]] = district_counts.get(t[1], 0) + 1
    months.sort(key=lambda x: x["month"], reverse=True)
    order = [name for _, name in ALL_DISTRICTS]
    out = {
        "generated": now_kst(),
        "source": "국토교통부 실거래가 공개시스템 (data.go.kr)",
        "fields": FIELDS,
        "regions": regions_payload(),
        "districts": order,
        "districtCounts": {n: district_counts[n] for n in order if n in district_counts},
        "months": months,
        "totalCount": total,
    }
    INDEX_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return out


def write_legacy(index: dict, latest_n: int = 2) -> int:
    """기존 페이지/캐시 호환용 통합 파일 (최근 n개월)."""
    months = [m["month"] for m in index["months"][:latest_n]]
    trades = []
    for month in months:
        rows = read_month_file(month) or []
        trades.extend(rows)
    trades.sort(key=lambda t: (t[6] if len(t) > 6 else "", t[7] if len(t) > 7 else 0), reverse=True)
    dist_counts: dict[str, int] = {}
    for t in trades:
        if len(t) > 1:
            dist_counts[t[1]] = dist_counts.get(t[1], 0) + 1
    order = [name for _, name in ALL_DISTRICTS]
    out = {
        "generated": now_kst(),
        "source": "국토교통부 실거래가 공개시스템 (data.go.kr)",
        "months": months,
        "count": len(trades),
        "regions": regions_payload(),
        "districts": order,
        "districtCounts": {n: dist_counts[n] for n in order if n in dist_counts},
        "fields": FIELDS,
        "trades": trades,
    }
    LEGACY_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(trades)


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", default="", help="쉼표 구분 YYYYMM (기본: 이번 달, 지난 달)")
    ap.add_argument("--backfill", action="store_true", help="과거 월 중 파일이 없는 달을 한 번에 수집")
    ap.add_argument("--months-back", type=int, default=DEFAULT_MONTHS_BACK,
                    help=f"--backfill 범위(개월, 기본 {DEFAULT_MONTHS_BACK})")
    ap.add_argument("--from", dest="from_month", default="", help="시작 월 YYYYMM (--with --to)")
    ap.add_argument("--to", dest="to_month", default="", help="끝 월 YYYYMM")
    ap.add_argument("--force", action="store_true", help="이미 있는 월 파일도 다시 받는다")
    ap.add_argument("--no-legacy", action="store_true", help="real_trades.json 은 다시 쓰지 않는다")
    ap.add_argument("--out", default=str(LEGACY_PATH))
    args = ap.parse_args()

    key = os.environ.get("DATA_GO_KR_API_KEY", "").strip()
    if not key:
        print("DATA_GO_KR_API_KEY 환경변수가 없습니다.", file=sys.stderr)
        return 2

    now = datetime.now(KST)
    cur_month = now.strftime("%Y%m")
    prev_month = month_add(cur_month, -1)

    if args.months:
        requested = [m.strip() for m in args.months.split(",") if m.strip()]
    elif args.from_month or args.to_month:
        end = args.to_month or cur_month
        start = args.from_month or month_add(end, -(DEFAULT_MONTHS_BACK - 1))
        requested = month_span(start, end)
    elif args.backfill:
        end = args.to_month or cur_month
        start = args.from_month or month_add(end, -(args.months_back - 1))
        requested = month_span(start, end)
    else:
        requested = [cur_month, prev_month]

    requested = sorted({m for m in requested if len(m) == 6 and m.isdigit()})

    # 과거 채우기(--backfill · --from/--to)에서만 이미 있는 월을 건너뛴다.
    # 매일 기본 실행(이번 달·지난 달)은 신고가 계속 쌓이므로 항상 다시 받는다.
    skip_existing = (args.backfill or args.from_month or args.to_month) and not (args.force or args.months)
    explicit = not skip_existing
    todo = []
    skipped = []
    for m in requested:
        if not explicit and month_path(m).exists():
            skipped.append(m)
        else:
            todo.append(m)
    if skipped:
        print(f"이미 있는 월 {len(skipped)}개 건너뜀: {','.join(skipped)}", file=sys.stderr)
    if not todo:
        print("새로 받을 월이 없습니다. 인덱스만 갱신합니다.", file=sys.stderr)
        idx = rebuild_index()
        if not args.no_legacy:
            n = write_legacy(idx)
            print(f"호환 파일 갱신: {args.out} · {n}건", file=sys.stderr)
        return 0

    dong_coords = load_json(DATA_DIR / "dong_coords.json")
    geo_cache = load_json(DATA_DIR / "geocode_cache.json")

    # 1) 수집
    jobs = [(kind, lawd, month) for month in todo for lawd, _ in ALL_DISTRICTS for kind in ("apt", "rh")]
    t0 = time.time()
    raw_rows = []
    with futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch_month, k, l, m, key) for k, l, m in jobs]
        for fut in futures.as_completed(futs):
            kind, lawd, month, items = fut.result()
            print(f"  · {LAWD_TO_NAME[lawd]} {month} {kind}: {len(items)}건", file=sys.stderr)
            for it in items:
                raw_rows.append((kind, lawd, month, it))
    print(f"수집 완료: {len(raw_rows)}건 · {len(todo)}개월 / {time.time() - t0:.1f}s", file=sys.stderr)
    if not raw_rows:
        print("수집된 거래가 0건입니다(API 차단·키 오류 가능). 기존 파일을 그대로 둡니다.", file=sys.stderr)
        return 1

    # 2) 정규화 (월별)
    records = normalize_rows(raw_rows, dong_coords, geo_cache)
    by_month: dict[str, list] = {}
    for r in records:
        by_month.setdefault(r["month"], []).append(r)

    missing = sorted({f"{r['lawd']}|{r['dong']}" for r in records if r["lat"] is None})
    if missing:
        MISSING_FILE.write_text("\n".join(missing) + "\n", encoding="utf-8")
        print(f"좌표 없는 법정동 {len(missing)}곳 → {MISSING_FILE}", file=sys.stderr)

    # 3) 월별 선별
    planned = {}
    for month in todo:
        rows = [r for r in by_month.get(month, []) if r["lat"] is not None]
        planned[month] = select_balanced(rows)

    picked_total = sum(len(v) for v in planned.values())
    if picked_total < MIN_TOTAL:
        print(f"선별된 거래가 {picked_total}건뿐입니다(기준 {MIN_TOTAL}). 기존 파일을 그대로 둡니다.",
              file=sys.stderr)
        return 1

    # 4) 월별 파일 쓰기
    wrote, kept = [], []
    for month in todo:
        picked = planned[month]
        existing = read_month_file(month)
        old_n = len(existing) if existing else 0
        if not picked:
            kept.append((month, 0, old_n, "수집 0건"))
            continue
        if old_n and len(picked) < max(MIN_MONTH, int(old_n * 0.6)):
            kept.append((month, len(picked), old_n, "건수 급감"))
            continue
        size = write_month_file(month, picked)
        wrote.append((month, len(picked), size / 1024))
    for month, n, size_kb in wrote:
        print(f"저장: {month_path(month)} · {n}건 · {size_kb:.0f}KB", file=sys.stderr)
    for month, n, old_n, why in kept:
        print(f"건너뜀: {month} (새 {n}건 / 기존 {old_n}건 · {why})", file=sys.stderr)

    # 5) 인덱스 · 호환 파일
    idx = rebuild_index()
    print(f"인덱스: {INDEX_PATH} · {len(idx['months'])}개월 · {idx['totalCount']}건", file=sys.stderr)
    if not args.no_legacy:
        n = write_legacy(idx)
        out_path = Path(args.out)
        if out_path != LEGACY_PATH:
            out_path.write_bytes(LEGACY_PATH.read_bytes())
        print(f"호환 파일: {out_path} · {n}건 · {out_path.stat().st_size / 1024:.0f}KB", file=sys.stderr)

    # 실패 판정: 이번 달이 아닌 월이 0건/건너뜀 이면 exit 1
    failed = [m for m, n, old_n, why in kept if m != cur_month and old_n == 0]
    if failed:
        print(f"실패한 월: {','.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
