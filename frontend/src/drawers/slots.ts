/**
 * Where later features dock onto a drawer's page, as the frame's `extensions.ts` does for the app. Nothing stands in
 * them yet; each later feature adds itself once from its own module:
 *
 * - `DRAWER_HEAD_BUTTONS`: buttons in the head before "Alles als ZIP" ("Teilen", TRANS-7).
 * - `DRAWER_HEAD_LINES`: what stands under the head beside the expiry chip (who has access, TRANS-7; the state of the
 *   link for guests, TRANS-10; "Läuft morgen ab", TRANS-6).
 * - `DRAWER_MENU`: entries of the drawer's "…" (for every level; "Schublade verlassen", TRANS-7; "Verlängern", TRANS-6),
 *   in the head and in the sidebar's menu of the drawer alike. They get the drawer as the list knows it, which is all
 *   the sidebar has; `sidebar` marks one the head shows as a button of its own instead ("Teilen …").
 * - `ENTRY_COLUMNS`: columns of the list after GRÖSSE (ABGEHOLT, TRANS-9; not for "Lesen", TRANS-4 AC-6).
 * - `ENTRY_MARKS`: marks beside a name ("Neu", TRANS-8).
 * - `ENTRY_MENU`: entries of a file's "…" before "Herunterladen" ("Vorschau", TRANS-5) and after it ("Wer hat abgeholt
 *   …", TRANS-9).
 * - `ENTRY_OPEN`: what a click on a file does instead of nothing (the preview, TRANS-5), with the files of the list in
 *   its order and where they lie (the folder's or the drawer's name), for leafing through them.
 * - `ENTRY_TILE`: what a tile shows instead of the badge with the file's ending (a small picture, TRANS-5 AC-6).
 */
import type { ReactNode } from 'react'

import type { Drawer, DrawerDetail, EntryRow } from './api'

export type DrawerPart = { key: string; render: (drawer: DrawerDetail) => ReactNode }
export type EntryColumn = {
  key: string
  /** Asked at every render, so the heading follows the language. */
  heading: () => string
  show: (drawer: DrawerDetail) => boolean
  render: (entry: EntryRow, drawer: DrawerDetail) => ReactNode
  /** What the column adds to the line under a name on a phone, if anything. */
  phone?: (entry: EntryRow, drawer: DrawerDetail) => string | null
}
export type EntryPart = { key: string; render: (entry: EntryRow, drawer: DrawerDetail) => ReactNode }
export type MenuEntry = {
  key: string
  /** Before "Herunterladen" or after it. */
  place: 'first' | 'after-download'
  show: (entry: EntryRow, drawer: DrawerDetail) => boolean
  label: () => string
  /** `list.open()` does what a click on the entry in the list does (the preview, with the list's order). */
  run: (entry: EntryRow, drawer: DrawerDetail, list: { open: () => void }) => void
}
export type DrawerMenuEntry = {
  key: string
  show: (drawer: Drawer) => boolean
  label: () => string
  run: (drawer: Drawer) => void
  /** Only in the sidebar's menu: the head has a button for it. */
  sidebar?: boolean
}

export const DRAWER_HEAD_BUTTONS: DrawerPart[] = []
export const DRAWER_HEAD_LINES: DrawerPart[] = []
export const DRAWER_MENU: DrawerMenuEntry[] = []
export const ENTRY_COLUMNS: EntryColumn[] = []
export const ENTRY_MARKS: EntryPart[] = []
export const ENTRY_MENU: MenuEntry[] = []
export type Opening = { entry: EntryRow; drawer: DrawerDetail; files: EntryRow[]; where: string }
export const ENTRY_OPEN: { open?: (opening: Opening) => void } = {}
export const ENTRY_TILE: { render?: (entry: EntryRow, drawer: DrawerDetail, fallback: ReactNode) => ReactNode } = {}
