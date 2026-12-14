/**
 * The drawers on the server (`backend/app/routers/drawers.py`, `downloads.py`): the list of the sidebar, one drawer
 * with everything in it, and the changes. Files come in through `uploads/` (tus) and go out through plain addresses
 * the browser downloads itself.
 */
import { api } from '../api/client'

/** `owner`, `edit` ("Bearbeiten") or `read` ("Lesen"): the words of the module teilen. */
export type Level = 'owner' | 'edit' | 'read'

export type Person = { id: number; name: string; avatar: string | null; gone: boolean; mailbox?: boolean }

/** A person a drawer is shared with, as its owner sees it. */
export type Access = { id: number; name: string; avatar: string | null; level: 'read' | 'edit' }

export type Limits = {
  /** "Längste Dauer" in days. */
  longest_days: number
  /** "Größte Datei" in bytes. */
  largest_file: number
  /** "Platz je Konto" in bytes; null: no limit. */
  room: number | null
  /** "Links für Gäste und Briefkästen erlauben" (TRANS-12 AC-9). */
  guest_links?: boolean
  /** "Briefkasten, Vorschlag" in bytes (TRANS-12 AC-11). */
  mailbox_suggest?: number
}

export type Drawer = {
  id: number
  name: string
  color: string
  icon: string
  created_at: string
  /** When the whole drawer runs out; null for a drawer that stays (TRANS-14). */
  expires_at: string | null
  /** A drawer that stays: each file goes this many days after it was put in (TRANS-14); null or absent otherwise. */
  content_days?: number | null
  level: Level
  owner: Person | null
  files: number
  bytes: number
  /** From when the band "Läuft morgen ab" shows (TRANS-6 AC-1, AC-6); null for a drawer given a day or less (EC-1). */
  notice_at?: string | null
  /** Files new for the one asking (TRANS-8 AC-1): the number beside a shared drawer in the sidebar. */
  new?: number
}

export type EntryRow = {
  id: number
  parent_id: number | null
  kind: 'folder' | 'file'
  name: string
  size: number
  created_at: string
  /** null: the account that put it in is gone for good ("von gelöschtem Konto"). */
  added_by: Person | null
  /** The file is not on this server (a backup brought the row, not the file): "Datei fehlt". */
  missing: boolean
  /** A mark of the file's bytes for the addresses of its pictures: a picture the browser keeps never shows for another
   * file (TRANS-5). */
  stamp?: string
  /** Dropped by a guest through the mailbox, with the name the guest gave ("" for none; TRANS-11 AC-5). */
  via_mailbox?: boolean
  guest_name?: string
  /** New for the one asking: somebody else put it in, and it was not downloaded yet (TRANS-8 AC-1, AC-2). */
  new?: boolean
  /** Who picked it up (TRANS-9 AC-5, AC-6), for the owner and "Bearbeiten" only: the accounts, the last first (null: a
   * deleted account), how many guest visits, and whether a folder came as a ZIP. */
  picked?: Picked
}

export type Picked = { people: (Person | null)[]; guests: number; zip: boolean }

export type DrawerDetail = Drawer & {
  entries: EntryRow[]
  limits: Limits
  /** The owner's room in use; null for the people it is shared with (they never learn it, TRANS-7). */
  room_used: number | null
  /** The names of the people it is shared with, for its owner only (the dialog "Verlängern", TRANS-6 AC-2). */
  people?: string[]
  /** Who it is shared with and with which level, for its owner only (the head, TRANS-7 AC-8, AC-9). */
  access?: Access[]
  /** It has a link for guests (TRANS-10). */
  guest_link?: boolean
  /** The link's state for the head, its owner only: "Link für Gäste aktiv · 1 von 3 Abholungen" (TRANS-10 AC-9). */
  guest_link_state?: { limit: number | null; picked: number; used_up: boolean; allowed: boolean } | null
  /** The mailbox's state for its owner (TRANS-11), null without one. */
  mailbox_state?: { limit: number; used: number; allowed: boolean } | null
  /** Who put the new files in, in the order they came; null: a deleted account (the bar, TRANS-8 AC-6). */
  new_by?: (Person | null)[]
}

