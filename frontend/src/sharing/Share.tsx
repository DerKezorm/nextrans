/**
 * Sharing a drawer (TRANS-7, drawings T-Teilen, I-Schublade, I-Lesen, H-Schublade): "Teilen" in the head for its
 * owner, the module's dialog as it is, with the app's tick "Neuen Personen eine Mail schicken" under "Hat Zugriff"
 * (AC-1, AC-3), who has access in the head (AC-8: "Ben kann bearbeiten", on a phone "mit Ben") and "Verlassen …" for
 * the people it is shared with, asked with the module's words (AC-6).
 *
 * The module's own part "Link für Gäste" stays out (the server offers it no link): the link for guests here has a
 * password, a limit of pickups and no day of its own, and the mailbox is nextrans's alone. Both come as the app's own
 * sections after the sentence about inviting (`SHARE_SECTIONS`, TRANS-10 and TRANS-11).
 */
import { Share2, X } from 'lucide-react'
import { Fragment, useEffect, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'

import { Avatar } from '../components/Avatar'
import type { Drawer, DrawerDetail } from '../drawers/api'
import { useShownDrawer } from '../drawers/drawerActions'
import { forgetDrawer, refreshAfterChange, refreshDrawers, useDrawer } from '../drawers/store'
import { problemText } from '../lib/errors'
import { usePhone } from '../lib/phone'
import { useAccountId } from '../state/auth'
import { ShareDialog, fillShare, useShareTexts } from '../vendor/nexteilen'
import { CheckboxRow, ConfirmDialog } from '../vendor/nexui'
import { SHARE_SECTIONS } from './slots'
import { askLeave, askShare, sharingState, showLost, watchSharing } from './state'
import { KIND, mailToNewPeople, setMailToNewPeople, shareRequest, sharingApi, watchMailToNewPeople } from './api'

/** A place of the app's own in the module's dialog, beside the sentence about inviting: before it (the tick, right
 * under "Hat Zugriff") or after it (the sections of TRANS-10 and TRANS-11, where the module's part for guests would
 * stand). The module has no slots for parts of an app; the place follows the dialog as it draws itself anew. */
function useInvitePlace(open: boolean, testId: string, after = false): HTMLElement | null {
  const [place, setPlace] = useState<HTMLElement | null>(null)
  useEffect(() => {
    if (!open) return
    const host = document.createElement('div')
    host.dataset.testid = testId
    if (after) host.className = 'flex flex-col gap-4'
    const settle = () => {
      const invite = document.querySelector('[data-testid="share-dialog"] [data-testid="share-invite"]')
      if (!invite) {
        if (host.isConnected) host.remove()
        setPlace(null)
        return
      }
      if (after ? invite.nextSibling !== host : host.nextSibling !== invite) invite.parentElement?.insertBefore(host, after ? invite.nextSibling : invite)
      setPlace(host)
    }
    settle()
    const watcher = new MutationObserver(settle)
    watcher.observe(document.body, { childList: true, subtree: true })
    return () => {
      watcher.disconnect()
      host.remove()
    }
  }, [open, testId, after])
  return place
}

function MailTick() {
  const { t } = useTranslation()
  const on = useSyncExternalStore(watchMailToNewPeople, mailToNewPeople)
  return <CheckboxRow label={t('sharing.mailNew')} checked={on} onChange={setMailToNewPeople} testId="share-mail-new" />
}

export function ShareFor({ drawer, onClose }: { drawer: DrawerDetail; onClose: () => void }) {
  const place = useInvitePlace(true, 'share-mail-new-host')
  const sections = useInvitePlace(SHARE_SECTIONS.length > 0, 'share-sections-host', true)
  useEffect(() => setMailToNewPeople(true), [])
  return (
    <>
      <ShareDialog kind={KIND} id={drawer.id} name={drawer.name} request={shareRequest} accountsHref="/settings/accounts" onClose={onClose} onChange={() => void refreshAfterChange(drawer.id)} />
      {place && createPortal(<MailTick />, place)}
      {sections &&
        createPortal(
          SHARE_SECTIONS.map((section) => <Fragment key={section.key}>{section.render(drawer)}</Fragment>),
          sections,
        )}
    </>
  )
}

/** "Teilen" in the head, for the owner only (AC-4, AC-9); on a phone the symbol alone. */
export function ShareButton({ drawer }: { drawer: DrawerDetail }) {
  const phone = usePhone()
  const texts = useShareTexts()
  const [open, setOpen] = useState(false)
  if (drawer.level !== 'owner') return null
  return (
    <>
      <button
        type="button"
        className={phone ? 'nn-btn nn-btn-ghost w-10 px-0' : 'nn-btn nn-btn-ghost'}
        aria-label={phone ? texts.terms.share : undefined}
        onClick={() => setOpen(true)}
        data-testid="drawer-share"
      >
        <Share2 className="h-4 w-4" aria-hidden />
        {!phone && texts.terms.share}
      </button>
      {open && <ShareFor drawer={drawer} onClose={() => setOpen(false)} />}
    </>
  )
}

/** Shown in full up to this many people, then "und 2 weitere". */
const SHOWN = 3

/** Who has access, for the owner (AC-8): "Ben kann bearbeiten · Anna kann lesen", on a phone "mit Ben". */
export function AccessLine({ drawer }: { drawer: DrawerDetail }) {
  const { t } = useTranslation()
  const phone = usePhone()
  const people = drawer.level === 'owner' ? (drawer.access ?? []) : []
  if (people.length === 0) return null
  if (phone) {
    const text =
      people.length === 1
        ? t('sharing.withOne', { name: people[0].name })
        : people.length === 2
          ? t('sharing.withTwo', {
              first: people[0].name,
              second: people[1].name,
            })
          : t('sharing.withMany', { count: people.length })
    return (
      <span className="truncate" data-testid="drawer-access">
        {text}
      </span>
    )
  }
  const shown = people.slice(0, SHOWN)
  return (
    <span className="inline-flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1" data-testid="drawer-access">
      {shown.map((person) => (
        <span key={person.id} className="inline-flex min-w-0 items-center gap-1.5" data-testid="drawer-access-person">
          <Avatar accountId={person.id} name={person.name} stamp={person.avatar} size={18} />
          <span className="truncate">{t(person.level === 'edit' ? 'sharing.canEdit' : 'sharing.canRead', { name: person.name })}</span>
        </span>
      ))}
      {people.length > SHOWN && <span>{t('sharing.more', { count: people.length - SHOWN })}</span>}
    </span>
  )
}

/** "„Urlaub“ verlassen?" with the module's words; afterwards the drawer is gone for this person, and the page goes
 * back to the start if it showed that drawer (one left from the sidebar leaves the page open as it is). */
export function LeaveDialog({ drawer, onClose }: { drawer: Drawer; onClose: () => void }) {
  const { t } = useTranslation()
  const texts = useShareTexts()
  const me = useAccountId()
  const navigate = useNavigate()
  const shown = useShownDrawer()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const go = async () => {
    if (me === null) return
    setBusy(true)
    try {
      await sharingApi.leave(drawer.id, me)
      forgetDrawer(drawer.id)
      void refreshDrawers()
      onClose()
      if (shown === drawer.id) navigate('/')
    } catch (error) {
      setProblem(problemText(error))
      setBusy(false)
    }
  }
  return (
    <ConfirmDialog
      title={fillShare(texts.leaveAsk, { name: drawer.name })}
      text={texts.leaveText}
      confirm={{ label: texts.leave, kind: 'danger', icon: 'LogOut' }}
      cancel={texts.cancel}
      closeLabel={t('common.close')}
      busy={busy}
      error={problem || undefined}
      onConfirm={() => void go()}
      onCancel={onClose}
      testId="leave-dialog"
    />
  )
}

/** The dialog "Verlassen" over every page, while one is asked. */
export function LeaveHost() {
  const { leaving } = useSyncExternalStore(watchSharing, sharingState)
  return leaving ? <LeaveDialog drawer={leaving} onClose={() => askLeave(null)} /> : null
}

/** The dialog "Teilen" over every page, opened from a drawer's menu in the sidebar: the drawer is loaded first, since
 * the sidebar knows only its line in the list. */
export function ShareHost() {
  const { sharing } = useSyncExternalStore(watchSharing, sharingState)
  return sharing === null ? null : <ShareLoaded key={sharing} id={sharing} />
}

function ShareLoaded({ id }: { id: number }) {
  const { detail, gone } = useDrawer(id)
  useEffect(() => {
    if (gone) askShare(null)
  }, [gone])
  if (!detail || detail.level !== 'owner') return null
  return <ShareFor drawer={detail} onClose={() => askShare(null)} />
}

/** "Du hast keinen Zugriff mehr auf …" over every page after an open drawer went away (EC-1). */
export function LostNotice() {
  const { t } = useTranslation()
  const { lost } = useSyncExternalStore(watchSharing, sharingState)
  if (lost === null) return null
  return (
    <div role="status" className="flex items-center gap-3 border-b border-ink-700 bg-ink-850 px-4 py-2 text-sm text-mist-200" data-testid="drawer-lost">
      <p className="m-0 min-w-0 flex-1">{t('sharing.lost', { name: lost })}</p>
      <button type="button" className="nn-btn nn-btn-ghost w-8 px-0" aria-label={t('common.close')} onClick={() => showLost(null)} data-testid="drawer-lost-close">
        <X className="h-4 w-4" aria-hidden />
      </button>
    </div>
  )
}
