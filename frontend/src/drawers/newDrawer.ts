/** Whether the dialog "Neue Schublade" is open: the sidebar and the empty start open it (`ACTIONS.newDrawer`). */
let newOpen = false
const newListeners = new Set<() => void>()

function tell(): void {
  for (const listener of [...newListeners]) listener()
}

/** Opens the dialog "Neue Schublade". */
export function openNewDrawer(): void {
  newOpen = true
  tell()
}

export function closeNewDrawer(): void {
  newOpen = false
  tell()
}

export function newDrawerOpen(): boolean {
  return newOpen
}

export function watchNewDrawer(listener: () => void): () => void {
  newListeners.add(listener)
  return () => newListeners.delete(listener)
}
