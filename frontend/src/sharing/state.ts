/**
 * Small states of sharing, outside React's tree: the drawer whose "Verlassen …" is being asked (AC-6), the drawer
 * whose dialog "Teilen" was opened from the sidebar's menu, and the notice after a drawer that was open went away for
 * this person (EC-1: the share taken back, the drawer deleted).
 */
import type { Drawer } from '../drawers/api'

type State = { leaving: Drawer | null; sharing: number | null; lost: string | null }

let state: State = { leaving: null, sharing: null, lost: null }
const listeners = new Set<() => void>()

function set(next: Partial<State>): void {
  state = { ...state, ...next }
  for (const listener of [...listeners]) listener()
}

export function watchSharing(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export const sharingState = (): State => state

export const askLeave = (drawer: Drawer | null): void => set({ leaving: drawer })

/** Opens the dialog "Teilen" of the drawer `id` over the page; null closes it. */
export const askShare = (id: number | null): void => set({ sharing: id })

/** The name of the drawer that went away, for the notice; null closes it. */
export const showLost = (name: string | null): void => set({ lost: name })
