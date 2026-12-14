/**
 * TRANS-12 docks onto the frame (`extensions.ts`), once, before the first render (`main.tsx`): the card "Dein Platz"
 * at the end of the profile, and over every page the part that tells the server the browser's time zone (the mails
 * of nextrans name days and times in it, TRANS-6 EC-5).
 */
import { createElement } from 'react'

import { ACCOUNT_SECTIONS, SHELL_PARTS } from '../extensions'
import { RoomCard } from './RoomCard'
import { ZoneReporter } from './zone'

let done = false

export function registerLimits(): void {
  if (done) return
  done = true
  ACCOUNT_SECTIONS.push({ key: 'room', render: () => createElement(RoomCard) })
  SHELL_PARTS.push({ key: 'zone', render: () => createElement(ZoneReporter) })
}

registerLimits()
