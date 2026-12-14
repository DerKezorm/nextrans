// @vitest-environment jsdom
/**
 * TRANS-8, what is new as the page shows it: "Neu" in the list, on tiles and on the phone, a folder holding something
 * new (AC-1), the number beside shared drawers only, "99+" (AC-1), the bar with one, two, three people and "Alle als
 * gesehen markieren" (AC-6), the tick under Hinweise (AC-8), what others did showing without a reload (AC-9) and names
 * as plain text (EC-7). The server's side is `backend/tests/test_trans8.py`.
 */
import { act } from 'react'

import { ANNA, BEN, ME, type FakeDrawer } from './drawers/fakeServer'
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

/** Opens a drawer from the sidebar, as a click does. */
async function goTo(name: string): Promise<void> {
  await page.click(page.$$('sidebar-drawer').find((row) => row.textContent?.includes(name)) ?? null)
}

const CARLA = { id: 4, name: 'Carla', avatar: null, gone: false }

function sharedWithMe(partial: Partial<FakeDrawer> = {}): FakeDrawer {
  return page.server.addDrawer({ name: 'Urlaub Kroatien', level: 'edit', owner: ANNA, ...partial })
}

const marked = () =>
  page
    .$$('entry-new')
    .map((mark) => mark.closest('[data-kind]')?.querySelector('[data-testid="entry-name"]')?.textContent)
    .sort()

describe('Neu', () => {
  it('AC-1, AC-5: files of others carry "Neu" in the list and on tiles, mine not; a folder holding one too', async () => {
    const drawer = sharedWithMe()
    const folder = page.server.addEntry(drawer, { name: 'Fotos', kind: 'folder', added_by: BEN })
    page.server.putNew(drawer, { name: 'IMG_0412.jpg', parent_id: folder.id, size: 2048 })
    page.server.putNew(drawer, { name: 'Plan.pdf', size: 10 })
    page.server.addEntry(drawer, { name: 'meins.txt', added_by: ME })
    await page.open(`/d/${drawer.id}`)
    expect(marked()).toEqual(['Fotos', 'Plan.pdf'])
    expect(page.$('entry-new')!.textContent).toBe('Neu')
    await page.click(page.$('view-tiles'))
    expect(page.$$('entry-tile').length).toBe(3)
    expect(marked()).toEqual(['Fotos', 'Plan.pdf'])
    await page.click(page.$$('entry-tile').find((tile) => tile.textContent?.includes('Fotos')) ?? null)
    expect(page.where()).toBe(`/d/${drawer.id}/f/${folder.id}`)
    expect(marked()).toEqual(['IMG_0412.jpg'])
  })

  it('AC-1: on the phone too', async () => {
    windowWidth(true)
    const drawer = sharedWithMe()
    page.server.putNew(drawer, { name: 'Plan.pdf' })
    page.server.addEntry(drawer, { name: 'alt.pdf', added_by: BEN })
    await page.open(`/d/${drawer.id}`)
    expect(page.$$('entry-new').length).toBe(1)
  })

  it('AC-1: the sidebar counts new files of shared drawers only, "99+" from 100 on', async () => {
    const few = sharedWithMe({ name: 'Wenige' })
    page.server.putNew(few, { name: 'a.txt' })
    page.server.putNew(few, { name: 'b.txt' })
    const many = sharedWithMe({ name: 'Viele' })
    for (let number = 0; number < 120; number++) page.server.putNew(many, { name: `${number}.jpg` })
    const exact = sharedWithMe({ name: 'Genau' })
    for (let number = 0; number < 99; number++) page.server.putNew(exact, { name: `${number}.jpg` })
    const hundred = sharedWithMe({ name: 'Hundert' })
    for (let number = 0; number < 100; number++) page.server.putNew(hundred, { name: `${number}.jpg` })
    sharedWithMe({ name: 'Nichts' })
    const own = page.server.addDrawer({ name: 'Meine' })
    page.server.putNew(own, { name: 'von-ben.txt' })
    await page.open('/')
    const counts = Object.fromEntries(
      page.$$('sidebar-drawer').map((row) => [row.querySelector('[data-testid="sidebar-drawer-name"]')!.textContent, row.querySelector('[data-testid="sidebar-new"]')?.textContent ?? null]),
    )
    expect(counts).toEqual({ Meine: null, Wenige: '2', Viele: '99+', Genau: '99', Hundert: '99+', Nichts: null })
  })
})

