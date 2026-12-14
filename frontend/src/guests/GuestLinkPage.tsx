/**
 * The page of a link for guests, `/g/<token>` (drawings G-Abholen, G-Passwort, H-Gast; TRANS-10 AC-2 to AC-4, AC-9,
 * AC-10, AC-12, EC-2, EC-3, EC-5, EC-11, EC-13, EC-14, EC-17, EC-18).
 *
 * - Opening it opens a visit (the tab keeps its key, reloading stays the same visit). With a password first only the
 *   password; with the limit reached "Dieser Link ist aufgebraucht"; a link that no longer holds says only that.
 * - Open: "<Besitzer> gibt dir", the name, entries and size, "Abholbar bis …" in the guest's own clock, with a limit
 *   "noch N von M Abholungen"; "Alles herunterladen (ZIP, …)" (on a phone on top, "(ZIP)"); folders to open, files to
 *   download, a file's name opens the preview; at the bottom who sees what.
 * - Never who put what in, never another drawer, nothing of the app.
 */
import { ChevronLeft, Download } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router-dom'

import { ApiError } from '../api/client'
import { download, type EntryRow } from '../drawers/api'
import { kindOf, sorted, treeOf, type Tree } from '../drawers/entries'
import { bytes } from '../lib/format'
import { usePhone } from '../lib/phone'
import { Viewer, type PreviewSource } from '../preview/Preview'
import { Button, Field, Notice } from '../vendor/nexui'
import { guestApi, guestFileUrl, guestThumbUrl, guestZipUrl, keepVisitKey, visitKey, type GuestEntry, type GuestPage } from './api'
import { GuestNotice, GuestShell } from './GuestShell'
import { untilText } from './util'

type State =
  | { status: 'loading' }
  | { status: 'open'; page: GuestPage }
  | { status: 'password'; owner: string | null; wrong: boolean; braked: boolean }
  | { status: 'usedUp'; name: string; owner: string | null; limit: number }
  | { status: 'gone' }
  | { status: 'expired' }
  | { status: 'failed' }

/** After a download starts, the page asks again for the count of pickups ("noch 1 von 3"). */
const RECOUNT_MS = 4000

function rowsOf(entries: GuestEntry[]): EntryRow[] {
  return entries.map((entry) => ({ ...entry, added_by: null, new: false }))
}

export function GuestLinkPage() {
  const { t } = useTranslation()
  const { token = '' } = useParams()
  const [state, setState] = useState<State>({ status: 'loading' })
  const someone = t('guests.page.unknownOwner')

  /** What the server answered instead of the page, or instead of a download (used up meanwhile). */
  const refused = useCallback((error: unknown, password?: string) => {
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
    } else if (error.code === 'guest_used_up') {
      setState({ status: 'usedUp', name: String(error.values.name ?? ''), owner, limit: Number(error.values.limit ?? 0) })
    } else if (error.code === 'guest_expired') setState({ status: 'expired' })
    else if (error.code === 'guest_gone' || error.status === 404) setState({ status: 'gone' })
    else setState({ status: 'failed' })
  }, [])

  // Once per page and password: a change of language must not open a second visit.
  const open = useCallback(
    async (password?: string) => {
      try {
        const page = await guestApi.visit(token, visitKey(token), password)
        keepVisitKey(token, page.key)
        setState({ status: 'open', page })
      } catch (error) {
        refused(error, password)
      }
    },
    [token, refused],
  )

  // One visit per page load, also where React runs effects twice in development.
  const begun = useRef('')
  useEffect(() => {
    if (begun.current === token) return
    begun.current = token
    void open()
  }, [open, token])

  if (state.status === 'loading') return <GuestShell testId="guest-page-loading">{null}</GuestShell>
  if (state.status === 'gone') return <GuestNotice text={t('guests.page.gone')} testId="guest-gone" />
  if (state.status === 'expired') return <GuestNotice text={t('guests.page.expired')} testId="guest-expired" />
  if (state.status === 'failed') return <GuestNotice text={t('guests.page.failed')} testId="guest-failed" />
  if (state.status === 'usedUp')
    return (
      <GuestShell testId="guest-used-up">
        <div className="truncate text-[13px] text-mist-500" title={state.name} data-testid="guest-used-up-name">
          {state.name}
        </div>
        <h1 className="m-0 text-2xl font-bold">{t('guests.page.usedUp')}</h1>
        <p className="m-0 text-[14px] leading-[1.55] break-words text-mist-300" data-testid="guest-used-up-text">
          {t('guests.page.usedUpText', { count: state.limit, owner: state.owner ?? someone })}
        </p>
      </GuestShell>
    )
  if (state.status === 'password') return <PasswordPage owner={state.owner ?? someone} wrong={state.wrong} problem={state.braked ? t('errors.too_many_attempts') : ''} onOpen={(password) => open(password)} />
  return <OpenPage token={token} page={state.page} onAgain={() => void open()} onRefused={refused} />
}

