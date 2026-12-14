/**
 * konten 1.4.0: after a provider that is not trusted with the second factor the server parks the sign-in and sends the
 * browser to `/login?step=code`, naming the second step as the password step's answer does: `passkey=1` the account
 * has passkeys (the button "Sign in with a passkey"), `code=0` a passkey alone without recovery codes (no code field).
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '../i18n'

vi.mock('../state/auth', async (original) => ({
  ...(await original<typeof import('../state/auth')>()),
  useAuth: () => ({
    me: null, status: 'signedOut', interrupted: null, ended: false, setMe: () => undefined,
    refresh: async () => null, signOut: async () => undefined, resume: () => undefined,
  }),
}))
vi.mock('../lib/passkeys', async (original) => ({
  ...(await original<typeof import('../lib/passkeys')>()),
  passkeysSupported: () => true,
  signInWithPasskey: vi.fn(),
}))

import { LoginPage } from './AuthPages'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement

beforeEach(async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ password: true, providers: [], passkeys: true }), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

async function open(address: string): Promise<{ passkey: boolean; code: boolean }> {
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={[address]}>
        <LoginPage />
      </MemoryRouter>,
    )
  })
  for (let i = 0; i < 6; i++) await act(async () => await Promise.resolve())
  const passkey = [...host.querySelectorAll('button')].some((button) => button.textContent?.includes('Sign in with a passkey'))
  return { passkey, code: host.querySelector('input[autocomplete="one-time-code"]') !== null }
}

describe('the second step after a provider', () => {
  it('asks the code alone where the account has no passkey', async () => {
    expect(await open('/login?step=code')).toEqual({ passkey: false, code: true })
  })

  it('offers the passkey beside the code where the account has one', async () => {
    expect(await open('/login?step=code&passkey=1')).toEqual({ passkey: true, code: true })
  })

  it('asks the passkey alone where it is the only second step and no code is left', async () => {
    expect(await open('/login?step=code&passkey=1&code=0')).toEqual({ passkey: true, code: false })
  })
})
