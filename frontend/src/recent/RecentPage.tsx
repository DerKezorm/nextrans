/**
 * "Zuletzt abgelegt" (nextrans-ios SRV-5, TRANSIOS-9 AC-18 in the web): every file of every drawer one sees, the
 * newest first, with its drawer and folder, who put it in, when, and "Neu". The same building blocks as a drawer's
 * list (the badge of the kind, the small picture, "von …", the day). What comes in shows without a reload: the page
 * asks again whenever the drawers' list was asked again (the stream `/api/live`, the tab coming back).
 */
import { History } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, NavLink, useNavigate } from 'react-router-dom'

import { Avatar } from '../components/Avatar'
import { ACTIONS } from '../extensions'
import { bytes } from '../lib/format'
import { useTitle } from '../lib/title'
import { SymbolMark } from '../vendor/nexui'
import type { EntryRow } from '../drawers/api'
import { KindMark } from '../drawers/EntryList'
import { DRAWER_SYMBOL, colorOf } from '../drawers/palette'
import { useDrawers, useNow } from '../drawers/store'
import { whenShort } from '../drawers/time'
import { mailboxName } from '../drawers/who'
import { Thumb } from '../preview/Thumb'
import { PAGE, recentApi, type RecentItem } from './api'

/** A line of the list as a row of a drawer, for the badge and the small picture. */
function asEntry(item: RecentItem): EntryRow {
  return {
    id: item.id,
    parent_id: item.parent_id,
    kind: 'file',
    name: item.name,
    size: item.size,
    created_at: item.created_at,
    added_by: item.added_by,
    missing: item.missing,
    stamp: item.stamp,
    via_mailbox: item.via_mailbox,
    guest_name: item.guest_name,
    new: item.new,
  }
}

function Row({ item, now }: { item: RecentItem; now: number }) {
  const { t, i18n } = useTranslation()
  const entry = asEntry(item)
  const mark = <KindMark entry={entry} />
  const drawer = item.drawer
  const where = item.folder.length ? t('recent.where', { drawer: drawer.name, folder: item.folder.map((folder) => folder.name).join(' › ') }) : drawer.name
  const who = item.via_mailbox ? mailboxName(item.guest_name, t) : item.added_by === null || item.added_by.gone ? t('news.goneAccount') : item.added_by.name
  const day = whenShort(new Date(item.created_at), now, i18n.language, { today: t('entries.today'), yesterday: t('entries.yesterday') })
  const size = item.missing ? t('entries.missing') : bytes(item.size, i18n.language)
  const to = `/d/${drawer.id}` + (item.parent_id !== null ? `/f/${item.parent_id}` : '')
  return (
    <li>
      <Link
        to={to}
        className={'flex min-w-0 items-center gap-3 border-b border-ink-700/60 px-4 py-3 hover:bg-ink-850 ' + (item.missing ? 'opacity-55' : '')}
        title={item.name}
        data-testid="recent-row"
        data-missing={item.missing || undefined}
      >
        <span className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-[8px]">
          {item.thumb && !item.missing ? <Thumb entry={entry} fallback={mark} className="h-10 w-10 rounded-[8px]" /> : mark}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex min-w-0 items-center gap-1.5">
            <span className="truncate text-sm text-mist-100" data-testid="recent-name">
              {item.name}
            </span>
            {item.new && (
              <span className="shrink-0 rounded-full bg-accent-wash px-1.5 py-px text-[11px] font-semibold text-accent-400" data-testid="recent-new">
                {t('news.mark')}
              </span>
            )}
          </span>
          <span className="flex min-w-0 items-center gap-1.5 text-xs text-mist-400">
            {drawer.level === 'owner' ? (
              <SymbolMark name={drawer.icon || DRAWER_SYMBOL} color={drawer.color ? colorOf(drawer.color) : 'var(--color-accent-400)'} size={14} fallback={DRAWER_SYMBOL} />
            ) : (
              <Avatar accountId={drawer.owner?.id ?? 0} name={drawer.owner?.name ?? ''} stamp={drawer.owner?.avatar ?? undefined} size={16} />
            )}
            <span className="truncate" data-testid="recent-where">
              {where}
            </span>
          </span>
          <span className="truncate text-xs text-mist-500" data-testid="recent-line">
            {t('recent.line', { size, who, day })}
          </span>
        </span>
      </Link>
    </li>
  )
}

