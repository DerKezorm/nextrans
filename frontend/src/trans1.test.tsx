// @vitest-environment jsdom
/**
 * TRANS-1, the frame as the page shows it: the shell with the sidebar after the drawing (AC-2), the settings with the
 * way back and SERVER for the operator only (AC-3), the empty start word for word (AC-4), the sign-in for a visitor
 * without a session and the guest pages outside it (AC-6), the languages of the module sprachen (AC-7), and a session
 * that ends during the work (EC-7). The server's side is `backend/tests/test_trans1.py`.
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'

import App from './App'
import { SIGNED_OUT_EVENT } from './api/client'
import { ACTIONS, GUEST_ROUTES, SIDEBAR_LISTS } from './extensions'
import i18n, { BUILT_IN } from './i18n'
import { AuthProvider } from './state/auth'

const SENTENCE_DE =
  'Eine Schublade ist eine Übergabe auf Zeit. Leg Dateien darin ab, teile sie mit anderen auf diesem Server oder gib einen Link weiter. Wenn sie abläuft, ist alles darin von selbst weg.'

let role: 'member' | 'operator' = 'member'
let signedIn = true
let language = ''
let root: Root
let box: HTMLDivElement

const ME = () => ({
  id: 1, name: 'tester', display_name: 'Tester', email: 'tester@example.com', email_confirmed: true, sign_in: 'password', language,
  two_factor: false, two_factor_recovery_left: 0, version: '0.1.0', whats_new_seen: '0.1.0', theme: 'system', role,
})

function answer(path: string, init?: RequestInit): unknown {
  const url = path.split('?')[0]
  if (url === '/api/me/language' && init?.method === 'PUT') {
    language = (JSON.parse(String(init.body)) as { language: string }).language
    return ME()
  }
  const answers: Record<string, unknown> = {
    '/api/setup': { needs_setup: false, signed_in: signedIn, code_required: true, version: '0.1.0', min_password: 12 },
    '/api/auth/me': ME(),
    '/api/auth/methods': { password: true, providers: [], passkeys: false },
    '/api/locales': [
      { code: 'de', name: 'Deutsch', keys: 0, built_in: true, own: false },
      { code: 'en', name: 'English', keys: 0, built_in: true, own: false },
    ],
  }
  return answers[url]
}

beforeEach(async () => {
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  role = 'member'
  signedIn = true
  language = ''
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const found = answer(String(input), init)
      if (found === undefined && !signedIn) return new Response(JSON.stringify({ detail: { code: 'sign_in_required' } }), { status: 401, headers: { 'Content-Type': 'application/json' } })
      return new Response(JSON.stringify(found ?? []), { status: 200, headers: { 'Content-Type': 'application/json' } })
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
  vi.unstubAllGlobals()
  delete ACTIONS.newDrawer
  delete SIDEBAR_LISTS.own
  GUEST_ROUTES.length = 0
})

async function settle(): Promise<void> {
  for (let i = 0; i < 25; i++) await act(async () => await Promise.resolve())
}

function Where() {
  const location = useLocation()
  return <output data-testid="where">{location.pathname + location.search}</output>
}

async function open(at: string): Promise<void> {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[at]}>
        <AuthProvider>
          <App />
          <Where />
        </AuthProvider>
      </MemoryRouter>,
    ),
  )
  await settle()
}

const $ = (testId: string) => box.querySelector<HTMLElement>(`[data-testid="${testId}"]`)
const sidebar = () => box.querySelector<HTMLElement>('[data-testid="shell-sidebar"]')!
const where = () => $('where')!.textContent

describe('TRANS-1 the shell', () => {
  it('TRANS-1 AC-2: the sidebar has the mark with NEX TRANS at the top, the two lists, and the account with the gear at the bottom', async () => {
    await open('/')
    const side = sidebar()
    const mark = side.querySelector('a[href="/"]')!
    expect(mark.querySelector('svg')).not.toBeNull()
    expect(mark.textContent).toBe('NEXTRANS')
    expect(side.querySelector('[data-testid="sidebar-new-drawer"]')!.textContent).toBe('Neue Schublade')
    expect(side.querySelector('[data-testid="sidebar-own"] h2')!.textContent).toBe('Meine Schubladen')
    expect(side.querySelector('[data-testid="sidebar-own-empty"]')!.textContent).toBe('Noch keine Schublade.')
    expect(side.querySelector('[data-testid="sidebar-shared"] h2')!.textContent).toBe('Mit mir geteilt')
    const account = side.querySelector<HTMLAnchorElement>('[data-testid="sidebar-account"]')!
    expect(account.getAttribute('href')).toBe('/settings')
    expect(account.textContent).toContain('Tester')
    expect(account.querySelector('[data-testid="sidebar-gear"]')).not.toBeNull()
    // The account sits below the lists: the last part of the sidebar.
    const nav = side.querySelector('nav')!
    expect(nav.lastElementChild!.contains(account)).toBe(true)
  })

  it('TRANS-1 AC-2: the headings are in capitals as the drawing writes them', async () => {
    await open('/')
    expect(sidebar().querySelector('[data-testid="sidebar-own"] h2')!.className).toContain('uppercase')
    expect(sidebar().querySelector('[data-testid="sidebar-shared"] h2')!.className).toContain('uppercase')
  })

  it('TRANS-1 AC-2: the lists of a feature take the place of "Noch keine Schublade."', async () => {
    SIDEBAR_LISTS.own = () => <p data-testid="own-list">Urlaub</p>
    await open('/')
    expect(sidebar().querySelector('[data-testid="own-list"]')!.textContent).toBe('Urlaub')
    expect(sidebar().querySelector('[data-testid="sidebar-own-empty"]')).toBeNull()
  })

  it('TRANS-1 AC-2: the accent is Messing, light and dark (design system)', async () => {
    type Files = { readFileSync: (file: string, encoding: string) => string }
    const fsName = 'node:fs'
    const files = (await import(/* @vite-ignore */ fsName)) as Files
    const css = files.readFileSync('src/styles/index.css', 'utf-8').toLowerCase()
    for (const colour of ['#736d12', '#5f5a0d', '#d6cd5c']) expect(css).toContain(colour)
  })
})

