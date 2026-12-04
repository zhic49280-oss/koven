/**
 * One reusable settings row (od-16 family): label + optional hint on the left,
 * a right-aligned control, and an inline error line below when a save fails.
 *
 * The row is presentation only. Height, separators and control alignment live
 * in `settings.css` (`.ds-cfg-configrow`) so every settings page that adopts it
 * stays pixel-consistent.
 */

import type { JSX, ReactNode } from 'react'

export interface SettingsConfigRowProps {
  label: string
  /** Short secondary line under the label; omit when the row needs none. */
  hint?: string
  /** Error shown under the row in red (backend message or local validation). */
  error?: ReactNode
  /** Links the label to its input. */
  htmlFor?: string
  /** Stable hook for tests and layout probes. */
  name?: string
  children: ReactNode
}

export default function SettingsConfigRow({
  label,
  hint,
  error,
  htmlFor,
  name,
  children,
}: SettingsConfigRowProps): JSX.Element {
  const labelNode =
    htmlFor === undefined ? (
      <span className="ds-cfg-configrow__label">{label}</span>
    ) : (
      <label className="ds-cfg-configrow__label" htmlFor={htmlFor}>
        {label}
      </label>
    )

  return (
    <div className="ds-cfg-configrow" data-settings-row={name}>
      <div className="ds-cfg-configrow__main">
        <div className="ds-cfg-configrow__labelwrap">
          {labelNode}
          {hint !== undefined && hint !== '' ? (
            <span className="ds-cfg-configrow__hint">{hint}</span>
          ) : null}
        </div>
        <div className="ds-cfg-configrow__control">{children}</div>
      </div>
      {error !== undefined && error !== null ? (
        <p className="ds-cfg-configrow__error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  )
}
