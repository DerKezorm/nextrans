/**
 * "Link für Gäste" in the share dialog (drawing T-Teilen; TRANS-10 AC-1, AC-5, AC-8, AC-11, AC-13, AC-14): for the
 * owner only (EC-16). The sentence, "Link erstellen"; once there, the address with "Kopieren", "Mit Passwort",
 * "Höchstens N-mal abholen", the state ("1 von 3 abgeholt"), "Gilt bis …, so lange wie die Schublade." and "Link
 * widerrufen". Every change holds at once. Without the operator's leave the section is not there; without an https
 * address "Link erstellen" is off and the section says why.
 */
import { useCallback, useEffect, useId, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import type { DrawerDetail } from '../drawers/api'
import { refreshAfterChange } from '../drawers/store'
import { Badge, Button, Buttons, Checkbox, ConfirmDialog, CopyRow, Field, Notice } from '../vendor/nexui'
import { linkApi, type LinkView } from './api'
import { GuestUntil } from './GuestUntil'
import { problemOf, untilText } from './util'

/** "Link für Gäste aktiv · 1 von 3 Abholungen" (AC-9), for the owner, while the operator allows links. */
export function LinkLine({ drawer }: { drawer: DrawerDetail }) {
  const { t } = useTranslation()
  const state = drawer.guest_link_state
  if (!state || !state.allowed) return null
  return (
    <span className="truncate" data-testid="drawer-guest-link">
      {t('guests.head.active')}
      {state.limit !== null && ` · ${t('guests.head.pickups', { count: state.picked, limit: state.limit })}`}
    </span>
  )
}

/** A section of the share dialog in the module's look: a line above, a title, a sentence. */
export function DialogSection({ title, text, testId, children }: { title: string; text: string; testId: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3 border-0 border-t border-solid border-[var(--nexui-line)] pt-4" aria-label={title} data-testid={testId}>
      <h3 className="m-0 text-sm leading-5 font-semibold text-[var(--nexui-text)]">{title}</h3>
      <p className="m-0 text-sm leading-5 break-words text-[var(--nexui-text-muted)]" data-testid={`${testId}-text`}>
        {text}
      </p>
      {children}
    </section>
  )
}

export function LinkSection({ drawer }: { drawer: DrawerDetail }) {
  const { t, i18n } = useTranslation()
  const [view, setView] = useState<LinkView | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [revoking, setRevoking] = useState(false)

  const load = useCallback(() => {
    linkApi
      .get(drawer.id)
      .then(setView)
      .catch((error: unknown) => setProblem(problemOf(error)))
  }, [drawer.id])
  useEffect(load, [load])

  const act = async (run: () => Promise<LinkView | void>) => {
    setBusy(true)
    setProblem('')
    try {
      const next = await run()
      if (next) setView(next)
      else load()
      void refreshAfterChange(drawer.id)
    } catch (error) {
      setProblem(problemOf(error))
      load()
    } finally {
      setBusy(false)
    }
  }

  if (drawer.level !== 'owner' || !view || !view.allowed) return null
  const link = view.link
  return (
    <DialogSection title={t('guests.link.title')} text={t('guests.link.text', { name: drawer.name })} testId="guest-link">
      {problem && (
        <Notice tone="danger" testId="guest-link-problem">
          {problem}
        </Notice>
      )}
      {!link ? (
        <>
          {!view.https && (
            <Notice tone="warn" testId="guest-link-https">
              {t('guests.link.needsHttps')}
            </Notice>
          )}
          <Buttons>
            <Button kind="secondary" icon="Link" disabled={busy || !view.https} onClick={() => void act(() => linkApi.make(drawer.id))} testId="guest-link-make">
              {t('guests.link.make')}
            </Button>
          </Buttons>
        </>
      ) : (
        <>
          {link.url ? (
            <CopyRow label={t('guests.link.address')} value={link.url} testId="guest-link-url" />
          ) : (
            <Notice tone="warn" testId="guest-link-unreadable">
              {t('guests.link.unreadable')}
            </Notice>
          )}
          <PasswordChoice key={`pw-${link.password}`} set={link.password} busy={busy} onSave={(password) => void act(() => linkApi.change(drawer.id, { password }))} />
          <LimitChoice key={`limit-${link.limit}`} limit={link.limit} busy={busy} onSave={(limit) => void act(() => linkApi.change(drawer.id, { limit }))} />
          <div className="flex flex-wrap items-center gap-2 text-sm text-[var(--nexui-text-muted)]" data-testid="guest-link-state">
            <span>{link.limit !== null ? t('guests.link.picked', { count: link.picked, limit: link.limit }) : link.picked > 0 ? t('guests.link.pickedFree', { count: link.picked }) : t('guests.link.pickedNone')}</span>
            {link.used_up && (
              <Badge tone="warn" testId="guest-link-used-up">
                {t('guests.link.usedUp')}
              </Badge>
            )}
          </div>
          {link.until && (
            <GuestUntil
              until={link.until}
              longest={drawer.limits.longest_days}
              title={t('guests.until.linkTitle')}
              onExtend={async (days) => {
                setView(await linkApi.extend(drawer.id, days))
                void refreshAfterChange(drawer.id)
              }}
              testId="guest-link"
            />
          )}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            {!link.until && drawer.expires_at && (
              <span className="min-w-0 flex-1 text-sm text-[var(--nexui-text-muted)]" data-testid="guest-link-valid">
                {t('guests.link.valid', { when: untilText(drawer.expires_at, i18n.language) })}
              </span>
            )}
            <Button kind="danger" size="sm" icon="Unlink" disabled={busy} onClick={() => setRevoking(true)} testId="guest-link-revoke">
              {t('guests.link.revoke')}
            </Button>
          </div>
        </>
      )}
      {revoking && (
        <ConfirmDialog
          title={t('guests.link.revokeAsk')}
          text={t('guests.link.revokeText')}
          confirm={{ label: t('guests.link.revoke'), kind: 'danger', icon: 'Unlink' }}
          cancel={t('common.cancel')}
          closeLabel={t('common.close')}
          busy={busy}
          onCancel={() => setRevoking(false)}
          onConfirm={() => {
            setRevoking(false)
            void act(() => linkApi.revoke(drawer.id))
          }}
          testId="guest-link-revoke-ask"
        />
      )}
    </DialogSection>
  )
}

/** "Mit Passwort": ticked, a field for the password (never shown back); unticked, the password goes (AC-13). An empty
 * one is not taken (EC-12). */
export function PasswordChoice({ set, busy, onSave, testId = 'guest-link' }: { set: boolean; busy: boolean; onSave: (password: string | null) => void; testId?: string }) {
  const { t } = useTranslation()
  const [on, setOn] = useState(set)
  const [text, setText] = useState('')
  const [wrong, setWrong] = useState(false)
  const save = () => {
    if (!text.trim()) {
      setWrong(true)
      return
    }
    onSave(text)
  }
  return (
    <div className="flex flex-col gap-2">
      <Checkbox
        label={t('guests.link.password')}
        checked={on}
        disabled={busy}
        onChange={(checked) => {
          setOn(checked)
          setWrong(false)
          if (!checked && set) onSave(null)
        }}
        testId={`${testId}-password`}
      />
      {on && (
        <form
          className="flex flex-wrap items-end gap-2 pl-7"
          onSubmit={(event) => {
            event.preventDefault()
            save()
          }}
        >
          <div className="min-w-[12rem] flex-1">
            <Field
              label={t('guests.link.passwordField')}
              type="password"
              autoComplete="new-password"
              placeholder={set ? '••••••••' : ''}
              value={text}
              maxLength={200}
              onChange={(event) => {
                setText(event.target.value)
                setWrong(false)
              }}
              error={wrong ? t('guests.link.passwordEmpty') : undefined}
              hints={set ? [t('guests.link.passwordSet')] : []}
              data-testid={`${testId}-password-field`}
            />
          </div>
          <Button kind="secondary" icon="Check" type="submit" disabled={busy} testId={`${testId}-password-save`}>
            {t('guests.link.passwordSave')}
          </Button>
        </form>
      )}
    </div>
  )
}

/** "Höchstens [N]-mal abholen": a whole number from 1, taken when the field is left (EC-12). */
function LimitChoice({ limit, busy, onSave }: { limit: number | null; busy: boolean; onSave: (limit: number | null) => void }) {
  const { t } = useTranslation()
  const id = useId()
  const [on, setOn] = useState(limit !== null)
  const [text, setText] = useState(String(limit ?? 3))
  const [wrong, setWrong] = useState(false)
  const take = () => {
    const value = text.trim()
    if (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 100000) {
      setWrong(true)
      return
    }
    if (Number(value) !== limit) onSave(Number(value))
  }
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap items-center gap-2 text-sm text-[var(--nexui-text)]">
        <input
          id={`${id}-on`}
          type="checkbox"
          className="h-[18px] w-[18px] accent-[var(--nexui-accent)]"
          checked={on}
          disabled={busy}
          onChange={(event) => {
            const checked = event.target.checked
            setOn(checked)
            setWrong(false)
            if (checked) take()
            else if (limit !== null) onSave(null)
          }}
          data-testid="guest-link-limit"
        />
        <label htmlFor={`${id}-on`}>{t('guests.link.limitBefore')}</label>
        <input
          aria-label={t('guests.link.limitLabel')}
          inputMode="numeric"
          className="h-9 w-16 rounded-[9px] border border-solid border-[var(--nexui-line-strong,var(--nexui-line))] bg-transparent px-2 text-sm text-[var(--nexui-text)] disabled:opacity-50"
          value={text}
          disabled={busy || !on}
          aria-invalid={wrong || undefined}
          onChange={(event) => {
            setText(event.target.value)
            setWrong(false)
          }}
          onBlur={() => on && take()}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              take()
            }
          }}
          data-testid="guest-link-limit-field"
        />
        <label htmlFor={`${id}-on`}>{t('guests.link.limitAfter')}</label>
      </div>
      {wrong && (
        <p className="m-0 text-xs text-[var(--nexui-danger,#b91c3c)]" role="alert" data-testid="guest-link-limit-wrong">
          {t('guests.link.limitWrong')}
        </p>
      )}
    </div>
  )
}
