/**
 * 输入区「当前选择的模型」——**纯前端本地状态**。
 *
 * 为什么要有这个 store 而不是每个 Composer 各存一份：
 * 日常与工作室两个输入区在 `Workspace` 里同时挂载（切换空间不卸载，草稿与滚动
 * 位置要留着），设计稿的 `pick()` 也是把两个 chip 一起改名。所以选择得有一处
 * 共享的落点，两个 chip 才能同步。
 *
 * 它**不代表后端真的换了模型**：`POST /sessions/{id}/turns` 与 `swarm_sessions`
 * 都没有 provider/model 字段，运行时仍按 `provider.default_model` 调用
 * （`docs/ui-redesign/handoff.md` §8.2）。选中项带 `data-wired="false"`，
 * 面板底部也把这句如实写给用户。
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

export const composerModelStore = {
  subscribe,
  getSnapshot,
  /** 选一个模型：只改本地显示 + 最近使用顺序，不发请求。 */
  choose(choice: ComposerModelChoice): void {
    const recent = [choice.model, ...state.recent.filter((model) => model !== choice.model)].slice(
      0,
      RECENT_LIMIT
    )
    state = { choice, recent }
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
