import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX, KeyboardEvent, PointerEvent } from 'react'

export interface ResizableSplitProps {
  widthPx: number
  minWidth?: number
  maxWidth?: number
  defaultWidth?: number
  onWidthChange: (widthPx: number) => void
  ariaLabel?: string
}

export function ResizableSplit({
  widthPx,
  minWidth = 320,
  maxWidth = 860,
  defaultWidth = 480,
  onWidthChange,
  ariaLabel = 'Resize right pane',
}: ResizableSplitProps): JSX.Element {
  const [dragging, setDragging] = useState(false)
  const startRef = useRef<{ startX: number; startWidth: number } | null>(null)

  const clamp = useCallback(
    (next: number): number => Math.round(Math.max(minWidth, Math.min(maxWidth, next))),
    [minWidth, maxWidth]
  )

  useEffect(() => {
    if (!dragging) {
      return
    }
    const handleMove = (event: globalThis.PointerEvent): void => {
      const origin = startRef.current
      if (!origin) {
        return
      }
      // Splitter is between main pane (left) and inspector/tab pane (right):
      // dragging left increases right pane width.
      const delta = origin.startX - event.clientX
      onWidthChange(clamp(origin.startWidth + delta))
    }
    const handleUp = (): void => {
      startRef.current = null
      setDragging(false)
    }
    window.addEventListener('pointermove', handleMove)
    window.addEventListener('pointerup', handleUp)
    window.addEventListener('pointercancel', handleUp)
    return () => {
      window.removeEventListener('pointermove', handleMove)
      window.removeEventListener('pointerup', handleUp)
      window.removeEventListener('pointercancel', handleUp)
    }
  }, [dragging, clamp, onWidthChange])

  const handlePointerDown = (event: PointerEvent<HTMLDivElement>): void => {
    event.preventDefault()
    startRef.current = { startX: event.clientX, startWidth: widthPx }
    setDragging(true)
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.key === 'ArrowLeft') {
      event.preventDefault()
      onWidthChange(clamp(widthPx + 24))
    } else if (event.key === 'ArrowRight') {
      event.preventDefault()
      onWidthChange(clamp(widthPx - 24))
    } else if (event.key === 'Home') {
      event.preventDefault()
      onWidthChange(clamp(defaultWidth))
    }
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={ariaLabel}
      aria-valuemin={minWidth}
      aria-valuemax={maxWidth}
      aria-valuenow={widthPx}
      tabIndex={0}
      className={`kv-splitter${dragging ? ' is-dragging' : ''}`}
      onPointerDown={handlePointerDown}
      onDoubleClick={() => onWidthChange(clamp(defaultWidth))}
      onKeyDown={handleKeyDown}
    />
  )
}
