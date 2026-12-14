/**
 * The cards of the shared key module (`vendor/nexschluessel`) in nextrans's places: "API-Schlüssel" under Mein Konto ›
 * Verbindungen, "Schnittstellen" under Server › Verbindungen, "API-Schlüssel aller Konten" under Server › Konten. Only
 * API keys: nextrans has no MCP and no AI tools. A key reads ("Nur lesen"), also puts files and folders in ("Lesen und
 * hochladen") or does everything its account does in the browser except settings ("Lesen und schreiben"), never more
 * than its account. The module brings words, order and sizes; nextrans hands it its client, its words for its rights
 * and its things, and the reader's own time.
 */
import { useTranslation } from 'react-i18next'

import { api } from '../../api/client'
import { useAuth } from '../../state/auth'
import { formatMoment } from '../../vendor/nexui'
import { AllKeysCard as SharedAllKeys, ApiKeysCard as SharedApiKeys, InterfacesCard as SharedInterfaces } from '../../vendor/nexschluessel'
import type { AppWords, KeyRequest } from '../../vendor/nexschluessel/schluessel'

const request: KeyRequest = <T,>(path: string, init: Parameters<KeyRequest>[1] = {}) => api<T>(path, init)

/** A moment in the one form of all nex apps (ui 1.1.2), in the reader's own time. */
const when = (iso: string, language: string) => formatMoment(iso, language)

const RIGHTS = ['read', 'upload', 'write'] as const

/** nextrans's words for its rights: "upload" reads too (the module's own word says "only"). */
function useKeyWords(): AppWords {
  const { t } = useTranslation()
  return {
    rights: Object.fromEntries(RIGHTS.map((right) => [right, t(`settings.keys.rights.${right}`)])),
    rightHints: Object.fromEntries(RIGHTS.map((right) => [right, t(`settings.keys.rightHints.${right}`)])),
  }
}

export function ApiKeysCard() {
  const { t, i18n } = useTranslation()
  const { me } = useAuth()
  const words = useKeyWords()
  return <SharedApiKeys request={request} words={words} things={t('settings.things')} thingsDative={t('settings.thingsDative')} operator={me?.role === 'operator'} language={i18n.language} when={when} />
}

export function InterfacesCard() {
  const { i18n } = useTranslation()
  return <SharedInterfaces request={request} language={i18n.language} />
}

export function AllKeysCard() {
  const { i18n } = useTranslation()
  const words = useKeyWords()
  return <SharedAllKeys request={request} words={words} language={i18n.language} when={when} />
}
