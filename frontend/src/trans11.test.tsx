// @vitest-environment jsdom
/**
 * TRANS-11, the mailbox as the pages show it: the owner's section "Briefkasten" and the dialog "Briefkasten für „…“"
 * (AC-1, AC-6, AC-7, AC-15, EC-13, EC-19), the guest's page `/b/<token>` (AC-2, AC-3, AC-4, AC-8, AC-13, AC-14, EC-1,
 * EC-2, EC-4, EC-6, EC-7, EC-8, EC-10, EC-11, EC-12, EC-14, EC-15, EC-18, EC-20) and the owner's label of what came
 * (AC-5, EC-5). The server's side is `backend/tests/test_trans11.py`.
 */
import { act } from 'react'
import type * as tus from 'tus-js-client'

import { ANNA, BEN, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import type { EntryRow, Person } from './drawers/api'
import { forgetDrops, setDropUploadMaker } from './guests/drops'
import './guests/register'

const GB = 1024 ** 3
const MB = 1024 ** 2

type FakeBox = { token: string; password: string | null; limit: number; keys: Set<string>; drawerId: number }

/** The server's part of TRANS-11 for the stand-in: one mailbox per drawer, browsers by key, entries by browser. */
class Boxes {
  allowed = true
  https = true
  boxes = new Map<number, FakeBox>()
  gone = new Set<string>()
  expired = new Set<string>()
  /** Which browser dropped which entry (the server's `mailbox_guest_id`). */
  owners = new Map<number, string>()
  made = 0
  keys = 0
  uploads: FakeDrop[] = []

  constructor(public page: Page) {}

  drawerOf(box: FakeBox): FakeDrawer | undefined {
    return this.page.server.drawers.find((row) => row.id === box.drawerId)
  }

  used(box: FakeBox): number {
    const drawer = this.drawerOf(box)
    const arrived = (drawer?.entries ?? []).filter((entry) => entry.via_mailbox && entry.kind === 'file').reduce((sum, entry) => sum + entry.size, 0)
    const flying = this.uploads.filter((upload) => upload.box === box && upload.state === 'running').reduce((sum, upload) => sum + upload.file.size, 0)
    return arrived + flying
  }

  view(drawerId: number) {
    const box = this.boxes.get(drawerId)
    return {
      allowed: this.allowed,
      https: this.https,
      suggest: 5 * GB,
      box: box ? { url: `https://abholen.example.com/b/${box.token}`, readable: true, limit: box.limit, used: this.used(box), password: box.password !== null } : null,
    }
  }

  owner(method: string, drawer: FakeDrawer, body: unknown): [number, unknown] {
    if (drawer.level !== 'owner') return [403, { detail: { code: 'owner_only' } }]
    if (method === 'GET') return [200, this.view(drawer.id)]
    if (method === 'POST') {
      if (!this.https) return [409, { detail: { code: 'guest_needs_https' } }]
      if (!this.boxes.has(drawer.id)) this.boxes.set(drawer.id, { token: `box-${++this.made}-abcdefghijklmnopqrstuvwx`, password: null, limit: 5 * GB, keys: new Set(), drawerId: drawer.id })
      return [200, this.view(drawer.id)]
    }
    const box = this.boxes.get(drawer.id)
    if (!box) return [404, { detail: { code: 'not_found' } }]
    if (method === 'DELETE') {
      this.gone.add(box.token)
      this.boxes.delete(drawer.id)
      return [204, null]
    }
    const given = body as { password?: string | null; limit?: number }
    if ('password' in given) box.password = given.password ?? null
    if ('limit' in given) {
      if (!Number.isInteger(given.limit) || (given.limit ?? 0) < 1) return [422, { detail: { code: 'invalid_input' } }]
      box.limit = given.limit!
    }
    return [200, this.view(drawer.id)]
  }

  find(token: string): FakeBox | null {
    for (const box of this.boxes.values()) if (box.token === token && this.drawerOf(box)) return box
    return null
  }

  mine(box: FakeBox, key: string) {
    const drawer = this.drawerOf(box)!
    const own = drawer.entries.filter((entry) => this.owners.get(entry.id) === key)
    const ids = new Set(own.map((entry) => entry.id))
    const below = (folder: EntryRow): EntryRow[] =>
      drawer.entries.filter((entry) => entry.parent_id === folder.id).flatMap((entry) => (entry.kind === 'file' ? [entry] : below(entry)))
    return own
      .filter((entry) => entry.parent_id === null || !ids.has(entry.parent_id))
      .map((entry) => {
        const files = entry.kind === 'file' ? [entry] : below(entry)
        return { id: entry.id, kind: entry.kind, name: entry.name, files: files.length, size: files.reduce((sum, file) => sum + file.size, 0) }
      })
  }

  pageOf(box: FakeBox, key: string) {
    const drawer = this.drawerOf(box)!
    return { key, name: drawer.name, owner: drawer.owner, expires_at: drawer.expires_at, limit: box.limit, free: Math.max(0, box.limit - this.used(box)), largest_file: 20 * GB, mine: this.mine(box, key) }
  }

  /** The guest's routes; undefined for anything else. */
  guest(method: string, url: URL, body: unknown, key: string): [number, unknown] | undefined {
    const parts = /^\/api\/b\/([^/]+)(\/visit|\/folders|\/entries\/(\d+))?$/.exec(url.pathname)
    if (!parts) return undefined
    const token = decodeURIComponent(parts[1])
    if (this.expired.has(token)) return [410, { detail: { code: 'guest_expired' } }]
    const box = this.find(token)
    if (!box) return [404, { detail: { code: 'guest_gone' } }]
    const drawer = this.drawerOf(box)!
    if (parts[2] === '/visit') {
      const given = body as { key: string; password?: string }
      if (box.password !== null) {
        if (given.password === undefined) return [401, { detail: { code: 'guest_password', owner: drawer.owner } }]
        if (given.password !== box.password) return [401, { detail: { code: 'guest_password_wrong' } }]
      }
      const known = box.keys.has(given.key) ? given.key : `browser-${++this.keys}-abcdefgh`
      box.keys.add(known)
      return [200, this.pageOf(box, known)]
    }
    if (!box.keys.has(key)) return [403, { detail: { code: 'guest_visit' } }]
    if (!parts[2] && method === 'GET') return [200, this.pageOf(box, key)]
    if (parts[2] === '/folders') {
      const given = body as { parent_id: number | null; name: string; guest_name: string }
      const made = this.page.server.addEntry(drawer, { name: this.free(drawer, given.parent_id, given.name), kind: 'folder', parent_id: given.parent_id, added_by: null })
      Object.assign(made, { via_mailbox: true, guest_name: given.guest_name.trim() })
      this.owners.set(made.id, key)
      return [201, { id: made.id, name: made.name, parent_id: made.parent_id }]
    }
    if (parts[3] && method === 'DELETE') {
      const id = Number(parts[3])
      if (this.owners.get(id) !== key || !drawer.entries.some((entry) => entry.id === id)) return [404, { detail: { code: 'not_found' } }]
      const gone = new Set([id])
      let more = true
      while (more) {
        more = false
        for (const entry of drawer.entries) {
          if (entry.parent_id === null || !gone.has(entry.parent_id) || gone.has(entry.id)) continue
          gone.add(entry.id)
          more = true
        }
      }
      drawer.entries = drawer.entries.filter((entry) => !gone.has(entry.id))
      return [204, null]
    }
    return [405, { detail: { code: 'method' } }]
  }

  /** " (2)", " (3)" … for a name already there, without regard to case (EC-7). */
  free(drawer: FakeDrawer, parentId: number | null, name: string): string {
    const taken = new Set(drawer.entries.filter((entry) => entry.parent_id === parentId).map((entry) => entry.name.toLowerCase()))
    if (!taken.has(name.toLowerCase())) return name
    const dot = name.lastIndexOf('.')
    const [stem, end] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, '']
    for (let number = 2; ; number++) if (!taken.has(`${stem} (${number})${end}`.toLowerCase())) return `${stem} (${number})${end}`
  }
}

