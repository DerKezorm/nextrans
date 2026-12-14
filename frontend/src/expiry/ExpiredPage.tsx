/**
 * The page "abgelaufen" (TRANS-6 AC-4, AC-7, drawing T-Abgelaufen): for whoever had the drawer, when it ran out, what
 * went with it and that nothing brings it back, with "Zu meinen Schubladen". The name as plain text (EC-13), the
 * moment on the reader's clock (EC-5).
 */
import { CalendarX2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'

import type { ExpiredDrawer } from '../drawers/api'
import { clock, shortDay } from '../drawers/time'
import { bytes } from '../lib/format'
import { Button } from '../vendor/nexui'
import { goneAlsoFor } from './words'

export function ExpiredPage({ expired }: { expired: ExpiredDrawer }) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const lang = i18n.language
  const moment = new Date(expired.expired_at)
  return (
    <div className="flex min-h-full flex-col items-center justify-center gap-3 p-8 text-center" data-testid="drawer-expired">
      <CalendarX2 className="h-10 w-10 text-mist-500" strokeWidth={1.6} aria-hidden />
      <h1 className="m-0 max-w-xl text-lg font-semibold text-mist-100 [overflow-wrap:anywhere]" data-testid="drawer-expired-title">
        {t('expiry.expiredTitle', { name: expired.name })}
      </h1>
      <p className="m-0 max-w-xl text-sm leading-6 text-mist-400" data-testid="drawer-expired-text">
        {t('expiry.expiredText', {
          count: expired.entries,
          day: shortDay(moment, lang),
          time: clock(moment, lang),
          size: bytes(expired.bytes, lang),
          alsoFor: goneAlsoFor(t, expired.people, expired.guest_link),
        })}
      </p>
      <Button kind="primary" icon="ArrowLeft" onClick={() => navigate('/')} testId="drawer-expired-back">
        {t('expiry.toDrawers')}
      </Button>
    </div>
  )
}
