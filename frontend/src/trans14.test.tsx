// @vitest-environment jsdom
/**
 * TRANS-14, a drawer that stays as the pages show it: the choice in "Neue Schublade" with its days (AC-1, AC-2, AC-14,
 * EC-8, EC-18), the chip in the head (AC-6, EC-1, EC-9), "∞" in the sidebar (AC-7, EC-19), "Dein Platz" (AC-8), the
 * dialog "Ablauf" with the question before files go (AC-9, AC-12, AC-13, EC-7, EC-8, EC-19), the time of the link and
 * the mailbox with "Verlängern" (AC-15, AC-16, EC-8, EC-17), the guest's page (AC-18) and a phone (EC-20). The server's
 * side is `backend/tests/test_trans14.py`.
 */
import { ANNA, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import './guests/register'

let page: Page

// Thursday, 10 December 2026, 20:30 on this browser's clock.
const NOW = new Date(2026, 11, 10, 20, 30, 12)
const DAY = 86_400_000

type Until = { until: string | null }
/** The owner's side of the link and the mailbox, as far as their time goes. */
const guests = { link: new Map<number, Until>(), box: new Map<number, Until>() }

function ownerSide(method: string, path: string, body: unknown): [number, unknown] | undefined {
  const found = /^\/api\/drawers\/(\d+)\/(guest-link|mailbox)(\/extend)?$/.exec(path)
  if (!found) return undefined
  const drawer = page.server.drawers.find((row) => row.id === Number(found[1]))
  if (!drawer) return [404, { detail: { code: 'not_found' } }]
  if (drawer.level !== 'owner') return [403, { detail: { code: 'owner_only' } }]
  const isLink = found[2] === 'guest-link'
  const rows = isLink ? guests.link : guests.box
  const view = () => {
    const row = rows.get(drawer.id)
    return isLink
      ? { allowed: true, https: true, link: row ? { url: 'https://abholen.example.com/g/token', readable: true, password: false, limit: null, picked: 0, used_up: false, until: row.until } : null }
      : { allowed: true, https: true, suggest: 5 * 1024 ** 3, box: row ? { url: 'https://abholen.example.com/b/token', readable: true, limit: 5 * 1024 ** 3, used: 0, password: false, until: row.until } : null }
  }
  if (found[3] && method === 'POST') {
    const days = (body as { days: number }).days
    const row = rows.get(drawer.id)
    if (!row) return [404, { detail: { code: 'not_found' } }]
    const moment = new Date(Date.now() + days * DAY)
    moment.setSeconds(0, 0)
    row.until = moment.toISOString()
    return [200, view()]
  }
  if (method === 'POST' && !rows.has(drawer.id)) {
    const moment = new Date(Date.now() + 30 * DAY)
    moment.setSeconds(0, 0)
    rows.set(drawer.id, { until: drawer.content_days ? moment.toISOString() : null })
  }
  return [200, view()]
}

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  windowWidth(false)
  // The guest's page speaks the browser's language.
  Object.defineProperty(navigator, 'languages', { value: ['de-DE', 'de'], configurable: true })
  guests.link.clear()
  guests.box.clear()
  page = await makePage()
  const answer = page.server.answer.bind(page.server)
  page.server.answer = (method, path, body) => ownerSide(method, path, body) ?? answer(method, path, body)
})

afterEach(() => {
  page.close()
  vi.useRealTimers()
})

const text = (testId: string) => page.$(testId)?.textContent ?? ''
const checked = (testId: string) =>
  [...page.$(testId)!.querySelectorAll('button')].map((button) => [button.textContent, button.disabled, button.getAttribute('aria-checked')])

function staying(partial: Partial<FakeDrawer> = {}): FakeDrawer {
  return page.server.addDrawer({ name: 'Fotos Familie', content_days: 7, ...partial })
}

async function openNew(): Promise<void> {
  await page.open('/')
  await page.click(page.$('sidebar-new-drawer'))
}

