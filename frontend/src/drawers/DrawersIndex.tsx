/**
 * The start (`/`): without any drawer the empty start of the frame ("Noch keine Schublade", TRANS-1 AC-4); with some,
 * the same two lists as the sidebar, larger, with what each holds. On a phone this is where "‹ Schubladen" leads.
 */
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { Avatar } from '../components/Avatar'
import { bytes } from '../lib/format'
import { useTitle } from '../lib/title'
import { DrawersHome } from '../pages/DrawersHome'
import { SymbolMark } from '../vendor/nexui'
import type { Drawer } from './api'
import { DRAWER_SYMBOL, colorOf } from './palette'
import { LeftShort } from './SidebarLists'
import { useDrawers, useNow } from './store'

function Row({ drawer, now }: { drawer: Drawer; now: number }) {
  const { t, i18n } = useTranslation()
  return (
    <Link
      to={`/d/${drawer.id}`}
      className="flex min-w-0 items-center gap-3 rounded-[12px] border border-ink-700 bg-ink-850 px-4 py-3 hover:bg-ink-800"
      title={drawer.name}
      data-testid="index-drawer"
    >
      {drawer.level === 'owner' ? (
        <SymbolMark name={drawer.icon || DRAWER_SYMBOL} color={drawer.color ? colorOf(drawer.color) : 'var(--color-accent-400)'} size={20} fallback={DRAWER_SYMBOL} />
      ) : (
        <Avatar accountId={drawer.owner?.id ?? 0} name={drawer.owner?.name ?? ''} stamp={drawer.owner?.avatar} size={22} />
      )}
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="truncate text-sm font-medium text-mist-100">{drawer.name}</span>
        <span className="truncate text-xs text-mist-500">{t('drawers.files', { count: drawer.files, size: bytes(drawer.bytes, i18n.language) })}</span>
      </span>
      <LeftShort expiresAt={drawer.expires_at} contentDays={drawer.content_days} now={now} />
    </Link>
  )
}

export function DrawersIndex() {
  const { t } = useTranslation()
  const { listing } = useDrawers()
  const now = useNow()
  useTitle(t('drawers.own'))
  if (listing === null) return null
  if (listing.own.length === 0 && listing.shared.length === 0) return <DrawersHome />
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 p-4 md:p-8" data-testid="drawers-index">
      <section className="flex flex-col gap-2">
        <h1 className="m-0 text-[11px] font-semibold tracking-[0.07em] text-mist-500 uppercase">{t('drawers.own')}</h1>
        {listing.own.length === 0 ? (
          <p className="m-0 text-sm text-mist-500">{t('drawers.noneYet')}</p>
        ) : (
          listing.own.map((drawer) => <Row key={drawer.id} drawer={drawer} now={now} />)
        )}
      </section>
      {listing.shared.length > 0 && (
        <section className="flex flex-col gap-2">
          <h2 className="m-0 text-[11px] font-semibold tracking-[0.07em] text-mist-500 uppercase">{t('drawers.shared')}</h2>
          {listing.shared.map((drawer) => (
            <Row key={drawer.id} drawer={drawer} now={now} />
          ))}
        </section>
      )}
    </div>
  )
}
