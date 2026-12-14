// @vitest-environment jsdom
/**
 * TRANS-10, the link for guests as the pages show it: the owner's section "Link für Gäste" in the share dialog (AC-1,
 * AC-5, AC-8, AC-13, EC-6, EC-12, EC-15, EC-16), the link's state in the head (AC-9), and the guest's page `/g/<token>`
 * without, with and behind a password, used up, gone and expired (AC-2, AC-3, AC-4, AC-7, AC-9, AC-10, AC-12, EC-2,
 * EC-3, EC-5, EC-7, EC-8, EC-11, EC-13, EC-18, EC-19). The server's side is `backend/tests/test_trans10.py`.
 */
import { act } from 'react'

import { ANNA, ME, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import type { EntryRow } from './drawers/api'
import './guests/register'

type FakeLink = { token: string; password: string | null; limit: number | null; visits: Map<string, boolean> }

/** The server's part of TRANS-10 for the stand-in: one link per drawer, visits by key, a pickup once a file arrived. */
class Guests {
  allowed = true
  https = true
  links = new Map<number, FakeLink>()
  gone = new Set<string>()
  expired = new Set<string>()
  made = 0
  keys = 0
  /** Links whose last place under the limit another visit holds right now (the server's 409 ``guest_busy``). */
  busy = new Set<string>()

  constructor(public page: Page) {}

  picked(link: FakeLink): number {
    return [...link.visits.values()].filter(Boolean).length
  }

  usedUp(link: FakeLink): boolean {
    return link.limit !== null && this.picked(link) >= link.limit
  }

  view(drawerId: number) {
    const link = this.links.get(drawerId)
    return {
      allowed: this.allowed,
      https: this.https,
      link: link ? { url: `https://abholen.example.com/g/${link.token}`, readable: true, password: link.password !== null, limit: link.limit, picked: this.picked(link), used_up: this.usedUp(link) } : null,
    }
  }

  state(drawerId: number) {
    const link = this.links.get(drawerId)
    return link ? { limit: link.limit, picked: this.picked(link), used_up: this.usedUp(link), allowed: this.allowed } : null
  }

  owner(method: string, drawer: FakeDrawer, body: unknown): [number, unknown] {
    if (drawer.level !== 'owner') return [403, { detail: { code: 'owner_only' } }]
    if (method === 'GET') return [200, this.view(drawer.id)]
    if (method === 'POST') {
      if (!this.https) return [409, { detail: { code: 'guest_needs_https' } }]
      if (!this.links.has(drawer.id)) this.links.set(drawer.id, { token: `token-${++this.made}-abcdefghijklmnopqrstuv`, password: null, limit: null, visits: new Map() })
      return [200, this.view(drawer.id)]
    }
    const link = this.links.get(drawer.id)
    if (!link) return [404, { detail: { code: 'not_found' } }]
    if (method === 'DELETE') {
      this.gone.add(link.token)
      this.links.delete(drawer.id)
      return [204, null]
    }
    const given = body as { password?: string | null; limit?: number | null }
    if ('password' in given) {
      if (given.password === '') return [422, { detail: { code: 'invalid_input' } }]
      link.password = given.password ?? null
    }
    if ('limit' in given) {
      if (given.limit !== null && (!Number.isInteger(given.limit) || (given.limit ?? 0) < 1)) return [422, { detail: { code: 'invalid_input' } }]
      link.limit = given.limit ?? null
    }
    return [200, this.view(drawer.id)]
  }

  find(token: string): { drawer: FakeDrawer; link: FakeLink } | null {
    for (const [drawerId, link] of this.links) {
      const drawer = this.page.server.drawers.find((row) => row.id === drawerId)
      if (link.token === token && drawer) return { drawer, link }
    }
    return null
  }

  pageOf(drawer: FakeDrawer, link: FakeLink, key: string) {
    return {
      key,
      ticket: `ticket-${key}`,
      name: drawer.name,
      owner: drawer.owner,
      expires_at: drawer.expires_at,
      limit: link.limit,
      picked: this.picked(link),
      counted: link.visits.get(key) ?? false,
      entries: drawer.entries.map((entry) => ({ id: entry.id, parent_id: entry.parent_id, kind: entry.kind, name: entry.name, size: entry.size, created_at: entry.created_at, missing: entry.missing })),
    }
  }

  guest(method: string, url: URL, body: unknown, named = ''): [number, unknown] | undefined {
    const one = /^\/api\/g\/([^/]+)(\/visit|\/ready)?$/.exec(url.pathname)
    if (one && (one[2] === '/visit') !== (method === 'POST')) return [405, { detail: { code: 'method' } }]
    if (!one) return undefined
    const token = decodeURIComponent(one[1])
    if (this.expired.has(token)) return [410, { detail: { code: 'guest_expired' } }]
    const found = this.find(token)
    if (!found) return [404, { detail: { code: 'guest_gone' } }]
    const { drawer, link } = found
    // The key comes in the header, never in the address (F7).
    if (url.searchParams.has('v')) return [403, { detail: { code: 'guest_visit' } }]
    if (one[2] === '/ready') {
      const key = named
      if (!link.visits.has(key)) return [403, { detail: { code: 'guest_visit' } }]
      if (link.visits.get(key)) return [200, { ticket: `ticket-${key}` }]
      if (this.usedUp(link)) return [410, { detail: { code: 'guest_used_up', name: drawer.name, owner: drawer.owner, limit: link.limit } }]
      return this.busy.has(link.token) ? [409, { detail: { code: 'guest_busy', limit: link.limit } }] : [200, { ticket: `ticket-${key}` }]
    }
    if (!one[2]) {
      const key = named
      return link.visits.has(key) ? [200, this.pageOf(drawer, link, key)] : [403, { detail: { code: 'guest_visit' } }]
    }
    const given = body as { key: string; password?: string }
    if (link.password !== null) {
      if (given.password === undefined) return [401, { detail: { code: 'guest_password', owner: drawer.owner } }]
      if (given.password !== link.password) return [401, { detail: { code: 'guest_password_wrong' } }]
    }
    const key = link.visits.has(given.key) ? given.key : `visit-key-${++this.keys}-abcdefgh`
    if (this.usedUp(link) && !link.visits.get(key)) return [410, { detail: { code: 'guest_used_up', name: drawer.name, owner: drawer.owner, limit: link.limit } }]
    if (!link.visits.has(key)) link.visits.set(key, false)
    return [200, this.pageOf(drawer, link, key)]
  }

  /** The last byte of a download went out (the server's `on_end`): the visit of the key counts (EC-19). */
  arrived(href: string): void {
    const url = new URL(href, 'http://localhost')
    const token = decodeURIComponent(url.pathname.split('/')[3])
    const key = (url.searchParams.get('t') ?? '').replace(/^ticket-/, '')
    const found = this.find(token)
    if (found?.link.visits.has(key)) found.link.visits.set(key, true)
  }
}

let page: Page
let guests: Guests
let fetched: string[]
let written: string[]

function language(...wanted: string[]): void {
  Object.defineProperty(navigator, 'languages', { value: wanted, configurable: true })
}

async function start(): Promise<void> {
  page = await makePage()
  guests = new Guests(page)
  const answer = page.server.answer.bind(page.server)
  page.server.answer = (method, path, body) => {
    const own = /^\/api\/drawers\/(\d+)\/guest-link$/.exec(path)
    if (own) {
      const drawer = page.server.drawers.find((row) => row.id === Number(own[1]))
      return drawer ? guests.owner(method, drawer, body) : [404, { detail: { code: 'not_found' } }]
    }
    return answer(method, path, body)
  }
  const detail = page.server.detail.bind(page.server)
  page.server.detail = (drawer) => ({ ...detail(drawer), guest_link: guests.links.has(drawer.id), guest_link_state: drawer.level === 'owner' ? guests.state(drawer.id) : null })
  const inner = page.server.fetch
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost')
      const method = init?.method ?? 'GET'
      const failure = page.server.failures.get(`${method} ${url.pathname}`)
      const named = new Headers(init?.headers).get('X-Nextrans-Guest') ?? ''
      const found = failure ? ([failure.status, { detail: { code: failure.code } }] as [number, unknown]) : guests.guest(method, url, init?.body ? JSON.parse(String(init.body)) : null, named)
      page.server.failures.delete(`${method} ${url.pathname}`)
      if (!found) return inner(input, init)
      page.server.calls.push({ method, path: url.pathname + url.search, body: init?.body ? JSON.parse(String(init.body)) : null, headers: {} })
      return new Response(found[0] === 204 ? null : JSON.stringify(found[1]), { status: found[0], headers: { 'Content-Type': 'application/json' } })
    }),
  )
}

