/**
 * The preview (drawings V-Bild, V-Andere; TRANS-5): a file large over the page.
 *
 * - On a dark ground: the head with name, size, who put it in (and when, for all but pictures) and where it stands in
 *   the list ("1 von 12 in Fotos"), "Herunterladen" and "×"; ‹ and › to the file before and after in the order of the
 *   list (AC-1, AC-8), at the first and last file grey (EC-12); below a strip of the files around it, the one shown
 *   marked, only a few drawn at a time however many there are (EC-8).
 * - A picture as it is, HEIC as the picture the server made of it (EC-2); video and music in the browser's player,
 *   which starts before the file is loaded (AC-2); a PDF drawn by pdf.js (AC-3); a text as text (AC-4, EC-3).
 * - Anything else, or what the browser cannot show (a codec it lacks, a broken file), gets "Keine Vorschau für diese
 *   Datei" with its kind and "Herunterladen" on the app's own ground, as V-Andere draws it (AC-5, EC-1, EC-4).
 * - The arrow keys leaf, Esc closes (EC-11). Names are text and cut, the whole name on hover (EC-7, EC-9). On a phone it
 *   fills the screen, the arrows lie on the picture (EC-10).
 *
 * Opening a file sees it (TRANS-8 AC-2); the preview is never a pickup (AC-7). A file deleted meanwhile says so
 * instead of showing (EC-6).
 *
 * Where the bytes come from is a `PreviewSource`: the app's addresses for an account, the link's for a guest (TRANS-10
 * AC-2), who sees nobody's name and marks nothing seen.
 */
import { ChevronLeft, ChevronRight, X } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '../api/client'
import { download, fileUrl, type EntryRow } from '../drawers/api'
import { kindOf } from '../drawers/entries'
import { refreshAfterChange, useNow } from '../drawers/store'
import { whenShort } from '../drawers/time'
import { mailboxBy } from '../drawers/who'
import { bytes } from '../lib/format'
import { usePhone } from '../lib/phone'
import { Button } from '../vendor/nexui'
import { mayHaveThumb, previewApi, thumbUrl, type Described } from './api'
import { closePreview, currentPreview, watchPreview } from './state'

const PdfPages = lazy(() => import('./PdfPages'))

/** Files of the strip on each side of the one shown. */
const AROUND = 7
const AROUND_PHONE = 2

type Shown = { status: 'loading' } | { status: 'ready'; described: Described } | { status: 'gone' } | { status: 'failed' }

/** Where a preview's bytes come from, and what its head says. */
export type PreviewSource = {
  describe: (entryId: number) => Promise<Described>
  text: (entryId: number) => Promise<{ text: string; cut: boolean }>
  thumb: (entry: EntryRow) => string
  /** The address of the download ("Herunterladen"). */
  file: (entryId: number) => string
  /** Who put it in, for the head; null leaves it out. */
  who: (entry: EntryRow) => string | null
  /** The file was shown (TRANS-8 AC-2). */
  shown?: (entry: EntryRow) => void
}

export type ViewerProps = { files: EntryRow[]; entry: EntryRow; where: string; source: PreviewSource; onClose: () => void }

export function PreviewHost() {
  const { t } = useTranslation()
  const opening = useSyncExternalStore(watchPreview, currentPreview)
  if (!opening) return null
  const drawerId = opening.drawer.id
  const source: PreviewSource = {
    describe: previewApi.describe,
    text: previewApi.text,
    thumb: thumbUrl,
    file: fileUrl,
    who: (entry) => (entry.via_mailbox ? mailboxBy(entry.guest_name, t) : entry.added_by && !entry.added_by.gone ? entry.added_by.name : t('entries.goneAccount')),
    // Seen now (TRANS-8 AC-2): "Neu" goes from the list and the sidebar.
    shown: (entry) => {
      if (entry.new) void refreshAfterChange(drawerId)
    },
  }
  return <Viewer key={`${drawerId}:${opening.entry.id}`} files={opening.files} entry={opening.entry} where={opening.where} source={source} onClose={closePreview} />
}

