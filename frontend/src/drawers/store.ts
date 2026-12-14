/**
 * What the page keeps of the drawers, outside React's tree: the list of the sidebar and the drawers opened, each
 * loaded once and asked again after a change, when the tab comes back, and every half minute while it is in front (so
 * what others put in or deleted shows). Signing out forgets it all (`onAccountChange`).
 */
import { useEffect, useSyncExternalStore } from 'react'

import { ApiError } from '../api/client'
import { onAccountChange } from '../state/account'
import { drawersApi, type DrawerDetail, type ExpiredDrawer, type Listing } from './api'

type ListState = { listing: Listing | null; failed: boolean }
/** `expired`: the drawer ran out, and this account had it (TRANS-6 AC-7); `gone` without it: nobody says why. */
/** `lost`: the drawer was open here and went away since (the share taken back, deleted; TRANS-7 EC-1), by its name. */
type DetailState = { detail: DrawerDetail | null; gone: boolean; failed: boolean; expired?: ExpiredDrawer | null; lost?: string }

let list: ListState = { listing: null, failed: false }
const details = new Map<number, DetailState>()
const listeners = new Set<() => void>()
let listLoading: Promise<void> | null = null
const detailLoading = new Map<number, Promise<void>>()

function changed(): void {
  for (const listener of [...listeners]) listener()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Asks the server for the list again (after making, renaming, deleting a drawer, or a file put in). */
export function refreshDrawers(): Promise<void> {
  if (listLoading) return listLoading
  listLoading = drawersApi
    .list()
    .then((listing) => {
      list = { listing, failed: false }
    })
    .catch(() => {
      list = { ...list, failed: list.listing === null }
    })
    .finally(() => {
      listLoading = null
      changed()
    })
  return listLoading
}

/** Asks the server for one drawer again; a drawer nobody reaches any more is "gone", one that ran out "expired". */
export function refreshDrawer(id: number): Promise<void> {
  const running = detailLoading.get(id)
  if (running) return running
  const loading = drawersApi
    .get(id)
    .then((detail) => {
      details.set(id, { detail, gone: false, failed: false })
    })
    .catch((error) => {
      const before = details.get(id)
      if (error instanceof ApiError && error.status === 410 && error.values.expired) {
        details.set(id, { detail: null, gone: true, failed: false, expired: error.values.expired as ExpiredDrawer })
        dropFromList(id)
      } else if (error instanceof ApiError && error.status === 404) {
        details.set(id, { detail: null, gone: true, failed: false, lost: before?.detail?.name ?? before?.lost })
        dropFromList(id)
      }
      else details.set(id, { detail: before?.detail ?? null, gone: false, failed: !before?.detail })
    })
    .finally(() => {
      detailLoading.delete(id)
      changed()
    })
  detailLoading.set(id, loading)
  return loading
}

/** After a change of a drawer's contents: the drawer and the sidebar's numbers. */
export function refreshAfterChange(id: number): Promise<unknown> {
  return Promise.all([refreshDrawer(id), refreshDrawers()])
}

/** Something changed somewhere (another person, another window; TRANS-8 AC-9): the list and every drawer open. */
export function refreshEverything(): Promise<unknown> {
  const open = [...details.entries()].filter(([, state]) => state.detail !== null).map(([id]) => refreshDrawer(id))
  return Promise.all([refreshDrawers(), ...open])
}

/** The answer of a change, before the next refresh: shown at once. */
export function keepDetail(detail: DrawerDetail): void {
  details.set(detail.id, { detail, gone: false, failed: false })
  changed()
}

/** A drawer just deleted: gone from the list at once. */
export function forgetDrawer(id: number): void {
  details.delete(id)
  dropFromList(id)
  changed()
}

function dropFromList(id: number): void {
  if (list.listing) {
    list = { ...list, listing: { ...list.listing, own: list.listing.own.filter((row) => row.id !== id), shared: list.listing.shared.filter((row) => row.id !== id) } }
  }
}

const REFRESH_MS = 30_000

/** Keeps `refresh` running while the tab is in front, and once more when it comes back. */
function useRefreshing(refresh: () => void, enabled = true): void {
  useEffect(() => {
    if (!enabled) return
    refresh()
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') refresh()
    }, REFRESH_MS)
    const back = () => {
      if (document.visibilityState === 'visible') refresh()
    }
    document.addEventListener('visibilitychange', back)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', back)
    }
  }, [refresh, enabled])
}

const readList = () => list

export function useDrawers(): ListState {
  const state = useSyncExternalStore(subscribe, readList)
  useRefreshing(refreshList)
  return state
}

function refreshList(): void {
  void refreshDrawers()
}

const EMPTY: DetailState = { detail: null, gone: false, failed: false }

export function useDrawer(id: number): DetailState {
  const state = useSyncExternalStore(subscribe, () => details.get(id) ?? EMPTY)
  useRefreshing(useRefreshOf(id), Number.isFinite(id))
  return state
}

const refreshers = new Map<number, () => void>()

function useRefreshOf(id: number): () => void {
  let found = refreshers.get(id)
  if (!found) {
    found = () => void refreshDrawer(id)
    refreshers.set(id, found)
  }
  return found
}

let now = 0
const clock = new Set<() => void>()
let ticking: number | null = null

/** The time now, a new value every 30 seconds: remaining times count down without a reload. */
export function useNow(): number {
  return useSyncExternalStore(
    (listener) => {
      clock.add(listener)
      if (ticking === null) {
        ticking = window.setInterval(() => {
          now = Date.now()
          for (const each of [...clock]) each()
        }, REFRESH_MS)
      }
      return () => {
        clock.delete(listener)
        if (clock.size === 0 && ticking !== null) {
          window.clearInterval(ticking)
          ticking = null
        }
      }
    },
    () => {
      // Nobody watching yet: the time of now, not of the last time somebody looked.
      if (clock.size === 0 || now === 0) {
        const fresh = Date.now()
        if (Math.abs(fresh - now) >= REFRESH_MS) now = fresh
      }
      return now
    },
  )
}

onAccountChange(() => {
  list = { listing: null, failed: false }
  details.clear()
  changed()
})