/** A file on its way over tus, as the server takes it: created at start (with the mailbox's check), arrived at the end. */
class FakeDrop {
  url: string | null = null
  started = 0
  aborted: boolean | undefined
  state: 'new' | 'running' | 'done' | 'failed' = 'new'
  box: FakeBox | null = null
  constructor(
    public file: File,
    public options: tus.UploadOptions,
  ) {
    boxes.uploads.push(this)
  }

  get key(): string {
    return String((this.options.headers ?? {})['X-Nextrans-Guest'] ?? '')
  }

  get token(): string {
    return decodeURIComponent(String(this.options.endpoint).split('/')[3])
  }

  start() {
    this.started++
    if (this.url) return
    const box = boxes.find(this.token)
    let refused: [number, string] | null = null
    if (!box) refused = [404, 'guest_gone']
    else if (!box.keys.has(this.key)) refused = [403, 'guest_visit']
    else if (boxes.used(box) + this.file.size > box.limit) refused = [413, 'mailbox_full']
    if (refused) {
      const [status, code] = refused
      this.state = 'failed'
      queueMicrotask(() => this.options.onError?.(failure(status, code)))
      return
    }
    this.box = box
    this.state = 'running'
    this.url = `/api/b/${this.token}/uploads/u${boxes.uploads.indexOf(this)}`
  }

  abort(terminate?: boolean) {
    this.aborted = terminate
    if (this.state === 'running') this.state = 'failed'
    return Promise.resolve()
  }

  async progress(sent: number) {
    await act(async () => this.options.onProgress?.(sent, this.file.size))
    await wait(300)
  }

