/**
 * Button primitives (UI redesign W2).
 *
 * Visuals come from the W0 base classes in `src/index.css` (`.kv-btn`,
 * `.kv-icon-btn`); this file only adds the `quiet` variant, the loading state
 * and the guaranteed `aria-label` on icon-only buttons.
 *
 * Sizes: `md` is the 32px control height, `sm` is 26px (dense rails, row actions).
 */

import { Loader } from 'lucide-react'
import type { ButtonHTMLAttributes, JSX, ReactNode } from 'react'
import { cn } from './cn'
import './common.css'

export type ButtonVariant = 'primary' | 'ghost' | 'danger' | 'quiet'
export type ButtonSize = 'sm' | 'md'

const VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary: 'kv-btn--primary',
  ghost: 'kv-btn--ghost',
  danger: 'kv-btn--danger',
  quiet: 'kv-btn--quiet',
}

const SIZE_CLASS: Record<ButtonSize, string> = {
  sm: 'kv-btn--sm',
  md: '',
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /**
   * `default` is the neutral filled button (W0 `.kv-btn`); the four redesign
   * variants are explicit so a primary action is always a deliberate choice.
   */
  variant?: ButtonVariant | 'default'
  size?: ButtonSize
  /** Swaps the leading slot for a spinner and blocks clicks. */
  loading?: boolean
  icon?: ReactNode
}

export function Button({
  variant = 'default',
  size = 'md',
  loading = false,
  icon,
  children,
  className,
  disabled,
  type = 'button',
  ...rest
}: ButtonProps): JSX.Element {
  const variantClass = variant === 'default' ? '' : VARIANT_CLASS[variant]
  return (
    <button
      {...rest}
      type={type}
      className={cn('kv-btn', variantClass, SIZE_CLASS[size], loading && 'is-loading', className)}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
    >
      {loading ? <Loader className="kv-btn__spin" aria-hidden /> : icon}
      {children}
    </button>
  )
}

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'aria-label'> {
  /** Accessible name; icon-only controls must never ship without one. */
  label: string
  icon: ReactNode
  /** Toggle buttons expose `aria-pressed`; plain actions leave it undefined. */
  pressed?: boolean
  size?: 'sm' | 'md'
}

export function IconButton({
  label,
  icon,
  pressed,
  size = 'md',
  className,
  type = 'button',
  ...rest
}: IconButtonProps): JSX.Element {
  return (
    <button
      {...rest}
      type={type}
      className={cn('kv-icon-btn', size === 'sm' && 'kv-icon-btn--sm', className)}
      aria-label={label}
      aria-pressed={pressed}
    >
      {icon}
    </button>
  )
}
