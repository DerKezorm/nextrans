import { useSyncExternalStore } from 'react'

/** The width below which the page is laid out for a phone (Tailwind's `md`, where the sidebar goes behind a button). */
const PHONE = '(max-width: 767px)'

function query(): MediaQueryList | null {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia(PHONE) : null
}

/** True while the window is as narrow as a phone; follows the window as it changes. */
export function usePhone(): boolean {
  return useSyncExternalStore(
    (listener) => {
      const found = query()
      found?.addEventListener('change', listener)
      return () => found?.removeEventListener('change', listener)
    },
    () => query()?.matches ?? false,
  )
}
