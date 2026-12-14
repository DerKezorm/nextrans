// @vitest-environment jsdom
/**
 * nextrans-ios Etappe 2 in the web: "Zuletzt abgelegt" in the sidebar and on its page (SRV-5, TRANSIOS-9 AC-18 for the
 * empty list), and the wording "Ablegen" instead of "Hineinlegen" (SRV-6). The server's side is
 * `backend/tests/test_transios_etappe2.py`.
 */
import { act } from 'react'

import i18n from './i18n'
import { ANNA, BEN, ME } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'

let page: Page

beforeEach(async () => {
  windowWidth(false)
  page = await makePage()
})

afterEach(() => {
  page.close()
  localStorage.clear()
})

const text = (testId: string) => page.$(testId)?.textContent ?? null
const names = () => page.$$('recent-name').map((name) => name.textContent)
const at = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString()

class FakeSource {
  static last: FakeSource | null = null
  url: string
  onopen: (() => void) | null = null
  onerror: (() => void) | null = null
  private heard = new Map<string, (() => void)[]>()
  constructor(url: string) {
    this.url = url
    FakeSource.last = this
  }
  addEventListener(name: string, listener: () => void): void {
    this.heard.set(name, [...(this.heard.get(name) ?? []), listener])
  }
  close(): void {}
  send(name: string): void {
    for (const listener of this.heard.get(name) ?? []) listener()
  }
}

