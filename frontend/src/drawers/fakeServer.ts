/**
 * A small stand-in for the server in the page's tests of the drawers (`trans2.test.tsx` to `trans4.test.tsx`): the
 * frame's answers (setup, me, methods, languages), the drawers with their entries as `routers/drawers.py` answers
 * them, and every request in `calls`. Only for tests; nothing of the app imports it.
 */
import type { Notices, Room, ServerLimits } from '../limits/api'
import type { PickupRow } from '../pickups/api'
import type { PreviewKind } from '../preview/api'
import type { Drawer, DrawerDetail, EntryRow, ExpiredDrawer, Level, Person } from './api'

export type Call = { method: string; path: string; body: unknown; headers: Record<string, string> }

export type FakeDrawer = {
  id: number
  name: string
  color: string
  icon: string
  created_at: string
  /** null for a drawer that stays (TRANS-14). */
  expires_at: string | null
  /** A drawer that stays: the days after which each file goes (TRANS-14); null otherwise. */
  content_days: number | null
  level: Level
  owner: Person
  entries: EntryRow[]
  /** From when the band "Läuft morgen ab" shows (TRANS-6); null: never. */
  notice_at: string | null
  people: string[]
  guest_link: boolean
  /** Who it is shared with (TRANS-7), as its owner sees it. */
  shares: { person: Person; level: 'read' | 'edit' }[]
  /** The entries new for the signed-in account (TRANS-8). */
  fresh: Set<number>
}

export const ME: Person = { id: 1, name: 'Tester', avatar: null, gone: false }
export const ANNA: Person = { id: 2, name: 'Anna', avatar: null, gone: false }
export const BEN: Person = { id: 3, name: 'Ben', avatar: null, gone: false }

export class FakeServer {
  drawers: FakeDrawer[] = []
  calls: Call[] = []
  limits = { longest_days: 90, largest_file: 20 * 1024 ** 3, room: null as number | null }
  roomUsed = 0
  /** The signed-in account's role. */
  role: 'member' | 'operator' = 'member'
  /** Drawers that ran out, as the page "abgelaufen" learns them (TRANS-6 AC-7). */
  expired = new Map<number, ExpiredDrawer>()
  serverLimits: ServerLimits = {
    largest_file_gb: 20, room_per_account_gb: null, mailbox_suggest_gb: 5, longest_days: 90, guest_links: true, guest_url: '', guest_check: null,
    disk: { total: 1000 * 1024 ** 3, used: 400 * 1024 ** 3, free: 600 * 1024 ** 3, nextrans: 120 * 1024 ** 3, percent: 40, nearly_full: false },
  }
  /** What "Prüfen" finds: reachable or not. */
  reachable = true
  room: Room = { used: 0, room: null, drawers: [] }
  /** The other accounts of the server, the row of the dialog "Teilen" (TRANS-7). */
  accounts: Person[] = [ANNA, BEN]
  notices: Notices = { new_files: true, expiring: true, picked_up: false, mailbox: true, shared: true }
  /** The paired iPhones and iPads (module geraete, `GET /api/app-devices`) and their kinds of notification (SRV-12). */
  appDevices: { has_app: boolean; devices: { id: number; name: string; kind: string; model: string | null; push: boolean; chooses_kinds: boolean }[] } = { has_app: true, devices: [] }
  pushKinds = new Map<number, { id: string; title: string; hint: string | null; on: boolean; operator_only: boolean }[]>()
  /** Answers the next request to a path with this problem instead (`{status, code}`), once. */
  failures = new Map<string, { status: number; code: string; values?: Record<string, unknown> }>()
  /** Requests to these paths never answer (a click while one is under way). */
  hold = new Set<string>()
  /** Requests to these paths are carried out, but their answer is lost (a server error instead), once. */
  lose = new Set<string>()
  /** What the preview makes of a file (TRANS-5), by id; else by the ending of its name. */
  previewKinds = new Map<number, PreviewKind>()
  /** The beginning of a text file and whether it was cut (TRANS-5 AC-4, EC-3). */
  texts = new Map<number, { text: string; cut: boolean }>()
  /** "Wer hat abgeholt …" (TRANS-9 AC-1), by entry. */
  pickups = new Map<number, PickupRow[]>()
  /** The query of the request being answered. */
  query = new URLSearchParams()
  private nextId = 100
  private keys = new Map<string, number>()

