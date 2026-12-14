/**
 * TRANS-8 docks onto the drawer's page and the shell, once, before the first render (`main.tsx`): "Neu" beside names
 * and the stream that keeps every open page current. The bar stands in `DrawerPage`, the number in the sidebar's list.
 */
import { ENTRY_MARKS } from '../drawers/slots'
import { SHELL_PARTS } from '../extensions'
import { LiveRefresh, NewMark } from './News'

let done = false

export function registerNews(): void {
  if (done) return
  done = true
  ENTRY_MARKS.push({ key: 'new', render: (entry, drawer) => <NewMark entry={entry} drawer={drawer} /> })
  SHELL_PARTS.push({ key: 'live', render: () => <LiveRefresh /> })
}

registerNews()
