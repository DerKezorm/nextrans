/**
 * Server › Storage and backups, nextrans's own parts (TRANS-12): the band when the server's disk is 90 % full or more
 * (AC-10), the sentence under the storage card (AC-7), the card "Grenzen" (AC-1, EC-6) with "Links für Gäste und
 * Briefkästen erlauben" (AC-9), and the card "Adresse für Gäste" with "Prüfen" (AC-3, AC-4, EC-2, EC-9, EC-12, EC-13).
 * Every field is checked by the server: a wrong one says so under itself and nothing is saved.
 */
import { Gauge, Globe } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '../api/client'
import { refreshDrawers } from '../drawers/store'
import { clock, whenShort } from '../drawers/time'
import { bytes } from '../lib/format'
import { problemText } from '../lib/errors'
import { Button, Card, CheckboxRow, Field, Notice } from '../vendor/nexui'
import { limitsApi, type GuestCheck, type ServerLimits } from './api'

type LimitField = 'largest_file_gb' | 'room_per_account_gb' | 'mailbox_suggest_gb' | 'longest_days'
type Typed = Record<LimitField, string>

const FIELDS: { field: LimitField; label: string; unit: 'gb' | 'days' }[] = [
  { field: 'largest_file_gb', label: 'largest', unit: 'gb' },
  { field: 'room_per_account_gb', label: 'room', unit: 'gb' },
  { field: 'mailbox_suggest_gb', label: 'mailbox', unit: 'gb' },
  { field: 'longest_days', label: 'longest', unit: 'days' },
]

function typedOf(found: ServerLimits): Typed {
  const text = (value: number | null) => (value === null ? '' : String(value))
  return {
    largest_file_gb: text(found.largest_file_gb),
    room_per_account_gb: text(found.room_per_account_gb),
    mailbox_suggest_gb: text(found.mailbox_suggest_gb),
    longest_days: text(found.longest_days),
  }
}

/** Over the storage card: the band at 90 % or more. */
export function NearlyFullBand({ limits }: { limits: ServerLimits }) {
  const { t, i18n } = useTranslation()
  const { disk } = limits
  if (!disk.nearly_full) return null
  return (
    <Notice tone="warn" testId="disk-nearly-full">
      {t('limits.nearlyFull', { percent: disk.percent, free: bytes(disk.free, i18n.language), total: bytes(disk.total, i18n.language) })}
    </Notice>
  )
}

/** Under the storage card (AC-7). */
export function ExpiredGoSentence() {
  const { t } = useTranslation()
  return (
    <p className="m-0 -mt-2 px-1 text-sm leading-5 text-mist-400" data-testid="expired-go">
      {t('limits.expiredGo')}
    </p>
  )
}

