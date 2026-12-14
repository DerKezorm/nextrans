/**
 * The iPhone and iPad app (the shared module geraete, nextrans-ios): the card "Geräte" under Mein Konto › Verbindungen
 * (before the API keys) and the page `/app-connect` the app opens in the system's sign-in sheet. The operator's part for
 * one account stands in the dialog "Verwalten" of Server › Konten (`AccountsTab.tsx`); the switches "App" and "Neue
 * Geräte" sit in the card "Schnittstellen" under Server › Verbindungen (module schluessel). The kinds of notification
 * per device are the card "Mitteilungen auf deinen Geräten" under Mein Konto › Hinweise, after the mails (SRV-12).
 */
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router-dom'

import { Logo } from '../../components/Logo'
import { ThemeSwitcher } from '../../components/ThemeSwitcher'
import { useAuth } from '../../state/auth'
import { AppConnectPage, DevicePushCard, DevicesCard } from '../../vendor/nexgeraete'
import { areaPath } from './areas'
import { DEVICES_BASE, SERVER_CONNECTIONS, deviceRequest } from './deviceRequest'

/** Mein Konto › Verbindungen: every paired iPhone and iPad, and "iPhone oder iPad verbinden". */
export function ConnectionDevices() {
  const { i18n } = useTranslation()
  const { me } = useAuth()
  return (
    <DevicesCard
      request={deviceRequest}
      base={DEVICES_BASE}
      app="nextrans"
      language={i18n.language}
      operator={me?.role === 'operator'}
      serverHref={SERVER_CONNECTIONS}
    />
  )
}

/** Mein Konto › Hinweise, after "Hinweise per Mail": the kinds of notification per device, only ticks. The card hides
 * itself while the operator has the app switched off. */
export function NoticeDevices() {
  const { t, i18n } = useTranslation()
  return (
    <DevicePushCard request={deviceRequest} base={DEVICES_BASE} app="nextrans" language={i18n.language} connectionsHref={areaPath('connections')}>
      <p className="m-0 text-sm leading-5 text-[var(--nexui-text-muted)]" data-testid="notice-devices-hint">
        {t('notices.devices')}
      </p>
    </DevicePushCard>
  )
}

function frame(card: ReactNode): ReactNode {
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex items-center justify-between px-5 py-4">
        <Logo size={32} withWordmark />
        <ThemeSwitcher />
      </header>
      <main className="flex flex-1 items-start justify-center px-4 pt-[6vh] pb-10">{card}</main>
    </div>
  )
}

/** `/app-connect`: behind nextrans's sign-in (`SignedIn` in `App.tsx` leads to it and back), the module asks
 * "nextrans-App mit deinem Konto verbinden?". Nothing happens without the click. */
export function AppConnectRoute() {
  const { i18n } = useTranslation()
  const { me } = useAuth()
  const location = useLocation()
  return (
    <AppConnectPage
      request={deviceRequest}
      base={DEVICES_BASE}
      app="nextrans"
      scheme="nextrans"
      account={me ? { name: me.display_name || me.name, login: me.name } : null}
      language={i18n.language}
      search={location.search}
      frame={frame}
    />
  )
}
