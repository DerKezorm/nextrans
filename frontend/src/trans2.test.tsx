// @vitest-environment jsdom
/**
 * TRANS-2, drawers as the page shows them: the dialog "Neue Schublade" with its name, durations and sentence (AC-1,
 * AC-6, EC-1, EC-2, EC-4, EC-8), the sidebar sorted by expiry with remaining times (AC-2, AC-3, AC-8, EC-6), renaming
 * and the look by the owner only (AC-4, AC-7, EC-3, EC-7), deleting (AC-5), names as text and cut (EC-10, EC-11, EC-14),
 * one click only (EC-12) and the time zone of the person looking (EC-15). The server's side is
 * `backend/tests/test_trans2.py`.
 */
import { ANNA } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import { clock, dayMonth, shortDay } from './drawers/time'

let page: Page

// Wednesday, 9 December 2026, 20:30 on this browser's clock, as in the drawings.
const NOW = new Date(2026, 11, 9, 20, 30, 12)

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  windowWidth(false)
  page = await makePage()
})

afterEach(() => {
  page.close()
  vi.useRealTimers()
})

const sidebar = () => page.$('shell-sidebar')!

async function openDialog(): Promise<void> {
  await page.click(sidebar().querySelector('[data-testid="sidebar-new-drawer"]'))
}

