/**
 * The link for guests on the server (`backend/app/routers/guest_links.py`): the owner's part of the share dialog
 * (TRANS-10 AC-1, AC-13) and the guest's page (AC-2 to AC-4). A visit is one tab: its key stays in the tab's
 * `sessionStorage` (reloading keeps the visit, a new tab starts another, EC-18) and goes to the server in the header
 * `X-Nextrans-Guest`, never in an address. What the browser fetches by itself (a download, a picture, a video) carries
 * the visit's ticket instead, which the server hands out with the page and before every download.
 */
import { api } from '../api/client'
import type { Person } from '../drawers/api'
import type { Described } from '../preview/api'

/** `until`: its own time in a drawer that stays (TRANS-14 AC-15); null or absent: as long as the drawer. */
export type OwnLink = { url: string | null; readable: boolean; password: boolean; limit: number | null; picked: number; used_up: boolean; until?: string | null }
export type LinkView = { allowed: boolean; https: boolean; link: OwnLink | null }
export type LinkState = { limit: number | null; picked: number; used_up: boolean; allowed: boolean }

export const linkApi = {
  get: (drawerId: number) => api<LinkView>(`/api/drawers/${drawerId}/guest-link`),
  make: (drawerId: number) => api<LinkView>(`/api/drawers/${drawerId}/guest-link`, { method: 'POST' }),
  change: (drawerId: number, values: { password?: string | null; limit?: number | null }) =>
    api<LinkView>(`/api/drawers/${drawerId}/guest-link`, { method: 'PATCH', body: values }),
  revoke: (drawerId: number) => api<void>(`/api/drawers/${drawerId}/guest-link`, { method: 'DELETE' }),
  /** "Verlängern" in a drawer that stays (TRANS-14 AC-15): `days` from now. */
  extend: (drawerId: number, days: number) => api<LinkView>(`/api/drawers/${drawerId}/guest-link/extend`, { method: 'POST', body: { days } }),
}

export type GuestEntry = { id: number; parent_id: number | null; kind: 'file' | 'folder'; name: string; size: number; created_at: string; missing: boolean; stamp?: string }
export type GuestPage = {
  key: string
  /** The visit's ticket for the addresses of downloads and pictures (`?t=`), good for half a day. */
  ticket: string
  name: string
  owner: Person | null
  expires_at: string
  limit: number | null
  picked: number
  counted: boolean
  entries: GuestEntry[]
}

const enc = encodeURIComponent

/** The visit named in the header (`GUEST_HEADER`), never in the address. */
const as = (key: string) => ({ headers: { [GUEST_HEADER]: key } })

export const guestApi = {
  visit: (token: string, key: string, password?: string) =>
    api<GuestPage>(`/api/g/${enc(token)}/visit`, { method: 'POST', body: password === undefined ? { key } : { key, password } }),
  page: (token: string, key: string) => api<Omit<GuestPage, 'key'>>(`/api/g/${enc(token)}`, as(key)),
  describe: (token: string, key: string, entryId: number) => api<Described>(`/api/g/${enc(token)}/previews/${entryId}`, as(key)),
  /** Whether a download may start now (409 `guest_busy`, 410 `guest_used_up`), with a fresh ticket for it. */
  ready: (token: string, key: string) => api<{ ticket: string }>(`/api/g/${enc(token)}/ready`, as(key)),
  text: (token: string, key: string, entryId: number) => api<{ text: string; cut: boolean }>(`/api/g/${enc(token)}/previews/${entryId}/text`, as(key)),
}

export function guestFileUrl(token: string, ticket: string, entryId: number): string {
  return `/api/g/${enc(token)}/files/${entryId}?t=${enc(ticket)}`
}

export function guestZipUrl(token: string, ticket: string, folderId: number | null): string {
  return `/api/g/${enc(token)}/zip?t=${enc(ticket)}${folderId === null ? '' : `&folder=${folderId}`}`
}

