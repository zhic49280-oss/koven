/**
 * One entry point for the whole state layer.
 *
 * `App` may mount a single `<ModalsProvider>` (inside `I18nProvider`) and then call
 * `useModals().openDeleteSession(...)` / `openInterrupt(...)` / ... from anywhere,
 * plus `useToast()` for results. Only one modal exists at a time — the design's own
 * rule ("同一时刻只有一个模态存在"): opening another replaces the current one.
 *
 * The provider owns no business logic; each dialog talks to the real endpoint it
 * names (delete / interrupt / the merge callback), and the ones without an endpoint
 * stay on screen with `data-wired="false"`.
 */

import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { ToastProvider } from './Toast'
import DeleteSessionDialog from './dialogs/DeleteSessionDialog'
import RemoveMemberDialog from './dialogs/RemoveMemberDialog'
import CommandApprovalDialog from './dialogs/CommandApprovalDialog'
import InterruptDialog from './dialogs/InterruptDialog'
import NewMemberDialog from './dialogs/NewMemberDialog'
import MergeGateDialog from './dialogs/MergeGateDialog'
import BudgetDialog from './dialogs/BudgetDialog'
import Sheet from './Sheet'
import type { DeleteSessionPayload } from './dialogs/DeleteSessionDialog'
import type { RemoveMemberPayload } from './dialogs/RemoveMemberDialog'
import type { CommandApprovalPayload } from './dialogs/CommandApprovalDialog'
import type { InterruptPayload } from './dialogs/InterruptDialog'
import type { NewMemberPayload } from './dialogs/NewMemberDialog'
import type { MergeGatePayload } from './dialogs/MergeGateDialog'
import type { BudgetPayload } from './dialogs/BudgetDialog'
import type { SheetProps } from './Sheet'

export type SheetPayload = Omit<SheetProps, 'open' | 'onClose'>

type ModalState =
  | { kind: 'delete'; payload: DeleteSessionPayload }
  | { kind: 'remove'; payload: RemoveMemberPayload }
  | { kind: 'approval'; payload: CommandApprovalPayload }
  | { kind: 'interrupt'; payload: InterruptPayload }
  | { kind: 'newMember'; payload: NewMemberPayload }
  | { kind: 'merge'; payload: MergeGatePayload }
  | { kind: 'budget'; payload: BudgetPayload }
  | { kind: 'sheet'; payload: SheetPayload }
  | null

export interface ModalsApi {
  openDeleteSession: (payload: DeleteSessionPayload) => void
  openRemoveMember: (payload: RemoveMemberPayload) => void
  openCommandApproval: (payload: CommandApprovalPayload) => void
  openInterrupt: (payload: InterruptPayload) => void
  openNewMember: (payload: NewMemberPayload) => void
  openMergeGate: (payload: MergeGatePayload) => void
  openBudget: (payload: BudgetPayload) => void
  openSheet: (payload: SheetPayload) => void
  close: () => void
}

const ModalsContext = createContext<ModalsApi | null>(null)

export function ModalsProvider({ children }: { children?: ReactNode }): JSX.Element {
  const [modal, setModal] = useState<ModalState>(null)
  const close = useCallback(() => {
    setModal(null)
  }, [])

  const api = useMemo<ModalsApi>(
    () => ({
      openDeleteSession: (payload) => setModal({ kind: 'delete', payload }),
      openRemoveMember: (payload) => setModal({ kind: 'remove', payload }),
      openCommandApproval: (payload) => setModal({ kind: 'approval', payload }),
      openInterrupt: (payload) => setModal({ kind: 'interrupt', payload }),
      openNewMember: (payload) => setModal({ kind: 'newMember', payload }),
      openMergeGate: (payload) => setModal({ kind: 'merge', payload }),
      openBudget: (payload) => setModal({ kind: 'budget', payload }),
      openSheet: (payload) => setModal({ kind: 'sheet', payload }),
      close,
    }),
    [close]
  )

  return (
    <ModalsContext.Provider value={api}>
      <ToastProvider>
        {children}
        {modal?.kind === 'delete' ? (
          <DeleteSessionDialog open {...modal.payload} onClose={close} />
        ) : null}
        {modal?.kind === 'remove' ? <RemoveMemberDialog open {...modal.payload} onClose={close} /> : null}
        {modal?.kind === 'approval' ? (
          <CommandApprovalDialog open {...modal.payload} onClose={close} />
        ) : null}
        {modal?.kind === 'interrupt' ? <InterruptDialog open {...modal.payload} onClose={close} /> : null}
        {modal?.kind === 'newMember' ? <NewMemberDialog open {...modal.payload} onClose={close} /> : null}
        {modal?.kind === 'merge' ? <MergeGateDialog open {...modal.payload} onClose={close} /> : null}
        {modal?.kind === 'budget' ? <BudgetDialog open {...modal.payload} onClose={close} /> : null}
        {modal?.kind === 'sheet' ? (
          <Sheet open {...modal.payload} onClose={close} />
        ) : null}
      </ToastProvider>
    </ModalsContext.Provider>
  )
}

/** Programming error outside `<ModalsProvider>`. */
export function useModals(): ModalsApi {
  const value = useContext(ModalsContext)
  if (value === null) {
    throw new Error('useModals must be used inside <ModalsProvider>')
  }
  return value
}
