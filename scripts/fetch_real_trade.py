#!/usr/bin/env python3
"""서울 25개 자치구 아파트·연립다세대 매매 실거래가 수집 → data/real_trades.json

- 국토교통부 실거래가 공개시스템(data.go.kr) OpenAPI 사용
- API 키는 환경변수 DATA_GO_KR_API_KEY 에서만 읽는다 (코드/저장소에 하드코딩 금지)

사용:
    DATA_GO_KR_API_KEY=... python3 scripts/fetch_real_trade.py
    DATA_GO_KR_API_KEY=... python3 scripts/fetch_real_trade.py --months 202612,202611

좌표:
    data/dong_coords.json      자치구+법정동 중심 좌표 (한 번 만들어 커밋)
    data/geocode_cache.json    단지/지번 단위 좌표 캐시 (있으면 우선 사용, 없으면 동 중심 + 지터)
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
LAWD_TO_NAME = dict(SEOUL)

# 경매 관심 물건 — 화면의 빨간 핀. 좌표는 지번/단지명 기준으로 확인한 값.
AUCTIONS_FILE = DATA_DIR / "auctions.json"

MAX_PER_DISTRICT = 88      # 1차 선별: 구별 최신순 상한
TARGET_TOTAL = 2200        # 전체 목표 건수 (파일 1~2MB 이내)
JITTER_DEG_LAT = 0.0013    # 동 중심에서 단지별 고정 지터 (±약 140m)
JITTER_DEG_LNG = 0.0017


def http_get(url: str, params: dict, retries: int = 3) -> bytes:
    qs = urllib.parse.urlencode(params, safe="")
    req = urllib.request.Request(f"{url}?{qs}", headers={"User-Agent": "hapa-real-trade/1.0"})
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
    while page <= 5:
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", default="", help="쉼표 구분 YYYYMM (기본: 이번 달, 지난 달)")
    ap.add_argument("--out", default=str(DATA_DIR / "real_trades.json"))
    args = ap.parse_args()

    key = os.environ.get("DATA_GO_KR_API_KEY", "").strip()
    if not key:
        print("DATA_GO_KR_API_KEY 환경변수가 없습니다.", file=sys.stderr)
        return 2

    if args.months:
        months = [m.strip() for m in args.months.split(",") if m.strip()]
    else:
        now = datetime.now(KST)
        prev = (now.replace(day=1) - timedelta(days=1))
        months = [now.strftime("%Y%m"), prev.strftime("%Y%m")]

    dong_coords = load_json(DATA_DIR / "dong_coords.json")
    geo_cache = load_json(DATA_DIR / "geocode_cache.json")

    # 1) 수집
    jobs = [(kind, lawd, month) for month in months for lawd, _ in SEOUL for kind in ("apt", "rh")]
    t0 = time.time()
    raw_rows = []
    with futures.ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(fetch_month, k, l, m, key) for k, l, m in jobs]
        for fut in futures.as_completed(futs):
            kind, lawd, month, items = fut.result()
            print(f"  · {LAWD_TO_NAME[lawd]} {month} {kind}: {len(items)}건", file=sys.stderr)
            for it in items:
                raw_rows.append((kind, lawd, month, it))
    print(f"수집 완료: {len(raw_rows)}건 / {time.time() - t0:.1f}s", file=sys.stderr)

    # 2) 정규화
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
            "lat": lat, "lng": lng, "approx": approx,
        })

    with_coords = [r for r in records if r["lat"] is not None]
    dropped = len(records) - len(with_coords)
    if dropped:
        print(f"좌표 없는 거래 {dropped}건 제외", file=sys.stderr)

    # 3) 선별 — 구별 최신순 상한 후, 남는 예산은 전체 최신순으로 보충
    by_dist = {}
    for r in with_coords:
        by_dist.setdefault(r["lawd"], []).append(r)
    picked, rest = [], []
    for lawd, _ in SEOUL:
        rows = sorted(by_dist.get(lawd, []), key=lambda r: (r["date"], r["price"]), reverse=True)
        picked.extend(rows[:MAX_PER_DISTRICT])
        rest.extend(rows[MAX_PER_DISTRICT:])
    if len(picked) < TARGET_TOTAL:
        rest.sort(key=lambda r: (r["date"], r["price"]), reverse=True)
        picked.extend(rest[: TARGET_TOTAL - len(picked)])
    picked.sort(key=lambda r: (r["date"], r["district"]), reverse=True)

    # 4) 경량 배열로 출력
    trades = [
        [r["name"], r["district"], r["dong"], r["jibun"], r["lat"], r["lng"],
         r["date"], r["price"], r["area"], r["floor"], r["year"], r["type"], r["approx"]]
        for r in picked
    ]

    auctions = []
    if AUCTIONS_FILE.exists():
        auctions = load_json(AUCTIONS_FILE).get("items", [])

    dist_counts = {}
    for r in picked:
        dist_counts[r["district"]] = dist_counts.get(r["district"], 0) + 1

    out = {
        "generated": datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
        "source": "국토교통부 실거래가 공개시스템 (data.go.kr)",
        "months": months,
        "count": len(trades),
        "districts": [name for _, name in SEOUL],
        "districtCounts": dist_counts,
        "fields": ["name", "district", "dong", "jibun", "lat", "lng", "date", "price",
                   "area", "floor", "year", "type", "approx"],
        "auctions": auctions,
        "trades": trades,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    size_kb = out_path.stat().st_size / 1024
    print(f"저장: {out_path} · {len(trades)}건 · {size_kb:.0f}KB · 구 {len(dist_counts)}/25", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
