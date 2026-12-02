"""``devswarm`` CLI：无 UI 的 ``batch`` 执行入口（A-006 / 05 P3-04）。

用法::

    python -m dev_swarm.cli run --mode batch --project E:/repo --items items.json
    python -m dev_swarm.cli run --mode batch --project E:/repo --items items.json --dry-run

行为：

- ``--dry-run``：只建 Run + 卡片并打印计划（不需要模型 Key，CI 可跑）；
- 真实执行：用 ``ProviderStore`` + ``DPAPI`` 凭据建 ``LLMGateway``，包成
  ``LocalAgentRuntime`` 后交给 ``BatchRunner`` 串行跑；缺 provider/Key 时
  返回 ``BATCH_PROVIDER_MISSING`` 与 exit 2（**不伪造成功率**）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from dev_swarm.core.batch_runner import BatchRunner
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.mode_policy import policy_for
from dev_swarm.core.orchestrator import DevSwarmOrchestrator
from dev_swarm.schemas import RunMode
from dev_swarm.storage.paths import AppPaths

__all__ = ["build_parser", "main"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="devswarm", description="Dev Swarm Desktop 命令行入口")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="启动一次 Run")
    run.add_argument("--mode", default=RunMode.batch.value, choices=[m.value for m in RunMode])
    run.add_argument("--project", required=True, help="项目根目录（batch 直接读该目录，不建 worktree）")
    run.add_argument("--items", required=True, help="批处理条目 JSON 文件（list[{title,goal,role}]）")
    run.add_argument("--title", default="Batch Run")
    run.add_argument("--goal", default="")
    run.add_argument("--home", default="", help="数据根（默认 %LOCALAPPDATA%\\DevSwarmDesktop）")
    run.add_argument("--provider-id", default="")
    run.add_argument("--model", default="")
    run.add_argument("--dry-run", action="store_true", help="只建计划并打印，不调用模型")
    run.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    return parser


def _load_items(path: str) -> list[Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "items" in raw:
        raw = raw["items"]
    if not isinstance(raw, list) or not raw:
        raise ValueError("items 文件必须是非空 JSON 数组（或 {\"items\": [...]})")
    return raw


def _ensure_project(db: SwarmDB, root: Path) -> dict[str, Any]:
    for project in db.list_projects():
        if Path(str(project["root_path"])).resolve() == root.resolve():
            return project
    return db.create_project(name=root.name or "batch", root_path=str(root))


def _spec_factory(**kwargs: Any) -> Any:
    from dev_swarm.runtime.interfaces import WorkerTaskSpec

    allowed = {
        "session_id",
        "run_id",
        "card_id",
        "role",
        "goal",
        "system_context",
        "working_directory",
        "provider_id",
        "model",
        "worker_role",
        "stage",
        "ownership_globs",
        "allowed_tools",
        "project_id",
        "worker_id",
    }
    return WorkerTaskSpec(**{key: value for key, value in kwargs.items() if key in allowed})


def _build_runtime(db: SwarmDB, paths: AppPaths, provider_id: str, model: str) -> Any:
    """按已保存的 provider 配置构建真实运行时；缺配置时抛结构化错误。"""

    from dev_swarm.providers.gateway import LLMGateway
    from dev_swarm.providers.store import ProviderStore
    from dev_swarm.providers.vault import DpapiVault
    from dev_swarm.runtime.agent_runtime import LocalAgentRuntime

    store = ProviderStore(paths, vault=DpapiVault(paths))
    providers = [cfg for cfg in store.configs() if cfg.id]
    if not providers:
        raise RuntimeError("BATCH_PROVIDER_MISSING：尚未配置任何模型供应商（先用桌面端或 API 配置 provider）")
    gateway = LLMGateway(
        providers,
        vault=DpapiVault(paths),
        recorder=lambda **row: db.add_llm_request(**{k: v for k, v in row.items() if k in _LLM_ROW_FIELDS}),
    )
    if provider_id:
        gateway.provider(provider_id)  # 未知 provider 立刻失败
    return LocalAgentRuntime(gateway, db=db)


_LLM_ROW_FIELDS = {
    "session_id",
    "run_id",
    "card_id",
    "provider",
    "model",
    "purpose",
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "latency_ms",
    "error_code",
    "attempt_no",
}


async def _run_batch(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.project).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"项目目录不存在：{root}")
    policy_for(args.mode)  # 未知/非法模式立刻报错
    paths = AppPaths(args.home or None)
    db = SwarmDB(paths.db_path)
    try:
        project = _ensure_project(db, root)
        session = db.create_session(
            project_id=str(project["id"]),
            title=f"batch:{args.title}"[:80],
            workspace_mode="plain",  # batch 无 worktree
            base_branch=str(project.get("default_base_branch") or "main"),
        )
        runtime = None
        if not args.dry_run:
            runtime = _build_runtime(db, paths, args.provider_id, args.model)
        orchestrator = DevSwarmOrchestrator(
            db,
            runtime=runtime,
            paths=paths,
            spec_factory=_spec_factory if runtime is not None else None,
            repo_root=str(root),
            config={"default_provider": args.provider_id, "default_model": args.model},
        )
        runner = BatchRunner(
            orchestrator,
            db,
            session_id=str(session["id"]),
            title=args.title,
            goal=args.goal,
            repo_root=str(root),
        )
        items = _load_items(args.items)
        if args.dry_run:
            planned = runner.plan(items)
            return {
                "ok": True,
                "dry_run": True,
                "mode": args.mode,
                "run_id": (planned.get("run") or {}).get("id"),
                "cards": [(c.get("wave"), c.get("role"), c.get("title")) for c in planned.get("cards") or []],
                "policy": planned.get("policy"),
                "worktree_required": policy_for(args.mode).isolated_worktree,
            }
        return await runner.run(items)
    finally:
        db.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        result = asyncio.run(_run_batch(args))
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2 if not args.json else None, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":  # pragma: no cover - 进程入口
    raise SystemExit(main())