async function openExpiry(drawer: FakeDrawer): Promise<void> {
  await page.open(`/d/${drawer.id}`)
  await page.click(page.$('drawer-more'))
  const item = [...page.$('drawer-menu')!.querySelectorAll('[role="menuitem"]')].find((entry) => entry.textContent === 'Ablauf …')
  await page.click(item ?? null)
}

describe('TRANS-14 "Neue Schublade"', () => {
  it('TRANS-14 AC-1: the choice stands above the chips, the whole drawer runs out as before', async () => {
    await openNew()
    expect(checked('new-drawer-kind')).toEqual([
      ['Die ganze Schublade läuft ab', false, 'true'],
      ['Die Schublade bleibt, der Inhalt läuft ab', false, 'false'],
    ])
    expect(page.$('new-drawer-duration')).not.toBeNull()
    expect(text('new-drawer-sentence')).toBe('Läuft am Donnerstag, 17.12.2026 um 20:30 ab. Danach ist alles darin endgültig weg; einen Tag vorher bekommst du einen Hinweis.')
  })

  it('TRANS-14 AC-2: a drawer that stays, its days and the sentence; "Anlegen" sends the days, no expiry', async () => {
    await openNew()
    await page.click(page.$('new-drawer-kind-content'))
    expect(page.$('new-drawer-duration')).toBeNull()
    expect(page.$('new-drawer')!.textContent).toContain('Inhalt verschwindet nach')
    expect(checked('new-drawer-content')).toEqual([
      ['1 Tag', false, 'false'],
      ['7 Tage', false, 'true'],
      ['30 Tage', false, 'false'],
      ['Eigene Anzahl Tage …', false, 'false'],
    ])
    expect(text('new-drawer-sentence')).toBe('Die Schublade bleibt. Jede Datei verschwindet 7 Tage nach dem Ablegen endgültig, ohne Hinweis vorher.')
    await page.click(page.$('new-drawer-content-1'))
    expect(text('new-drawer-sentence')).toBe('Die Schublade bleibt. Jede Datei verschwindet 1 Tag nach dem Ablegen endgültig, ohne Hinweis vorher.')
    await page.click(page.$('new-drawer-content-own'))
    await page.type(page.$('new-drawer-content-days'), '12')
    expect(text('new-drawer-sentence')).toContain('12 Tage nach dem Ablegen')
    await page.click(page.$('new-drawer-create'))
    const sent = page.server.calls.find((call) => call.method === 'POST' && call.path === '/api/drawers')!.body as Record<string, unknown>
    expect(sent.content_days).toBe(12)
    expect('expires_at' in sent && sent.expires_at !== undefined).toBe(false)
    const made = page.server.drawers.at(-1)!
    expect(made.content_days).toBe(12)
    expect(made.expires_at).toBeNull()
  })

  it.each(['', '0', '-3', '1,5', '1.5', 'abc', '<script>alert(1)</script>', '91'])(
    'TRANS-14 AC-14, EC-18: "%s" as own number of days is not taken',
    async (value) => {
      await openNew()
      await page.click(page.$('new-drawer-kind-content'))
      await page.click(page.$('new-drawer-content-own'))
      await page.type(page.$('new-drawer-content-days'), value)
      expect((page.$('new-drawer-create') as HTMLButtonElement).disabled).toBe(true)
      expect(page.$('new-drawer-sentence')).toBeNull()
      if (value) expect(page.$('new-drawer')!.textContent).toContain('Gib eine ganze Zahl Tage von 1 bis 90 ein.')
      expect(page.$('new-drawer')!.querySelector('script')).toBeNull()
    },
  )

  it('TRANS-14 EC-8: a double click on "Anlegen" makes one drawer', async () => {
    await openNew()
    await page.click(page.$('new-drawer-kind-content'))
    page.server.hold.add('POST /api/drawers')
    await page.click(page.$('new-drawer-create'))
    await page.click(page.$('new-drawer-create'))
    expect(page.server.count('POST', '/api/drawers')).toBe(1)
  })

  it('TRANS-14 EC-17: a chip beyond the longest duration cannot be chosen', async () => {
    page.server.limits.longest_days = 14
    await openNew()
    await page.click(page.$('new-drawer-kind-content'))
    expect(checked('new-drawer-content').map((chip) => chip[1])).toEqual([false, false, true, false])
  })
})

