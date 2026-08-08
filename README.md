# ETF Rotation Research And Paper Trading

这是一个面向 A 股和海外 ETF 的动量轮动研究与模拟盘项目。策略在月末生成信号，下一交易日执行，并通过数据更新、组合模拟和 HTML 仪表盘形成可复核的运行链。

## 当前策略

默认配置为 `configs/etf-rotation/stable-v2.json`：3 个月动量选前 2 只、10 个月均线过滤，并按组合波动率相对长期波动率分档调整仓位。该结果仍是研究和模拟盘结果，不构成投资建议。

## 快速开始

```bash
python -m pip install -e '.[dev]'
export PYTHONPATH=src
python -m regime_expert.etf_rotation.cli backtest --months 3 --top-k 2 --ma-filter 10 --min-date 2023-01-01 --vol-regime
python -m regime_expert.etf_rotation.cli signals
python -m regime_expert.etf_rotation.cli status
python -m regime_expert.etf_rotation.daily_update
```

组合仪表盘位于 `artifacts/etf-rotation-combined-dashboard.html`。数据更新入口为 `./update.sh`；真实券商接入仅提供接口边界，不会自动下单。

## 数据与文档

- A 股 ETF 面板：`data/derived/etf-rotation/all_etf_panel.parquet`
- 海外跨资产面板：`data/derived/etf-rotation/overseas/cross_asset_panel.parquet`
- 组合模拟账本：`data/derived/etf-rotation/sim-ledger-combined.jsonl`
- 策略探索：`docs/etf-rotation-exploration.md`
- 执行时点研究：`docs/etf-rotation-execution-timing.md`

数据来自公开行情接口，面板包含抓取时点和来源元数据。历史收益含样本期、成本和幸存者偏差限制，发布的模拟盘数据仅用于复核。
