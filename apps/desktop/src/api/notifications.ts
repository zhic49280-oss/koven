import { getJson, postJson } from '@/api/client'

export interface NotificationItem {
  id: string
  kind: string
  level: string
  title: string
  body: string
  project_id: string
  session_id: string
  run_id: string
  card_id: string
  source: string
  source_id: string
  read: boolean
  read_at: number | null
  created_at: number
}

export interface NotificationListResponse {
  items: NotificationItem[]
  total: number
  unread: number
  limit: number
  offset: number
}

export interface ReadAllResponse {
  updated: number
  unread: number
}

export function listNotifications(
  options: {
    sessionId?: string
    unreadOnly?: boolean
    limit?: number
    offset?: number
    signal?: AbortSignal
  } = {}
): Promise<NotificationListResponse> {
  const params = new URLSearchParams()
  if (options.sessionId !== undefined && options.sessionId.length > 0) {
    params.set('session_id', options.sessionId)
  }
  if (options.unreadOnly !== undefined) {
    params.set('unread_only', options.unreadOnly ? 'true' : 'false')
  }
  if (options.limit !== undefined) {
    params.set('limit', String(options.limit))
  }
  if (options.offset !== undefined) {
    params.set('offset', String(options.offset))
  }
  const query = params.toString()
  return getJson<NotificationListResponse>(
    `/notifications${query ? `?${query}` : ''}`,
    options.signal
  )
}

export function markNotificationRead(
  notificationId: string,
  signal?: AbortSignal
): Promise<NotificationItem> {
  return postJson<NotificationItem>(
    `/notifications/${encodeURIComponent(notificationId)}/read`,
    {},
    signal
  )
}

export function markAllNotificationsRead(
  sessionId?: string,
  signal?: AbortSignal
): Promise<ReadAllResponse> {
  const params = new URLSearchParams()
  if (sessionId !== undefined && sessionId.length > 0) {
    params.set('session_id', sessionId)
  }
  const query = params.toString()
  return postJson<ReadAllResponse>(
    `/notifications/read-all${query ? `?${query}` : ''}`,
    {},
    signal
  )
}
