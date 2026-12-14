/**
 * Where the drawer features dock onto the frame. The frame shows no drawers; a feature adds itself here once, from its
 * own module (imported in `main.tsx` before the first render), and the frame draws it in its place:
 *
 * - `FEATURE_ROUTES`: pages inside the signed-in shell (`/` stays the empty start `DrawersHome` until a feature puts
 *   its own element at `''`, the index).
 * - `GUEST_ROUTES`: pages outside the sign-in and outside the shell, for guests with a link (TRANS-10 "Abholen",
 *   TRANS-11 "Einwerfen"). They show only what belongs to their link (TRANS-1 AC-6, EC-3).
 * - `SIDEBAR_LISTS`: what stands under the two headings of the sidebar, "MEINE SCHUBLADEN" (`own`) and "MIT MIR
 *   GETEILT" (`shared`). Until TRANS-2 the frame shows "Noch keine Schublade." under the first and nothing under the
 *   second.
 * - `SIDEBAR_PLACES`: places at the top of the sidebar, above the two lists ("Zuletzt abgelegt"); each gets the
 *   sidebar's `onNavigate` (closing it on a phone).
 * - `SIDEBAR_SECTIONS`: more entries of the sidebar below the two lists.
 * - `ACTIONS.newDrawer`: opens the dialog "Neue Schublade" (TRANS-2 AC-1). The sidebar's "Neue Schublade" and the
 *   empty start's "Erste Schublade anlegen" call it; while nobody set it, both are locked.
 * - `ACCOUNT_SECTIONS`: cards at the end of Settings › My account › Profile (TRANS-8, TRANS-12: hints by mail, the own
 *   room).
 * - `SHELL_BANNERS`: bars over every page of the signed-in shell (TRANS-6 "Läuft morgen ab").
 * - `SHELL_PARTS`: things over every page of the signed-in app, beside the page itself (TRANS-3, the window of the
 *   files being added).
 */
import type { ReactNode } from 'react'

export type FeatureRoute = { path: string; element: ReactNode }
export type Section = { key: string; render: () => ReactNode }
export type SidebarLists = { own?: () => ReactNode; shared?: () => ReactNode }
export type Place = { key: string; render: (onNavigate?: () => void) => ReactNode }
export type Actions = { newDrawer?: () => void }

export const FEATURE_ROUTES: FeatureRoute[] = []
export const GUEST_ROUTES: FeatureRoute[] = []
export const SIDEBAR_LISTS: SidebarLists = {}
export const SIDEBAR_PLACES: Place[] = []
export const SIDEBAR_SECTIONS: Section[] = []
export const ACTIONS: Actions = {}
export const ACCOUNT_SECTIONS: Section[] = []
export const SHELL_BANNERS: Section[] = []
export const SHELL_PARTS: Section[] = []