beforeEach(async () => {
  windowWidth(false)
  window.sessionStorage.clear()
  window.localStorage.clear()
  language('de-DE', 'de')
  fetched = []
  written = []
  Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (text: string) => void written.push(text) }, configurable: true })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    if (this.hasAttribute('download')) fetched.push(this.getAttribute('href') ?? '')
  })
  await start()
})

afterEach(() => {
  page.close()
  window.history.pushState({}, '', '/')
  vi.restoreAllMocks()
})

const text = (testId: string) => page.$(testId)?.textContent ?? ''
const patches = () => page.server.calls.filter((call) => call.method === 'PATCH' && call.path.endsWith('/guest-link'))

function drawerWith(partial: Partial<FakeDrawer> = {}): FakeDrawer {
  const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien', ...partial })
  return drawer
}

async function openDialog(drawer: FakeDrawer): Promise<void> {
  await page.open(`/d/${drawer.id}`)
  await page.click(page.$('drawer-share'))
}

/** A guest's tab: the address of the page, then the page. */
async function visit(token: string): Promise<void> {
  window.history.pushState({}, '', `/g/${token}`)
  await page.open(`/g/${token}`)
}

/** The page anew on the same server: a reload in the same tab keeps the tab's key (EC-18), a new tab or a later visit
 * starts without. */
