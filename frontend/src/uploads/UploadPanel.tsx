/**
 * The window "Ablegen" at the bottom right (drawing I-Hineinlegen, TRANS-3 AC-3, AC-4, AC-5, EC-13): "Ablegen ·
 * 2 von 5 fertig" with the time left, then per file or folder its name and size (or its number of files), the
 * progress or "fertig", "Abbrechen" while on its way, "Ausblenden" once refused or ended. It stays over every page of
 * the app, also when another one opens (EC-11).
 */
import { ChevronDown, ChevronUp, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { bytes, number } from '../lib/format'
import { active, cancel, clearFinished, dismiss, secondsLeft, useUploads, type Item } from './manager'

function leftText(seconds: number, t: (key: string, values?: Record<string, unknown>) => string): string {
  if (seconds < 60) return t('uploads.left.seconds', { count: seconds })
  if (seconds < 3600) return t('uploads.left.minutes', { count: Math.round(seconds / 60) })
  return t('uploads.left.hours', { count: Math.round(seconds / 3600) })
}

function Row({ item }: { item: Item }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const label = item.kind === 'folder' ? t('uploads.folder', { name: item.name, count: item.files }) : `${item.name} · ${bytes(item.size, lang)}`
  const part = item.size > 0 ? item.sent / item.size : 0
  let state: string
  let tone = 'text-mist-400'
  if (item.state === 'done') {
    state = t('uploads.done')
    tone = 'text-ok-500'
  } else if (item.state === 'paused') {
    state = t('uploads.paused')
    tone = 'text-warn-500'
  } else if (item.state === 'refused' || item.state === 'failed') {
    state = item.reason ?? ''
    tone = 'text-bad-500'
  } else if (item.state === 'running') {
    state = `${number(Math.floor(part * 100), lang)} %`
  } else {
    state = t('uploads.waiting')
  }
  const going = active(item)
  return (
    <li className="flex flex-col gap-1 px-4 py-2.5" data-testid="upload-row" data-state={item.state}>
      <div className="flex min-w-0 items-center gap-3">
        <span className="min-w-0 flex-1 truncate text-sm text-mist-100" title={label} data-testid="upload-name">
          {label}
        </span>
        {(going || item.state === 'refused' || item.state === 'failed') && (
          <button
            type="button"
            className="shrink-0 text-xs font-medium text-accent-400 hover:underline"
            onClick={() => (going ? cancel(item.id) : dismiss(item.id))}
            data-testid={going ? 'upload-cancel' : 'upload-dismiss'}
          >
            {going ? t('uploads.cancel') : t('uploads.dismiss')}
          </button>
        )}
      </div>
      <span className={'text-xs ' + tone} data-testid="upload-state">
        {state}
      </span>
      {(item.state === 'running' || item.state === 'paused') && (
        <span className="h-1 overflow-hidden rounded-full bg-ink-700" aria-hidden>
          <span className={'block h-full rounded-full ' + (item.state === 'paused' ? 'bg-warn-500' : 'bg-accent-500')} style={{ width: `${Math.round(part * 100)}%` }} />
        </span>
      )}
    </li>
  )
}

export function UploadPanel() {
  const { t } = useTranslation()
  const list = useUploads()
  const [folded, setFolded] = useState(false)
  const going = list.some(active)
  if (list.length === 0) return null
  const done = list.filter((item) => item.state === 'done').length
  const seconds = secondsLeft(list)
  return (
    <section
      className="fixed right-3 bottom-3 z-40 flex max-h-[60vh] w-[380px] max-w-[calc(100vw-1.5rem)] flex-col overflow-hidden rounded-[14px] border border-ink-700 bg-ink-850 shadow-2xl shadow-black/40"
      aria-label={t('uploads.title')}
      data-testid="upload-panel"
    >
      <header className="flex items-center gap-2 border-b border-ink-700 px-4 py-2.5">
        <div className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-sm font-semibold text-mist-100" data-testid="upload-count">
            {t('uploads.count', { done, total: list.length })}
          </span>
          {going && seconds !== null && (
            <span className="text-xs text-mist-400" data-testid="upload-left">
              {leftText(seconds, t)}
            </span>
          )}
        </div>
        <button type="button" className="rounded-full p-1.5 text-mist-400 hover:bg-ink-800" aria-label={folded ? t('uploads.unfold') : t('uploads.fold')} onClick={() => setFolded(!folded)}>
          {folded ? <ChevronUp className="h-4 w-4" aria-hidden /> : <ChevronDown className="h-4 w-4" aria-hidden />}
        </button>
        {!going && (
          <button type="button" className="rounded-full p-1.5 text-mist-400 hover:bg-ink-800" aria-label={t('common.close')} onClick={clearFinished} data-testid="upload-close">
            <X className="h-4 w-4" aria-hidden />
          </button>
        )}
      </header>
      {!folded && (
        <ul className="nn-scroll m-0 list-none divide-y divide-ink-700/60 overflow-y-auto p-0">
          {list.map((item) => (
            <Row key={item.id} item={item} />
          ))}
        </ul>
      )}
    </section>
  )
}