export function LimitsCard({ limits, onSaved }: { limits: ServerLimits; onSaved: (found: ServerLimits) => void }) {
  const { t } = useTranslation()
  const [typed, setTyped] = useState<Typed>(() => typedOf(limits))
  const [guests, setGuests] = useState(limits.guest_links)
  const [busy, setBusy] = useState(false)
  const [wrong, setWrong] = useState<{ field: string; text: string } | null>(null)
  const [problem, setProblem] = useState('')
  const [saved, setSaved] = useState(false)

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setWrong(null)
    setProblem('')
    setSaved(false)
    try {
      const found = await limitsApi.save({ ...typed, guest_links: guests })
      setTyped(typedOf(found))
      setGuests(found.guest_links)
      onSaved(found)
      setSaved(true)
      // The sidebar's limits (longest duration, largest file) count from now on.
      void refreshDrawers()
    } catch (error) {
      const field = error instanceof ApiError && typeof error.values.field === 'string' ? error.values.field : ''
      if (field) setWrong({ field, text: problemText(error) })
      else setProblem(problemText(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card icon={Gauge} title={t('limits.title')} id="limits" testId="limits-card">
      <form className="flex flex-col gap-4" onSubmit={(event) => void save(event)} noValidate>
        <div className="grid gap-4 sm:grid-cols-2">
          {FIELDS.map(({ field, label, unit }) => (
            <Field
              key={field}
              label={t(`limits.${label}`)}
              hints={[t(`limits.${label}Hint`)]}
              inputMode="numeric"
              value={typed[field]}
              placeholder={field === 'room_per_account_gb' ? t('limits.none') : undefined}
              onChange={(event) => {
                const value = event.target.value
                setTyped((before) => ({ ...before, [field]: value }))
                setSaved(false)
              }}
              error={wrong?.field === field ? wrong.text : undefined}
              action={
                <span className="flex h-10 items-center text-sm text-mist-400" aria-hidden>
                  {t(`limits.${unit}`)}
                </span>
              }
              data-testid={`limit-${field}`}
            />
          ))}
        </div>
        <CheckboxRow
          label={t('limits.guestAllowed')}
          hint={t('limits.guestAllowedHint')}
          checked={guests}
          onChange={(value) => {
            setGuests(value)
            setSaved(false)
          }}
          testId="limit-guest-links"
        />
        {problem && (
          <p role="alert" className="m-0 text-sm text-bad-500">
            {problem}
          </p>
        )}
        <div className="flex items-center justify-end gap-3">
          {saved && (
            <span role="status" className="text-sm text-mist-400" data-testid="limits-saved">
              {t('settings.saved')}
            </span>
          )}
          <Button type="submit" kind="primary" icon="Check" busy={busy} testId="limits-save">
            {t('limits.save')}
          </Button>
        </div>
      </form>
    </Card>
  )
}

/** "geprüft heute 20:28": the day in short, and the time also on another day. */
function checkedWhen(check: GuestCheck, language: string, words: { today: string; yesterday: string }): string {
  const moment = new Date(check.at)
  const short = whenShort(moment, Date.now(), language, words)
  return /\d:\d\d$/.test(short) ? short : `${short} ${clock(moment, language)}`
}

export function GuestAddressCard({ limits, onSaved }: { limits: ServerLimits; onSaved: (found: ServerLimits) => void }) {
  const { t, i18n } = useTranslation()
  const [url, setUrl] = useState(limits.guest_url)
  const [check, setCheck] = useState<GuestCheck | null>(limits.guest_check)
  const [busy, setBusy] = useState<'' | 'save' | 'check'>('')
  const [problem, setProblem] = useState('')
  const [saved, setSaved] = useState(false)

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (busy) return
    setBusy('save')
    setProblem('')
    setSaved(false)
    try {
      const found = await limitsApi.save({ guest_url: url })
      setUrl(found.guest_url)
      onSaved(found)
      setSaved(true)
    } catch (error) {
      setProblem(problemText(error))
    } finally {
      setBusy('')
    }
  }

  const test = async () => {
    if (busy) return
    setBusy('check')
    setProblem('')
    try {
      setCheck(await limitsApi.check(url))
    } catch (error) {
      setProblem(problemText(error))
    } finally {
      setBusy('')
    }
  }

  const words = { today: t('entries.today'), yesterday: t('entries.yesterday') }
  return (
    <Card icon={Globe} title={t('limits.guestTitle')} subtitle={t('limits.guestText')} id="guest-address" testId="guest-card">
      <form className="flex flex-col gap-3" onSubmit={(event) => void save(event)} noValidate>
        <Field
          label={t('limits.guestTitle')}
          type="url"
          value={url}
          placeholder="https://"
          maxLength={300}
          onChange={(event) => {
            setUrl(event.target.value)
            setSaved(false)
          }}
          error={problem || undefined}
          action={
            <Button kind="secondary" icon="RefreshCw" busy={busy === 'check'} onClick={() => void test()} testId="guest-check">
              {t('limits.guestCheck')}
            </Button>
          }
          data-testid="guest-url"
        />
        {check && (
          <div>
            <p role="status" className={`m-0 text-sm ${check.ok ? 'text-ok-500' : 'text-bad-500'}`} data-testid="guest-check-result">
              {t(check.ok ? 'limits.checkOk' : 'limits.checkFailed', { when: checkedWhen(check, i18n.language, words) })}
            </p>
            {/* The server can only ask itself over the address: what it saw, and how to see it from outside (AC-4). */}
            <p className="m-0 mt-1 text-xs text-mist-400" data-testid="guest-check-note">
              {t('limits.checkNote')}
            </p>
          </div>
        )}
        <div className="flex items-center justify-end gap-3">
          {saved && (
            <span role="status" className="text-sm text-mist-400" data-testid="guest-saved">
              {t('settings.saved')}
            </span>
          )}
          <Button type="submit" kind="primary" icon="Check" busy={busy === 'save'} testId="guest-save">
            {t('limits.save')}
          </Button>
        </div>
      </form>
    </Card>
  )
}
