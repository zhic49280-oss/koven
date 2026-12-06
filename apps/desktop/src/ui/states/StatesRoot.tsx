/**
 * Page-level wrapper for the state layer's scoped stylesheet.
 *
 * `ui/design/states.scoped.css` is the design's own `<style>` mapped onto
 * `.kv-states-root`, so any page (or section) that uses `EmptyState`, `ErrorBanner`,
 * `Skeleton`, `StepList`, `FormField`, `Segmented`, `Switch` or `StatusGlyph` must
 * sit inside this element. Dialogs, sheets and toasts already wrap themselves.
 *
 * It is a plain `<div>` — it adds no layout of its own, so a page can put it
 * anywhere without changing its grid.
 */

import type { JSX, ReactNode } from 'react'
import './states.css'

export interface StatesRootProps {
  children?: ReactNode
  /** Extra class for the host page. */
  className?: string
  testId?: string
}

export default function StatesRoot({ children, className, testId }: StatesRootProps): JSX.Element {
  return (
    <div className={['kv-states-root', className ?? ''].filter((item) => item.length > 0).join(' ')} data-testid={testId}>
      {children}
    </div>
  )
}
