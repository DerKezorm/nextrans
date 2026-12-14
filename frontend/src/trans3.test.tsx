// @vitest-environment jsdom
/**
 * TRANS-3, putting in as the page shows it: by the button and by dropping, files and folders with their structure
 * into the open folder (AC-1, AC-2, EC-5), the window "Ablegen" (AC-3, EC-13), going on after a break (AC-4,
 * EC-11), refused before a byte (AC-5), nothing for "Lesen" (AC-6), "Neuer Ordner" (AC-7, EC-12), the drop area with its
 * limits (AC-8), the phone (AC-9), closing the window (EC-3) and an upload that loses its target (EC-10). The tus
 * client is replaced by a stand-in the tests drive; the server's side is `backend/tests/test_trans3.py`.
 */
import { act } from 'react'
import type * as tus from 'tus-js-client'

import { ANNA } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import { forgetUploads, setUploadMaker } from './uploads/manager'

let page: Page
let made: FakeUpload[]

class FakeUpload {
  url: string | null = null
  started = 0
  aborted: boolean | undefined
  constructor(
    public file: File,
    public options: tus.UploadOptions,
  ) {
    made.push(this)
  }
  start() {
    this.started++
    this.url ??= `/api/uploads/u${made.indexOf(this)}`
  }
  abort(terminate?: boolean) {
    this.aborted = terminate
    return Promise.resolve()
  }
  async progress(sent: number) {
    await act(async () => this.options.onProgress?.(sent, this.file.size))
    await wait(300)
  }
  async succeed() {
    await act(async () => this.options.onSuccess?.({ lastResponse: {} as tus.HttpResponse }))
    await page.settle()
  }
  async fail(status: number, code = '', values: Record<string, unknown> = {}) {
    const response = status ? { getStatus: () => status, getBody: () => JSON.stringify({ detail: { code, ...values } }), getHeader: () => undefined, getUnderlyingObject: () => null } : null
    await act(async () => this.options.onError?.(Object.assign(new Error('tus'), { originalResponse: response }) as unknown as tus.DetailedError))
    await page.settle()
  }
}

async function wait(ms: number): Promise<void> {
  await act(async () => await new Promise((resolve) => setTimeout(resolve, ms)))
}

const GB = 1024 ** 3

function file(name: string, size = 10, type = 'application/octet-stream'): File {
  const made = new File(['x'.repeat(Math.min(size, 16))], name, { type })
  Object.defineProperty(made, 'size', { value: size })
  return made
}

beforeEach(async () => {
  made = []
  setUploadMaker((chosen, options) => new FakeUpload(chosen, options))
  windowWidth(false)
  page = await makePage()
})

afterEach(() => {
  page.close()
  forgetUploads()
})

async function choose(input: HTMLElement | null, files: File[]): Promise<void> {
  const field = input as HTMLInputElement
  Object.defineProperty(field, 'files', { configurable: true, value: files })
  await act(async () => field.dispatchEvent(new Event('change', { bubbles: true })))
  await page.settle()
}

type FakeEntry = { name: string; isFile: boolean; isDirectory: boolean; file?: (done: (found: File) => void) => void; createReader?: () => { readEntries: (done: (batch: FakeEntry[]) => void) => void } }

function fileEntry(found: File): FakeEntry {
  return { name: found.name, isFile: true, isDirectory: false, file: (done) => done(found) }
}

function folderEntry(name: string, children: FakeEntry[]): FakeEntry {
  return {
    name,
    isFile: false,
    isDirectory: true,
    createReader: () => {
      let given = false
      return {
        readEntries: (done) => {
          const batch = given ? [] : children
          given = true
          done(batch)
        },
      }
    },
  }
}

function transfer(entries: FakeEntry[]): DataTransfer {
  return {
    types: ['Files'],
    items: entries.map((entry) => ({ kind: 'file', type: entry.isDirectory ? '' : 'image/jpeg', webkitGetAsEntry: () => entry })),
    files: [],
    dropEffect: 'none',
  } as unknown as DataTransfer
}

