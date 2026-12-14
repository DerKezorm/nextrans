/**
 * What lies in a drawer or one of its folders (drawings I-Schublade, I-Ordner, I-Lesen, H-Schublade; TRANS-4):
 *
 * - On a computer a list with NAME, ABGELEGT (who and when, in the person's own time zone, EC-18), GRÖSSE (for a
 *   folder its files and bytes) and the columns later features add, or tiles; folders always first, newest first
 *   unless the person sorts by name or size (AC-1, AC-9, AC-12).
 * - In a folder the way back up ("Urlaub Kroatien › Fotos"), a line with its files, bytes and who put them in, and
 *   "Ordner als ZIP" (AC-2, AC-4).
 * - The search finds names in every folder of the drawer, with a hint when it finds nothing (AC-13, EC-17).
 * - Ticks on rows or tiles choose several: "Herunterladen (ZIP)" for everybody, "Verschieben …" and "Löschen" for
 *   owner and "Bearbeiten" (AC-10). Every file and folder has its "…" (AC-14).
 * - "Lesen" changes nothing and has a hint saying so (AC-6). A file whose file is missing stands grey and can only be
 *   deleted (EC-6); a file of a deleted account says so (EC-7).
 * - On a phone a plain list: name, size and briefly who put it in, "›" at folders (AC-16).
 *
 * Names are text, never markup (EC-12), and are cut with the full name on hover (EC-16). 2,000 entries are drawn a few
 * hundred at a time, so the first screen stands at once (EC-1).
 */
import { ChevronRight, Download, Ellipsis, Folder, LayoutGrid, List, X } from 'lucide-react'
import { memo, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'

import { Menu } from '../components/Menu'
import { problemText } from '../lib/errors'
import { bytes } from '../lib/format'
import { usePhone } from '../lib/phone'
import { SearchField, Segment } from '../vendor/nexui'
import { download, drawersApi, fileUrl, zipUrl, type DrawerDetail, type EntryRow, type Person } from './api'
import { MenuItems, type MenuItem } from './DrawerHead'
import { DeleteEntriesDialog, MoveDialog, RenameEntryDialog } from './EntryDialogs'
import { kindOf, pathOf, search, sorted, treeOf, type SortKey, type Tree } from './entries'
import { ENTRY_COLUMNS, ENTRY_MARKS, ENTRY_MENU, ENTRY_OPEN, ENTRY_TILE } from './slots'
import { useNow } from './store'
import { whenShort } from './time'
import { mailboxBy, mailboxName } from './who'

type View = 'list' | 'tiles'

const VIEW_KEY = 'nextrans.entries.view'
const SORT_KEY = 'nextrans.entries.sort'
/** Rows drawn at first and added per step after it: the first screen stands at once, the rest follows. */
const STEP = 300

function stored<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const found = window.localStorage.getItem(key) as T | null
    return found && allowed.includes(found) ? found : fallback
  } catch {
    return fallback
  }
}

function keep(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // Private mode: the choice lasts until the page closes.
  }
}

function gone(person: Person | null): boolean {
  return person === null || person.gone
}

/** "Anna und Ben", with a deleted account named as such. */
function peopleText(people: (Person | null)[], t: (key: string, values?: Record<string, unknown>) => string, lang: string): string {
  const names = people.map((person) => (person?.mailbox ? mailboxName(person.name, t) : gone(person) ? t('entries.goneAccount') : person!.name))
  return new Intl.ListFormat(lang, { type: 'conjunction' }).format(names)
}

type RowProps = {
  entry: EntryRow
  drawer: DrawerDetail
  tree: Tree
  chosen: boolean
  onChoose: (id: number, on: boolean) => void
  onMenu: (entry: EntryRow, anchor: HTMLElement) => void
  onOpen: (entry: EntryRow) => void
  now: number
  /** The folder it lies in, for a search across folders. */
  where?: string
}

export function KindMark({ entry, large = false }: { entry: EntryRow; large?: boolean }) {
  if (entry.kind === 'folder') return <Folder className={(large ? 'h-10 w-10' : 'h-5 w-5') + ' shrink-0 text-accent-400'} aria-hidden />
  const kind = kindOf(entry)
  return (
    <span
      className={
        'inline-flex shrink-0 items-center justify-center rounded-[6px] border border-ink-700 bg-ink-800 font-semibold text-mist-400 ' +
        (large ? 'h-12 w-12 text-xs' : 'h-6 w-9 text-[9px]')
      }
      aria-hidden
    >
      {kind}
    </span>
  )
}

