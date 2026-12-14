/**
 * The band "Läuft morgen ab" in a drawer (TRANS-6 AC-1, AC-6): from a day before its moment, for the owner with
 * "Verlängern", for the people it is shared with without. A drawer given a day or less has none (EC-1, the server
 * sends no `notice_at`). Day and time on the clock of the person looking (EC-5).
 */
import { CalendarClock, TriangleAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { DrawerDetail } from '../drawers/api'
import { useNow } from '../drawers/store'
import { clock, shortDay } from '../drawers/time'
import { Button } from '../vendor/nexui'
import { openExtend } from './extendState'

export function ExpiryBand({ drawer }: { drawer: DrawerDetail }) {
  const { t, i18n } = useTranslation()
  const now = useNow()
  // A drawer that stays has no band (TRANS-14 AC-21).
  if (!drawer.notice_at || drawer.expires_at === null) return null
  const moment = new Date(drawer.expires_at)
  if (now < new Date(drawer.notice_at).getTime() || now >= moment.getTime()) return null
  const lang = i18n.language
  return (
    <div
      role="status"
      className="mx-4 mt-3 flex flex-wrap items-center gap-3 rounded-[12px] border border-warn-500/40 bg-warn-500/10 px-4 py-2.5 text-sm leading-5 sm:mx-6"
      data-testid="expiry-band"
    >
      <TriangleAlert className="h-4 w-4 shrink-0 text-warn-500" strokeWidth={2} aria-hidden />
      <p className="m-0 min-w-0 flex-1 text-mist-200">
        <strong className="font-semibold text-warn-500">{t('expiry.bandTitle')}</strong>
        {t('expiry.band', { day: shortDay(moment, lang), time: clock(moment, lang) })}
      </p>
      {drawer.level === 'owner' && (
        <Button kind="secondary" size="sm" icon={CalendarClock} onClick={() => openExtend(drawer.id)} testId="expiry-band-extend">
          {t('expiry.extend')}
        </Button>
      )}
    </div>
  )
}