  async succeed() {
    const drawer = boxes.drawerOf(this.box!)!
    const meta = this.options.metadata ?? {}
    const parent = meta.folder ? Number(meta.folder) : null
    const entry = page.server.addEntry(drawer, { name: boxes.free(drawer, parent, this.file.name), size: this.file.size, parent_id: parent, added_by: null })
    Object.assign(entry, { via_mailbox: true, guest_name: (meta.guest ?? '').trim() })
    drawer.fresh.add(entry.id)
    boxes.owners.set(entry.id, this.key)
    this.state = 'done'
    const lastResponse = { getHeader: (name: string) => (name === 'Nextrans-Entry' ? String(entry.id) : undefined) } as unknown as tus.HttpResponse
    await act(async () => this.options.onSuccess?.({ lastResponse }))
    await page.settle()
  }

  async fail(status: number, code: string) {
    this.state = 'failed'
    await act(async () => this.options.onError?.(failure(status, code)))
    await page.settle()
  }
}

function failure(status: number, code: string): tus.DetailedError {
  const response = { getStatus: () => status, getBody: () => JSON.stringify({ detail: { code } }), getHeader: () => undefined, getUnderlyingObject: () => null }
  return Object.assign(new Error('tus'), { originalResponse: response }) as unknown as tus.DetailedError
}

async function wait(ms: number): Promise<void> {
  await act(async () => await new Promise((resolve) => setTimeout(resolve, ms)))
}

let page: Page
let boxes: Boxes
let written: string[]

async function start(): Promise<void> {
  page = await makePage()
  if (boxes) boxes.page = page
  else boxes = new Boxes(page)
  const answer = page.server.answer.bind(page.server)
  page.server.answer = (method, path, body) => {
    const own = /^\/api\/drawers\/(\d+)\/mailbox$/.exec(path)
    if (own) {
      const drawer = page.server.drawers.find((row) => row.id === Number(own[1]))
      return drawer ? boxes.owner(method, drawer, body) : [404, { detail: { code: 'not_found' } }]
    }
    // TRANS-10's section, without a link.
    if (/^\/api\/drawers\/\d+\/guest-link$/.test(path) && method === 'GET') return [200, { allowed: boxes.allowed, https: boxes.https, link: null }]
    return answer(method, path, body)
  }
  const detail = page.server.detail.bind(page.server)
  page.server.detail = (drawer) => {
    const base = detail(drawer)
    // Who put the new files in, a guest by the name it gave (the server's `news.summary`).
    const people: (Person | null)[] = []
    for (const entry of [...drawer.entries].sort((a, b) => a.id - b.id)) {
      if (!drawer.fresh.has(entry.id)) continue
      const who: Person | null = entry.via_mailbox ? { id: 0, name: entry.guest_name ?? '', avatar: null, gone: false, mailbox: true } : entry.added_by
      if (!people.some((known) => known?.mailbox === who?.mailbox && known?.name === who?.name && known?.id === who?.id)) people.push(who)
    }
    return { ...base, new_by: people }
  }
  const inner = page.server.fetch
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost')
      const method = init?.method ?? 'GET'
      const headers = Object.fromEntries(new Headers(init?.headers).entries())
      const body = init?.body ? JSON.parse(String(init.body)) : null
      const found = boxes.guest(method, url, body, headers['x-nextrans-guest'] ?? '')
      if (!found) return inner(input, init)
      page.server.calls.push({ method, path: url.pathname, body, headers })
      return new Response(found[0] === 204 ? null : JSON.stringify(found[1]), { status: found[0], headers: { 'Content-Type': 'application/json' } })
    }),
  )
}

beforeEach(async () => {
  windowWidth(false)
  window.localStorage.clear()
  window.sessionStorage.clear()
  Object.defineProperty(navigator, 'languages', { value: ['de-DE', 'de'], configurable: true })
  written = []
  Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (value: string) => void written.push(value) }, configurable: true })
  setDropUploadMaker((file, options) => new FakeDrop(file, options))
  boxes = undefined as unknown as Boxes
  await start()
})

afterEach(() => {
  page.close()
  forgetDrops()
  window.history.pushState({}, '', '/')
  vi.restoreAllMocks()
})

const text = (testId: string) => page.$(testId)?.textContent ?? ''
const rows = () => page.$$('drop-row').map((row) => `${row.querySelector('[data-testid="drop-row-name"]')!.textContent} · ${row.querySelector('[data-testid="drop-row-state"]')!.textContent}`)

function boxFor(drawer: FakeDrawer, partial: Partial<FakeBox> = {}): FakeBox {
  const box: FakeBox = { token: `box-${drawer.id}-abcdefghijklmnopqrstuvwx`, password: null, limit: 5 * GB, keys: new Set(), drawerId: drawer.id, ...partial }
  boxes.boxes.set(drawer.id, box)
  return box
}

async function openDialog(drawer: FakeDrawer): Promise<void> {
  await page.open(`/d/${drawer.id}`)
  if (page.$('drawer-share')) await page.click(page.$('drawer-share'))
}

