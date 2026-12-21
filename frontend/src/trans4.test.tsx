// @vitest-environment jsdom
/**
 * TRANS-4, what lies in a drawer as the page shows it: the list with its columns and folders first (AC-1), a folder
 * with its path and line (AC-2), downloads (AC-3, AC-4), deleting, choosing and moving (AC-5, AC-10, AC-11, EC-5),
 * "Lesen" (AC-6, AC-14), empty drawers (AC-7), the head (AC-8, AC-15), tiles, order and search (AC-9, AC-12, AC-13,
 * EC-17), the phone (AC-16), many entries (EC-1), names (EC-4, EC-12, EC-16), missing files and deleted accounts (EC-6,
 * EC-7), a name taken (EC-8), double clicks (EC-13), an ended session (EC-14) and time zones (EC-18). The server's side
 * is `backend/tests/test_trans4.py`.
 */
import { act } from 'react'

import type { EntryRow } from './drawers/api'
import { ANNA, ME, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import { whenShort } from './drawers/time'

let page: Page
let fetched: string[]

const MB = 1024 * 1024
const GB = 1024 * MB

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  // Wednesday, 9 December 2026, 20:30.
  vi.setSystemTime(new Date(2026, 11, 9, 20, 30, 12))
  window.localStorage.clear()
  windowWidth(false)
  fetched = []
  const follow = HTMLAnchorElement.prototype.click
  // A download link is noted, not followed; the links of the page work as they do.
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    if (this.hasAttribute('download')) fetched.push(this.getAttribute('href') ?? '')
    else follow.call(this)
  })
  page = await makePage()
})

