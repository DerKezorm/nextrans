/**
 * The changes to what lies in a drawer (TRANS-4): renaming an entry (a name taken at the same place is refused with
 * its sentence, EC-8, EC-11), moving entries into another folder of the same drawer (never into itself or below
 * itself, EC-5; a name taken there is numbered by the server, EC-9) and deleting them for good (AC-5). Each acts once
 * for a double click (EC-13).
 */
import { Folder, FolderOpen } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { bytes } from '../lib/format'
import { problemText } from '../lib/errors'
import { Button, ConfirmDialog, Dialog } from '../vendor/nexui'
import { drawersApi, type DrawerDetail, type EntryRow } from './api'
import { NameDialog } from './dialogs'
import { filesIn, sorted, withBelow, type Tree } from './entries'
import { refreshAfterChange } from './store'

export function RenameEntryDialog({ drawer, entry, onClose }: { drawer: DrawerDetail; entry: EntryRow; onClose: () => void }) {
  const { t } = useTranslation()
  return (
    <NameDialog
      title={t(entry.kind === 'folder' ? 'entries.rename.titleFolder' : 'entries.rename.titleFile')}
      label={t('entries.rename.name')}
      initial={entry.name}
      confirm={t('entries.rename.save')}
      onSave={async (name) => {
        await drawersApi.rename(drawer.id, entry.id, name)
        await refreshAfterChange(drawer.id)
      }}
      onClose={onClose}
      testId="rename-entry"
    />
  )
}

export function MoveDialog({ drawer, tree, ids, onDone, onClose }: { drawer: DrawerDetail; tree: Tree; ids: number[]; onDone: () => void; onClose: () => void }) {
  const { t } = useTranslation()
  const [target, setTarget] = useState<number | null | undefined>(undefined)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  // A folder cannot go into itself or into one of its own folders (EC-5).
  const closed = useMemo(() => withBelow(tree, ids), [tree, ids])
  const parents = useMemo(() => new Set(ids.map((id) => tree.byId.get(id)?.parent_id ?? null)), [tree, ids])
  const rows = useMemo(() => {
    const found: { folder: EntryRow; depth: number }[] = []
    const walk = (parent: number | null, depth: number) => {
      for (const folder of sorted((tree.children.get(parent) ?? []).filter((entry) => entry.kind === 'folder'), 'name', tree)) {
        if (closed.has(folder.id)) continue
        found.push({ folder, depth })
        walk(folder.id, depth + 1)
      }
    }
    walk(null, 1)
    return found
  }, [tree, closed])
  // Where everything already is, there is nothing to move to.
  const nothing = target === undefined || (parents.size === 1 && parents.has(target))
  const move = async () => {
    if (busy || nothing) return
    setBusy(true)
    setProblem('')
    try {
      await drawersApi.move(drawer.id, ids, target ?? null)
      await refreshAfterChange(drawer.id)
      onDone()
      onClose()
    } catch (error) {
      setProblem(problemText(error))
      setBusy(false)
    }
  }
  const choice = (key: string, label: string, value: number | null, depth: number) => (
    <li key={key}>
      <button
        type="button"
        role="radio"
        aria-checked={target === value}
        className={
          'flex w-full min-w-0 items-center gap-2 rounded-[8px] py-1.5 pr-2 text-left text-sm ' +
          (target === value ? 'bg-accent-wash text-mist-100' : 'text-mist-300 hover:bg-ink-800')
        }
        style={{ paddingLeft: `${0.5 + depth * 1.1}rem` }}
        onClick={() => setTarget(value)}
        title={label}
        data-testid="move-target"
        data-value={value ?? 'top'}
      >
        {value === null ? <FolderOpen className="h-4 w-4 shrink-0 text-accent-400" aria-hidden /> : <Folder className="h-4 w-4 shrink-0 text-mist-400" aria-hidden />}
        <span className="min-w-0 truncate">{label}</span>
      </button>
    </li>
  )
  return (
    <Dialog title={t('entries.move.title', { count: ids.length })} onClose={onClose} closeLabel={t('common.close')} testId="move-entries">
      <div className="flex flex-col gap-4">
        <ul className="nn-scroll m-0 flex max-h-[50vh] list-none flex-col gap-0.5 overflow-y-auto p-0" role="radiogroup" aria-label={t('entries.move.where')}>
          {choice('top', drawer.name, null, 0)}
          {rows.map(({ folder, depth }) => choice(String(folder.id), folder.name, folder.id, depth))}
        </ul>
        {problem && (
          <p className="m-0 text-sm text-bad-500" role="alert">
            {problem}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button kind="secondary" icon="X" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button kind="primary" icon="Check" busy={busy} disabled={nothing} onClick={() => void move()} testId="move-entries-save">
            {t('entries.move.save')}
          </Button>
        </div>
      </div>
    </Dialog>
  )
}

export function DeleteEntriesDialog({ drawer, tree, ids, onDone, onClose }: { drawer: DrawerDetail; tree: Tree; ids: number[]; onDone: () => void; onClose: () => void }) {
  const { t, i18n } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const one = ids.length === 1 ? tree.byId.get(ids[0]) : undefined
  const held = filesIn(tree, ids)
  const remove = async () => {
    if (busy) return
    setBusy(true)
    setProblem('')
    try {
      await drawersApi.removeEntries(drawer.id, ids)
      await refreshAfterChange(drawer.id)
      onDone()
      onClose()
    } catch (error) {
      setProblem(problemText(error))
      setBusy(false)
    }
  }
  const title = one ? t('entries.remove.titleOne', { name: one.name }) : t('entries.remove.title', { count: ids.length })
  const folders = ids.some((id) => tree.byId.get(id)?.kind === 'folder')
  const text = folders
    ? t('entries.remove.textFolders', { count: held.files, size: bytes(held.bytes, i18n.language) })
    : t('entries.remove.text')
  return (
    <ConfirmDialog
      title={title}
      text={text}
      confirm={{ label: t('entries.remove.confirm'), kind: 'danger', icon: 'Trash2' }}
      cancel={t('common.cancel')}
      closeLabel={t('common.close')}
      onConfirm={() => void remove()}
      onCancel={onClose}
      busy={busy}
      error={problem || undefined}
      testId="delete-entries"
    />
  )
}
