/**
 * Putting files in (TRANS-3), outside React's tree so it goes on while the page changes (EC-11): what is on its way,
 * per file over tus (`tus-js-client`, why tus: `backend/app/services/uploads.py`), three files at a time.
 *
 * - Before a byte goes, a file over the largest file or over the room left to the drawer's owner is refused and stays
 *   in the window with its reason (AC-5); the server checks the same again when the upload is created.
 * - A folder makes its folders first (empty ones too), then its files go into them (AC-2, EC-5).
 * - A broken connection, a server restarting or a page in the background is "unterbrochen, geht weiter": the file goes
 *   on where it was as soon as the connection is back, the window is in front again, or after a short wait (AC-4,
 *   EC-11). A drawer or folder gone, a right taken, a session ended end it with the reason (EC-2, EC-10); what is
 *   finished stays.
 * - Closing the window while something is on its way: the browser asks first; closed anyway, the server is told to
 *   drop what is unfinished (EC-3).
 */
import { useSyncExternalStore } from 'react'
import * as tus from 'tus-js-client'

import { ApiError, SIGNED_OUT_EVENT, tabId } from '../api/client'
import { drawersApi, type Limits } from '../drawers/api'
import { refreshAfterChange } from '../drawers/store'
import i18n from '../i18n'
import { bytes } from '../lib/format'
import { errorText } from '../lib/errors'
import { filesOf, type Tree } from './tree'

export type ItemState = 'waiting' | 'running' | 'paused' | 'done' | 'refused' | 'failed'

/** A row of the window "Ablegen": a file, or a folder with all its files. */
export type Item = {
  id: string
  drawerId: number
  kind: 'file' | 'folder'
  name: string
  /** Bytes of the file, or of all files of the folder. */
  size: number
  /** Files of a folder, and how many of them arrived. */
  files: number
  arrived: number
  sent: number
  state: ItemState
  /** Why it was refused or ended, in the page's language. */
  reason?: string
}

/** Where things go, and what the page knows of the drawer's limits when they are put in. */
export type Target = {
  drawerId: number
  folderId: number | null
  limits: Limits
  /** The room the drawer's owner takes now (`room_used`), and whether the drawer is the own one. */
  roomUsed: number | null
  own: boolean
}

/** What tus-js-client's `Upload` does for us; tests put their own in (`setUploadMaker`). */
export type UploadLike = { url: string | null; start: () => void; abort: (terminate?: boolean) => Promise<void> }
export type UploadMaker = (file: File, options: tus.UploadOptions) => UploadLike

let makeUpload: UploadMaker = (file, options) => new tus.Upload(file, options)

/** For tests: how an upload is made. */
export function setUploadMaker(maker: UploadMaker): void {
  makeUpload = maker
}

const CHUNK = 32 * 1024 * 1024
const PARALLEL = 3
/** Waits before trying a broken upload again; the last one repeats. */
const AGAIN_MS = [1000, 3000, 5000, 10000, 20000, 30000]

type Job = {
  itemId: string
  drawerId: number
  folderId: number | null
  file: File
  upload: UploadLike | null
  state: 'waiting' | 'running' | 'paused' | 'done' | 'failed'
  sent: number
  tries: number
  timer: number | null
}

let items: Item[] = []
const jobs: Job[] = []
const listeners = new Set<() => void>()
let serial = 0

function tell(): void {
  for (const listener of [...listeners]) listener()
}

let pending: number | null = null
/** Progress comes many times a second: the window is told at most four times a second. */
function tellSoon(): void {
  if (pending !== null) return
  pending = window.setTimeout(() => {
    pending = null
    tell()
  }, 250)
}

function update(id: string, change: Partial<Item>): void {
  items = items.map((item) => (item.id === id ? { ...item, ...change } : item))
}

function itemOf(id: string): Item | undefined {
  return items.find((item) => item.id === id)
}

/** The state of a row from the states of its files. */
function settle(itemId: string): void {
  const item = itemOf(itemId)
  if (!item || item.state === 'refused' || item.state === 'failed') return
  const own = jobs.filter((job) => job.itemId === itemId)
  const sent = own.reduce((sum, job) => sum + job.sent, 0)
  const arrived = own.filter((job) => job.state === 'done').length
  // No files yet: a folder whose folders are still being made.
  let state: ItemState = own.length === 0 ? item.state : 'waiting'
  if (own.length > 0 && arrived === own.length) state = 'done'
  else if (own.some((job) => job.state === 'running')) state = 'running'
  else if (own.some((job) => job.state === 'paused')) state = 'paused'
  update(itemId, { sent, arrived, state })
}