afterEach(() => {
  page.close()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

function at(day: number, hour = 10, minute = 0): string {
  return new Date(2026, 11, day, hour, minute).toISOString()
}

/** "Urlaub Kroatien": the folder "Fotos" with two photos, and three files from two people. */
function kroatien(level: 'owner' | 'edit' | 'read' = 'owner'): { drawer: FakeDrawer; fotos: EntryRow; files: Record<string, EntryRow> } {
  const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien', days: 2, level, owner: level === 'owner' ? ME : ANNA })
  const fotos = page.server.addEntry(drawer, { name: 'Fotos', kind: 'folder', created_at: at(7, 9) })
  const files: Record<string, EntryRow> = {}
  files.hafen = page.server.addEntry(drawer, { name: 'Hafen.jpg', parent_id: fotos.id, size: 180 * MB, created_at: at(7, 9, 5) })
  files.altstadt = page.server.addEntry(drawer, { name: 'Altstadt.jpg', parent_id: fotos.id, size: 200 * MB, created_at: at(8, 9), added_by: ANNA })
  files.strand = page.server.addEntry(drawer, { name: 'Strand.mov', size: 1.8 * GB, created_at: at(9, 18, 12), added_by: ANNA })
  files.plan = page.server.addEntry(drawer, { name: 'Reiseplan.pdf', size: 240 * 1024, created_at: at(7, 11) })
  files.faehre = page.server.addEntry(drawer, { name: 'Fähre Split–Hvar.pdf', size: 96 * 1024, created_at: at(8, 14) })
  return { drawer, fotos, files }
}

const names = () => page.$$('entry-name').map((cell) => cell.textContent)
const rowOf = (name: string) => page.$$('entry-row').find((row) => row.querySelector('[data-testid="entry-name"]')!.textContent === name)!
const tickOf = (name: string) => rowOf(name).querySelector<HTMLInputElement>('[data-testid="entry-tick"]')!
const menuOf = async (name: string) => page.click(rowOf(name).querySelector('[data-testid="entry-more"]'))
const menuTexts = () => [...page.$('entry-menu')!.querySelectorAll('[role="menuitem"]')].map((item) => item.textContent)

async function tick(name: string): Promise<void> {
  await act(async () => tickOf(name).click())
  await page.settle()
}

async function pick(select: HTMLElement | null, value: string): Promise<void> {
  const field = select as HTMLSelectElement
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(field, value)
    field.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await page.settle()
}

async function grow(): Promise<void> {
  vi.useRealTimers()
  for (let i = 0; i < 20; i++) await act(async () => await new Promise((resolve) => setTimeout(resolve, 20)))
}

describe('TRANS-4 the contents of a drawer', () => {
  it('TRANS-4 AC-1, AC-8, AC-15: the head, the columns, folders first, who put what in and when', async () => {
    const { drawer } = kroatien()
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-chip')!.textContent).toBe('Läuft in 2 Tagen ab · Fr, 11.12., 20:30')
    expect(page.$('drawer-size')!.textContent).toBe('4 Einträge · 2,2 GB')
    expect(page.$('drawer-zip')!.textContent).toBe('Alles als ZIP')
    expect(page.$('drawer-more')).not.toBeNull()
    expect(page.$('put-in')!.textContent).toBe('Ablegen')
    const heads = [...page.$('entry-list')!.querySelectorAll('th')].map((cell) => cell.textContent)
    expect(heads).toEqual(['', 'Name', 'Abgelegt', 'Größe', 'Abgeholt', 'Aktionen'])
    expect(names()).toEqual(['Fotos', 'Strand.mov', 'Fähre Split–Hvar.pdf', 'Reiseplan.pdf'])
    expect(page.$$('entry-who').map((cell) => cell.textContent)).toEqual(['Tester · Mo 7.12.', 'Anna · heute 18:12', 'Tester · gestern 14:00', 'Tester · Mo 7.12.'])
    expect(page.$$('entry-size').map((cell) => cell.textContent)).toEqual(['2 Dateien · 380 MB', '1,8 GB', '96 KB', '240 KB'])
    expect(page.$$('entry-more')).toHaveLength(4)
    expect(page.$('drop-hint')!.textContent).toBe('Dateien ins Fenster ziehen, um sie abzulegen.')
  })

  it('TRANS-4 AC-2, AC-4: a folder shows its path, its line and "Ordner als ZIP"; the path leads back up', async () => {
    const { drawer, fotos } = kroatien()
    const deeper = page.server.addEntry(drawer, { name: 'Tag 1', kind: 'folder', parent_id: fotos.id, created_at: at(9) })
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Fotos'))
    expect(page.where()).toBe(`/d/${drawer.id}/f/${fotos.id}`)
    expect(names()).toEqual(['Tag 1', 'Altstadt.jpg', 'Hafen.jpg'])
    expect([...page.$('folder-path')!.querySelectorAll('a, [aria-current]')].map((step) => step.textContent)).toEqual(['Urlaub Kroatien', 'Fotos'])
    expect(page.$('folder-line')!.textContent).toBe('2 Dateien · 380 MB · abgelegt von Tester und Anna')
    await page.click(page.$('folder-zip'))
    expect(fetched).toEqual([`/api/downloads/drawers/${drawer.id}/zip?folder=${fotos.id}`])
    await page.click(rowOf('Tag 1'))
    expect(page.where()).toBe(`/d/${drawer.id}/f/${deeper.id}`)
    expect([...page.$('folder-path')!.querySelectorAll('a, [aria-current]')].map((step) => step.textContent)).toEqual(['Urlaub Kroatien', 'Fotos', 'Tag 1'])
    expect(page.$('entries-empty')!.textContent).toContain('Dieser Ordner ist leer.')
    await page.click(page.$('folder-path')!.querySelectorAll('a')[1])
    expect(page.where()).toBe(`/d/${drawer.id}/f/${fotos.id}`)
    await page.click(page.$('folder-path')!.querySelector('a'))
    expect(page.where()).toBe(`/d/${drawer.id}`)
    await page.click(page.$('drawer-zip'))
    expect(fetched.at(-1)).toBe(`/api/downloads/drawers/${drawer.id}/zip`)
  })

  it('TRANS-4 AC-3, AC-14: a file\'s menu downloads it unchanged; owner and "Bearbeiten" have every command', async () => {
    const { drawer, files } = kroatien('edit')
    await page.open(`/d/${drawer.id}`)
    await menuOf('Strand.mov')
    expect(menuTexts()).toEqual(['Vorschau', 'Herunterladen', 'Wer hat abgeholt …', 'Umbenennen', 'Verschieben …', 'Löschen'])
    await page.click(page.$('entry-download'))
    expect(fetched).toEqual([`/api/downloads/entries/${files.strand.id}`])
    await menuOf('Fotos')
    expect(menuTexts()).toEqual(['Als ZIP herunterladen', 'Wer hat abgeholt …', 'Umbenennen', 'Verschieben …', 'Löschen'])
  })

  it('TRANS-4 AC-6, AC-14: with "Lesen" there is nothing to change, only downloads and the hint', async () => {
    const { drawer } = kroatien('read')
    await page.open(`/d/${drawer.id}`)
    expect(page.$('read-hint')!.textContent).toBe('Mit „Lesen“ siehst und lädst du alles, legst aber nichts ab und löschst nichts. Unter „…“: Schublade verlassen.')
    expect(page.$('put-in')).toBeNull()
    expect(page.$('drawer-zip')!.textContent).toBe('Alles als ZIP')
    const heads = [...page.$('entry-list')!.querySelectorAll('th')].map((cell) => cell.textContent)
    expect(heads).not.toContain('Abgeholt')
    await menuOf('Strand.mov')
    expect(menuTexts()).toEqual(['Vorschau', 'Herunterladen'])
    await page.click(page.$('entry-download'))
    await tick('Strand.mov')
    expect(page.$('choice-zip')).not.toBeNull()
    expect(page.$('choice-move')).toBeNull()
    expect(page.$('choice-delete')).toBeNull()
  })

  it('TRANS-4 AC-7: an empty drawer says so, with the way in only for those who may put in', async () => {
    const own = page.server.addDrawer({ name: 'Leer', days: 5 })
    await page.open(`/d/${own.id}`)
    expect(page.$('entries-empty')!.textContent).toBe('Diese Schublade ist noch leer.Dateien ins Fenster ziehen oder oben „Ablegen“ wählen.')
    expect(page.$('entries-tools')).toBeNull()
    page.close()
    page = await makePage()
    const theirs = page.server.addDrawer({ name: 'Leer', days: 5, level: 'read', owner: ANNA })
    await page.open(`/d/${theirs.id}`)
    expect(page.$('entries-empty')!.textContent).toBe('Diese Schublade ist noch leer.')
  })

  it('TRANS-4 AC-5, AC-10: three ticked files download as one ZIP, once for a double click, and are deleted for good', async () => {
    const { drawer, files } = kroatien()
    await page.open(`/d/${drawer.id}`)
    for (const name of ['Strand.mov', 'Reiseplan.pdf', 'Fähre Split–Hvar.pdf']) await tick(name)
    expect(page.$('choice-count')!.textContent).toBe('3 ausgewählt')
    page.server.hold.add(`POST /api/drawers/${drawer.id}/zip`)
    await page.click(page.$('choice-zip'))
    await page.click(page.$('choice-zip'))
    expect(page.server.count('POST', `/api/drawers/${drawer.id}/zip`)).toBe(1)
    page.server.hold.clear()
    page.close()
    page = await makePage()
    page.server.drawers.push(drawer)
    await page.open(`/d/${drawer.id}`)
    for (const name of ['Strand.mov', 'Reiseplan.pdf', 'Fähre Split–Hvar.pdf']) await tick(name)
    await page.click(page.$('choice-zip'))
    const asked = page.server.calls.find((call) => call.path === `/api/drawers/${drawer.id}/zip`)!.body as { ids: number[] }
    expect(new Set(asked.ids)).toEqual(new Set([files.strand.id, files.plan.id, files.faehre.id]))
    expect(fetched).toEqual(['/api/downloads/choices/ticket-1'])
    await page.click(page.$('choice-delete'))
    expect(page.$('delete-entries')!.textContent).toContain('3 Einträge löschen?')
    page.server.hold.add(`POST /api/drawers/${drawer.id}/entries/delete`)
    const confirm = [...page.$('delete-entries')!.querySelectorAll('button')].find((button) => button.textContent === 'Endgültig löschen')!
    await page.click(confirm)
    await page.click(confirm)
    expect(page.server.count('POST', `/api/drawers/${drawer.id}/entries/delete`)).toBe(1)
    page.server.hold.clear()
    page.close()
    page = await makePage()
    page.server.drawers.push(drawer)
    await page.open(`/d/${drawer.id}`)
    await tick('Strand.mov')
    await tick('Reiseplan.pdf')
    await page.click(page.$('choice-delete'))
    await page.click([...page.$('delete-entries')!.querySelectorAll('button')].find((button) => button.textContent === 'Endgültig löschen')!)
    expect(names()).toEqual(['Fotos', 'Fähre Split–Hvar.pdf'])
    expect(page.$('choice-bar')).toBeNull()
  })

  it('TRANS-4 AC-5: deleting a folder names what goes with it', async () => {
    const { drawer } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await menuOf('Fotos')
    await page.click(page.$('entry-delete'))
    expect(page.$('delete-entries')!.textContent).toContain('„Fotos“ löschen?')
    expect(page.$('delete-entries')!.textContent).toContain('Mit allem darin (2 Dateien, 380 MB) sofort endgültig weg')
  })

  it('TRANS-4 AC-11, EC-5: moving offers the folders of this drawer, never the folder itself or below it', async () => {
    const { drawer, fotos } = kroatien()
    const tag = page.server.addEntry(drawer, { name: 'Tag 1', kind: 'folder', parent_id: fotos.id })
    const docs = page.server.addEntry(drawer, { name: 'Dokumente', kind: 'folder' })
    page.server.addDrawer({ name: 'Andere Schublade', days: 3 })
    await page.open(`/d/${drawer.id}`)
    await menuOf('Fotos')
    await page.click(page.$('entry-move'))
    const targets = () => page.$$('move-target').map((button) => button.textContent)
    expect(targets()).toEqual(['Urlaub Kroatien', 'Dokumente'])
    expect((page.$('move-entries-save') as HTMLButtonElement).disabled).toBe(true)
    await page.click(page.$$('move-target')[0])
    expect((page.$('move-entries-save') as HTMLButtonElement).disabled).toBe(true)
    await page.click(page.$$('move-target')[1])
    await page.click(page.$('move-entries-save'))
    expect(page.server.calls.find((call) => call.path.endsWith('/entries/move'))!.body).toEqual({ ids: [fotos.id], target_id: docs.id })
    expect(names()).toEqual(['Dokumente', 'Strand.mov', 'Fähre Split–Hvar.pdf', 'Reiseplan.pdf'])
    // Three ticked files into a folder below.
    await tick('Strand.mov')
    await tick('Reiseplan.pdf')
    await tick('Fähre Split–Hvar.pdf')
    await page.click(page.$('choice-move'))
    expect(targets()).toEqual(['Urlaub Kroatien', 'Dokumente', 'Fotos', 'Tag 1'])
    await page.click(page.$$('move-target')[3])
    await page.click(page.$('move-entries-save'))
    expect(page.server.drawers[0].entries.filter((entry) => entry.parent_id === tag.id).map((entry) => entry.name).sort()).toEqual(['Fähre Split–Hvar.pdf', 'Reiseplan.pdf', 'Strand.mov'])
    expect(names()).toEqual(['Dokumente'])
  })

  it('TRANS-4 AC-9: list and tiles, with picture, name and size', async () => {
    const { drawer } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('view-tiles'))
    expect(page.$('entry-list')).toBeNull()
    const tiles = page.$$('entry-tile')
    expect(tiles.map((tile) => tile.querySelector('[data-testid="entry-name"]')!.textContent)).toEqual(['Fotos', 'Strand.mov', 'Fähre Split–Hvar.pdf', 'Reiseplan.pdf'])
    expect(tiles.map((tile) => tile.querySelector('[data-testid="entry-size"]')!.textContent)).toEqual(['2 Dateien · 380 MB', '1,8 GB', '96 KB', '240 KB'])
    expect(tiles[1].textContent).toContain('MOV')
    await page.click(tiles[0])
    expect(page.where()).toBe(`/d/${drawer.id}/f/${page.server.drawers[0].entries[0].id}`)
    expect(page.$$('entry-tile')).toHaveLength(2)
    await page.click(page.$('view-list'))
    expect(page.$('entry-list')).not.toBeNull()
  })

  it('TRANS-4 AC-12: by name, date or size; newest first by default, folders always first', async () => {
    const { drawer } = kroatien()
    page.server.addEntry(drawer, { name: 'Belege', kind: 'folder', created_at: at(9, 20) })
    await page.open(`/d/${drawer.id}`)
    expect((page.$('entries-sort') as HTMLSelectElement).value).toBe('date')
    expect(names()).toEqual(['Belege', 'Fotos', 'Strand.mov', 'Fähre Split–Hvar.pdf', 'Reiseplan.pdf'])
    await pick(page.$('entries-sort'), 'name')
    expect(names()).toEqual(['Belege', 'Fotos', 'Fähre Split–Hvar.pdf', 'Reiseplan.pdf', 'Strand.mov'])
    await pick(page.$('entries-sort'), 'size')
    expect(names()).toEqual(['Fotos', 'Belege', 'Strand.mov', 'Reiseplan.pdf', 'Fähre Split–Hvar.pdf'])
  })

  it('TRANS-4 AC-13, EC-17: the search finds a file three folders deep; nothing found says so', async () => {
    const { drawer, fotos } = kroatien()
    const one = page.server.addEntry(drawer, { name: 'Tag 1', kind: 'folder', parent_id: fotos.id })
    const evening = page.server.addEntry(drawer, { name: 'Abend', kind: 'folder', parent_id: one.id })
    page.server.addEntry(drawer, { name: 'Sonnenuntergang.jpg', parent_id: evening.id, size: 4 * MB })
    await page.open(`/d/${drawer.id}`)
    await page.type(page.$('entries-search')!.querySelector('input') ?? page.$('entries-search'), 'sonnen')
    expect(names()).toEqual(['Sonnenuntergang.jpg'])
    expect(page.$('entry-where')!.textContent).toBe('Urlaub Kroatien › Fotos › Tag 1 › Abend')
    await page.type(page.$('entries-search')!.querySelector('input') ?? page.$('entries-search'), 'Mond')
    expect(page.$('search-empty')!.textContent).toBe('Nichts gefunden für „Mond“.')
    // A piece from the middle of the name finds it too, in any case.
    await page.type(page.$('entries-search')!.querySelector('input') ?? page.$('entries-search'), 'UNTERGANG')
    expect(names()).toEqual(['Sonnenuntergang.jpg'])
  })

  it('TRANS-4 AC-16: a phone shows the short head and a plain list with "›" at folders', async () => {
    windowWidth(true)
    const { drawer } = kroatien()
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-back')!.textContent).toBe('Schubladen')
    expect(page.$('drawer-chip')!.textContent).toBe('Noch 2 Tage')
    expect(page.$('drawer-size')!.textContent).toBe('2,2 GB')
    expect(page.$$('entry-line').map((line) => line.textContent)).toEqual(['2 Dateien', '1,8 GB · von Anna, heute', '96 KB · von Tester, gestern', '240 KB · von Tester, Mo 7.12.'])
    expect(rowOf('Fotos').querySelector('[data-testid="entry-into"]')).not.toBeNull()
    expect(page.$('put-in-phone')).not.toBeNull()
  })

  it('TRANS-4 EC-1: 2,000 photos are all there and sort at once', { timeout: 60_000 }, async () => {
    // jsdom has no EventSource, so the page would ask again every 15 seconds on real timers (LiveRefresh). On a slow
    // runner this test takes longer than that, and the poll looked like sorting had asked the server. A live stream
    // that stays quiet keeps the poll off; what is counted below is then only what sorting asks.
    vi.stubGlobal('EventSource', class {
      onopen: (() => void) | null = null
      onerror: (() => void) | null = null
      addEventListener(): void {}
      close(): void {}
    })
    const drawer = page.server.addDrawer({ name: 'Viele', days: 5 })
    for (let index = 0; index < 2000; index++) {
      page.server.addEntry(drawer, { name: `IMG_${String(index).padStart(4, '0')}.jpg`, size: (index % 97) * MB, created_at: new Date(2026, 11, 1, 0, index % 60, Math.floor(index / 60)).toISOString() })
    }
    await page.open(`/d/${drawer.id}`)
    expect(page.$$('entry-row').length).toBeLessThanOrEqual(300)
    await grow()
    expect(page.$$('entry-row')).toHaveLength(2000)
    // "At once" means the page sorts what it holds, without asking the server again. A clock here measured the
    // machine: jsdom needs seconds for 2,000 rows on a slow runner.
    const asked = page.server.calls.length
    await pick(page.$('entries-sort'), 'name')
    expect(page.server.calls.slice(asked).filter((call) => call.path.startsWith('/api/drawers'))).toEqual([])
    expect(names().slice(0, 2)).toEqual(['IMG_0000.jpg', 'IMG_0001.jpg'])
    expect(page.$$('entry-row')).toHaveLength(2000)
  })

  it('TRANS-4 EC-4, EC-12, EC-16: umlauts, emoji, markup and 200 characters stay text, cut with the full name on hover', async () => {
    const drawer = page.server.addDrawer({ name: 'Namen', days: 5 })
    const markup = '<img src=x onerror=alert(1)> 🎉'
    const long = `Übergabe ${'ä'.repeat(186)} 🎉.pdf`
    const folder = page.server.addEntry(drawer, { name: markup, kind: 'folder' })
    page.server.addEntry(drawer, { name: long, size: 10 })
    page.server.addEntry(drawer, { name: 'Grüße 👋.txt', size: 10, added_by: { id: 9, name: markup, avatar: null, gone: false } })
    await page.open(`/d/${drawer.id}`)
    expect(names()).toEqual([markup, 'Grüße 👋.txt', long])
    expect(page.$$('entry-who')[1].textContent).toBe(`${markup} · heute 20:30`)
    const cell = rowOf(long).querySelector<HTMLElement>('[data-testid="entry-name"]')!
    expect(cell.className).toContain('truncate')
    expect(cell.title).toBe(long)
    await menuOf(markup)
    expect(page.$('entry-menu')!.getAttribute('aria-label')).toBe(`Aktionen für „${markup}“`)
    await page.click(page.$('view-tiles'))
    expect(page.$$('entry-tile').map((tile) => tile.querySelector('[data-testid="entry-name"]')!.textContent)).toEqual([markup, 'Grüße 👋.txt', long])
    await page.click(page.$$('entry-tile')[0])
    expect(page.$('folder-path')!.textContent).toContain(markup)
    expect(page.where()).toBe(`/d/${drawer.id}/f/${folder.id}`)
    expect(document.querySelector('img[src="x"]')).toBeNull()
  })

  it('TRANS-4 EC-6, EC-7: a missing file stands grey and can only be deleted; a deleted account is named so', async () => {
    const drawer = page.server.addDrawer({ name: 'Nach Sicherung', days: 5 })
    page.server.addEntry(drawer, { name: 'Weg.mov', size: 5 * GB, missing: true, created_at: at(8) })
    page.server.addEntry(drawer, { name: 'Von früher.pdf', size: 10, added_by: null, created_at: at(7) })
    await page.open(`/d/${drawer.id}`)
    const missing = rowOf('Weg.mov')
    expect(missing.dataset.missing).toBe('true')
    expect(missing.className).toContain('opacity-55')
    expect(missing.querySelector('[data-testid="entry-size"]')!.textContent).toBe('Datei fehlt')
    await menuOf('Weg.mov')
    expect(menuTexts()).toEqual(['Löschen'])
    expect(rowOf('Von früher.pdf').querySelector('[data-testid="entry-who"]')!.textContent).toBe('von gelöschtem Konto · Mo 7.12.')
  })

  it('TRANS-4 EC-8, EC-11: a name taken at the same place, or with a slash, is refused with its sentence', async () => {
    const { drawer } = kroatien()
    page.server.failures.set(`PATCH /api/drawers/${drawer.id}/entries/${page.server.drawers[0].entries.find((entry) => entry.name === 'Fähre Split–Hvar.pdf')!.id}`, { status: 422, code: 'name_slash' })
    await page.open(`/d/${drawer.id}`)
    await menuOf('Strand.mov')
    await page.click(page.$('entry-rename'))
    await page.type(page.$('rename-entry-name'), 'reiseplan.pdf')
    await page.click(page.$('rename-entry-save'))
    expect(page.$('rename-entry')!.textContent).toContain('Dieser Name ist hier schon vergeben.')
    await page.type(page.$('rename-entry-name'), '  Strandtag.mov  ')
    await page.click(page.$('rename-entry-save'))
    expect(page.$('rename-entry')).toBeNull()
    expect(names()).toContain('Strandtag.mov')
    await menuOf('Fähre Split–Hvar.pdf')
    await page.click(page.$('entry-rename'))
    await page.type(page.$('rename-entry-name'), 'a/b')
    await page.click(page.$('rename-entry-save'))
    expect(page.$('rename-entry')!.textContent).toContain('Ein Name darf keinen Schrägstrich enthalten.')
  })

  it('TRANS-4 EC-14: an ended session before renaming leads to the sign-in, nothing changed', async () => {
    const { drawer } = kroatien()
    await page.open(`/d/${drawer.id}`)
    const strand = page.server.drawers[0].entries.find((entry) => entry.name === 'Strand.mov')!
    page.server.failures.set(`PATCH /api/drawers/${drawer.id}/entries/${strand.id}`, { status: 401, code: 'sign_in_required' })
    const signedOut = vi.fn()
    window.addEventListener('nextrans:signed-out', signedOut)
    await menuOf('Strand.mov')
    await page.click(page.$('entry-rename'))
    await page.type(page.$('rename-entry-name'), 'Neu.mov')
    await page.click(page.$('rename-entry-save'))
    window.removeEventListener('nextrans:signed-out', signedOut)
    expect(signedOut).toHaveBeenCalledTimes(1)
    expect(strand.name).toBe('Strand.mov')
  })

  it('TRANS-4 EC-18: the time a file came in stands in the zone of the person looking', () => {
    const moment = new Date('2026-12-09T17:12:00Z')
    const now = new Date('2026-12-09T17:30:00Z').getTime()
    const words = { today: 'heute', yesterday: 'gestern' }
    expect(whenShort(moment, now, 'de', words, 'Europe/Berlin')).toBe('heute 18:12')
    expect(whenShort(moment, now, 'de', words, 'Asia/Tokyo')).toBe('heute 02:12')
    expect(whenShort(moment, now + 5 * 3600 * 1000, 'de', words, 'Europe/Berlin')).toBe('heute 18:12')
    expect(whenShort(moment, now + 8 * 3600 * 1000, 'de', words, 'Europe/Berlin')).toBe('gestern 18:12')
  })
})