function useShown(entry: EntryRow, source: PreviewSource): Shown {
  const [shown, setShown] = useState<{ id: number; state: Shown }>({ id: -1, state: { status: 'loading' } })
  const sourceRef = useRef(source)
  sourceRef.current = source
  useEffect(() => {
    let alive = true
    sourceRef.current
      .describe(entry.id)
      .then((described) => {
        if (!alive) return
        setShown({ id: entry.id, state: { status: 'ready', described } })
        sourceRef.current.shown?.(entry)
      })
      .catch((error: unknown) => {
        if (!alive) return
        const gone = error instanceof ApiError && (error.status === 404 || error.status === 410)
        setShown({ id: entry.id, state: { status: gone ? 'gone' : 'failed' } })
      })
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the entry's id names it; the source is the same one
  }, [entry.id])
  return shown.id === entry.id ? shown.state : { status: 'loading' }
}

export function Viewer({ files, entry: opened, where, source, onClose }: ViewerProps) {
  const { t, i18n } = useTranslation()
  const phone = usePhone()
  const now = useNow()
  const [index, setIndex] = useState(() => Math.max(0, files.findIndex((file) => file.id === opened.id)))
  const entry = files[index] ?? opened
  const shown = useShown(entry, source)
  const [broken, setBroken] = useState<number | null>(null)
  const panel = useRef<HTMLDivElement>(null)
  const first = index <= 0
  const last = index >= files.length - 1
  const go = useCallback(
    (step: number) => {
      setIndex((at) => Math.min(files.length - 1, Math.max(0, at + step)))
    },
    [files.length],
  )

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    panel.current?.focus()
    const key = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        onClose()
      } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault()
        event.stopPropagation()
        go(event.key === 'ArrowLeft' ? -1 : 1)
      }
    }
    window.addEventListener('keydown', key, true)
    return () => {
      window.removeEventListener('keydown', key, true)
      before?.focus?.()
    }
  }, [go, onClose])

  const onBroken = useCallback(() => setBroken(entry.id), [entry.id])
  const kind = shown.status === 'ready' && broken !== entry.id ? shown.described.kind : shown.status === 'loading' ? 'loading' : 'none'
  const plain = kind === 'none'
  const who = source.who(entry)
  const when = whenShort(new Date(entry.created_at), now, i18n.language, { today: t('entries.today'), yesterday: t('entries.yesterday') })
  const counter = where ? t('preview.of', { n: index + 1, count: files.length, where }) : t('preview.ofFound', { n: index + 1, count: files.length })
  const parts = [bytes(entry.size, i18n.language), ...(who === null ? [] : [who]), ...(kind === 'image' ? [] : [when]), counter]
  const save = () => download(source.file(entry.id))

  let body: ReactNode
  if (shown.status === 'gone') {
    body = (
      <p className="m-0 text-sm" data-testid="preview-gone">
        {t('preview.gone')}
      </p>
    )
  } else if (kind === 'loading') {
    body = <p className="m-0 text-sm text-[#9a9aa8]">{t('preview.loading')}</p>
  } else if (plain || shown.status !== 'ready') {
    body = <NoPreview entry={entry} onDownload={save} />
  } else {
    const { described } = shown
    if (described.kind === 'image') {
      body = <img key={entry.id} src={described.content} alt={entry.name} className="max-h-full max-w-full rounded-[8px] object-contain" onError={onBroken} data-testid="preview-image" />
    } else if (described.kind === 'video') {
      body = (
        <video
          key={entry.id}
          src={described.content}
          controls
          preload="metadata"
          playsInline
          className="max-h-full max-w-full rounded-[8px] bg-black"
          onError={onBroken}
          // A film whose picture the browser cannot decode (HEVC in Firefox) plays as a black box: no preview (EC-1).
          onLoadedMetadata={(event) => event.currentTarget.videoWidth === 0 && onBroken()}
          data-testid="preview-video"
        />
      )
    } else if (described.kind === 'audio') {
      body = (
        <div className="flex w-full max-w-md flex-col items-center gap-4 rounded-[12px] bg-[#16161d] p-6">
          <span className="text-sm font-semibold text-[#9a9aa8]">{kindOf(entry)}</span>
          <audio key={entry.id} src={described.content} controls preload="metadata" className="w-full" onError={onBroken} data-testid="preview-audio" />
        </div>
      )
    } else if (described.kind === 'pdf') {
      body = (
        <Suspense fallback={<p className="m-0 text-sm text-[#9a9aa8]">{t('preview.loading')}</p>}>
          <PdfPages key={entry.id} url={described.content} onBroken={onBroken} />
        </Suspense>
      )
    } else {
      body = <TextView key={entry.id} entryId={entry.id} load={source.text} onBroken={onBroken} />
    }
  }

  const arrow = (side: 'previous' | 'next') => {
    const off = side === 'previous' ? first : last
    const Icon = side === 'previous' ? ChevronLeft : ChevronRight
    return (
      <button
        type="button"
        className={
          'grid h-11 w-11 shrink-0 place-items-center rounded-full transition disabled:cursor-default disabled:opacity-30 ' +
          (plain ? 'bg-ink-800 text-mist-100 hover:bg-ink-700' : 'bg-[#16161d] text-[#f2f2f5] hover:bg-[#26262f]') +
          (phone ? ` absolute top-1/2 z-10 -translate-y-1/2 ${side === 'previous' ? 'left-2' : 'right-2'}` : '')
        }
        aria-label={t(side === 'previous' ? 'preview.previous' : 'preview.next')}
        disabled={off}
        onClick={() => go(side === 'previous' ? -1 : 1)}
        data-testid={`preview-${side}`}
      >
        <Icon className="h-5 w-5" aria-hidden />
      </button>
    )
  }

  return (
    <div
      ref={panel}
      role="dialog"
      aria-modal="true"
      aria-label={t('preview.dialog', { name: entry.name })}
      tabIndex={-1}
      className={'fixed inset-0 z-50 flex flex-col outline-none ' + (plain ? 'bg-ink-950 text-mist-100' : 'bg-[#0b0b0f] text-[#f2f2f5]')}
      data-testid="preview"
      data-kind={kind}
    >
      <div className={'flex h-[60px] shrink-0 items-center gap-3 border-b px-3 md:px-5 ' + (plain ? 'border-ink-700 bg-ink-900' : 'border-[#22222a]')}>
        <div className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-sm font-semibold" title={entry.name} data-testid="preview-name">
            {entry.name}
          </span>
          <span className={'truncate text-xs ' + (plain ? 'text-mist-500' : 'text-[#9a9aa8]')} data-testid="preview-line">
            {parts.join(' · ')}
          </span>
        </div>
        {!plain && (
          <button type="button" className="h-[38px] shrink-0 rounded-[9px] border border-[#66667a] bg-transparent px-3.5 text-[13.5px] text-[#f2f2f5] hover:bg-[#16161d]" onClick={save} data-testid="preview-download">
            {t('preview.download')}
          </button>
        )}
        <button
          type="button"
          className={'grid h-[38px] w-[38px] shrink-0 place-items-center rounded-[9px] ' + (plain ? 'text-mist-100 hover:bg-ink-800' : 'text-[#f2f2f5] hover:bg-[#16161d]')}
          aria-label={t('common.close')}
          onClick={onClose}
          data-testid="preview-close"
        >
          <X className="h-5 w-5" aria-hidden />
        </button>
      </div>
      <div className={'relative flex min-h-0 flex-1 items-center justify-center ' + (phone ? 'p-2' : 'gap-6 p-5')}>
        {arrow('previous')}
        <div className="flex h-full min-h-0 min-w-0 flex-1 items-center justify-center" data-testid="preview-body">
          {body}
        </div>
        {arrow('next')}
      </div>
      {files.length > 1 && <Strip files={files} index={index} onPick={setIndex} plain={plain} around={phone ? AROUND_PHONE : AROUND} thumb={source.thumb} />}
    </div>
  )
}

