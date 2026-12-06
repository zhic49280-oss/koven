/**
 * 输入区「当前选择的模型」——两个输入区共享的一处状态。
 *
 * 为什么要有这个 store 而不是每个 Composer 各存一份：
 * 日常与工作室两个输入区在 `Workspace` 里同时挂载（切换空间不卸载，草稿与滚动
 * 位置要留着），设计稿的 `pick()` 也是把两个 chip 一起改名。所以选择得有一处
 * 共享的落点，两个 chip 才能同步。
 *
 * 它是**真实选择**：选中后 Composer 立即 `PATCH /sessions/{id}` 写会话级
 * provider/model（`swarm_sessions` v14），发送 turn 时也带上同一对值；
 * 没有会话时先留在本地，创建会话后再写。`hydrate()` 用于进入会话时从
 * snapshot/session 回显，以及 PATCH 失败后回退显示。
 */

import { useSyncExternalStore } from 'react'

export interface ComposerModelChoice {
  providerId: string
  providerName: string
  model: string
}

export interface ComposerModelState {
  choice: ComposerModelChoice | null
  /** 最近使用过的模型名（最近的在前），只用来决定列表顺序。 */
  recent: string[]
}

const RECENT_LIMIT = 10

let state: ComposerModelState = { choice: null, recent: [] }
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) {
    listener()
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function getSnapshot(): ComposerModelState {
  return state
}

function sameChoice(left: ComposerModelChoice | null, right: ComposerModelChoice | null): boolean {
  if (left === null || right === null) {
    return left === right
  }
  return (
    left.providerId === right.providerId &&
    left.providerName === right.providerName &&
    left.model === right.model
  )
}

export const composerModelStore = {
  subscribe,
  getSnapshot,
  /** 选一个模型：改显示 + 最近使用顺序；网络写入由 Composer 负责。 */
  choose(choice: ComposerModelChoice): void {
    const recent = [choice.model, ...state.recent.filter((model) => model !== choice.model)].slice(
      0,
      RECENT_LIMIT
    )
    state = { choice, recent }
    emit()
  },
  /**
   * 直接改当前选择，不动最近使用顺序：
   * 进入会话时回显后端已存值，或 PATCH 失败后回退到上一个选择。
   */
  hydrate(choice: ComposerModelChoice | null): void {
    if (sameChoice(state.choice, choice)) {
      return
    }
    state = { choice, recent: state.recent }
    emit()
  },
  /** 测试 / 退出会话时复位。 */
  reset(): void {
    if (state.choice === null && state.recent.length === 0) {
      return
    }
    state = { choice: null, recent: [] }
    emit()
  },
}

export function useComposerModel(): ComposerModelState {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}
