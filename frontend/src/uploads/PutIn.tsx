/**
 * The ways in (TRANS-3 AC-1, AC-6, AC-7, AC-8, AC-9), only with a right to put in: the button "Ablegen" (on a
 * computer with "Dateien …", "Ordner …" and "Neuer Ordner …", on a phone large at the bottom straight to the
 * picker of photos, files and the camera), the drop area while files are dragged over the page, and "Neuer Ordner".
 */
import { Upload } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Menu } from '../components/Menu'
import { drawersApi, type DrawerDetail } from '../drawers/api'
import { NameDialog } from '../drawers/dialogs'
import { MenuItems } from '../drawers/DrawerHead'
import { refreshAfterChange } from '../drawers/store'
import { limitsLine, targetOf } from './limits'
import { putIn } from './manager'
import { carriesFiles, countDragged, fromDrop, treesFromPicker } from './tree'

/** The hidden pickers: files, or a folder with everything in it. */
function usePickers(drawer: DrawerDetail, folderId: number | null) {
  const files = useRef<HTMLInputElement>(null)
  const folder = useRef<HTMLInputElement>(null)
  useEffect(() => {
    // `webkitdirectory` is no attribute React knows.
    folder.current?.setAttribute('webkitdirectory', '')
  }, [])
  const inputs = (
    <>
      <input
        ref={files}
        type="file"
        multiple
        hidden
        data-testid="put-files-input"
        onChange={(event) => {
          const chosen = [...(event.target.files ?? [])]
          event.target.value = ''
          if (chosen.length) void putIn(targetOf(drawer, folderId), chosen, [])
        }}
      />
      <input
        ref={folder}
        type="file"
        multiple
        hidden
        data-testid="put-folder-input"
        onChange={(event) => {
          const chosen = [...(event.target.files ?? [])]
          event.target.value = ''
          if (chosen.length) void putIn(targetOf(drawer, folderId), [], treesFromPicker(chosen))
        }}
      />
    </>
  )
  return { inputs, pickFiles: () => files.current?.click(), pickFolder: () => folder.current?.click() }
}

/** "Neuer Ordner": a folder by hand, nothing uploaded (AC-7, EC-12). */
export function NewFolderDialog({ drawer, folderId, onClose }: { drawer: DrawerDetail; folderId: number | null; onClose: () => void }) {
  const { t } = useTranslation()
  return (
    <NameDialog
      title={t('uploads.newFolder.title')}
      label={t('drawers.dialog.name')}
      initial=""
      confirm={t('uploads.newFolder.create')}
      onSave={async (name) => {
        await drawersApi.newFolder(drawer.id, folderId, name)
        await refreshAfterChange(drawer.id)
      }}
      onClose={onClose}
      testId="new-folder"
    />
  )
}

/** "Ablegen" in the head (computer): a menu with files, a folder and a new folder. */
export function PutButton({ drawer, folderId }: { drawer: DrawerDetail; folderId: number | null }) {
  const { t } = useTranslation()
  const { inputs, pickFiles, pickFolder } = usePickers(drawer, folderId)
  const [anchor, setAnchor] = useState<HTMLElement | null>(null)
  const [naming, setNaming] = useState(false)
  return (
    <>
      <button
        type="button"
        className="nn-btn nn-btn-accent"
        aria-haspopup="menu"
        aria-expanded={anchor !== null}
        onClick={(event) => setAnchor(anchor ? null : event.currentTarget)}
        data-testid="put-in"
      >
        <Upload className="h-4 w-4" aria-hidden />
        {t('uploads.putIn')}
      </button>
      {inputs}
      {anchor && (
        <Menu anchor={anchor} onClose={() => setAnchor(null)} label={t('uploads.putIn')} testId="put-menu">
          <MenuItems
            close={() => setAnchor(null)}
            items={[
              { key: 'files', label: t('uploads.files'), run: pickFiles, testId: 'put-files' },
              { key: 'folder', label: t('uploads.folderPick'), run: pickFolder, testId: 'put-folder' },
              { key: 'new', label: t('uploads.newFolder.menu'), run: () => setNaming(true), line: true, testId: 'put-new-folder' },
            ]}
          />
        </Menu>
      )}
      {naming && <NewFolderDialog drawer={drawer} folderId={folderId} onClose={() => setNaming(false)} />}
    </>
  )
}

/** "Ablegen" at the bottom of a phone: straight to the picker, which offers photos, files and the camera. */
export function PutBar({ drawer, folderId }: { drawer: DrawerDetail; folderId: number | null }) {
  const { t } = useTranslation()
  const { inputs, pickFiles } = usePickers(drawer, folderId)
  return (
    <div className="sticky bottom-0 border-t border-ink-700 bg-ink-900 p-3" data-testid="put-bar">
      <button type="button" className="nn-btn nn-btn-accent h-auto w-full flex-col gap-0.5 py-2.5" onClick={pickFiles} data-testid="put-in-phone">
        <span className="inline-flex items-center gap-2 text-base">
          <Upload className="h-4 w-4" aria-hidden />
          {t('uploads.putIn')}
        </span>
        <span className="text-xs font-normal opacity-85">{t('uploads.phoneHint')}</span>
      </button>
      {inputs}
    </div>
  )
}

/** The page of a drawer with a right to put in: dragging files over it shows the drop area; letting go puts them in. */
export function DropZone({ drawer, folderId, children }: { drawer: DrawerDetail; folderId: number | null; children: ReactNode }) {
  const { t, i18n } = useTranslation()
  const [dragged, setDragged] = useState<{ files: number; folders: number } | null>(null)
  const depth = useRef(0)
  const what = (count: { files: number; folders: number }) => {
    const files = count.files ? t('uploads.drop.files', { count: count.files }) : ''
    const folders = count.folders ? t('uploads.drop.folders', { count: count.folders }) : ''
    return files && folders ? t('uploads.drop.both', { files, folders }) : files || folders
  }
  return (
    <div
      className="relative flex min-h-0 flex-1 flex-col"
      data-testid="drop-zone"
      onDragEnter={(event) => {
        if (!carriesFiles(event.dataTransfer)) return
        event.preventDefault()
        depth.current += 1
        setDragged(countDragged(event.dataTransfer))
      }}
      onDragOver={(event) => {
        if (!carriesFiles(event.dataTransfer)) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'copy'
      }}
      onDragLeave={() => {
        depth.current = Math.max(0, depth.current - 1)
        if (depth.current === 0) setDragged(null)
      }}
      onDrop={(event) => {
        if (!carriesFiles(event.dataTransfer)) return
        event.preventDefault()
        depth.current = 0
        setDragged(null)
        const transfer = event.dataTransfer
        void fromDrop(transfer).then(({ files, trees }) => putIn(targetOf(drawer, folderId), files, trees))
      }}
    >
      {children}
      {dragged && (
        <div className="pointer-events-none absolute inset-3 z-30 flex flex-col items-center justify-center gap-2 rounded-[16px] border-2 border-dashed border-accent-500 bg-accent-wash p-6 text-center" data-testid="drop-area">
          <Upload className="h-8 w-8 text-accent-400" aria-hidden />
          <p className="m-0 text-lg font-semibold text-mist-100">{t('uploads.drop.release')}</p>
          <p className="m-0 text-sm text-mist-300" data-testid="drop-what">
            {[what(dragged), t('uploads.drop.structure')].filter(Boolean).join(' · ')}
          </p>
          <p className="m-0 text-xs text-mist-400" data-testid="drop-limits">
            {limitsLine(drawer, t, i18n.language)}
          </p>
        </div>
      )}
    </div>
  )
}
