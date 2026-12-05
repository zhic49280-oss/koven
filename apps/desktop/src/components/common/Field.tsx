/**
 * Field + Input (UI redesign W2) — the five states from koven-states.html §12.
 *
 * default / hover / focus / error / disabled are all CSS on `.kv-input`
 * (`:hover`, `:focus`, `.kv-input--invalid`, `:disabled`); Field only wires the
 * label, `aria-invalid`, `aria-describedby` and the message slot so the states
 * are never expressed by colour alone.
 *
 * Validation timing is the caller's job (blur for format, submit for required).
 */

import { cloneElement, forwardRef, useId } from 'react'
import type { InputHTMLAttributes, JSX, ReactElement } from 'react'
import { cn } from './cn'
import './common.css'

export interface FieldProps {
  label: string
  /** A single form control; Field clones it to add id / aria wiring. */
  children: ReactElement
  hint?: string
  error?: string
  required?: boolean
  id?: string
  className?: string
}

export function Field({ label, children, hint, error, required = false, id, className }: FieldProps): JSX.Element {
  const autoId = useId()
  const controlId = id ?? autoId
  const hintId = `${controlId}-hint`
  const errorId = `${controlId}-error`
  const describedBy = error ? errorId : hint ? hintId : undefined

  const control = cloneElement(children as ReactElement<Record<string, unknown>>, {
    id: controlId,
    'aria-invalid': error ? true : undefined,
    'aria-describedby': describedBy,
    'aria-required': required || undefined,
  })

  return (
    <div className={cn('kv-field', error && 'kv-field--error', className)}>
      <label className="kv-field__label" htmlFor={controlId}>
        {label}
        {required ? (
          <span className="kv-field__req" aria-hidden>
            *
          </span>
        ) : null}
      </label>
      {control}
      {error ? (
        <p className="kv-field__msg kv-field__msg--error" id={errorId} role="alert">
          {error}
        </p>
      ) : hint ? (
        <p className="kv-field__msg" id={hintId}>
          {hint}
        </p>
      ) : null}
    </div>
  )
}

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  invalid?: boolean
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { invalid = false, className, ...rest },
  ref
): JSX.Element {
  return (
    <input
      aria-invalid={invalid || undefined}
      {...rest}
      ref={ref}
      className={cn('kv-input', invalid && 'kv-input--invalid', className)}
    />
  )
})
