"""Render the paper-account dashboard HTML from dashboard data JSON.

The dashboard is a self-contained HTML file with inline CSS/JS and embedded
data, so it can be opened anywhere (or served as a Cowork artifact).

Usage:
    python -m regime_expert.etf_rotation.render_dashboard \
        --data artifacts/etf-rotation-dashboard-data.json \
        --out  artifacts/etf-rotation-dashboard.html
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

TEMPLATE_HEAD = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ETF 动量轮动 · 模拟盘观测</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.5.0/dist/chart.umd.js"
  integrity="sha384-iU8HYtnGQ8Cy4zl7gbNMOhsDTTKX02BTXptVP/vqAWIaTfM7isw76iyZCsjL2eVi"
  crossorigin="anonymous"></script>
<style>
:root { color-scheme: light; }
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, "PingFang SC", "Helvetica Neue", "Microsoft YaHei", sans-serif;
  background: #f7f8fa; color: #1a1d21; padding: 24px;
}
.header {
  display: flex; justify-content: space-between; align-items: flex-end;
  flex-wrap: wrap; gap: 12px; margin-bottom: 20px;
}
h1 { font-size: 22px; font-weight: 700; }
.sub { color: #6b7280; font-size: 13px; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; margin-bottom: 20px; }
.card {
  background: #fff; border-radius: 12px; padding: 16px 18px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.06);
}
.card .label { font-size: 12px; color: #6b7280; margin-bottom: 6px; }
.card .value { font-size: 24px; font-weight: 700; }
.card .value.up { color: #d33; }
.card .value.down { color: #1a8f4c; }
.card .hint { font-size: 12px; color: #9ca3af; margin-top: 4px; }
.grid { display: grid; grid-template-columns: 2fr 1fr; gap: 16px; }
.panel { background: #fff; border-radius: 12px; padding: 18px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
.panel h2 { font-size: 15px; margin-bottom: 14px; font-weight: 600; }
.chart-box { position: relative; height: 280px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: right; padding: 8px 6px; border-bottom: 1px solid #f0f0f0; }
th:first-child, td:first-child { text-align: left; }
th { color: #6b7280; font-weight: 500; font-size: 12px; }
.pos-tag { display: inline-block; background: #eef2ff; color: #4f46e5; border-radius: 6px; padding: 2px 8px; font-size: 12px; margin: 2px; }
.signal-date { color: #6b7280; font-size: 12px; margin-top: 8px; }
.footer { margin-top: 16px; color: #9ca3af; font-size: 12px; text-align: center; }
@media (max-width: 800px) { .grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<script>
window.SIM_DATA = __DATA__;
</script>
"""

TEMPLATE_BODY = """
<div class="header">
  <div>
    <h1>ETF 动量轮动 · 模拟盘</h1>
    <div class="sub">策略: 3月动量选2只 + 10月均线过滤 | 月度调仓 | 初始 10 万元</div>
  </div>
  <div class="sub">数据更新: __DATE__</div>
</div>

<div class="cards">
  <div class="card">
    <div class="label">当前权益</div>
    <div class="value" id="equity">¥--</div>
    <div class="hint" id="equity-sub"></div>
  </div>
  <div class="card">
    <div class="label">累计收益</div>
    <div class="value" id="ret"></div>
    <div class="hint">自 __SIGNAL_DATE__ 建仓</div>
  </div>
  <div class="card">
    <div class="label">持有现金</div>
    <div class="value" id="cash">¥--</div>
    <div class="hint">当前持仓</div>
  </div>
  <div class="card">
    <div class="label">持仓数量</div>
    <div class="value" id="npos">--</div>
    <div class="hint">等权 ETF</div>
  </div>
</div>

<div class="grid">
  <div class="panel">
    <h2>账户权益曲线</h2>
    <div class="chart-box"><canvas id="equityChart"></canvas></div>
  </div>
  <div class="panel">
    <h2>当前持仓</h2>
    <table id="posTable">
      <thead><tr><th>ETF</th><th>市值</th><th>权重</th></tr></thead>
      <tbody></tbody>
    </table>
    <div class="signal-date">最新信号日: <span id="signalDate"></span></div>
    <div style="margin-top:12px" id="targetTags"></div>
  </div>
</div>

<div class="footer">数据源: 腾讯财经日K(前复权) | 模拟盘账本: sim-ledger-v2.jsonl | 仅供研究, 不构成投资建议</div>

<script>
const D = window.SIM_DATA;
const fmtMoney = v => '¥' + Number(v).toLocaleString('zh-CN', {maximumFractionDigits: 0});
const fmtPct = v => (v >= 0 ? '+' : '') + (v*100).toFixed(2) + '%';

const eq = document.getElementById('equity');
eq.textContent = fmtMoney(D.equity);
const retEl = document.getElementById('ret');
retEl.textContent = fmtPct(D.total_return);
retEl.className = 'value ' + (D.total_return >= 0 ? 'up' : 'down');
document.getElementById('cash').textContent = fmtMoney(D.cash);
document.getElementById('npos').textContent = Object.keys(D.positions).length;
document.getElementById('signalDate').textContent = D.signal_date;

const tbody = document.querySelector('#posTable tbody');
const total = D.equity || 1;
for (const [code, p] of Object.entries(D.positions)) {
  const tr = document.createElement('tr');
  const w = D.targets[code] ? D.targets[code].weight : 0;
  tr.innerHTML = `<td><span class="pos-tag">${p.name}</span><br><span style="color:#9ca3af;font-size:11px">${code}</span></td>
                  <td>${fmtMoney(p.value)}</td>
                  <td>${(w*100).toFixed(0)}%</td>`;
  tbody.appendChild(tr);
}
const targetTags = document.getElementById('targetTags');
for (const [code, t] of Object.entries(D.targets)) {
  const s = document.createElement('span');
  s.className = 'pos-tag';
  s.textContent = `${t.name} ${(t.weight*100).toFixed(0)}%`;
  targetTags.appendChild(s);
}

const labels = D.curve.map(c => c.date);
const vals = D.curve.map(c => c.equity);
const ctx = document.getElementById('equityChart').getContext('2d');
new Chart(ctx, {
  type: 'line',
  data: {
    labels,
    datasets: [{
      label: '账户权益',
      data: vals,
      borderColor: '#4f46e5',
      backgroundColor: 'rgba(79,70,229,0.08)',
      fill: true,
      tension: 0.2,
      pointRadius: 3,
      pointBackgroundColor: '#4f46e5',
    }]
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    plugins: {
      legend: { display: false },
      tooltip: { callbacks: { label: c => '权益: ' + fmtMoney(c.parsed.y) } }
    },
    scales: {
      y: { ticks: { callback: v => fmtMoney(v) } }
    }
  }
});
</script>
</body>
</html>
"""


def render_dashboard(data_path: str, out_path: str) -> str:
    with open(data_path) as f:
        data = json.load(f)
    data_js = json.dumps(data, ensure_ascii=False)
    date_label = data["curve"][-1]["date"] if data.get("curve") else ""
    html = TEMPLATE_HEAD.replace("__DATA__", data_js) + TEMPLATE_BODY
    html = html.replace("__DATE__", date_label)
    html = html.replace("__SIGNAL_DATE__", data.get("signal_date", ""))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        f.write(html)
    return out_path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="artifacts/etf-rotation-dashboard-data.json")
    ap.add_argument("--out", default="artifacts/etf-rotation-dashboard.html")
    args = ap.parse_args()
    out = render_dashboard(args.data, args.out)
    print(f"dashboard rendered -> {out}")


if __name__ == "__main__":
    main()