async function reopen(token: string, sameTab: boolean): Promise<void> {
  const drawers = page.server.drawers
  const kept: [string, string][] = []
  for (let index = 0; index < window.sessionStorage.length; index++) {
    const key = window.sessionStorage.key(index)!
    kept.push([key, window.sessionStorage.getItem(key)!])
  }
  const old = guests
  page.close()
  window.sessionStorage.clear()
  await start()
  page.server.drawers = drawers
  old.page = page
  guests = old
  if (sameTab) for (const [key, value] of kept) window.sessionStorage.setItem(key, value)
  await visit(token)
}

const newTab = (token: string) => reopen(token, false)
const reload = (token: string) => reopen(token, true)

function linkFor(drawer: FakeDrawer, partial: Partial<FakeLink> = {}): FakeLink {
  const link: FakeLink = { token: `token-${drawer.id}-abcdefghijklmnopqrstuvwx`, password: null, limit: null, visits: new Map(), ...partial }
  guests.links.set(drawer.id, link)
  return link
}

function filled(): { drawer: FakeDrawer; files: Record<string, EntryRow> } {
  const drawer = drawerWith({ owner: ANNA })
  const fotos = page.server.addEntry(drawer, { name: 'Fotos', kind: 'folder' })
  const strand = page.server.addEntry(drawer, { name: 'strand.jpg', size: 2_097_152, parent_id: fotos.id })
  const plan = page.server.addEntry(drawer, { name: 'Reiseplan.pdf', size: 524_288 })
  const kaputt = page.server.addEntry(drawer, { name: 'alt.mov', size: 9_000_000, missing: true })
  return { drawer, files: { fotos, strand, plan, kaputt } }
}

