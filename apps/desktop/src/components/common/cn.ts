/**
 * Minimal class-name joiner for the shared primitives.
 *
 * No dependency on `clsx`: the common layer must stay tiny and tree-shakeable,
 * and every value rendered by these components is a static `kv-*` class.
 */
export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(' ')
}