describe('Zuletzt abgelegt', () => {
  it('SRV-5: its own place at the top of the sidebar, above the drawers, leading to its page', async () => {
    page.server.addDrawer({ name: 'Urlaub' })
    await page.open('/')
    const place = page.$('sidebar-recent')!
    expect(place.textContent).toBe('Zuletzt abgelegt')
    const own = page.$('sidebar-own')!
    expect(place.compareDocumentPosition(own) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await page.click(place)
    expect(page.where()).toBe('/recent')
    expect(page.$('recent-page')).not.toBeNull()
    expect(document.title).toContain('Zuletzt abgelegt')
  })

  it('TRANSIOS-9 AC-18: nothing yet says so, and "Ablegen" starts with a drawer when there is none', async () => {
    await page.open('/recent')
    expect(text('recent-empty')).toContain('Noch nichts abgelegt')
    expect(text('recent-empty')).toContain('Was in deine Schubladen kommt, steht hier, das Neueste oben.')
    expect(text('recent-add')).toBe('Ablegen')
    await page.click(page.$('recent-add'))
    expect(page.$('new-drawer-dialog') ?? page.$('new-drawer-name')).not.toBeNull()
  })

  it('TRANSIOS-9 AC-18: with drawers but no file "Ablegen" leads to them to choose one', async () => {
    page.server.addDrawer({ name: 'Leer' })
    await page.open('/recent')
    await page.click(page.$('recent-add'))
    expect(page.where()).toBe('/')
  })

  it('SRV-5: every file of own and shared drawers, the newest first, with drawer, folder, who, "Neu"', async () => {
    const own = page.server.addDrawer({ name: 'Urlaub Kroatien', color: 'sky', icon: 'camera' })
    const folder = page.server.addEntry(own, { name: 'Fotos', kind: 'folder', created_at: at(60) })
    page.server.addEntry(own, { name: 'IMG_0412.jpg', parent_id: folder.id, size: 2048, created_at: at(30) })
    const hers = page.server.addDrawer({ name: 'Annas Sachen', level: 'read', owner: ANNA })
    page.server.putNew(hers, { name: 'Plan.pdf', size: 10, added_by: ANNA, created_at: at(5) })
    const box = page.server.addEntry(own, { name: 'scan.pdf', created_at: at(10) })
    Object.assign(box, { via_mailbox: true, guest_name: 'Lisa', added_by: null })
    await page.open('/recent')
    expect(names()).toEqual(['Plan.pdf', 'scan.pdf', 'IMG_0412.jpg'])
    // Folders are no lines of their own; the folder a file lies in stands beside its drawer.
    expect(page.$$('recent-where').map((where) => where.textContent)).toEqual(['Annas Sachen', 'Urlaub Kroatien', 'Urlaub Kroatien › Fotos'])
    const lines = page.$$('recent-line').map((line) => line.textContent ?? '')
    expect(lines[0]).toMatch(/^10 B · von Anna, heute \d\d:\d\d$/)
    expect(lines[1]).toContain('von Lisa über Briefkasten')
    expect(lines[2]).toContain('von Tester')
    expect(page.$$('recent-new').length).toBe(1)
    expect(page.$$('recent-row')[0].querySelector('[data-testid="recent-new"]')!.textContent).toBe('Neu')
    // A picture shows its small picture; a click leads into its drawer and folder.
    expect(page.$$('recent-row')[2].querySelector('img')!.getAttribute('src')).toMatch(/^\/api\/previews\/entries\/\d+\/thumb\?s=/)
    await page.click(page.$$('recent-row')[2])
    expect(page.where()).toBe(`/d/${own.id}/f/${folder.id}`)
  })

  it('SRV-5: a page at a time, "Mehr laden" brings the next without a file twice', async () => {
    const drawer = page.server.addDrawer({ name: 'Viele' })
    for (let number = 0; number < 55; number++) page.server.addEntry(drawer, { name: `${String(number).padStart(2, '0')}.txt`, created_at: at(number) })
    await page.open('/recent')
    expect(page.$$('recent-row').length).toBe(50)
    expect(text('recent-more')).toBe('Mehr laden')
    await page.click(page.$('recent-more'))
    expect(page.$$('recent-row').length).toBe(55)
    expect(new Set(names()).size).toBe(55)
    expect(page.$('recent-more')).toBeNull()
    expect(page.server.calls.filter((call) => call.path === '/api/recent').length).toBeGreaterThanOrEqual(2)
  })

  it('SRV-5: what others put in shows without a reload', async () => {
    vi.stubGlobal('EventSource', FakeSource)
    const drawer = page.server.addDrawer({ name: 'Geteilt', level: 'edit', owner: ANNA })
    page.server.addEntry(drawer, { name: 'alt.txt', added_by: ME, created_at: at(20) })
    await page.open('/recent')
    expect(names()).toEqual(['alt.txt'])
    page.server.putNew(drawer, { name: 'neu.jpg', added_by: BEN })
    await act(async () => FakeSource.last!.send('changed'))
    await page.settle()
    expect(names()).toEqual(['neu.jpg', 'alt.txt'])
    expect(page.$$('recent-new').length).toBe(1)
  })

  it('SRV-5: the list that cannot load says so and asks again', async () => {
    page.server.failures.set('GET /api/recent', { status: 500, code: 'internal' })
    await page.open('/recent')
    expect(text('recent-failed')).toContain('Die Liste lässt sich gerade nicht laden.')
    await page.click(page.$('recent-failed')!.querySelector('button'))
    expect(page.$('recent-failed')).toBeNull()
    expect(page.$('recent-empty')).not.toBeNull()
  })

  it('SRV-5 in English: "Recently added", "Nothing added yet", "Add"', async () => {
    await page.open('/recent')
    await act(async () => {
      await i18n.changeLanguage('en')
    })
    expect(text('sidebar-recent')).toBe('Recently added')
    expect(text('recent-empty')).toContain('Nothing added yet')
    expect(text('recent-add')).toBe('Add')
    await act(async () => {
      await i18n.changeLanguage('de')
    })
  })
})

describe('Ablegen statt Hineinlegen (SRV-6)', () => {
  it('the button, the column, the empty drawer and the read-only hint say "Ablegen"', async () => {
    const drawer = page.server.addDrawer({ name: 'Leer' })
    const shared = page.server.addDrawer({ name: 'Nur lesen', level: 'read', owner: ANNA })
    page.server.addEntry(shared, { name: 'a.txt', added_by: ANNA })
    await page.open(`/d/${drawer.id}`)
    expect(text('put-in')).toBe('Ablegen')
    expect(text('entries-empty')).toContain('oben „Ablegen“ wählen.')
    await page.click(page.$$('sidebar-drawer').find((row) => row.textContent?.includes('Nur lesen')) ?? null)
    expect(document.body.textContent).toContain('Mit „Lesen“ siehst und lädst du alles, legst aber nichts ab und löschst nichts.')
    expect(document.body.textContent).not.toMatch(/[Hh]inein(legen|gelegt)/)
  })
})