/** "Mit Passwort geschützt" (G-Passwort), also before a mailbox (TRANS-11), which names it above instead. */
export function PasswordPage({ owner, above, wrong, problem, onOpen }: { owner: string; above?: string; wrong: boolean; problem: string; onOpen: (password: string) => Promise<void> }) {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <GuestShell testId="guest-password">
      <div className="flex flex-col gap-1.5">
        <div className="text-[13px] break-words text-mist-500" data-testid="guest-password-owner">
          {above ?? t('guests.page.someone', { owner })}
        </div>
        <h1 className="m-0 text-2xl font-bold">{t('guests.page.protected')}</h1>
        <p className="m-0 text-[13.5px] leading-[1.55] break-words text-mist-500">{t('guests.page.otherWay', { owner })}</p>
      </div>
      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault()
          if (!text) return
          setBusy(true)
          void onOpen(text).finally(() => setBusy(false))
        }}
      >
        <Field
          label={t('guests.page.password')}
          type="password"
          autoComplete="current-password"
          autoFocus
          value={text}
          maxLength={200}
          onChange={(event) => setText(event.target.value)}
          error={wrong ? t('guests.page.wrong') : undefined}
          data-testid="guest-password-field"
        />
        {problem && (
          <Notice tone="danger" testId="guest-password-problem">
            {problem}
          </Notice>
        )}
        <div>
          <Button kind="primary" icon="KeyRound" type="submit" busy={busy} disabled={!text} testId="guest-password-open">
            {t('guests.page.submit')}
          </Button>
        </div>
      </form>
    </GuestShell>
  )
}

function OpenPage({ token, page, onAgain, onRefused }: { token: string; page: GuestPage; onAgain: () => void; onRefused: (error: unknown) => void }) {
  const { t, i18n } = useTranslation()
  const phone = usePhone()
  const rows = useMemo(() => rowsOf(page.entries), [page.entries])
  const tree = useMemo(() => treeOf(rows), [rows])
  const [folderId, setFolderId] = useState<number | null>(null)
  const [preview, setPreview] = useState<EntryRow | null>(null)
  const recount = useRef<number | undefined>(undefined)
  const [busy, setBusy] = useState(false)
  const folder = folderId === null ? null : (tree.byId.get(folderId) ?? null)
  const here = useMemo(() => sorted(tree.children.get(folder?.id ?? null) ?? [], 'name', tree), [tree, folder])
  const files = useMemo(() => here.filter((row) => row.kind === 'file' && !row.missing), [here])
  const owner = page.owner?.name ?? t('guests.page.unknownOwner')
  const top = tree.children.get(null) ?? []
  const total = rows.reduce((sum, row) => sum + (row.kind === 'file' && !row.missing ? row.size : 0), 0)
  const folderBytes = folder ? (tree.stats.get(folder.id)?.bytes ?? 0) : total
  const left = page.limit !== null ? Math.max(0, page.limit - page.picked) : null

  useEffect(() => () => window.clearTimeout(recount.current), [])
  // The server says first whether a download may start (TRANS-10 AC-4): with the last place under the limit taken by
  // another visit "gerade belegt", with the limit reached the page "aufgebraucht".
  const fetched = async (address: (ticket: string) => string) => {
    let url: string
    try {
      url = address((await guestApi.ready(token, page.key)).ticket)
    } catch (error) {
      if (error instanceof ApiError && error.code === 'guest_busy') {
        setBusy(true)
        return
      }
      if (error instanceof ApiError && error.code === 'guest_used_up') {
        onRefused(error)
        return
      }
      // Anything else: the download says it itself, with the ticket the page has.
      url = address(page.ticket)
    }
    setBusy(false)
    download(url)
    window.clearTimeout(recount.current)
    recount.current = window.setTimeout(onAgain, RECOUNT_MS)
  }

  const source: PreviewSource = useMemo(
    () => ({
      describe: (entryId) => guestApi.describe(token, page.key, entryId),
      text: (entryId) => guestApi.text(token, page.key, entryId),
      thumb: (entry) => guestThumbUrl(token, page.ticket, entry),
      file: (entryId) => guestFileUrl(token, page.ticket, entryId),
      // A guest sees nobody's name (TRANS-10 AC-2).
      who: () => null,
    }),
    [token, page.key, page.ticket],
  )

  const allButton = (
    <Button
      kind="primary"
      icon="Download"
      wide={phone}
      onClick={() => void fetched((ticket) => guestZipUrl(token, ticket, folder?.id ?? null))}
      testId="guest-all"
    >
      {folder ? t('guests.page.folderAll', { size: bytes(folderBytes, i18n.language) }) : phone ? t('guests.page.allPhone') : t('guests.page.all', { size: bytes(total, i18n.language) })}
    </Button>
  )

  return (
    <GuestShell testId="guest-open">
      <div className="flex min-w-0 flex-col gap-1.5">
        <div className="truncate text-[13px] text-mist-500" title={owner} data-testid="guest-owner">
          {t('guests.page.gives', { owner })}
        </div>
        <h1 className="m-0 truncate text-2xl font-bold md:text-[24px]" title={page.name} data-testid="guest-name">
          {page.name}
        </h1>
        <div className="text-[13px] text-mist-500" data-testid="guest-summary">
          {t('guests.page.entries', { count: top.length })} · {bytes(total, i18n.language)}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex h-[26px] items-center rounded-full bg-warn-500/10 px-[11px] text-xs font-semibold text-warn-500" data-testid="guest-until">
            {t('guests.page.until', { when: untilText(page.expires_at, i18n.language) })}
          </span>
          {left !== null && (
            <span className="text-xs text-mist-500" data-testid="guest-left">
              {t('guests.page.left', { left, limit: page.limit })}
            </span>
          )}
        </div>
      </div>
      {busy && (
        <Notice tone="warn" testId="guest-busy">
          {t('guests.page.busy')}
        </Notice>
      )}
      {phone && !folder && allButton}
      {folder && (
        <button type="button" className="inline-flex items-center gap-1 self-start text-sm text-accent-700 hover:underline" onClick={() => setFolderId(folder.parent_id)} data-testid="guest-back">
          <ChevronLeft className="h-4 w-4" aria-hidden />
          <span className="max-w-[60vw] truncate">{t('guests.page.back', { name: folder.parent_id === null ? page.name : (tree.byId.get(folder.parent_id)?.name ?? page.name) })}</span>
        </button>
      )}
      {folder && (
        <h2 className="m-0 truncate text-lg font-semibold" title={folder.name} data-testid="guest-folder">
          {folder.name}
        </h2>
      )}
      {(!phone || folder) && here.length > 0 && <div>{allButton}</div>}
      {here.length === 0 ? (
        <p className="m-0 text-sm text-mist-500" data-testid="guest-empty">
          {t('guests.page.empty')}
        </p>
      ) : (
        <ul className="m-0 flex list-none flex-col rounded-[12px] border border-ink-700 bg-ink-900 p-0" data-testid="guest-list">
          {here.map((row) => (
            <GuestRow key={row.id} row={row} tree={tree} onOpen={() => setFolderId(row.id)} onPreview={() => setPreview(row)} onDownload={() => void fetched((ticket) => guestFileUrl(token, ticket, row.id))} />
          ))}
        </ul>
      )}
      {phone && (
        <p className="m-0 text-xs leading-[1.5] text-mist-500" data-testid="guest-phone-hint">
          {t('guests.page.phoneHint')}
        </p>
      )}
      <p className="m-0 text-xs leading-[1.5] break-words text-mist-500" data-testid="guest-footer">
        {page.limit !== null ? `${t('guests.page.footerLimit')} ` : ''}
        {t('guests.page.footer', { owner })}
      </p>
      {preview && <Viewer files={files} entry={preview} where={folder?.name ?? page.name} source={source} onClose={() => setPreview(null)} />}
    </GuestShell>
  )
}

