// @vitest-environment jsdom
/**
 * TRANS-9, who picked up what as the page shows it: the column "ABGEHOLT" with accounts and guests or "noch niemand"
 * (AC-5), a folder taken as a ZIP (AC-6), only for the owner and "Bearbeiten" (AC-7), a deleted account (EC-14), long
 * text cut with the whole on hover (EC-9), names as text (EC-11), the line on a phone (AC-5), and "Wer hat abgeholt …"
 * with every pickup (AC-1, AC-2). The server's side is `backend/tests/test_trans9.py`.
 */
import { ANNA, BEN, ME, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import type { Person } from './drawers/api'

let page: Page
/** The time zone of the test run (Node reads `TZ` anew whenever it changes). */
const zoneEnv = (globalThis as unknown as { process: { env: Record<string, string | undefined> } }).process.env

beforeEach(async () => {
  windowWidth(false)
  localStorage.setItem('nextrans.entries.sort', 'name')
  page = await makePage()
})

afterEach(() => {
  page.close()
  localStorage.clear()
})

const NORA: Person = { id: 5, name: 'Nora', avatar: null, gone: false }
const GONE: Person = { id: 6, name: '', avatar: null, gone: true }

function kroatien(level: 'owner' | 'edit' | 'read' = 'owner'): FakeDrawer {
  const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien', level, owner: level === 'owner' ? ME : ANNA })
  const fotos = page.server.addEntry(drawer, { name: 'Fotos', kind: 'folder', picked: { people: [BEN], guests: 0, zip: true } })
  page.server.addEntry(drawer, { name: 'Hafen.jpg', parent_id: fotos.id, picked: { people: [BEN], guests: 0, zip: true } })
  page.server.addEntry(drawer, { name: 'Fähre.pdf', picked: { people: [NORA], guests: 1, zip: false } })
  page.server.addEntry(drawer, { name: 'Plan.pdf' })
  page.server.addEntry(drawer, { name: 'Alt.pdf', picked: { people: [GONE], guests: 50, zip: false } })
  page.server.addEntry(drawer, { name: 'Lang.pdf', picked: { people: [{ ...BEN, id: 7, name: 'L'.repeat(100) }], guests: 0, zip: false } })
  page.server.addEntry(drawer, { name: '<b>Liste</b>.txt', picked: { people: [{ ...ANNA, name: '<img src=x onerror=alert(1)>' }], guests: 0, zip: false } })
  return drawer
}

const rowOf = (name: string) => page.$$('entry-row').find((row) => row.querySelector('[data-testid="entry-name"]')!.textContent === name)!
const pickedOf = (name: string) => rowOf(name).querySelector<HTMLElement>('[data-testid="entry-picked"]')

describe('TRANS-9 Abgeholt', () => {
  it('AC-5, AC-6, EC-9, EC-11, EC-14: the column names accounts and guests, folders taken as a ZIP, else "noch niemand"', async () => {
    const drawer = kroatien()
    await page.open(`/d/${drawer.id}`)
    const heads = [...document.querySelectorAll('th')].map((cell) => cell.textContent)
    expect(heads).toContain('Abgeholt')
    expect(pickedOf('Fähre.pdf')!.textContent).toBe('✓ Nora · Gast über Link')
    expect(pickedOf('Fähre.pdf')!.getAttribute('title')).toBe('✓ Nora · Gast über Link')
    expect(pickedOf('Plan.pdf')!.textContent).toBe('noch niemand')
    expect(pickedOf('Fotos')!.textContent).toBe('✓ Ben (als ZIP)')
    expect(pickedOf('Alt.pdf')!.textContent).toBe('✓ gelöschtes Konto · 50 Gäste über Link')
    // Cut in its cell, the whole on hover (EC-9).
    expect(pickedOf('Lang.pdf')!.getAttribute('title')).toBe(`✓ ${'L'.repeat(100)}`)
    expect(pickedOf('Lang.pdf')!.closest('td')!.className).toContain('truncate')
    const markup = pickedOf('<b>Liste</b>.txt')!
    expect(markup.textContent).toBe('✓ <img src=x onerror=alert(1)>')
    expect(markup.querySelector('img')).toBeNull()
  })

  it('AC-7: "Bearbeiten" sees the column and the command, "Lesen" neither', async () => {
    const edit = kroatien('edit')
    await page.open(`/d/${edit.id}`)
    expect(pickedOf('Fähre.pdf')).not.toBeNull()
    page.close()
    page = await makePage()
    const read = kroatien('read')
    await page.open(`/d/${read.id}`)
    expect(page.$$('entry-picked')).toEqual([])
    expect([...document.querySelectorAll('th')].map((cell) => cell.textContent)).not.toContain('Abgeholt')
    await page.click(rowOf('Fähre.pdf').querySelector('[data-testid="entry-more"]'))
    const items = [...page.$('entry-menu')!.querySelectorAll('[role="menuitem"]')].map((item) => item.textContent)
    expect(items).not.toContain('Wer hat abgeholt …')
  })

  it('AC-5: on a phone the line under the name says who', async () => {
    windowWidth(true)
    const drawer = kroatien()
    await page.open(`/d/${drawer.id}`)
    expect(rowOf('Fähre.pdf').textContent).toContain('✓ Nora · Gast über Link')
    expect(rowOf('Plan.pdf').textContent).not.toContain('✓')
  })

  it('AC-1, AC-2: "Wer hat abgeholt …" lists every pickup with its time, guests by visit; nobody yet', async () => {
    const drawer = kroatien()
    const faehre = drawer.entries.find((entry) => entry.name === 'Fähre.pdf')!
    page.server.pickups.set(faehre.id, [
      { who: null, guest: true, at: '2026-12-09T19:40:00Z', zip: false },
      { who: NORA, guest: false, at: '2026-12-09T18:14:00Z', zip: true },
      { who: GONE, guest: false, at: '2026-12-01T08:00:00Z', zip: false },
    ])
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Fähre.pdf').querySelector('[data-testid="entry-more"]'))
    const item = [...page.$('entry-menu')!.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((one) => one.textContent === 'Wer hat abgeholt …')
    await page.click(item ?? null)
    expect(page.$('pickups')!.textContent).toContain('Wer hat „Fähre.pdf“ abgeholt?')
    const rows = page.$$('pickups-row').map((row) => row.textContent)
    expect(rows).toHaveLength(3)
    expect(rows[0]).toMatch(/^Gast über Link/)
    expect(rows[1]).toMatch(/^Noraals ZIP/)
    expect(rows[2]).toMatch(/^gelöschtes Konto01\.12\.2026, \d\d:00$/)
    await page.click(page.$('pickups')!.querySelector('[data-close]'))
    expect(page.$('pickups')).toBeNull()
    await page.click(rowOf('Plan.pdf').querySelector('[data-testid="entry-more"]'))
    const again = [...page.$('entry-menu')!.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((one) => one.textContent === 'Wer hat abgeholt …')
    await page.click(again ?? null)
    expect(page.$('pickups-nobody')!.textContent).toBe('noch niemand')
  })

  it('EC-16: the owner in Berlin and an editor in Tokyo see the same pickup each at their own time', async () => {
    const zone = zoneEnv.TZ
    try {
      const times: string[] = []
      for (const [level, place] of [['owner', 'Europe/Berlin'], ['edit', 'Asia/Tokyo']] as const) {
        zoneEnv.TZ = place
        const drawer = kroatien(level)
        const faehre = drawer.entries.find((entry) => entry.name === 'Fähre.pdf')!
        page.server.pickups.set(faehre.id, [{ who: NORA, guest: false, at: '2026-12-01T08:00:00Z', zip: false }])
        await page.open(`/d/${drawer.id}`)
        await page.click(rowOf('Fähre.pdf').querySelector('[data-testid="entry-more"]'))
        const item = [...page.$('entry-menu')!.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((one) => one.textContent === 'Wer hat abgeholt …')
        await page.click(item ?? null)
        times.push(page.$$('pickups-row')[0].textContent ?? '')
        await page.click(page.$('pickups')!.querySelector('[data-close]'))
      }
      expect(times).toEqual(['Nora01.12.2026, 09:00', 'Nora01.12.2026, 17:00'])
    } finally {
      if (zone === undefined) delete zoneEnv.TZ
      else zoneEnv.TZ = zone
    }
  })
})
