import type { DrawerDetail } from '../drawers/api'
import { bytes } from '../lib/format'
import type { Target } from './manager'

/** Where things put into the open folder go, with the limits the page knows of the drawer. */
export function targetOf(drawer: DrawerDetail, folderId: number | null): Target {
  return { drawerId: drawer.id, folderId, limits: drawer.limits, roomUsed: drawer.room_used, own: drawer.level === 'owner' }
}

/** What the limits line under the drop area says (AC-8). */
export function limitsLine(drawer: DrawerDetail, t: (key: string, values?: Record<string, unknown>) => string, lang: string): string {
  const largest = t('uploads.drop.largest', { size: bytes(drawer.limits.largest_file, lang) })
  if (drawer.level !== 'owner') return largest
  const used = bytes(drawer.room_used ?? 0, lang)
  const mine =
    drawer.limits.room === null ? t('uploads.drop.roomFree', { used }) : t('uploads.drop.room', { used, room: bytes(drawer.limits.room, lang) })
  return `${largest} · ${mine}`
}

