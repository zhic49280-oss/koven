/**
 * 设置面板的开关状态（极简，`useSyncExternalStore`，不引状态库）。
 *
 * 为什么单独成 store：标题栏的齿轮、左栏底部的"设置"、未来命令面板里的
 * "打开设置"都要能唤起同一个面板；用 props 逐层传会污染中间组件。
 */

import { useSyncExternalStore } from 'react'

export type SettingsTab = 'general' | 'models' | 'roles' | 'extensions' | 'about'

let open = false
let tab: SettingsTab = 'general'
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) {
    listener()
  }
}

export const settingsStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
  isOpen(): boolean {
    return open
  },
  tab(): SettingsTab {
    return tab
  },
  open(next: SettingsTab = 'general'): void {
    open = true
    tab = next
    emit()
  },
  close(): void {
    open = false
    emit()
  },
  setTab(next: SettingsTab): void {
    tab = next
    emit()
  },
}

export function useSettings(): { open: boolean; tab: SettingsTab } {
  return useSyncExternalStore(
    settingsStore.subscribe,
    () => (settingsStore.isOpen() ? `open:${settingsStore.tab()}` : 'closed'),
    () => 'closed'
  ) === 'closed'
    ? { open: false, tab: 'general' }
    : { open: true, tab: settingsStore.tab() }
}
