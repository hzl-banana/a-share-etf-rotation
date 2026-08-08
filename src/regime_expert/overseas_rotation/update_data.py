"""Update the overseas/cross-asset ETF panel from Tencent.

Uses the overseas universe (bonds, gold, global indices) — not the A-share
universe. Run after A-share update:

    python -m regime_expert.overseas_rotation.update_data
"""

from __future__ import annotations

import datetime
import json
import subprocess
import time
from pathlib import Path

import pandas as pd

OVERSEAS_UNIVERSE = [
    ("511010", 1), ("511260", 1), ("511380", 1), ("518880", 1), ("159934", 0),
    ("513100", 1), ("513500", 1), ("513050", 1), ("159920", 0), ("513300", 1),
    ("510880", 1), ("512890", 1), ("512100", 1), ("563000", 1),
]

NAMES = {
    "511010": "国债ETF", "511260": "十年国债", "511380": "可转债ETF",
    "518880": "黄金ETF", "159934": "黄金ETF易", "513100": "纳指ETF",
    "513500": "标普500", "513050": "中概互联", "159920": "恒生ETF",
    "513300": "日经ETF", "510880": "红利ETF", "512890": "红利低波",
    "512100": "中证1000", "563000": "中证2000",
}

OUT = "data/derived/etf-rotation/overseas/cross_asset_panel.parquet"


def fetch_tencent(code: str, market: int, start: str, end: str) -> dict:
    prefix = "sh" if market == 1 else "sz"
    sym = f"{prefix}{code}"
    all_rows = {}
    cursor_end = end
    for _page in range(10):
        param = f"{sym},day,{start},{cursor_end},500,qfq"
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={param}"
        r = subprocess.run(
            ["curl", "-s", "-m", "20", "-H", "User-Agent: Mozilla/5.0", "--noproxy", "*", url],
            capture_output=True, text=True,
        )
        try:
            d = json.loads(r.stdout)
            data = d.get("data", {})
            if isinstance(data, dict) and sym in data:
                rows = data[sym].get("qfqday") or data[sym].get("day") or []
                if not rows:
                    break
                for row in rows:
                    if row[0] >= start:
                        all_rows[row[0]] = row
                earliest = min(rr[0] for rr in rows)
                if earliest <= start or len(rows) < 500:
                    break
                cursor_end = earliest
            else:
                break
        except Exception:
            break
        time.sleep(0.6)
    return all_rows


def default_end() -> str:
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default=default_end())
    args = ap.parse_args()
    start, end = args.start, args.end
    series = {}
    for code, market in OVERSEAS_UNIVERSE:
        rows = fetch_tencent(code, market, start, end)
        if not rows:
            print(f"  {code}: no data")
            continue
        closes = {dt: float(r[2]) for dt, r in rows.items()}
        s = pd.Series(closes, name=code)
        s.index = pd.to_datetime(s.index)
        s = s.sort_index()
        series[code] = s
        print(f"  {code} {NAMES.get(code, '')}: {len(s)} bars {s.index.min().date()}->{s.index.max().date()}")
        time.sleep(0.4)

    panel = pd.DataFrame(series)
    Path(OUT).parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(OUT)
    meta = {
        "schema": "cross-asset-close-panel-v1",
        "source": "tencent-daily-qfq",
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rows": int(len(panel)),
        "etfs": {c: NAMES.get(c, c) for c in panel.columns},
    }
    with open(OUT + ".manifest.json", "w") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    print(f"\noverseas panel saved: {OUT} ({len(panel)} rows x {len(panel.columns)})")


if __name__ == "__main__":
    main()