  /** "Zuletzt abgelegt" (nextrans-ios SRV-5): every file, the newest first; the cursor is where the page ends. */
  recent(): { items: unknown[]; next: string | null } {
    const rows = this.drawers
      .flatMap((drawer) => drawer.entries.filter((entry) => entry.kind === 'file').map((entry) => ({ drawer, entry })))
      .sort((a, b) => b.entry.created_at.localeCompare(a.entry.created_at) || b.entry.id - a.entry.id)
    const from = Number(this.query.get('cursor') ?? 0)
    const limit = Number(this.query.get('limit') ?? 50)
    const page = rows.slice(from, from + limit)
    const items = page.map(({ drawer, entry }) => {
      const folder: { id: number; name: string }[] = []
      let parent = drawer.entries.find((row) => row.id === entry.parent_id)
      while (parent) {
        folder.unshift({ id: parent.id, name: parent.name })
        const above = parent.parent_id
        parent = drawer.entries.find((row) => row.id === above)
      }
      const picture = /\.(jpe?g|png|heic)$/i.test(entry.name) && !entry.missing
      return {
        id: entry.id, name: entry.name, size: entry.size, created_at: entry.created_at, kind: picture ? 'image' : 'text',
        thumb: picture ? `/api/previews/entries/${entry.id}/thumb?s=${entry.stamp}` : null, stamp: entry.stamp ?? '',
        missing: entry.missing, parent_id: entry.parent_id, folder,
        drawer: { id: drawer.id, name: drawer.name, color: drawer.color, icon: drawer.icon, expires_at: drawer.expires_at, content_days: drawer.content_days, level: drawer.level, owner: drawer.owner },
        added_by: entry.via_mailbox ? null : entry.added_by, via_mailbox: entry.via_mailbox ?? false, guest_name: entry.guest_name ?? '',
        new: drawer.fresh.has(entry.id),
      }
    })
    return { items, next: from + limit < rows.length ? String(from + limit) : null }
  }

  addDrawer(partial: Partial<FakeDrawer> & { name: string; days?: number }): FakeDrawer {
    const now = Date.now()
    const drawer: FakeDrawer = {
      id: partial.id ?? this.nextId++,
      name: partial.name,
      color: partial.color ?? '',
      icon: partial.icon ?? '',
      created_at: new Date(now).toISOString(),
      expires_at: partial.expires_at !== undefined ? partial.expires_at : partial.content_days ? null : new Date(now + (partial.days ?? 7) * 86_400_000).toISOString(),
      content_days: partial.content_days ?? null,
      level: partial.level ?? 'owner',
      owner: partial.owner ?? ME,
      entries: partial.entries ?? [],
      notice_at: partial.notice_at ?? null,
      people: partial.people ?? [],
      guest_link: partial.guest_link ?? false,
      shares: partial.shares ?? [],
      fresh: partial.fresh ?? new Set(),
    }
    this.drawers.push(drawer)
    return drawer
  }

  addEntry(drawer: FakeDrawer, partial: Partial<EntryRow> & { name: string }): EntryRow {
    const entry: EntryRow = {
      id: partial.id ?? this.nextId++,
      parent_id: partial.parent_id ?? null,
      kind: partial.kind ?? 'file',
      name: partial.name,
      size: partial.size ?? 0,
      created_at: partial.created_at ?? new Date().toISOString(),
      added_by: partial.added_by === undefined ? ME : partial.added_by,
      missing: partial.missing ?? false,
      ...(partial.kind === 'folder' ? {} : { stamp: partial.stamp ?? `stamp${this.nextId}` }),
      ...(partial.picked ? { picked: partial.picked } : {}),
    }
    drawer.entries.push(entry)
    return entry
  }