/** "Keine Vorschau für diese Datei": the kind, the sentence, "Herunterladen" (AC-5, V-Andere). */
function NoPreview({ entry, onDownload }: { entry: EntryRow; onDownload: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="flex w-full max-w-[380px] flex-col items-center gap-3 px-4 text-center" data-testid="preview-none">
      <div className="grid h-[88px] w-[72px] place-items-center rounded-[10px] border border-ink-700 bg-ink-850 text-[13px] font-bold text-mist-500" data-testid="preview-kind">
        {kindOf(entry) || '?'}
      </div>
      <div className="text-[17px] font-semibold text-mist-100">{t('preview.none')}</div>
      <p className="m-0 text-[13.5px] leading-[1.55] text-mist-500">{t('preview.noneText')}</p>
      <div className="mt-1">
        <Button kind="primary" icon="Download" onClick={onDownload} testId="preview-none-download">
          {t('preview.download')}
        </Button>
      </div>
    </div>
  )
}

/** The beginning of a text, as text (AC-4, EC-3, EC-7). */
function TextView({ entryId, load, onBroken }: { entryId: number; load: PreviewSource['text']; onBroken: () => void }) {
  const { t } = useTranslation()
  const [found, setFound] = useState<{ text: string; cut: boolean } | null>(null)
  useEffect(() => {
    let alive = true
    load(entryId)
      .then((text) => alive && setFound(text))
      .catch(() => alive && onBroken())
    return () => {
      alive = false
    }
  }, [entryId, load, onBroken])
  if (!found) return <p className="m-0 text-sm text-[#9a9aa8]">{t('preview.loading')}</p>
  return (
    <div className="flex h-full w-full max-w-4xl flex-col gap-2">
      {found.cut && (
        <p className="m-0 shrink-0 text-xs text-[#9a9aa8]" data-testid="preview-cut">
          {t('preview.cut')}
        </p>
      )}
      <pre className="nn-scroll m-0 min-h-0 flex-1 overflow-auto rounded-[8px] bg-[#16161d] p-4 font-mono text-[13px] leading-[1.55] break-words whitespace-pre-wrap text-[#f2f2f5]" data-testid="preview-text">
        {found.text}
      </pre>
    </div>
  )
}

