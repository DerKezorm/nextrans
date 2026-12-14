/** "Wer hat abgeholt …" on the server (`GET /api/drawers/{id}/entries/{entry}/pickups`, TRANS-9 AC-1). */
import { api } from '../api/client'
import type { Person } from '../drawers/api'

/** One pickup: an account (null: deleted since) or a guest visit, when, and whether it came in a ZIP. */
export type PickupRow = { who: Person | null; guest: boolean; at: string; zip: boolean }

export const pickupsApi = {
  of: (drawerId: number, entryId: number) => api<{ pickups: PickupRow[] }>(`/api/drawers/${drawerId}/entries/${entryId}/pickups`),
}
