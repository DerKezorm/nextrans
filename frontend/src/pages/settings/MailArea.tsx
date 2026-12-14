/**
 * Server › Mail (plan "Einstellungen", Mail): the card "Mail" of the shared post module (`vendor/nexpost`, post
 * 1.1.0) over its routes (`/api/server/mail`), with nextrans's sentence of every mail it sends and the reader's own
 * time. The fields, the test mail with nextrans's logo and the lines of what went out come from the module.
 */
import { useTranslation } from 'react-i18next'

import { api } from '../../api/client'
import { MailCard } from '../../vendor/nexpost/MailCard'
import { formatMoment } from '../../vendor/nexui'
import type { PostRequest } from '../../vendor/nexpost/mailserver'

const request: PostRequest = <T,>(path: string, init: Parameters<PostRequest>[1] = {}) => api<T>(path, init)

export function MailArea() {
  const { t, i18n } = useTranslation()
  return <MailCard request={request} subtitle={t('server.mailHint')} senderPlaceholder="trans@example.com" language={i18n.language} when={(iso, language) => formatMoment(iso, language)} />
}
