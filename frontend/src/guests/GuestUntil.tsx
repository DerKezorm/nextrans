/**
 * The own time of a link for guests or a mailbox in a drawer that stays (TRANS-14 AC-15, AC-16): "Gilt bis <Wochentag>,
 * <Tag.Monat.> um <Uhrzeit>." on this browser's clock (EC-12) with "Verlängern", which offers the days of a drawer
 * that stays (30 days chosen, at most the longest duration, EC-17) and the sentence when it then holds until. The new
 * time counts from now, also when it is shorter; a second click while the first is under way does nothing (EC-8).
 */
import { CalendarClock } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { DaysPicker } from '../drawers/duration'
import { useDays } from '../drawers/durationState'
import { clock, daysLater, shortDay } from '../drawers/time'
import { Button, Dialog } from '../vendor/nexui'
import { problemOf } from './util'

/** The days a link or mailbox gets (30), or the longest duration when that is shorter. */
const GUEST_DAYS = 30

export function GuestUntil({
  until,
  longest,
  title,
  onExtend,
  testId,
}: {
  until: string
  longest: number
  title: string
  /** Gives it `days` from now; throws with the server's problem. */
  onExtend: (days: number) => Promise<void>
  testId: string
}) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const moment = new Date(until)
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <span className="min-w-0 flex-1 text-sm text-[var(--nexui-text-muted)]" data-testid={`${testId}-valid`}>
        {t('guests.until.valid', { day: shortDay(moment, i18n.language), time: clock(moment, i18n.language) })}
      </span>
      <Button kind="secondary" size="sm" icon={CalendarClock} onClick={() => setOpen(true)} testId={`${testId}-extend`}>
        {t('guests.until.extend')}
      </Button>
      {open && <ExtendGuestDialog longest={longest} title={title} onExtend={onExtend} onClose={() => setOpen(false)} testId={testId} />}
    </div>
  )
}

function ExtendGuestDialog({
  longest,
  title,
  onExtend,
  onClose,
  testId,
}: {
  longest: number
  title: string
  onExtend: (days: number) => Promise<void>
  onClose: () => void
  testId: string
}) {
  const { t, i18n } = useTranslation()
  const days = useDays(longest, GUEST_DAYS)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const then = days.days !== null ? daysLater(new Date(), days.days) : null

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (busy || days.days === null) return
    setBusy(true)
    setProblem('')
    try {
      await onExtend(days.days)
      onClose()
    } catch (error) {
      setProblem(problemOf(error))
      setBusy(false)
    }
  }

  return (
    <Dialog title={title} onClose={onClose} closeLabel={t('common.close')} testId={`${testId}-extend-dialog`}>
      <form className="flex flex-col gap-4" onSubmit={(event) => void save(event)}>
        <DaysPicker days={days} label={t('expiry.newDuration')} testId={`${testId}-extend`} />
        {then && (
          <p className="m-0 text-sm leading-5 text-mist-400" data-testid={`${testId}-extend-sentence`}>
            {t('guests.until.then', { day: shortDay(then, i18n.language), time: clock(then, i18n.language) })}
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
          <Button type="submit" kind="primary" icon={CalendarClock} busy={busy} disabled={days.days === null} testId={`${testId}-extend-confirm`}>
            {t('guests.until.extend')}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
