#!/usr/bin/env bash
# 一键更新双策略组合模拟盘数据
# 用法: bash update.sh [YYYY-MM-DD]
#   不带参数: 自动探测市场最新交易日
#   带参数:    强制指定日期(如 2026-08-07)
#
# 原理: 沙箱本地时钟不可靠(可能滞后), 因此从腾讯接口探测真实最新交易日,
# 不依赖本地时间。运行后会: 更新A股+海外面板 -> 标记组合市值 -> 重渲染仪表盘HTML。

set -e
cd "$(dirname "$0")"

export PYTHONPATH=src

if [ -n "$1" ]; then
  echo "指定日期: $1"
  python3 -m regime_expert.overseas_rotation.update_all --date "$1"
else
  echo "自动探测日期..."
  python3 -m regime_expert.overseas_rotation.update_all
fi

cp artifacts/etf-rotation-combined-dashboard.html index.html
git add index.html artifacts/etf-rotation-combined-dashboard.html data/derived/etf-rotation/all_etf_panel.parquet data/derived/etf-rotation/overseas/cross_asset_panel.parquet data/derived/etf-rotation/sim-ledger-combined.jsonl
if ! git diff --cached --quiet; then
  git commit -m "data: update ETF rotation dashboard"
  git push public HEAD:main
fi

echo ""
echo "完成! 打开 https://hzl-banana.github.io/a-share-etf-rotation/ 查看最新状态"
