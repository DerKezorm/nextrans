/**
 * My account › Appearance (plan "Einstellungen", "Darstellung"): for nextrans so far only the card "Aussehen" of every
 * app (konten's `AppearanceCard`: light, dark, as the system, at the account on every device).
 */
import { useState } from 'react'

import { authApi } from '../../api/client'
import { problemText } from '../../lib/errors'
import { applyMode } from '../../lib/theme'
import { useAuth } from '../../state/auth'
import { AppearanceCard } from '../../vendor/nexkonten/AccountCards'
import { themeOf } from '../../vendor/nexkonten/konten'
import { Notice } from '../../vendor/nexui'

/**
 * Light, dark or as the system, at the account on every device: shown at once, saved at the account
 * (`PUT /api/me/theme`); a refusal puts the choice back and says why.
 */
export function AppearanceArea() {
  const { me, setMe } = useAuth()
  const [problem, setProblem] = useState<string | null>(null)
  if (!me) return null
  const before = me.theme ?? ''
  return (
    <>
      <AppearanceCard
        theme={me.theme}
        onChange={(value) => {
          setProblem(null)
          applyMode(value)
          setMe({ ...me, theme: value })
          authApi.theme(value).then(setMe, (error: unknown) => {
            setMe({ ...me, theme: before })
            applyMode(themeOf(before))
            setProblem(problemText(error))
          })
        }}
      />
      {problem && <Notice tone="danger">{problem}</Notice>}
    </>
  )
}
