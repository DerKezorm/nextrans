/**
 * What each area of the settings shows, in the order of the plan "Einstellungen": only cards. The cards stay in their
 * files (`AccountTab`, `AppearanceArea`, `GeneralCards`, `DeviceParts`, `keyCards`, `SignInArea`, `MailArea`, `StorageArea`,
 * `AccountsTab`, `LogCard`, `AboutArea`); an area only picks them.
 */
import { AboutArea } from './AboutArea'
import { AccountsTab } from './AccountsTab'
import { AccountTab } from './AccountTab'
import { AppearanceArea } from './AppearanceArea'
import type { AreaSlug } from './areas'
import { ConnectionDevices, NoticeDevices } from './DeviceParts'
import { AllKeysCard, ApiKeysCard, InterfacesCard } from './keyCards'
import { LanguagesCard } from './GeneralCards'
import { LogCard } from './LogCard'
import { MailArea } from './MailArea'
import { NoticesArea } from '../../limits/NoticesArea'
import { SignInArea } from './SignInArea'
import { StorageArea } from './StorageArea'

export function AreaContent({ area }: { area: AreaSlug }) {
  switch (area) {
    case 'profile':
    case 'security':
      return <AccountTab part={area} />
    case 'appearance':
      return <AppearanceArea />
    case 'notices':
      // The mails first, then the notifications on the paired devices (module geraete, nextrans-ios SRV-12).
      return (
        <>
          <NoticesArea />
          <NoticeDevices />
        </>
      )
    case 'connections':
      // The iPhone and iPad app first (module geraete), then the API keys (module schluessel).
      return (
        <>
          <ConnectionDevices />
          <ApiKeysCard />
        </>
      )
    case 'general':
      return <LanguagesCard />
    case 'server-connections':
      return <InterfacesCard />
    case 'sign-in':
      return <SignInArea />
    case 'mail':
      return <MailArea />
    case 'storage':
      return <StorageArea />
    case 'accounts':
      // "API-Schlüssel aller Konten" after the accounts (plan "Einstellungen", Konten 4).
      return (
        <>
          <AccountsTab />
          <AllKeysCard />
        </>
      )
    case 'log':
      return <LogCard />
    case 'about':
      return <AboutArea />
  }
}