describe('TRANS-2 the dialog "Neue Schublade"', () => {
  it('TRANS-2 AC-1, AC-6: "Neue Schublade" opens the dialog with the name of today, 7 days chosen and the sentence', async () => {
    await page.open('/')
    expect(sidebar().querySelector<HTMLButtonElement>('[data-testid="sidebar-new-drawer"]')!.disabled).toBe(false)
    await openDialog()
    const dialog = page.$('new-drawer')!
    expect(dialog.textContent).toContain('Neue Schublade')
    expect((page.$('new-drawer-name') as HTMLInputElement).value).toBe('Schublade vom 9.12.')
    expect(dialog.textContent).toContain('Läuft ab nach')
    const choices = [...page.$('new-drawer-duration')!.querySelectorAll('button')].map((button) => [button.textContent, button.getAttribute('aria-checked')])
    expect(choices).toEqual([
      ['1 Tag', 'false'],
      ['7 Tage', 'true'],
      ['30 Tage', 'false'],
      ['Eigenes Datum …', 'false'],
    ])
    expect(page.$('new-drawer-sentence')!.textContent).toBe(
      'Läuft am Mittwoch, 16.12.2026 um 20:30 ab. Danach ist alles darin endgültig weg; einen Tag vorher bekommst du einen Hinweis.',
    )
    const buttons = [...dialog.querySelectorAll('form > div:last-child button')].map((button) => button.textContent)
    expect(buttons).toEqual(['Abbrechen', 'Anlegen'])
  })

  it('TRANS-2 AC-1: "Erste Schublade anlegen" opens the same dialog', async () => {
    await page.open('/')
    await page.click(page.$('drawers-first'))
    expect(page.$('new-drawer')).not.toBeNull()
  })

  it('TRANS-2 AC-1: "1 Tag" has the sentence without the half about the reminder', async () => {
    await page.open('/')
    await openDialog()
    await page.click(page.$('new-drawer-days-1'))
    expect(page.$('new-drawer-sentence')!.textContent).toBe('Läuft am Donnerstag, 10.12.2026 um 20:30 ab. Danach ist alles darin endgültig weg.')
  })

  it('TRANS-2 EC-2: a name emptied, or only blanks, cannot be created', async () => {
    await page.open('/')
    await openDialog()
    await page.type(page.$('new-drawer-name'), '   ')
    expect((page.$('new-drawer-create') as HTMLButtonElement).disabled).toBe(true)
    await page.type(page.$('new-drawer-name'), '')
    expect((page.$('new-drawer-create') as HTMLButtonElement).disabled).toBe(true)
  })

  it('TRANS-2 EC-1, EC-4: an own date yesterday or 91 days ahead is not let through', async () => {
    await page.open('/')
    await openDialog()
    await page.click(page.$('new-drawer-days-own'))
    await page.type(page.$('new-drawer-day'), '2026-12-08')
    expect(page.$('new-drawer')!.textContent).toContain('Wähl einen Tag ab morgen.')
    expect((page.$('new-drawer-create') as HTMLButtonElement).disabled).toBe(true)
    await page.type(page.$('new-drawer-day'), '2027-03-10')
    expect(page.$('new-drawer')!.textContent).toContain('Eine Schublade läuft höchstens 90 Tage.')
    expect((page.$('new-drawer-create') as HTMLButtonElement).disabled).toBe(true)
    await page.type(page.$('new-drawer-day'), '2027-03-09')
    expect((page.$('new-drawer-create') as HTMLButtonElement).disabled).toBe(false)
  })

  it('TRANS-2 EC-8: an own date runs out on that day at the time of now, to the minute', async () => {
    await page.open('/')
    await openDialog()
    await page.click(page.$('new-drawer-days-own'))
    await page.type(page.$('new-drawer-day'), '2026-12-24')
    await page.click(page.$('new-drawer-create'))
    const sent = page.server.calls.find((call) => call.method === 'POST' && call.path === '/api/drawers')!.body as { expires_at: string }
    expect(new Date(sent.expires_at).getTime()).toBe(new Date(2026, 11, 24, 20, 30, 0).getTime())
  })

  it('TRANS-2 AC-2, EC-12: "Anlegen" twice makes one drawer, which opens and stands in the sidebar', async () => {
    await page.open('/')
    await openDialog()
    await page.type(page.$('new-drawer-name'), '  Urlaub Kroatien  ')
    page.server.hold.add('POST /api/drawers')
    await page.click(page.$('new-drawer-create'))
    await page.click(page.$('new-drawer-create'))
    expect(page.server.count('POST', '/api/drawers')).toBe(1)
    expect(page.server.drawers).toHaveLength(0)
    page.server.hold.clear()
    await page.close()
    page = await makePage()
    await page.open('/')
    await openDialog()
    await page.type(page.$('new-drawer-name'), '  Urlaub Kroatien  ')
    // The drawer is made, but its answer is lost: sent again, the same key gives the same drawer.
    page.server.lose.add('POST /api/drawers')
    await page.click(page.$('new-drawer-create'))
    expect(page.$('new-drawer')).not.toBeNull()
    await page.click(page.$('new-drawer-create'))
    expect(page.server.drawers).toHaveLength(1)
    const keys = page.server.calls.filter((call) => call.method === 'POST' && call.path === '/api/drawers').map((call) => (call.body as { key: string }).key)
    expect(keys).toHaveLength(2)
    expect(new Set(keys).size).toBe(1)
    expect(page.where()).toBe(`/d/${page.server.drawers[0].id}`)
    expect(page.$('drawer-name')!.textContent).toBe('Urlaub Kroatien')
    expect(sidebar().querySelector('[data-testid="sidebar-drawer-name"]')!.textContent).toBe('Urlaub Kroatien')
  })

  it('TRANS-2 EC-10: the server refuses a slash with its sentence', async () => {
    await page.open('/')
    await openDialog()
    await page.type(page.$('new-drawer-name'), '2025/2026')
    await page.click(page.$('new-drawer-create'))
    expect(page.$('new-drawer')!.textContent).toContain('Ein Name darf keinen Schrägstrich enthalten.')
  })

  it('TRANS-2 AC-7: symbol and colour are chosen when creating', async () => {
    await page.open('/')
    await openDialog()
    await page.click(page.$('new-drawer-look'))
    expect(page.$('new-drawer-style')).not.toBeNull()
    await page.click(page.$('new-drawer-style')!.querySelector('[data-color="teal"]'))
    const save = [...page.$('new-drawer-style')!.querySelectorAll('button')].find((button) => button.textContent === 'Speichern')!
    await page.click(save)
    expect(page.$('new-drawer')).not.toBeNull()
    await page.click(page.$('new-drawer-create'))
    const sent = page.server.calls.find((call) => call.method === 'POST' && call.path === '/api/drawers')!.body as { color: string }
    expect(sent.color).toBe('teal')
  })

  it('TRANS-2 EC-4: chips longer than the longest duration cannot be chosen, the choice falls to the longest allowed', async () => {
    page.server.limits.longest_days = 5
    page.server.addDrawer({ name: 'Da', days: 2 })
    await page.open('/')
    await openDialog()
    const choices = [...page.$('new-drawer-duration')!.querySelectorAll('button')].map((button) => [button.textContent, button.disabled, button.getAttribute('aria-checked')])
    expect(choices).toEqual([
      ['1 Tag', false, 'true'],
      ['7 Tage', true, 'false'],
      ['30 Tage', true, 'false'],
      ['Eigenes Datum …', false, 'false'],
    ])
  })
})

