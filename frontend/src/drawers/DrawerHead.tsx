/**
 * The head of a drawer (drawings I-Schublade, I-Lesen, H-Schublade; TRANS-4 AC-8, AC-15, AC-16; TRANS-2 AC-4, AC-5,
 * AC-7): its symbol and name, the buttons ("Alles als ZIP", "…", "Ablegen"), and under them the expiry chip with
 * day and time, what it holds, and, in a drawer shared with me, the owner with my level. On a phone: "‹ Schubladen",
 * the name, the chip "Noch 2 Tage" and the size.
 *
 * Renaming, symbol and colour and deleting are the owner's only (EC-3, EC-7): for anybody else they are not there.
 * The "…" holds the same entries as the drawer's menu in the sidebar (`drawerActions.ts`).
 */
import { ChevronLeft, Clock, Download, Ellipsis } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { Avatar } from '../components/Avatar'
import { Menu } from '../components/Menu'
import { bytes } from '../lib/format'
import { usePhone } from '../lib/phone'
import { SymbolMark } from '../vendor/nexui'
import { download, zipUrl, type DrawerDetail } from './api'
import { useDrawerMenu, type MenuItem } from './drawerActions'
import { DRAWER_SYMBOL, colorOf } from './palette'
import { DRAWER_HEAD_BUTTONS, DRAWER_HEAD_LINES } from './slots'
import { useNow } from './store'
import { clock, remaining, shortDay } from './time'

export type { MenuItem } from './drawerActions'

/** The entries of a "…" menu, in order; a red one after a line. */
export function MenuItems({ items, close }: { items: MenuItem[]; close: () => void }) {
  return (
    <>
      {items.map((item) => (
        <div key={item.key}>
          {item.line && <div className="my-1 border-t border-ink-700" role="separator" />}
          <button
            type="button"
            role="menuitem"
            className={'nn-menu-item' + (item.danger ? ' text-bad-500' : '')}
            onClick={() => {
              close()
              item.run()
            }}
            data-testid={item.testId}
          >
            {item.label}
          </button>
        </div>
      ))}
    </>
  )
}

/** "Inhalt verschwindet nach 7 Tagen" in a drawer that stays, on a phone too, never orange (TRANS-14 AC-6). */
function ContentChip({ days }: { days: number }) {
  const { t } = useTranslation()
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-edge px-2.5 py-0.5 text-xs font-medium text-mist-300" data-testid="drawer-chip" data-content>
      <Clock className="h-3.5 w-3.5" strokeWidth={2} aria-hidden />
      {t('drawer.content', { count: days })}
    </span>
  )
}

/** The chip of a drawer: how long it has left, or, in a drawer that stays, after how long its files go. */
export function DrawerChip({ drawer, short = false }: { drawer: DrawerDetail; short?: boolean }) {
  if (drawer.expires_at === null) return <ContentChip days={drawer.content_days ?? 0} />
  return <ExpiryChip expiresAt={drawer.expires_at} short={short} />
}

/** "Läuft in 2 Tagen ab · Fr, 11.12., 20:30", orange under three days; on a phone "Noch 2 Tage". */
export function ExpiryChip({ expiresAt, short = false }: { expiresAt: string; short?: boolean }) {
  const { t, i18n } = useTranslation()
  const now = useNow()
  const left = remaining(expiresAt, now)
  const moment = new Date(expiresAt)
  const text = short
    ? t(`drawer.chipShort.${left.unit}`, { count: left.count })
    : `${t(`drawer.chip.${left.unit}`, { count: left.count })} · ${shortDay(moment, i18n.language)}, ${clock(moment, i18n.language)}`
  return (
    <span
      className={
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ' +
        (left.soon ? 'border-warn-500/40 bg-warn-500/10 text-warn-500' : 'border-edge text-mist-300')
      }
      data-soon={left.soon || undefined}
      data-testid="drawer-chip"
    >
      <Clock className="h-3.5 w-3.5" strokeWidth={2} aria-hidden />
      {text}
    </span>
  )
}

