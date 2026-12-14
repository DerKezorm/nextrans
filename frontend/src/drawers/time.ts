/**
 * The times of a drawer, in the time zone of the person looking (TRANS-2 EC-15, TRANS-4 EC-18): when it runs out, how
 * long it has left, when a file came in. A zone can be given for tests; left out, the browser's own counts.
 *
 * A fixed duration keeps the hour on the creator's clock (TRANS-6 EC-17): seven days from Wednesday 20:30 is the next
 * Wednesday 20:30, also across a change to summer time. "Eigenes Datum" runs out on that day at the time of now, to the
 * minute (TRANS-2 EC-8).
 */

const LOCALES: Record<string, string> = { de: 'de-DE', en: 'en-GB' }

const DAY_MS = 24 * 60 * 60 * 1000

function locale(language: string): string {
  return LOCALES[language.slice(0, 2)] ?? 'en-GB'
}

type Parts = { weekday: string; weekdayLong: string; day: string; month: string; year: string; hour: string; minute: string; key: string }

function partsOf(moment: Date, language: string, zone?: string): Parts {
  const found: Record<string, string> = {}
  const format = new Intl.DateTimeFormat(locale(language), {
    timeZone: zone,
    weekday: 'short',
    day: 'numeric',
    month: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  })
  for (const part of format.formatToParts(moment)) found[part.type] = part.value
  const long = new Intl.DateTimeFormat(locale(language), { timeZone: zone, weekday: 'long' }).format(moment)
  return {
    // "Fr." in German: the drawing writes "Fr".
    weekday: (found.weekday ?? '').replace(/\.$/, ''),
    weekdayLong: long,
    day: found.day ?? '',
    month: found.month ?? '',
    year: found.year ?? '',
    hour: found.hour ?? '',
    minute: found.minute ?? '',
    key: `${found.year}-${found.month}-${found.day}`,
  }
}

/** "11.12." in German, "11/12" in English. */
export function dayMonth(moment: Date, language: string, zone?: string): string {
  const parts = partsOf(moment, language, zone)
  return language.startsWith('de') ? `${parts.day}.${parts.month}.` : `${parts.day}/${parts.month}`
}

/** "20:30". */
export function clock(moment: Date, language: string, zone?: string): string {
  const parts = partsOf(moment, language, zone)
  return `${parts.hour}:${parts.minute}`
}

/** "Fr, 11.12." / "Fri, 11/12". */
export function shortDay(moment: Date, language: string, zone?: string): string {
  return `${partsOf(moment, language, zone).weekday}, ${dayMonth(moment, language, zone)}`
}

/** "Mittwoch, 16.12.2026" / "Wednesday, 16/12/2026" (the sentence of the dialog "Neue Schublade"). */
export function longDay(moment: Date, language: string, zone?: string): string {
  const parts = partsOf(moment, language, zone)
  const pad = (text: string) => text.padStart(2, '0')
  const date = language.startsWith('de') ? `${pad(parts.day)}.${pad(parts.month)}.${parts.year}` : `${pad(parts.day)}/${pad(parts.month)}/${parts.year}`
  return `${parts.weekdayLong}, ${date}`
}

export type Remaining = { unit: 'days' | 'hours' | 'minutes'; count: number; soon: boolean }

/** How long a drawer has left: whole days, under a day whole hours, under an hour minutes (at least one). Under three
 * days it is "soon" (orange, TRANS-2 AC-2). */
export function remaining(expiresAt: string | Date, now: number): Remaining {
  const left = Math.max(0, new Date(expiresAt).getTime() - now)
  const soon = left < 3 * DAY_MS
  if (left >= DAY_MS) return { unit: 'days', count: Math.floor(left / DAY_MS), soon }
  if (left >= 60 * 60 * 1000) return { unit: 'hours', count: Math.floor(left / (60 * 60 * 1000)), soon }
  return { unit: 'minutes', count: Math.max(1, Math.floor(left / 60_000)), soon }
}

/** When something came in, short: "heute 18:12" (the word from `today`), "gestern 18:12", else "Mo 7.12.". */
export function whenShort(moment: Date, now: number, language: string, words: { today: string; yesterday: string }, zone?: string): string {
  const parts = partsOf(moment, language, zone)
  const today = partsOf(new Date(now), language, zone).key
  const yesterday = partsOf(new Date(now - DAY_MS), language, zone).key
  if (parts.key === today) return `${words.today} ${parts.hour}:${parts.minute}`
  if (parts.key === yesterday) return `${words.yesterday} ${parts.hour}:${parts.minute}`
  return `${parts.weekday} ${dayMonth(moment, language, zone)}`
}

/** `days` later on the calendar at the same time on this browser's clock, to the minute. */
export function daysLater(now: Date, days: number): Date {
  const later = new Date(now.getTime())
  later.setDate(later.getDate() + days)
  later.setSeconds(0, 0)
  return later
}

/** The day `day` (YYYY-MM-DD) at the time of `now`, to the minute. */
export function onDay(day: string, now: Date): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day)
  if (!match) return null
  const found = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]), now.getHours(), now.getMinutes(), 0, 0)
  return Number.isNaN(found.getTime()) ? null : found
}

/** A day as a date field wants it: YYYY-MM-DD on this browser's calendar. */
export function dayValue(moment: Date): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${moment.getFullYear()}-${pad(moment.getMonth() + 1)}-${pad(moment.getDate())}`
}