describe('TRANS-14 the drawer that stays', () => {
  it('TRANS-14 AC-6, AC-21: the head says after how long its contents go, never orange, no band', async () => {
    const drawer = staying()
    page.server.addEntry(drawer, { name: 'Hafen.jpg', size: 1000 })
    await page.open(`/d/${drawer.id}`)
    expect(text('drawer-chip')).toBe('Inhalt verschwindet nach 7 Tagen')
    expect(page.$('drawer-chip')!.hasAttribute('data-soon')).toBe(false)
    expect(page.$('expiry-band')).toBeNull()
    expect(page.$('drawer-entries')?.textContent ?? '').not.toContain('Noch')
  })

  it('TRANS-14 AC-6: one day says "nach 1 Tag", on a phone too', async () => {
    windowWidth(true)
    const drawer = staying({ content_days: 1 })
    await page.open(`/d/${drawer.id}`)
    expect(text('drawer-chip')).toBe('Inhalt verschwindet nach 1 Tag')
  })

  it('TRANS-14 EC-1, EC-9: who reads sees the chip, an empty drawer stays, no "Ablauf …"', async () => {
    const drawer = staying({ level: 'read', owner: ANNA })
    await page.open(`/d/${drawer.id}`)
    expect(text('drawer-chip')).toBe('Inhalt verschwindet nach 7 Tagen')
    expect(page.$('drawer-menu')?.textContent ?? '').not.toContain('Ablauf')
    const more = page.$('drawer-more')
    if (more) {
      await page.click(more)
      expect(text('drawer-menu')).not.toContain('Ablauf')
    }
  })

  it('TRANS-14 AC-7, EC-19: those that stay come first by name with "∞", own and shared', async () => {
    page.server.addDrawer({ name: 'Später', days: 20 })
    staying({ name: 'beta' })
    page.server.addDrawer({ name: 'Bald', days: 1 })
    staying({ name: '<img src=x onerror=alert(1)> Alpha 🎉', content_days: 30 })
    page.server.addDrawer({ name: 'Mitte', days: 10 })
    staying({ name: 'Zeta', level: 'read', owner: ANNA })
    page.server.addDrawer({ name: 'Kurz', days: 3, level: 'edit', owner: ANNA })
    await page.open('/')
    const own = page.$('sidebar-own-list')!
    const names = [...own.querySelectorAll('[data-testid="sidebar-drawer-name"]')].map((name) => name.textContent)
    expect(names).toEqual(['<img src=x onerror=alert(1)> Alpha 🎉', 'beta', 'Bald', 'Mitte', 'Später'])
    expect(own.querySelector('img')).toBeNull()
    const left = [...own.querySelectorAll('[data-testid="drawer-left"]')]
    expect(left.slice(0, 2).map((cell) => cell.textContent)).toEqual(['∞', '∞'])
    expect(left[0].getAttribute('title')).toBe('Inhalt verschwindet nach 30 Tagen')
    expect(left.slice(2).every((cell) => cell.textContent !== '∞')).toBe(true)
    const shared = page.$('sidebar-shared-list')!
    expect([...shared.querySelectorAll('[data-testid="sidebar-drawer-name"]')].map((name) => name.textContent)).toEqual(['Zeta', 'Kurz'])
    expect([...shared.querySelectorAll('[data-testid="drawer-left"]')].map((cell) => cell.textContent)).toEqual(['∞'])
  })

  it('TRANS-14 AC-8: "Dein Platz" names the days instead of the expiry', async () => {
    page.server.room = {
      used: 2.3 * 1024 ** 3,
      room: null,
      drawers: [{ id: 1, name: 'Fotos Familie', expires_at: null, content_days: 7, bytes: Math.round(2.3 * 1024 ** 3) }],
    }
    await page.open('/settings/profile')
    expect(page.$$('room-drawer').map((line) => line.textContent)).toEqual(['Fotos Familie · Inhalt verschwindet nach 7 Tagen · 2,3 GB'])
  })
})

