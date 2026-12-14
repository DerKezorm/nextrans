/**
 * The page of a mailbox, `/b/<token>` (drawings G-Einwerfen, G-Voll, H-Einwerfen; TRANS-11 AC-2 to AC-4, AC-8, AC-11,
 * EC-1, EC-2, EC-4, EC-11, EC-12, EC-14, EC-15, EC-18).
 *
 * - Opening it names this browser to the mailbox (the key stays in the browser: reloading, another tab, the next day
 *   still see what it put in). With a password first only the password; a mailbox that no longer holds says only that.
 * - Open: "Briefkasten von <Besitzer>", the drawer's name, "Noch … frei · offen bis …" in the guest's clock, "Dein Name
 *   (freiwillig)", the drop area (on a phone the button "Fotos oder Dateien ablegen"), "VON DIR ABGELEGT" with
 *   what this browser put in: "angekommen" with "Entfernen", the percent while it goes, "passt nicht mehr hinein".
 * - Full: "Der Briefkasten ist voll" with the file that did not fit, and the drop area off.
 * - Never the rest of the drawer, never anybody else's names or files, nothing of the app.
 */
import { Trash2, Upload } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router-dom'

import { ApiError } from '../api/client'
import { bytes } from '../lib/format'
import { usePhone } from '../lib/phone'
import { carriesFiles, fromDrop } from '../uploads/tree'
import { Button, Field, Notice } from '../vendor/nexui'
import { boxKey, dropApi, keepBoxKey, type DropPage, type Dropped } from './api'
import { active, dropIn, setBox, settleArrived, useDrops, type DropItem } from './drops'
import { PasswordPage } from './GuestLinkPage'
import { GuestNotice, GuestShell } from './GuestShell'
import { problemOf, untilText } from './util'

type State =
  | { status: 'loading' }
  | { status: 'open'; page: DropPage }
  | { status: 'password'; owner: string | null; wrong: boolean; braked: boolean }
  | { status: 'gone' }
  | { status: 'expired' }
  | { status: 'failed' }

export function MailboxPage() {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const [state, setState] = useState<State>({ status: 'loading' })
  const someone = t('guests.page.unknownOwner')

  const open = useCallback(
    async (password?: string) => {
      try {
        const page = await dropApi.visit(token, boxKey(token), password)
        keepBoxKey(token, page.key)
        setState({ status: 'open', page })
      } catch (error) {
        if (!(error instanceof ApiError)) {
          setState({ status: 'failed' })
          return
        }
        const owner = (error.values.owner as { name?: string } | undefined)?.name ?? null
        if (error.code === 'guest_password' || error.code === 'guest_password_wrong' || (error.code === 'too_many_attempts' && password !== undefined)) {
          setState((before) => ({
            status: 'password',
            owner: before.status === 'password' ? before.owner : owner,
            wrong: error.code === 'guest_password_wrong',
            braked: error.code === 'too_many_attempts',
          }))
        } else if (error.code === 'guest_expired') setState({ status: 'expired' })
        else if (error.code === 'guest_gone' || error.status === 404) setState({ status: 'gone' })
        else setState({ status: 'failed' })
      }
    },
    [token],
  )

  const begun = useRef('')
  useEffect(() => {
    if (begun.current === token) return
    begun.current = token
    void open()
  }, [open, token])

  if (state.status === 'loading') return <GuestShell testId="drop-page-loading">{null}</GuestShell>
  if (state.status === 'gone') return <GuestNotice text={t('guests.page.gone')} testId="guest-gone" />
  if (state.status === 'expired') return <GuestNotice text={t('guests.page.expired')} testId="guest-expired" />
  if (state.status === 'failed') return <GuestNotice text={t('guests.page.failed')} testId="guest-failed" />
  if (state.status === 'password') {
    const owner = state.owner ?? someone
    return <PasswordPage owner={owner} above={t('guests.drop.title', { owner })} wrong={state.wrong} problem={state.braked ? t('errors.too_many_attempts') : ''} onOpen={(password) => open(password)} />
  }
  return <OpenBox token={token} first={state.page} onLost={() => void open()} />
}

type Full = { name: string; size: number } | null

