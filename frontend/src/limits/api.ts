/**
 * The server's own settings of nextrans (`backend/app/routers/limits.py`) and what an account sees of its own room and
 * hints (`backend/app/routers/me.py`).
 */
import { api } from '../api/client'

export type Disk = { total: number; used: number; free: number; nextrans: number; percent: number; nearly_full: boolean }

export type GuestCheck = { url: string; ok: boolean; at: string }

export type ServerLimits = {
  largest_file_gb: number
  /** null: no limit. */
  room_per_account_gb: number | null
  mailbox_suggest_gb: number
  longest_days: number
  guest_links: boolean
  guest_url: string
  guest_check: GuestCheck | null
  disk: Disk
}

/** The fields as typed: the server checks them (whole numbers above 0, only the room may be empty). */
export type LimitsChange = {
  largest_file_gb?: string
  room_per_account_gb?: string
  mailbox_suggest_gb?: string
  longest_days?: string
  guest_links?: boolean
  guest_url?: string
}

export type RoomDrawer = { id: number; name: string; expires_at: string | null; content_days?: number | null; bytes: number }
export type Room = { used: number; room: number | null; drawers: RoomDrawer[] }

export const NOTICE_KEYS = ['new_files', 'expiring', 'picked_up', 'mailbox', 'shared'] as const
export type NoticeKey = (typeof NOTICE_KEYS)[number]
export type Notices = Record<NoticeKey, boolean>

export const limitsApi = {
  get: () => api<ServerLimits>('/api/server/limits'),
  save: (body: LimitsChange) => api<ServerLimits>('/api/server/limits', { method: 'PUT', body }),
  check: (url: string) => api<GuestCheck>('/api/server/limits/check', { method: 'POST', body: { url } }),
}

export const meApi = {
  room: () => api<Room>('/api/me/room'),
  notices: () => api<Notices>('/api/me/notices'),
  changeNotices: (body: Partial<Notices>) => api<Notices>('/api/me/notices', { method: 'PUT', body }),
  zone: (zone: string) => api<void>('/api/me/zone', { method: 'PUT', body: { zone } }),
}
