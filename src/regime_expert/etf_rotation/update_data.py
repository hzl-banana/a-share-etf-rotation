"""Refresh the multi-ETF close-price panel from Tencent's free daily-K API.

Usage:
    python -m regime_expert.etf_rotation.update_data [--start 2015-01-01] [--out ...]

Fetches qfq daily closes for the configured universe and rewrites
data/derived/etf-rotation/all_etf_panel.parquet.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

import pandas as pd

UNIVERSE = [
    ("510300", 1), ("510500", 1), ("159915", 0), ("512010", 1), ("512690", 1),
    ("512480", 1), ("588000", 1), ("512880", 1), ("515790", 1), ("512170", 1),
    ("510050", 1), ("159949", 0), ("515880", 1), ("512660", 1), ("512400", 1),
    ("515030", 1), ("512800", 1), ("515220", 1),
]

NAMES = {
    "510300": "沪深300ETF", "510500": "中证500ETF", "159915": "创业板ETF",
    "512010": "医药ETF", "512690": "酒ETF", "512480": "半导体ETF",
    "588000": "科创50ETF", "512880": "证券ETF", "515790": "光伏ETF",
    "512170": "医疗ETF", "510050": "上证50ETF", "159949": "创业板50ETF",
    "515880": "通信ETF", "512660": "军工ETF", "512400": "有色ETF",
    "515030": "新能源车ETF", "512800": "银行ETF", "515220": "煤炭ETF",
}


def fetch_tencent(code: str, market: int, start: str, end: str) -> dict[str, list]:
    prefix = "sh" if market == 1 else "sz"
    sym = f"{prefix}{code}"
    all_rows: dict[str, list] = {}
    cursor_end = end
    for _page in range(8):
        param = f"{sym},day,{start},{cursor_end},500,qfq"
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={param}"
        try:
            r = subprocess.run(
                ["curl", "-s", "-m", "20", "-H", "User-Agent: Mozilla/5.0", "--noproxy", "*", url],
                capture_output=True,
                text=True,
            )
            d = json.loads(r.stdout)
            data = d.get("data", {})
            if isinstance(data, dict) and sym in data:
                rows = data[sym].get("qfqday") or data[sym].get("day") or []
                if not rows:
                    break
                for row in rows:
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


def build_panel(start: str, end: str) -> pd.DataFrame:
    series = {}
    for code, market in UNIVERSE:
        rows = fetch_tencent(code, market, start, end)
        if not rows:
            print(f"  {code}: no data")
            continue
        # Tencent kline row: [date, open, close, high, low, volume]
        df_rows = []
        for dt, r in sorted(rows.items()):
            df_rows.append(
                {
                    "date": dt,
                    "open": float(r[1]),
                    "close": float(r[2]),
                    "high": float(r[3]),
                    "low": float(r[4]),
                    "volume": float(r[5]) if len(r) > 5 else 0.0,
                }
            )
        s = pd.DataFrame(df_rows)
        s["date"] = pd.to_datetime(s["date"])
        s = s.set_index("date").sort_index()
        # store per-ETF columns with prefix
        for col in ["open", "close", "high", "low", "volume"]:
            series[f"{code}_{col}"] = s[col]
        print(f"  {code} {NAMES[code]}: {len(s)} bars {s.index.min().date()}->{s.index.max().date()}")
    return pd.DataFrame(series)


def build_close_panel(panel: pd.DataFrame) -> pd.DataFrame:
    """Extract a close-only panel (code -> close) from the OHLC panel."""
    closes = {c[:-6]: panel[c] for c in panel.columns if c.endswith("_close")}
    return pd.DataFrame(closes)


def _default_end() -> str:
    """Default end date = today in Asia/Shanghai."""
    import datetime

    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default=_default_end())
    ap.add_argument("--out", default="data/derived/etf-rotation/all_etf_panel.parquet")
    ap.add_argument("--out-ohlc", default="data/derived/etf-rotation/all_etf_ohlc.parquet")
    args = ap.parse_args()

    ohlc = build_panel(args.start, args.end)
    close = build_close_panel(ohlc)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    close.to_parquet(args.out)
    ohlc.to_parquet(args.out_ohlc)
    # metadata sidecar
    meta = {
        "schema": "etf-close-panel-v1",
        "source": "tencent-daily-qfq",
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "start": args.start,
        "end": args.end,
        "rows": int(len(close)),
        "etfs": {c: NAMES.get(c, c) for c in close.columns},
        "ohlc_panel": args.out_ohlc,
    }
    with open(args.out + ".manifest.json", "w") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    print(f"\nclose panel saved: {args.out} ({len(close)} rows x {len(close.columns)})")
    print(f"ohlc panel saved:  {args.out_ohlc} ({len(ohlc)} rows x {len(ohlc.columns)})")


if __name__ == "__main__":
    main()
