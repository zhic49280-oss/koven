import type { JSX } from 'react'
import { Network } from 'lucide-react'

/**
 * P0-03 脚手架占位页：确认 Electron 壳 + React + Tailwind 链路可用。
 * 三栏工作台在 P1-03 / P2 之后替换本组件。
 */
export default function App(): JSX.Element {
  const bridgeReady = window.ds?.baseUrl ? '已连接 Sidecar' : 'Sidecar 未启动'

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 p-6 font-sans">
      <Network aria-hidden="true" className="size-10" />
      <h1 className="text-xl font-semibold">Dev Swarm Desktop 脚手架就绪</h1>
      <p className="text-sm opacity-70">{bridgeReady}</p>
    </main>
  )
}