async function visit(token: string): Promise<void> {
  window.history.pushState({}, '', `/b/${token}`)
  await page.open(`/b/${token}`)
}

/** The page anew on the same server: the same browser keeps its key (EC-4), another browser starts without one. */
async function reopen(token: string, sameBrowser: boolean): Promise<void> {
  const drawers = page.server.drawers
  const kept: [string, string][] = []
  for (let index = 0; index < window.localStorage.length; index++) {
    const key = window.localStorage.key(index)!
    kept.push([key, window.localStorage.getItem(key)!])
  }
  page.close()
  forgetDrops()
  window.localStorage.clear()
  await start()
  page.server.drawers = drawers
  if (sameBrowser) for (const [key, value] of kept) window.localStorage.setItem(key, value)
  await visit(token)
}

async function choose(files: File[]): Promise<void> {
  const field = page.$('drop-input') as HTMLInputElement
  Object.defineProperty(field, 'files', { configurable: true, value: files })
  await act(async () => field.dispatchEvent(new Event('change', { bubbles: true })))
  await page.settle()
}

function sized(name: string, size: number): File {
  const file = new File([], name, { type: 'image/jpeg' })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

type FakeEntry = { name: string; isFile: boolean; isDirectory: boolean; file?: (done: (found: File) => void) => void; createReader?: () => { readEntries: (done: (batch: FakeEntry[]) => void) => void } }

const fileEntry = (found: File): FakeEntry => ({ name: found.name, isFile: true, isDirectory: false, file: (done) => done(found) })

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

async function dropOnZone(entries: FakeEntry[]): Promise<void> {
  const data = {
    types: ['Files'],
    items: entries.map((entry) => ({ kind: 'file', type: entry.isDirectory ? '' : 'image/jpeg', webkitGetAsEntry: () => entry })),
    files: [],
    dropEffect: 'none',
  } as unknown as DataTransfer
  const event = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', { value: data })
  await act(async () => page.$('drop-zone')!.dispatchEvent(event))
  await page.settle()
}

const running = () => boxes.uploads.filter((upload) => upload.state === 'running')

describe('Briefkasten im Teilen-Dialog', () => {
  it('TRANS-11 AC-1, AC-7: "Briefkasten öffnen" makes the one mailbox and shows the dialog with its parts; limit and password hold at once', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma' })
    await openDialog(drawer)
    const section = page.$('mailbox')!
    expect(section.querySelector('h3')?.textContent).toBe('Briefkasten')
    expect(text('mailbox-text')).toBe('Andere legen ohne Konto Dateien ab.')
    // After the section "Link für Gäste".
    expect(page.$('guest-link')!.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await page.click(page.$('mailbox-open'))
    expect(boxes.boxes.size).toBe(1)
    const box = boxes.boxes.get(drawer.id)!
    expect(text('mailbox-dialog')).toContain('Briefkasten für „Fotos für Oma“')
    expect(text('mailbox-dialog-text')).toBe('Wer den Link hat, legt ohne Konto Dateien ab. Gäste sehen nur, was sie selbst abgelegt haben, nie den Rest der Schublade.')
    const url = page.$('mailbox-url')!
    expect(url.querySelector('input')!.value).toBe(`https://abholen.example.com/b/${box.token}`)
    await page.click(url.querySelector('button'))
    expect(written).toEqual([`https://abholen.example.com/b/${box.token}`])
    expect((page.$('mailbox-limit') as HTMLInputElement).value).toBe('5')
    expect(text('mailbox-dialog')).toContain('Höchstens so viel insgesamt')
    expect(text('mailbox-used')).toBe('belegt 0 B von 5 GB')
    expect((page.$('mailbox-password') as HTMLInputElement).checked).toBe(false)
    expect(text('mailbox-valid')).toMatch(/^Gilt bis .+, so lange wie die Schublade\.$/)
    expect(text('mailbox-close')).toContain('Briefkasten schließen')
    expect(text('mailbox-done')).toContain('Fertig')
    // The limit in GB, with a comma.
    await page.type(page.$('mailbox-limit'), '2,5')
    await act(async () => page.$('mailbox-limit')!.dispatchEvent(new FocusEvent('focusout', { bubbles: true })))
    await page.settle()
    expect(box.limit).toBe(2.5 * GB)
    expect(text('mailbox-used')).toBe('belegt 0 B von 2,5 GB')
    for (const wrong of ['0', 'viel', '-1']) {
      await page.type(page.$('mailbox-limit'), wrong)
      await act(async () => page.$('mailbox-limit')!.dispatchEvent(new FocusEvent('focusout', { bubbles: true })))
      await page.settle()
      expect(text('mailbox-limit-wrong')).toBe('Nur Zahlen größer als 0.')
    }
    expect(box.limit).toBe(2.5 * GB)
    await page.click(page.$('mailbox-password'))
    await page.type(page.$('mailbox-password-field'), 'oma-2026')
    await page.click(page.$('mailbox-password-save'))
    expect(box.password).toBe('oma-2026')
    await page.click(page.$('mailbox-done'))
    expect(page.$('mailbox-dialog')).toBeNull()
    // Again: the same mailbox, no second one (AC-7).
    await page.click(page.$('mailbox-open'))
    expect(boxes.boxes.size).toBe(1)
    expect(page.server.calls.filter((call) => call.method === 'POST' && call.path.endsWith('/mailbox'))).toHaveLength(1)
    expect((page.$('mailbox-password') as HTMLInputElement).checked).toBe(true)
  })

  it('TRANS-11 AC-6, EC-13: closing asks, the mailbox is closed at once, opening again makes a new address', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma' })
    const old = boxFor(drawer)
    await openDialog(drawer)
    await page.click(page.$('mailbox-open'))
    await page.click(page.$('mailbox-close'))
    expect(text('mailbox-close-ask')).toContain('Briefkasten schließen?')
    expect(text('mailbox-close-ask')).toContain('Was schon abgelegt wurde, bleibt in der Schublade.')
    await page.click(page.$('mailbox-close-ask')!.querySelector('button[type="submit"]'))
    expect(boxes.boxes.size).toBe(0)
    expect(boxes.gone.has(old.token)).toBe(true)
    expect(page.$('mailbox-dialog')).toBeNull()
    await page.click(page.$('mailbox-open'))
    const fresh = boxes.boxes.get(drawer.id)!
    expect(fresh.token).not.toBe(old.token)
    expect(page.$('mailbox-url')!.querySelector('input')!.value).toContain(fresh.token)
  })

  it('TRANS-11 EC-19, AC-12, AC-15: editors and readers see no section; without the operator\'s leave none; without https the button is off with the reason', async () => {
    for (const level of ['edit', 'read'] as const) {
      const shared = page.server.addDrawer({ name: `Geteilt ${level}`, level, owner: ANNA })
      boxFor(shared)
      await openDialog(shared)
      expect(page.$('mailbox')).toBeNull()
      expect(page.server.calls.some((call) => call.path === `/api/drawers/${shared.id}/mailbox`)).toBe(false)
      page.close()
      await start()
    }
    boxes.boxes.clear()
    const drawer = page.server.addDrawer({ name: 'Eigene' })
    boxes.allowed = false
    await openDialog(drawer)
    expect(page.$('mailbox')).toBeNull()
    page.close()
    await start()
    page.server.drawers.push(drawer)
    boxes.allowed = true
    boxes.https = false
    await openDialog(drawer)
    expect((page.$('mailbox-open') as HTMLButtonElement).disabled).toBe(true)
    expect(text('mailbox-https')).toContain('Briefkästen brauchen eine https-Adresse.')
  })
})