describe('TRANS-2 the sidebar', () => {
  it('TRANS-2 AC-2, AC-3, AC-8: sorted by expiry, remaining time orange under three days, shared ones apart with the owner', async () => {
    page.server.addDrawer({ name: 'Fotos für Oma', days: 27 })
    page.server.addDrawer({ name: 'Urlaub Kroatien', days: 2 })
    page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    page.server.addDrawer({ name: 'Hochzeit Ida', days: 5, level: 'read', owner: ANNA })
    await page.open('/')
    const own = [...sidebar().querySelectorAll('[data-testid="sidebar-own-list"] a')]
    expect(own.map((row) => row.querySelector('[data-testid="sidebar-drawer-name"]')!.textContent)).toEqual(['Urlaub Kroatien', 'Steuer 2026', 'Fotos für Oma'])
    const left = own.map((row) => row.querySelector('[data-testid="drawer-left"]')!)
    expect(left.map((item) => item.textContent)).toEqual(['2 T.', '6 T.', '27 T.'])
    expect(left.map((item) => item.className.includes('text-warn-500'))).toEqual([true, false, false])
    const shared = sidebar().querySelector('[data-testid="sidebar-shared-list"]')!
    expect(shared.textContent).toContain('Hochzeit Ida')
    expect(shared.querySelector('[data-testid="sidebar-drawer"]')!.innerHTML).toContain('A')
    expect(sidebar().querySelector('[data-testid="sidebar-own-list"]')!.textContent).not.toContain('Hochzeit Ida')
  })

  it('TRANS-2 EC-6: an account without its own drawer reads "Noch keine Schublade."', async () => {
    page.server.addDrawer({ name: 'Hochzeit Ida', days: 5, level: 'read', owner: ANNA })
    await page.open('/')
    expect(sidebar().querySelector('[data-testid="sidebar-own-empty"]')!.textContent).toBe('Noch keine Schublade.')
  })

  it('TRANS-2 EC-11, EC-14: a name with HTML and emoji is text; a long one is cut and whole on pointing', async () => {
    const odd = '<img src=x onerror=alert(1)> 🙂'
    const long = 'Sehr lange Schublade '.repeat(10).slice(0, 200)
    page.server.addDrawer({ name: odd, days: 3 })
    const drawer = page.server.addDrawer({ name: long, days: 4 })
    await page.open(`/d/${drawer.id}`)
    expect(document.querySelector('img[src="x"]')).toBeNull()
    expect(sidebar().textContent).toContain(odd)
    const row = [...sidebar().querySelectorAll<HTMLElement>('[data-testid="sidebar-drawer"]')].find((item) => item.title === long)!
    expect(row.querySelector('[data-testid="sidebar-drawer-name"]')!.className).toContain('truncate')
    expect(page.$('drawer-name')!.className).toContain('truncate')
    expect(page.$('drawer-name')!.closest('h1')!.title).toBe(long)
  })

  it('TRANS-2 EC-14: on a phone the head cuts a long name too and shows it whole on pointing', async () => {
    windowWidth(true)
    const long = 'x'.repeat(200)
    const drawer = page.server.addDrawer({ name: long, days: 2 })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-back')!.textContent).toBe('Schubladen')
    expect(page.$('drawer-name')!.className).toContain('truncate')
    expect(page.$('drawer-name')!.closest('h1')!.title).toBe(long)
    expect(page.$('drawer-chip')!.textContent).toBe('Noch 2 Tage')
  })
})