function useSizeText(entry: EntryRow, tree: Tree): string {
  const { t, i18n } = useTranslation()
  if (entry.missing) return t('entries.missing')
  if (entry.kind === 'file') return bytes(entry.size, i18n.language)
  const stats = tree.stats.get(entry.id)
  return t('entries.folderSize', { count: stats?.files ?? 0, size: bytes(stats?.bytes ?? 0, i18n.language) })
}

function Marks({ entry, drawer }: { entry: EntryRow; drawer: DrawerDetail }) {
  return (
    <>
      {ENTRY_MARKS.map((part) => (
        <span key={part.key} className="shrink-0">
          {part.render(entry, drawer)}
        </span>
      ))}
    </>
  )
}

function MoreButton({ entry, onMenu }: { entry: EntryRow; onMenu: RowProps['onMenu'] }) {
  const { t } = useTranslation()
  return (
    <button
      type="button"
      className="rounded-full p-1.5 text-mist-400 hover:bg-ink-800 hover:text-mist-100"
      aria-label={t('entries.more', { name: entry.name })}
      aria-haspopup="menu"
      onClick={(event) => {
        event.stopPropagation()
        onMenu(entry, event.currentTarget)
      }}
      data-testid="entry-more"
    >
      <Ellipsis className="h-4 w-4" aria-hidden />
    </button>
  )
}

function Tick({ entry, chosen, onChoose }: { entry: EntryRow; chosen: boolean; onChoose: RowProps['onChoose'] }) {
  const { t } = useTranslation()
  return (
    <input
      type="checkbox"
      className="h-4 w-4 shrink-0 cursor-pointer accent-[var(--nexui-accent)]"
      checked={chosen}
      aria-label={t('entries.choose', { name: entry.name })}
      onClick={(event) => event.stopPropagation()}
      onChange={(event) => onChoose(entry.id, event.target.checked)}
      data-testid="entry-tick"
    />
  )
}

const ListRow = memo(function ListRow({ entry, drawer, tree, chosen, onChoose, onMenu, onOpen, now, where }: RowProps) {
  const { t, i18n } = useTranslation()
  const size = useSizeText(entry, tree)
  const who = entry.via_mailbox ? mailboxBy(entry.guest_name, t) : gone(entry.added_by) ? t('entries.goneAccount') : entry.added_by!.name
  const when = whenShort(new Date(entry.created_at), now, i18n.language, { today: t('entries.today'), yesterday: t('entries.yesterday') })
  const columns = ENTRY_COLUMNS.filter((column) => column.show(drawer))
  return (
    <tr
      className={'border-b border-ink-700/60 ' + (entry.missing ? 'opacity-55' : 'cursor-pointer hover:bg-ink-850') + (chosen ? ' bg-accent-wash' : '')}
      onClick={() => onOpen(entry)}
      data-testid="entry-row"
      data-kind={entry.kind}
      data-missing={entry.missing || undefined}
    >
      <td className="w-10 py-2.5 pl-4">
        <Tick entry={entry} chosen={chosen} onChoose={onChoose} />
      </td>
      <td className="max-w-0 py-2.5 pr-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <KindMark entry={entry} />
          <div className="flex min-w-0 flex-col">
            <span className={'truncate text-sm ' + (entry.missing ? 'text-mist-400' : 'text-mist-100')} title={entry.name} data-testid="entry-name">
              {entry.name}
            </span>
            {where !== undefined && (
              <span className="truncate text-xs text-mist-500" title={where} data-testid="entry-where">
                {where}
              </span>
            )}
          </div>
          <Marks entry={entry} drawer={drawer} />
        </div>
      </td>
      <td className="w-[26%] truncate py-2.5 pr-3 text-xs text-mist-400" title={`${who} · ${when}`} data-testid="entry-who">
        {who} · {when}
      </td>
      <td className="w-[18%] truncate py-2.5 pr-3 text-xs text-mist-400" data-testid="entry-size">
        {size}
      </td>
      {columns.map((column) => (
        <td key={column.key} className="w-[18%] truncate py-2.5 pr-3 text-xs text-mist-400">
          {column.render(entry, drawer)}
        </td>
      ))}
      <td className="w-12 py-1 pr-3 text-right">
        <MoreButton entry={entry} onMenu={onMenu} />
      </td>
    </tr>
  )
})

