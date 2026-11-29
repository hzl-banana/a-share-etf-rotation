"""Autonomous daily run for the combined 70/30 ETF rotation paper account.

Designed to be called by launchd every weekday after the close:

    python -m regime_expert.overseas_rotation.daily [--no-git] [--no-render]
                                                     [--ledger PATH] [--rebuild-from YYYY-MM-DD]

Steps
  1. Detect the latest trading date from the data source (not the local clock).
  2. Incrementally refresh both close panels (window = the last ~15 trading
     days) and validate overlap prices. An ETF whose adjustment basis moved
     (distribution/split) is refetched in full. Panels are written atomically
     and only when every ETF answered.
  3. Catch up the ledger for every trading day after the last mark: on the
     first trading day of a month, rebalance to the previous month-end signal
     (computed from data <= that day, no look-ahead), then mark to market.
     Rebalances are idempotent: one per signal month, recorded in the ledger.
  4. Render the dashboard and, unless --no-git, commit and push.

Why incremental: the legacy full refetch (2015 -> today for 32 ETFs) takes
10-30 minutes against a slow, rate-limited endpoint and once wrote a
truncated panel on timeout. This module never rewrites history it already
has unless the adjustment basis demonstrably changed.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

from ..etf_rotation.update_data import NAMES as A_NAMES
from ..etf_rotation.update_data import UNIVERSE as A_UNIVERSE
from ..etf_rotation import generate_rotation_signals as gen_a_share
from ..etf_rotation import load_panel as load_a_share
from ..etf_rotation.trading import SimLedger
from . import generate_signals as gen_overseas
from . import load_panel as load_overseas
from .combined_sim import (
    A_SHARE_PANEL,
    ASHARE_W,
    LEDGER,
    OVERSEAS_PANEL,
    OVERSEAS_W,
    _ashare_cfg,
    _overseas_cfg,
)
from .update_data import NAMES as OV_NAMES
from .update_data import OVERSEAS_UNIVERSE as OV_UNIVERSE

DASH_JSON = "artifacts/etf-rotation-combined-data.json"
DASH_HTML = "artifacts/etf-rotation-combined-dashboard.html"
INDEX_HTML = "index.html"
NAMES = {**A_NAMES, **OV_NAMES}
LOOKBACK_DAYS = 15          # calendar days refetched each run (overlap window)
MAX_ETF_FAILURES = 2        # more than this -> abort without writing


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------- network
def fetch(code: str, market: int, start: str, end: str) -> dict[str, list]:
    """Paginated qfq daily bars from Tencent with retries. {date: row}."""
    prefix = "sh" if market == 1 else "sz"
    sym = f"{prefix}{code}"
    all_rows: dict[str, list] = {}
    cursor_end = end
    for _page in range(8):
        got = False
        for attempt in range(5):
            param = f"{sym},day,{start},{cursor_end},640,qfq"
            url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={param}"
            r = subprocess.run(
                ["curl", "-s", "-m", "30", "-H", "User-Agent: Mozilla/5.0",
                 "--noproxy", "*", url],
                capture_output=True, text=True,
            )
            try:
                d = json.loads(r.stdout)
                node = d.get("data", {}).get(sym, {}) or {}
                rows = node.get("qfqday") or node.get("day") or []
            except Exception as e:
                log(f"    {code}: parse error ({e}); retry {attempt + 1}/5")
                time.sleep(2 * (attempt + 1))
                continue
            if rows:
                for row in rows:
                    if row[0] >= start:
                        all_rows[row[0]] = row
                got = True
                break
            log(f"    {code}: empty response; retry {attempt + 1}/5")
            time.sleep(2 * (attempt + 1))
        if not got:
            return all_rows
        earliest = min(rr[0] for rr in rows)
        if earliest <= start or len(rows) < 640:
            break
        cursor_end = earliest
        time.sleep(1.0)
    return all_rows


def detect_latest_date() -> str:
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
           "param=sh510300,day,2026-01-01,2030-12-31,10,qfq")
    for attempt in range(5):
        r = subprocess.run(
            ["curl", "-s", "-m", "30", "-H", "User-Agent: Mozilla/5.0",
             "--noproxy", "*", url],
            capture_output=True, text=True,
        )
        try:
            d = json.loads(r.stdout)
            node = d.get("data", {}).get("sh510300", {}) or {}
            rows = node.get("qfqday") or node.get("day") or []
            if rows:
                return rows[-1][0]
        except Exception:
            pass
        log(f"  date probe failed; retry {attempt + 1}/5")
        time.sleep(3 * (attempt + 1))
    raise SystemExit("FATAL: cannot detect latest trading date")


# ---------------------------------------------------------------- panels
def _series(rows: dict[str, list]) -> pd.Series:
    s = pd.Series({pd.Timestamp(d): float(r[2]) for d, r in rows.items()})
    return s.sort_index()


def update_panel(path: str, universe, latest: str) -> bool:
    """Incrementally extend a close panel to `latest`. Returns True if changed."""
    panel = pd.read_parquet(path)
    panel.index = pd.to_datetime(panel.index)
    last = panel.index.max()
    if str(last.date()) >= latest:
        log(f"  {path}: already at {last.date()}, nothing to fetch")
        return False
    start = (last - pd.Timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    log(f"  {path}: {last.date()} -> {latest}, refetch window from {start}")
    cols: dict[str, pd.Series] = {}
    failures: list[str] = []
    for code, market in universe:
        if code not in panel.columns:
            failures.append(code)
            continue
        rows = fetch(code, market, start, latest)
        if not rows:
            failures.append(code)
            cols[code] = panel[code]
            log(f"    {code} {NAMES.get(code, '')}: NO DATA, keeping existing column")
            continue
        s = _series(rows)
        common = s.index.intersection(panel.index)
        mism = 0.0
        for d in common:
            v = panel.at[d, code]
            if pd.notna(v):
                mism = max(mism, abs(float(v) - float(s.loc[d])))
        if mism > 1e-9:
            first = panel[code].first_valid_index()
            f0 = (first - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
            log(f"    {code} {NAMES.get(code, '')}: adjustment basis moved "
                f"(maxdiff {mism:.4f}) -> full refetch from {f0}")
            frows = fetch(code, market, f0, latest)
            if not frows:
                failures.append(code)
                cols[code] = panel[code]
                continue
            cols[code] = _series(frows)
        else:
            cols[code] = pd.concat([panel[code][panel[code].index < s.index.min()], s])
        time.sleep(0.8)
    if len(failures) > MAX_ETF_FAILURES:
        log(f"  ABORT: {len(failures)} ETFs failed ({failures}); panel not written")
        return False
    new = pd.DataFrame(cols).sort_index()
    new.index.name = panel.index.name
    last_row = new.iloc[-1]
    log(f"  new panel {new.shape}, last row {last_row.notna().sum()}/{new.shape[1]} non-null")
    tmp = Path(path).with_suffix(".parquet.tmp")
    new.to_parquet(tmp)
    tmp.replace(path)
    manifest = Path(path + ".manifest.json")
    if manifest.exists():
        try:
            meta = json.loads(manifest.read_text())
            meta.update({"fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "end": latest, "rows": int(len(new)),
                         "update_mode": "incremental-validated"})
            manifest.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        except Exception:
            pass
    return True


# ---------------------------------------------------------------- ledger
def targets_asof(cutoff: str, apanel: pd.DataFrame, opanel: pd.DataFrame) -> dict:
    """Combined target weights using only data <= cutoff (execution day)."""
    a = gen_a_share(apanel.loc[:cutoff], _ashare_cfg()).iloc[-1]
    o = gen_overseas(opanel.loc[:cutoff], _overseas_cfg()).iloc[-1]
    out: dict[str, float] = {}
    for c, w in o.items():
        if w > 0:
            out[c] = float(w) * OVERSEAS_W
    for c, w in a.items():
        if w > 0:
            out[c] = out.get(c, 0.0) + float(w) * ASHARE_W
    return out


def truncate_ledger(path: str, date: str) -> None:
    """Drop marks on/after `date` so catch-up re-values them (trades kept)."""
    p = Path(path)
    keep = []
    for line in p.read_text().splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("type") == "mark" and str(ev.get("date", "")) >= date:
            continue
        keep.append(line)
    p.write_text("\n".join(keep) + "\n")


def catch_up(ledger_path: str, apanel: pd.DataFrame, opanel: pd.DataFrame,
             latest: str) -> dict:
    full = pd.concat([apanel, opanel], axis=1).ffill()
    ledger = SimLedger.from_file(ledger_path)
    marks = [pd.Timestamp(e["date"]) for e in ledger.history if e.get("type") == "mark"]
    latest_ts = pd.Timestamp(latest)

    def prices_at(d) -> dict:
        row = full.loc[:d].iloc[-1]
        return {c: float(v) for c, v in row.items() if pd.notna(v)}

    if not marks:
        px = prices_at(latest_ts)
        ledger.mark_to_market(latest, px)
        return {"days": 1, "rebalances": []}

    last_mark = max(marks)
    days = [d for d in apanel.index if last_mark < d <= latest_ts]
    done = {e.get("signal_month") for e in ledger.history if e.get("type") == "rebalance"}
    rebalances = []
    for d in days:
        ds = str(d.date())
        px = prices_at(d)
        same_month_before = apanel.index[
            (apanel.index.year == d.year) & (apanel.index.month == d.month) & (apanel.index < d)
        ]
        if len(same_month_before) == 0:
            prev = d.to_period("M") - 1          # previous calendar month
            sig_m = f"{prev.year}-{prev.month:02d}"
            if sig_m not in done:
                tg = targets_asof(ds, apanel, opanel)
                trades = ledger.rebalance_to_targets(tg, px)
                ledger._append_event({
                    "type": "rebalance", "date": ds, "signal_month": sig_m,
                    "targets": {c: round(w, 4) for c, w in tg.items()},
                    "trades": len(trades),
                })
                rebalances.append({"date": ds, "signal_month": sig_m,
                                   "targets": {NAMES.get(c, c): round(w, 4) for c, w in tg.items()},
                                   "trades": len(trades)})
                log(f"  REBALANCE {ds} (signal month {sig_m}): "
                    f"{ {NAMES.get(c, c): round(w, 3) for c, w in tg.items()} } -> {len(trades)} trades")
        ledger.mark_to_market(ds, px)
    for d in days:
        log(f"  marked {d.date()}: equity "
            f"{[e for e in ledger.history if e.get('type') == 'mark' and e.get('date') == str(d.date())][-1]['equity']:,.2f}")
    return {"days": len(days), "rebalances": rebalances}


# ---------------------------------------------------------------- dashboard
def render_dashboard(ledger_path: str, apanel: pd.DataFrame, opanel: pd.DataFrame,
                     latest: str) -> None:
    full = pd.concat([apanel, opanel], axis=1).ffill()
    ledger = SimLedger.from_file(ledger_path)
    row = full.loc[latest]
    prices = {c: float(v) for c, v in row.items() if pd.notna(v)}
    eq = ledger.equity(prices)
    curve = ledger.equity_curve()
    positions = {}
    for code, units in ledger.base_qty.items():
        if units <= 0:
            continue
        val = units * prices.get(code, 0.0)
        positions[code] = {"name": NAMES.get(code, code), "units": round(units, 0),
                           "value": round(val, 2), "weight": round(val / eq, 4) if eq else 0}
    rebal = [e for e in ledger.history if e.get("type") == "rebalance"]
    last_rebal = rebal[-1] if rebal else None
    ov_codes = {c for c, _ in OV_UNIVERSE}
    if last_rebal:
        held_codes = list(last_rebal["targets"].keys())
    else:
        held_codes = [c for c, u in ledger.base_qty.items() if u > 0]
    data = {
        "signal_date": last_rebal["date"] if last_rebal else "",
        "as_of": latest,
        "strategy": "70%海外动量 + 30%A股动量",
        "equity": round(eq, 2),
        "initial_cash": ledger.initial_cash,
        "total_return": round(eq / ledger.initial_cash - 1, 4),
        "cash": round(ledger.cash, 2),
        "positions": positions,
        "curve": [{"date": str(d.date()), "equity": round(float(r["equity"]), 2)}
                  for d, r in curve.iterrows()],
        "legs": {
            "overseas": {"weight": OVERSEAS_W,
                         "holdings": [NAMES.get(c, c) for c in held_codes if c in ov_codes]},
            "ashare": {"weight": ASHARE_W,
                       "holdings": [NAMES.get(c, c) for c in held_codes if c not in ov_codes]},
        },
        "rebalance_pending": False,
        "notice": f"策略自动执行中: 最近调仓 {last_rebal['date']} (信号月 {last_rebal['signal_month']})" if last_rebal else "",
    }
    Path(DASH_JSON).parent.mkdir(parents=True, exist_ok=True)
    Path(DASH_JSON).write_text(json.dumps(data, indent=2, ensure_ascii=False))
    html_path = Path(DASH_HTML)
    if html_path.exists():
        html = html_path.read_text()
        start = html.index("window.SIM_DATA = ") + len("window.SIM_DATA = ")
        _, end = json.JSONDecoder().raw_decode(html[start:])
        html = html[:start] + json.dumps(data, ensure_ascii=False) + html[start + end:]
        html = re.sub(r'(<div class="sub">数据更新: )[^<]*(</div>)',
                      rf"\g<1>{latest}\g<2>", html, count=1)
        html_path.write_text(html)
        Path(INDEX_HTML).write_text(html)
    log(f"  dashboard rendered: equity {eq:,.2f}, {len(curve)} curve points")


# ---------------------------------------------------------------- git
def git_sync(extra_files: list[str]) -> None:
    files = [INDEX_HTML, DASH_HTML, A_SHARE_PANEL, OVERSEAS_PANEL, LEDGER, *extra_files]
    files = [f for f in files if Path(f).exists()]
    subprocess.run(["git", "add", "-f", *files], check=False)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        log("  git: nothing to commit")
        return
    subprocess.run(["git", "commit", "-m",
                    f"data: update ETF rotation for {time.strftime('%Y-%m-%d')}"],
                   check=False)
    r = subprocess.run(["git", "push", "public", "HEAD:main"], capture_output=True, text=True)
    if r.returncode == 0:
        log("  git: committed and pushed to public/main")
    else:
        log(f"  git: committed, push FAILED ({(r.stderr or '').strip()[-200:]})")


# ---------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-git", action="store_true")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--ledger", default=LEDGER)
    ap.add_argument("--rebuild-from", default=None,
                    help="drop marks on/after this date and re-run catch-up from there")
    ap.add_argument("--extra-git-files", nargs="*", default=[])
    args = ap.parse_args()

    log("detecting latest trading date ...")
    latest = detect_latest_date()
    log(f"latest trading date: {latest}")

    log("updating panels ...")
    changed_a = update_panel(A_SHARE_PANEL, A_UNIVERSE, latest)
    changed_o = update_panel(OVERSEAS_PANEL, OV_UNIVERSE, latest)
    if not (changed_a or changed_o):
        apanel = load_a_share(A_SHARE_PANEL)
        if str(apanel.index[-1].date()) >= latest:
            log("panels already current")

    apanel = load_a_share(A_SHARE_PANEL)
    opanel = load_overseas(OVERSEAS_PANEL)
    if str(apanel.index[-1].date()) < latest:
        log(f"NOTE: A-share panel ends {apanel.index[-1].date()} < {latest}; "
            f"catch-up limited to available data")

    if args.rebuild_from:
        log(f"rebuild-from {args.rebuild_from}: truncating marks")
        truncate_ledger(args.ledger, args.rebuild_from)

    log("catching up ledger ...")
    result = catch_up(args.ledger, apanel, opanel, latest)
    log(f"catch-up done: {result['days']} trading days, {len(result['rebalances'])} rebalance(s)")

    if not args.no_render and args.ledger == LEDGER:
        render_dashboard(args.ledger, apanel, opanel, latest)
    if not args.no_git:
        git_sync(args.extra_git_files)
    log("done")


if __name__ == "__main__":
    main()
