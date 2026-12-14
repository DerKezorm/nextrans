// @vitest-environment jsdom
/**
 * Mein Konto › Verbindungen › "API-Schlüssel" in nextrans (the module schluessel): the card with nextrans's words for
 * its three rights, making a key through nextrans's own client (with its tab), the key shown once, revoking; the
 * operator's list of every key with the same words; "Schnittstellen" under Server › Verbindungen.
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'

import i18n from './i18n'
import { AllKeysCard, ApiKeysCard, InterfacesCard } from './pages/settings/keyCards'
import { AuthProvider } from './state/auth'
import { NexuiLanguage } from './vendor/nexui'

type Call = { path: string; method: string; body: unknown; headers: Record<string, string> }

const SECRET = 'ntr_' + 'Q'.repeat(43)
const ME = {
  id: 1, name: 'kim', display_name: 'Kim', email: '', email_confirmed: true, sign_in: 'password', language: 'de', role: 'member',
  two_factor: false, two_factor_recovery_left: 0, version: '0.1.0', whats_new_seen: '0.1.0', theme: 'system',
}

let root: Root
let box: HTMLDivElement
let calls: Call[]
let keys: Record<string, unknown>[]
let interfaces: { api: boolean }

function key(id: number, extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id, kind: 'api', name: `Widget ${id}`, right: 'upload', options: {}, areas: null, prefix: 'ntr_Ab' + id,
    created_at: '2026-12-10T09:00:00+00:00', last_used_at: null, expires_at: '2027-03-10T09:00:00+00:00',
    expired: false, expiring: false, blocked: false, legacy: null, program: false, ...extra,
  }
}

function listing(): unknown {
  return {
    app: 'nextrans', api: interfaces.api, mcp: null, programs: false, api_path: '/api', mcp_path: null, keys_wait: false, warn_days: 7,
    address: 'https://nextrans.example.com',
    kinds: [{
      id: 'api', prefix: 'ntr_', creatable: true, editable: true, rights: ['read', 'upload', 'write'], default_right: 'read', options: [],
      areas: null, areas_required: false, expiry_days: [30, 90, 365, null], default_days: 90, default_days_by_right: {}, max_keys: 20,
      name_max: 100, programs_count: false, retired_options: [],
    }],
    keys,
  }
}

function answer(path: string, method: string, body: unknown): [number, unknown] {
  if (path === '/api/auth/me') return [200, ME]
  if (path === '/api/connections/keys' && method === 'POST') {
    const made = key(9, { name: (body as { name: string }).name, right: (body as { right: string }).right })
    keys = [made, ...keys]
    return [201, { key: made, secret: SECRET }]
  }
  if (path === '/api/connections/keys') return [200, listing()]
  if (path.startsWith('/api/connections/keys/') && method === 'DELETE') {
    keys = keys.filter((found) => `/api/connections/keys/${found.id}` !== path)
    return [204, null]
  }
  if (path === '/api/connections/admin/keys') {
    return [200, { keys: [{ ...key(3), prefix: undefined, account: { id: 2, name: 'ben', display_name: 'Ben', out: false }, extra: {} }] }]
  }
  if (path === '/api/connections/interfaces' && method === 'PUT') {
    interfaces = { ...interfaces, ...(body as object) }
    return [200, interfaces]
  }
  if (path === '/api/connections/interfaces') return [200, interfaces]
  return [404, { detail: { code: 'not_found', message: 'Not found.' } }]
}

beforeEach(async () => {
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  calls = []
  keys = [key(1)]
  interfaces = { api: true }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const path = String(input).split('?')[0]
      const method = init.method ?? 'GET'
      const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined
      calls.push({ path, method, body, headers: (init.headers ?? {}) as Record<string, string> })
      const [status, found] = answer(path, method, body)
      return new Response(status === 204 ? null : JSON.stringify(found), { status, headers: { 'Content-Type': 'application/json' } })
    }),
  )
  box = document.createElement('div')
  document.body.append(box)
  root = createRoot(box)
  await i18n.changeLanguage('de')
})

afterEach(() => {
  act(() => root.unmount())
  box.remove()
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
})

async function settle(): Promise<void> {
  for (let i = 0; i < 20; i++) await act(async () => await Promise.resolve())
}

async function show(node: React.ReactNode): Promise<void> {
  await act(async () =>
    root.render(
      <AuthProvider>
        <MemoryRouter>
          <NexuiLanguage language="de">{node}</NexuiLanguage>
        </MemoryRouter>
      </AuthProvider>,
    ),
  )
  await settle()
}

const find = <T extends Element = HTMLElement>(selector: string) => document.querySelector<T>(selector)

function click(element: Element | null): void {
  expect(element).not.toBeNull()
  act(() => (element as HTMLElement).click())
}

function type(input: HTMLInputElement, value: string): void {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

describe('the card "API-Schlüssel" under Mein Konto › Verbindungen', () => {
  it('lists the keys with nextrans\'s word for their right', async () => {
    await show(<ApiKeysCard />)
    const card = find('section[data-card="api-keys"]')!
    expect(card.textContent).toContain('API-Schlüssel')
    expect(card.textContent).toContain('Widget 1')
    expect(card.textContent).toContain('Lesen und hochladen')
    expect(card.textContent).not.toContain('Nur hochladen')
    // No areas: a key reaches what its account reaches, the list says nothing about them.
    expect(card.textContent).not.toContain('alles')
    expect([...card.querySelectorAll('input')].map((input) => input.value)).toContain('https://nextrans.example.com/api')
  })

  it('offers the three rights with what each reaches, and makes a key through nextrans\'s client', async () => {
    await show(<ApiKeysCard />)
    click(find('[data-testid="api-keys-new"]'))
    const dialog = find('[data-testid="key-dialog"]')!
    expect(['read', 'upload', 'write'].map((right) => find(`[data-testid="key-right-${right}"]`)!.textContent)).toEqual([
      'Nur lesen', 'Lesen und hochladen', 'Lesen und schreiben',
    ])
    expect(dialog.textContent).toContain('Schubladen und Dateien auflisten und herunterladen.')
    expect(dialog.textContent).not.toContain('KI-Werkzeuge')
    click(find('[data-testid="key-right-upload"]'))
    expect(dialog.textContent).toContain('Dazu Dateien und Ordner in Schubladen legen, die du bearbeiten darfst.')
    type(find<HTMLInputElement>('[data-testid="key-name"]')!, 'KDE-Widget')
    click(find('[data-testid="key-submit"]'))
    await settle()
    const sent = calls.find((call) => call.method === 'POST')!
    expect(sent.path).toBe('/api/connections/keys')
    expect(sent.body).toMatchObject({ kind: 'api', name: 'KDE-Widget', right: 'upload', days: 90 })
    expect(sent.headers['X-Nextrans-Client']).toMatch(/^[A-Za-z0-9_-]{8,64}$/)
    expect(find<HTMLInputElement>('[data-testid="key-secret"] input')!.value).toBe(SECRET)
    expect(find<HTMLInputElement>('[data-testid="key-header"] input')!.value).toBe(`Authorization: Bearer ${SECRET}`)
    click(find('[data-testid="key-done"]'))
    await settle()
    expect(document.body.textContent).not.toContain(SECRET)
    expect(find('section[data-card="api-keys"]')!.textContent).toContain('KDE-Widget')
  })

  it('revokes a key after asking', async () => {
    await show(<ApiKeysCard />)
    click(find('[data-testid="key-revoke"]'))
    expect(find('[data-testid="key-revoke-dialog"]')!.textContent).toContain('„Widget 1“ widerrufen?')
    click(find('[data-testid="key-revoke-dialog"] button[type="submit"]'))
    await settle()
    expect(calls.some((call) => call.method === 'DELETE' && call.path === '/api/connections/keys/1')).toBe(true)
    expect(find('section[data-card="api-keys"]')!.textContent).not.toContain('Widget 1')
  })

  it('says so while the operator has switched the interface off', async () => {
    interfaces = { api: false }
    await show(<ApiKeysCard />)
    expect(find('section[data-card="api-keys"]')!.textContent).toContain('Der Betreiber hat die Programmschnittstelle abgeschaltet.')
  })
})

describe('the operator\'s cards', () => {
  it('"API-Schlüssel aller Konten" names account, key and nextrans\'s word for the right', async () => {
    await show(<AllKeysCard />)
    const card = find('section[data-card="all-api-keys"]')!
    expect(card.textContent).toContain('Ben')
    expect(card.textContent).toContain('Lesen und hochladen')
  })

  it('"Schnittstellen" has only the switch for the API, a box to tick', async () => {
    await show(<InterfacesCard />)
    const api = find<HTMLInputElement>('[data-testid="interfaces-api"]')!
    expect(api.type).toBe('checkbox')
    expect(find('[data-testid="interfaces-mcp"]')).toBeNull()
    click(api)
    await settle()
    expect(calls.find((call) => call.method === 'PUT')).toMatchObject({ path: '/api/connections/interfaces', body: { api: false } })
  })
})