/** What the page "abgelaufen" learns of a drawer that ran out (TRANS-6 AC-7): only who had it hears of it. */
export type ExpiredDrawer = {
  id: number
  name: string
  expired_at: string
  entries: number
  bytes: number
  /** The others it was shared with, by name (the one looking left out). */
  people: string[]
  guest_link: boolean
  own: boolean
}

export type Listing = { own: Drawer[]; shared: Drawer[]; limits: Limits }

export const drawersApi = {
  list: () => api<Listing>('/api/drawers'),
  get: (id: number) => api<DrawerDetail>(`/api/drawers/${id}`),
  create: (body: { name: string; expires_at?: string; content_days?: number; color: string; icon: string; key: string }) =>
    api<DrawerDetail>('/api/drawers', { method: 'POST', body }),
  change: (id: number, body: { name?: string; color?: string; icon?: string }) =>
    api<DrawerDetail>(`/api/drawers/${id}`, { method: 'PATCH', body }),
  remove: (id: number) => api<void>(`/api/drawers/${id}`, { method: 'DELETE' }),
  /** A new moment from now on, as the dialog "Verlängern" names it (TRANS-6 AC-2); the owner only. */
  extend: (id: number, expiresAt: string) => api<DrawerDetail>(`/api/drawers/${id}/extend`, { method: 'POST', body: { expires_at: expiresAt } }),
  /** The dialog "Ablauf" (TRANS-14 AC-9): runs out as a whole at `expires_at`, or stays with `content_days`; `confirm`
   * the number of files the owner agreed to see go at once (AC-13). The owner only. */
  setExpiry: (id: number, body: { expires_at?: string; content_days?: number; confirm?: number }) =>
    api<DrawerDetail>(`/api/drawers/${id}/expiry`, { method: 'POST', body }),
  newFolder: (id: number, parentId: number | null, name: string) =>
    api<{ id: number; name: string; parent_id: number | null }>(`/api/drawers/${id}/folders`, { method: 'POST', body: { parent_id: parentId, name } }),
  rename: (id: number, entryId: number, name: string) =>
    api<{ id: number; name: string }>(`/api/drawers/${id}/entries/${entryId}`, { method: 'PATCH', body: { name } }),
  move: (id: number, ids: number[], targetId: number | null) =>
    api<{ moved: number }>(`/api/drawers/${id}/entries/move`, { method: 'POST', body: { ids, target_id: targetId } }),
  removeEntries: (id: number, ids: number[]) =>
    api<{ deleted: number }>(`/api/drawers/${id}/entries/delete`, { method: 'POST', body: { ids } }),
  /** Every new file of the drawer seen, for the one asking ("Alle als gesehen markieren", TRANS-8 AC-6). */
  seen: (id: number) => api<void>(`/api/drawers/${id}/seen`, { method: 'POST' }),
  /** A choice as one ZIP: the server hands out a short-lived address to download it from. */
  zipChoice: (id: number, ids: number[]) => api<{ url: string }>(`/api/drawers/${id}/zip`, { method: 'POST', body: { ids } }),
}

/** Where the browser downloads a file, unchanged. */
export function fileUrl(entryId: number): string {
  return `/api/downloads/entries/${entryId}`
}

/** Where the browser downloads the drawer, or one of its folders, as a ZIP. */
export function zipUrl(drawerId: number, folderId?: number | null): string {
  return `/api/downloads/drawers/${drawerId}/zip${folderId ? `?folder=${folderId}` : ''}`
}

/** Starts a download in the browser itself (its own progress, its own pause), without leaving the page. */
export function download(url: string): void {
  const link = document.createElement('a')
  link.href = url
  link.download = ''
  link.rel = 'noopener'
  document.body.append(link)
  link.click()
  link.remove()
}