function Empty() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { listing } = useDrawers()
  const none = listing !== null && listing.own.length === 0 && listing.shared.length === 0
  // Without a drawer "Ablegen" starts with one; with some, the start lists them to choose where.
  const add = () => (none && ACTIONS.newDrawer ? ACTIONS.newDrawer() : navigate('/'))
  return (
    <div className="mx-auto flex max-w-md flex-col items-center gap-3 px-6 py-16 text-center" data-testid="recent-empty">
      <History className="h-10 w-10 text-mist-500" strokeWidth={1.6} aria-hidden />
      <h2 className="m-0 text-lg font-semibold text-mist-100">{t('recent.emptyTitle')}</h2>
      <p className="m-0 text-sm text-mist-400">{t('recent.emptyText')}</p>
      <button type="button" className="nn-btn nn-btn-accent mt-2" onClick={add} data-testid="recent-add">
        {t('recent.add')}
      </button>
    </div>
  )
}

export function RecentPage() {
  const { t } = useTranslation()
  const { listing } = useDrawers()
  const now = useNow()
  useTitle(t('recent.title'))
  const [items, setItems] = useState<RecentItem[] | null>(null)
  const [next, setNext] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  const shown = useRef(0)
  shown.current = items?.length ?? 0
  const asked = useRef(0)

  /** The newest files again, as many as are shown (at least a page), when something changed. */
  const reload = useCallback(() => {
    const ask = ++asked.current
    const limit = Math.min(200, Math.max(PAGE, shown.current))
    recentApi
      .page(null, limit)
      .then((found) => {
        if (ask !== asked.current) return
        setItems(found.items)
        setNext(found.next)
        setFailed(false)
      })
      .catch(() => ask === asked.current && setFailed(true))
  }, [])

  // The list of drawers is asked again after every change the page hears of: so is this one.
  useEffect(() => {
    if (listing !== null) reload()
  }, [listing, reload])

  const more = () => {
    if (!next || busy) return
    setBusy(true)
    const ask = asked.current
    recentApi
      .page(next)
      .then((found) => {
        if (ask !== asked.current) return
        setItems((before) => [...(before ?? []), ...found.items.filter((item) => !before?.some((row) => row.id === item.id))])
        setNext(found.next)
      })
      .catch(() => setFailed(true))
      .finally(() => setBusy(false))
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col p-0 md:p-8" data-testid="recent-page">
      <h1 className="m-0 px-4 pt-4 pb-2 text-xl font-semibold text-mist-100 md:px-0 md:pt-0">{t('recent.title')}</h1>
      {items === null && !failed && (
        <p className="m-0 px-4 py-6 text-sm text-mist-500" data-testid="recent-loading">
          {t('recent.loading')}
        </p>
      )}
      {failed && (
        <p className="m-0 flex items-center gap-3 px-4 py-3 text-sm text-bad-500" role="alert" data-testid="recent-failed">
          {t('recent.failed')}
          <button type="button" className="nn-btn" onClick={reload}>
            {t('recent.retry')}
          </button>
        </p>
      )}
      {items !== null && items.length === 0 && <Empty />}
      {items !== null && items.length > 0 && (
        <ul className="m-0 list-none p-0 md:rounded-[12px] md:border md:border-ink-700" data-testid="recent-list">
          {items.map((item) => (
            <Row key={item.id} item={item} now={now} />
          ))}
        </ul>
      )}
      {next && (
        <div className="flex justify-center py-4">
          <button type="button" className="nn-btn" onClick={more} disabled={busy} data-testid="recent-more">
            {busy ? t('recent.loading') : t('recent.more')}
          </button>
        </div>
      )}
    </div>
  )
}

const ENTRY = 'flex items-center gap-2.5 rounded-[9px] px-2.5 py-2 text-sm transition-colors '
const entryLook = ({ isActive }: { isActive: boolean }) => ENTRY + (isActive ? 'nn-chosen' : 'text-mist-300 hover:bg-ink-800 hover:text-mist-100')

/** The place in the sidebar, above the drawers. */
export function RecentPlace({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useTranslation()
  return (
    <NavLink to="/recent" onClick={onNavigate} className={entryLook} data-testid="sidebar-recent">
      <History className="h-4 w-4 shrink-0" strokeWidth={1.8} aria-hidden />
      <span className="min-w-0 flex-1 truncate">{t('recent.title')}</span>
    </NavLink>
  )
}
