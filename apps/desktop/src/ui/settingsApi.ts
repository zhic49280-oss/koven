/**
 * Single re-export point for the settings data layer.
 *
 * The new settings tree (`src/ui/settings/**`) must not import the old
 * `src/components/settings/**` UI. What it *does* need is the REST adapter,
 * which is a pure module (types + narrowing + `apiRequest` calls, no React).
 * Importing it through this one file keeps that dependency visible in a single
 * place and keeps the new tree free of any `components/settings` import path.
 */
export * from '@/components/settings/settingsApi'
