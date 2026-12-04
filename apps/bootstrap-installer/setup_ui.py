"""``koven-setup.exe`` 的进度窗口（tkinter，朴素即可）。

这一层**只负责显示**：阶段编排、子进程、下载、日志都在 ``setup_core``。
线程模型：安装跑在工作线程，UI 线程只做 ``after()`` 轮询队列——tkinter 不允许
跨线程直接改控件。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Callable

import setup_core
from setup_core import STAGES, Options, SetupLogger

_STATE_TEXT = {
    "pending": "待执行",
    "running": "进行中…",
    "done": "完成",
    "failed": "失败",
}


class SetupWindow:
    def __init__(
        self,
        options: Options,
        *,
        create_context: Callable[[Options, Callable[[str], None]], setup_core.SetupContext],
        run_setup: Callable[..., int],
    ) -> None:
        self.options = options
        self._create_context = create_context
        self._run_setup = run_setup
        self.events: queue.Queue[tuple] = queue.Queue()
        self.code = setup_core.EXIT_FAILED
        self.failure: setup_core.Failure | None = None
        self._finished = False
        self._build()

    # -- 界面 -------------------------------------------------------------
    def _build(self) -> None:
        self.root = tk.Tk()
        self.root.title("Koven 安装")
        self.root.geometry("780x560")
        self.root.minsize(640, 440)

        ttk.Label(
            self.root,
            text="Koven 安装程序",
            font=("Segoe UI", 15, "bold"),
        ).pack(anchor="w", padx=16, pady=(14, 2))
        ttk.Label(
            self.root,
            text=f"目标目录：{self.options.home}",
            foreground="#555555",
        ).pack(anchor="w", padx=16)

        # 阶段清单
        stages_frame = ttk.LabelFrame(self.root, text="安装步骤", padding=8)
        stages_frame.pack(fill="x", padx=16, pady=10)
        self._stage_vars: list[tk.StringVar] = []
        for index, stage in enumerate(STAGES, start=1):
            row = ttk.Frame(stages_frame)
            row.pack(fill="x", pady=1)
            value = tk.StringVar(value=_STATE_TEXT["pending"])
            self._stage_vars.append(value)
            ttk.Label(row, text=f"{index}. {stage.title}", width=34).pack(side="left")
            ttk.Label(row, textvariable=value, foreground="#888888").pack(side="left")

        self.status = tk.StringVar(value="准备中…")
        ttk.Label(self.root, textvariable=self.status, font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=16
        )

        # 日志（只读，但可选中复制）
        self.console = scrolledtext.ScrolledText(self.root, height=16, state="disabled", wrap="word")
        self.console.pack(fill="both", expand=True, padx=16, pady=8)

        buttons = ttk.Frame(self.root)
        buttons.pack(fill="x", padx=16, pady=(0, 14))
        self.copy_button = ttk.Button(buttons, text="复制失败命令与日志路径", command=self._copy_failure)
        self.copy_button.pack(side="left")
        self.copy_button.state(["disabled"])
        self.close_button = ttk.Button(buttons, text="关闭", command=self._close)
        self.close_button.pack(side="right")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close_request)
        self.root.after(80, self._drain)

    def _append(self, text: str) -> None:
        self.console.configure(state="normal")
        self.console.insert("end", text + "\n")
        self.console.see("end")
        self.console.configure(state="disabled")

    def _set_status(self, text: str) -> None:
        self.status.set(text)

    def _set_stage(self, index: int, state: str) -> None:
        if 0 < index <= len(self._stage_vars):
            self._stage_vars[index - 1].set(_STATE_TEXT.get(state, state))

    # -- 事件循环 ----------------------------------------------------------
    def _drain(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "log":
                self._append(str(event[1]))
            elif kind == "stage":
                _, index, state = event
                self._set_stage(int(index), str(state))
                if state == "start":
                    self._set_status(f"正在{STAGES[int(index) - 1].title}…")
            elif kind == "status":
                self._set_status(str(event[1]))
            elif kind == "done":
                _, code, failure = event
                self._on_done(int(code), failure)
        # done 之后没有事件需要处理了：停轮询，窗口留给用户看结果。
        if self._finished:
            return
        try:
            self.root.after(80, self._drain)
        except tk.TclError:  # 窗口已销毁，停止轮询即可
            return

    def _on_done(self, code: int, failure: setup_core.Failure | None) -> None:
        self._finished = True
        self.code = code
        self.failure = failure
        if code == setup_core.EXIT_OK:
            self._set_status("安装完成。")
            self._append(f"\n完成。日志：{self.options.log_path}")
        else:
            self._set_status("安装未完成（见下方命令与日志）。")
            if failure is not None:
                self._append("\n" + failure.render())
            else:
                self._append(f"\n安装未完成。日志：{self.options.log_path}")
            self.copy_button.state(["!disabled"])

    def _copy_failure(self) -> None:
        text = self.failure.render() if self.failure is not None else f"日志：{self.options.log_path}"
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._set_status("已复制到剪贴板。")

    def _close(self) -> None:
        self.root.destroy()

    def _on_close_request(self) -> None:
        if self._finished:
            self.root.destroy()
            return
        if messagebox.askyesno("Koven 安装", "安装仍在进行。现在关闭会中断安装并留下未完成的步骤，确定关闭吗？"):
            self.root.destroy()

    # -- 工作线程 ----------------------------------------------------------
    def _worker(self) -> None:
        log = SetupLogger(self.options.log_path, echo=lambda m: self.events.put(("log", m)))
        try:
            ctx = self._create_context(self.options, log)
            self.events.put(
                ("status", "预构建包模式（Release）" if ctx.prebuilt else "本地构建桌面壳")
            )

            def on_stage(index: int, _stage, state: str) -> None:
                self.events.put(("stage", index, state))

            code = self._run_setup(ctx, on_stage=on_stage)
            self.events.put(("done", code, ctx.failure))
        except Exception as exc:  # noqa: BLE001 - 窗口不能把异常变成「没反应」
            log(f"未预期错误 {type(exc).__name__}: {exc}")
            self.events.put(("log", "见日志文件中的完整堆栈。"))
            self.events.put(("done", setup_core.EXIT_FAILED, None))
        finally:
            log.close()

    def run(self) -> int:
        threading.Thread(target=self._worker, name="koven-setup-worker", daemon=True).start()
        self.root.mainloop()
        return self.code


def launch(
    options: Options,
    *,
    create_context: Callable[[Options, Callable[[str], None]], setup_core.SetupContext],
    run_setup: Callable[..., int],
) -> int:
    """建窗口并阻塞到用户关闭；返回安装退出码（窗口里也看得到）。"""
    window = SetupWindow(options, create_context=create_context, run_setup=run_setup)
    return window.run()
