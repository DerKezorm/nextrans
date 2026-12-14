/**
 * "Zuletzt abgelegt" docks onto the frame once, before the first render (`main.tsx`): its page at `/recent` and its
 * place at the top of the sidebar, above the drawers.
 */
import { FEATURE_ROUTES, SIDEBAR_PLACES } from '../extensions'
import { RecentPage, RecentPlace } from './RecentPage'

let done = false

export function registerRecent(): void {
  if (done) return
  done = true
  FEATURE_ROUTES.push({ path: 'recent', element: <RecentPage /> })
  SIDEBAR_PLACES.push({ key: 'recent', render: (onNavigate) => <RecentPlace onNavigate={onNavigate} /> })
}

registerRecent()
