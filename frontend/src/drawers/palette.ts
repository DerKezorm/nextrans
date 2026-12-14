/**
 * The twelve colours a drawer can carry, the same as nexnotes' folders (TRANS-2 AC-7); or an own `#rrggbb`, or none.
 * Its symbols are those of the kit's catalogue (lucide names). The server knows the same keys (`COLORS` in
 * `backend/app/services/drawers.py`).
 */
import type { TFunction } from 'i18next'

import { hexOf, readableColor } from '../lib/color'
import type { ColorChoice } from '../vendor/nexui'

export const DRAWER_COLORS: { key: string; hex: string }[] = [
  { key: 'honey', hex: '#f2c14e' },
  { key: 'orange', hex: '#fb923c' },
  { key: 'red', hex: '#fb7185' },
  { key: 'berry', hex: '#e36fd8' },
  { key: 'violet', hex: '#a78bfa' },
  { key: 'blue', hex: '#60a5fa' },
  { key: 'sky', hex: '#38bdf8' },
  { key: 'teal', hex: '#2dd4bf' },
  { key: 'green', hex: '#4ade80' },
  { key: 'lime', hex: '#a3e635' },
  { key: 'gray', hex: '#9a9aa8' },
  { key: 'silver', hex: '#d4d4d8' },
]

const HEX = new Map(DRAWER_COLORS.map((color) => [color.key, color.hex]))

/** The symbol a drawer without one of its own shows. */
export const DRAWER_SYMBOL = 'archive'

/** The colour of a drawer as CSS; a drawer without one in the accent. */
export function colorOf(key: string): string {
  const own = key.startsWith('#') ? hexOf(key) : null
  if (own) return readableColor(own)
  return HEX.get(key) ?? 'var(--color-accent-400)'
}

/** The twelve as the fixed colours of the kit's `SymbolColorDialog`, named in the page's language. */
export function colorChoices(t: TFunction): ColorChoice[] {
  return DRAWER_COLORS.map((color) => ({ value: color.key, fill: color.hex, label: t(`drawers.colors.${color.key}`) }))
}

/** Where this browser keeps the own colours used last, per account. */
export function recentColorsKey(account: number | null): string {
  return `nextrans.drawer.colors.${account ?? 0}`
}
