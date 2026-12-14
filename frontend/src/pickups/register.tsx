/**
 * TRANS-9 docks onto the drawer's page and the shell, once, before the first render (`main.tsx`): the column
 * "ABGEHOLT", "Wer hat abgeholt …" in the menu of an entry and its dialog over every page.
 */
import { ENTRY_COLUMNS, ENTRY_MENU } from '../drawers/slots'
import { SHELL_PARTS } from '../extensions'
import i18n from '../i18n'
import { PickedCell, PickupsHost } from './Pickups'
import { askWho } from './state'
import { pickedPhone, seesPickups } from './text'

let done = false

export function registerPickups(): void {
  if (done) return
  done = true
  ENTRY_COLUMNS.push({
    key: 'picked',
    heading: () => i18n.t('pickups.column'),
    show: seesPickups,
    render: (entry) => (entry.missing ? null : <PickedCell entry={entry} />),
    phone: (entry) => pickedPhone(entry),
  })
  ENTRY_MENU.push({
    key: 'picked',
    place: 'after-download',
    show: (entry, drawer) => seesPickups(drawer) && !entry.missing,
    label: () => i18n.t('pickups.menu'),
    run: (entry, drawer) => askWho(drawer, entry),
  })
  SHELL_PARTS.push({ key: 'pickups', render: () => <PickupsHost /> })
}

registerPickups()
