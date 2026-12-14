/**
 * What lies in a drawer, worked out from its flat list of entries (TRANS-4): what stands in a folder, how many files
 * and bytes a folder holds and who put them in, the way up to the drawer, the order the person chose, the search
 * across all folders, and the folders something may move into (never into itself or below itself, EC-5).
 */
import type { EntryRow, Person } from './api'
import { mailboxPerson } from './who'

export type SortKey = 'date' | 'name' | 'size'

export type Tree = {
  byId: Map<number, EntryRow>
  children: Map<number | null, EntryRow[]>
  /** Per folder: its files at any depth, their bytes (files that are there), and who put them in. */
  stats: Map<number, { files: number; bytes: number; people: (Person | null)[] }>
}

export function treeOf(entries: EntryRow[]): Tree {
  const byId = new Map<number, EntryRow>()
  const children = new Map<number | null, EntryRow[]>()
  for (const entry of entries) {
    byId.set(entry.id, entry)
    const list = children.get(entry.parent_id)
    if (list) list.push(entry)
    else children.set(entry.parent_id, [entry])
  }
  const stats: Tree['stats'] = new Map()
  const count = (folder: EntryRow): { files: number; bytes: number; people: (Person | null)[] } => {
    const known = stats.get(folder.id)
    if (known) return known
    const found = { files: 0, bytes: 0, people: [] as (Person | null)[] }
    const seen = new Set<number | string>()
    const add = (person: Person | null) => {
      const key = person ? (person.mailbox ? `mailbox:${person.name}` : person.id) : 'gone'
      if (seen.has(key)) return
      seen.add(key)
      found.people.push(person)
    }
    for (const child of children.get(folder.id) ?? []) {
      if (child.kind === 'folder') {
        const inner = count(child)
        found.files += inner.files
        found.bytes += inner.bytes
        inner.people.forEach(add)
      } else {
        found.files += 1
        if (!child.missing) found.bytes += child.size
        add(child.via_mailbox ? mailboxPerson(child.guest_name) : child.added_by)
      }
    }
    stats.set(folder.id, found)
    return found
  }
  for (const entry of entries) if (entry.kind === 'folder') count(entry)
  return { byId, children, stats }
}

/** The folders from the top down to `folderId`, the folder itself last. */
export function pathOf(tree: Tree, folderId: number | null): EntryRow[] {
  const path: EntryRow[] = []
  let current = folderId === null ? undefined : tree.byId.get(folderId)
  const seen = new Set<number>()
  while (current && !seen.has(current.id)) {
    seen.add(current.id)
    path.unshift(current)
    current = current.parent_id === null ? undefined : tree.byId.get(current.parent_id)
  }
  return path
}

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/** Folders first, always; then newest first ("date", the default), by name A to Z, or largest first. */
export function sorted(rows: EntryRow[], key: SortKey, tree: Tree): EntryRow[] {
  const sizeOf = (entry: EntryRow) => (entry.kind === 'folder' ? (tree.stats.get(entry.id)?.bytes ?? 0) : entry.size)
  const by = (a: EntryRow, b: EntryRow): number => {
    if (key === 'name') return collator.compare(a.name, b.name)
    if (key === 'size') return sizeOf(b) - sizeOf(a) || collator.compare(a.name, b.name)
    return b.created_at.localeCompare(a.created_at) || b.id - a.id
  }
  return [...rows].sort((a, b) => (a.kind === b.kind ? by(a, b) : a.kind === 'folder' ? -1 : 1))
}

/** Every entry of the drawer whose name holds `query`, in any folder (TRANS-4 AC-13). */
export function search(entries: EntryRow[], query: string): EntryRow[] {
  const words = query.trim().toLocaleLowerCase()
  if (!words) return []
  return entries.filter((entry) => entry.name.toLocaleLowerCase().includes(words))
}

/** The entries below the given ones, at any depth, with them. */
export function withBelow(tree: Tree, ids: number[]): Set<number> {
  const found = new Set<number>()
  const walk = (id: number) => {
    if (found.has(id)) return
    found.add(id)
    for (const child of tree.children.get(id) ?? []) walk(child.id)
  }
  ids.forEach(walk)
  return found
}

/** How many files the chosen entries hold, folders counted with everything in them, and their bytes. */
export function filesIn(tree: Tree, ids: number[]): { files: number; bytes: number } {
  let files = 0
  let bytes = 0
  for (const id of withBelow(tree, ids)) {
    const entry = tree.byId.get(id)
    if (!entry || entry.kind !== 'file') continue
    files += 1
    if (!entry.missing) bytes += entry.size
  }
  return { files, bytes }
}

/** "MOV", "PDF": the short kind of a file from its ending, for the badge beside its name. */
export function kindOf(entry: EntryRow): string {
  const dot = entry.name.lastIndexOf('.')
  if (dot <= 0 || dot === entry.name.length - 1) return ''
  return entry.name.slice(dot + 1, dot + 5).toUpperCase()
}
