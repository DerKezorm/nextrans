/**
 * Who put something in, as the owner reads it (TRANS-11 AC-5, EC-5): a guest through the mailbox by the name the guest
 * gave ("von Anna über Briefkasten"), without one "von Gast über Briefkasten". The name is shown as plain text only.
 */
import type { Person } from './api'

type Words = (key: string, values?: Record<string, unknown>) => string

/** "von Anna über Briefkasten" / "von Gast über Briefkasten". */
export function mailboxBy(name: string | null | undefined, t: Words): string {
  return name ? t('guests.box.viaName', { name }) : t('guests.box.viaGuest')
}

/** "Anna über Briefkasten" / "Gast über Briefkasten", where a sentence brings its own "von". */
export function mailboxName(name: string | null | undefined, t: Words): string {
  return name ? t('guests.box.newName', { name }) : t('guests.box.newGuest')
}

/** A guest through the mailbox as one of the people of a folder or of the bar "Neu". */
export function mailboxPerson(name: string | null | undefined): Person {
  return { id: 0, name: name ?? '', avatar: null, gone: false, mailbox: true }
}
