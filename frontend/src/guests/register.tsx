/**
 * TRANS-10 and TRANS-11 dock on, once, before the first render (`main.tsx`): the pages of a link for guests
 * (`/g/<token>`) and of a mailbox (`/b/<token>`), outside the sign-in and the shell; the sections "Link für Gäste" and
 * "Briefkasten" in the share dialog; the link's state in the head of the drawer for its owner.
 */
import { DRAWER_HEAD_LINES } from '../drawers/slots'
import { GUEST_ROUTES } from '../extensions'
import { SHARE_SECTIONS } from '../sharing/slots'
import { GuestLinkPage } from './GuestLinkPage'
import { LinkLine, LinkSection } from './LinkSection'
import { MailboxPage } from './MailboxPage'
import { MailboxSection } from './MailboxSection'

let done = false

export function registerGuestLinks(): void {
  if (done) return
  done = true
  GUEST_ROUTES.push({ path: 'g/:token', element: <GuestLinkPage /> })
  GUEST_ROUTES.push({ path: 'b/:token', element: <MailboxPage /> })
  SHARE_SECTIONS.push({ key: 'guest-link', render: (drawer) => <LinkSection drawer={drawer} /> })
  SHARE_SECTIONS.push({ key: 'mailbox', render: (drawer) => <MailboxSection drawer={drawer} /> })
  DRAWER_HEAD_LINES.push({ key: 'guest-link', render: (drawer) => <LinkLine drawer={drawer} /> })
}

registerGuestLinks()
