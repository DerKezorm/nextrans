/** The words of the column "ABGEHOLT" (TRANS-9 AC-5, AC-6, EC-14), for the list and the line on a phone. */
import type { DrawerDetail, EntryRow, Picked, Person } from '../drawers/api'
import i18n from '../i18n'

const EMPTY: Picked = { people: [], guests: 0, zip: false }

/** Whether the one asking sees pickups at all (AC-7: not with "Lesen"). */
export function seesPickups(drawer: DrawerDetail): boolean {
  return drawer.level !== 'read'
}

export function nameOf(person: Person | null): string {
  return person && !person.gone ? person.name : i18n.t('pickups.gone')
}

/** "✓ Nora, Ben · Gast über Link", or null when nobody did (or, for a folder, nobody took it as a ZIP). */
export function pickedText(entry: EntryRow): string | null {
  const picked = entry.picked ?? EMPTY
  if (entry.kind === 'folder' && !picked.zip) return null
  const names = [...new Set(picked.people.map(nameOf))]
  const parts = names.length > 0 ? [`✓ ${names.join(', ')}`] : []
  if (picked.guests > 0) parts.push(names.length > 0 ? i18n.t('pickups.guests', { count: picked.guests }) : `✓ ${i18n.t('pickups.guests', { count: picked.guests })}`)
  if (parts.length === 0) return null
  const text = parts.join(' · ')
  return entry.kind === 'folder' ? i18n.t('pickups.asZip', { who: text }) : text
}

/** The part of the line under a name on a phone: the same text, or nothing when nobody picked it up. */
export function pickedPhone(entry: EntryRow): string | null {
  return pickedText(entry)
}