function GuestRow({ row, tree, onOpen, onPreview, onDownload }: { row: EntryRow; tree: Tree; onOpen: () => void; onPreview: () => void; onDownload: () => void }) {
  const { t, i18n } = useTranslation()
  const phone = usePhone()
  const folder = row.kind === 'folder'
  const stats = folder ? tree.stats.get(row.id) : undefined
  const size = folder ? t('entries.folderSize', { count: stats?.files ?? 0, size: bytes(stats?.bytes ?? 0, i18n.language) }) : row.missing ? t('guests.page.missing') : bytes(row.size, i18n.language)
  const badge = folder ? 'DIR' : kindOf(row) || '?'
  return (
    <li className={'flex min-h-[58px] items-center gap-3 border-b border-ink-700 px-3 py-2 last:border-b-0 ' + (row.missing ? 'opacity-55' : '')} style={{ contentVisibility: 'auto', containIntrinsicSize: 'auto 58px' }} data-testid="guest-row" data-kind={row.kind}>
      <span
        className={'grid h-9 w-9 shrink-0 place-items-center rounded-[9px] text-[10px] font-bold ' + (folder ? 'bg-accent-wash text-accent-700' : 'bg-ink-800 text-mist-500')}
        aria-hidden
      >
        {badge}
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        {row.missing ? (
          <span className="truncate text-[15px] font-medium" title={row.name}>
            {row.name}
          </span>
        ) : (
          <button type="button" className="truncate text-left text-[15px] font-medium hover:underline" title={row.name} onClick={folder ? onOpen : onPreview} data-testid="guest-row-name">
            {row.name}
          </button>
        )}
        <span className="text-[12.5px] text-mist-500" data-testid="guest-row-size">
          {size}
        </span>
      </div>
      {!row.missing &&
        (folder ? (
          <Button kind="secondary" size="sm" icon="ArrowRight" onClick={onOpen} testId="guest-row-open">
            {t('guests.page.open')}
          </Button>
        ) : phone ? (
          <button type="button" className="grid h-10 w-10 shrink-0 place-items-center rounded-[9px] text-accent-700" aria-label={t('guests.page.downloadName', { name: row.name })} onClick={onDownload} data-testid="guest-row-download">
            <Download className="h-[18px] w-[18px]" aria-hidden />
          </button>
        ) : (
          <Button kind="secondary" size="sm" icon="Download" onClick={onDownload} testId="guest-row-download">
            {t('guests.page.download')}
          </Button>
        ))}
    </li>
  )
}
