/**
 * The browser's time zone, sent once per signed-in page load: the mails of nextrans ("läuft morgen ab") then name the
 * day and time as this person's clock shows them (TRANS-6 EC-5). Nothing is shown.
 */
import { useEffect } from 'react'

import { onAccountChange } from '../state/account'
import { meApi } from './api'

let sent = ''

// Another account in this tab tells the server its own zone again.
onAccountChange(() => {
  sent = ''
})

export function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone ?? ''
  } catch {
    return ''
  }
}

export function ZoneReporter(): null {
  useEffect(() => {
    const zone = browserZone()
    if (!zone || zone === sent) return
    sent = zone
    meApi.zone(zone).catch(() => {
      sent = ''
    })
  }, [])
  return null
}