let refreshTimer: number | null = null
const toRefresh = new Set<number>()
/** A file arrived: the drawer and the sidebar ask the server again, at most once a second. */
function refreshLater(drawerId: number): void {
  toRefresh.add(drawerId)
  if (refreshTimer !== null) return
  refreshTimer = window.setTimeout(() => {
    refreshTimer = null
    for (const id of toRefresh) void refreshAfterChange(id)
    toRefresh.clear()
  }, 1000)
}

function codeOf(error: unknown): { status: number; code: string; values: Record<string, unknown> } {
  const response = (error as tus.DetailedError | null)?.originalResponse ?? null
  const status = response?.getStatus() ?? 0
  let code = status === 0 ? 'network' : 'internal_error'
  let values: Record<string, unknown> = {}
  try {
    const detail = JSON.parse(response?.getBody() ?? '')?.detail
    if (detail && typeof detail.code === 'string') {
      const { code: found, message: _message, ...rest } = detail
      code = found
      values = rest
    }
  } catch {
    // Not JSON: the status says enough.
  }
  return { status, code, values }
}

/** A break that goes away by itself: no connection, the server restarting or busy, a piece out of step. */
function passing(status: number, code: string): boolean {
  if (status === 0) return true
  if (status === 409 || status === 423) return true
  return status >= 500 && code !== 'server_full'
}

function pump(): void {
  let running = jobs.filter((job) => job.state === 'running').length
  for (const job of jobs) {
    if (running >= PARALLEL) break
    if (job.state !== 'waiting') continue
    start(job)
    running++
  }
}

function start(job: Job): void {
  job.state = 'running'
  if (!job.upload) {
    const metadata: Record<string, string> = { drawer: String(job.drawerId), name: job.file.name }
    if (job.folderId !== null) metadata.folder = String(job.folderId)
    job.upload = makeUpload(job.file, {
      endpoint: '/api/uploads',
      chunkSize: CHUNK,
      metadata,
      headers: { 'X-Nextrans-Client': tabId() },
      retryDelays: null,
      storeFingerprintForResuming: false,
      removeFingerprintOnSuccess: true,
      onProgress: (sent) => {
        measure(sent - job.sent)
        job.sent = sent
        job.tries = 0
        settle(job.itemId)
        tellSoon()
      },
      onSuccess: () => {
        job.state = 'done'
        job.sent = job.file.size
        settle(job.itemId)
        refreshLater(job.drawerId)
        tell()
        pump()
      },
      onError: (error) => broke(job, error),
    })
  }
  settle(job.itemId)
  tell()
  job.upload.start()
}

function broke(job: Job, error: unknown): void {
  const { status, code, values } = codeOf(error)
  if (passing(status, code)) {
    job.state = 'paused'
    settle(job.itemId)
    tell()
    const wait = AGAIN_MS[Math.min(job.tries, AGAIN_MS.length - 1)]
    job.tries++
    job.timer = window.setTimeout(() => goOn(job), wait)
    pump()
    return
  }
  if (code === 'sign_in_required' || code === 'account_blocked') window.dispatchEvent(new CustomEvent(SIGNED_OUT_EVENT, { detail: { code } }))
  const reason = reasonOf(code, values)
  job.state = 'failed'
  // The drawer gone, the right taken, the session ended: nothing else of it can go on either.
  const all = ['drawer_gone', 'not_found', 'read_only', 'sign_in_required', 'account_blocked'].includes(code)
  for (const other of jobs) {
    if (other === job || other.drawerId !== job.drawerId || !all) continue
    if (other.state === 'waiting' || other.state === 'paused' || other.state === 'running') {
      if (other.timer !== null) window.clearTimeout(other.timer)
      if (other.state === 'running') void other.upload?.abort(false).catch(() => undefined)
      other.state = 'failed'
      failItem(other.itemId, reason)
    }
  }
  failItem(job.itemId, reason)
  refreshLater(job.drawerId)
  tell()
  pump()
}

