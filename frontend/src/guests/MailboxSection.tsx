/**
 * "Briefkasten" in the share dialog and the dialog "Briefkasten für „…“" (drawings T-Teilen, G-Briefkasten-Dialog;
 * TRANS-11 AC-1, AC-6, AC-7, AC-12, AC-13, AC-15, EC-10, EC-13, EC-19): for the owner only, one per drawer.
 *
 * - The section: the sentence and "Briefkasten öffnen", which opens the drawer's mailbox (making it the first time)
 *   and shows the dialog. Without the operator's leave the section is not there; without an https address the button
 *   is off and the section says why.
 * - The dialog: the address with "Kopieren", "Höchstens so viel insgesamt [N] GB" (taken when the field is left), how
 *   much is taken as a bar, "Mit Passwort", "Gilt bis …", "Briefkasten schließen" and "Fertig". Every change holds at
 *   once.
 */
import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { DrawerDetail } from '../drawers/api'
import { refreshAfterChange } from '../drawers/store'
import { bytes } from '../lib/format'
import { Button, Buttons, ConfirmDialog, CopyRow, Dialog, Notice } from '../vendor/nexui'
import { boxApi, type BoxView, type OwnBox } from './api'
import { GuestUntil } from './GuestUntil'
import { DialogSection, PasswordChoice } from './LinkSection'
import { GB, gigabytes, problemOf, untilText } from './util'

export function MailboxSection({ drawer }: { drawer: DrawerDetail }) {
  const { t } = useTranslation()
  const [view, setView] = useState<BoxView | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [open, setOpen] = useState(false)

  const load = useCallback(() => {
    boxApi
      .get(drawer.id)
      .then(setView)
      .catch((error: unknown) => setProblem(problemOf(error)))
  }, [drawer.id])
  useEffect(load, [load])

  if (drawer.level !== 'owner' || !view || !view.allowed) return null
  const openBox = async () => {
    setProblem('')
    if (view.box) {
      setOpen(true)
      return
    }
    setBusy(true)
    try {
      setView(await boxApi.make(drawer.id))
      setOpen(true)
      void refreshAfterChange(drawer.id)
    } catch (error) {
      setProblem(problemOf(error))
    } finally {
      setBusy(false)
    }
  }
  const usable = view.https || view.box !== null
  return (
    <DialogSection title={t('guests.box.title')} text={t('guests.box.text')} testId="mailbox">
      {problem && (
        <Notice tone="danger" testId="mailbox-problem">
          {problem}
        </Notice>
      )}
      {!usable && (
        <Notice tone="warn" testId="mailbox-https">
          {t('guests.box.needsHttps')}
        </Notice>
      )}
      <Buttons>
        <Button kind="secondary" icon="Mail" disabled={busy || !usable} onClick={() => void openBox()} testId="mailbox-open">
          {t('guests.box.open')}
        </Button>
      </Buttons>
      {open && view.box && (
        <MailboxDialog
          drawer={drawer}
          box={view.box}
          onView={setView}
          onClose={() => {
            setOpen(false)
            load()
          }}
        />
      )}
    </DialogSection>
  )
}

