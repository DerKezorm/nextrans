/**
 * The two lists of the sidebar (drawing "Seitenleiste", TRANS-2 AC-2, AC-3, AC-8, EC-6, EC-14): "MEINE SCHUBLADEN"
 * with the remaining time of each drawer, orange under three days, and "MIT MIR GETEILT" with the owner's picture.
 * Both come from the server sorted: drawers that stay first by name with "∞", then by expiry, soonest first (TRANS-14
 * AC-7). A long name is cut and shown whole on pointing.
 *
 * Every drawer has its menu here as nexnotes has it for its folders: "…" on pointing or focus (always on a touch
 * screen), a right click (a long press where the browser makes one of it), the menu key or Shift+F10 on the row. It
 * holds what the "…" in the drawer's head holds, with the same rights (`drawerActions.ts`), and opening it or one of
 * its dialogs leaves the page that is open as it is.
 */
import { MoreHorizontal } from 'lucide-react'
import { useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router-dom'

import { Avatar } from '../components/Avatar'
import { Menu } from '../components/Menu'
import { SymbolMark } from '../vendor/nexui'
import type { Drawer } from './api'
import { MenuItems } from './DrawerHead'
import { useDrawerMenu, useShownDrawer } from './drawerActions'
import { DRAWER_SYMBOL, colorOf } from './palette'
import { useDrawers, useNow } from './store'
import { remaining } from './time'

const ENTRY = 'flex min-w-0 items-center gap-2.5 rounded-[9px] px-2.5 py-2 text-sm transition-colors '
const entryLook = ({ isActive }: { isActive: boolean }) => ENTRY + (isActive ? 'nn-chosen' : 'text-mist-300 hover:bg-ink-800 hover:text-mist-100')

/**
 * One drawer in a list: the link, and beside it "…" with the drawer's menu. The row carries the look of the entry, so
 * "…" stands in it beside the remaining time instead of over it, also at a finger's size on a touch screen.
 */
function DrawerRow({ drawer, children }: { drawer: Drawer; children: ReactNode }) {
  const { t } = useTranslation()
  const [anchor, setAnchor] = useState<HTMLElement | null>(null)
  const items = useDrawerMenu(drawer, 'sidebar')
  const chosen = useShownDrawer() === drawer.id
  const open = anchor !== null
  const close = () => setAnchor(null)
  if (items.length === 0) {
    return (
      <NavLink to={`/d/${drawer.id}`} className={entryLook} title={drawer.name} data-testid="sidebar-drawer">
        {children}
      </NavLink>
    )
  }
  const keys = (event: KeyboardEvent<HTMLAnchorElement>) => {
    if (event.key !== 'ContextMenu' && !(event.key === 'F10' && event.shiftKey)) return
    event.preventDefault()
    setAnchor(event.currentTarget)
  }
  return (
    <div
      className={'group flex min-w-0 items-center rounded-[9px] transition-colors ' + (chosen ? 'nn-chosen' : 'text-mist-300 hover:bg-ink-800 hover:text-mist-100')}
      data-testid="sidebar-drawer-row"
    >
      <NavLink
        to={`/d/${drawer.id}`}
        className="flex min-w-0 flex-1 items-center gap-2.5 rounded-[9px] px-2.5 py-2 text-sm"
        title={drawer.name}
        aria-keyshortcuts="Shift+F10"
        onKeyDown={keys}
        onContextMenu={(event) => {
          event.preventDefault()
          setAnchor(event.currentTarget)
        }}
        data-testid="sidebar-drawer"
      >
        {children}
      </NavLink>
      <button
        type="button"
        tabIndex={-1}
        aria-label={t('drawers.menuOf', { name: drawer.name })}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={(event) => setAnchor(open ? null : event.currentTarget)}
        className={
          'mr-1 shrink-0 items-center justify-center rounded p-0.5 text-mist-400 hover:bg-ink-700 hover:text-mist-100 ' +
          (open ? 'flex' : 'hidden group-focus-within:flex group-hover:flex pointer-coarse:flex')
        }
        data-testid="sidebar-drawer-more"
      >
        <MoreHorizontal aria-hidden className="h-4 w-4" />
      </button>
      {anchor && (
        <Menu anchor={anchor} onClose={close} label={t('drawers.menuOf', { name: drawer.name })} align="start" width={236} testId="sidebar-drawer-menu">
          <MenuItems items={items} close={close} />
        </Menu>
      )}
    </div>
  )
}

/** "2 T.", "5 Std.", "30 Min.": what a drawer has left, orange under three days; "∞" for a drawer that stays, with
 * the days of its contents on pointing (TRANS-14 AC-7). */
export function LeftShort({ expiresAt, contentDays, now }: { expiresAt: string | null; contentDays?: number | null; now: number }) {
  const { t } = useTranslation()
  if (expiresAt === null) {
    const said = t('drawer.content', { count: contentDays ?? 0 })
    return (
      <span className="shrink-0 text-xs text-mist-500" title={said} aria-label={said} data-forever data-testid="drawer-left">
        {t('drawers.left.forever')}
      </span>
    )
  }
  const left = remaining(expiresAt, now)
  return (
    <span className={'shrink-0 text-xs tabular-nums ' + (left.soon ? 'font-semibold text-warn-500' : 'text-mist-500')} data-soon={left.soon || undefined} data-testid="drawer-left">
      {t(`drawers.left.${left.unit}`, { count: left.count })}
    </span>
  )
}

function OwnRow({ drawer, now }: { drawer: Drawer; now: number }) {
  return (
    <DrawerRow drawer={drawer}>
      <SymbolMark name={drawer.icon || DRAWER_SYMBOL} color={drawer.color ? colorOf(drawer.color) : 'var(--color-accent-400)'} size={16} fallback={DRAWER_SYMBOL} />
      <span className="min-w-0 flex-1 truncate" data-testid="sidebar-drawer-name">
        {drawer.name}
      </span>
      <LeftShort expiresAt={drawer.expires_at} contentDays={drawer.content_days} now={now} />
    </DrawerRow>
  )
}

export function OwnDrawers() {
  const { t } = useTranslation()
  const { listing } = useDrawers()
  const now = useNow()
  if (listing === null) return null
  if (listing.own.length === 0) {
    return (
      <p className="m-0 px-2 py-1 text-[13px] leading-[1.45] text-mist-500" data-testid="sidebar-own-empty">
        {t('drawers.noneYet')}
      </p>
    )
  }
  return (
    <div className="flex flex-col gap-0.5" data-testid="sidebar-own-list">
      {listing.own.map((drawer) => (
        <OwnRow key={drawer.id} drawer={drawer} now={now} />
      ))}
    </div>
  )
}

/** The number of new files beside a shared drawer, "99+" from 100 on (TRANS-8 AC-1); none for own drawers. */
function NewCount({ count }: { count: number }) {
  const { t } = useTranslation()
  if (count <= 0) return null
  return (
    <span className="shrink-0 rounded-full bg-accent-500 px-1.5 py-px text-[11px] font-semibold text-on-accent tabular-nums" data-testid="sidebar-new" aria-label={t('news.count', { count })}>
      {count > 99 ? '99+' : count}
    </span>
  )
}

export function SharedDrawers() {
  const { listing } = useDrawers()
  const now = useNow()
  if (!listing || listing.shared.length === 0) return null
  return (
    <div className="flex flex-col gap-0.5" data-testid="sidebar-shared-list">
      {listing.shared.map((drawer) => (
        <DrawerRow key={drawer.id} drawer={drawer}>
          <Avatar accountId={drawer.owner?.id ?? 0} name={drawer.owner?.name ?? ''} stamp={drawer.owner?.avatar ?? undefined} size={20} />
          <span className="min-w-0 flex-1 truncate" data-testid="sidebar-drawer-name">
            {drawer.name}
          </span>
          <NewCount count={drawer.new ?? 0} />
          {drawer.expires_at === null && <LeftShort expiresAt={null} contentDays={drawer.content_days} now={now} />}
        </DrawerRow>
      ))}
    </div>
  )
}
