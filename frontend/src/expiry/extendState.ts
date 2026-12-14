/** Which drawer's dialog "Verlängern" is open: the drawer's "…" menu, the band and a mail's link open it. */
let open: number | null = null
const listeners = new Set<() => void>()

function tell(): void {
  for (const listener of [...listeners]) listener()
}

export function openExtend(drawerId: number): void {
  open = drawerId
  tell()
}

export function closeExtend(): void {
  open = null
  tell()
}

export function extendOpen(): number | null {
  return open
}

export function watchExtend(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
