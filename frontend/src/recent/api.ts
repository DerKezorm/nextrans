/**
 * "Zuletzt abgelegt" on the server (`backend/app/routers/overview.py`, `GET /api/recent`): every file of every drawer
 * the account sees, the newest first, a page at a time.
 */
import { api } from '../api/client'
import type { Level, Person } from '../drawers/api'
import type { PreviewKind } from '../preview/api'

/** The drawer a file lies in, as the line names it. */
export type RecentDrawer = {
  id: number
  name: string
  color: string
  icon: string
  expires_at: string | null
  content_days: number | null
  level: Level
  owner: Person | null
}

export type RecentItem = {
  id: number
  name: string
  size: number
  created_at: string
  /** What the preview makes of the file, by its bytes. */
  kind: PreviewKind
  /** The small picture of a picture file; null for anything else and a missing file. */
  thumb: string | null
  stamp: string
  missing: boolean
  parent_id: number | null
  /** The folders it lies in, from the drawer down. */
  folder: { id: number; name: string }[]
  drawer: RecentDrawer
  /** null: a guest through the mailbox, or an account gone for good. */
  added_by: Person | null
  via_mailbox: boolean
  guest_name: string
  new: boolean
}

export type RecentPage = { items: RecentItem[]; next: string | null }

/** Files per page; the server takes up to 200. */
export const PAGE = 50

export const recentApi = {
  page: (cursor: string | null, limit = PAGE) => {
    const query = new URLSearchParams({ limit: String(limit) })
    if (cursor) query.set('cursor', cursor)
    return api<RecentPage>(`/api/recent?${query}`)
  },
}