  private summary(drawer: FakeDrawer): Drawer {
    const files = drawer.entries.filter((entry) => entry.kind === 'file')
    return {
      id: drawer.id,
      name: drawer.name,
      color: drawer.color,
      icon: drawer.icon,
      created_at: drawer.created_at,
      expires_at: drawer.expires_at,
      content_days: drawer.content_days,
      level: drawer.level,
      owner: drawer.owner,
      files: files.length,
      bytes: files.filter((entry) => !entry.missing).reduce((sum, entry) => sum + entry.size, 0),
      notice_at: drawer.notice_at,
      new: drawer.entries.filter((entry) => drawer.fresh.has(entry.id)).length,
    }
  }

  detail(drawer: FakeDrawer): DrawerDetail {
    return {
      ...this.summary(drawer),
      entries: drawer.entries.map((entry) => {
        const { picked, ...row } = entry
        // The column "Abgeholt" only for the owner and "Bearbeiten" (TRANS-9 AC-7).
        return { ...row, new: drawer.fresh.has(entry.id), ...(drawer.level === 'read' ? {} : { picked: picked ?? { people: [], guests: 0, zip: false } }) }
      }),
      new_by: this.newBy(drawer),
      limits: this.limits,
      room_used: drawer.level === 'owner' ? this.roomUsed : null,
      people: drawer.level === 'owner' ? [...drawer.people, ...drawer.shares.map((share) => share.person.name)] : [],
      access: drawer.level === 'owner' ? drawer.shares.map((share) => ({ id: share.person.id, name: share.person.name, avatar: share.person.avatar, level: share.level })) : [],
      guest_link: drawer.guest_link,
    }
  }

  /** Who put the new files in, in the order they came (null: a deleted account). */
  private newBy(drawer: FakeDrawer): (Person | null)[] {
    const people: (Person | null)[] = []
    for (const entry of [...drawer.entries].sort((a, b) => a.id - b.id)) {
      if (!drawer.fresh.has(entry.id)) continue
      const who = entry.added_by && !entry.added_by.gone ? entry.added_by : null
      if (!people.some((known) => (known === null ? who === null : who !== null && known.id === who.id))) people.push(who)
    }
    return people
  }

  /** Somebody else put a file in (TRANS-8): there, and new for the signed-in account. */
  putNew(drawer: FakeDrawer, partial: Partial<EntryRow> & { name: string }): EntryRow {
    const entry = this.addEntry(drawer, { added_by: BEN, ...partial })
    if (entry.kind === 'file') drawer.fresh.add(entry.id)
    return entry
  }

  /** What the module's dialog reads of a drawer (`GET /api/sharing/drawer/<id>`). */
  sharing(drawer: FakeDrawer): unknown {
    return {
      thing: { kind: 'drawer', id: drawer.id, name: drawer.name },
      levels: ['read', 'edit'],
      default_level: 'read',
      owner: { id: ME.id, name: ME.name },
      people: drawer.shares.map((share) => ({ person: { id: share.person.id, name: share.person.name }, level: share.level, since: null })),
      me: { id: ME.id, level: 'owner', operator: this.role === 'operator', may_leave: false, leave_refused: 'share_owner' },
      guest: { offered: false, allowed: true, link: null },
    }
  }

