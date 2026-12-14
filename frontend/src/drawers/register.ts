/**
 * The drawers dock onto the frame (`extensions.ts`), once, before the first render (`main.tsx`): the start and the
 * drawer's page, the two lists of the sidebar, "Neue Schublade", and over every page its dialog, the window
 * "Ablegen" (TRANS-3) and the dialogs of a drawer's menu (rename, symbol and colour, delete).
 */
import { createElement } from 'react'

import { UploadPanel } from '../uploads/UploadPanel'

import { ACTIONS, FEATURE_ROUTES, SHELL_PARTS, SIDEBAR_LISTS } from '../extensions'
import { DrawerPage } from './DrawerPage'
import { DrawersIndex } from './DrawersIndex'
import { DrawerActionHost, NewDrawerHost } from './dialogs'
import { openNewDrawer } from './newDrawer'
import { OwnDrawers, SharedDrawers } from './SidebarLists'

let done = false

export function registerDrawers(): void {
  if (done) return
  done = true
  FEATURE_ROUTES.push(
    { path: '', element: createElement(DrawersIndex) },
    { path: 'd/:drawerId', element: createElement(DrawerPage) },
    { path: 'd/:drawerId/f/:folderId', element: createElement(DrawerPage) },
  )
  SIDEBAR_LISTS.own = () => createElement(OwnDrawers)
  SIDEBAR_LISTS.shared = () => createElement(SharedDrawers)
  ACTIONS.newDrawer = openNewDrawer
  SHELL_PARTS.push({ key: 'new-drawer', render: () => createElement(NewDrawerHost) }, { key: 'uploads', render: () => createElement(UploadPanel) }, { key: 'drawer-action', render: () => createElement(DrawerActionHost) })
}

registerDrawers()