describe('Leiste', () => {
  it('AC-6: one, two, three people; "Alle als gesehen markieren" takes number, marks and the bar away', async () => {
    const one = sharedWithMe({ name: 'Eins' })
    page.server.putNew(one, { name: 'a.txt' })
    const two = sharedWithMe({ name: 'Zwei' })
    page.server.putNew(two, { name: 'a.txt', added_by: CARLA })
    page.server.putNew(two, { name: 'b.txt' })
    page.server.putNew(two, { name: 'c.txt', added_by: CARLA })
    const three = sharedWithMe({ name: 'Drei' })
    page.server.putNew(three, { name: 'a.txt', added_by: CARLA })
    page.server.putNew(three, { name: 'b.txt' })
    page.server.putNew(three, { name: 'c.txt', added_by: ANNA })
    page.server.putNew(three, { name: 'd.txt' })
    await page.open(`/d/${one.id}`)
    expect(page.$('new-band-text')!.textContent).toBe('1 neue Datei von Ben seit deinem letzten Besuch.')
    await goTo('Zwei')
    expect(page.$('new-band-text')!.textContent).toBe('3 neue Dateien von Carla und Ben seit deinem letzten Besuch.')
    await goTo('Drei')
    expect(page.$('new-band-text')!.textContent).toBe('4 neue Dateien von 3 Personen seit deinem letzten Besuch.')
    const count = () =>
      page
        .$$('sidebar-drawer')
        .find((row) => row.textContent?.includes('Drei'))!
        .querySelector('[data-testid="sidebar-new"]')
    expect(count()!.textContent).toBe('4')
    await page.click(page.$('new-band-seen'))
    expect(page.server.calls.some((call) => call.method === 'POST' && call.path === `/api/drawers/${three.id}/seen`)).toBe(true)
    expect(page.$('new-band')).toBeNull()
    expect(page.$$('entry-new')).toEqual([])
    expect(count()).toBeNull()
  })

  it('AC-6: the owner gets the bar too, a deleted account by that name, and no number in the sidebar', async () => {
    const drawer = page.server.addDrawer({ name: 'Meine' })
    page.server.putNew(drawer, { name: 'a.txt', added_by: null })
    page.server.putNew(drawer, { name: 'b.txt' })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('new-band-text')!.textContent).toBe('2 neue Dateien von gelöschtem Konto und Ben seit deinem letzten Besuch.')
    expect(page.$('sidebar-new')).toBeNull()
  })

  it('EC-7: names with markup, emoji and a line break stay text in list, bar and sidebar', async () => {
    const odd = { id: 9, name: '<b>Böse</b> 🎉', avatar: null, gone: false }
    const drawer = sharedWithMe({ name: '<img src=x onerror=alert(1)>' })
    page.server.putNew(drawer, { name: '<img src=x onerror=alert(1)>.jpg', added_by: odd })
    page.server.putNew(drawer, { name: 'zwei\nZeilen 🎉.txt', added_by: odd })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('new-band-text')!.textContent).toBe('2 neue Dateien von <b>Böse</b> 🎉 seit deinem letzten Besuch.')
    expect(marked()).toEqual(['<img src=x onerror=alert(1)>.jpg', 'zwei\nZeilen 🎉.txt'])
    expect(page.box.querySelector('img[src="x"]')).toBeNull()
    expect(page.box.querySelector('b')).toBeNull()
  })
})

describe('Hinweise', () => {
  it('AC-8: "Neue Dateien in geteilten Schubladen" with its hint, on from the start, one tick for the account', async () => {
    await page.open('/settings/notices')
    const card = page.$('notices-card')!
    expect(card.textContent).toContain('Neue Dateien in geteilten Schubladen')
    expect(card.textContent).toContain('Gebündelt: mehrere Dateien kurz hintereinander kommen in einer Mail.')
    const tick = (page.$('notice-new_files')!.querySelector('input') ?? page.$('notice-new_files')) as HTMLInputElement
    expect(tick.checked).toBe(true)
    await page.click(tick)
    expect(page.server.calls.find((call) => call.method === 'PUT' && call.path === '/api/me/notices')!.body).toEqual({ new_files: false })
  })
})

/** A stand-in for the browser's EventSource: the test says when the server sends "changed". */
class FakeSource {
  static last: FakeSource | null = null
  url: string
  onopen: (() => void) | null = null
  onerror: (() => void) | null = null
  closed = false
  private heard = new Map<string, (() => void)[]>()
  constructor(url: string) {
    this.url = url
    FakeSource.last = this
  }
  addEventListener(name: string, listener: () => void): void {
    this.heard.set(name, [...(this.heard.get(name) ?? []), listener])
  }
  close(): void {
    this.closed = true
  }
  send(name: string): void {
    for (const listener of this.heard.get(name) ?? []) listener()
  }
}

describe('Ohne Neuladen', () => {
  it('AC-9: somebody else puts a file in; file, "Neu", number and bar show at once', async () => {
    vi.stubGlobal('EventSource', FakeSource)
    const drawer = sharedWithMe()
    page.server.addEntry(drawer, { name: 'alt.txt', added_by: BEN })
    await page.open(`/d/${drawer.id}`)
    const source = FakeSource.last!
    expect(source.url).toBe('/api/live')
    expect(page.$('new-band')).toBeNull()
    page.server.putNew(drawer, { name: 'neu.jpg' })
    await act(async () => source.send('changed'))
    await page.settle()
    expect(page.$$('entry-name').map((name) => name.textContent)).toContain('neu.jpg')
    expect(marked()).toEqual(['neu.jpg'])
    expect(page.$('sidebar-new')!.textContent).toBe('1')
    expect(page.$('new-band-text')!.textContent).toBe('1 neue Datei von Ben seit deinem letzten Besuch.')
  })

  it('AC-9: while the stream is down, the page asks every 15 seconds instead', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      vi.stubGlobal('EventSource', FakeSource)
      const drawer = sharedWithMe()
      await page.open(`/d/${drawer.id}`)
      await act(async () => FakeSource.last!.onerror?.())
      page.server.putNew(drawer, { name: 'neu.jpg' })
      const before = page.server.calls.length
      await act(async () => {
        vi.advanceTimersByTime(15_000)
      })
      await page.settle()
      expect(page.server.calls.slice(before).some((call) => call.path === `/api/drawers/${drawer.id}`)).toBe(true)
      expect(marked()).toEqual(['neu.jpg'])
    } finally {
      vi.useRealTimers()
    }
  })
})
