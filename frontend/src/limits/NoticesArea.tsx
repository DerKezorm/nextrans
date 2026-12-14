/**
 * Settings › My account › Hinweise: "Hinweise per Mail", one tick for the whole account, not per drawer (TRANS-6 AC-9,
 * EC-4; the others for TRANS-8, TRANS-9, TRANS-11 and TRANS-7, which send them). A tick counts the moment it is set.
 * Without a confirmed address no mail can come; the area says so, the ticks stay.
 */
import { BellRing } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { problemText } from '../lib/errors'
import { useAuth } from '../state/auth'
import { ShareMailRow } from '../vendor/nexteilen'
import { Card, CheckboxRow, Notice } from '../vendor/nexui'
import { meApi, NOTICE_KEYS, type NoticeKey, type Notices } from './api'

export function NoticesArea() {
  const { t } = useTranslation()
  const { me } = useAuth()
  const [notices, setNotices] = useState<Notices | null>(null)
  const [busy, setBusy] = useState<NoticeKey | null>(null)
  const [problem, setProblem] = useState('')
  useEffect(() => {
    let live = true
    meApi
      .notices()
      .then((found) => live && setNotices(found))
      .catch((error) => live && setProblem(problemText(error)))
    return () => {
      live = false
    }
  }, [])

  const change = async (key: NoticeKey, value: boolean) => {
    if (!notices || busy) return
    setBusy(key)
    setProblem('')
    setNotices({ ...notices, [key]: value })
    try {
      setNotices(await meApi.changeNotices({ [key]: value }))
    } catch (error) {
      setNotices(notices)
      setProblem(problemText(error))
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card icon={BellRing} title={t('notices.title')} id="notices" testId="notices-card">
      {me && (!me.email || me.email_confirmed === false) && <Notice tone="warn">{t('notices.noMail')}</Notice>}
      {notices &&
        NOTICE_KEYS.map((key) =>
          // The fifth is the module teilen's, in its words (TRANS-7 AC-10).
          key === 'shared' ? (
            <ShareMailRow key={key} checked={notices[key]} disabled={busy !== null} onChange={(value) => void change(key, value)} testId={`notice-${key}`} />
          ) : (
            <CheckboxRow
              key={key}
              label={t(`notices.${key}`)}
              hint={t(`notices.${key}Hint`)}
              checked={notices[key]}
              disabled={busy !== null}
              onChange={(value) => void change(key, value)}
              testId={`notice-${key}`}
            />
          ),
        )}
      {problem && (
        <p role="alert" className="m-0 text-sm text-bad-500">
          {problem}
        </p>
      )}
    </Card>
  )
}
