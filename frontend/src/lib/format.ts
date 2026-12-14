/**
 * Dates, times and numbers in the format of the chosen language. Days and moments in the one form of all
 * nex apps (ui 1.1.2, E65): 20.11.2026 in German, 20/11/2026 in English; numbers 2,4 MB or 2.4 MB.
 */
import { formatDay, formatMoment } from '../vendor/nexui'

/** A day: "20.11.2026" in German, "20/11/2026" in English (`formatDay`). */
export function day(value: string | number | Date, lang: string): string {
  return formatDay(new Date(value), lang)
}

/** A moment: "heute, 08:14", "gestern, 08:14", else "20.11.2026, 08:14" (`formatMoment`). */
export function dayTime(value: string | number | Date, lang: string): string {
  return formatMoment(new Date(value), lang)
}

/** A number as the language writes it: 1.234,5 or 1,234.5. */
export function number(value: number, lang: string, digits = 0): string {
  return new Intl.NumberFormat(lang, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value)
}

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB'] as const

/** A size: "2,4 MB" or "2.4 MB"; one decimal from MB on, none below, and none where it is a zero ("20 GB"). */
export function bytes(value: number, lang: string): string {
  let size = Math.max(0, value)
  let unit = 0
  while (size >= 1024 && unit < UNITS.length - 1) {
    size /= 1024
    unit++
  }
  const digits = unit >= 2 && size < 100 ? 1 : 0
  const text = new Intl.NumberFormat(lang, { minimumFractionDigits: 0, maximumFractionDigits: digits }).format(size)
  return `${text} ${UNITS[unit]}`
}