describe('TRANS-14 the dialog "Ablauf"', () => {
  it('TRANS-14 AC-9: from the menu, the kind as it is, the days as they are, "Abbrechen" and "Sichern"', async () => {
    const drawer = staying({ content_days: 30 })
    await openExpiry(drawer)
    expect(page.$('extend')!.textContent).toContain('Ablauf von „Fotos Familie“')
    expect(checked('extend-kind').map((chip) => chip[2])).toEqual(['false', 'true'])
    expect(checked('extend-content').map((chip) => chip[2])).toEqual(['false', 'false', 'true', 'false'])
    expect([...page.$('extend')!.querySelectorAll('form > div:last-child button')].map((button) => button.textContent)).toEqual(['Abbrechen', 'Sichern'])
  })

  it('TRANS-14 AC-9: own days of a drawer stand in the field', async () => {
    const drawer = staying({ content_days: 12 })
    await openExpiry(drawer)
    expect(checked('extend-content').map((chip) => chip[2])).toEqual(['false', 'false', 'false', 'true'])
    expect((page.$('extend-content-days') as HTMLInputElement).value).toBe('12')
  })

  it('TRANS-14 AC-9, AC-11: from the band of a drawer running out, switched to staying with nothing to go', async () => {
    const drawer = page.server.addDrawer({ name: 'Urlaub', expires_at: new Date(NOW.getTime() + DAY).toISOString(), notice_at: new Date(NOW.getTime() - 3_600_000).toISOString() })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('expiry-band-extend'))
    expect(checked('extend-kind').map((chip) => chip[2])).toEqual(['true', 'false'])
    await page.click(page.$('extend-kind-content'))
    await page.click(page.$('extend-confirm'))
    const sent = page.server.calls.find((call) => call.path === `/api/drawers/${drawer.id}/expiry`)!.body
    expect(sent).toEqual({ content_days: 7 })
    expect(page.$('extend')).toBeNull()
    expect(page.$('expiry-band')).toBeNull()
    expect(text('drawer-chip')).toBe('Inhalt verschwindet nach 7 Tagen')
  })

  it('TRANS-14 AC-13, EC-7, EC-8: the question with the number, "Abbrechen", again with a new number, then once', async () => {
    const drawer = page.server.addDrawer({ name: 'Projekt', days: 30 })
    page.server.addEntry(drawer, { name: 'alt.txt', created_at: new Date(NOW.getTime() - 10 * DAY).toISOString() })
    page.server.addEntry(drawer, { name: 'neu.txt' })
    await openExpiry(drawer)
    await page.click(page.$('extend-kind-content'))
    await page.click(page.$('extend-confirm'))
    expect(text('extend-vanish')).toContain('1 Datei verschwindet sofort')
    expect(text('extend-vanish')).toContain(
      'Sie liegen schon länger als 7 Tage in der Schublade und sind danach endgültig weg, für alle, die sie sehen. Das lässt sich nicht rückgängig machen.',
    )
    // "Abbrechen": nothing went.
    await page.click([...page.$('extend-vanish')!.querySelectorAll('button')].find((button) => button.textContent === 'Abbrechen') ?? null)
    expect(page.$('extend-vanish')).toBeNull()
    expect(drawer.entries).toHaveLength(2)
    // Meanwhile another file got old enough: the question comes again with the new number.
    await page.click(page.$('extend-confirm'))
    page.server.addEntry(drawer, { name: 'auch-alt.txt', created_at: new Date(NOW.getTime() - 9 * DAY).toISOString() })
    await page.click([...page.$('extend-vanish')!.querySelectorAll('button')].find((button) => button.textContent === 'Endgültig löschen') ?? null)
    expect(text('extend-vanish')).toContain('2 Dateien verschwinden sofort')
    const confirm = [...page.$('extend-vanish')!.querySelectorAll('button')].find((button) => button.textContent === 'Endgültig löschen')!
    await page.click(confirm)
    const calls = page.server.calls.filter((call) => call.path === `/api/drawers/${drawer.id}/expiry`).map((call) => call.body)
    expect(calls).toEqual([{ content_days: 7 }, { content_days: 7 }, { content_days: 7, confirm: 1 }, { content_days: 7, confirm: 2 }])
    expect(drawer.entries.map((entry) => entry.name)).toEqual(['neu.txt'])
    expect(page.$('extend')).toBeNull()
  })

  it('TRANS-14 EC-8: a double click on "Sichern" saves once', async () => {
    const drawer = staying()
    await openExpiry(drawer)
    await page.click(page.$('extend-content-30'))
    page.server.hold.add(`POST /api/drawers/${drawer.id}/expiry`)
    await page.click(page.$('extend-confirm'))
    await page.click(page.$('extend-confirm'))
    expect(page.server.count('POST', `/api/drawers/${drawer.id}/expiry`)).toBe(1)
  })

  it('TRANS-14 AC-12: back to running out, from now as "Verlängern"', async () => {
    const drawer = staying()
    await openExpiry(drawer)
    await page.click(page.$('extend-kind-drawer'))
    expect(text('extend-sentence')).toBe('Läuft dann am Do, 17.12. um 20:30 ab.')
    await page.click(page.$('extend-confirm'))
    expect(drawer.content_days).toBeNull()
    expect(new Date(drawer.expires_at!).getTime()).toBe(new Date(2026, 11, 17, 20, 30).getTime())
  })

  it('TRANS-14 EC-19: a name with markup stays text in the dialog', async () => {
    const name = '<img src=x onerror=alert(1)> 🎉'
    await openExpiry(staying({ name }))
    expect(page.$('extend')!.querySelector('img')).toBeNull()
    expect(page.$('extend')!.textContent).toContain(`Ablauf von „${name}“`)
  })
})

