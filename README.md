# ETF Rotation Research And Paper Trading

这是一个面向 A 股和海外 ETF 的动量轮动研究与模拟盘项目。策略在月末生成信号，下一交易日执行，并通过数据更新、组合模拟和 HTML 仪表盘形成可复核的运行链。

## 策略版本

| 版本 | 状态 | 策略定义 |
|---|---|---|
| **stable-v2** | 当前默认版本，保持不变 | 3 个月动量选前 2 只、10 个月均线过滤，并按市场波动率相对长期波动率分档调整总仓位。配置：`configs/etf-rotation/stable-v2.json`。 |
| **stable-v3** | 冻结研究候选，**尚未晋升，也未替换 stable-v2** | 沿用 stable-v2 的动量、均线和波动率档位，先在实际月末交易日重算风险仓位，再对两只持仓使用 63 日逆波动率配比（单只相对权重 35%–65%）。相对实际月末对齐基线，总风险暴露不变。配置：`configs/etf-rotation/stable-v3.json`。 |

两个版本均不使用未来数据。stable-v3 的统一研究回测在观测交易日收盘生成信号，下一实际交易日收盘成交，按实际换手收取 0.1% 成本。它与 stable-v2 的差异同时包含实际月末风险带对齐和持仓内逆波动率配比，不能把全部历史差异只归因于后者。现有模拟盘和账本继续属于 stable-v2，v3 命令不会修改它们。

### stable-v3 冻结结果

以下为 2024-01-01 至 2026-08-28 的统一研究口径，首个执行日为 2024-02-01：

| 指标（扣成本） | stable-v2 | stable-v3 |
|---|---:|---:|
| 累计收益 | +115.41% | +142.56% |
| 年化收益 | +36.47% | +43.19% |
| Sharpe | 1.335 | 1.700 |
| 最大回撤 | -23.87% | -16.23% |
| 年化换手 | 10.918 | 10.605 |
| 累计成本占初始权益 | 2.69% | 2.62% |

表格来自 SHA-256 为 `8a42ac52…69dc` 的冻结研究面板；本次发布不新增数据快照。公开 CLI 默认使用仓库已有面板，两者交易日和 ETF 范围相同，但 `512400` 自 2017-09-01 起的历史前复权价格不同。因此公开命令用于运行同一算法，不应被视为表格数字的逐值复现；例如该命令在公开面板上的累计收益为 +148.95%，它是另一数据口径的运行结果，不是新的策略改进或验证证据。

连续回测的 2026 年截至 11 月 27 日收益分别为 +26.99% 和 +50.13%。这些区间均已用于研究观察，**不是新的独立样本外证据**。下一时间外验证区间固定为 2026-11-30 至 2027-02-26，至少 40 个交易会话；即使通过，也需要继续冻结模拟验证，不能据此直接替换 stable-v2。历史结果不构成收益承诺或投资建议。

## 快速开始

```bash
python -m pip install -e '.[dev]'
export PYTHONPATH=src

# stable-v2：现有默认命令，行为不变
python -m regime_expert.etf_rotation.cli backtest --months 3 --top-k 2 --ma-filter 10 --min-date 2023-01-01 --vol-regime
python -m regime_expert.etf_rotation.cli signals
python -m regime_expert.etf_rotation.cli status

# stable-v3：独立研究候选，不读写模拟账本
python -m regime_expert.etf_rotation.cli backtest-v3 --min-date 2024-01-01 --end 2026-08-28
python -m regime_expert.etf_rotation.cli signals-v3

# 现有生产数据更新入口；运行 v3 不需要执行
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
