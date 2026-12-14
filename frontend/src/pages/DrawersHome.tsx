/**
 * The start while an account has no drawer (drawing "S-Leer", TRANS-1 AC-4): a dashed box in the middle with the
 * drawer, "Noch keine Schublade", the sentence what a drawer is, and "Erste Schublade anlegen", which opens the dialog
 * "Neue Schublade" of TRANS-2 (`ACTIONS.newDrawer` in `extensions.ts`). Until TRANS-2 sets it, the button is locked.
 * TRANS-2 puts its own page at the index (`FEATURE_ROUTES`) and shows this one while the list is empty.
 */
import { useTranslation } from 'react-i18next'

import { ACTIONS } from '../extensions'
import { useTitle } from '../lib/title'

/** The drawer with an arrow in and an arrow out, as in the drawing (24-grid, in the accent as text). */
function EmptyDrawer() {
  return (
    <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" aria-hidden className="text-accent-400">
      <path d="M5 10h14M5 10l-2 4M19 10l2 4" />
      <rect x="3" y="14" width="18" height="6" rx="2" />
      <path d="M9 3v5M7 6l2 2 2-2M15 8V3M13 5l2-2 2 2" />
    </svg>
  )
}

export function DrawersHome() {
  const { t } = useTranslation()
  useTitle(t('drawers.own'))
  const newDrawer = ACTIONS.newDrawer
  return (
    <div className="flex min-h-full items-center justify-center p-6 md:p-12" data-testid="drawers-home">
      <div className="flex w-full max-w-[520px] flex-col items-center gap-3.5 rounded-[16px] border-[1.5px] border-dashed border-ink-600 px-6 py-11 text-center md:px-10" data-testid="drawers-empty">
        <EmptyDrawer />
        <h1 className="m-0 text-lg font-semibold text-mist-100">{t('drawers.emptyTitle')}</h1>
        <p className="m-0 text-sm leading-[1.55] text-mist-500">{t('drawers.emptyText')}</p>
        <button type="button" className="nn-btn nn-btn-accent mt-1.5" disabled={!newDrawer} onClick={() => newDrawer?.()} data-testid="drawers-first">
          {t('drawers.first')}
        </button>
      </div>
    </div>
  )
}
