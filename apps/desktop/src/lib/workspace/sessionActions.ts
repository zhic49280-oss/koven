/**
 * 会话级动作的共享实现（UI 重写版）。
 *
 * 为什么单独成一个模块：日常空间与工作室空间都要发消息、停止、引导、重新取快照，
 * 这些动作必须走同一套真实 API 与同一套错误口径，不能在两个空间各写一份。
 *
 * 只做「调用 + 写 store」的薄壳，不持有 React 状态；组件通过回调把错误交给
 * App 的统一提示层。
 */

import { fetchSessionSnapshot, interruptRun, steerSession } from '@/api/client'
import { workspaceStore } from '@/stores/workspaceStore'

/** 重新拉当前会话快照；会话已被清空时什么也不做。 */
export async function reloadSnapshot(sessionId: string | null): Promise<void> {
  if (sessionId === null) {
    return
  }
  workspaceStore.setLoading({ snapshot: true })
  try {
    const snapshot = await fetchSessionSnapshot(sessionId, 0)
    workspaceStore.hydrateSnapshot(snapshot)
  } finally {
    workspaceStore.setLoading({ snapshot: false })
  }
}

/** 停止一次运行；成功与否由调用方决定如何提示。 */
export async function stopRun(sessionId: string, runId: string): Promise<void> {
  await interruptRun(sessionId, runId)
  await reloadSnapshot(sessionId)
}

/**
 * 向正在跑的运行发引导。
 * 返回 `false` 表示没有活跃 worker 接收（调用方必须提示，不能假装送达）。
 */
export async function steerActiveRun(sessionId: string, text: string): Promise<boolean> {
  const result = await steerSession(sessionId, text)
  await reloadSnapshot(sessionId)
  return result.ok
}

/** 把用户输入作为新一轮消息发送后调用：只重新取快照，发送本身由 Composer 负责。 */
export async function afterUserTurn(sessionId: string | null): Promise<void> {
  await reloadSnapshot(sessionId)
}