  /** The routes of the module teilen (TRANS-7): the people, the dialog, sharing, taking back, leaving. */
  private answerSharing(method: string, path: string, body: unknown): [number, unknown] | undefined {
    if (path === '/api/sharing/people' && method === 'GET') return [200, { people: this.accounts.map((person) => ({ id: person.id, name: person.name })) }]
    const one = /^\/api\/sharing\/drawer\/(\d+)(?:\/people\/(\d+))?$/.exec(path)
    if (!one) return undefined
    const drawer = this.find(Number(one[1]))
    if (!drawer) return [404, { detail: { code: 'share_not_found' } }]
    const person = one[2] === undefined ? null : Number(one[2])
    if (person === ME.id && method === 'DELETE' && drawer.level !== 'owner') {
      this.drawers = this.drawers.filter((row) => row !== drawer)
      return [204, null]
    }
    if (drawer.level !== 'owner') return [403, { detail: { code: 'share_not_allowed' } }]
    if (person === null && method === 'GET') return [200, this.sharing(drawer)]
    const account = this.accounts.find((row) => row.id === person)
    if (!account) return [404, { detail: { code: 'share_person_unknown' } }]
    if (method === 'PUT') {
      const level = (body as { level: 'read' | 'edit' }).level
      const held = drawer.shares.find((share) => share.person.id === account.id)
      if (held) held.level = level
      else drawer.shares.push({ person: account, level })
      return [200, this.sharing(drawer)]
    }
    if (method === 'DELETE') {
      drawer.shares = drawer.shares.filter((share) => share.person.id !== account.id)
      return [200, this.sharing(drawer)]
    }
    return undefined
  }

  private find(id: number): FakeDrawer | undefined {
    return this.drawers.find((drawer) => drawer.id === id)
  }

  /** The answer to one request: `[status, body]`; undefined for what this server does not know. */
  /** The kind of preview of a file, as `services/previews.kind_of` decides it, here by the ending. */
  kindOf(entry: EntryRow): PreviewKind {
    const known = this.previewKinds.get(entry.id)
    if (known) return known
    const ending = entry.name.slice(entry.name.lastIndexOf('.') + 1).toLowerCase()
    if (['jpg', 'jpeg', 'png', 'gif', 'webp', 'heic', 'svg'].includes(ending)) return 'image'
    if (['mp4', 'mov', 'webm'].includes(ending)) return 'video'
    if (['mp3', 'm4a', 'wav'].includes(ending)) return 'audio'
    if (ending === 'pdf') return 'pdf'
    if (['txt', 'md', 'csv', 'log', 'json'].includes(ending)) return 'text'
    return 'none'
  }

  private entryAnywhere(id: number): { drawer: FakeDrawer; entry: EntryRow } | null {
    for (const drawer of this.drawers) {
      const entry = drawer.entries.find((row) => row.id === id)
      if (entry) return { drawer, entry }
    }
    return null
  }

  /** The preview (TRANS-5): describing a file sees it (TRANS-8 AC-2), its text; pickups (TRANS-9 AC-1). */
  private answerPreview(method: string, path: string): [number, unknown] | undefined {
    const preview = /^\/api\/previews\/entries\/(\d+)(\/text)?$/.exec(path)
    if (preview && method === 'GET') {
      const found = this.entryAnywhere(Number(preview[1]))
      if (!found || found.entry.kind !== 'file') return [404, { detail: { code: 'not_found' } }]
      if (found.entry.missing) return [404, { detail: { code: 'file_missing' } }]
      if (preview[2]) return [200, this.texts.get(found.entry.id) ?? { text: '', cut: false }]
      found.drawer.fresh.delete(found.entry.id)
      const kind = this.kindOf(found.entry)
      const content = kind === 'image' || kind === 'video' || kind === 'audio' || kind === 'pdf' ? `/api/previews/entries/${found.entry.id}/content` : ''
      return [200, { id: found.entry.id, kind, type: '', content }]
    }
    const picked = /^\/api\/drawers\/(\d+)\/entries\/(\d+)\/pickups$/.exec(path)
    if (picked && method === 'GET') {
      const drawer = this.find(Number(picked[1]))
      if (!drawer || drawer.level === 'read') return [404, { detail: { code: 'not_found' } }]
      return [200, { pickups: this.pickups.get(Number(picked[2])) ?? [] }]
    }
    return undefined
  }

