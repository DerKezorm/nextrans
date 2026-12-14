/**
 * About nextrans, the ui kit's `AboutPage` (plan "Einstellungen", "Über") with the shared module updates
 * (`vendor/nexupdates`, updates 0.1.1): version, licence, where it comes from, whether a newer one is out, and what it
 * is built with. An area of the settings (`/settings/about`, last in the navigation, for every account); the old
 * address `/about` leads there.
 *
 * Only an operator sees the card "Aktualisierungen" with the state, the switch and "Jetzt nachsehen" (U2, U15); a
 * member sees the own version and nothing of the check. nextrans has no bell (U19): the question goes out only when an
 * operator opens this page (once a day at most) or asks now. The sentence on what goes out names GitHub's address and
 * nextrans's other calls by itself (the sources it fetches, U11); the hint under the daily switch says
 * when it asks (no bell, no paired devices: only on an operator's visit, updates 0.1.3). The row "Neu in nextrans …" opens
 * the newest "What's new", with "Frühere Versionen" beside it (vendor/nexwasneu, W18).
 */
import { useTranslation } from 'react-i18next'

import { clientFetch, tabId } from '../../api/client'
import { useAuth } from '../../state/auth'
import { AboutPage, Notice, formatMoment, type BuiltWith } from '../../vendor/nexui'
import { dailyHint, useUpdates, useUpdatesTexts, whatGoesOut, type Fetcher } from '../../vendor/nexupdates/updates'
import { useAboutWhatsNew } from '../../vendor/nexwasneu'

const PARTS: BuiltWith[] = [
  { name: 'FastAPI', url: 'https://fastapi.tiangolo.com', licence: 'MIT' },
  { name: 'SQLAlchemy', url: 'https://www.sqlalchemy.org', licence: 'MIT' },
  { name: 'SQLite', url: 'https://sqlite.org', licence: 'Public Domain' },
  { name: 'Pillow', url: 'https://python-pillow.org', licence: 'MIT-CMU' },
  { name: 'React', url: 'https://react.dev', licence: 'MIT' },
  { name: 'Vite', url: 'https://vite.dev', licence: 'MIT' },
  { name: 'Tailwind CSS', url: 'https://tailwindcss.com', licence: 'MIT' },
  { name: 'Lucide', url: 'https://lucide.dev', licence: 'ISC' },
  { name: 'i18next', url: 'https://www.i18next.com', licence: 'MIT' },
  { name: 'Inter', url: 'https://rsms.me/inter/', licence: 'OFL-1.1' },
]

/** nextrans's own client for the module: every request names its tab (changes are refused without it). */
const aboutFetch: Fetcher = (path, init) => {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  headers.set('X-Nextrans-Client', tabId())
  return fetch(path, { credentials: 'same-origin', ...init, headers })
}

export function AboutArea() {
  const { t, i18n } = useTranslation()
  const { me } = useAuth()
  const operator = me?.role === 'operator'
  const state = useUpdates({ fetcher: aboutFetch, operator, when: (iso) => formatMoment(iso, i18n.language), language: i18n.language })
  const words = useUpdatesTexts(i18n.language)
  // "Neu in nextrans …" and "Frühere Versionen" (the shared module wasneu); reading here puts nothing away.
  const news = useAboutWhatsNew({ app: 'nextrans', logo: '/logo.svg?v=1', fetcher: clientFetch, language: i18n.language })

  if (!state.about) return state.problem ? <Notice tone="danger">{state.problem}</Notice> : null
  return (
    <>
      <AboutPage
        app="nextrans"
        logo="/logo.svg?v=1"
        tagline={t('about.subtitle')}
        version={state.about.version}
        licence={{ name: state.about.license, href: 'https://www.gnu.org/licenses/agpl-3.0.html' }}
        source={state.about.repo_url}
        releases={state.about.releases_url}
        project={state.about.project_url || null}
        updates={state.updates}
        showUpdates={state.showUpdates}
        operator={operator}
        onDaily={state.onDaily}
        onCheck={state.onCheck}
        checking={state.checking}
        builtWith={PARTS}
        problem={state.problem}
        texts={{
          updatesWhatGoesOut: whatGoesOut(words, 'nextrans'),
          updatesDailyHint: dailyHint(words, { bell: false, devices: false }),
        }}
        {...news.about}
      />
      {news.window}
    </>
  )
}