/** The neighbours below, the one shown marked; only `around` on each side are drawn (EC-8). */
function Strip({ files, index, onPick, plain, around, thumb }: { files: EntryRow[]; index: number; onPick: (index: number) => void; plain: boolean; around: number; thumb: (entry: EntryRow) => string }) {
  const { t } = useTranslation()
  const start = Math.max(0, Math.min(index - around, files.length - (2 * around + 1)))
  const window_ = files.slice(start, start + 2 * around + 1)
  return (
    <nav className={'flex h-[84px] shrink-0 items-center justify-center gap-2 overflow-hidden border-t px-2 ' + (plain ? 'border-ink-700' : 'border-[#22222a]')} aria-label={t('preview.strip')} data-testid="preview-strip">
      {window_.map((file, offset) => {
        const at = start + offset
        const current = at === index
        return (
          <button
            key={file.id}
            type="button"
            className={
              'grid h-[52px] w-[52px] shrink-0 place-items-center overflow-hidden rounded-[8px] border-2 text-[10px] font-semibold ' +
              (current ? 'border-[#d6cd5c]' : 'border-transparent') +
              (plain ? ' bg-ink-800 text-mist-500' : ' bg-[#16161d] text-[#9a9aa8]')
            }
            aria-label={file.name}
            aria-current={current || undefined}
            title={file.name}
            onClick={() => onPick(at)}
            data-testid="preview-strip-item"
          >
            {mayHaveThumb(file.name) ? <img src={thumb(file)} alt="" loading="lazy" decoding="async" className="h-full w-full object-cover" /> : kindOf(file)}
          </button>
        )
      })}
    </nav>
  )
}