async function drag(kind: 'dragenter' | 'drop', data: DataTransfer): Promise<void> {
  const event = new Event(kind, { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', { value: data })
  await act(async () => page.$('drop-zone')!.dispatchEvent(event))
  await page.settle()
}

function ownDrawer() {
  return page.server.addDrawer({ name: 'Urlaub Kroatien', days: 2 })
}

/** Lets every upload from `from` on arrive, also those that only start once others are done. */
async function arriveFrom(from: number): Promise<void> {
  for (let index = from; index < made.length; index++) await act(async () => made[index].options.onSuccess?.({ lastResponse: {} as tus.HttpResponse }))
  await page.settle()
}

const rows = () => page.$$('upload-row')
const names = () => page.$$('upload-name').map((row) => row.textContent)
const states = () => page.$$('upload-state').map((row) => row.textContent)

describe('TRANS-3 putting in', () => {
  it('TRANS-3 AC-1: files chosen with "Ablegen" go into the open folder; the hint stands under the list', async () => {
    const drawer = ownDrawer()
    const photos = page.server.addEntry(drawer, { name: 'Fotos', kind: 'folder' })
    await page.open(`/d/${drawer.id}/f/${photos.id}`)
    expect(page.$('drop-hint')!.textContent).toBe('Dateien ins Fenster ziehen, um sie abzulegen.')
    await page.click(page.$('put-in'))
    expect(page.$('put-menu')!.textContent).toContain('Dateien …')
    expect(page.$('put-menu')!.textContent).toContain('Ordner …')
    await choose(page.$('put-files-input'), [file('Hafen.jpg', 2000), file('Reiseplan.pdf', 300)])
    expect(made.map((upload) => upload.options.metadata)).toEqual([
      { drawer: String(drawer.id), name: 'Hafen.jpg', folder: String(photos.id) },
      { drawer: String(drawer.id), name: 'Reiseplan.pdf', folder: String(photos.id) },
    ])
    expect(made.every((upload) => upload.started === 1 && upload.options.endpoint === '/api/uploads')).toBe(true)
    const before = page.server.count('GET', `/api/drawers/${drawer.id}`)
    await made[0].succeed()
    await wait(1100)
    expect(page.server.count('GET', `/api/drawers/${drawer.id}`)).toBeGreaterThan(before)
    expect(states()[0]).toBe('fertig')
  })

  it('TRANS-3 AC-1, AC-2, EC-5: a dropped folder makes its folders first, empty ones too, then its files go in', async () => {
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    const tree = folderEntry('Altstadt', [
      fileEntry(file('a.jpg', 100)),
      folderEntry('Tag 1', [folderEntry('Abend', [fileEntry(file('b.jpg', 100))]), fileEntry(file('leer.txt', 0))]),
      folderEntry('leer', []),
    ])
    await drag('drop', transfer([tree, fileEntry(file('lose.pdf', 50))]))
    await page.settle()
    // Three at a time: the fourth file starts once one is done.
    expect(made).toHaveLength(3)
    await arriveFrom(0)
    const folders = page.server.calls.filter((call) => call.method === 'POST' && call.path.endsWith('/folders')).map((call) => call.body as { name: string; parent_id: number | null })
    expect(folders.map((call) => call.name)).toEqual(['Altstadt', 'Tag 1', 'Abend', 'leer'])
    const byName = Object.fromEntries(page.server.drawers[0].entries.map((entry) => [entry.name, entry]))
    expect(folders[0].parent_id).toBeNull()
    expect(folders[1].parent_id).toBe(byName['Altstadt'].id)
    expect(folders[2].parent_id).toBe(byName['Tag 1'].id)
    expect(folders[3].parent_id).toBe(byName['Altstadt'].id)
    const sent = Object.fromEntries(made.map((upload) => [upload.file.name, upload.options.metadata!.folder ?? null]))
    expect(sent).toEqual({ 'lose.pdf': null, 'a.jpg': String(byName['Altstadt'].id), 'b.jpg': String(byName['Abend'].id), 'leer.txt': String(byName['Tag 1'].id) })
    expect(names()).toEqual(['lose.pdf · 50 B', 'Altstadt (Ordner, 3 Dateien)'])
  })

  it('TRANS-3 AC-3, EC-13: the window counts what is done, shows the time left, the progress, and cancels a file', async () => {
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    const long = `${'Sehr langer Dateiname '.repeat(9).slice(0, 196)}.mov`
    const folder = folderEntry('Altstadt', Array.from({ length: 18 }, (_, index) => fileEntry(file(`${index}.jpg`, 10))))
    await choose(page.$('put-files-input'), [file('Hafen.jpg', 1000), file('Bootstour.mov', 1000 * 1024 * 1024), file(long, 820 * 1024 * 1024)])
    await drag('drop', transfer([folder]))
    expect(page.$('upload-count')!.textContent).toBe('Ablegen · 0 von 4 fertig')
    await made[0].succeed()
    await arriveFrom(3)
    expect(page.$('upload-count')!.textContent).toBe('Ablegen · 2 von 4 fertig')
    expect(names()[3]).toBe('Altstadt (Ordner, 18 Dateien)')
    await made[1].progress(100 * 1024 * 1024)
    await wait(1100)
    await made[1].progress(300 * 1024 * 1024)
    await wait(1100)
    expect(states()[1]).toBe('30 %')
    expect(page.$('upload-left')!.textContent).toMatch(/^noch etwa \d+ (Sek|Min)\.$/)
    const longName = page.$$('upload-name')[2]
    expect(longName.className).toContain('truncate')
    expect(longName.title).toBe(`${long} · 820 MB`)
    const cancels = page.$$('upload-cancel')
    expect(cancels.map((button) => button.textContent)).toEqual(['Abbrechen', 'Abbrechen'])
    await page.click(cancels[0])
    expect(made[1].aborted).toBe(true)
    expect(rows()).toHaveLength(3)
  })

  it('TRANS-3 AC-4, EC-11: a break says "unterbrochen, geht weiter" and goes on when the connection is back', async () => {
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    await choose(page.$('put-files-input'), [file('Abendessen.mov', 820 * 1024 * 1024)])
    await made[0].progress(250 * 1024 * 1024)
    await made[0].fail(0)
    expect(states()).toEqual(['unterbrochen, geht weiter'])
    expect(page.$('upload-row')!.dataset.state).toBe('paused')
    await act(async () => window.dispatchEvent(new Event('online')))
    await page.settle()
    expect(made).toHaveLength(1)
    expect(made[0].started).toBe(2)
    // The server restarted (502) or the page was in the background: the same.
    await made[0].fail(502)
    expect(states()).toEqual(['unterbrochen, geht weiter'])
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' })
    await act(async () => document.dispatchEvent(new Event('visibilitychange')))
    await page.settle()
    expect(made[0].started).toBe(3)
    // Another page of the app: the window stays.
    await page.click(page.$('sidebar-account'))
    expect(page.$('upload-panel')).not.toBeNull()
  })

  it('TRANS-3 AC-4: a piece out of step (409) starts the same upload again, which asks the server where it stands', async () => {
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    await choose(page.$('put-files-input'), [file('Abendessen.mov', 820 * 1024 * 1024)])
    await made[0].progress(250 * 1024 * 1024)
    const url = made[0].url
    await made[0].fail(409, 'offset_mismatch')
    expect(states()).toEqual(['unterbrochen, geht weiter'])
    await act(async () => window.dispatchEvent(new Event('online')))
    await page.settle()
    // The same upload at the same address: tus asks with HEAD how far it got and sends only the rest.
    expect(made).toHaveLength(1)
    expect(made[0].started).toBe(2)
    expect(made[0].url).toBe(url)
  })

  it('TRANS-3 AC-5: too large or beyond the room is refused before a byte, with its reason and "Ausblenden"', async () => {
    const drawer = ownDrawer()
    page.server.limits.room = 1 * GB
    page.server.roomUsed = 900 * 1024 * 1024
    await page.open(`/d/${drawer.id}`)
    await choose(page.$('put-files-input'), [file('Film komplett.mkv', 24 * GB), file('Bootstour.mov', 200 * 1024 * 1024), file('klein.txt', 10)])
    expect(made.map((upload) => upload.file.name)).toEqual(['klein.txt'])
    expect(names()[0]).toBe('Film komplett.mkv · 24 GB')
    expect(states().slice(0, 2)).toEqual(['zu groß (höchstens 20 GB)', 'passt nicht mehr in deinen Platz'])
    expect(page.$$('upload-dismiss').map((button) => button.textContent)).toEqual(['Ausblenden', 'Ausblenden'])
    await page.click(page.$$('upload-dismiss')[0])
    expect(names()).toEqual(['Bootstour.mov · 200 MB', 'klein.txt · 10 B'])
  })

  it('TRANS-3 AC-5, TRANS-7: in somebody else\'s drawer the server refuses before a byte and names the owner\'s room; the page never learns the owner\'s room', async () => {
    const drawer = page.server.addDrawer({ name: 'Hochzeit Ida', days: 5, level: 'edit', owner: ANNA })
    page.server.limits.room = 1 * GB
    page.server.roomUsed = 1 * GB
    await page.open(`/d/${drawer.id}`)
    expect(page.server.detail(drawer).room_used).toBeNull()
    await choose(page.$('put-files-input'), [file('a.jpg', 10)])
    expect(made).toHaveLength(1)
    await made[0].fail(413, 'room_full', { own: false })
    expect(states()).toEqual(['passt nicht mehr in den Platz des Besitzers'])
  })

  it('TRANS-3 AC-6: with "Lesen" there is no button, no drop area and no "Neuer Ordner"', async () => {
    const drawer = page.server.addDrawer({ name: 'Hochzeit Ida', days: 5, level: 'read', owner: ANNA })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-page')).not.toBeNull()
    expect(page.$('put-in')).toBeNull()
    expect(page.$('drop-zone')).toBeNull()
    expect(page.$('drop-hint')).toBeNull()
    expect(page.$('put-new-folder')).toBeNull()
    windowWidth(true)
    page.close()
    page = await makePage()
    page.server.addDrawer({ ...drawer, id: drawer.id })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('put-bar')).toBeNull()
    expect(page.$('drawer-new-folder')).toBeNull()
  })

  it('TRANS-3 AC-7, EC-12: "Neuer Ordner" makes a folder by hand, once for a double click', async () => {
    const drawer = page.server.addDrawer({ name: 'Hochzeit Ida', days: 5, level: 'edit', owner: ANNA })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('put-in'))
    await page.click(page.$('put-new-folder'))
    expect((page.$('new-folder-save') as HTMLButtonElement).disabled).toBe(true)
    await page.type(page.$('new-folder-name'), '   ')
    expect((page.$('new-folder-save') as HTMLButtonElement).disabled).toBe(true)
    await page.type(page.$('new-folder-name'), '  Bilder  ')
    page.server.hold.add(`POST /api/drawers/${drawer.id}/folders`)
    await page.click(page.$('new-folder-save'))
    await page.click(page.$('new-folder-save'))
    expect(page.server.count('POST', `/api/drawers/${drawer.id}/folders`)).toBe(1)
    expect(page.server.calls.find((call) => call.path.endsWith('/folders'))!.body).toEqual({ parent_id: null, name: '  Bilder  ' })
    expect(made).toHaveLength(0)
  })

  it('TRANS-3 EC-12: a slash in "Neuer Ordner" is refused with its sentence', async () => {
    const drawer = ownDrawer()
    page.server.failures.set(`POST /api/drawers/${drawer.id}/folders`, { status: 422, code: 'name_slash' })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('put-in'))
    await page.click(page.$('put-new-folder'))
    await page.type(page.$('new-folder-name'), 'a/b')
    await page.click(page.$('new-folder-save'))
    expect(page.$('new-folder')!.textContent).toContain('Ein Name darf keinen Schrägstrich enthalten.')
  })

  it('TRANS-3 AC-8: dragging shows what comes and the limits; the own room in the own drawer only', async () => {
    const drawer = ownDrawer()
    page.server.roomUsed = 3.1 * GB
    await page.open(`/d/${drawer.id}`)
    await drag('dragenter', transfer([fileEntry(file('a.jpg')), fileEntry(file('b.jpg')), folderEntry('Altstadt', [])]))
    expect(page.$('drop-area')!.textContent).toContain('Zum Ablegen loslassen')
    expect(page.$('drop-what')!.textContent).toBe('2 Dateien und 1 Ordner · Ordner behalten ihren Aufbau')
    expect(page.$('drop-limits')!.textContent).toBe('Grenze je Datei 20 GB · du belegst 3,1 GB, keine Grenze für dein Konto')
    page.close()
    page = await makePage()
    const theirs = page.server.addDrawer({ name: 'Hochzeit Ida', days: 5, level: 'edit', owner: ANNA })
    await page.open(`/d/${theirs.id}`)
    await drag('dragenter', transfer([fileEntry(file('a.jpg'))]))
    expect(page.$('drop-what')!.textContent).toBe('1 Datei · Ordner behalten ihren Aufbau')
    expect(page.$('drop-limits')!.textContent).toBe('Grenze je Datei 20 GB')
  })

  it('TRANS-3 AC-9: a phone has the large "Ablegen" at the bottom', async () => {
    windowWidth(true)
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    expect(page.$('put-in-phone')!.textContent).toBe('Ablegenaus Fotos, Dateien oder der Kamera')
    expect(page.$('put-in')).toBeNull()
    await page.click(page.$('drawer-more'))
    expect(page.$('drawer-new-folder')).not.toBeNull()
  })

  it('TRANS-3 EC-3: closing the window asks first; closed anyway, the unfinished is dropped and the finished stays', async () => {
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    await choose(page.$('put-files-input'), [file('a.jpg', 10), file('b.jpg', 10), file('c.mov', 1000)])
    await made[0].succeed()
    await made[1].succeed()
    await made[2].progress(500)
    const leaving = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(leaving)
    expect(leaving.defaultPrevented).toBe(true)
    const fetched = vi.mocked(fetch)
    fetched.mockClear()
    window.dispatchEvent(Object.assign(new Event('pagehide'), { persisted: false }))
    const drops = fetched.mock.calls.filter(([, init]) => init?.method === 'DELETE')
    expect(drops.map(([url, init]) => [url, init?.keepalive])).toEqual([[made[2].url, true]])
  })

  it('TRANS-3 EC-2, EC-10: a folder gone or the drawer gone ends the upload with a message; what arrived stays', async () => {
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    await choose(page.$('put-files-input'), [file('fertig.jpg', 10), file('halb.mov', 1000), file('wartet.mov', 1000), file('noch.mov', 1000)])
    await made[0].succeed()
    await made[1].fail(404, 'folder_gone')
    expect(states().slice(0, 2)).toEqual(['fertig', 'Den Ordner gibt es nicht mehr.'])
    await made[2].fail(404, 'drawer_gone')
    expect(states()).toEqual(['fertig', 'Den Ordner gibt es nicht mehr.', 'Die Schublade gibt es nicht mehr.', 'Die Schublade gibt es nicht mehr.'])
  })

  it('TRANS-3 EC-10: a right taken or a session ended end it too, with the way back to the sign-in', async () => {
    const drawer = ownDrawer()
    await page.open(`/d/${drawer.id}`)
    await choose(page.$('put-files-input'), [file('a.mov', 1000)])
    const signedOut = vi.fn()
    window.addEventListener('nextrans:signed-out', signedOut)
    await made[0].fail(401, 'sign_in_required')
    window.removeEventListener('nextrans:signed-out', signedOut)
    expect(signedOut).toHaveBeenCalledTimes(1)
    expect(page.$('upload-row')!.dataset.state).toBe('failed')
    await choose(page.$('put-files-input'), [file('b.mov', 1000)])
    await made[1].fail(403, 'read_only')
    expect(states()[1]).toBe('Mit „Lesen“ legst du nichts ab und änderst nichts.')
  })
})
