/**
 * Which preview is open, outside React's tree: the list opens it (`ENTRY_OPEN`), the shell shows it over every page
 * (`PreviewHost`). Leaving the drawer or signing out closes it.
 */
import type { Opening } from '../drawers/slots'

let open: Opening | null = null
const listeners = new Set<() => void>()

function changed(): void {
  for (const listener of [...listeners]) listener()
}

export function watchPreview(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function currentPreview(): Opening | null {
  return open
}

export function openPreview(opening: Opening): void {
  open = opening
  changed()
}

export function closePreview(): void {
  if (open === null) return
  open = null
  changed()
}