describe('TRANS-1 the empty start', () => {
  it('TRANS-1 AC-4: "Noch keine Schublade", the sentence word for word, and "Erste Schublade anlegen"', async () => {
    await open('/')
    const empty = $('drawers-empty')!
    expect(empty.querySelector('h1')!.textContent).toBe('Noch keine Schublade')
    expect(empty.querySelector('p')!.textContent).toBe(SENTENCE_DE)
    expect($('drawers-first')!.textContent).toBe('Erste Schublade anlegen')
    expect(document.title).toBe('Meine Schubladen · nextrans')
  })

  it('TRANS-1 AC-4: the button opens "Neue Schublade" of TRANS-2, and is locked while there is none', async () => {
    await open('/')
    expect(($('drawers-first') as HTMLButtonElement).disabled).toBe(true)
    expect(($('sidebar-new-drawer') as HTMLButtonElement).disabled).toBe(true)
    act(() => root.unmount())
    root = createRoot(box)
    const opened = vi.fn()
    ACTIONS.newDrawer = opened
    await open('/')
    expect(($('drawers-first') as HTMLButtonElement).disabled).toBe(false)
    await act(async () => $('drawers-first')!.click())
    await act(async () => $('sidebar-new-drawer')!.click())
    expect(opened).toHaveBeenCalledTimes(2)
  })

  it('TRANS-1 AC-4: in English too', async () => {
    await i18n.changeLanguage('en')
    await open('/')
    expect($('drawers-empty')!.querySelector('h1')!.textContent).toBe('No drawer yet')
    expect($('drawers-first')!.textContent).toBe('Create your first drawer')
  })
})

