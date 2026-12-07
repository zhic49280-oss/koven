import { useRef } from 'react'
import type { JSX, KeyboardEvent } from 'react'

export interface RadioOption<T extends string = string> {
  value: T
  label: string
  disabled?: boolean
}

export interface RadioGroupProps<T extends string = string> {
  options: readonly RadioOption<T>[]
  value: T
  onChange: (value: T) => void
  inline?: boolean
  ariaLabel?: string
  className?: string
}

export function RadioGroup<T extends string = string>({
  options,
  value,
  onChange,
  inline = false,
  ariaLabel,
  className = '',
}: RadioGroupProps<T>): JSX.Element {
  const btnRefs = useRef<Array<HTMLButtonElement | null>>([])

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>): void => {
    const enabled = options.filter((item) => !item.disabled)
    if (enabled.length === 0) {
      return
    }
    const idx = enabled.findIndex((item) => item.value === value)
    const current = idx >= 0 ? idx : 0
    let target: RadioOption<T> | undefined
    if (event.key === 'ArrowDown' || event.key === 'ArrowRight') {
      event.preventDefault()
      target = enabled[(current + 1) % enabled.length]
    } else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') {
      event.preventDefault()
      target = enabled[(current - 1 + enabled.length) % enabled.length]
    }
    if (target) {
      onChange(target.value)
      const domIndex = options.findIndex((item) => item.value === target.value)
      btnRefs.current[domIndex]?.focus({ preventScroll: true })
    }
  }

  return (
    <div
      className={`kv-radio-group${inline ? ' kv-radio-group--inline' : ''}${className ? ` ${className}` : ''}`}
      role="radiogroup"
      aria-label={ariaLabel}
    >
      {options.map((opt, index) => {
        const selected = opt.value === value
        return (
          <button
            key={opt.value}
            ref={(el) => {
              btnRefs.current[index] = el
            }}
            type="button"
            role="radio"
            className="kv-radio"
            aria-checked={selected}
            aria-disabled={Boolean(opt.disabled)}
            tabIndex={selected ? 0 : -1}
            disabled={Boolean(opt.disabled)}
            onClick={() => {
              if (!opt.disabled) {
                onChange(opt.value)
              }
            }}
            onKeyDown={handleKeyDown}
          >
            <span className="kv-radio__dot" aria-hidden="true" />
            <span>{opt.label}</span>
          </button>
        )
      })}
    </div>
  )
}
