/**
 * 应用外壳（P1-03）：36px 自定义标题栏 + 三栏工作台占位。
 *
 * P2/P3 会把左栏项目/会话、中栏 Architect 对话、右栏团队协作替换为真实实现；
 * 本阶段只保证窗口骨架、标题栏留白与 Sidecar 连通灯真实反映 preload 运行时状态。
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import TitleBar from './components/shell/TitleBar'
import type { EngineConnectivity } from './components/shell/TitleBar'
import type { DsRuntime } from '../electron/preload'

function isTitlebarDebug(): boolean {
  return new URLSearchParams(window.location.search).has('titlebarDebug')
}

export default function App(): JSX.Element {
  const [runtime, setRuntime] = useState<DsRuntime | null>(null)
  const [resolved, setResolved] = useState(false)

  useEffect(() => {
    let alive = true
    void window.ds
      ?.getRuntime()
      .then((value) => {
        if (alive) {
          setRuntime(value)
          setResolved(true)
        }
      })
      .catch(() => {
        if (alive) {
          setRuntime(null)
          setResolved(true)
        }
      })
    return () => {
      alive = false
    }
  }, [])

  const connectivity: EngineConnectivity = !resolved
    ? 'connecting'
    : runtime?.baseUrl
      ? 'connected'
      : 'offline'

  return (
    <div className="ds-app-shell">
      <TitleBar
        projectName="dev-swarm-desktop"
        branch="main"
        sessionTitle="新会话 · 尚未开始"
        connectivity={connectivity}
        tokensUsed={0}
        tokenBudget={null}
        debugReserved={isTitlebarDebug()}
      />

      <div className="ds-workbench">
        <aside className="ds-pane ds-pane-left" aria-label="工作区导航">
          <div className="ds-sec-label">
            项目 <b>1</b>
          </div>
          <div className="ds-project is-active">
            <span className="ds-project-icon">DS</span>
            <div className="ds-project-body">
              <div className="ds-project-name">dev-swarm-desktop</div>
              <div className="ds-project-meta">git · main</div>
            </div>
          </div>
          <button type="button" className="ds-add-project">
            + 添加本地项目
          </button>

          <div className="ds-sec-label">
            Swarm 对话 <b>0</b>
          </div>
          <p className="ds-muted">尚未创建会话，P2 接入多会话隔离后出现。</p>
        </aside>

        <section className="ds-pane ds-pane-center" aria-label="Architect 会话">
          <div className="ds-center-head">
            <span className="ds-badge">Architect</span>
            <span className="ds-muted">上下文健康与分支条将在 P2 挂载</span>
          </div>
          <div className="ds-center-body">
            <p className="ds-placeholder-title">Dev Swarm Desktop</p>
            <p className="ds-muted">
              36px 自定义标题栏、原生目录选择、剪贴板贴图桥与窗口状态持久化已就绪。
            </p>
            <p className="ds-muted">三栏工作台与 Architect 对话流将在 Phase 2/3 接入。</p>
          </div>
        </section>

        <aside className="ds-pane ds-pane-right" aria-label="团队协作">
          <div className="ds-center-head">
            <span className="ds-badge">Team</span>
            <span className="ds-muted">Run 未开始</span>
          </div>
          <p className="ds-muted">Overview / Board / Members 与抽屉均限定在本栏内，不覆盖标题栏。</p>
        </aside>
      </div>
    </div>
  )
}
