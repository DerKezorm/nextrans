/**
 * Server › General (plan "Einstellungen", "Allgemein"), the card nextrans has so far: "Sprachen" (the shared module
 * sprachen: built in, the operator's own as chips, the template, upload by code). The card "Grenzen" (largest file,
 * room per account, mailbox, longest duration) comes with TRANS-12. Built only from the ui kit.
 */
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'

import { clientFetch } from '../../api/client'
import { APP_NAME, own, templateTexts } from '../../i18n'
import { LanguagesCard as SharedLanguages } from '../../vendor/nexsprachen'

/** The page makes the template from its English texts and the words of every module (sprachen 1.1.0); after a change
 * the language menus ask the server again. */
export function LanguagesCard() {
  const { i18n } = useTranslation()
  const template = useMemo(() => templateTexts(), [])
  return <SharedLanguages app={APP_NAME} base="/api/locales" fetcher={clientFetch} template={template} onChange={own.forget} language={i18n.language} />
}
