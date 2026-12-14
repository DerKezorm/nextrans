/**
 * The menu of a drawer, one and the same in the head ("…" beside "Ablegen") and in the sidebar ("…" on pointing,
 * a right click, the menu key or Shift+F10 on the row, as nexnotes has it for its folders): the entries of
 * `DRAWER_MENU` the level allows ("Verlängern …", "Teilen …", "Verlassen …"), then the owner's "Umbenennen …",
 * "Symbol und Farbe …" and, after a line, "Schublade löschen …". Nobody else sees those three (TRANS-2 EC-3, EC-7).
 *
 * The dialogs stand over every page (`SHELL_PARTS`), not in the head or the row that asked for them: a drawer chosen
 * in the sidebar leaves the page that is open as it is, and a dialog stays when the phone's sidebar closes.
 */
import { useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router-dom'

import type { Drawer } from './api'
import { DRAWER_MENU } from './slots'

export type MenuItem = { key: string; label: string; run: () => void; danger?: boolean; line?: boolean; testId?: string }

export type DrawerAction = 'rename' | 'style' | 'delete'
type Asked = { action: DrawerAction; drawer: Drawer } | null

let asked: Asked = null
const listeners = new Set<() => void>()

function tell(): void {
  for (const listener of [...listeners]) listener()
}

/** Opens the dialog `action` of `drawer` over the page. */
export function askDrawer(action: DrawerAction, drawer: Drawer): void {
  asked = { action, drawer }
  tell()
}

export function closeDrawerAction(): void {
  asked = null
  tell()
}

function watch(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

const read = () => asked

export function useAskedDrawer(): Asked {
  return useSyncExternalStore(watch, read)
}

/** The drawer the page shows (`/d/<id>`, a folder of it too), or null. */
export function useShownDrawer(): number | null {
  const { pathname } = useLocation()
  const found = /^\/d\/(\d+)(?:\/|$)/.exec(pathname)
  return found ? Number(found[1]) : null
}

/** The entries of a drawer's menu, in order; `first` (the head's "Neuer Ordner" on a phone) before all. */
export function useDrawerMenu(drawer: Drawer, where: 'head' | 'sidebar', first: MenuItem[] = []): MenuItem[] {
  const { t } = useTranslation()
  const own = drawer.level === 'owner'
  return [
    ...first,
    ...DRAWER_MENU.filter((entry) => (where === 'sidebar' || !entry.sidebar) && entry.show(drawer)).map((entry) => ({
      key: entry.key,
      label: entry.label(),
      run: () => entry.run(drawer),
      testId: `drawer-menu-${entry.key}`,
    })),
    ...(own
      ? [
          { key: 'rename', label: t('drawers.rename.menu'), run: () => askDrawer('rename', drawer), testId: 'drawer-rename' },
          { key: 'style', label: t('drawers.style.menu'), run: () => askDrawer('style', drawer), testId: 'drawer-style-open' },
          { key: 'delete', label: t('drawers.remove.menu'), run: () => askDrawer('delete', drawer), danger: true, line: true, testId: 'drawer-delete' },
        ]
      : []),
  ]
}
