/**
 * The `.kv-states-root` scope (design: `ui/design/states.scoped.css`).
 *
 * Every block here uses the design's own class names, which only style under
 * `.kv-states-root`. A block mounted on its own therefore brings the root; a
 * block composed inside `DesktopStates` reuses the host's root instead of
 * nesting a second background box.
 */

import { createContext, useContext } from 'react'
import type { JSX, ReactNode } from 'react'
import '../design/states.scoped.css'

const InsideStatesRoot = createContext(false)

export interface StatesRootProps {
  children: ReactNode
  testId?: string
}

export function StatesRoot({ children, testId }: StatesRootProps): JSX.Element {
  return (
    <div className="kv-states-root" data-testid={testId}>
      <InsideStatesRoot.Provider value>{children}</InsideStatesRoot.Provider>
    </div>
  )
}

export function useInsideStatesRoot(): boolean {
  return useContext(InsideStatesRoot)
}

/** Wrap only when the component is the outermost states block. */
export function withStatesRoot(inside: boolean, element: JSX.Element): JSX.Element {
  return inside ? element : <StatesRoot>{element}</StatesRoot>
}
