/** nextrans's side of the operator's account list of the shared account module (konten 0.3.9, 1.1.0): what its server can do,
 * its own act at its fixed place, and its rows as the module knows them. */
import type { AccountRow } from '../../api/client'
import { avatarUrl } from '../../lib/avatar'
import { capsOf, type AccountCaps, type ListedAccount, type OwnAction } from '../../vendor/nexkonten/konten'

/** What nextrans's server can do for the operator: its own switches of before and, since konten 1.1.0, the standard ones
 * of every app and its features (`capsOf`: no storage limit, no Immich in nextrans; "KI erlaubt" waits for nextrans in
 * the module.s table). */
export const APP_CAPS: AccountCaps = capsOf('nextrans', {
  rename: true,
  emailRemove: true,
  resetLink: true,
  factorReset: true,
  signOut: true,
  unlink: true,
})

/** nextrans's own acts in the dialog "Manage": none. */
export const APP_OWN_ACTIONS: readonly OwnAction[] = []

/** One row of nextrans's answer as the module's list knows it (the names of the interface stay). */
export function listedOf(row: AccountRow, ownId: number | undefined): ListedAccount {
  return {
    id: row.id,
    username: row.name,
    displayName: row.display_name,
    email: row.email,
    emailConfirmed: row.email_confirmed,
    emailDuplicate: row.email_duplicate,
    operator: row.role === 'operator',
    self: row.id === ownId,
    hasPassword: row.has_password,
    authenticator: row.two_factor,
    passkeys: row.passkeys ?? 0,
    providers: row.providers.map((provider) => ({ id: provider.id, label: provider.label })),
    blocked: row.blocked,
    blockedAt: row.blocked_at,
    locked: row.locked,
    deletedAt: row.deleted_at,
    purgeAt: row.purge_at,
    lastSeenAt: row.last_seen_at,
    picture: avatarUrl(row.id, row.avatar),
  }
}
