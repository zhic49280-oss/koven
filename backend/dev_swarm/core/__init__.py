"""core 层：同步、可单测的纯领域逻辑（安全护栏、合并队列、技能路由）。

分层与依赖方向见 docs/ARCHITECTURE.md §2：core 不得 import api / runtime / tools，
跨层依赖一律经 ``core/protocols.py`` 的 Protocol 注入。
"""