function OpenBox({ token, first, onLost }: { token: string; first: DropPage; onLost: () => void }) {
  const { t, i18n } = useTranslation()
  const phone = usePhone()
  const key = first.key
  const [page, setPage] = useState<Omit<DropPage, 'key'>>(first)
  const [guestName, setGuestName] = useState('')
  const [full, setFull] = useState<Full>(null)
  const [ended, setEnded] = useState('')
  const [problem, setProblem] = useState('')
  const [over, setOver] = useState(false)
  const picker = useRef<HTMLInputElement>(null)
  const nameRef = useRef('')
  nameRef.current = guestName
  const drops = useDrops()
  const owner = page.owner?.name ?? t('guests.page.unknownOwner')

  const reload = useCallback(() => {
    dropApi
      .page(token, key)
      .then((next) => {
        setPage(next)
        if (next.free > 0) setFull((before) => (before && next.free >= before.size ? null : before))
      })
      .catch((error: unknown) => {
        // Closed, run out, a password set meanwhile: the page says what holds now.
        if (error instanceof ApiError && (error.status === 403 || error.status === 404 || error.status === 410)) onLost()
      })
  }, [token, key, onLost])

  useEffect(() => {
    setBox({
      token,
      key,
      guestName: () => nameRef.current,
      free: page.free,
      largestFile: page.largest_file,
      onChanged: reload,
      onFull: (name, size) => setFull({ name, size }),
      onEnded: (code) => setEnded(code),
    })
  }, [token, key, page.free, page.largest_file, reload])

  const take = (files: File[]) => {
    setProblem('')
    if (files.length) void dropIn(files, [])
  }
  const remove = async (row: Dropped) => {
    setProblem('')
    try {
      await dropApi.remove(token, key, row.id)
    } catch (error) {
      setProblem(problemOf(error))
    }
    reload()
  }

  const shownIds = useMemo(() => new Set(page.mine.map((row) => row.id)), [page.mine])
  useEffect(() => settleArrived(shownIds), [shownIds])
  // What is still on its way or did not arrive; what arrived is the server's row (a reload away).
  const local = drops.filter((item) => item.entryId === undefined || !shownIds.has(item.entryId))
  const off = ended !== '' || page.free <= 0
  const left = bytes(Math.max(0, page.free), i18n.language)

  const input = (
    <input
      ref={picker}
      type="file"
      multiple
      hidden
      data-testid="drop-input"
      onChange={(event) => {
        const chosen = [...(event.target.files ?? [])]
        event.target.value = ''
        take(chosen)
      }}
    />
  )

  const list = (page.mine.length > 0 || local.length > 0) && (
    <section className="flex flex-col gap-2" aria-label={t('guests.drop.mine')} data-testid="drop-mine">
      <h2 className="m-0 text-[11px] font-semibold tracking-[0.07em] text-mist-500 uppercase">{t('guests.drop.mine')}</h2>
      <ul className="m-0 flex list-none flex-col p-0">
        {page.mine.map((row) => (
          <ArrivedRow key={`s-${row.id}`} row={row} onRemove={() => void remove(row)} />
        ))}
        {local.map((item) => (
          <LocalRow key={item.id} item={item} />
        ))}
      </ul>
    </section>
  )

  return (
    <GuestShell testId="drop-page">
      {input}
      <div className="flex flex-col gap-1.5">
        <div className="text-[13px] break-words text-mist-500" data-testid="drop-owner">
          {t('guests.drop.title', { owner })}
        </div>
        <h1 className="m-0 text-2xl font-bold break-words" data-testid="drop-name">
          {page.name}
        </h1>
        <div className="text-[13.5px] text-mist-400" data-testid="drop-free">
          {t('guests.drop.free', { size: left })} · {t('guests.drop.until', { when: untilText(page.expires_at, i18n.language) })}
        </div>
      </div>
      {ended !== '' && (
        <Notice tone="danger" testId="drop-ended">
          {t('guests.drop.closed')}
        </Notice>
      )}
      {ended === '' && (full !== null || page.free <= 0) && (
        <div className="flex flex-col gap-1 rounded-[12px] border border-solid border-[color:var(--nexui-warn,#b7791f)] p-3.5" role="alert" data-testid="drop-full">
          <strong className="text-[15px]">{t('guests.drop.fullTitle')}</strong>
          <span className="text-[13.5px] leading-[1.55] break-words text-mist-300" data-testid="drop-full-text">
            {full
              ? t('guests.drop.fullText', { limit: bytes(page.limit, i18n.language), name: full.name, size: bytes(full.size, i18n.language), owner })
              : t('guests.drop.fullTextNone', { limit: bytes(page.limit, i18n.language), owner })}
          </span>
        </div>
      )}
      {problem && (
        <Notice tone="danger" testId="drop-problem">
          {problem}
        </Notice>
      )}
      <Field label={t('guests.drop.name')} value={guestName} maxLength={100} autoComplete="name" onChange={(event) => setGuestName(event.target.value)} data-testid="drop-guest-name" />
      {!phone &&
        (off ? (
          <div className="rounded-[12px] border border-dashed border-ink-700 px-4 py-8 text-center text-[14px] text-mist-500" data-testid="drop-zone-off">
            {t('guests.drop.off')}
          </div>
        ) : (
          <div
            className={'flex flex-col items-center gap-2 rounded-[12px] border border-dashed px-4 py-8 text-center ' + (over ? 'border-accent-500 bg-accent-wash' : 'border-ink-700')}
            onDragOver={(event) => {
              if (!carriesFiles(event.dataTransfer)) return
              event.preventDefault()
              setOver(true)
            }}
            onDragLeave={() => setOver(false)}
            onDrop={(event) => {
              if (!carriesFiles(event.dataTransfer)) return
              event.preventDefault()
              setOver(false)
              setProblem('')
              void fromDrop(event.dataTransfer).then(({ files, trees }) => dropIn(files, trees))
            }}
            data-testid="drop-zone"
          >
            <Upload size={22} className="text-mist-500" aria-hidden />
            <span className="text-[14px] text-mist-200">{t('guests.drop.zone')}</span>
            <span className="text-[12px] text-mist-500">{t('guests.drop.or')}</span>
            <Button kind="secondary" icon="Upload" onClick={() => picker.current?.click()} testId="drop-pick">
              {t('guests.drop.pick')}
            </Button>
          </div>
        ))}
      {list}
      {phone &&
        (off ? (
          <Button kind="secondary" icon="Upload" wide disabled testId="drop-phone">
            {t('guests.drop.off')}
          </Button>
        ) : (
          <Button kind="primary" icon="Upload" wide onClick={() => picker.current?.click()} testId="drop-phone">
            {t('guests.drop.phone')}
          </Button>
        ))}
      <p className="m-0 text-[12.5px] leading-[1.5] text-mist-500" data-testid="drop-only-mine">
        {t('guests.drop.onlyMine')}
      </p>
    </GuestShell>
  )
}

