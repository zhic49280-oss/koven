/**
 * Single re-export point for the first-run data layer.
 *
 * The new `ui/**` tree must not reach into the old component tree for its UI, but
 * the provider probe (`GET /providers`, read-only, `has_key` only) is a pure API
 * module. Importing it through this one file keeps that dependency visible in a
 * single place, exactly like `ui/settingsApi.ts` does for the settings screens.
 */
export * from '@/components/onboarding/onboardingApi'