export function guestThumbUrl(token: string, ticket: string, entry: { id: number; stamp?: string }): string {
  return `/api/g/${enc(token)}/previews/${entry.id}/thumb?t=${enc(ticket)}&s=${enc(entry.stamp ?? '')}`
}

/** The tab's key of the visit of a link (EC-18); "" when this tab has none yet. */
export function visitKey(token: string): string {
  try {
    return sessionStorage.getItem(`nextrans.visit.${token}`) ?? ''
  } catch {
    return ''
  }
}

export function keepVisitKey(token: string, key: string): void {
  try {
    sessionStorage.setItem(`nextrans.visit.${token}`, key)
  } catch {
    // Private mode: the visit lasts as long as the page is open.
  }
}

// ---- The mailbox (TRANS-11) ------------------------------------------------------------------------------------------

/** `until`: its own time in a drawer that stays (TRANS-14 AC-16); null or absent: as long as the drawer. */
export type OwnBox = { url: string | null; readable: boolean; limit: number; used: number; password: boolean; until?: string | null }
export type BoxView = { allowed: boolean; https: boolean; suggest: number; box: OwnBox | null }

export const boxApi = {
  get: (drawerId: number) => api<BoxView>(`/api/drawers/${drawerId}/mailbox`),
  make: (drawerId: number) => api<BoxView>(`/api/drawers/${drawerId}/mailbox`, { method: 'POST' }),
  change: (drawerId: number, values: { password?: string | null; limit?: number }) => api<BoxView>(`/api/drawers/${drawerId}/mailbox`, { method: 'PATCH', body: values }),
  close: (drawerId: number) => api<void>(`/api/drawers/${drawerId}/mailbox`, { method: 'DELETE' }),
  /** "Verlängern" in a drawer that stays (TRANS-14 AC-16): `days` from now. */
  extend: (drawerId: number, days: number) => api<BoxView>(`/api/drawers/${drawerId}/mailbox/extend`, { method: 'POST', body: { days } }),
}

/** A row of "VON DIR ABGELEGT" as the server keeps it: a file, or a folder with all its files. */
export type Dropped = { id: number; kind: 'file' | 'folder'; name: string; files: number; size: number }
export type DropPage = {
  key: string
  name: string
  owner: Person | null
  expires_at: string
  limit: number
  free: number
  largest_file: number
  mine: Dropped[]
}

/** The header that names the guest's browser to the server. */
export const GUEST_HEADER = 'X-Nextrans-Guest'

export const dropApi = {
  visit: (token: string, key: string, password?: string) =>
    api<DropPage>(`/api/b/${enc(token)}/visit`, { method: 'POST', body: password === undefined ? { key } : { key, password } }),
  page: (token: string, key: string) => api<Omit<DropPage, 'key'>>(`/api/b/${enc(token)}`, { headers: { [GUEST_HEADER]: key } }),
  folder: (token: string, key: string, parentId: number | null, name: string, guestName: string) =>
    api<{ id: number; name: string; parent_id: number | null }>(`/api/b/${enc(token)}/folders`, {
      method: 'POST',
      headers: { [GUEST_HEADER]: key },
      body: { parent_id: parentId, name, guest_name: guestName },
    }),
  remove: (token: string, key: string, entryId: number) => api<void>(`/api/b/${enc(token)}/entries/${entryId}`, { method: 'DELETE', headers: { [GUEST_HEADER]: key } }),
}

export function dropUploadsUrl(token: string): string {
  return `/api/b/${enc(token)}/uploads`
}

/** The browser's key at a mailbox (EC-4): kept across reloads and tabs of this browser, never shared beyond it. */
export function boxKey(token: string): string {
  try {
    return localStorage.getItem(`nextrans.box.${token}`) ?? ''
  } catch {
    return ''
  }
}

export function keepBoxKey(token: string, key: string): void {
  try {
    localStorage.setItem(`nextrans.box.${token}`, key)
  } catch {
    // Private mode: the browser is known as long as the page is open.
  }
}
