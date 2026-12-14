/**
 * TRANS-8 on the page: "Neu" beside what somebody else put in (a folder carries it while a file in it is new), the bar
 * "<n> neue Dateien von … seit deinem letzten Besuch." with "Alle als gesehen markieren" over the list, and the stream
 * that brings what others did without a reload (AC-9).
 */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { drawersApi, type DrawerDetail, type EntryRow, type Person } from '../drawers/api'
import { refreshAfterChange, refreshEverything } from '../drawers/store'
import { mailboxName } from '../drawers/who'

/** Per list of entries: the folders that hold a new file, at any depth. */
const freshFolders = new WeakMap<EntryRow[], Set<number>>()

function foldersWithNews(entries: EntryRow[]): Set<number> {
  let found = freshFolders.get(entries)
  if (found) return found
  found = new Set<number>()
  const parents = new Map(entries.map((entry) => [entry.id, entry.parent_id]))
  for (const entry of entries) {
    if (entry.kind !== 'file' || !entry.new) continue
    let parent = entry.parent_id
    while (parent !== null && parent !== undefined && !found.has(parent)) {
      found.add(parent)
      parent = parents.get(parent) ?? null
    }
  }
  freshFolders.set(entries, found)
  return found
}

function isNew(entry: EntryRow, drawer: DrawerDetail): boolean {
  return entry.kind === 'file' ? Boolean(entry.new) : foldersWithNews(drawer.entries).has(entry.id)
}

/** "Neu" beside a name, in the list, on the tiles and on the phone (AC-1). */
export function NewMark({ entry, drawer }: { entry: EntryRow; drawer: DrawerDetail }) {
  const { t } = useTranslation()
  if (!isNew(entry, drawer)) return null
  return (
    <span className="rounded-full bg-accent-wash px-1.5 py-px text-[11px] font-semibold text-accent-400" data-testid="entry-new">
      {t('news.mark')}
    </span>
  )
}

/** "Ben", "Carla und Ben", "3 Personen"; a deleted account by that name. */
function useWho(people: (Person | null)[]): string {
  const { t } = useTranslation()
  const names = people.map((person) => (person === null ? t('news.goneAccount') : person.mailbox ? mailboxName(person.name, t) : person.name))
  if (names.length >= 3) return t('news.people', { count: names.length })
  if (names.length === 2) return t('news.two', { first: names[0], second: names[1] })
  return names[0] ?? ''
}

/** The bar over the list, for the owner and the people it is shared with alike (AC-6). */
export function NewBand({ drawer }: { drawer: DrawerDetail }) {
  const { t } = useTranslation()
  const who = useWho(drawer.new_by ?? [])
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const count = drawer.new ?? 0
  if (count === 0) return null
  const allSeen = () => {
    setBusy(true)
    setFailed(false)
    drawersApi
      .seen(drawer.id)
      .then(() => refreshAfterChange(drawer.id))
      .catch(() => setFailed(true))
      .finally(() => setBusy(false))
  }
  return (
    <div
      className="mx-4 mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-[10px] border border-accent-500/40 bg-accent-wash px-3.5 py-2.5 text-sm md:mx-6"
      data-testid="new-band"
      role="status"
    >
      <span className="min-w-[14rem] flex-1 text-mist-100" data-testid="new-band-text">
        {t('news.band', { count, who })}
      </span>
      {failed && (
        <span className="text-xs text-bad-500" role="alert">
          {t('errors.network')}
        </span>
      )}
      <button type="button" className="shrink-0 text-sm font-semibold text-accent-400 hover:underline disabled:opacity-55" onClick={allSeen} disabled={busy} data-testid="new-band-seen">
        {t('news.allSeen')}
      </button>
    </div>
  )
}

/**
 * Changes from others show at once (AC-9): the page listens to `/api/live` and asks again when it hears "changed", as
 * nextime does. While that stream is down (a proxy that cuts it, a browser without it), the page asks every few
 * seconds instead, and once more when it comes back to the front.
 */
export function LiveRefresh({ every = 15_000 }: { every?: number }) {
  useEffect(() => {
    let timer: number | null = null
    const ask = () => void refreshEverything()
    const poll = () => {
      if (timer === null) timer = window.setInterval(() => document.visibilityState === 'visible' && ask(), every)
    }
    const stopPolling = () => {
      if (timer !== null) window.clearInterval(timer)
      timer = null
    }
    let source: EventSource | null = null
    if (typeof EventSource === 'undefined') poll()
    else {
      source = new EventSource('/api/live')
      source.addEventListener('changed', ask)
      source.onopen = () => {
        stopPolling()
        // What changed while the stream was down.
        ask()
      }
      source.onerror = () => poll()
    }
    return () => {
      source?.close()
      stopPolling()
    }
  }, [every])
  return null
}
