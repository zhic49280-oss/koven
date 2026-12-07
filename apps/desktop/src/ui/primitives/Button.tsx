import type { ButtonHTMLAttributes, JSX, ReactNode } from 'react'

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger'
export type ButtonSize = 'xs' | 'sm' | 'md' | 'lg'

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  iconOnly?: boolean
  tooltip?: string
  children?: ReactNode
}

export function Button({
  variant = 'secondary',
  size = 'md',
  iconOnly = false,
  tooltip,
  className = '',
  type = 'button',
  children,
  ...rest
}: ButtonProps): JSX.Element {
  const classes = [
    'kv-btn',
    `kv-btn--${variant}`,
    size !== 'md' ? `kv-btn--${size}` : '',
    iconOnly ? 'kv-btn--icon' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <button
      type={type}
      className={classes}
      data-tooltip={tooltip || undefined}
      {...rest}
    >
      {children}
    </button>
  )
}
