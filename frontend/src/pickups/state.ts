/** Which entry "Wer hat abgeholt …" is open for, outside React's tree: the menu opens it, the shell shows it. */
import type { DrawerDetail, EntryRow } from '../drawers/api'

let asked: { drawer: DrawerDetail; entry: EntryRow } | null = null
const listeners = new Set<() => void>()

export function askWho(drawer: DrawerDetail, entry: EntryRow): void {
  asked = { drawer, entry }
  for (const listener of [...listeners]) listener()
}

export function closeWho(): void {
  asked = null
  for (const listener of [...listeners]) listener()
}

export function watchWho(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function currentWho(): { drawer: DrawerDetail; entry: EntryRow } | null {
  return asked
}