function failItem(itemId: string, reason: string): void {
  const item = itemOf(itemId)
  if (!item || item.state === 'done' || item.state === 'refused') return
  const own = jobs.filter((job) => job.itemId === itemId)
  update(itemId, { state: 'failed', reason, arrived: own.filter((job) => job.state === 'done').length })
}

function reasonOf(code: string, values: Record<string, unknown>): string {
  if (code === 'file_too_large' && typeof values.maximum === 'number') return i18n.t('uploads.tooLarge', { size: bytes(values.maximum, i18n.language) })
  if (code === 'room_full') return i18n.t(values.own === false ? 'uploads.roomFullOwner' : 'uploads.roomFull')
  if (code === 'not_found') return errorText('drawer_gone')
  return errorText(code, values)
}

function goOn(job: Job): void {
  if (job.timer !== null) window.clearTimeout(job.timer)
  job.timer = null
  if (job.state !== 'paused') return
  const running = jobs.filter((other) => other.state === 'running').length
  if (running >= PARALLEL) {
    job.state = 'waiting'
    settle(job.itemId)
    tell()
    return
  }
  start(job)
}

/** The connection is back, or the page in front again: everything broken goes on at once. */
function goOnAll(): void {
  for (const job of jobs) if (job.state === 'paused') goOn(job)
}

function newId(): string {
  serial += 1
  return `put-${serial}`
}

/** What the window shows for a file over a limit, or null when it may go. */
function refusal(size: number, target: Target, reserved: number): string | null {
  if (size > target.limits.largest_file) return i18n.t('uploads.tooLarge', { size: bytes(target.limits.largest_file, i18n.language) })
  if (target.limits.room !== null && target.roomUsed !== null && target.roomUsed + reserved + size > target.limits.room) {
    return i18n.t(target.own ? 'uploads.roomFull' : 'uploads.roomFullOwner')
  }
  return null
}

const reservedBy = new Map<number, number>()

/** Loose files and whole folders into `target`. */
export async function putIn(target: Target, files: File[], trees: Tree[]): Promise<void> {
  watch()
  let reserved = reservedBy.get(target.drawerId) ?? 0
  const added: Job[] = []
  for (const file of files) {
    const id = newId()
    const reason = refusal(file.size, target, reserved)
    items = [...items, { id, drawerId: target.drawerId, kind: 'file', name: file.name, size: file.size, files: 1, arrived: 0, sent: 0, state: reason ? 'refused' : 'waiting', reason: reason ?? undefined }]
    if (reason) continue
    reserved += file.size
    added.push({ itemId: id, drawerId: target.drawerId, folderId: target.folderId, file, upload: null, state: 'waiting', sent: 0, tries: 0, timer: null })
  }
  tell()
  jobs.push(...added)
  pump()
  for (const tree of trees) {
    const all = filesOf(tree)
    const size = all.reduce((sum, file) => sum + file.size, 0)
    const id = newId()
    const tooLarge = all.find((file) => file.size > target.limits.largest_file)
    const reason = tooLarge ? `${tooLarge.name}: ${refusal(tooLarge.size, target, 0)}` : refusal(size, target, reserved)
    items = [...items, { id, drawerId: target.drawerId, kind: 'folder', name: tree.name, size, files: all.length, arrived: 0, sent: 0, state: reason ? 'refused' : 'waiting', reason: reason ?? undefined }]
    tell()
    if (reason) continue
    reserved += size
    const folderJobs: Job[] = []
    try {
      await makeFolders(tree, target.drawerId, target.folderId, (file, folderId) =>
        folderJobs.push({ itemId: id, drawerId: target.drawerId, folderId, file, upload: null, state: 'waiting', sent: 0, tries: 0, timer: null }),
      )
    } catch (error) {
      failItem(id, error instanceof ApiError ? reasonOf(error.code, error.values) : errorText('internal_error'))
      tell()
      continue
    }
    jobs.push(...folderJobs)
    settle(id)
    if (folderJobs.length === 0) update(id, { state: 'done' })
    refreshLater(target.drawerId)
    tell()
    pump()
  }
  reservedBy.set(target.drawerId, reserved)
}

