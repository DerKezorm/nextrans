/**
 * The adapter to the module's security boxes (konten 1.4.0): the number of passkeys from `me` (every second factor has
 * recovery codes, a passkey alone too), an account without a password marked as such.
 */
import { describe, expect, it } from 'vitest'

import type { Me } from '../../api/client'
import { securityAccount } from './SecurityBoxes'

const ME: Me = {
  id: 1, name: 'tester', display_name: 'Tester', email: 'tester@example.com', role: 'member', sign_in: 'password',
  language: '', two_factor: false, two_factor_recovery_left: 9, version: '0.1.0', whats_new_seen: '0.1.0',
} as Me

describe('securityAccount', () => {
  it('hands the number of passkeys and the codes left to the module', () => {
    const account = securityAccount({ ...ME, passkeys: 2, factor_state: 'passkey' })
    expect(account.passkeys).toBe(2)
    expect(account.recoveryLeft).toBe(9)
    expect(account.factorState).toBe('passkey')
    expect(account.withPassword).toBe(true)
  })

  it('counts no passkeys where an older server names none, and knows an account without a password', () => {
    const account = securityAccount({ ...ME, sign_in: 'oidc' })
    expect(account.passkeys).toBe(0)
    expect(account.withPassword).toBe(false)
    expect('totpWithoutPassword' in account || 'codesWithoutApp' in account).toBe(false)
  })
})
