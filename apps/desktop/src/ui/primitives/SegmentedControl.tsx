import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'

export interface SegmentedOption<T extends string = string> {
  value: T
  label: string
  icon?: KvIconName
  disabled?: boolean
}

export interface SegmentedControlProps<T extends string = string> {
  options: readonly SegmentedOption<T>[]
  value: T
  onChange: (value: T) => void
  size?: 'sm' | 'md'
  ariaLabel?: string
  className?: string
}

export function SegmentedControl<T extends string = string>({
  options,
  value,
  onChange,
  size = 'md',
  ariaLabel,
  className = '',
}: SegmentedControlProps<T>): JSX.Element {
  const rootRef = useRef<HTMLDivElement | null>(null)
  const itemRefs = useRef<Record<string, HTMLButtonElement | null>>({})
  const [indicator, setIndicator] = useState<{ left: number; width: number; ready: boolean }>({
    left: 0,
    width: 0,
    ready: false,
  })

  const measure = useCallback(() => {
    const activeBtn = itemRefs.current[value]
    if (!activeBtn || activeBtn.offsetWidth === 0) {
      setIndicator((prev) => (prev.ready ? { ...prev, ready: false } : prev))
      return
    }
    setIndicator({
      left: activeBtn.offsetLeft,
      width: activeBtn.offsetWidth,
      ready: true,
    })
  }, [value])

  useLayoutEffect(() => {
    measure()
  }, [measure, options])

  useEffect(() => {
    if (typeof ResizeObserver !== 'function' || !rootRef.current) {
      return
    }
    const ro = new ResizeObserver(() => measure())
    ro.observe(rootRef.current)
    return () => ro.disconnect()
  }, [measure])

  return (
    <div
      ref={rootRef}
      className={`kv-segmented kv-segmented--sliding${size === 'sm' ? ' kv-segmented--sm' : ''}${className ? ` ${className}` : ''}`}
      role="tablist"
      aria-label={ariaLabel}
    >
      <span
        className={`kv-segmented__indicator${indicator.ready ? ' is-ready' : ''}`}
        aria-hidden="true"
        style={{
          width: indicator.width,
          transform: `translateX(${indicator.left}px)`,
        }}
      />
      {options.map((opt) => {
        const active = opt.value === value
        return (
          <button
            key={opt.value}
            ref={(el) => {
              itemRefs.current[opt.value] = el
            }}
            type="button"
            role="tab"
            aria-selected={active}
            disabled={Boolean(opt.disabled)}
            className={`kv-segmented__item${active ? ' is-active' : ''}`}
            onClick={() => {
              if (!opt.disabled && !active) {
                onChange(opt.value)
              }
            }}
          >
            {opt.icon ? <KvIcon name={opt.icon} size={13} /> : null}
            <span>{opt.label}</span>
          </button>
        )
      })}
    </div>
  )
}