function ArrivedRow({ row, onRemove }: { row: Dropped; onRemove: () => void }) {
  const { t, i18n } = useTranslation()
  const [busy, setBusy] = useState(false)
  return (
    <li className="flex min-w-0 items-center gap-3 border-0 border-b border-solid border-ink-700/60 py-2.5" data-testid="drop-row" data-state="done">
      <div className="flex min-w-0 flex-1 flex-col">
        <span className="truncate text-sm text-mist-100" title={row.name} data-testid="drop-row-name">
          {row.name}
        </span>
        <span className="text-xs text-mist-500">{bytes(row.size, i18n.language)}</span>
      </div>
      <span className="shrink-0 text-xs text-[var(--nexui-ok,#3f8f5a)]" data-testid="drop-row-state">
        {t('guests.drop.arrived')}
      </span>
      <button
        type="button"
        className="flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-[8px] border-0 bg-transparent text-mist-500 hover:bg-ink-850 hover:text-mist-100 disabled:opacity-50"
        aria-label={t('guests.drop.removeName', { name: row.name })}
        title={t('guests.drop.remove')}
        disabled={busy}
        onClick={() => {
          setBusy(true)
          onRemove()
        }}
        data-testid="drop-row-remove"
      >
        <Trash2 size={16} aria-hidden />
      </button>
    </li>
  )
}

function stateText(item: DropItem, t: (key: string, values?: Record<string, unknown>) => string): string {
  if (item.state === 'noFit') return t('guests.drop.noFit')
  if (item.state === 'refused' || item.state === 'failed') return item.reason ?? ''
  if (item.state === 'done') return t('guests.drop.arrived')
  if (item.state === 'paused') return t('guests.drop.paused')
  if (item.state === 'waiting' && item.sent === 0) return t('guests.drop.waiting')
  const percent = item.size > 0 ? Math.min(99, Math.floor((item.sent / item.size) * 100)) : 0
  return t('guests.drop.percent', { percent })
}

function LocalRow({ item }: { item: DropItem }) {
  const { t, i18n } = useTranslation()
  const bad = item.state === 'noFit' || item.state === 'refused' || item.state === 'failed'
  return (
    <li className="flex min-w-0 items-center gap-3 border-0 border-b border-solid border-ink-700/60 py-2.5" data-testid="drop-row" data-state={item.state}>
      <div className="flex min-w-0 flex-1 flex-col">
        <span className={'truncate text-sm ' + (bad ? 'text-mist-400' : 'text-mist-100')} title={item.name} data-testid="drop-row-name">
          {item.name}
        </span>
        <span className="text-xs text-mist-500">{bytes(item.size, i18n.language)}</span>
        {active(item) && item.size > 0 && (
          <span className="mt-1 h-1 overflow-hidden rounded-[2px] bg-ink-700" role="presentation">
            <span className="block h-1 rounded-[2px] bg-accent-500" style={{ width: `${Math.min(100, (item.sent / item.size) * 100)}%` }} />
          </span>
        )}
      </div>
      <span className={'max-w-[50%] shrink-0 text-right text-xs ' + (bad ? 'text-[var(--nexui-warn,#b7791f)]' : 'text-mist-400')} data-testid="drop-row-state">
        {stateText(item, t)}
      </span>
    </li>
  )
}