  answer(method: string, path: string, body: unknown): [number, unknown] | undefined {
    const previewed = this.answerPreview(method, path)
    if (previewed) return previewed
    // Drawers that stay first by name, then soonest to run out (TRANS-14 AC-7), as the server sorts them.
    const order = (a: FakeDrawer, b: FakeDrawer) =>
      a.expires_at === null || b.expires_at === null
        ? a.expires_at === b.expires_at
          ? a.name.toLowerCase().localeCompare(b.name.toLowerCase())
          : a.expires_at === null
            ? -1
            : 1
        : a.expires_at.localeCompare(b.expires_at)
    const sorted = (rows: FakeDrawer[]) => [...rows].sort(order).map((row) => this.summary(row))
    if (path === '/api/recent' && method === 'GET') return [200, this.recent()]
    if (path === '/api/drawers' && method === 'GET') {
      return [200, { own: sorted(this.drawers.filter((row) => row.level === 'owner')), shared: sorted(this.drawers.filter((row) => row.level !== 'owner')), limits: this.limits }]
    }
    if (path === '/api/drawers' && method === 'POST') {
      const given = body as { name: string; expires_at?: string; content_days?: number; color: string; icon: string; key: string }
      const known = this.keys.get(given.key)
      if (known !== undefined) return [201, this.detail(this.find(known)!)]
      if (!given.name.trim()) return [422, { detail: { code: 'name_empty' } }]
      if (given.name.includes('/')) return [422, { detail: { code: 'name_slash' } }]
      if (given.content_days !== undefined && (!Number.isInteger(given.content_days) || given.content_days < 1 || given.content_days > this.limits.longest_days)) {
        return [422, { detail: { code: 'content_days_invalid', days: this.limits.longest_days } }]
      }
      const made = this.addDrawer({ name: given.name.trim(), expires_at: given.expires_at ?? null, content_days: given.content_days ?? null, color: given.color, icon: given.icon })
      this.keys.set(given.key, made.id)
      return [201, this.detail(made)]
    }
    const own = this.answerOwn(method, path, body) ?? this.answerSharing(method, path, body)
    if (own) return own
    const one = /^\/api\/drawers\/(\d+)(\/.*)?$/.exec(path)
    if (!one) return undefined
    const drawer = this.find(Number(one[1]))
    const expired = this.expired.get(Number(one[1]))
    if (!drawer && expired && method === 'GET' && !one[2]) return [410, { detail: { code: 'drawer_expired', expired } }]
    if (!drawer) return [404, { detail: { code: 'not_found' } }]
    const rest = one[2] ?? ''
    const editor = drawer.level !== 'read'
    if (rest === '' && method === 'GET') return [200, this.detail(drawer)]
    if (rest === '' && method === 'PATCH') {
      if (drawer.level !== 'owner') return [403, { detail: { code: 'owner_only' } }]
      Object.assign(drawer, body as object)
      return [200, this.detail(drawer)]
    }
    if (rest === '' && method === 'DELETE') {
      if (drawer.level !== 'owner') return [403, { detail: { code: 'owner_only' } }]
      this.drawers = this.drawers.filter((row) => row !== drawer)
      return [204, null]
    }
    if (rest === '/seen' && method === 'POST') {
      drawer.fresh.clear()
      return [204, null]
    }
    if (!editor && method !== 'GET' && rest !== '/zip') return [403, { detail: { code: 'read_only' } }]
    if (rest === '/folders' && method === 'POST') {
      const given = body as { parent_id: number | null; name: string }
      const made = this.addEntry(drawer, { name: this.free(drawer, given.parent_id, given.name.trim(), 'folder'), kind: 'folder', parent_id: given.parent_id })
      return [201, { id: made.id, name: made.name, parent_id: made.parent_id }]
    }
    const entry = /^\/entries\/(\d+)$/.exec(rest)
    if (entry && method === 'PATCH') {
      const row = drawer.entries.find((item) => item.id === Number(entry[1]))!
      const name = (body as { name: string }).name.trim()
      const taken = drawer.entries.some((item) => item !== row && item.parent_id === row.parent_id && item.name.toLowerCase() === name.toLowerCase())
      if (taken) return [409, { detail: { code: 'name_taken_entry' } }]
      row.name = name
      return [200, { id: row.id, name }]
    }
    if (rest === '/entries/move' && method === 'POST') {
      const given = body as { ids: number[]; target_id: number | null }
      for (const id of given.ids) {
        const row = drawer.entries.find((item) => item.id === id)!
        row.parent_id = given.target_id
        row.name = this.free(drawer, given.target_id, row.name, row.kind, row)
      }
      return [200, { moved: given.ids.length }]
    }
    if (rest === '/entries/delete' && method === 'POST') {
      const ids = new Set((body as { ids: number[] }).ids)
      let grew = true
      while (grew) {
        grew = false
        for (const row of drawer.entries) {
          if (!ids.has(row.id) && row.parent_id !== null && ids.has(row.parent_id)) {
            ids.add(row.id)
            grew = true
          }
        }
      }
      const before = drawer.entries.length
      drawer.entries = drawer.entries.filter((row) => !ids.has(row.id))
      return [200, { deleted: before - drawer.entries.length }]
    }
    if (rest === '/zip' && method === 'POST') return [200, { url: '/api/downloads/choices/ticket-1' }]
    return undefined
  }

