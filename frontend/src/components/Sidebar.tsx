/**
 * The sidebar, after the drawing "Seitenleiste" (TRANS-1 AC-2): the mark with the name at the top, then "Neue
 * Schublade", the two lists "MEINE SCHUBLADEN" and "MIT MIR GETEILT", and the account with the gear to the settings
 * at the bottom, like nexnotes; places of features above the lists (`SIDEBAR_PLACES`, "Zuletzt abgelegt"). The lists come with TRANS-2 and TRANS-7 (`SIDEBAR_LISTS` in `extensions.ts`); until
 * then "MEINE SCHUBLADEN" says "Noch keine Schublade." and "MIT MIR GETEILT" stays empty. "Neue Schublade" opens the
 * dialog of TRANS-2 (`ACTIONS.newDrawer`) and is locked while there is none.
 */
import { Plus, Settings } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router-dom'

import { ACTIONS, SIDEBAR_LISTS, SIDEBAR_PLACES, SIDEBAR_SECTIONS } from '../extensions'
import { useAuth } from '../state/auth'
import { Avatar } from './Avatar'
import { Logo } from './Logo'

const ENTRY = 'flex items-center gap-2.5 rounded-[9px] px-2.5 py-2 text-sm transition-colors '
const entryLook = ({ isActive }: { isActive: boolean }) => ENTRY + (isActive ? 'nn-chosen' : 'text-mist-300 hover:bg-ink-800 hover:text-mist-100')
/** The heading of a list: 11 px, semibold, in capitals (design system "Schrift"). */
const HEADING = 'm-0 px-2 pt-3 pb-1 text-[11px] font-semibold tracking-[0.07em] uppercase text-mist-500'

export function Sidebar({ onNavigate, width = 248 }: { onNavigate?: () => void; width?: number }) {
  const { t } = useTranslation()
  const { me } = useAuth()
  const shown = me?.display_name || me?.name || ''
  const newDrawer = ACTIONS.newDrawer
  return (
    <nav aria-label={t('app.mainMenu')} style={{ width }} className="flex h-full flex-col border-r border-ink-700 bg-ink-900">
      <div className="px-4 pt-4 pb-3">
        <NavLink to="/" onClick={onNavigate} aria-label={t('app.home')} className="inline-flex">
          <Logo size={28} withWordmark />
        </NavLink>
      </div>
      <div className="px-2.5 pb-2">
        <button
          type="button"
          className="nn-btn nn-btn-accent w-full"
          disabled={!newDrawer}
          onClick={() => {
            onNavigate?.()
            newDrawer?.()
          }}
          data-testid="sidebar-new-drawer"
        >
          <Plus className="h-4 w-4" strokeWidth={2.2} aria-hidden />
          {t('drawers.new')}
        </button>
      </div>
      <div className="nn-scroll min-h-0 flex-1 overflow-y-auto px-2" data-testid="sidebar-places">
        {SIDEBAR_PLACES.length > 0 && (
          <div className="flex flex-col gap-0.5 pb-1" data-testid="sidebar-top">
            {SIDEBAR_PLACES.map((place) => (
              <div key={place.key}>{place.render(onNavigate)}</div>
            ))}
          </div>
        )}
        <section aria-labelledby="sidebar-own" data-testid="sidebar-own">
          <h2 id="sidebar-own" className={HEADING}>
            {t('drawers.own')}
          </h2>
          {SIDEBAR_LISTS.own ? (
            SIDEBAR_LISTS.own()
          ) : (
            <p className="m-0 px-2 py-1 text-[13px] leading-[1.45] text-mist-500" data-testid="sidebar-own-empty">
              {t('drawers.noneYet')}
            </p>
          )}
        </section>
        <section aria-labelledby="sidebar-shared" className="pt-1" data-testid="sidebar-shared">
          <h2 id="sidebar-shared" className={HEADING}>
            {t('drawers.shared')}
          </h2>
          {SIDEBAR_LISTS.shared?.()}
        </section>
        {SIDEBAR_SECTIONS.map((section) => (
          <div key={section.key}>{section.render()}</div>
        ))}
      </div>
      <div className="border-t border-ink-700 p-2">
        <NavLink
          to="/settings"
          onClick={onNavigate}
          aria-label={`${shown} · ${t('nav.settings')}`}
          title={`${shown} · ${t('nav.settings')}`}
          className={entryLook}
          data-testid="sidebar-account"
        >
          <Avatar accountId={me?.id ?? 0} name={shown} stamp={me?.avatar} />
          {/* The gear says "settings"; the word stays only for screen readers and the tooltip. */}
          <span className="min-w-0 flex-1 truncate">{shown}</span>
          <Settings className="h-4 w-4 shrink-0" strokeWidth={1.8} aria-hidden data-testid="sidebar-gear" />
        </NavLink>
      </div>
    </nav>
  )
}
