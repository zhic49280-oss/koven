import { useEffect, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'

export function TooltipProvider({ children }: { children: ReactNode }): JSX.Element {
  const [tip, setTip] = useState<{ text: string; left: number; top: number; instant: boolean } | null>(null)
  const warmRef = useRef(false)
  const showTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const coolTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    const clearTimers = (): void => {
      if (showTimerRef.current !== null) {
        clearTimeout(showTimerRef.current)
        showTimerRef.current = null
      }
      if (coolTimerRef.current !== null) {
        clearTimeout(coolTimerRef.current)
        coolTimerRef.current = null
      }
    }

    const showFor = (target: HTMLElement): void => {
      const text = target.getAttribute('data-tooltip')
      if (!text) {
        return
      }
      clearTimers()
      const present = (): void => {
        const rect = target.getBoundingClientRect()
        const estWidth = Math.min(260, Math.max(64, text.length * 8 + 18))
        let left = rect.left + (rect.width - estWidth) / 2
        left = Math.max(8, Math.min(window.innerWidth - estWidth - 8, left))
        let top = rect.top - 32
        if (top < 8) {
          top = rect.bottom + 7
        }
        setTip({
          text,
          left: Math.round(left),
          top: Math.round(top),
          instant: warmRef.current,
        })
        warmRef.current = true
      }
      if (warmRef.current) {
        present()
      } else {
        showTimerRef.current = setTimeout(present, 260)
      }
    }

    const hide = (): void => {
      clearTimers()
      setTip(null)
      coolTimerRef.current = setTimeout(() => {
        warmRef.current = false
      }, 360)
    }

    const onEnter = (event: Event): void => {
      const el = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-tooltip]') : null
      if (el) {
        showFor(el)
      }
    }
    const onLeave = (event: Event): void => {
      const el = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-tooltip]') : null
      if (el) {
        hide()
      }
    }

    document.addEventListener('pointerenter', onEnter, true)
    document.addEventListener('pointerleave', onLeave, true)
    document.addEventListener('focusin', onEnter, true)
    document.addEventListener('focusout', onLeave, true)
    return () => {
      clearTimers()
      document.removeEventListener('pointerenter', onEnter, true)
      document.removeEventListener('pointerleave', onLeave, true)
      document.removeEventListener('focusin', onEnter, true)
      document.removeEventListener('focusout', onLeave, true)
    }
  }, [])

  return (
    <>
      {children}
      {tip !== null ? (
        <div
          role="tooltip"
          className={`kv-tooltip is-visible${tip.instant ? ' is-instant' : ''}`}
          style={{ left: tip.left, top: tip.top }}
        >
          {tip.text}
        </div>
      ) : null}
    </>
  )
}
