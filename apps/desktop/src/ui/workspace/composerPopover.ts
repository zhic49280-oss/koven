/**
 * 输入区浮层的互斥开关：模型选择与用量详情同时只能开一个。
 *
 * 设计稿的 `closeComposerPops()` 是全局行为（打开一个就把另一个关掉），而两个
 * 空间都挂载着各自的 composer，所以状态不能塞在单个组件里。这里用
 * `useSyncExternalStore` 存一个「当前打开的是谁」，id 由 `useId()` 生成本地唯一值。
 */

import { useCallback, useSyncExternalStore } from 'react'

let openId: string | null = null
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

function getOpenId(): string | null {
  return openId
}

export function openComposerPopover(id: string): void {
  if (openId === id) {
    return
  }
  openId = id
  emit()
}

/** 不传 id = 全关（点空白处）；传 id 只关它自己。 */
export function closeComposerPopover(id?: string): void {
  if (openId === null || (id !== undefined && openId !== id)) {
    return
  }
  openId = null
  emit()
}

export function useComposerPopover(id: string): {
  open: boolean
  setOpen: (next: boolean) => void
} {
  const current = useSyncExternalStore(subscribe, getOpenId, getOpenId)
  const setOpen = useCallback(
    (next: boolean) => {
      if (next) {
        openComposerPopover(id)
      } else {
        closeComposerPopover(id)
      }
    },
    [id]
  )
  return { open: current === id, setOpen }
}
