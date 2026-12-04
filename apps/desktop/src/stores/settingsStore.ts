/**
 * 设置面板的开关状态（极简，`useSyncExternalStore`，不引状态库）。
 *
 * 为什么单独成 store：标题栏的齿轮、左栏底部的"设置"、未来命令面板里的
 * "打开设置"都要能唤起同一个面板；用 props 逐层传会污染中间组件。
 */

import { useSyncExternalStore } from 'react'

export type SettingsTab =
  | 'general'
  | 'gateway'
  | 'models'
  | 'providers'
  | 'tools'
  | 'search'
  | 'account'
  | 'roles'
  | 'chat'
  | 'permissions'
  | 'delegate'
  | 'runtime'
  | 'memory'
  | 'extensions'
  | 'about'

export interface SettingsState {
  open: boolean
  tab: SettingsTab
}

let state: SettingsState = { open: false, tab: 'general' }
const listeners = new Set<() => void>()

function setState(next: SettingsState): void {
  state = next
  for (const listener of listeners) {
    listener()
  }
}

export const settingsStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
  getSnapshot(): SettingsState {
    return state
  },
  open(tab: SettingsTab = 'general'): void {
    setState({ open: true, tab })
  },
  close(): void {
    setState({ ...state, open: false })
  },
  setTab(tab: SettingsTab): void {
    setState({ ...state, tab })
  },
}

export function useSettings(): SettingsState {
  // 桌面端是纯客户端渲染（无 SSR / hydration），所以服务端快照也返回真实状态；
  // 若将来引入 SSR，这里要改回"服务端恒为关闭"，否则会出现水合不一致。
  return useSyncExternalStore(
    settingsStore.subscribe,
    settingsStore.getSnapshot,
    settingsStore.getSnapshot
  )
}
