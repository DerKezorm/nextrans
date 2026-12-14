/**
 * TRANS-6 docks onto a drawer's page (`drawers/slots.ts`), once, before the first render (`main.tsx`): "Ablauf …"
 * (TRANS-14) in the drawer's "…" (head and sidebar) for its owner, and the dialog over every page. The band and the page
 * "abgelaufen" stand in the drawer's page itself.
 */
import i18n from '../i18n'
import { createElement } from 'react'

import { DRAWER_MENU } from '../drawers/slots'
import { SHELL_PARTS } from '../extensions'
import { ExtendHost } from './ExtendDialog'
import { openExtend } from './extendState'

let done = false

export function registerExpiry(): void {
  if (done) return
  done = true
  DRAWER_MENU.push({
    key: 'extend',
    show: (drawer) => drawer.level === 'owner',
    label: () => i18n.t('expiry.menu'),
    run: (drawer) => openExtend(drawer.id),
  })
  SHELL_PARTS.push({ key: 'extend', render: () => createElement(ExtendHost) })
}

registerExpiry()