describe('TRANS-2 owner and editor', () => {
  it('TRANS-2 AC-4, AC-7: the owner renames and changes symbol and colour', async () => {
    const drawer = page.server.addDrawer({ name: 'Alt', days: 7 })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('drawer-more'))
    await page.click(page.$('drawer-rename'))
    await page.type(page.$('rename-drawer-name'), 'Neu')
    await page.click(page.$('rename-drawer-save'))
    expect(page.server.calls.find((call) => call.method === 'PATCH')!.body).toEqual({ name: 'Neu' })
    expect(page.$('drawer-name')!.textContent).toBe('Neu')
    expect(sidebar().textContent).toContain('Neu')
    await page.click(page.$('drawer-more'))
    await page.click(page.$('drawer-style-open'))
    await page.click(page.$('drawer-style')!.querySelector('[data-color="berry"]'))
    await page.click([...page.$('drawer-style')!.querySelectorAll('button')].find((button) => button.textContent === 'Speichern')!)
    expect(page.server.calls.filter((call) => call.method === 'PATCH').at(-1)!.body).toEqual({ icon: '', color: 'berry' })
  })

  it('TRANS-2 EC-3, EC-7: with "Bearbeiten" there is no renaming, no symbol and colour, no deleting', async () => {
    const drawer = page.server.addDrawer({ name: 'Hochzeit Ida', days: 7, level: 'edit', owner: ANNA })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-owner')!.querySelector('span.truncate')!.textContent).toBe('Von Anna · du kannst bearbeiten')
    const more = page.$('drawer-more')
    if (more) await page.click(more)
    expect(page.$('drawer-rename')).toBeNull()
    expect(page.$('drawer-style-open')).toBeNull()
    expect(page.$('drawer-delete')).toBeNull()
  })

  it('TRANS-2 AC-5, EC-12: the question names count and size; "Endgültig löschen" twice deletes once', async () => {
    const drawer = page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    for (let i = 0; i < 6; i++) page.server.addEntry(drawer, { name: `Beleg ${i}.pdf`, size: 80 * 1024 * 1024 })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('drawer-more'))
    await page.click(page.$('drawer-delete'))
    const dialog = page.$('delete-drawer')!
    expect(dialog.textContent).toContain('„Steuer 2026“ löschen?')
    expect(dialog.textContent).toContain(
      'Die Schublade und ihre 6 Dateien (480 MB) sind sofort endgültig weg, für alle, die sie sehen. Das lässt sich nicht rückgängig machen.',
    )
    const confirm = [...dialog.querySelectorAll('button')].find((button) => button.textContent === 'Endgültig löschen')!
    expect([...dialog.querySelectorAll('button')].some((button) => button.textContent === 'Abbrechen')).toBe(true)
    page.server.hold.add(`DELETE /api/drawers/${drawer.id}`)
    await page.click(confirm)
    await page.click(confirm)
    expect(page.server.count('DELETE', `/api/drawers/${drawer.id}`)).toBe(1)
    page.server.hold.clear()
  })

  it('TRANS-2 AC-5: after deleting, the drawer is gone from the sidebar and the page goes to the start', async () => {
    const drawer = page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('drawer-more'))
    await page.click(page.$('drawer-delete'))
    await page.click([...page.$('delete-drawer')!.querySelectorAll('button')].find((button) => button.textContent === 'Endgültig löschen')!)
    expect(page.where()).toBe('/')
    expect(sidebar().textContent).not.toContain('Steuer 2026')
    expect(page.$('drawers-empty')).not.toBeNull()
  })
})

describe('TRANS-2 time zones', () => {
  it('TRANS-2 EC-15: Tokyo and Berlin see the expiry and the day of the name in their own zone', () => {
    // Wednesday 20:30 in Berlin is Thursday 04:30 in Tokyo.
    const moment = new Date('2026-12-09T19:30:00Z')
    expect(`${shortDay(moment, 'de', 'Europe/Berlin')}, ${clock(moment, 'de', 'Europe/Berlin')}`).toBe('Mi, 9.12., 20:30')
    expect(`${shortDay(moment, 'de', 'Asia/Tokyo')}, ${clock(moment, 'de', 'Asia/Tokyo')}`).toBe('Do, 10.12., 04:30')
    expect(dayMonth(moment, 'de', 'Asia/Tokyo')).toBe('10.12.')
    expect(dayMonth(moment, 'de', 'Europe/Berlin')).toBe('9.12.')
  })
})
