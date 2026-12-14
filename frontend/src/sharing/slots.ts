/**
 * The app's own sections of the share dialog, after the module's part for accounts (TRANS-10 "Link für Gäste", TRANS-11
 * "Briefkasten"). The module has no slots for them; `ShareFor` hangs them into its dialog.
 */
import type { ReactNode } from 'react'

import type { DrawerDetail } from '../drawers/api'

export type ShareSection = { key: string; render: (drawer: DrawerDetail) => ReactNode }

export const SHARE_SECTIONS: ShareSection[] = []
