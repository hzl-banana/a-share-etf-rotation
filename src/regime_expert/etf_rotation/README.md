# ETF 动量轮动策略系统

基于免费数据的 A 股多 ETF 动量轮动策略。每月末根据过去 3 个月动量选出最强的 2 只
ETF，并配合 10 月均线过滤，月度调仓。

## 数据

`data/derived/etf-rotation/all_etf_panel.parquet` — 18 只主流 ETF 日线收盘价面板
（腾讯财经免费日K，前复权），2015-01 ~ 2026-07。

数据来源: `web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=CODE,day,START,END,COUNT,qfq`
（每页约 640 根，需分段抓取；东方财富接口在部分网络环境会被限流）。

## 用法

```bash
export PYTHONPATH=src

# 1. 回测（权威结果）
python -m regime_expert.etf_rotation.cli backtest --months 3 --top-k 2 --ma-filter 10 --min-date 2023-01-01

# 2. 查看最新持仓信号（下单依据）
python -m regime_expert.etf_rotation.cli signals

# 3. 模拟盘:初始化(按最新信号建仓, 回填权益曲线)
python -m regime_expert.etf_rotation.init_sim

# 4. 模拟盘:查看账户状态与权益曲线
python -m regime_expert.etf_rotation.cli status

# 5. 模拟盘:按最新价格标记市值(记录当日权益)
python -m regime_expert.etf_rotation.cli mark

# 6. 每日自动更新(刷新数据 + 标记市值 + 重渲染仪表盘)
python -m regime_expert.etf_rotation.daily_update

# 7. 观测仪表盘(打开 HTML 即可看账户权益曲线/持仓/信号)
open artifacts/etf-rotation-dashboard.html

# 8. 真实交易后端说明
python -m regime_expert.etf_rotation.cli broker
```

## 模拟盘(自动运行)

已设置每日自动任务 `etf-rotation-daily-update`(工作日 18:00),自动执行:
刷新腾讯日K → 模拟盘按最新价标记市值 → 更新观测仪表盘。

你随时可以:
- 打开 `artifacts/etf-rotation-dashboard.html` 看最新账户状态
- 运行 `python -m regime_expert.etf_rotation.cli status` 看命令行版
- 月末信号变化时,运行 `init_sim` 按新信号调仓

## 策略参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--months` | 3 | 动量回看月数 |
| `--top-k` | 2 | 持有最强 ETF 数量 |
| `--ma-filter` | 10 | 仅持有价格在自身 N 月均线上方的 ETF |
| `--min-date` | 2023-01-01 | 回测起始日期 |
| `--vol-regime` | off | 启用波动率 regime 风控(高波动减仓) |

## 回测表现（2023-01 起，月度调仓，扣双边成本 0.2%）

| 配置 | 净年化 | Sharpe | 最大回撤 |
|---|---|---|---|
| 动量3M 选2只 + MA10 | +15.6% | 0.43 | -32.7% |
| 动量3M 选2只 + MA10 + 波动率风控 | **+21.2%** | **0.73** | **-16.9%** |
| 等权 ETF 基准 | +6.3% | — | — |

波动率 regime 风控基于市场等权 20 日波动率 vs 60 日基准：波动放大 1.0x/1.2x/1.5x 时分档降到
75%/50%/0% 仓位。它在高波动期自动减仓，显著降低回撤并提升 Sharpe（尤其 2022/2024 等危机年）。

策略在趋势年份（2019/2020/2025）大幅跑赢，熊市年份（2018/2022）有防御性。

## 风险提示

- 样本仅 43 个月，且含幸存者偏差，历史不代表未来。
- 单 ETF 动量集中度风险高，建议先用模拟盘验证 2-3 个月。
- 当前为模拟盘执行，接入真实券商需另配交易后端（见 `broker` 命令）。
