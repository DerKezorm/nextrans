/**
 * Settings (plan "Einstellungen") in the frame of the ui kit: `SettingsLayout` with `SettingsNav` (the account at the
 * top, "Mein Konto", "Server" for the operator, "Über nextrans" set apart at the end) and one `SettingsPage` per area:
 * its title, one line, then only cards. The settings sit in the shell beside the sidebar, like nexnotes. Each area has its own address (`/settings/<slug>`, `areas.ts`). `/settings` alone is the list on a phone and
 * the profile beside the navigation on a wider page. An area someone may not open leads on with the address replaced,
 * so the navigation always marks where one is. Over the navigation "‹ Zurück zu den Schubladen" leads to the start
 * (drawing "E-Server/E-Konto", TRANS-1 AC-3).
 */
import { ChevronLeft } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation, useParams } from 'react-router-dom'

import { Avatar } from '../components/Avatar'
import { useTitle } from '../lib/title'
import { useAuth } from '../state/auth'
import { areaText, languageOf, NEXUI_TEXTS, NexuiLanguage, SettingsLayout, SettingsNav, SettingsPage as Area, type SettingsGroup } from '../vendor/nexui'
import { ABOUT_AREA, areaPath, areasFor, findArea, GENERAL_PARTS, GROUPS, resolveArea, type Area as AreaInfo } from './settings/areas'
import { AreaContent } from './settings/SettingsAreas'

const APP = 'nextrans'

export function SettingsPage() {
  const { t, i18n } = useTranslation()
  const { me } = useAuth()
  const { tab: asked } = useParams()
  const { search } = useLocation()
  const where = resolveArea(asked, me?.role, search)
  const area = 'area' in where ? findArea(where.area) : undefined
  const things = t('settings.things')
  const thingsDative = t('settings.thingsDative')
  const words = (info: AreaInfo) =>
    info.own
      ? { title: t(`settings.areas.${info.slug}.title`), text: t(`settings.areas.${info.slug}.text`) }
      : (areaText(NEXUI_TEXTS[languageOf(i18n.language)], info.slug, { app: APP, things, thingsDative, parts: GENERAL_PARTS }) ?? { title: info.slug, text: '' })
  const title = area ? words(area).title : ''
  useTitle(area ? `${title} · ${t('settings.title')}` : t('settings.title'))
  if (!me) return null
  if ('redirect' in where) return <Navigate to={where.redirect} replace />
  if (!area) return null
  const areas = areasFor(me.role)
  const groups: SettingsGroup[] = GROUPS.map((group) => ({
    id: group,
    areas: areas
      .filter((entry) => entry.group === group)
      .map((entry) => ({ slug: entry.slug, icon: entry.icon, href: areaPath(entry.slug), title: entry.own ? words(entry).title : undefined })),
  }))
  const shown = me.display_name || me.name
  const own = area.own ? words(area) : null
  return (
    <NexuiLanguage language={i18n.language}>
      <SettingsLayout
        list={asked === undefined}
        back="/settings"
        link={Link}
        nav={
          <>
            <Link to="/" className="mb-3 flex items-center gap-1.5 rounded-[9px] px-2.5 py-2 text-sm text-mist-300 transition-colors hover:bg-ink-800 hover:text-mist-100" data-testid="settings-to-drawers">
              <ChevronLeft className="h-4 w-4 shrink-0" strokeWidth={1.8} aria-hidden />
              <span className="min-w-0 truncate">{t('settings.backToDrawers')}</span>
            </Link>
            <SettingsNav
              app={APP}
              things={things}
              thingsDative={thingsDative}
              groups={groups}
              about={{ href: areaPath(ABOUT_AREA.slug), slug: ABOUT_AREA.slug }}
              current={area.slug}
              account={{ name: shown, role: t(`roles.${me.role}`), picture: <Avatar accountId={me.id} name={shown} stamp={me.avatar} size={40} /> }}
              link={Link}
            />
          </>
        }
      >
        <Area slug={area.slug} app={APP} things={things} thingsDative={thingsDative} parts={GENERAL_PARTS} title={own?.title} subtitle={own?.text}>
          <AreaContent key={area.slug} area={area.slug} />
        </Area>
      </SettingsLayout>
    </NexuiLanguage>
  )
}

/** `/about`: "Über nextrans" is an area of the settings. */
export function FormerAboutAddress() {
  return <Navigate to={areaPath('about')} replace />
}