function MailboxDialog({ drawer, box, onView, onClose }: { drawer: DrawerDetail; box: OwnBox; onView: (view: BoxView) => void; onClose: () => void }) {
  const { t, i18n } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [closing, setClosing] = useState(false)

  const act = async (run: () => Promise<BoxView>) => {
    setBusy(true)
    setProblem('')
    try {
      onView(await run())
      void refreshAfterChange(drawer.id)
    } catch (error) {
      setProblem(problemOf(error))
    } finally {
      setBusy(false)
    }
  }
  const shut = async () => {
    setBusy(true)
    setProblem('')
    try {
      await boxApi.close(drawer.id)
      void refreshAfterChange(drawer.id)
      onClose()
    } catch (error) {
      setProblem(problemOf(error))
      setBusy(false)
    }
  }
  const share = box.limit > 0 ? Math.min(100, (box.used / box.limit) * 100) : 100
  return (
    <Dialog title={t('guests.box.dialogTitle', { name: drawer.name })} onClose={onClose} closeLabel={t('common.close')} testId="mailbox-dialog">
      <div className="flex flex-col gap-4">
        <p className="m-0 text-sm leading-5 break-words text-[var(--nexui-text-muted)]" data-testid="mailbox-dialog-text">
          {t('guests.box.dialogText')}
        </p>
        {problem && (
          <Notice tone="danger" testId="mailbox-dialog-problem">
            {problem}
          </Notice>
        )}
        {box.url ? (
          <CopyRow label={t('guests.box.address')} value={box.url} testId="mailbox-url" />
        ) : (
          <Notice tone="warn" testId="mailbox-unreadable">
            {t('guests.box.unreadable')}
          </Notice>
        )}
        <LimitField key={box.limit} limit={box.limit} busy={busy} onSave={(limit) => void act(() => boxApi.change(drawer.id, { limit }))} />
        <div className="flex flex-col gap-1.5">
          <div className="h-1.5 overflow-hidden rounded-[3px] bg-[var(--nexui-line)]" role="presentation">
            <div className="h-1.5 rounded-[3px] bg-[var(--nexui-accent)]" style={{ width: `${share}%` }} data-testid="mailbox-bar" />
          </div>
          <span className="text-xs text-[var(--nexui-text-muted)]" data-testid="mailbox-used">
            {t('guests.box.used', { used: bytes(box.used, i18n.language), limit: bytes(box.limit, i18n.language) })}
          </span>
        </div>
        <PasswordChoice key={`pw-${box.password}`} set={box.password} busy={busy} onSave={(password) => void act(() => boxApi.change(drawer.id, { password }))} testId="mailbox" />
        {box.until ? (
          <GuestUntil
            until={box.until}
            longest={drawer.limits.longest_days}
            title={t('guests.until.boxTitle')}
            onExtend={async (days) => {
              onView(await boxApi.extend(drawer.id, days))
              void refreshAfterChange(drawer.id)
            }}
            testId="mailbox"
          />
        ) : (
          drawer.expires_at && (
            <span className="text-sm text-[var(--nexui-text-muted)]" data-testid="mailbox-valid">
              {t('guests.box.valid', { when: untilText(drawer.expires_at, i18n.language) })}
            </span>
          )
        )}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button kind="danger" icon="Unlink" disabled={busy} onClick={() => setClosing(true)} testId="mailbox-close">
            {t('guests.box.close')}
          </Button>
          <Button kind="primary" icon="Check" onClick={onClose} testId="mailbox-done">
            {t('guests.box.done')}
          </Button>
        </div>
      </div>
      {closing && (
        <ConfirmDialog
          title={t('guests.box.closeAsk')}
          text={t('guests.box.closeText')}
          confirm={{ label: t('guests.box.close'), kind: 'danger', icon: 'Unlink' }}
          cancel={t('common.cancel')}
          closeLabel={t('common.close')}
          busy={busy}
          onCancel={() => setClosing(false)}
          onConfirm={() => {
            setClosing(false)
            void shut()
          }}
          testId="mailbox-close-ask"
        />
      )}
    </Dialog>
  )
}

function gbText(limit: number, language: string): string {
  return new Intl.NumberFormat(language, { maximumFractionDigits: 2, useGrouping: false }).format(limit / GB)
}

/** "Höchstens so viel insgesamt [N] GB" (AC-1, AC-13, EC-10): taken when the field is left or with Enter. */
function LimitField({ limit, busy, onSave }: { limit: number; busy: boolean; onSave: (limit: number) => void }) {
  const { t, i18n } = useTranslation()
  const [text, setText] = useState(() => gbText(limit, i18n.language))
  const [wrong, setWrong] = useState(false)
  const take = () => {
    const value = gigabytes(text)
    if (value === null) {
      setWrong(true)
      return
    }
    if (value !== limit) onSave(value)
  }
  return (
    <div className="flex flex-col gap-1">
      <label className="flex flex-wrap items-center gap-2 text-sm text-[var(--nexui-text)]">
        <span>{t('guests.box.limitBefore')}</span>
        <input
          aria-label={t('guests.box.limitLabel')}
          inputMode="decimal"
          className="h-9 w-20 rounded-[9px] border border-solid border-[var(--nexui-line-strong,var(--nexui-line))] bg-transparent px-2 text-sm text-[var(--nexui-text)] disabled:opacity-50"
          value={text}
          disabled={busy}
          aria-invalid={wrong || undefined}
          onChange={(event) => {
            setText(event.target.value)
            setWrong(false)
          }}
          onBlur={take}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              take()
            }
          }}
          data-testid="mailbox-limit"
        />
        <span>{t('guests.box.limitAfter')}</span>
      </label>
      {wrong && (
        <p className="m-0 text-xs text-[var(--nexui-danger,#b91c3c)]" role="alert" data-testid="mailbox-limit-wrong">
          {t('guests.box.limitWrong')}
        </p>
      )}
    </div>
  )
}
