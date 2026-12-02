"""P1-02 测试夹具：立即非 0 退出的假 Sidecar。

只用于验证 Electron 主进程的崩溃重启预算逻辑；每次启动向 argv[1] 追加一行，
测试据此断言真实派生次数（初始 1 次 + 3 次重启 = 4）。
不读取 stdin，因此也能覆盖“子进程未握手就死掉”的 EPIPE 路径。
"""

from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: fake_sidecar_crash.py <spawn-count-file>", file=sys.stderr)
        return 2
    with open(sys.argv[1], "a", encoding="utf-8") as handle:
        handle.write("spawn\n")
    print("fake sidecar crash", file=sys.stderr, flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
