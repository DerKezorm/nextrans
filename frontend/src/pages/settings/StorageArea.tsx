/**
 * Server › Storage and backups: the cards "Speicher" and "Sicherung" of the shared module sicherung
 * (`vendor/nexsicherung`) over its routes (`/api/server/storage`). nextrans hands the module its sentence of what a
 * backup holds (TRANS-1 AC-5: accounts, drawers, shares and links, never the files), the count of an entry (its
 * accounts; drawers, shares and links once their features count them) and its way of writing a moment (the reader's
 * own time, as everywhere in nextrans). Between the two, nextrans's own cards of TRANS-12 (`limits/LimitsCards.tsx`):
 * the band at 90 %, the sentence about drawers that ran out, "Grenzen" and "Adresse für Gäste".
 */
import { useTranslation } from 'react-i18next'

import { tabId } from '../../api/client'
import { useAuth } from '../../state/auth'
import { BackupCard, StorageCard } from '../../vendor/nexsicherung/StorageArea'
import { makeSicherungApi, type Entry } from '../../vendor/nexsicherung/sicherung'
import { formatMoment, languageOf } from '../../vendor/nexui'
import { ExpiredGoSentence, GuestAddressCard, LimitsCard, NearlyFullBand } from '../../limits/LimitsCards'
import { useServerLimits } from '../../limits/useServerLimits'

/** nextrans's own client for the module: every request names its tab (changes are refused without it). */
const api = makeSicherungApi((path, init) => {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  headers.set('X-Nextrans-Client', tabId())
  return fetch(path, { ...init, headers })
}, '/api/server/storage')

const number = (value: unknown) => (typeof value === 'number' ? value : 0)

export function StorageArea() {
  const { t, i18n } = useTranslation()
  const { me } = useAuth()
  const facts = (entry: Entry) => (entry.facts && 'accounts' in entry.facts ? t('server.countAccounts', { count: number(entry.facts.accounts) }) : null)
  const props = {
    app: 'nextrans',
    things: t('settings.things'),
    holds: t('server.backupHolds'),
    api,
    password: me?.sign_in === 'password',
    facts,
    language: languageOf(i18n.language),
    when: (iso: string, language: string) => formatMoment(iso, language),
  }
  const { found, setFound, failed } = useServerLimits()
  return (
    <>
      {found && <NearlyFullBand limits={found} />}
      <StorageCard {...props} />
      <ExpiredGoSentence />
      {found && <LimitsCard limits={found} onSaved={setFound} />}
      {found && <GuestAddressCard limits={found} onSaved={setFound} />}
      {failed && (
        <p role="alert" className="m-0 text-sm text-bad-500">
          {t('errors.network')}
        </p>
      )}
      <BackupCard {...props} />
    </>
  )
}
