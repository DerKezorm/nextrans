// @vitest-environment jsdom
/**
 * TRANS-5, the preview as the page shows it: a click on a file or "Vorschau" opens it large, leafing in the order of
 * the list with buttons and keys, grey at the ends, Esc closes (AC-1, AC-8, EC-11, EC-12); pictures, video and music
 * with the browser's player, PDFs, texts as text (AC-1 to AC-4, EC-3, EC-7); "Keine Vorschau" with "Herunterladen"
 * for the rest and for what the browser cannot show (AC-5, EC-1, EC-4); small pictures on tiles, asked lazily (AC-6,
 * EC-8); a file gone meanwhile (EC-6); opening sees a new file (TRANS-8 AC-2). The server's side is
 * `backend/tests/test_trans5.py`.
 */
import { act } from 'react'

import { ANNA, BEN, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import type { EntryRow } from './drawers/api'

// pdf.js needs a canvas and a worker; its own test is a look at a real PDF (the Playwright run).
vi.mock('./preview/PdfPages', () => ({
  default: ({ url }: { url: string }) => (
    <div data-testid="preview-pdf" data-url={url}>
      pdf
    </div>
  ),
}))

let page: Page
let fetched: string[] = []
const MB = 1024 * 1024

beforeEach(async () => {
  window.localStorage.clear()
  windowWidth(false)
  fetched = []
  const follow = HTMLAnchorElement.prototype.click
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    if (this.hasAttribute('download')) fetched.push(this.getAttribute('href') ?? '')
    else follow.call(this)
  })
  page = await makePage()
})

afterEach(() => {
  page.close()
  vi.restoreAllMocks()
  localStorage.clear()
})

type Kroatien = { drawer: FakeDrawer; files: Record<string, EntryRow> }

/** "Urlaub Kroatien" sorted by name: Fotos (folder), Hafen.jpg, Lied.mp3, Notiz.txt, Reiseplan.pdf, Steuer.docx, Strand.mov. */
function kroatien(level: 'owner' | 'read' = 'owner'): Kroatien {
  localStorage.setItem('nextrans.entries.sort', 'name')
  const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien', level, owner: level === 'owner' ? undefined : ANNA })
  page.server.addEntry(drawer, { name: 'Fotos', kind: 'folder' })
  const files: Record<string, EntryRow> = {}
  for (const [name, size] of [
    ['Hafen.jpg', 4.2 * MB],
    ['Lied.mp3', 3 * MB],
    ['Notiz.txt', 120],
    ['Reiseplan.pdf', 240 * 1024],
    ['Steuer.docx', 80 * 1024],
    ['Strand.mov', 1.8 * 1024 * MB],
  ] as const) {
    files[name] = page.server.addEntry(drawer, { name, size, added_by: ANNA })
  }
  return { drawer, files }
}

const rowOf = (name: string) => page.$$('entry-row').find((row) => row.querySelector('[data-testid="entry-name"]')!.textContent === name)!
const shownName = () => page.$('preview-name')?.textContent
const shownLine = () => page.$('preview-line')?.textContent

async function key(name: string): Promise<void> {
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true }))
  })
  await page.settle()
}

async function fire(element: Element | null, type: string): Promise<void> {
  await act(async () => {
    element!.dispatchEvent(new Event(type))
  })
  await page.settle()
}