describe('TRANS-14 the link and the mailbox of a drawer that stays', () => {
  async function share(drawer: FakeDrawer): Promise<void> {
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('drawer-share'))
  }

  it('TRANS-14 AC-15, EC-8: the link holds until a moment, "Verlängern" with 30 days chosen, once', async () => {
    const drawer = staying()
    await share(drawer)
    await page.click(page.$('guest-link-make'))
    expect(text('guest-link-valid')).toBe('Gilt bis Sa, 9.1. um 20:30.')
    await page.click(page.$('guest-link-extend'))
    expect(page.$('guest-link-extend-dialog')!.textContent).toContain('Link für Gäste verlängern')
    expect(checked('guest-link-extend-content').map((chip) => chip[2])).toEqual(['false', 'false', 'true', 'false'])
    expect(text('guest-link-extend-sentence')).toBe('Gilt dann bis Sa, 9.1. um 20:30.')
    await page.click(page.$('guest-link-extend-content-7'))
    expect(text('guest-link-extend-sentence')).toBe('Gilt dann bis Do, 17.12. um 20:30.')
    page.server.hold.add(`POST /api/drawers/${drawer.id}/guest-link/extend`)
    await page.click(page.$('guest-link-extend-confirm'))
    await page.click(page.$('guest-link-extend-confirm'))
    expect(page.server.count('POST', `/api/drawers/${drawer.id}/guest-link/extend`)).toBe(1)
    page.server.hold.clear()
  })

  it('TRANS-14 AC-15: "Verlängern" sends the days and the section shows the new moment', async () => {
    const drawer = staying()
    guests.link.set(drawer.id, { until: new Date(2027, 0, 9, 20, 30).toISOString() })
    await share(drawer)
    await page.click(page.$('guest-link-extend'))
    await page.click(page.$('guest-link-extend-content-own'))
    await page.type(page.$('guest-link-extend-content-days'), '3')
    expect(text('guest-link-extend-sentence')).toBe('Gilt dann bis So, 13.12. um 20:30.')
    await page.click(page.$('guest-link-extend-confirm'))
    expect(page.server.calls.find((call) => call.path.endsWith('/guest-link/extend'))!.body).toEqual({ days: 3 })
    expect(page.$('guest-link-extend-dialog')).toBeNull()
    expect(text('guest-link-valid')).toBe('Gilt bis So, 13.12. um 20:30.')
  })

  it('TRANS-14 AC-16, EC-17: the mailbox holds until a moment, the longest duration limits the chips', async () => {
    page.server.limits.longest_days = 14
    const drawer = staying()
    guests.box.set(drawer.id, { until: new Date(2026, 11, 24, 20, 30).toISOString() })
    await share(drawer)
    await page.click(page.$('mailbox-open'))
    expect(text('mailbox-valid')).toBe('Gilt bis Do, 24.12. um 20:30.')
    await page.click(page.$('mailbox-extend'))
    expect(page.$('mailbox-extend-dialog')!.textContent).toContain('Briefkasten verlängern')
    // 30 days are beyond the 14: the choice falls to 7.
    expect(checked('mailbox-extend-content').map((chip) => [chip[1], chip[2]])).toEqual([
      [false, 'false'],
      [false, 'true'],
      [true, 'false'],
      [false, 'false'],
    ])
    await page.click(page.$('mailbox-extend-confirm'))
    expect(page.server.calls.find((call) => call.path.endsWith('/mailbox/extend'))!.body).toEqual({ days: 7 })
  })

  it('TRANS-14 AC-15: a drawer that runs out keeps "so lange wie die Schublade", without "Verlängern"', async () => {
    const drawer = page.server.addDrawer({ name: 'Urlaub', days: 7 })
    await share(drawer)
    await page.click(page.$('guest-link-make'))
    expect(text('guest-link-valid')).toMatch(/so lange wie die Schublade\.$/)
    expect(page.$('guest-link-extend')).toBeNull()
  })
})

