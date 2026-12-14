/**
 * The state of a duration chosen in "Neue Schublade" and "Verlängern" (`duration.tsx` draws it): the chip or the own
 * day, the moment it gives, and why an own day cannot be taken.
 */
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { dayValue, daysLater, onDay } from './time'

export type Choice = '1' | '7' | '30' | 'own'

export const FIXED: { value: Choice; days: number }[] = [
  { value: '1', days: 1 },
  { value: '7', days: 7 },
  { value: '30', days: 30 },
]

export type Duration = {
  choice: Choice
  setChoice: (choice: Choice) => void
  ownDay: string
  setOwnDay: (day: string) => void
  /** The moment it would run out, to the minute; null for an own day that is no day. */
  expiry: Date | null
  /** Why the own day cannot be taken (in the past, beyond the longest duration); '' when it can. */
  dayProblem: string
  tomorrow: string
  last: string
  longest: number
}

/** Seven days, unless the longest duration is shorter: then the longest chip still allowed (TRANS-6 EC-15). */
export function useDuration(longest: number, opened: Date): Duration {
  const { t } = useTranslation()
  const [choice, setChoice] = useState<Choice>(() => {
    const allowed = FIXED.filter((fixed) => fixed.days <= longest)
    return allowed.some((fixed) => fixed.value === '7') ? '7' : (allowed.at(-1)?.value ?? 'own')
  })
  const [ownDay, setOwnDay] = useState(() => dayValue(daysLater(opened, Math.min(14, longest))))
  const tomorrow = dayValue(daysLater(opened, 1))
  const last = dayValue(daysLater(opened, longest))
  const expiry = useMemo(() => {
    const now = new Date()
    if (choice !== 'own') return daysLater(now, FIXED.find((fixed) => fixed.value === choice)!.days)
    return onDay(ownDay, now)
  }, [choice, ownDay])
  const dayProblem =
    choice !== 'own' ? '' : !expiry || ownDay < tomorrow ? t('drawers.dialog.dayPast') : ownDay > last ? t('errors.expiry_too_far', { days: longest }) : ''
  return { choice, setChoice, ownDay, setOwnDay, expiry, dayProblem, tomorrow, last, longest }
}

// ---- Days of a drawer that stays (TRANS-14) ---------------------------------------------------------------------------

/** "Die ganze Schublade läuft ab" or "Die Schublade bleibt, der Inhalt läuft ab" (TRANS-14 AC-1). */
export type Kind = 'drawer' | 'content'

export type DaysChoice = '1' | '7' | '30' | 'own'

export const DAY_CHIPS: { value: DaysChoice; days: number }[] = [
  { value: '1', days: 1 },
  { value: '7', days: 7 },
  { value: '30', days: 30 },
]

export type Days = {
  choice: DaysChoice
  setChoice: (choice: DaysChoice) => void
  ownText: string
  setOwnText: (text: string) => void
  /** The whole days chosen; null while the own number is none (empty, 0, a fraction, text, beyond the longest). */
  days: number | null
  /** Why the own number cannot be taken; '' when it can (EC-18). */
  problem: string
  longest: number
}

/** A whole number from 1 to `longest`, written as digits only; else null (TRANS-14 EC-18). */
export function wholeDays(text: string, longest: number): number | null {
  const plain = text.trim()
  if (!/^\d{1,6}$/.test(plain)) return null
  const value = Number(plain)
  return value >= 1 && value <= longest ? value : null
}

/**
 * The days of "Inhalt verschwindet nach" (TRANS-14 AC-2, AC-9, AC-14) and of "Verlängern" of a link or a mailbox
 * (AC-15): the chip of `start` days, or "Eigene Anzahl Tage" with it written in when no chip has it. A chip beyond the
 * longest duration cannot be chosen, and the choice falls to the longest one allowed (EC-17).
 */
export function useDays(longest: number, start: number): Days {
  const { t } = useTranslation()
  const [choice, setChoice] = useState<DaysChoice>(() => {
    const chip = DAY_CHIPS.find((fixed) => fixed.days === start)
    if (chip && chip.days <= longest) return chip.value
    if (!chip && start >= 1 && start <= longest) return 'own'
    return DAY_CHIPS.filter((fixed) => fixed.days <= longest).at(-1)?.value ?? 'own'
  })
  const [ownText, setOwnText] = useState(() => (DAY_CHIPS.some((fixed) => fixed.days === start) ? '' : String(Math.min(Math.max(start, 1), longest))))
  const days = choice === 'own' ? wholeDays(ownText, longest) : DAY_CHIPS.find((fixed) => fixed.value === choice)!.days
  const problem = choice === 'own' && days === null && ownText.trim() !== '' ? t('errors.content_days_invalid', { days: longest }) : ''
  return { choice, setChoice, ownText, setOwnText, days, problem, longest }
}
