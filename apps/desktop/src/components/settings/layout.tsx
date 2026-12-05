/**
 * 设置中心版式基元（UI 重写 · 设计稿对齐）。
 *
 * 设计稿 `docs/ui-redesign/koven-settings.html` 的页面只有三层：
 * 页头（分组 / 标题 / 一句说明）→ 面板（标题 + 说明 + 行）→ 行（标签/说明 + 控件）。
 * 所有页签必须复用这里的结构，不要再回到旧的 `ds-cfg-*` 行、表、说明块。
 *
 * 规则：
 * - 文案只放标签与必要的短说明；机制解释、实现细节不上界面；
 * - 颜色/字号全部走 token；类名 `kv-s*` 前缀；
 * - 行控件的键盘顺序 = DOM 顺序，不在行内插 tabindex。
 */

import type { JSX, ReactNode } from 'react'
import { useTheme } from '@/stores/themeStore'
import type { ThemePreference } from '@/theme/themeMode'
import './layout.css'

export interface SettingsPageProps {
  eyebrow: string
  title: string
  description?: string
  actions?: ReactNode
  children: ReactNode
}

export function SettingsPage({
  eyebrow,
  title,
  description,
  actions,
  children,
}: SettingsPageProps): JSX.Element {
  return (
    <div className="kv-spage">
      <header className="kv-spage__head">
        <div className="kv-spage__heading">
          <div className="kv-spage__eyebrow">{eyebrow}</div>
          <h1 className="kv-spage__title">{title}</h1>
          {description !== undefined && description.length > 0 ? (
            <p className="kv-spage__desc">{description}</p>
          ) : null}
        </div>
        {actions !== undefined ? <div className="kv-spage__actions">{actions}</div> : null}
      </header>
      <div className="kv-spage__body">{children}</div>
    </div>
  )
}

export interface PanelProps {
  title: string
  /** 一句短说明；没有就省略，不要为了“解释完整”再补一段。 */
  description?: string
  /** 面板右上角的状态/计数（真实数据；没有就不传）。 */
  tag?: ReactNode
  children: ReactNode
  /** 表格类面板：让内容自己横向滚动。 */
  wide?: boolean
}

export function Panel({ title, description, tag, children, wide = false }: PanelProps): JSX.Element {
  return (
    <section className="kv-spanel" data-wide={wide ? 'true' : undefined}>
      <header className="kv-spanel__head">
        <div className="kv-spanel__heading">
          <h2 className="kv-spanel__title">{title}</h2>
          {description !== undefined && description.length > 0 ? (
            <p className="kv-spanel__desc">{description}</p>
          ) : null}
        </div>
        {tag !== undefined ? <div className="kv-spanel__tag">{tag}</div> : null}
      </header>
      <div className="kv-spanel__body">{children}</div>
    </section>
  )
}

export interface RowProps {
  label: ReactNode
  /** 短说明（≤ 20 字为佳）；只有真的有助于理解时才写。 */
  hint?: ReactNode
  /** 控件放右边（inline）还是下一行占满（stack）。 */
  layout?: 'inline' | 'stack'
  /** 标签与控件的关联（checkbox/select 的 id）。 */
  htmlFor?: string
  children: ReactNode
}

export function Row({ label, hint, layout = 'inline', htmlFor, children }: RowProps): JSX.Element {
  return (
    <div className="kv-srow" data-layout={layout}>
      <div className="kv-srow__label">
        {htmlFor !== undefined ? (
          <label htmlFor={htmlFor}>
            <b>{label}</b>
            {hint !== undefined ? <span>{hint}</span> : null}
          </label>
        ) : (
          <>
            <b>{label}</b>
            {hint !== undefined ? <span>{hint}</span> : null}
          </>
        )}
      </div>
      <div className="kv-srow__ctl">{children}</div>
    </div>
  )
}

/** 设计稿的「主题」三张卡片：深色工坊 / 浅色工作室 / 跟随系统。 */
export function ThemeCards(): JSX.Element {
  const theme = useTheme()
  const options: ReadonlyArray<{ id: ThemePreference; label: string }> = [
    { id: 'dark', label: '深色工坊' },
    { id: 'light', label: '浅色工作室' },
    { id: 'system', label: '跟随系统' },
  ]
  return (
    <div className="kv-themes" role="radiogroup">
      {options.map((option) => (
        <button
          key={option.id}
          type="button"
          role="radio"
          aria-checked={theme.preference === option.id}
          aria-pressed={theme.preference === option.id}
          className="kv-themes__card"
          data-theme-option={option.id}
          onClick={() => theme.setPreference(option.id)}
        >
          <span className="kv-themes__swatch" data-theme-swatch={option.id}>
            <span className="kv-themes__pane" />
            <span className="kv-themes__rows">
              <i />
              <i />
              <i />
            </span>
          </span>
          <span className="kv-themes__label">{option.label}</span>
        </button>
      ))}
    </div>
  )
}