const Tile = memo(function Tile({ entry, drawer, tree, chosen, onChoose, onMenu, onOpen }: RowProps) {
  const size = useSizeText(entry, tree)
  return (
    <li
      className={
        'relative flex flex-col items-center gap-2 rounded-[12px] border p-3 pt-8 text-center ' +
        (chosen ? 'border-accent-500 bg-accent-wash' : 'border-ink-700 bg-ink-850') +
        (entry.missing ? ' opacity-55' : ' cursor-pointer hover:border-mist-500')
      }
      onClick={() => onOpen(entry)}
      data-testid="entry-tile"
      data-kind={entry.kind}
      data-missing={entry.missing || undefined}
    >
      <span className="absolute top-2 left-2">
        <Tick entry={entry} chosen={chosen} onChoose={onChoose} />
      </span>
      <span className="absolute top-1 right-1">
        <MoreButton entry={entry} onMenu={onMenu} />
      </span>
      <span className="flex h-16 w-full items-center justify-center">
        {entry.kind === 'file' && !entry.missing && ENTRY_TILE.render ? ENTRY_TILE.render(entry, drawer, <KindMark entry={entry} large />) : <KindMark entry={entry} large />}
      </span>
      <span className="w-full truncate text-sm text-mist-100" title={entry.name} data-testid="entry-name">
        {entry.name}
      </span>
      <span className="flex items-center gap-1.5 text-xs text-mist-400">
        <span data-testid="entry-size">{size}</span>
        <Marks entry={entry} drawer={drawer} />
      </span>
    </li>
  )
})

const PhoneRow = memo(function PhoneRow({ entry, drawer, tree, onMenu, onOpen, now, where }: RowProps) {
  const { t, i18n } = useTranslation()
  const size = useSizeText(entry, tree)
  let line = size
  if (entry.kind === 'file' && !entry.missing) {
    const who = entry.via_mailbox ? mailboxName(entry.guest_name, t) : gone(entry.added_by) ? t('entries.goneAccount') : entry.added_by!.name
    const day = whenShort(new Date(entry.created_at), now, i18n.language, { today: t('entries.today'), yesterday: t('entries.yesterday') }).replace(/ \d\d:\d\d$/, '')
    line = t('entries.phoneLine', { size, who, day })
  } else if (entry.kind === 'folder') {
    line = t('entries.files', { count: tree.stats.get(entry.id)?.files ?? 0 })
  }
  for (const column of ENTRY_COLUMNS) {
    const more = column.show(drawer) && !entry.missing ? column.phone?.(entry, drawer) : null
    if (more) line = `${line} · ${more}`
  }
  return (
    <li
      className={'flex min-w-0 items-center gap-3 border-b border-ink-700/60 px-4 py-3 ' + (entry.missing ? 'opacity-55' : '')}
      onClick={() => onOpen(entry)}
      data-testid="entry-row"
      data-kind={entry.kind}
      data-missing={entry.missing || undefined}
    >
      <KindMark entry={entry} />
      <div className="flex min-w-0 flex-1 flex-col">
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="truncate text-sm text-mist-100" title={entry.name} data-testid="entry-name">
            {entry.name}
          </span>
          <Marks entry={entry} drawer={drawer} />
        </span>
        <span className="truncate text-xs text-mist-400" data-testid="entry-line">
          {where !== undefined ? `${line} · ${where}` : line}
        </span>
      </div>
      {entry.kind === 'folder' ? <ChevronRight className="h-4 w-4 shrink-0 text-mist-500" aria-hidden data-testid="entry-into" /> : <MoreButton entry={entry} onMenu={onMenu} />}
    </li>
  )
})

/** Grows the number of drawn rows step by step until all are there; back to the first step when `reset` changes. */
function useGrowing(total: number, reset: string): number {
  const [state, setState] = useState({ reset, shown: STEP })
  const shown = state.reset === reset ? state.shown : STEP
  useEffect(() => {
    if (shown >= total) return
    const timer = window.setTimeout(() => setState({ reset, shown: shown + STEP }), 16)
    return () => window.clearTimeout(timer)
  }, [shown, total, reset])
  return Math.min(shown, total)
}

