/**
 * B-A4: a rejection card jumps to the corresponding task card.
 *
 * The middle column owns the rejection feed; the right-side `TeamPanel` owns the
 * card drawer. This helper is the single crossing point: switch to the board tab,
 * close the tool-log overlay, then select the card by its real id.
 */

import { teamStore } from '@/stores/teamStore'

export function locateCardInBoard(cardId: string): void {
  const id = cardId.trim()
  if (id.length === 0) {
    return
  }
  teamStore.closeLogs()
  teamStore.setTab('board')
  teamStore.openCard(id)
}
