/**
 * 左栏顶部「普通 / 开发」两段切换（项目列表上方）。
 *
 * 复用现有筛选 chip 的视觉（`.ds-filter-chip` 的 aria-pressed 选中态），不新增
 * CSS：本卡只允许改 sidebar/ 下的组件，样式表不在范围内。
 *
 * 组件只负责展示与回调；模式值、localStorage 持久化、项目选中都由上层处理。
 */

import type { JSX } from 'react'
import { useT } from '@/i18n'
import { type WorkMode, workModeLabelKey } from './workMode'

export interface ModeSwitchProps {
  mode: WorkMode
  onChange: (mode: WorkMode) => void
}

const MODES: readonly WorkMode[] = ['normal', 'dev']

export default function ModeSwitch({ mode, onChange }: ModeSwitchProps): JSX.Element {
  const t = useT()
  return (
    <section className="ds-left-section" data-testid="mode-switch" data-mode={mode}>
      <div className="ds-sec-label">
        <span>{t('mode.label')}</span>
      </div>

      <div className="ds-session-filters" role="group" aria-label={t('mode.label')}>
        {MODES.map((id) => (
          <button
            key={id}
            type="button"
            className="ds-filter-chip"
            aria-pressed={mode === id}
            onClick={() => {
              onChange(id)
            }}
            data-testid={`mode-option-${id}`}
          >
            {t(workModeLabelKey(id))}
          </button>
        ))}
      </div>

      <p className="ds-field-hint">{t(mode === 'dev' ? 'mode.devHint' : 'mode.normalHint')}</p>
    </section>
  )
}
