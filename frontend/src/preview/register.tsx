/**
 * TRANS-5 docks onto the drawer's page and the shell, once, before the first render (`main.tsx`): a click on a file
 * and "Vorschau" in its menu open the preview, tiles of pictures show a small picture, the viewer stands over every
 * page. Signing out closes it.
 */
import { ENTRY_MENU, ENTRY_OPEN, ENTRY_TILE } from '../drawers/slots'
import { SHELL_PARTS } from '../extensions'
import i18n from '../i18n'
import { onAccountChange } from '../state/account'
import { PreviewHost } from './Preview'
import { closePreview, openPreview } from './state'
import { Thumb } from './Thumb'

let done = false

export function registerPreview(): void {
  if (done) return
  done = true
  ENTRY_OPEN.open = openPreview
  ENTRY_MENU.push({
    key: 'preview',
    place: 'first',
    show: (entry) => entry.kind === 'file' && !entry.missing,
    label: () => i18n.t('preview.menu'),
    run: (_entry, _drawer, list) => list.open(),
  })
  ENTRY_TILE.render = (entry, _drawer, fallback) => <Thumb entry={entry} fallback={fallback} className="h-16 w-full rounded-[8px]" />
  SHELL_PARTS.push({ key: 'preview', render: () => <PreviewHost /> })
  onAccountChange(closePreview)
}

registerPreview()
