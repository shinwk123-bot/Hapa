#!/usr/bin/env python3
"""data/missing_dongs.txt 의 (법정동코드|법정동) 을 maps geocode 로 찾아 data/dong_coords.json 에 병합."""
import json, re, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

DISTRICT_FULL = {
    "41111": "경기도 수원시 장안구", "41113": "경기도 수원시 권선구",
    "41115": "경기도 수원시 팔달구", "41117": "경기도 수원시 영통구",
    "41131": "경기도 성남시 수정구", "41133": "경기도 성남시 중원구",
    "41135": "경기도 성남시 분당구", "41150": "경기도 의정부시",
    "41171": "경기도 안양시 만안구", "41173": "경기도 안양시 동안구",
    "41192": "경기도 부천시", "41194": "경기도 부천시", "41196": "경기도 부천시",
    "41210": "경기도 광명시", "41281": "경기도 고양시 덕양구",
    "41285": "경기도 고양시 일산동구", "41287": "경기도 고양시 일산서구",
    "41290": "경기도 과천시", "41310": "경기도 구리시", "41360": "경기도 남양주시",
    "41390": "경기도 시흥시", "41450": "경기도 하남시",
    "41463": "경기도 용인시 기흥구", "41465": "경기도 용인시 수지구",
    "41480": "경기도 파주시", "41570": "경기도 김포시",
    "28177": "인천광역시 미추홀구", "28185": "인천광역시 연수구",
    "28200": "인천광역시 남동구", "28237": "인천광역시 부평구",
    "28245": "인천광역시 계양구",
    "28275": "인천광역시 서구",   # 2026 분구: 서해구 = 옛 서구 생활권
    "28290": "인천광역시 서구",   # 검단구
}

def geocode(q):
    r = subprocess.run(["maps", "geocode", q, "--country", "KR"],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return None
    try:
        d = json.loads(r.stdout)
    except Exception:
        return None
    if not d.get("ok"):
        return None
    data = d.get("data") or {}
    lat, lng = data.get("latitude"), data.get("longitude")
    if lat is None or lng is None:
        return None
    if not (33.0 < lat < 39.0 and 124.0 < lng < 131.0):
        return None
    return round(float(lat), 5), round(float(lng), 5), data.get("address", "")

def main():
    keys = [l.strip() for l in (DATA / "missing_dongs.txt").read_text(encoding="utf-8").splitlines() if l.strip()]
    coords = json.loads((DATA / "dong_coords.json").read_text(encoding="utf-8"))
    done = failed = 0
    for i, k in enumerate(keys, 1):
        if k in coords:
            continue
        lawd, dong = k.split("|", 1)
        base = DISTRICT_FULL.get(lawd)
        if not base:
            print(f"skip {k}: no district mapping", file=sys.stderr)
            failed += 1
            continue
        queries = [f"{base} {dong}", f"{base} {dong}동", f"{base} {dong} 법정동"]
        got = None
        for q in queries:
            got = geocode(q)
            if got:
                break
        if not got:
            print(f"FAIL {k}", file=sys.stderr)
            failed += 1
            continue
        lat, lng, addr = got
        coords[k] = [lat, lng]
        done += 1
        if i % 20 == 0 or i == len(keys):
            print(f"  {i}/{len(keys)} … ok={done} fail={failed}", file=sys.stderr)
        time.sleep(0.15)
    (DATA / "dong_coords.json").write_text(
        json.dumps(dict(sorted(coords.items())), ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"완료: 신규 {done}곳, 실패 {failed}곳, 전체 {len(coords)}곳", file=sys.stderr)

if __name__ == "__main__":
    main()