export function EntryList({ drawer, folderId, empty }: { drawer: DrawerDetail; folderId: number | null; empty?: ReactNode }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const phone = usePhone()
  const navigate = useNavigate()
  const now = useNow()
  const may = drawer.level !== 'read'
  const tree = useMemo(() => treeOf(drawer.entries), [drawer.entries])
  const [view, setView] = useState<View>(() => stored<View>(VIEW_KEY, ['list', 'tiles'], 'list'))
  const [sort, setSort] = useState<SortKey>(() => stored<SortKey>(SORT_KEY, ['date', 'name', 'size'], 'date'))
  const [query, setQuery] = useState('')
  const [chosen, setChosen] = useState<{ place: string; ids: Set<number> }>({ place: '', ids: new Set() })
  const [menu, setMenu] = useState<{ entry: EntryRow; anchor: HTMLElement } | null>(null)
  const [dialog, setDialog] = useState<{ kind: 'rename' | 'move' | 'delete'; ids: number[] } | null>(null)
  const [zipping, setZipping] = useState(false)
  const [problem, setProblem] = useState('')

  const folder = folderId === null ? null : (tree.byId.get(folderId) ?? null)
  const place = `${drawer.id}:${folderId ?? ''}:${query.trim()}`
  const picked = chosen.place === place ? chosen.ids : new Set<number>()
  const searching = query.trim() !== ''
  const rows = useMemo(() => {
    const base = searching ? search(drawer.entries, query) : (tree.children.get(folderId) ?? [])
    return sorted(base, sort, tree)
  }, [searching, drawer.entries, query, tree, folderId, sort])
  const shown = useGrowing(rows.length, place)

  if (folderId !== null && (!folder || folder.kind !== 'folder')) {
    return (
      <div className="flex flex-col items-center gap-3 p-8 text-center" data-testid="folder-gone">
        <p className="m-0 text-sm text-mist-300">{t('errors.folder_gone')}</p>
        <Link to={`/d/${drawer.id}`} className="text-sm text-accent-400 hover:underline">
          {t('entries.toDrawer', { name: drawer.name })}
        </Link>
      </div>
    )
  }

  const choose = (id: number, on: boolean) => {
    const next = new Set(picked)
    if (on) next.add(id)
    else next.delete(id)
    setChosen({ place, ids: next })
  }
  const clear = () => setChosen({ place, ids: new Set() })
  const open = (entry: EntryRow) => {
    if (entry.kind === 'folder') {
      setQuery('')
      navigate(`/d/${drawer.id}/f/${entry.id}`)
      return
    }
    if (entry.missing) return
    const files = rows.filter((row) => row.kind === 'file' && !row.missing)
    const where = searching ? '' : (folder?.name ?? drawer.name)
    ENTRY_OPEN.open?.({ entry, drawer, files, where })
  }
  const zipChosen = async () => {
    if (zipping) return
    setZipping(true)
    setProblem('')
    try {
      const { url } = await drawersApi.zipChoice(drawer.id, [...picked])
      download(url)
    } catch (error) {
      setProblem(problemText(error))
    } finally {
      setZipping(false)
    }
  }

  const itemsOf = (entry: EntryRow): MenuItem[] => {
    const slot = (placeOf: 'first' | 'after-download') =>
      ENTRY_MENU.filter((item) => item.place === placeOf && item.show(entry, drawer)).map((item) => ({ key: item.key, label: item.label(), run: () => item.run(entry, drawer, { open: () => open(entry) }) }))
    const items: MenuItem[] = []
    if (!entry.missing) {
      items.push(...slot('first'))
      items.push({
        key: 'download',
        label: t(entry.kind === 'folder' ? 'entries.menu.downloadZip' : 'entries.menu.download'),
        run: () => download(entry.kind === 'folder' ? zipUrl(drawer.id, entry.id) : fileUrl(entry.id)),
        testId: 'entry-download',
      })
      items.push(...slot('after-download'))
    }
    if (may) {
      if (!entry.missing) {
        items.push({ key: 'rename', label: t('entries.menu.rename'), run: () => setDialog({ kind: 'rename', ids: [entry.id] }), line: items.length > 0, testId: 'entry-rename' })
        items.push({ key: 'move', label: t('entries.menu.move'), run: () => setDialog({ kind: 'move', ids: [entry.id] }), testId: 'entry-move' })
      }
      items.push({ key: 'delete', label: t('entries.menu.delete'), run: () => setDialog({ kind: 'delete', ids: [entry.id] }), danger: true, line: true, testId: 'entry-delete' })
    }
    return items
  }

  const path = pathOf(tree, folderId)
  const stats = folder ? tree.stats.get(folder.id) : undefined
  const visible = rows.slice(0, shown)
  const rowProps = (entry: EntryRow): RowProps => ({
    entry,
    drawer,
    tree,
    chosen: picked.has(entry.id),
    onChoose: choose,
    onMenu: (row, anchor) => setMenu({ entry: row, anchor }),
    onOpen: open,
    now,
    where: searching ? [drawer.name, ...pathOf(tree, entry.parent_id).map((step) => step.name)].join(' › ') : undefined,
  })
  const columns = ENTRY_COLUMNS.filter((column) => column.show(drawer))

  let body: ReactNode
  if (rows.length === 0) {
    body = searching ? (
      <p className="m-0 px-6 py-10 text-center text-sm text-mist-400" data-testid="search-empty">
        {t('entries.searchEmpty', { query: query.trim() })}
      </p>
    ) : (
      <div className="flex flex-col items-center gap-1.5 px-6 py-12 text-center" data-testid="entries-empty">
        <p className="m-0 text-base font-semibold text-mist-100">{t(folder ? 'entries.emptyFolder' : 'entries.empty')}</p>
        {may && empty}
      </div>
    )
  } else if (phone) {
    body = (
      <ul className="m-0 list-none p-0" data-testid="entry-list">
        {visible.map((entry) => (
          <PhoneRow key={entry.id} {...rowProps(entry)} />
        ))}
      </ul>
    )
  } else if (view === 'tiles') {
    body = (
      <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-3 p-4 md:px-6" data-testid="entry-tiles">
        {visible.map((entry) => (
          <Tile key={entry.id} {...rowProps(entry)} />
        ))}
      </ul>
    )
  } else {
    const all = rows.length > 0 && rows.every((entry) => picked.has(entry.id))
    body = (
      <table className="w-full table-fixed border-collapse" data-testid="entry-list">
        <thead>
          <tr className="border-b border-ink-700 text-left text-[11px] font-semibold tracking-wider text-mist-500 uppercase">
            <th className="w-10 py-2 pl-4 font-semibold">
              <input
                type="checkbox"
                className="h-4 w-4 cursor-pointer accent-[var(--nexui-accent)]"
                checked={all}
                aria-label={t('entries.chooseAll')}
                onChange={(event) => setChosen({ place, ids: event.target.checked ? new Set(rows.map((entry) => entry.id)) : new Set() })}
                data-testid="entry-tick-all"
              />
            </th>
            <th className="py-2 pr-3 font-semibold">{t('entries.columns.name')}</th>
            <th className="w-[26%] py-2 pr-3 font-semibold">{t('entries.columns.added')}</th>
            <th className="w-[18%] py-2 pr-3 font-semibold">{t('entries.columns.size')}</th>
            {columns.map((column) => (
              <th key={column.key} className="w-[18%] py-2 pr-3 font-semibold">
                {column.heading()}
              </th>
            ))}
            <th className="w-12 py-2 pr-3">
              <span className="sr-only">{t('entries.columns.more')}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {visible.map((entry) => (
            <ListRow key={entry.id} {...rowProps(entry)} />
          ))}
        </tbody>
      </table>
    )
  }

  const count = picked.size
  const pickedIds = [...picked]
  return (
    <section className="flex min-h-0 flex-col" aria-label={t('entries.label')} data-testid="entries">
      {folder && (
        <div className="flex flex-col gap-1.5 border-b border-ink-700 px-4 py-3 md:px-6" data-testid="folder-head">
          <nav className="flex min-w-0 flex-wrap items-center gap-1 text-sm" aria-label={t('entries.path')} data-testid="folder-path">
            <Link to={`/d/${drawer.id}`} className="max-w-[16rem] truncate text-accent-400 hover:underline" title={drawer.name}>
              {drawer.name}
            </Link>
            {path.map((step, index) => (
              <span key={step.id} className="inline-flex min-w-0 items-center gap-1">
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-mist-500" aria-hidden />
                {index === path.length - 1 ? (
                  <span className="max-w-[16rem] truncate font-semibold text-mist-100" title={step.name} aria-current="page">
                    {step.name}
                  </span>
                ) : (
                  <Link to={`/d/${drawer.id}/f/${step.id}`} className="max-w-[16rem] truncate text-accent-400 hover:underline" title={step.name}>
                    {step.name}
                  </Link>
                )}
              </span>
            ))}
          </nav>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <span className="min-w-0 flex-1 truncate text-xs text-mist-400" data-testid="folder-line">
              {stats && stats.people.length > 0
                ? t('entries.folderLineBy', { count: stats.files, size: bytes(stats.bytes, lang), people: peopleText(stats.people, t, lang) })
                : t('entries.folderLine', { count: stats?.files ?? 0, size: bytes(stats?.bytes ?? 0, lang) })}
            </span>
            {!phone && (
              <button type="button" className="nn-btn nn-btn-ghost h-8" disabled={(stats?.files ?? 0) === 0} onClick={() => download(zipUrl(drawer.id, folder.id))} data-testid="folder-zip">
                <Download className="h-4 w-4" aria-hidden />
                {t('entries.folderZip')}
              </button>
            )}
          </div>
        </div>
      )}
      {drawer.level === 'read' && (
        <p className="m-0 border-b border-ink-700 px-4 py-2.5 text-xs text-mist-400 md:px-6" data-testid="read-hint">
          {t('entries.readHint')}
        </p>
      )}
      {(drawer.entries.length > 0 || searching) && (
        <div className="flex flex-wrap items-center gap-2 px-4 pt-3 pb-2 md:px-6" data-testid="entries-tools">
          <div className="min-w-[12rem] flex-1">
            <SearchField value={query} onValue={setQuery} label={t('entries.search')} size="sm" testId="entries-search" />
          </div>
          <label className="inline-flex items-center gap-1.5 text-xs text-mist-400">
            <span>{t('entries.sort.label')}</span>
            <select
              className="nn-field h-8 w-auto px-2 py-0 text-xs"
              value={sort}
              onChange={(event) => {
                const value = event.target.value as SortKey
                setSort(value)
                keep(SORT_KEY, value)
              }}
              data-testid="entries-sort"
            >
              <option value="date">{t('entries.sort.date')}</option>
              <option value="name">{t('entries.sort.name')}</option>
              <option value="size">{t('entries.sort.size')}</option>
            </select>
          </label>
          {!phone && (
            <Segment<View>
              label={t('entries.view.label')}
              hideLabel
              value={view}
              onChange={(value) => {
                setView(value)
                keep(VIEW_KEY, value)
              }}
              options={[
                { value: 'list', label: t('entries.view.list'), icon: List, testId: 'view-list' },
                { value: 'tiles', label: t('entries.view.tiles'), icon: LayoutGrid, testId: 'view-tiles' },
              ]}
              testId="entries-view"
            />
          )}
        </div>
      )}
      {count > 0 && (
        <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-y border-accent-500/40 bg-ink-900 px-4 py-2 md:px-6" data-testid="choice-bar">
          <span className="text-sm font-semibold text-mist-100" data-testid="choice-count">
            {t('entries.chosen', { count })}
          </span>
          <span className="flex-1" />
          <button type="button" className="nn-btn nn-btn-ghost h-8" onClick={() => void zipChosen()} disabled={zipping} aria-busy={zipping || undefined} data-testid="choice-zip">
            <Download className="h-4 w-4" aria-hidden />
            {t('entries.choiceZip')}
          </button>
          {may && (
            <>
              <button type="button" className="nn-btn nn-btn-ghost h-8" onClick={() => setDialog({ kind: 'move', ids: pickedIds })} data-testid="choice-move">
                {t('entries.menu.move')}
              </button>
              <button type="button" className="nn-btn nn-btn-ghost h-8 text-bad-500" onClick={() => setDialog({ kind: 'delete', ids: pickedIds })} data-testid="choice-delete">
                {t('entries.menu.delete')}
              </button>
            </>
          )}
          <button type="button" className="rounded-full p-1.5 text-mist-400 hover:bg-ink-800" aria-label={t('entries.chooseNone')} onClick={clear} data-testid="choice-clear">
            <X className="h-4 w-4" aria-hidden />
          </button>
        </div>
      )}
      {problem && (
        <p className="m-0 px-4 py-2 text-sm text-bad-500 md:px-6" role="alert">
          {problem}
        </p>
      )}
      {body}
      {menu && (
        <Menu anchor={menu.anchor} onClose={() => setMenu(null)} label={t('entries.more', { name: menu.entry.name })} testId="entry-menu">
          <MenuItems items={itemsOf(menu.entry)} close={() => setMenu(null)} />
        </Menu>
      )}
      {dialog?.kind === 'rename' && tree.byId.get(dialog.ids[0]) && <RenameEntryDialog drawer={drawer} entry={tree.byId.get(dialog.ids[0])!} onClose={() => setDialog(null)} />}
      {dialog?.kind === 'move' && <MoveDialog drawer={drawer} tree={tree} ids={dialog.ids} onDone={clear} onClose={() => setDialog(null)} />}
      {dialog?.kind === 'delete' && <DeleteEntriesDialog drawer={drawer} tree={tree} ids={dialog.ids} onDone={clear} onClose={() => setDialog(null)} />}
    </section>
  )
}
