/**
 * The words TRANS-6 puts together: who lasts as long in the dialog "Verlängern" (AC-2) and for whom the page
 * "abgelaufen" says it is gone (AC-7). Without people and link the sentence goes, with only one of them only that one
 * is named, and from three people on their number stands instead of their names (EC-18).
 */
import type { TFunction } from 'i18next'

/** "Anna", "Anna und Ben", "3 Personen"; '' for nobody. */
export function peopleWord(t: TFunction, names: string[]): string {
  if (names.length === 0) return ''
  if (names.length >= 3) return t('expiry.persons', { count: names.length })
  if (names.length === 2) return t('expiry.and', { first: names[0], last: names[1] })
  return names[0]
}

/** "Anna und der Link für Gäste gelten so lange mit."; '' with neither (EC-18). */
export function lastsAlso(t: TFunction, names: string[], link: boolean): string {
  const people = peopleWord(t, names)
  if (people && link) return t('expiry.withBoth', { people })
  if (link) return t('expiry.withLink')
  if (people) return t('expiry.withPeople', { people, count: names.length })
  return ''
}

/** ", auch für Anna und den Link für Gäste"; '' with neither (EC-18). */
export function goneAlsoFor(t: TFunction, names: string[], link: boolean): string {
  const people = peopleWord(t, names)
  if (people && link) return t('expiry.alsoForBoth', { people })
  if (link) return t('expiry.alsoForLink')
  if (people) return t('expiry.alsoForPeople', { people })
  return ''
}