describe('TRANS-1 the settings', () => {
  const groups = () => [...box.querySelectorAll('[data-testid="settings-nav"] [data-group]')].map((group) => group.getAttribute('data-group'))

  it('TRANS-1 AC-3: "‹ Zurück zu den Schubladen" at the top leads to the start', async () => {
    await open('/settings/profile')
    const back = $('settings-to-drawers')!
    expect(back.textContent).toBe('Zurück zu den Schubladen')
    expect(back.querySelector('svg')).not.toBeNull()
    const side = box.querySelector('[data-part="settings-side"]')!
    expect(side.firstElementChild).toBe(back)
    await act(async () => back.click())
    await settle()
    expect(where()).toBe('/')
    expect($('drawers-empty')).not.toBeNull()
  })

  it('TRANS-1 AC-3: a member sees only the own group and "Über nextrans"', async () => {
    await open('/settings/profile')
    expect(groups()).toEqual(['account'])
    expect($('settings-nav-about')!.textContent).toBe('Über nextrans')
  })

  it('TRANS-1 AC-3: the operator sees SERVER as well', async () => {
    role = 'operator'
    await open('/settings/profile')
    expect(groups()).toEqual(['account', 'server'])
  })

  it('TRANS-1 AC-3: a member who asks for a server area lands on the own settings, never in the area', async () => {
    await open('/settings/storage')
    expect(where()).toBe('/settings')
    expect($('settings-area-profile')).not.toBeNull()
    expect($('settings-area-storage')).toBeNull()
  })
})

describe('TRANS-1 sign-in', () => {
  it('TRANS-1 AC-6: a visitor without a session lands at the sign-in, with the way back', async () => {
    signedIn = false
    await open('/settings/profile')
    expect(where()).toBe('/login?next=%2Fsettings%2Fprofile')
    expect($('drawers-empty')).toBeNull()
  })

  it('TRANS-1 AC-6: the start as well', async () => {
    signedIn = false
    await open('/')
    expect(where()).toBe('/login?next=%2F')
  })

  it('TRANS-1 AC-6: a guest page of a link opens without a session and without the shell', async () => {
    signedIn = false
    GUEST_ROUTES.push({ path: 'g/:token', element: <p data-testid="guest-page">Abholen</p> })
    await open('/g/abc')
    expect(where()).toBe('/g/abc')
    expect($('guest-page')!.textContent).toBe('Abholen')
    expect(box.querySelector('[data-testid="shell-sidebar"]')).toBeNull()
  })

  it('TRANS-1 EC-7: a session that ends during the work asks for the sign-in again on the page, nothing half done', async () => {
    await open('/')
    expect($('drawers-empty')).not.toBeNull()
    await act(async () => {
      window.dispatchEvent(new CustomEvent(SIGNED_OUT_EVENT, { detail: { code: 'sign_in_required' } }))
    })
    await settle()
    // The page stays underneath; over it the sign-in of the module konten.
    const dialog = box.ownerDocument.querySelector('[role="dialog"]')!
    expect(dialog).not.toBeNull()
    expect(dialog.querySelector('input[type="password"]')).not.toBeNull()
  })
})

describe('TRANS-1 languages', () => {
  it('TRANS-1 AC-7: the built-in languages are those of the module sprachen, German and English', async () => {
    expect(BUILT_IN.map((entry) => entry.code)).toEqual(['de', 'en'])
    expect(BUILT_IN.map((entry) => entry.name)).toEqual(['Deutsch', 'English'])
  })

  it('TRANS-1 AC-7: the choice under Mein Konto lists them and switching works at once', async () => {
    await open('/settings/profile')
    const select = box.querySelector<HTMLSelectElement>('[data-testid="language-select"] select, select[data-testid="language-select"]')!
    const names = [...select.options].map((option) => option.textContent)
    expect(names).toContain('Deutsch')
    expect(names).toContain('English')
    expect(names).toHaveLength(3)
    await act(async () => {
      select.value = 'en'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await settle()
    expect(language).toBe('en')
    expect(i18n.language).toBe('en')
    expect($('settings-to-drawers')!.textContent).toBe('Back to the drawers')
  })
})