export function DrawerHead({ drawer, put, menu = [] }: { drawer: DrawerDetail; put?: ReactNode; menu?: MenuItem[] }) {
  const { t, i18n } = useTranslation()
  const phone = usePhone()
  const [anchor, setAnchor] = useState<HTMLElement | null>(null)
  const own = drawer.level === 'owner'
  const top = drawer.entries.filter((entry) => entry.parent_id === null).length
  const size = bytes(drawer.bytes, i18n.language)

  const items = useDrawerMenu(drawer, 'head', menu)
  const more =
    items.length > 0 ? (
      <button
        type="button"
        className="nn-btn nn-btn-ghost w-10 px-0"
        aria-label={t('drawer.more')}
        aria-haspopup="menu"
        aria-expanded={anchor !== null}
        onClick={(event) => setAnchor(anchor ? null : event.currentTarget)}
        data-testid="drawer-more"
      >
        <Ellipsis className="h-4 w-4" aria-hidden />
      </button>
    ) : null
  const mark = <SymbolMark name={drawer.icon || DRAWER_SYMBOL} color={drawer.color ? colorOf(drawer.color) : 'var(--color-accent-400)'} size={phone ? 20 : 24} fallback={DRAWER_SYMBOL} />
  const owner =
    !own && drawer.owner ? (
      <span className="inline-flex min-w-0 items-center gap-1.5 text-xs text-mist-400" data-testid="drawer-owner">
        <Avatar accountId={drawer.owner.id} name={drawer.owner.name} stamp={drawer.owner.avatar} size={18} />
        <span className="truncate">{t(drawer.level === 'edit' ? 'drawer.ownerEdit' : 'drawer.ownerRead', { name: drawer.owner.name })}</span>
      </span>
    ) : null

  return (
    <header className="border-b border-ink-700 px-4 pt-3 pb-3 md:px-6 md:pt-5" data-testid="drawer-head">
      {phone ? (
        <>
          <div className="flex items-center justify-between gap-2">
            <Link to="/" className="inline-flex items-center gap-1 text-sm text-accent-400" data-testid="drawer-back">
              <ChevronLeft className="h-4 w-4" aria-hidden />
              {t('drawer.back')}
            </Link>
            <div className="flex items-center gap-1">
              {DRAWER_HEAD_BUTTONS.map((part) => (
                <span key={part.key}>{part.render(drawer)}</span>
              ))}
              {more}
            </div>
          </div>
          <h1 className="mt-2 flex min-w-0 items-center gap-2 text-xl font-semibold text-mist-100" title={drawer.name}>
            {mark}
            <span className="min-w-0 truncate" data-testid="drawer-name">
              {drawer.name}
            </span>
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-mist-400">
            <DrawerChip drawer={drawer} short />
            <span data-testid="drawer-size">{size}</span>
            {owner}
            {DRAWER_HEAD_LINES.map((part) => (
              <span key={part.key} className="min-w-0">
                {part.render(drawer)}
              </span>
            ))}
          </div>
        </>
      ) : (
        <>
          <div className="flex items-center gap-3">
            <h1 className="m-0 flex min-w-0 flex-1 items-center gap-2.5 text-[22px] font-semibold text-mist-100" title={drawer.name}>
              {mark}
              <span className="min-w-0 truncate" data-testid="drawer-name">
                {drawer.name}
              </span>
            </h1>
            <div className="flex shrink-0 items-center gap-2">
              {DRAWER_HEAD_BUTTONS.map((part) => (
                <span key={part.key}>{part.render(drawer)}</span>
              ))}
              <button
                type="button"
                className="nn-btn nn-btn-ghost"
                disabled={drawer.entries.length === 0}
                onClick={() => download(zipUrl(drawer.id))}
                data-testid="drawer-zip"
              >
                <Download className="h-4 w-4" aria-hidden />
                {t('drawer.zipAll')}
              </button>
              {more}
              {put}
            </div>
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-mist-400">
            <DrawerChip drawer={drawer} />
            <span data-testid="drawer-size">{t('drawer.holds', { count: top, size })}</span>
            {owner}
            {DRAWER_HEAD_LINES.map((part) => (
              <span key={part.key}>{part.render(drawer)}</span>
            ))}
          </div>
        </>
      )}
      {anchor && (
        <Menu anchor={anchor} onClose={() => setAnchor(null)} label={t('drawer.more')} testId="drawer-menu">
          <MenuItems items={items} close={() => setAnchor(null)} />
        </Menu>
      )}
    </header>
  )
}