  /** A drawer runs out now: gone, and the page "abgelaufen" learns it. */
  runOut(drawer: FakeDrawer, people: string[] = []): void {
    this.drawers = this.drawers.filter((row) => row !== drawer)
    const files = drawer.entries.filter((entry) => entry.kind === 'file')
    this.expired.set(drawer.id, {
      id: drawer.id, name: drawer.name, expired_at: drawer.expires_at ?? new Date().toISOString(), entries: drawer.entries.length,
      bytes: files.filter((entry) => !entry.missing).reduce((sum, entry) => sum + entry.size, 0), people, guest_link: drawer.guest_link, own: drawer.level === 'owner',
    })
  }

  /** Files of a drawer older than `days` at once (TRANS-14 AC-13), as the server counts them. */
  dueFiles(drawer: FakeDrawer, days: number): EntryRow[] {
    const bound = Date.now() - days * 86_400_000
    return drawer.entries.filter((entry) => entry.kind === 'file' && new Date(entry.created_at).getTime() < bound)
  }

  /** "Verlängern" (TRANS-6), the dialog "Ablauf" (TRANS-14), the server's own settings and the account's room and hints
   * (TRANS-12). */
  private answerOwn(method: string, path: string, body: unknown): [number, unknown] | undefined {
    const setExpiry = /^\/api\/drawers\/(\d+)\/expiry$/.exec(path)
    if (setExpiry && method === 'POST') {
      const drawer = this.find(Number(setExpiry[1]))
      if (!drawer) return [404, { detail: { code: 'not_found' } }]
      if (drawer.level !== 'owner') return [403, { detail: { code: 'owner_only' } }]
      const given = body as { expires_at?: string; content_days?: number; confirm?: number }
      if (given.content_days !== undefined) {
        const days = given.content_days
        if (!Number.isInteger(days) || days < 1 || days > this.limits.longest_days) return [422, { detail: { code: 'content_days_invalid', days: this.limits.longest_days } }]
        const due = this.dueFiles(drawer, days)
        if (due.length && (given.confirm === undefined || due.length > given.confirm)) return [409, { detail: { code: 'content_would_vanish', count: due.length, days } }]
        drawer.entries = drawer.entries.filter((entry) => !due.includes(entry))
        drawer.expires_at = null
        drawer.content_days = days
        drawer.notice_at = null
        return [200, this.detail(drawer)]
      }
      // A moment: as "Verlängern" (TRANS-6), and a drawer that stayed runs out again (TRANS-14 AC-11).
      const answer = this.answerOwn(method, `/api/drawers/${drawer.id}/extend`, given)
      if (answer?.[0] === 200) {
        drawer.content_days = null
        return [200, this.detail(drawer)]
      }
      return answer
    }
    const extend = /^\/api\/drawers\/(\d+)\/extend$/.exec(path)
    if (extend && method === 'POST') {
      const drawer = this.find(Number(extend[1]))
      if (!drawer) return [404, { detail: { code: 'not_found' } }]
      if (drawer.level !== 'owner') return [403, { detail: { code: 'owner_only' } }]
      const moment = new Date((body as { expires_at: string }).expires_at)
      if (moment.getTime() <= Date.now()) return [422, { detail: { code: 'expiry_past' } }]
      if (moment.getTime() > Date.now() + this.limits.longest_days * 86_400_000 + 60_000) {
        return [422, { detail: { code: 'expiry_too_far', days: this.limits.longest_days } }]
      }
      moment.setSeconds(0, 0)
      drawer.expires_at = moment.toISOString()
      drawer.notice_at = moment.getTime() - Date.now() > 25 * 3_600_000 ? new Date(moment.getTime() - 86_400_000).toISOString() : null
      return [200, this.detail(drawer)]
    }
    if (path.startsWith('/api/server/limits') && this.role !== 'operator') return [403, { detail: { code: 'operator_only' } }]
    if (path === '/api/server/limits' && method === 'GET') return [200, this.serverLimits]
    if (path === '/api/server/limits' && method === 'PUT') {
      const given = body as Record<string, unknown>
      const changes: Partial<ServerLimits> = {}
      for (const field of ['largest_file_gb', 'room_per_account_gb', 'mailbox_suggest_gb', 'longest_days'] as const) {
        if (!(field in given)) continue
        const text = String(given[field] ?? '').trim()
        if (text === '' && field === 'room_per_account_gb') {
          changes.room_per_account_gb = null
          continue
        }
        if (text === '') return [422, { detail: { code: 'limit_empty', field } }]
        if (!/^\d+$/.test(text) || Number(text) < 1) return [422, { detail: { code: 'limit_invalid', field } }]
        changes[field] = Number(text)
      }
      if (typeof given.guest_url === 'string') {
        const url = given.guest_url.trim().replace(/\/+$/, '')
        if (url && !url.startsWith('https://')) return [422, { detail: { code: 'guest_url_https' } }]
        if (url && /^https:\/\/[^/]+\/./.test(url)) return [422, { detail: { code: 'guest_url_path' } }]
        changes.guest_url = url
      }
      if (typeof given.guest_links === 'boolean') changes.guest_links = given.guest_links
      Object.assign(this.serverLimits, changes)
      if (changes.longest_days) this.limits.longest_days = changes.longest_days
      return [200, this.serverLimits]
    }
    if (path === '/api/server/limits/check' && method === 'POST') {
      const url = (body as { url?: string }).url ?? this.serverLimits.guest_url
      if (!url) return [422, { detail: { code: 'guest_url_empty' } }]
      const check = { url, ok: this.reachable, at: new Date().toISOString() }
      this.serverLimits.guest_check = check
      return [200, check]
    }
    if (path === '/api/server/storage' && method === 'GET') {
      const { disk } = this.serverLimits
      return [200, {
        app: 'nextrans', used: disk.nextrans, parts: [{ key: 'files', bytes: disk.nextrans, within: 'data', complete: true }], complete: true,
        total: disk.total, disk_used: disk.used, free: disk.free, nearly_full: disk.nearly_full, where: {}, network: [],
      }]
    }
    if (path === '/api/server/storage/backups' && method === 'GET') {
      return [200, {
        schedule: { every: 'off', time: '03:00', keep: 7 }, zone: 'UTC', last: null, count: 0, kept: 0, failure: null, running: false,
        restore_failure: null, restored: null, restore: 'now', download_password: false, backups: [],
      }]
    }
    if (path === '/api/me/room' && method === 'GET') return [200, this.room]
    if (path === '/api/me/notices' && method === 'GET') return [200, this.notices]
    if (path === '/api/me/notices' && method === 'PUT') {
      Object.assign(this.notices, body as object)
      return [200, this.notices]
    }
    if (path === '/api/me/zone' && method === 'PUT') return [204, null]
    if (path === '/api/app-devices' && method === 'GET') return [200, { ...this.appDevices, max: 10, app_store_url: null }]
    const kinds = /^\/api\/app-devices\/(\d+)\/push-kinds$/.exec(path)
    if (kinds) {
      const list = this.pushKinds.get(Number(kinds[1])) ?? []
      if (method === 'PUT') for (const [id, on] of Object.entries(body as Record<string, boolean>)) list.filter((kind) => kind.id === id).forEach((kind) => (kind.on = on))
      return [200, { kinds: list }]
    }
    return undefined
  }

