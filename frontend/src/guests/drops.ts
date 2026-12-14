/**
 * What a guest drops into a mailbox (TRANS-11 AC-2, AC-4, AC-11, AC-14, EC-1, EC-6, EC-8, EC-11, EC-18, EC-23), per
 * file over tus as in TRANS-3 (`uploads/manager.ts`), three files at a time, to `/api/b/<token>/uploads` with the
 * browser's key in a header.
 *
 * - Before a byte goes, a file over the largest file is refused with the limit named, one that no longer fits into what
 *   is left of the mailbox stays in the list with "passt nicht mehr hinein"; the server checks both again, also for
 *   two guests at the same moment.
 * - A folder makes its folders first (empty ones too) at the top of the drawer, then its files go into them.
 * - A broken connection, a server restarting or a phone's page in the background is "unterbrochen, geht weiter": the
 *   file goes on where it was. A mailbox closed or run out ends everything still on its way, with the reason.
 * - Closing the window while something is on its way: the browser asks first; closed anyway, the server is told to drop
 *   what is unfinished.
 */
import { useSyncExternalStore } from 'react'
import * as tus from 'tus-js-client'

import { ApiError, tabId } from '../api/client'
import i18n from '../i18n'
import { bytes } from '../lib/format'
import { errorText } from '../lib/errors'
import { filesOf, type Tree } from '../uploads/tree'
import { dropApi, dropUploadsUrl, GUEST_HEADER } from './api'

export type DropState = 'waiting' | 'running' | 'paused' | 'done' | 'noFit' | 'refused' | 'failed'

/** A row of "VON DIR ABGELEGT" while it is on its way, or after it ended without arriving. */
export type DropItem = {
  id: string
  kind: 'file' | 'folder'
  name: string
  size: number
  files: number
  arrived: number
  sent: number
  state: DropState
  /** Why it was refused or ended, in the page's language. */
  reason?: string
  /** The entry it became (a file), or the folder made for it: the server's row of the list once it is there. */
  entryId?: number
}

/** The mailbox the page shows, and what the page wants to hear of. */
export type Box = {
  token: string
  key: string
  /** What the guest wrote into "Dein Name (freiwillig)", read when a file starts. */
  guestName: () => string
  free: number
  largestFile: number
  /** Something arrived, or room changed: the page asks the server again. */
  onChanged: () => void
  /** A file did not fit: "Der Briefkasten ist voll". */
  onFull: (name: string, size: number) => void
  /** The mailbox no longer takes anything (closed, run out, a password now): the code the server gave. */
  onEnded: (code: string) => void
}

export type DropUpload = { url: string | null; start: () => void; abort: (terminate?: boolean) => Promise<void> }
export type DropUploadMaker = (file: File, options: tus.UploadOptions) => DropUpload

let makeUpload: DropUploadMaker = (file, options) => new tus.Upload(file, options)

/** For tests: how an upload is made. */
export function setDropUploadMaker(maker: DropUploadMaker): void {
  makeUpload = maker
}

const CHUNK = 32 * 1024 * 1024
const PARALLEL = 3
const AGAIN_MS = [1000, 3000, 5000, 10000, 20000, 30000]
/** Codes that end the mailbox for this page: nothing else can go either. */
const ENDING = ['guest_gone', 'guest_expired', 'guest_visit', 'guest_password', 'not_found']

type Job = {
  itemId: string
  folderId: number | null
  file: File
  upload: DropUpload | null
  state: 'waiting' | 'running' | 'paused' | 'done' | 'failed'
  sent: number
  tries: number
  timer: number | null
}

let box: Box | null = null
let items: DropItem[] = []
const jobs: Job[] = []
const listeners = new Set<() => void>()
let serial = 0

/** The page tells what it knows of its mailbox, again after every answer of the server. */
export function setBox(next: Box): void {
  box = next
}

function tell(): void {
  for (const listener of [...listeners]) listener()
}

let pending: number | null = null
/** Progress comes many times a second, for hundreds of files (EC-18): the page hears of it four times a second. */
function tellSoon(): void {
  if (pending !== null) return
  pending = window.setTimeout(() => {
    pending = null
    tell()
  }, 250)
}

function update(id: string, change: Partial<DropItem>): void {
  items = items.map((item) => (item.id === id ? { ...item, ...change } : item))
}

function itemOf(id: string): DropItem | undefined {
  return items.find((item) => item.id === id)
}

