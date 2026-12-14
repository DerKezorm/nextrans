/**
 * TRANS-7 docks onto the drawer's page and the shell, once, before the first render (`main.tsx`): "Teilen" in the
 * head, who has access under it, "Verlassen …" in the drawer's "…" for the people it is shared with, "Teilen …" in the
 * sidebar's menu of an own drawer, and over every page the dialogs "Verlassen" and "Teilen" (from the sidebar) and the
 * notice after a drawer that was open went away (EC-1).
 */
import { DRAWER_HEAD_BUTTONS, DRAWER_HEAD_LINES, DRAWER_MENU } from '../drawers/slots'
import { SHELL_BANNERS, SHELL_PARTS } from '../extensions'
import i18n from '../i18n'
import { SHARE_TEXTS } from '../vendor/nexteilen'
import { kitLanguageOf, ownTexts } from '../vendor/nexui'
import { AccessLine, LeaveHost, LostNotice, ShareButton, ShareHost } from './Share'
import { askLeave, askShare } from './state'

let done = false

export function registerSharing(): void {
  if (done) return
  done = true
  DRAWER_HEAD_BUTTONS.push({
    key: 'share',
    render: (drawer) => <ShareButton drawer={drawer} />,
  })
  DRAWER_HEAD_LINES.push({
    key: 'access',
    render: (drawer) => <AccessLine drawer={drawer} />,
  })
  DRAWER_MENU.push({
    key: 'leave',
    show: (drawer) => drawer.level !== 'owner',
    label: () => ownTexts('teilen', SHARE_TEXTS[kitLanguageOf(i18n.language)], i18n.language).terms.leaveMenu,
    run: (drawer) => askLeave(drawer),
  })
  // The head has "Teilen" as a button; the sidebar's menu of a drawer has it as an entry.
  DRAWER_MENU.push({
    key: 'share',
    sidebar: true,
    show: (drawer) => drawer.level === 'owner',
    label: () => ownTexts('teilen', SHARE_TEXTS[kitLanguageOf(i18n.language)], i18n.language).terms.shareMenu,
    run: (drawer) => askShare(drawer.id),
  })
  SHELL_PARTS.push({ key: 'leave', render: () => <LeaveHost /> }, { key: 'share', render: () => <ShareHost /> })
  SHELL_BANNERS.push({ key: 'lost', render: () => <LostNotice /> })
}

registerSharing()
