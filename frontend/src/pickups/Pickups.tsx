/**
 * Who picked up what (drawing H-Schublade; TRANS-9), for the owner and "Bearbeiten" only (AC-7):
 *
 * - The column "ABGEHOLT": "✓ Nora · Gast über Link" or "noch niemand" (AC-5); a folder names who took it as a ZIP
 *   (AC-6); an account deleted since is "gelöschtes Konto" (EC-14). Long, it is cut, the whole text on hover (EC-9).
 * - On a phone the same, short, in the line under the name ("✓ Nora").
 * - "Wer hat abgeholt …" in the menu of an entry: every pickup with its time in this browser's zone (AC-1), guests by
 *   visit (AC-2).
 */
import { useEffect, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'

import type { DrawerDetail, EntryRow } from '../drawers/api'
import i18n from '../i18n'
import { dayTime } from '../lib/format'
import { Dialog } from '../vendor/nexui'
import { pickupsApi, type PickupRow } from './api'
import { closeWho, currentWho, watchWho } from './state'
import { nameOf, pickedText } from './text'

export function PickedCell({ entry }: { entry: EntryRow }) {
  const { t } = useTranslation()
  const text = pickedText(entry)
  return text ? (
    <span className="text-mist-200" title={text} data-testid="entry-picked">
      {text}
    </span>
  ) : (
    <span className="text-mist-500" data-testid="entry-picked" data-nobody>
      {t('pickups.nobody')}
    </span>
  )
}

// --- "Wer hat abgeholt …" ---------------------------------------------------------------------------------------------

export function PickupsHost() {
  const open = useSyncExternalStore(watchWho, currentWho)
  return open ? <PickupsDialog key={`${open.drawer.id}:${open.entry.id}`} drawer={open.drawer} entry={open.entry} /> : null
}

function PickupsDialog({ drawer, entry }: { drawer: DrawerDetail; entry: EntryRow }) {
  const { t } = useTranslation()
  const [rows, setRows] = useState<PickupRow[] | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let alive = true
    pickupsApi
      .of(drawer.id, entry.id)
      .then((found) => alive && setRows(found.pickups))
      .catch(() => alive && setFailed(true))
    return () => {
      alive = false
    }
  }, [drawer.id, entry.id])
  let body
  if (failed) body = <p className="m-0 text-sm text-mist-400">{t('pickups.failed')}</p>
  else if (rows === null) body = <p className="m-0 text-sm text-mist-500">{t('preview.loading')}</p>
  else if (rows.length === 0)
    body = (
      <p className="m-0 text-sm text-mist-400" data-testid="pickups-nobody">
        {t('pickups.nobody')}
      </p>
    )
  else
    body = (
      <ul className="m-0 flex list-none flex-col gap-0 p-0" data-testid="pickups-list">
        {rows.map((row, index) => {
          const who = row.guest ? t('pickups.guest') : nameOf(row.who)
          return (
            <li key={index} className="flex min-w-0 items-center justify-between gap-3 border-b border-ink-700/60 py-2 text-sm last:border-b-0" data-testid="pickups-row">
              <span className="min-w-0 truncate text-mist-100" title={who}>
                {who}
                {row.zip && <span className="ml-2 text-xs text-mist-500">{t('pickups.zip')}</span>}
              </span>
              <span className="shrink-0 text-xs text-mist-400">{dayTime(row.at, i18n.language)}</span>
            </li>
          )
        })}
      </ul>
    )
  return (
    <Dialog title={t('pickups.title', { name: entry.name })} onClose={closeWho} closeLabel={t('common.close')} testId="pickups">
      {body}
    </Dialog>
  )
}
