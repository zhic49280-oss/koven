/**
 * Structural checks for the primitives that have no interaction of their own:
 * they must render the right roles/aria wiring and all seven status words must
 * come from the i18n table (server-rendered markup, zh-CN).
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import { Button, IconButton } from './Button'
import { Chip, Dot } from './Chip'
import { Dialog } from './Dialog'
import { EmptyState } from './EmptyState'
import { ErrorBanner } from './ErrorBanner'
import { Field, Input } from './Field'
import { Sheet } from './Sheet'
import { Skeleton, SkeletonFeed } from './Skeleton'
import { StatusGlyph } from './StatusGlyph'
import type { TaskStatus } from './StatusGlyph'
import { Switch } from './Switch'
import { ToastProvider } from './Toast'

describe('Button / IconButton', () => {
  it('marks a loading button busy and disabled', () => {
    const html = renderMarkup(
      <Button variant="primary" loading>
        Save
      </Button>
    )
    expect(html).toContain('aria-busy="true"')
    expect(html).toContain('disabled')
    expect(html).toContain('kv-btn--primary')
    expect(html).toContain('kv-btn__spin')
  })

  it('never renders an icon-only button without a name', () => {
    const html = renderMarkup(<IconButton label="Close panel" icon={<span />} />)
    expect(html).toContain('aria-label="Close panel"')
    expect(html).toContain('kv-icon-btn')
  })
})

describe('Chip / Dot', () => {
  it('maps tones to the shared classes', () => {
    expect(renderMarkup(<Chip tone="warn">Blocked</Chip>)).toContain('kv-chip--warn')
    expect(renderMarkup(<Chip tone="mono">K-409</Chip>)).toContain('kv-chip--mono')
  })

  it('hides a decorative dot from assistive tech and names a labelled one', () => {
    expect(renderMarkup(<Dot tone="live" />)).toContain('aria-hidden="true"')
    const named = renderMarkup(<Dot tone="blocked" label="Blocked" />)
    expect(named).toContain('role="img"')
    expect(named).toContain('aria-label="Blocked"')
    expect(named).toContain('is-blocked')
  })
})

describe('Field', () => {
  it('wires label, hint and required state to the control', () => {
    const html = renderMarkup(
      <Field label="Port" hint="1024-65535" required>
        <Input />
      </Field>
    )
    const id = /<input[^>]*id="([^"]+)"/.exec(html)?.[1]
    expect(id).toBeTruthy()
    expect(html).toContain(`<label class="kv-field__label" for="${id}">`)
    expect(html).toContain(`aria-describedby="${id}-hint"`)
    expect(html).toContain('aria-required="true"')
    expect(html).toContain('kv-field__msg')
  })

  it('switches the control to invalid and announces the error', () => {
    const html = renderMarkup(
      <Field label="Port" hint="1024-65535" error="Port must be 1024-65535">
        <Input />
      </Field>
    )
    expect(html).toContain('aria-invalid="true"')
    expect(html).toContain('role="alert"')
    expect(html).toContain('kv-field--error')
    expect(html).toContain('kv-field__msg--error')
  })
})

describe('Switch', () => {
  it('is a role=switch control bound to its label', () => {
    const html = renderMarkup(<Switch checked onChange={() => {}} label="Auto-merge" description="After review" />)
    expect(html).toContain('role="switch"')
    expect(html).toContain('aria-checked="true"')
    expect(html).toContain('aria-labelledby=')
    expect(html).toContain('Auto-merge')
  })
})

describe('EmptyState / ErrorBanner / Skeleton', () => {
  it('renders title, description and the two action slots', () => {
    const html = renderMarkup(
      <EmptyState
        icon={<span />}
        title="No sessions yet"
        description="Say one line to start."
        primaryAction={<Button size="sm">New session</Button>}
        secondaryAction={<Button size="sm" variant="ghost">Import</Button>}
      />
    )
    expect(html).toContain('kv-empty__glyph')
    expect(html).toContain('No sessions yet')
    expect(html).toContain('Say one line to start.')
    expect(html.match(/kv-btn/g)?.length).toBeGreaterThanOrEqual(2)
  })

  it('announces a self-healing banner politely', () => {
    const html = renderMarkup(
      <ErrorBanner title="Reconnecting" description="Attempt 2" actionLabel="Retry" onAction={() => {}} onDismiss={() => {}} />
    )
    expect(html).toContain('role="status"')
    expect(html).toContain('aria-live="polite"')
    expect(html).toContain('kv-banner--warn')
    expect(html).toContain('Retry')
  })

  it('keeps the skeleton shape and marks the feed busy', () => {
    const html = renderMarkup(<SkeletonFeed rows={2} />)
    expect(html).toContain('aria-busy="true"')
    expect(html.match(/kv-skel--line/g)?.length).toBe(4)
    expect(html).toContain('kv-skel--avatar')
    expect(renderMarkup(<Skeleton variant="block" />)).toContain('kv-skel--block')
  })
})

describe('StatusGlyph', () => {
  const STATUSES: TaskStatus[] = ['todo', 'running', 'blocked', 'review', 'changes', 'done', 'merged']
  const WORDS = ['待派', '进行中', '阻塞', '待审', '打回', '完成', '已合并']

  it('covers all seven states with a shape class and a localized name', () => {
    const html = renderMarkup(
      <div>
        {STATUSES.map((status) => (
          <StatusGlyph key={status} status={status} />
        ))}
      </div>
    )
    STATUSES.forEach((status, index) => {
      expect(html).toContain(`kv-st--${status}`)
      expect(html).toContain(`aria-label="${WORDS[index]}"`)
    })
    expect(new Set(STATUSES).size).toBe(7)
  })

  it('can show the word next to the shape instead of only an aria-label', () => {
    const html = renderMarkup(<StatusGlyph status="merged" showLabel />)
    expect(html).toContain('kv-st__label')
    expect(html).toContain('已合并')
    expect(html).not.toContain('role="img"')
  })
})

describe('SSR safety of portal layers', () => {
  it('renders Dialog inline when there is no document', () => {
    const html = renderMarkup(
      <Dialog open title="Delete run" description="Cannot be undone" actions={<Button>Cancel</Button>} onClose={() => {}}>
        <p>Body</p>
      </Dialog>
    )
    expect(html).toContain('role="dialog"')
    expect(html).toContain('aria-modal="true"')
    expect(html).toContain('Delete run')
  })

  it('renders Sheet and ToastProvider without a portal target', () => {
    expect(
      renderMarkup(
        <Sheet open title="Notifications" onClose={() => {}}>
          <span>item</span>
        </Sheet>
      )
    ).toContain('kv-sheet')

    expect(
      renderMarkup(
        <ToastProvider>
          <span>app</span>
        </ToastProvider>
      )
    ).toContain('app')
  })

  it('does not render a hidden dialog when closed', () => {
    const html = renderMarkup(
      <Dialog open={false} title="Delete run" actions={<Button onClick={vi.fn()}>Cancel</Button>} onClose={vi.fn()} />
    )
    expect(html).not.toContain('role="dialog"')
  })
})