  private free(drawer: FakeDrawer, parent: number | null, name: string, kind: string, self?: EntryRow): string {
    const taken = new Set(drawer.entries.filter((row) => row !== self && row.parent_id === parent).map((row) => row.name.toLowerCase()))
    for (let number = 1; ; number++) {
      const dot = name.lastIndexOf('.')
      const candidate = number === 1 ? name : kind === 'file' && dot > 0 ? `${name.slice(0, dot)} (${number})${name.slice(dot)}` : `${name} (${number})`
      if (!taken.has(candidate.toLowerCase())) return candidate
    }
  }

  /** `fetch` for `vi.stubGlobal`: the frame's answers, then the drawers, else an empty list. */
  fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = new URL(String(input), 'http://localhost')
    const method = init?.method ?? 'GET'
    let body: unknown
    try {
      body = init?.body ? JSON.parse(String(init.body)) : null
    } catch {
      body = null
    }
    this.query = url.searchParams
    this.calls.push({ method, path: url.pathname, body, headers: Object.fromEntries(new Headers(init?.headers).entries()) })
    if (this.hold.has(`${method} ${url.pathname}`)) return new Promise<Response>(() => undefined)
    const failure = this.failures.get(`${method} ${url.pathname}`)
    if (failure) {
      this.failures.delete(`${method} ${url.pathname}`)
      return json(failure.status, { detail: { code: failure.code, ...failure.values } })
    }
    const frame: Record<string, unknown> = {
      '/api/setup': { needs_setup: false, signed_in: true, code_required: true, version: '0.1.0', min_password: 12 },
      '/api/auth/me': {
        id: 1, name: 'tester', display_name: 'Tester', email: 'tester@example.com', email_confirmed: true, sign_in: 'password', language: 'de',
        two_factor: false, two_factor_recovery_left: 0, version: '0.1.0', whats_new_seen: '0.1.0', theme: 'system', role: this.role,
      },
      '/api/auth/methods': { password: true, providers: [], passkeys: false },
      '/api/locales': [
        { code: 'de', name: 'Deutsch', keys: 0, built_in: true, own: false },
        { code: 'en', name: 'English', keys: 0, built_in: true, own: false },
      ],
    }
    if (url.pathname in frame) return json(200, frame[url.pathname])
    const found = this.answer(method, url.pathname, body)
    if (this.lose.delete(`${method} ${url.pathname}`)) return json(502, null)
    if (found) return found[0] === 204 ? new Response(null, { status: 204 }) : json(found[0], found[1])
    return json(200, [])
  }

  count(method: string, path: string): number {
    return this.calls.filter((call) => call.method === method && call.path === path).length
  }
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
