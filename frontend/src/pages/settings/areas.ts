/**
 * The areas of the settings, each with its own address (`/settings/<slug>`, plan "Einstellungen", as nexnotes; TRANS-1
 * AC-3): "Mein Konto" for every account (Profile, Security, Appearance), "Server" for the operator only (General,
 * Sign-in, Mail, Storage and backups, Accounts, Log), and "Über nextrans" (`/settings/about`) for everyone, set apart
 * at the end. "Verbindungen" holds only what the shared key module brings (no MCP, no other nex apps): the card
 * "API-Schlüssel" under Mein Konto, "Schnittstellen" under Server. Its own areas come with their features (`own`: "Hinweise" under Mein Konto,
 * TRANS-6 and TRANS-8; the limits of TRANS-12 stand in Storage and backups). Titles and lines of the shared areas come from the ui kit
 * (`areaText`); nextrans's own keep theirs. `/settings` alone is the list on a phone and the profile beside it on a
 * wider page.
 */
import type { GeneralPart, IconLike } from '../../vendor/nexui'
import type { Me } from '../../api/client'

type Role = Me['role']

/** The cards of Server › General, in their order (`SettingsAreas.tsx`); its line names only these (ui 1.1.3, U-3). */
export const GENERAL_PARTS: readonly GeneralPart[] = ['languages']

export type AreaSlug =
  | 'profile' | 'security' | 'appearance' | 'notices' | 'connections'
  | 'general' | 'server-connections' | 'sign-in' | 'mail' | 'storage' | 'accounts' | 'log' | 'about'
export type AreaGroup = 'account' | 'server'

/** `own`: an area of nextrans alone, its title and line under `settings.areas.<slug>` of nextrans's words. */
export type Area = { slug: AreaSlug; group: AreaGroup; icon: IconLike; own?: boolean }

/** In the order of the navigation (plan "Einstellungen", "Reihenfolge Mein Konto" and "Reihenfolge Server"). */
export const AREAS: Area[] = [
  { slug: 'profile', group: 'account', icon: 'UserRound' },
  { slug: 'security', group: 'account', icon: 'ShieldCheck' },
  { slug: 'appearance', group: 'account', icon: 'Palette' },
  { slug: 'notices', group: 'account', icon: 'Bell', own: true },
  { slug: 'connections', group: 'account', icon: 'Plug' },
  { slug: 'general', group: 'server', icon: 'SlidersHorizontal' },
  { slug: 'server-connections', group: 'server', icon: 'Plug' },
  { slug: 'sign-in', group: 'server', icon: 'KeyRound' },
  { slug: 'mail', group: 'server', icon: 'Mail' },
  { slug: 'storage', group: 'server', icon: 'HardDrive' },
  { slug: 'accounts', group: 'server', icon: 'Users' },
  { slug: 'log', group: 'server', icon: 'ScrollText' },
]

export const GROUPS: AreaGroup[] = ['account', 'server']

/** "Über nextrans": an area of every account, below the groups (its `group` only says who may open it). */
export const ABOUT_AREA: Area = { slug: 'about', group: 'account', icon: 'Info' }

/** The area of an address, the groups' and "Über nextrans". */
export function findArea(slug: AreaSlug): Area | undefined {
  return slug === ABOUT_AREA.slug ? ABOUT_AREA : AREAS.find((area) => area.slug === slug)
}

/** The areas an account may open: the operator all, a member those of its own account. */
export function areasFor(role: Role | undefined): Area[] {
  return role === 'operator' ? AREAS : AREAS.filter((area) => area.group === 'account')
}

export function areaPath(slug: AreaSlug): string {
  return `/settings/${slug}`
}

/**
 * Where an address of the settings leads: the area itself, or the address to go to instead (an area the account may
 * not open goes to the settings' start). `/settings` alone shows the profile (and on a phone the list). The answer of
 * a provider after linking (`?linked=`, `?error=`) comes to `/settings` and belongs to Security, where the providers
 * are.
 */
export function resolveArea(asked: string | undefined, role: Role | undefined, search: string): { area: AreaSlug } | { redirect: string } {
  const allowed = areasFor(role)
  if (asked === undefined) {
    const params = new URLSearchParams(search)
    if (params.has('linked') || params.has('error')) return { redirect: areaPath('security') + search }
    return { area: 'profile' }
  }
  if (asked === ABOUT_AREA.slug || allowed.some((area) => area.slug === asked)) return { area: asked as AreaSlug }
  return { redirect: '/settings' }
}
