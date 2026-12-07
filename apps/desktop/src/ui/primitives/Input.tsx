import { forwardRef, useState } from 'react'
import type { InputHTMLAttributes, JSX, TextareaHTMLAttributes } from 'react'
import { KvIcon } from '@/ui/assets'

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> {
  size?: 'sm' | 'md'
  invalid?: boolean
  mono?: boolean
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { size = 'md', invalid = false, mono = false, className = '', ...rest },
  ref
): JSX.Element {
  const classes = [
    'kv-input',
    size === 'sm' ? 'kv-input--sm' : '',
    invalid ? 'is-invalid' : '',
    mono ? 'kv-mono' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ')

  return <input ref={ref} className={classes} {...rest} />
})

export interface SearchInputProps extends Omit<InputProps, 'type'> {
  value: string
  onValueChange: (value: string) => void
  clearLabel?: string
}

export function SearchInput({
  value,
  onValueChange,
  clearLabel = 'Clear',
  size = 'sm',
  className = '',
  ...rest
}: SearchInputProps): JSX.Element {
  return (
    <div className={`kv-input-wrap kv-input-wrap--search${className ? ` ${className}` : ''}`}>
      <span className="kv-input-wrap__icon" aria-hidden="true">
        <KvIcon name="search" size={14} />
      </span>
      <input
        type="text"
        className={`kv-input${size === 'sm' ? ' kv-input--sm' : ''}`}
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        autoComplete="off"
        spellCheck={false}
        style={{ paddingLeft: 28, paddingRight: value ? 26 : 10 }}
        {...rest}
      />
      {value.length > 0 ? (
        <button
          type="button"
          className="kv-btn kv-btn--ghost kv-btn--icon kv-btn--xs"
          onClick={() => onValueChange('')}
          aria-label={clearLabel}
          style={{ position: 'absolute', right: 3 }}
        >
          <KvIcon name="x" size={12} />
        </button>
      ) : null}
    </div>
  )
}

export interface SecretInputProps extends Omit<InputProps, 'type'> {
  onCopy?: () => void
  revealLabel?: string
  hideLabel?: string
  copyLabel?: string
}

export function SecretInput({
  size = 'md',
  invalid = false,
  mono = true,
  onCopy,
  revealLabel = 'Show secret',
  hideLabel = 'Hide secret',
  copyLabel = 'Copy',
  className = '',
  value,
  ...rest
}: SecretInputProps): JSX.Element {
  const [revealed, setRevealed] = useState(false)

  const handleCopy = (): void => {
    if (typeof value === 'string' && value.length > 0 && typeof navigator !== 'undefined' && navigator.clipboard) {
      void navigator.clipboard.writeText(value).catch(() => undefined)
    }
    onCopy?.()
  }

  return (
    <div className={`kv-input-wrap${className ? ` ${className}` : ''}`} style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
      <Input
        type={revealed ? 'text' : 'password'}
        size={size}
        invalid={invalid}
        mono={mono}
        value={value}
        autoComplete="off"
        spellCheck={false}
        style={{ paddingRight: onCopy !== undefined || value ? 58 : 30 }}
        {...rest}
      />
      <span
        style={{
          position: 'absolute',
          right: 4,
          display: 'inline-flex',
          alignItems: 'center',
          gap: 2,
        }}
      >
        <button
          type="button"
          className="kv-btn kv-btn--ghost kv-btn--icon kv-btn--xs"
          aria-pressed={revealed}
          aria-label={revealed ? hideLabel : revealLabel}
          onClick={() => setRevealed((prev) => !prev)}
        >
          <KvIcon name={revealed ? 'eye-off' : 'eye'} size={13} />
        </button>
        {onCopy !== undefined ? (
          <button
            type="button"
            className="kv-btn kv-btn--ghost kv-btn--icon kv-btn--xs"
            aria-label={copyLabel}
            onClick={handleCopy}
          >
            <KvIcon name="copy" size={13} />
          </button>
        ) : null}
      </span>
    </div>
  )
}

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  mono?: boolean
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { mono = false, className = '', ...rest },
  ref
): JSX.Element {
  return (
    <textarea
      ref={ref}
      className={`kv-textarea${mono ? ' kv-textarea--mono' : ''}${className ? ` ${className}` : ''}`}
      {...rest}
    />
  )
})
