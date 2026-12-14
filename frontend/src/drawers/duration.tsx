/**
 * The choice of a duration, the same in "Neue Schublade" (TRANS-2 AC-1) and "Verlängern" (TRANS-6 AC-2): the chips
 * "1 Tag", "7 Tage", "30 Tage" and "Eigenes Datum …", counted from now. A fixed duration keeps the hour on this
 * browser's clock (TRANS-6 EC-17), an own day runs out on that day at the time of now (EC-16); neither reaches past
 * the longest duration of the server, and chips beyond it cannot be chosen (TRANS-6 AC-10, EC-15; TRANS-12 EC-14).
 */
import { useTranslation } from 'react-i18next'

import { Field, Segment } from '../vendor/nexui'
import { DAY_CHIPS, FIXED, type Choice, type DaysChoice, type Days, type Duration, type Kind } from './durationState'

/** The chips and, for "Eigenes Datum …", the day. `testId` names both (`<testId>-days-7`, `<testId>-day`). */
export function DurationPicker({ duration, label, testId }: { duration: Duration; label: string; testId: string }) {
  const { t } = useTranslation()
  const { choice, setChoice, ownDay, setOwnDay, dayProblem, tomorrow, last, longest } = duration
  return (
    <div className="flex flex-col gap-2">
      <Segment<Choice>
        label={label}
        value={choice}
        onChange={setChoice}
        options={[
          ...FIXED.map((fixed) => ({
            value: fixed.value,
            label: t('drawers.dialog.days', { count: fixed.days }),
            disabled: fixed.days > longest,
            testId: `${testId}-days-${fixed.value}`,
          })),
          { value: 'own' as const, label: t('drawers.dialog.ownDay'), testId: `${testId}-days-own` },
        ]}
        testId={`${testId}-duration`}
      />
      {choice === 'own' && (
        <Field
          label={t('drawers.dialog.day')}
          type="date"
          value={ownDay}
          min={tomorrow}
          max={last}
          onChange={(event) => setOwnDay(event.target.value)}
          error={dayProblem || undefined}
          data-testid={`${testId}-day`}
        />
      )}
    </div>
  )
}

/** The choice above the chips (TRANS-14 AC-1): the whole drawer runs out, or it stays and its contents run out. */
export function KindPicker({ kind, onChange, testId }: { kind: Kind; onChange: (kind: Kind) => void; testId: string }) {
  const { t } = useTranslation()
  return (
    <Segment<Kind>
      label={t('drawers.dialog.kindGroup')}
      hideLabel
      value={kind}
      onChange={onChange}
      options={[
        { value: 'drawer', label: t('drawers.dialog.kindDrawer'), testId: `${testId}-kind-drawer` },
        { value: 'content', label: t('drawers.dialog.kindContent'), testId: `${testId}-kind-content` },
      ]}
      testId={`${testId}-kind`}
    />
  )
}

/**
 * The chips "1 Tag", "7 Tage", "30 Tage" and "Eigene Anzahl Tage …" with its field (TRANS-14 AC-2, AC-14, AC-15): a
 * chip beyond the longest duration cannot be chosen; the field takes a whole number up to it, nothing else (EC-18).
 * `testId` names the parts (`<testId>-content-7`, `<testId>-content-own`, `<testId>-content-days`).
 */
export function DaysPicker({ days, label, testId }: { days: Days; label: string; testId: string }) {
  const { t } = useTranslation()
  const { choice, setChoice, ownText, setOwnText, problem, longest } = days
  return (
    <div className="flex flex-col gap-2">
      <Segment<DaysChoice>
        label={label}
        value={choice}
        onChange={setChoice}
        options={[
          ...DAY_CHIPS.map((fixed) => ({
            value: fixed.value,
            label: t('drawers.dialog.days', { count: fixed.days }),
            disabled: fixed.days > longest,
            testId: `${testId}-content-${fixed.value}`,
          })),
          { value: 'own' as const, label: t('drawers.dialog.ownDays'), testId: `${testId}-content-own` },
        ]}
        testId={`${testId}-content`}
      />
      {choice === 'own' && (
        <Field
          label={t('drawers.dialog.daysField')}
          inputMode="numeric"
          autoComplete="off"
          maxLength={6}
          value={ownText}
          onChange={(event) => setOwnText(event.target.value)}
          error={problem || undefined}
          data-testid={`${testId}-content-days`}
        />
      )}
    </div>
  )
}
