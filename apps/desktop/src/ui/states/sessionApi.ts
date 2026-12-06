/**
 * Session writes the state layer owns.
 *
 * `deleteSession` is the only one missing from `api/client.ts`, so it lives here
 * instead of being added to that module (the shell's state layer owns its own
 * delete path). It is a one-line wrapper over `apiRequest`, which keeps auth,
 * base URL and `ApiError` handling identical to every other call:
 *
 * `DELETE /api/v1/sessions/{id}` — releases the lock, removes the worktree and
 * deletes the DB rows (`backend/koven/api/sessions.py`).
 */

import { apiRequest } from '@/api/client'

export async function deleteSession(sessionId: string, signal?: AbortSignal): Promise<void> {
  await apiRequest<unknown>({
    method: 'DELETE',
    path: `/sessions/${encodeURIComponent(sessionId)}`,
    signal,
  })
}