describe('TRANS-5 Vorschau', () => {
  it('AC-1, AC-8, EC-11, EC-12: a click opens the picture; arrows and keys leaf in the order of the list, Esc closes', async () => {
    const { drawer, files } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Hafen.jpg'))
    expect(page.$('preview')).not.toBeNull()
    expect(shownName()).toBe('Hafen.jpg')
    const image = page.$('preview-image') as HTMLImageElement
    expect(image.getAttribute('src')).toBe(`/api/previews/entries/${files['Hafen.jpg'].id}/content`)
    // Pictures: size, who, where it stands; folders are not leafed through.
    expect(shownLine()).toBe('4,2 MB · Anna · 1 von 6 in Urlaub Kroatien')
    expect((page.$('preview-previous') as HTMLButtonElement).disabled).toBe(true)
    expect((page.$('preview-next') as HTMLButtonElement).disabled).toBe(false)
    await page.click(page.$('preview-next'))
    expect(shownName()).toBe('Lied.mp3')
    await key('ArrowRight')
    expect(shownName()).toBe('Notiz.txt')
    await key('ArrowLeft')
    await key('ArrowLeft')
    await key('ArrowLeft')
    expect(shownName()).toBe('Hafen.jpg')
    for (let step = 0; step < 8; step++) await key('ArrowRight')
    expect(shownName()).toBe('Strand.mov')
    expect((page.$('preview-next') as HTMLButtonElement).disabled).toBe(true)
    await page.click(page.$('preview-download'))
    expect(fetched).toEqual([`/api/downloads/entries/${files['Strand.mov'].id}`])
    await key('Escape')
    expect(page.$('preview')).toBeNull()
  })

  it('AC-1: "Vorschau" in the menu opens the same; a missing file opens nothing', async () => {
    const { drawer } = kroatien()
    page.server.addEntry(drawer, { name: 'Weg.jpg', missing: true })
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Reiseplan.pdf').querySelector('[data-testid="entry-more"]'))
    const item = [...page.$('entry-menu')!.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((one) => one.textContent === 'Vorschau')
    await page.click(item ?? null)
    expect(shownName()).toBe('Reiseplan.pdf')
    expect(shownLine()).toContain('4 von 6 in Urlaub Kroatien')
    await page.click(page.$('preview-close'))
    await page.click(rowOf('Weg.jpg'))
    expect(page.$('preview')).toBeNull()
  })

  it('AC-2, EC-1: video and music play in the browser\'s player; a film it cannot show gets "Keine Vorschau"', async () => {
    const { drawer, files } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Strand.mov'))
    const video = page.$('preview-video') as HTMLVideoElement
    expect(video.getAttribute('src')).toBe(`/api/previews/entries/${files['Strand.mov'].id}/content`)
    expect(video.controls).toBe(true)
    expect(video.getAttribute('preload')).toBe('metadata')
    // Videos and the rest name when, too.
    expect(shownLine()).toMatch(/^1,8 GB · Anna · .+ · 6 von 6 in Urlaub Kroatien$/)
    // No picture (HEVC in a browser without it): the sound alone is no preview.
    await fire(video, 'loadedmetadata')
    expect(page.$('preview-none')).not.toBeNull()
    await key('Escape')
    await page.click(rowOf('Lied.mp3'))
    const audio = page.$('preview-audio') as HTMLAudioElement
    expect(audio.controls).toBe(true)
    await fire(audio, 'error')
    expect(page.$('preview-none')).not.toBeNull()
  })

  it('AC-3: a PDF is drawn by pdf.js from its address', async () => {
    const { drawer, files } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Reiseplan.pdf'))
    await page.settle()
    expect(page.$('preview-pdf')?.getAttribute('data-url')).toBe(`/api/previews/entries/${files['Reiseplan.pdf'].id}/content`)
  })

  it('AC-4, EC-3, EC-7: a text shows as text, markup and all; a large one says only its beginning shows', async () => {
    const { drawer, files } = kroatien()
    page.server.texts.set(files['Notiz.txt'].id, { text: '<img src=x onerror=alert(1)>\nGrüße aus Split', cut: true })
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Notiz.txt'))
    const text = page.$('preview-text')!
    expect(text.tagName).toBe('PRE')
    expect(text.textContent).toBe('<img src=x onerror=alert(1)>\nGrüße aus Split')
    expect(text.querySelector('img')).toBeNull()
    expect(page.$('preview-cut')!.textContent).toBe('Nur der Anfang der Datei wird gezeigt. Den ganzen Text hast du nach dem Herunterladen.')
  })

  it('AC-5: anything else gets "Keine Vorschau" with its kind and "Herunterladen"', async () => {
    const { drawer, files } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Steuer.docx'))
    expect(page.$('preview')!.getAttribute('data-kind')).toBe('none')
    expect(page.$('preview-kind')!.textContent).toBe('DOCX')
    expect(page.$('preview-none')!.textContent).toContain('Keine Vorschau für diese Datei')
    expect(page.$('preview-download')).toBeNull()
    await page.click(page.$('preview-none-download'))
    expect(fetched).toEqual([`/api/downloads/entries/${files['Steuer.docx'].id}`])
  })

  it('EC-4: a picture the browser cannot draw gets "Keine Vorschau", the next one shows again', async () => {
    const { drawer } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Hafen.jpg'))
    await fire(page.$('preview-image'), 'error')
    expect(page.$('preview-none')).not.toBeNull()
    await key('ArrowRight')
    expect(page.$('preview-audio')).not.toBeNull()
  })

  it('EC-6: a file deleted meanwhile says so instead of showing', async () => {
    const { drawer, files } = kroatien()
    await page.open(`/d/${drawer.id}`)
    await page.click(rowOf('Hafen.jpg'))
    drawer.entries = drawer.entries.filter((entry) => entry.id !== files['Lied.mp3'].id)
    await key('ArrowRight')
    expect(page.$('preview-gone')!.textContent).toBe('Diese Datei ist nicht mehr da.')
  })

  it('AC-7, AC-8: a reader may look; looking downloads nothing; opening a new file sees it (TRANS-8 AC-2)', async () => {
    const { drawer, files } = kroatien('read')
    drawer.fresh.add(files['Hafen.jpg'].id)
    await page.open(`/d/${drawer.id}`)
    expect(rowOf('Hafen.jpg').querySelector('[data-testid="entry-new"]')).not.toBeNull()
    await page.click(rowOf('Hafen.jpg'))
    expect(page.$('preview-image')).not.toBeNull()
    expect(page.server.calls.some((call) => call.path.startsWith('/api/downloads'))).toBe(false)
    expect(fetched).toEqual([])
    await key('Escape')
    expect(rowOf('Hafen.jpg').querySelector('[data-testid="entry-new"]')).toBeNull()
  })

  it('AC-6, EC-8: tiles of pictures show a small picture, asked lazily; the others their ending; the strip stays small', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos' })
    for (let number = 0; number < 2000; number++) page.server.addEntry(drawer, { name: `IMG_${String(number).padStart(4, '0')}.HEIC`, added_by: BEN })
    page.server.addEntry(drawer, { name: 'Vertrag.docx' })
    localStorage.setItem('nextrans.entries.sort', 'name')
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('view-tiles'))
    const thumbs = page.$$('entry-thumb') as HTMLImageElement[]
    expect(thumbs.length).toBeGreaterThan(0)
    // Only the tiles drawn so far, a few hundred of 2,000 (TRANS-4 draws them in steps).
    expect(thumbs.length).toBeLessThan(1000)
    expect(thumbs.every((thumb) => thumb.getAttribute('loading') === 'lazy')).toBe(true)
    // Marked with the file's bytes: a picture the browser kept for another file under the same number never shows.
    expect(thumbs[0].getAttribute('src')).toBe(`/api/previews/entries/${drawer.entries[0].id}/thumb?s=${drawer.entries[0].stamp}`)
    expect(drawer.entries[0].stamp).toMatch(/^stamp\d+$/)
    // No request from the page itself: the browser asks as they come into view.
    expect(page.server.calls.some((call) => call.path.includes('/thumb'))).toBe(false)
    // A picture that fails tries once more, then shows its ending.
    await fire(thumbs[0], 'error')
    const tile = page.$$('entry-tile')[0]
    expect(tile.querySelector('[data-testid="entry-thumb"]')).toBeNull()
    await page.click(page.$$('entry-tile')[5])
    expect(page.$$('preview-strip-item').length).toBe(15)
    expect(shownLine()).toContain('6 von 2001 in Fotos')
  })

  it('EC-9, EC-10: a long name is cut with the whole name on hover; on a phone the viewer fills the screen', async () => {
    windowWidth(true)
    const drawer = page.server.addDrawer({ name: 'Lang' })
    const name = `${'Sehr langer Dateiname '.repeat(8)}.jpg`
    page.server.addEntry(drawer, { name })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('entry-row'))
    expect(page.$('preview-name')!.getAttribute('title')).toBe(name)
    expect(page.$('preview-name')!.className).toContain('truncate')
    expect(page.$('preview')!.className).toContain('inset-0')
    expect(page.$('preview-previous')!.className).toContain('absolute')
  })
})
