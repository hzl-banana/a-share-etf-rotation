"""Real-broker backend guidance for the ETF rotation strategy.

The strategy itself runs monthly (or on-demand) and produces a target
holdings sheet. Executing those orders in a real account requires a broker
backend. This module documents the realistic options for a retail A-share
account with ~100k CNY and points at how to wire each one in.

None of these backends are active by default. The simulation ledger
(SimLedger) is the default, zero-risk execution path.
"""

from __future__ import annotations


def print_broker_guide() -> None:
    print("=" * 64)
    print("Real-broker backends for ETF rotation")
    print("=" * 64)
    print("""
The strategy currently executes in a paper ledger (zero risk). To place real
orders you have three practical options:

1. QMT / PTrade (券商量化终端)
   - 正规、官方、Python API, 支持 ETF 自动下单
   - 门槛: 通常 50万资产+券商审批 (部分券商放宽)
   - 对接: 在券商终端内写 miniQMT 脚本调用我们的目标持仓
   - 券商: 国金、国盛、中金、华鑫、海通等支持
   - 你的资金(10万)通常不满足, 建议先用模拟盘

2. easytrader (开源库, 控制券商客户端下单)
   - 免费, 用 Python 控制 Windows 客户端(如银河/华泰)自动下单
   - 门槛低, 但依赖客户端运行、稳定性中等、有封号风险
   - 对接: pip install easytrader; 在我们的 broker.py 中实现 BrokerBackend
   - 适配: 先确认你券商客户端是否在 easytrader 支持列表

3. 手动执行 (零代码)
   - 每月初运行 `python -m regime_expert.etf_rotation.cli signals`
   - 按输出持仓手动下单, 这是最稳妥的起步方式

建议路径:
  [现在] 模拟盘跑 2-3 个月, 验证信号稳定
  [之后] 确认券商后, 接 easytrader 或申请 QMT
  [自动化] 月度定时运行 signal -> broker.execute(targets)
""")


def get_backend(name: str):
    """Return a broker backend instance by name.

    Currently only returns None for the paper backend. Real backends are
    added here as the user confirms their broker.
    """
    if name in (None, "", "paper", "sim"):
        return None
    raise NotImplementedError(
        f"broker backend '{name}' not wired yet. "
        "Implement BrokerBackend for your broker (see guide)."
    )