describe('TRANS-14 the guest page', () => {
  it('TRANS-14 AC-18: "Abholbar bis" names the time the server gives, the link\'s own, and no time per file', async () => {
    const until = new Date(2027, 0, 9, 20, 30).toISOString()
    const answer = page.server.answer.bind(page.server)
    page.server.answer = (method, path, body) => {
      if (path === '/api/g/token-abcdefghijklmnopqrstuvwxyz12/visit' || path === '/api/g/token-abcdefghijklmnopqrstuvwxyz12') {
        const entry = { id: 1, parent_id: null, kind: 'file', name: 'Hafen.jpg', size: 1000, created_at: NOW.toISOString(), missing: false }
        return [200, { key: 'visit-1', ticket: 't', name: 'Fotos Familie', owner: ANNA, expires_at: until, limit: null, picked: 0, counted: false, entries: [entry] }]
      }
      return answer(method, path, body)
    }
    window.history.pushState({}, '', '/g/token-abcdefghijklmnopqrstuvwxyz12')
    await page.open('/g/token-abcdefghijklmnopqrstuvwxyz12')
    expect(text('guest-until')).toBe('Abholbar bis Sa, 9.1., 20:30')
    expect(page.box.textContent).not.toContain('verschwindet')
    window.history.pushState({}, '', '/')
  })
})

describe('TRANS-14 on a phone', () => {
  it('TRANS-14 EC-20: choice and chips wrap instead of scrolling sideways', async () => {
    windowWidth(true)
    await openNew()
    await page.click(page.$('new-drawer-kind-content'))
    for (const id of ['new-drawer-kind', 'new-drawer-content']) expect(page.$(id)!.className).toContain('flex-wrap')
  })
})
