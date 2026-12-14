/**
 * "Ablauf von „<Name>“" (TRANS-6 AC-2, TRANS-14 AC-9 to AC-13; drawing T-Verlaengern): above, the choice whether the
 * whole drawer runs out or it stays while its contents run out, chosen as it is now. For a drawer that runs out the new
 * duration from now with the chips of "Neue Schublade", the sentence when it then runs out and who lasts as long with
 * it; for one that stays the days after which each file goes. "Abbrechen" and "Sichern". A shorter duration shortens
 * (EC-11). When files would go at once, the server says how many, and the question "<n> Dateien verschwinden sofort"
 * comes before anything is saved; if their number grew meanwhile, it comes again with the new one (TRANS-14 EC-7). A
 * second click while the first is under way does nothing (EC-14), and a drawer that ran out while the dialog stood
 * open shows the page "abgelaufen" instead (EC-10).
 *
 * It stands over every page (`ExtendHost`), for whichever drawer asked: the open one (its "…", the band, `?extend=1`)
 * or another one from the sidebar's menu, whose page then stays where it is.
 */
import { CalendarClock } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '../api/client'
import { drawersApi, type DrawerDetail } from '../drawers/api'
import { DaysPicker, DurationPicker, KindPicker } from '../drawers/duration'
import { useDays, useDuration, type Kind } from '../drawers/durationState'
import { keepDetail, refreshDrawer, refreshDrawers, useDrawer } from '../drawers/store'
import { clock, shortDay } from '../drawers/time'
import { problemText } from '../lib/errors'
import { Button, ConfirmDialog, Dialog } from '../vendor/nexui'
import { closeExtend, extendOpen, watchExtend } from './extendState'
import { lastsAlso } from './words'

/** The question before files go at once: how many, and the days they passed. */
type Vanish = { count: number; days: number }

export function ExtendDialog({ drawer, onClose }: { drawer: DrawerDetail; onClose: () => void }) {
  const { t, i18n } = useTranslation()
  const [opened] = useState(() => new Date())
  const longest = drawer.limits.longest_days
  const duration = useDuration(longest, opened)
  const { expiry, dayProblem } = duration
  const [kind, setKind] = useState<Kind>(drawer.content_days ? 'content' : 'drawer')
  const contentDays = useDays(longest, drawer.content_days ?? 7)
  const staying = kind === 'content'
  const blocked = staying ? contentDays.days === null : Boolean(dayProblem) || !expiry
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [vanish, setVanish] = useState<Vanish | null>(null)
  const lang = i18n.language

  const save = async (confirm?: number) => {
    if (busy || blocked) return
    setBusy(true)
    setProblem('')
    try {
      const body = staying ? { content_days: contentDays.days ?? undefined, confirm } : { expires_at: expiry?.toISOString() }
      keepDetail(await drawersApi.setExpiry(drawer.id, body))
      void refreshDrawers()
      onClose()
    } catch (error) {
      if (error instanceof ApiError && (error.status === 404 || error.status === 410)) {
        // Ran out meanwhile (or deleted): the page says so.
        onClose()
        void refreshDrawer(drawer.id)
        return
      }
      if (error instanceof ApiError && error.code === 'content_would_vanish') {
        // Files would go at once (AC-13): ask first, with the number the server counted now (EC-7).
        setVanish({ count: Number(error.values.count ?? 0), days: Number(error.values.days ?? contentDays.days ?? 0) })
        setBusy(false)
        return
      }
      setProblem(problemText(error))
      setBusy(false)
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    void save()
  }

  const also = lastsAlso(t, drawer.people ?? [], Boolean(drawer.guest_link))
  const sentence = staying
    ? contentDays.days !== null
      ? t('drawers.dialog.contentSentence', { count: contentDays.days })
      : ''
    : expiry && !dayProblem
      ? `${t('expiry.then', { day: shortDay(expiry, lang), time: clock(expiry, lang) })}${also ? ` ${also}` : ''}`
      : ''
  return (
    <Dialog title={t('expiry.title', { name: drawer.name })} onClose={onClose} closeLabel={t('common.close')} testId="extend">
      <form className="flex flex-col gap-4" onSubmit={submit}>
        <KindPicker kind={kind} onChange={setKind} testId="extend" />
        {staying ? (
          <DaysPicker days={contentDays} label={t('drawers.dialog.contentAfter')} testId="extend" />
        ) : (
          <DurationPicker duration={duration} label={t('expiry.newDuration')} testId="extend" />
        )}
        {sentence && (
          <p className="m-0 text-sm leading-5 text-mist-400" data-testid="extend-sentence">
            {sentence}
          </p>
        )}
        {problem && (
          <p role="alert" className="m-0 text-sm text-bad-500">
            {problem}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button kind="secondary" icon="X" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button type="submit" kind="primary" icon={CalendarClock} busy={busy} disabled={blocked} testId="extend-confirm">
            {t('expiry.save')}
          </Button>
        </div>
      </form>
      {vanish && (
        <ConfirmDialog
          title={t('expiry.vanishTitle', { count: vanish.count })}
          text={t('expiry.vanishText', { days: t('drawers.dialog.days', { count: vanish.days }) })}
          confirm={{ label: t('expiry.vanishConfirm'), kind: 'danger', icon: 'Trash2' }}
          cancel={t('common.cancel')}
          closeLabel={t('common.close')}
          busy={busy}
          onCancel={() => setVanish(null)}
          onConfirm={() => {
            const agreed = vanish.count
            setVanish(null)
            void save(agreed)
          }}
          testId="extend-vanish"
        />
      )}
    </Dialog>
  )
}

/** The dialog "Ablauf" over every page, for the drawer `openExtend` named, its owner only. */
export function ExtendHost() {
  const id = useSyncExternalStore(watchExtend, extendOpen)
  return id === null ? null : <ExtendLoaded key={id} id={id} />
}

function ExtendLoaded({ id }: { id: number }) {
  const { detail, gone } = useDrawer(id)
  useEffect(() => {
    if (gone) closeExtend()
  }, [gone])
  if (!detail || detail.level !== 'owner') return null
  return <ExtendDialog drawer={detail} onClose={closeExtend} />
}