/** The folder and every folder below it, parents first; each file is handed on with the folder it goes into. */
async function makeFolders(tree: Tree, drawerId: number, parentId: number | null, add: (file: File, folderId: number) => void): Promise<void> {
  const made = await drawersApi.newFolder(drawerId, parentId, tree.name)
  for (const file of tree.files) add(file, made.id)
  for (const folder of tree.folders) await makeFolders(folder, drawerId, made.id, add)
}

/** "Abbrechen": the file, or the folder's files still on their way, are dropped; what arrived stays. */
export function cancel(itemId: string): void {
  for (const job of jobs.filter((one) => one.itemId === itemId)) {
    if (job.timer !== null) window.clearTimeout(job.timer)
    if (job.state !== 'done') {
      job.state = 'failed'
      void job.upload?.abort(true).catch(() => undefined)
    }
  }
  items = items.filter((item) => item.id !== itemId)
  forgetJobs(itemId)
  tell()
  pump()
}

/** "Ausblenden": a refused or ended row goes. */
export function dismiss(itemId: string): void {
  items = items.filter((item) => item.id !== itemId)
  forgetJobs(itemId)
  tell()
}

/** "Schließen", once nothing is on its way: the window empties. */
export function clearFinished(): void {
  const keep = new Set(items.filter((item) => active(item)).map((item) => item.id))
  for (const item of items) if (!keep.has(item.id)) forgetJobs(item.id)
  items = items.filter((item) => keep.has(item.id))
  if (items.length === 0) reservedBy.clear()
  tell()
}

function forgetJobs(itemId: string): void {
  for (let index = jobs.length - 1; index >= 0; index--) if (jobs[index].itemId === itemId) jobs.splice(index, 1)
  if (items.length === 0) reservedBy.clear()
}

export function active(item: Item): boolean {
  return item.state === 'waiting' || item.state === 'running' || item.state === 'paused'
}

let watching = false

/** The browser's own warning before closing with something on its way, and the goodbye to the server after (EC-3);
 * the connection back and the page in front again go on at once (AC-4, EC-11). */
function watch(): void {
  if (watching) return
  watching = true
  window.addEventListener('beforeunload', (event) => {
    if (!jobs.some((job) => job.state !== 'done' && job.state !== 'failed')) return
    event.preventDefault()
    event.returnValue = ''
  })
  window.addEventListener('pagehide', (event) => {
    if (event.persisted) return
    for (const job of jobs) {
      if (job.state === 'done' || job.state === 'failed' || !job.upload?.url) continue
      void fetch(job.upload.url, { method: 'DELETE', keepalive: true, headers: { 'Tus-Resumable': '1.0.0', 'X-Nextrans-Client': tabId() } }).catch(() => undefined)
    }
  })
  window.addEventListener('online', goOnAll)
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') goOnAll()
  })
}

const readItems = () => items

export function useUploads(): Item[] {
  return useSyncExternalStore((listener) => {
    listeners.add(listener)
    return () => listeners.delete(listener)
  }, readItems)
}

/** For tests: everything forgotten. */
export function forgetUploads(): void {
  for (const job of jobs) if (job.timer !== null) window.clearTimeout(job.timer)
  jobs.length = 0
  items = []
  reservedBy.clear()
  sample = null
  speed = 0
  tell()
}

// ---- The remaining time ----------------------------------------------------------------------------------------------

/** Bytes sent since the page was opened, the speed (bytes per second, smoothed) and when it was last measured. */
let sentSoFar = 0
let speed = 0
let sample: { at: number; sent: number } | null = null

function measure(more: number): void {
  sentSoFar += Math.max(0, more)
  const now = Date.now()
  if (!sample) {
    sample = { at: now, sent: sentSoFar }
    return
  }
  const seconds = (now - sample.at) / 1000
  if (seconds < 1) return
  const fresh = (sentSoFar - sample.sent) / seconds
  speed = speed === 0 ? fresh : speed * 0.7 + fresh * 0.3
  sample = { at: now, sent: sentSoFar }
}

/** How many seconds are left for everything on its way, or null while the speed is not known yet. */
export function secondsLeft(list: Item[]): number | null {
  const going = list.filter((item) => active(item))
  if (going.length === 0) {
    sample = null
    speed = 0
    return null
  }
  if (speed <= 0) return null
  const left = going.reduce((sum, item) => sum + Math.max(0, item.size - item.sent), 0)
  return Math.max(1, Math.round(left / speed))
}
