/**
 * Settings › Log: the card "Log" of the shared module log (`vendor/nexlog`, bauplaene/log 1.0.0), built from the ui
 * kit. nextrans hands it its client, its word for what it keeps and its way of writing a moment (the reader's own time,
 * as everywhere in nextrans).
 */
import { useTranslation } from 'react-i18next'

import { api } from '../../api/client'
import { formatMoment, formatTime } from '../../vendor/nexui'
import { LogCard as SharedLogCard } from '../../vendor/nexlog/LogCard'
import type { LogLine, LogRequest } from '../../vendor/nexlog/log'

const request: LogRequest = <T,>(path: string, init: Parameters<LogRequest>[1] = {}) => api<T>(path, init)

// The one form of a moment (ui 1.1.2, E65: "heute, 14:05", "24.02.2027, 14:05"); a log line keeps its seconds.
const when = (line: LogLine, language: string) => {
  if (!line.at) return line.time
  const at = new Date(line.at)
  return Number.isNaN(at.getTime()) ? line.time : `${formatMoment(at, language)}:${String(at.getSeconds()).padStart(2, '0')}`
}

export function LogCard() {
  const { t } = useTranslation()
  return <SharedLogCard request={request} base="/api/logs" things={t('settings.things')} thingsDative={t('settings.thingsDative')} when={when} clock={(iso, language) => formatTime(iso, language)} />
}