function settle(itemId: string): void {
  const item = itemOf(itemId)
  if (!item || item.state === 'refused' || item.state === 'failed' || item.state === 'noFit') return
  const own = jobs.filter((job) => job.itemId === itemId)
  const sent = own.reduce((sum, job) => sum + job.sent, 0)
  const arrived = own.filter((job) => job.state === 'done').length
  let state: DropState = own.length === 0 ? item.state : 'waiting'
  if (own.length > 0 && arrived === own.length) state = 'done'
  else if (own.some((job) => job.state === 'running')) state = 'running'
  else if (own.some((job) => job.state === 'paused')) state = 'paused'
  update(itemId, { sent, arrived, state })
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
  const here = box
  if (!here) return
  job.state = 'running'
  if (!job.upload) {
    const metadata: Record<string, string> = { name: job.file.name, guest: here.guestName() }
    if (job.folderId !== null) metadata.folder = String(job.folderId)
    job.upload = makeUpload(job.file, {
      endpoint: dropUploadsUrl(here.token),
      chunkSize: CHUNK,
      metadata,
      // Every change names its tab (`GuardMiddleware`), the guest's browser its key.
      headers: { [GUEST_HEADER]: here.key, 'X-Nextrans-Client': tabId() },
      retryDelays: null,
      storeFingerprintForResuming: false,
      removeFingerprintOnSuccess: true,
      onProgress: (sent) => {
        job.sent = sent
        job.tries = 0
        settle(job.itemId)
        tellSoon()
      },
      onSuccess: (payload) => {
        job.state = 'done'
        job.sent = job.file.size
        const item = itemOf(job.itemId)
        const entry = Number(payload?.lastResponse?.getHeader('Nextrans-Entry') ?? '')
        if (item?.kind === 'file' && entry > 0) update(job.itemId, { entryId: entry })
        settle(job.itemId)
        if (itemOf(job.itemId)?.state === 'done') box?.onChanged()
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

function stop(job: Job): void {
  if (job.timer !== null) window.clearTimeout(job.timer)
  job.timer = null
  if (job.state === 'running') void job.upload?.abort(false).catch(() => undefined)
  job.state = 'failed'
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
  job.state = 'failed'
  const item = itemOf(job.itemId)
  if (code === 'mailbox_full') {
    // The rest of a folder that no longer fits stays out too; what arrived stays.
    for (const other of jobs) if (other.itemId === job.itemId && other !== job && other.state !== 'done') stop(other)
    update(job.itemId, { state: 'noFit', reason: undefined })
    box?.onFull(item?.name ?? job.file.name, item?.size ?? job.file.size)
    box?.onChanged()
  } else if (ENDING.includes(code)) {
    for (const other of jobs) if (other.state !== 'done' && other.state !== 'failed') stop(other)
    for (const one of items) if (one.state === 'waiting' || one.state === 'running' || one.state === 'paused') update(one.id, { state: 'failed', reason: errorText(code) })
    box?.onEnded(code)
  } else {
    for (const other of jobs) if (other.itemId === job.itemId && other !== job && other.state !== 'done') stop(other)
    update(job.itemId, { state: 'failed', reason: reasonOf(code, values) })
    box?.onChanged()
  }
  tell()
  pump()
}

function reasonOf(code: string, values: Record<string, unknown>): string {
  if (code === 'file_too_large' && typeof values.maximum === 'number') return i18n.t('uploads.tooLarge', { size: bytes(values.maximum, i18n.language) })
  return errorText(code, values)
}

function goOn(job: Job): void {
  if (job.timer !== null) window.clearTimeout(job.timer)
  job.timer = null
  if (job.state !== 'paused') return
  if (jobs.filter((other) => other.state === 'running').length >= PARALLEL) {
    job.state = 'waiting'
    settle(job.itemId)
    tell()
    return
  }
  start(job)
}

function goOnAll(): void {
  for (const job of jobs) if (job.state === 'paused') goOn(job)
}

function newId(): string {
  serial += 1
  return `drop-${serial}`
}

/** Bytes on their way the server may not have counted yet: what is not yet created there. */
function reserved(): number {
  return jobs.filter((job) => (job.state === 'waiting' || job.state === 'paused' || job.state === 'running') && !job.upload?.url).reduce((sum, job) => sum + job.file.size, 0)
}

/** Loose files and whole folders into the mailbox, at the top of the drawer (AC-14). */
export async function dropIn(files: File[], trees: Tree[]): Promise<void> {
  const here = box
  if (!here) return
  watch()
  let room = here.free - reserved()
  const tooLarge = (size: number) => size > here.largestFile
  const refusedText = i18n.t('uploads.tooLarge', { size: bytes(here.largestFile, i18n.language) })
  const added: Job[] = []
  let full: { name: string; size: number } | null = null
  for (const file of files) {
    const id = newId()
    let state: DropState = 'waiting'
    if (tooLarge(file.size)) state = 'refused'
    else if (file.size > room) state = 'noFit'
    items = [...items, { id, kind: 'file', name: file.name, size: file.size, files: 1, arrived: 0, sent: 0, state, reason: state === 'refused' ? refusedText : undefined }]
    if (state === 'noFit') full = full ?? { name: file.name, size: file.size }
    if (state !== 'waiting') continue
    room -= file.size
    added.push({ itemId: id, folderId: null, file, upload: null, state: 'waiting', sent: 0, tries: 0, timer: null })
  }
  jobs.push(...added)
  tell()
  pump()
  for (const tree of trees) {
    const all = filesOf(tree)
    const size = all.reduce((sum, file) => sum + file.size, 0)
    const id = newId()
    const large = all.find((file) => tooLarge(file.size))
    const state: DropState = large ? 'refused' : size > room ? 'noFit' : 'waiting'
    items = [...items, { id, kind: 'folder', name: tree.name, size, files: all.length, arrived: 0, sent: 0, state, reason: large ? `${large.name}: ${refusedText}` : undefined }]
    tell()
    if (state === 'noFit') full = full ?? { name: tree.name, size }
    if (state !== 'waiting') continue
    room -= size
    const folderJobs: Job[] = []
    try {
      const top = await makeFolders(here, tree, null, (file, folderId) => folderJobs.push({ itemId: id, folderId, file, upload: null, state: 'waiting', sent: 0, tries: 0, timer: null }))
      update(id, { entryId: top })
    } catch (error) {
      const code = error instanceof ApiError ? error.code : 'internal_error'
      update(id, { state: 'failed', reason: error instanceof ApiError ? reasonOf(error.code, error.values) : errorText('internal_error') })
      if (ENDING.includes(code)) here.onEnded(code)
      tell()
      continue
    }
    jobs.push(...folderJobs)
    settle(id)
    if (folderJobs.length === 0) {
      update(id, { state: 'done' })
      here.onChanged()
    }
    tell()
    pump()
  }
  if (full) here.onFull(full.name, full.size)
}

/** The folder and every folder below it, parents first; answers the top folder's id. */
async function makeFolders(here: Box, tree: Tree, parentId: number | null, add: (file: File, folderId: number) => void): Promise<number> {
  const made = await dropApi.folder(here.token, here.key, parentId, tree.name, here.guestName())
  for (const file of tree.files) add(file, made.id)
  for (const folder of tree.folders) await makeFolders(here, folder, made.id, add)
  return made.id
}

/** What arrived and is in the server's list now is the server's row from here on: removed by the guest or deleted by
 * the owner, it must not come back from the page's own memory (AC-8, EC-20). */
export function settleArrived(shown: Set<number>): void {
  const kept = items.filter((item) => !(item.state === 'done' && item.entryId !== undefined && shown.has(item.entryId)))
  if (kept.length === items.length) return
  items = kept
  const left = jobs.filter((job) => itemOf(job.itemId) !== undefined)
  jobs.length = 0
  jobs.push(...left)
  tell()
}

export function active(item: DropItem): boolean {
  return item.state === 'waiting' || item.state === 'running' || item.state === 'paused'
}

let watching = false

/** The browser's own warning before closing with something on its way, the goodbye to the server after (EC-6); the
 * connection back and the page in front again go on at once (EC-23). */
function watch(): void {
  if (watching) return
  watching = true
  window.addEventListener('beforeunload', (event) => {
    if (!jobs.some((job) => job.state !== 'done' && job.state !== 'failed')) return
    event.preventDefault()
    event.returnValue = ''
  })
  window.addEventListener('pagehide', (event) => {
    if (event.persisted || !box) return
    for (const job of jobs) {
      if (job.state === 'done' || job.state === 'failed' || !job.upload?.url) continue
      void fetch(job.upload.url, { method: 'DELETE', keepalive: true, headers: { 'Tus-Resumable': '1.0.0', [GUEST_HEADER]: box.key, 'X-Nextrans-Client': tabId() } }).catch(() => undefined)
    }
  })
  window.addEventListener('online', goOnAll)
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') goOnAll()
  })
}

const readItems = () => items

export function useDrops(): DropItem[] {
  return useSyncExternalStore((listener) => {
    listeners.add(listener)
    return () => listeners.delete(listener)
  }, readItems)
}

/** For tests: everything forgotten. */
export function forgetDrops(): void {
  for (const job of jobs) if (job.timer !== null) window.clearTimeout(job.timer)
  jobs.length = 0
  items = []
  box = null
  tell()
}