describe('Die Gastseite des Briefkastens', () => {
  it('TRANS-11 AC-2, AC-3, AC-8, EC-4, EC-14: two browsers drop, each sees only its own with percent and "angekommen", removes its own, a reload keeps it', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    page.server.addEntry(drawer, { name: 'Vom Besitzer.jpg', size: 10 })
    const box = boxFor(drawer)
    await visit(box.token)
    expect(text('drop-owner')).toBe('Briefkasten von Anna')
    expect(text('drop-name')).toBe('Fotos für Oma')
    expect(text('drop-free')).toMatch(/^Noch 5 GB frei · offen bis .+$/)
    expect(page.$('drop-guest-name')).not.toBeNull()
    expect(text('drop-zone')).toContain('Dateien hierher ziehen')
    expect(text('drop-zone')).toContain('oder')
    expect(text('drop-pick')).toContain('Dateien auswählen')
    expect(text('drop-only-mine')).toBe('Du siehst nur, was du selbst abgelegt hast. Was andere ablegen, bleibt für dich unsichtbar.')
    expect(page.$('drop-mine')).toBeNull()
    expect(document.body.textContent).not.toContain('Vom Besitzer')
    await page.type(page.$('drop-guest-name'), 'Ben')
    await choose([sized('Weihnachten 2025.jpg', 4 * MB), sized('Gartenfest.mov', 10 * MB)])
    expect(text('drop-mine')).toContain('Von dir abgelegt')
    const [first, second] = boxes.uploads
    expect(first.options.metadata).toEqual({ name: 'Weihnachten 2025.jpg', guest: 'Ben' })
    expect(first.options.headers).toEqual({ 'X-Nextrans-Guest': box.keys.values().next().value, 'X-Nextrans-Client': expect.any(String) })
    await second.progress(4.8 * MB)
    expect(rows()).toContain('Gartenfest.mov · 48 %')
    await first.succeed()
    expect(rows()).toContain('Weihnachten 2025.jpg · angekommen')
    await second.succeed()
    expect(rows()).toEqual(['Weihnachten 2025.jpg · angekommen', 'Gartenfest.mov · angekommen'])
    // Removed at once, the page still open: gone for good, not back from the page's own memory (AC-8).
    await page.click(page.$$('drop-row')[1].querySelector('[data-testid="drop-row-remove"]'))
    expect(rows()).toEqual(['Weihnachten 2025.jpg · angekommen'])
    expect(drawer.entries.map((entry) => entry.name)).toEqual(['Vom Besitzer.jpg', 'Weihnachten 2025.jpg'])
    const firstBrowser = window.localStorage.getItem(`nextrans.box.${box.token}`)!
    // Another browser: nothing of it (EC-4, EC-14).
    await reopen(box.token, false)
    expect(page.$('drop-mine')).toBeNull()
    await choose([sized('Anderer.jpg', MB)])
    await boxes.uploads.at(-1)!.succeed()
    expect(rows()).toEqual(['Anderer.jpg · angekommen'])
    // The first browser again, after a reload: its own still there (EC-4).
    window.localStorage.setItem(`nextrans.box.${box.token}`, firstBrowser)
    await reopen(box.token, true)
    expect(rows()).toEqual(['Weihnachten 2025.jpg · angekommen'])
  })

  it('TRANS-11 AC-8, EC-4, EC-20: the same browser after a reload removes its own; what the owner deleted is gone from the list', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    const box = boxFor(drawer)
    await visit(box.token)
    await choose([sized('eins.jpg', MB), sized('zwei.jpg', MB), sized('drei.jpg', MB)])
    for (const upload of [...boxes.uploads]) await upload.succeed()
    expect(rows()).toEqual(['eins.jpg · angekommen', 'zwei.jpg · angekommen', 'drei.jpg · angekommen'])
    await reopen(box.token, true)
    expect(rows()).toEqual(['eins.jpg · angekommen', 'zwei.jpg · angekommen', 'drei.jpg · angekommen'])
    const eins = page.$$('drop-row').find((row) => row.textContent?.includes('eins.jpg'))!
    const remove = eins.querySelector('[data-testid="drop-row-remove"]')!
    expect(remove.getAttribute('aria-label')).toBe('„eins.jpg“ entfernen')
    await page.click(remove)
    expect(drawer.entries.map((entry) => entry.name)).toEqual(['zwei.jpg', 'drei.jpg'])
    expect(rows()).toEqual(['zwei.jpg · angekommen', 'drei.jpg · angekommen'])
    // The owner deletes one: after a reload it is not in the guest's list (EC-20).
    drawer.entries = drawer.entries.filter((entry) => entry.name !== 'drei.jpg')
    await reopen(box.token, true)
    expect(rows()).toEqual(['zwei.jpg · angekommen'])
    // Another browser cannot remove it.
    const zwei = drawer.entries.find((entry) => entry.name === 'zwei.jpg')!
    await reopen(box.token, false)
    const key = [...box.keys].at(-1)!
    const answer = await fetch(`/api/b/${box.token}/entries/${zwei.id}`, { method: 'DELETE', headers: { 'X-Nextrans-Guest': key } })
    expect(answer.status).toBe(404)
  })

  it('TRANS-11 AC-14, EC-7, EC-8: a folder with folders lands at the top with its shape, empty folders and 0-byte files come along, the same name twice stays twice', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    page.server.addEntry(drawer, { name: 'Urlaub', kind: 'folder' })
    page.server.addEntry(drawer, { name: 'Foto.jpg', size: 3 })
    const box = boxFor(drawer)
    await visit(box.token)
    await dropOnZone([
      folderEntry('Urlaub', [fileEntry(sized('Strand.jpg', 5)), folderEntry('Leer', []), folderEntry('Tag 2', [fileEntry(sized('leer.txt', 0))])]),
      fileEntry(sized('foto.jpg', 4)),
    ])
    const folders = page.server.calls.filter((call) => call.method === 'POST' && call.path.endsWith('/folders'))
    expect(folders.map((call) => (call.body as { name: string; parent_id: number | null }).parent_id === null)).toEqual([true, false, false])
    for (const upload of [...boxes.uploads]) await upload.succeed()
    const top = drawer.entries.filter((entry) => entry.parent_id === null).map((entry) => entry.name)
    expect(top).toEqual(['Urlaub', 'Foto.jpg', 'Urlaub (2)', 'foto (2).jpg'])
    const made = drawer.entries.find((entry) => entry.name === 'Urlaub (2)')!
    expect(drawer.entries.filter((entry) => entry.parent_id === made.id).map((entry) => entry.name).sort()).toEqual(['Leer', 'Strand.jpg', 'Tag 2'])
    expect(drawer.entries.some((entry) => entry.name === 'leer.txt' && entry.size === 0)).toBe(true)
    await page.settle()
    expect(rows()).toEqual(['Urlaub (2) · angekommen', 'foto (2).jpg · angekommen'])
  })

  it('TRANS-11 AC-4, AC-13, EC-1, EC-10: past the limit "Der Briefkasten ist voll" with the file, it stands with "passt nicht mehr hinein", a smaller one still goes; full means the area is off until there is room again', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    const box = boxFor(drawer, { limit: 50 * MB })
    await visit(box.token)
    await choose([sized('gross.mov', 40 * MB)])
    await boxes.uploads[0].succeed()
    expect(text('drop-free')).toMatch(/^Noch 10 MB frei/)
    await choose([sized('Gartenfest.mov', 20 * MB)])
    expect(boxes.uploads).toHaveLength(1)
    expect(text('drop-full')).toContain('Der Briefkasten ist voll')
    expect(text('drop-full-text')).toBe('Es passen höchstens 50 MB hinein, und die sind belegt. „Gartenfest.mov“ (20 MB) ist nicht angekommen. Sag Anna Bescheid, damit er Platz schafft oder die Grenze anhebt.')
    expect(rows()).toContain('Gartenfest.mov · passt nicht mehr hinein')
    // A smaller one still fits (EC-1).
    await choose([sized('klein.jpg', 10 * MB)])
    await boxes.uploads[1].succeed()
    expect(rows()).toContain('klein.jpg · angekommen')
    expect(text('drop-free')).toMatch(/^Noch 0 B frei/)
    expect(page.$('drop-zone')).toBeNull()
    expect(text('drop-zone-off')).toBe('Ablegen geht gerade nicht')
    // Another guest filled it meanwhile: the server says so when the file starts.
    box.limit = 51 * MB
    await reopen(box.token, true)
    expect(page.$('drop-zone')).not.toBeNull()
    drawer.entries.push({ ...drawer.entries[0], id: 999, name: 'fremd.jpg', size: MB })
    await choose([sized('spaet.jpg', MB / 2)])
    await page.settle()
    expect(rows()).toContain('spaet.jpg · passt nicht mehr hinein')
    expect(text('drop-full-text')).toContain('„spaet.jpg“ (512 KB) ist nicht angekommen.')
    // The owner deletes and raises the limit: it takes files again (AC-13), lowered below the use nothing (EC-10).
    drawer.entries = drawer.entries.filter((entry) => entry.name !== 'gross.mov')
    box.limit = 100 * MB
    await reopen(box.token, true)
    expect(page.$('drop-full')).toBeNull()
    expect(page.$('drop-zone')).not.toBeNull()
    box.limit = 5 * MB
    await reopen(box.token, true)
    expect(text('drop-zone-off')).toBe('Ablegen geht gerade nicht')
    expect(text('drop-full-text')).toBe('Es passen höchstens 5 MB hinein, und die sind belegt. Sag Anna Bescheid, damit er Platz schafft oder die Grenze anhebt.')
    expect(drawer.entries.map((entry) => entry.name)).toContain('klein.jpg')
  })

  it('TRANS-11 AC-11: a file over the largest file is refused before it goes, with the limit named', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    const box = boxFor(drawer, { limit: 100 * GB })
    await visit(box.token)
    await choose([sized('riesig.mkv', 21 * GB)])
    expect(boxes.uploads).toHaveLength(0)
    expect(rows()).toEqual(['riesig.mkv · zu groß (höchstens 20 GB)'])
  })

  it('TRANS-11 EC-6, EC-18: closing the window while files go asks first and drops what is unfinished; 500 photos go three at a time', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    const box = boxFor(drawer)
    await visit(box.token)
    const many = Array.from({ length: 500 }, (_, index) => sized(`IMG_${String(index).padStart(4, '0')}.jpg`, 1000))
    await choose(many)
    expect(page.$$('drop-row')).toHaveLength(500)
    expect(running()).toHaveLength(3)
    const asked = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(asked)
    expect(asked.defaultPrevented).toBe(true)
    const sent: [string, RequestInit | undefined][] = []
    const fetchBefore = globalThis.fetch
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => (sent.push([String(input), init]), new Response(null, { status: 204 }))))
    window.dispatchEvent(Object.assign(new Event('pagehide'), { persisted: false }))
    vi.stubGlobal('fetch', fetchBefore)
    expect(sent).toHaveLength(3)
    expect(sent[0][1]).toMatchObject({ method: 'DELETE', keepalive: true, headers: { 'Tus-Resumable': '1.0.0', 'X-Nextrans-Guest': [...box.keys][0], 'X-Nextrans-Client': expect.any(String) } })
    // Finished ones stay, the next go.
    for (const upload of running()) await upload.succeed()
    expect(running()).toHaveLength(3)
  })

  it('TRANS-11 EC-11: the mailbox closed while a file goes: the upload ends with a message, what arrived stays', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    const box = boxFor(drawer)
    await visit(box.token)
    await choose([sized('da.jpg', MB), sized('unterwegs.mov', 10 * MB)])
    await boxes.uploads[0].succeed()
    boxes.boxes.delete(drawer.id)
    await boxes.uploads[1].fail(404, 'guest_gone')
    expect(text('drop-ended')).toBe('Der Briefkasten nimmt nichts mehr an.')
    expect(rows()).toContain('da.jpg · angekommen')
    expect(rows().find((row) => row.startsWith('unterwegs.mov'))).not.toContain('%')
    expect(page.$('drop-zone')).toBeNull()
    expect(drawer.entries.map((entry) => entry.name)).toEqual(['da.jpg'])
  })

  it('TRANS-11 EC-2, EC-12, EC-3: run out, closed, unknown say only that; with a password first the password, a wrong one says so', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    const box = boxFor(drawer, { password: 'oma-2026' })
    await visit(box.token)
    expect(text('guest-password-owner')).toBe('Briefkasten von Anna')
    expect(document.body.textContent).not.toContain('Fotos für Oma')
    await page.type(page.$('guest-password-field'), 'falsch')
    await page.click(page.$('guest-password-open'))
    expect(text('guest-password')).toContain('Das Passwort stimmt nicht.')
    await page.type(page.$('guest-password-field'), 'oma-2026')
    await page.click(page.$('guest-password-open'))
    expect(text('drop-name')).toBe('Fotos für Oma')
    boxes.expired.add(box.token)
    await reopen(box.token, true)
    expect(text('guest-expired-text')).toBe('Dieser Link ist abgelaufen.')
    expect(document.body.textContent).not.toContain('Fotos')
    expect(document.querySelector('a')).toBeNull()
    for (const token of ['erfunden-abcdefghijklmnopqrstuvwxyz', box.token]) {
      boxes.expired.delete(box.token)
      boxes.boxes.delete(drawer.id)
      await reopen(token, true)
      expect(text('guest-gone-text')).toBe('Dieser Link gilt nicht mehr.')
      expect(document.body.textContent).not.toContain('Fotos')
    }
  })

  it('TRANS-11 EC-15: "offen bis" stands in the guest\'s own zone (Tokyo)', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    drawer.expires_at = '2026-12-11T11:30:00Z'
    const box = boxFor(drawer)
    const Real = Intl.DateTimeFormat
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(function (locales?: string | string[], options?: Intl.DateTimeFormatOptions) {
      return new Real(locales, { ...options, timeZone: options?.timeZone ?? 'Asia/Tokyo' })
    } as unknown as typeof Intl.DateTimeFormat)
    await visit(box.token)
    expect(text('drop-free')).toBe('Noch 5 GB frei · offen bis Fr, 11.12., 20:30')
  })

  it('TRANS-11 AC-2: on a phone the big button "Fotos oder Dateien ablegen" under the list, no drop area', async () => {
    windowWidth(true)
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma', owner: ANNA })
    const box = boxFor(drawer)
    await visit(box.token)
    expect(page.$('drop-zone')).toBeNull()
    expect(text('drop-phone')).toContain('Fotos oder Dateien ablegen')
    await choose([sized('Weihnachten 2025.jpg', 4 * MB)])
    expect(page.$('drop-mine')!.compareDocumentPosition(page.$('drop-phone')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})

describe('Was über den Briefkasten kam, beim Besitzer', () => {
  it('TRANS-11 AC-5, EC-5: new and "von <Name> über Briefkasten", without a name "von Gast über Briefkasten", names as plain text', async () => {
    const drawer = page.server.addDrawer({ name: 'Fotos für Oma' })
    const add = (name: string, guest: string) => {
      const entry = page.server.addEntry(drawer, { name, size: 10, added_by: null })
      Object.assign(entry, { via_mailbox: true, guest_name: guest })
      drawer.fresh.add(entry.id)
    }
    add('a.jpg', 'Anna')
    add('b.jpg', '<img src=x onerror=alert(1)>')
    add('c.jpg', '')
    page.server.putNew(drawer, { name: 'd.jpg', size: 10, added_by: BEN })
    await page.open(`/d/${drawer.id}`)
    const who = (name: string) => page.$$('entry-row').find((row) => row.textContent?.includes(name))!.querySelector('[data-testid="entry-who"]')!.textContent
    expect(who('a.jpg')).toMatch(/^von Anna über Briefkasten · /)
    expect(who('b.jpg')).toMatch(/^von <img src=x onerror=alert\(1\)> über Briefkasten · /)
    expect(who('c.jpg')).toMatch(/^von Gast über Briefkasten · /)
    expect(who('d.jpg')).toMatch(/^Ben · /)
    expect(document.querySelector('[data-testid="entry-who"] img')).toBeNull()
    expect(page.$$('entry-new')).toHaveLength(4)
    expect(text('new-band-text')).toContain('4 Personen')
    // On a phone: "10 B · von Anna über Briefkasten, heute".
    page.close()
    windowWidth(true)
    await start()
    page.server.drawers.push(drawer)
    await page.open(`/d/${drawer.id}`)
    expect(document.body.textContent).toContain('von Anna über Briefkasten, heute')
    expect(document.body.textContent).toContain('von Gast über Briefkasten, heute')
  })
})