describe('Link für Gäste im Teilen-Dialog', () => {
  it('TRANS-10 AC-1, AC-8: the owner creates the one link, copies it, sees "Gilt bis …" and the state; the module\'s own part stays out', async () => {
    const drawer = drawerWith()
    await openDialog(drawer)
    const section = page.$('guest-link')!
    expect(section.querySelector('h3')?.textContent).toBe('Link für Gäste')
    expect(text('guest-link-text')).toBe('Wer den Link hat, kann „Urlaub Kroatien“ ohne Konto ansehen und herunterladen.')
    expect(page.$('share-guest')).toBeNull()
    // After the sentence about inviting, where the module's part would stand.
    expect(page.$('share-invite')!.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await page.click(page.$('guest-link-make'))
    expect(guests.links.size).toBe(1)
    const url = page.$('guest-link-url')!
    expect(url.querySelector('input')!.value).toContain('https://abholen.example.com/g/token-1-')
    await page.click(url.querySelector('button'))
    expect(written).toEqual([`https://abholen.example.com/g/${guests.links.get(drawer.id)!.token}`])
    expect(text('guest-link-state')).toBe('Noch nicht abgeholt')
    expect((page.$('guest-link-password') as HTMLInputElement).checked).toBe(false)
    expect((page.$('guest-link-limit') as HTMLInputElement).checked).toBe(false)
    expect(text('guest-link-valid')).toMatch(/^Gilt bis .+, so lange wie die Schublade\.$/)
    expect(text('guest-link-revoke')).toContain('Link widerrufen')
    // Extending the drawer moves the link's day with it (AC-8).
    const before = text('guest-link-valid')
    drawer.expires_at = new Date(new Date(drawer.expires_at!).getTime() + 7 * 86_400_000).toISOString()
    await page.click(page.$('guest-link-limit'))
    expect(text('guest-link-valid')).not.toBe(before)
    expect(text('drawer-guest-link')).toBe('Link für Gäste aktiv · 0 von 3 Abholungen')
  })

  it('TRANS-10 EC-15: a double click on "Link erstellen" makes one link', async () => {
    const drawer = drawerWith()
    await openDialog(drawer)
    const make = page.$('guest-link-make')!
    await act(async () => {
      make.click()
      make.click()
    })
    await page.settle()
    expect(guests.links.size).toBe(1)
    expect(page.$$('guest-link-url')).toHaveLength(1)
  })

  it('TRANS-10 AC-5, EC-6: revoking asks, the link stops at once, a new one gets a new address', async () => {
    const drawer = drawerWith()
    const old = linkFor(drawer)
    await openDialog(drawer)
    await page.click(page.$('guest-link-revoke'))
    expect(text('guest-link-revoke-ask')).toContain('Link widerrufen?')
    await page.click(page.$('guest-link-revoke-ask')!.querySelector('button[type="submit"]'))
    expect(guests.links.size).toBe(0)
    expect(page.$('guest-link-url')).toBeNull()
    expect(page.$('guest-link-make')).not.toBeNull()
    await page.click(page.$('guest-link-make'))
    const fresh = guests.links.get(drawer.id)!
    expect(fresh.token).not.toBe(old.token)
    expect(page.$('guest-link-url')!.querySelector('input')!.value).toContain(fresh.token)
    expect(guests.gone.has(old.token)).toBe(true)
  })

  it('TRANS-10 AC-13, EC-12: password and limit hold at once; an empty password, 0 and 1,5 are not taken; a limit at the state means used up', async () => {
    const drawer = drawerWith()
    const link = linkFor(drawer, { limit: 3 })
    link.visits.set('a', true).set('b', true)
    await openDialog(drawer)
    expect(text('guest-link-state')).toBe('2 von 3 abgeholt')
    // An empty password is refused on the page.
    await page.click(page.$('guest-link-password'))
    await page.click(page.$('guest-link-password-save'))
    expect(text('guest-link')).toContain('Gib ein Passwort ein.')
    expect(patches()).toHaveLength(0)
    await page.type(page.$('guest-link-password-field'), 'geheim-123')
    await page.click(page.$('guest-link-password-save'))
    expect(link.password).toBe('geheim-123')
    expect(patches().at(-1)!.body).toEqual({ password: 'geheim-123' })
    expect((page.$('guest-link-password') as HTMLInputElement).checked).toBe(true)
    // Limits that are no whole number from 1.
    for (const wrong of ['0', '1,5', '']) {
      await page.type(page.$('guest-link-limit-field'), wrong)
      await act(async () => page.$('guest-link-limit-field')!.dispatchEvent(new FocusEvent('focusout', { bubbles: true })))
      await page.settle()
      expect(text('guest-link-limit-wrong')).toBe('Nur ganze Zahlen ab 1.')
    }
    expect(patches()).toHaveLength(1)
    // Down to the state: used up.
    await page.type(page.$('guest-link-limit-field'), '2')
    await act(async () => page.$('guest-link-limit-field')!.dispatchEvent(new FocusEvent('focusout', { bubbles: true })))
    await page.settle()
    expect(link.limit).toBe(2)
    expect(text('guest-link-state')).toContain('2 von 2 abgeholt')
    expect(text('guest-link-used-up')).toBe('Aufgebraucht')
    // Taking password and limit away.
    await page.click(page.$('guest-link-password'))
    await page.click(page.$('guest-link-limit'))
    expect(link.password).toBeNull()
    expect(link.limit).toBeNull()
    expect(text('guest-link-state')).toBe('2-mal abgeholt')
  })

  it('TRANS-10 EC-16: "Bearbeiten" and "Lesen" see no section and cannot reach the link', async () => {
    for (const level of ['edit', 'read'] as const) {
      const drawer = drawerWith({ level, owner: ANNA })
      linkFor(drawer)
      await page.open(`/d/${drawer.id}`)
      if (page.$('drawer-share')) await page.click(page.$('drawer-share'))
      expect(page.$('guest-link')).toBeNull()
      expect(page.$('drawer-guest-link')).toBeNull()
      page.close()
      await start()
    }
  })

  it('TRANS-10 AC-11, AC-14: switched off by the operator the section is gone; without https "Link erstellen" is off and says why', async () => {
    const drawer = drawerWith()
    guests.https = false
    await openDialog(drawer)
    expect((page.$('guest-link-make') as HTMLButtonElement).disabled).toBe(true)
    expect(text('guest-link-https')).toContain('https-Adresse')
    page.close()
    await start()
    guests.allowed = false
    await openDialog(page.server.addDrawer({ name: 'Zweite' }))
    expect(page.$('share-dialog')).not.toBeNull()
    expect(page.$('guest-link')).toBeNull()
  })

  it('TRANS-10 EC-11: names stay plain text in the dialog', async () => {
    const drawer = drawerWith({ name: '<img src=x onerror=alert(1)> 🎉' })
    await openDialog(drawer)
    expect(text('guest-link-text')).toContain('„<img src=x onerror=alert(1)> 🎉“')
    expect(page.$('guest-link')!.querySelector('img')).toBeNull()
  })
})

describe('Gastseite', () => {
  it('TRANS-10 AC-2, AC-7, EC-3, EC-14: the open page without a password, nobody\'s name, missing files grey and without buttons', async () => {
    const { drawer, files } = filled()
    const link = linkFor(drawer)
    await visit(link.token)
    expect(page.$('guest-open')).not.toBeNull()
    expect(text('guest-owner')).toBe('Anna gibt dir')
    expect(text('guest-name')).toBe('Urlaub Kroatien')
    expect(text('guest-summary')).toBe('3 Einträge · 2,5 MB')
    expect(text('guest-until')).toMatch(/^Abholbar bis /)
    expect(page.$('guest-left')).toBeNull()
    expect(text('guest-all')).toBe('Alles herunterladen (ZIP, 2,5 MB)')
    expect(text('guest-footer')).toBe('Anna sieht, dass ein Gast abgeholt hat.')
    const rows = page.$$('guest-row')
    expect(rows.map((row) => row.querySelector('[title]')?.getAttribute('title'))).toEqual(['Fotos', 'alt.mov', 'Reiseplan.pdf'])
    expect(rows[0].textContent).toContain('Öffnen')
    expect(rows[2].textContent).toContain('Herunterladen')
    expect(rows[1].textContent).toContain('Datei fehlt')
    expect(rows[1].querySelector('button')).toBeNull()
    // No way into the app: no sidebar, no account, no link anywhere else (AC-7).
    expect(page.$('sidebar')).toBeNull()
    expect(document.querySelectorAll('a[href]')).toHaveLength(0)
    expect(document.body.textContent).not.toContain('Tester')
    // Into a folder and its ZIP, a file downloaded.
    await page.click(rows[0].querySelector('[data-testid="guest-row-open"]'))
    expect(text('guest-folder')).toBe('Fotos')
    expect(text('guest-back')).toContain('Zurück zu „Urlaub Kroatien“')
    await page.click(page.$('guest-all'))
    const key = window.sessionStorage.getItem(`nextrans.visit.${link.token}`)!
    // The key goes in the header, the address carries the ticket the server gave before the download (F7).
    expect(fetched).toEqual([`/api/g/${link.token}/zip?t=ticket-${key}&folder=${files.fotos.id}`])
    expect(page.server.calls.filter((call) => call.path.includes('/api/g/')).every((call) => !call.path.includes(key))).toBe(true)
    await page.click(page.$('guest-back'))
    await page.click(page.$$('guest-row')[2].querySelector('[data-testid="guest-row-download"]'))
    expect(fetched.at(-1)).toBe(`/api/g/${link.token}/files/${files.plan.id}?t=ticket-${key}`)
    // A file put in after the link was made shows on the next visit (EC-3); a deleted one is gone.
    page.server.addEntry(drawer, { name: 'neu.txt', size: 10 })
    drawer.entries = drawer.entries.filter((entry) => entry !== files.plan)
    await newTab(link.token)
    const names = page.$$('guest-row').map((row) => row.querySelector('[title]')?.getAttribute('title'))
    expect(names).toContain('neu.txt')
    expect(names).not.toContain('Reiseplan.pdf')
  })

  it('TRANS-10 AC-3, EC-1: with a password only the password first; a wrong one says so, the right one opens', async () => {
    const { drawer } = filled()
    const link = linkFor(drawer, { password: 'sommer-2026' })
    await visit(link.token)
    expect(page.$('guest-open')).toBeNull()
    expect(text('guest-password-owner')).toBe('Anna gibt dir etwas')
    expect(text('guest-password')).toContain('Mit Passwort geschützt')
    expect(text('guest-password')).toContain('Anna hat dir das Passwort auf anderem Weg gegeben.')
    expect(text('guest-password')).not.toContain('Urlaub Kroatien')
    await page.type(page.$('guest-password-field'), 'winter')
    await page.click(page.$('guest-password-open'))
    expect(text('guest-password')).toContain('Das Passwort stimmt nicht.')
    // Braked by the server (EC-1): the page says to wait.
    page.server.failures.set(`POST /api/g/${link.token}/visit`, { status: 429, code: 'too_many_attempts' })
    await page.type(page.$('guest-password-field'), 'herbst')
    await page.click(page.$('guest-password-open'))
    expect(text('guest-password-problem')).toBe('Zu viele Versuche. Warte einen Moment und versuch es dann noch einmal.')
    await page.type(page.$('guest-password-field'), 'sommer-2026')
    await page.click(page.$('guest-password-open'))
    expect(text('guest-name')).toBe('Urlaub Kroatien')
  })

  it('TRANS-10 AC-4, AC-9, EC-7, EC-8, EC-18, EC-19: a limit of 3 with visits; a reload is the same visit, a new tab another', async () => {
    const { drawer, files } = filled()
    const link = linkFor(drawer, { limit: 3 })
    // Visit 1 only looks (EC-8), visit 2 breaks off before the end (EC-19): neither counts.
    await visit(link.token)
    expect(text('guest-left')).toBe('noch 3 von 3 Abholungen')
    expect(text('guest-footer')).toBe('Jede Abholung zählt einmal, egal wie viele Dateien. Anna sieht, dass ein Gast abgeholt hat.')
    await newTab(link.token)
    await page.click(page.$$('guest-row')[2].querySelector('[data-testid="guest-row-download"]'))
    expect(guests.picked(link)).toBe(0)
    // Visit 3 downloads to the end: one pickup, however many files (AC-9).
    await newTab(link.token)
    await page.click(page.$('guest-all'))
    await page.click(page.$$('guest-row')[2].querySelector('[data-testid="guest-row-download"]'))
    for (const href of fetched.slice(-2)) guests.arrived(href)
    expect(guests.picked(link)).toBe(1)
    // A reload in the same tab is the same visit (EC-18) and shows the new count.
    await reload(link.token)
    expect(text('guest-left')).toBe('noch 2 von 3 Abholungen')
    expect(page.server.calls.filter((call) => call.path.endsWith('/visit')).at(-1)!.body).toMatchObject({ key: expect.stringMatching(/^visit-key-3/) })
    // Two more visits use up the rest; the last one may go on downloading (EC-7).
    await newTab(link.token)
    await page.click(page.$('guest-all'))
    guests.arrived(fetched.at(-1)!)
    await newTab(link.token)
    await page.click(page.$('guest-all'))
    guests.arrived(fetched.at(-1)!)
    expect(guests.usedUp(link)).toBe(true)
    await reload(link.token)
    expect(page.$('guest-open')).not.toBeNull()
    await page.click(page.$$('guest-row')[2].querySelector('[data-testid="guest-row-download"]'))
    expect(fetched.at(-1)).toContain(`/files/${files.plan.id}`)
    expect(text('guest-left')).toBe('noch 0 von 3 Abholungen')
    // A new visit sees "aufgebraucht" (AC-4).
    await newTab(link.token)
    expect(page.$('guest-open')).toBeNull()
    expect(text('guest-used-up-name')).toBe('Urlaub Kroatien')
    expect(text('guest-used-up')).toContain('Dieser Link ist aufgebraucht')
    expect(text('guest-used-up-text')).toBe('Er durfte 3-mal abgeholt werden, das ist passiert. Frag Anna nach einem neuen Link.')
    expect(document.body.textContent).not.toContain('Reiseplan.pdf')
  })

  it('TRANS-10 AC-4: with the last place taken by another visit the page says "gerade belegt" and starts nothing; used up meanwhile it says "aufgebraucht"', async () => {
    const { drawer, files } = filled()
    const link = linkFor(drawer, { limit: 1 })
    await visit(link.token)
    guests.busy.add(link.token)
    await page.click(page.$$('guest-row')[2].querySelector('[data-testid="guest-row-download"]'))
    expect(fetched).toEqual([])
    expect(text('guest-busy')).toBe('Gerade holt jemand anderes über diesen Link ab, und mehr Abholungen sind nicht frei. Versuch es gleich noch einmal.')
    // Free again: the download starts and the note goes.
    guests.busy.clear()
    await page.click(page.$('guest-all'))
    expect(fetched.at(-1)).toContain('/zip')
    expect(page.$('guest-busy')).toBeNull()
    // Another visit picked up meanwhile: this one hears "aufgebraucht" instead of a download that fails.
    link.visits.set('visit-key-other-abcdefgh', true)
    await page.click(page.$$('guest-row')[2].querySelector('[data-testid="guest-row-download"]'))
    expect(fetched.filter((href) => href.includes(`/files/${files.plan.id}`))).toEqual([])
    expect(text('guest-used-up')).toContain('Dieser Link ist aufgebraucht')
    expect(text('guest-used-up-text')).toBe('Er durfte einmal abgeholt werden, das ist passiert. Frag Anna nach einem neuen Link.')
  })

  it('TRANS-10 AC-9: the owner sees the state in the head', async () => {
    const drawer = drawerWith({ owner: ME })
    const link = linkFor(drawer, { limit: 3 })
    link.visits.set('a', true)
    await page.open(`/d/${drawer.id}`)
    expect(text('drawer-guest-link')).toBe('Link für Gäste aktiv · 1 von 3 Abholungen')
  })

  it('TRANS-10 EC-2, EC-5: an expired, revoked or unknown link says only that', async () => {
    const { drawer } = filled()
    const link = linkFor(drawer)
    guests.expired.add(link.token)
    await visit(link.token)
    expect(text('guest-expired-text')).toBe('Dieser Link ist abgelaufen.')
    expect(document.body.textContent).not.toContain('Urlaub Kroatien')
    expect(document.body.textContent).not.toContain('Zu meinen Schubladen')
    expect(document.querySelectorAll('a[href], button')).toHaveLength(0)
    await newTab('erfunden-abcdefghijklmnopqrstuvwxyz')
    expect(text('guest-gone-text')).toBe('Dieser Link gilt nicht mehr.')
    expect(document.body.textContent).not.toContain('Urlaub Kroatien')
  })

  it('TRANS-10 AC-10: the page speaks the browser\'s language, not one stored before', async () => {
    const { drawer } = filled()
    const link = linkFor(drawer)
    window.localStorage.setItem('nextrans.language', 'de')
    language('en-US', 'en')
    await visit(link.token)
    expect(text('guest-owner')).toBe('Anna gives you')
    expect(text('guest-all')).toBe('Download everything (ZIP, 2.5 MB)')
    language('de-AT', 'de')
    await newTab(link.token)
    expect(text('guest-owner')).toBe('Anna gibt dir')
  })

  it('TRANS-10 EC-13: "Abholbar bis" stands in the guest\'s own zone (Tokyo)', async () => {
    const { drawer } = filled()
    // Friday 11 December 2026, 11:30 UTC: 20:30 in Tokyo.
    drawer.expires_at = '2026-12-11T11:30:00Z'
    const link = linkFor(drawer)
    const Real = Intl.DateTimeFormat
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(function (locales?: string | string[], options?: Intl.DateTimeFormatOptions) {
      return new Real(locales, { ...options, timeZone: options?.timeZone ?? 'Asia/Tokyo' })
    } as unknown as typeof Intl.DateTimeFormat)
    await visit(link.token)
    expect(text('guest-until')).toBe('Abholbar bis Fr, 11.12., 20:30')
  })

  it('TRANS-10 EC-11: names of drawer, files and owner as plain text, long ones cut with the full name to hover', async () => {
    const long = 'Sehr langer Name '.repeat(12)
    const drawer = drawerWith({ name: `<img src=x onerror=alert(1)>\nZeile 🎉`, owner: { id: 9, name: '<b>Eve</b>', avatar: null, gone: false } })
    page.server.addEntry(drawer, { name: '<script>alert(1)</script>.txt', size: 10 })
    page.server.addEntry(drawer, { name: long, size: 10 })
    const link = linkFor(drawer)
    await visit(link.token)
    expect(text('guest-name')).toBe('<img src=x onerror=alert(1)>\nZeile 🎉')
    expect(page.$('guest-name')!.getAttribute('title')).toBe('<img src=x onerror=alert(1)>\nZeile 🎉')
    expect(page.$('guest-name')!.className).toContain('truncate')
    expect(text('guest-owner')).toBe('<b>Eve</b> gibt dir')
    expect(document.querySelector('main img, main script, main b')).toBeNull()
    const longRow = page.$$('guest-row').find((row) => row.textContent?.includes('Sehr langer'))!
    expect(longRow.querySelector(`[title="${long}"]`)!.className).toContain('truncate')
  })

  it('TRANS-10 AC-12: on a phone "Alles herunterladen (ZIP)" stands on top with the hint, file downloads as a symbol', async () => {
    windowWidth(true)
    const { drawer } = filled()
    const link = linkFor(drawer)
    await visit(link.token)
    const all = page.$('guest-all')!
    expect(all.textContent).toBe('Alles herunterladen (ZIP)')
    expect(all.compareDocumentPosition(page.$('guest-list')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(text('guest-phone-hint')).toBe('Bilder und Videos kannst du vor dem Laden ansehen: tippe darauf.')
    const download = page.$$('guest-row')[2].querySelector('[data-testid="guest-row-download"]')!
    expect(download.getAttribute('aria-label')).toBe('„Reiseplan.pdf“ herunterladen')
  })
})
